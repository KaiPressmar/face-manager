"""Conservative proposals that match unassigned groups to known people."""

import base64
import binascii
import json
import logging
import math
import sqlite3
from collections import defaultdict
from contextlib import closing
from itertools import groupby, islice
from time import monotonic
from uuid import uuid4

import numpy as np

from ..db.errors import sqlite_is_busy
from ..db.schema import FACE_REVIEW_STATUS_ACTIVE, get_conn, sqlite_busy_timeout
from ..models.clustering import FaceClustering
from .assignment_review_metadata import assignment_metadata_available, record_assignment_provenance
from .background_pass import YieldingPass
from .capture_evidence import capture_evidence, distinct_capture_indexes, same_capture
from .comparable_embeddings import comparable_embedding
from .face_action_history import record_face_action
from .face_geometry import face_boxes_overlap
from .library_epoch import get_library_epoch, library_epoch_guard
from .storage import (
    _CAPTURE_FIELDS,
    _FACE_BOX_FIELDS,
    _create_cluster_for_faces,
    _delete_empty_clusters,
    _proposal_box,
    _valid_face_vectors,
    _valid_proposal_id,
    get_clustering_profile,
    invalidate_image_query_cache,
    mark_persons_dirty_for_recluster,
)
from .suggestion_inputs import (
    SuggestionInputs,
    changed_named_faces,
    current_named_inputs,
    current_rejections,
    read_suggestion_inputs,
    suggestion_settings,
)

# Inputs of the published generation, while this process knows them (see suggestion_inputs).
_published_inputs: SuggestionInputs | None = None
logger = logging.getLogger("face_manager.person_suggestions")
_PERSON_SUGGESTION_PREVIEW_LIMIT = 6
_PERSON_SUGGESTION_REVIEW_FACE_LIMIT = 1024
_PROPOSAL_SCORE_FACE_BATCH = 512
_PROPOSAL_SCORE_MODE_BATCH = 512


def _person_suggestion_generation(cur):
    return cur.execute(
        """SELECT state.generation, state.processed_generation,
                  state.generation > state.processed_generation AS pending,
                  state.generation IN (state.processed_generation, appended.generation) AS unchanged_references,
                  state.generation > state.processed_generation
                    AND state.generation = reviewed.generation
                    AND state.processed_generation = reviewed.processed_generation AS continuing_review
           FROM person_suggestion_state state
           JOIN person_suggestion_append_state appended USING (id)
           JOIN person_suggestion_review_state reviewed USING (id)
           WHERE state.id = 1"""
    ).fetchone()


def _published_basis(state, epoch: str) -> SuggestionInputs | None:
    """The inputs of the published generation, if this process published it."""
    inputs = _published_inputs
    return inputs if inputs is not None and inputs.describes(epoch, state["processed_generation"]) else None


class _NamedChanges:
    """Named faces that changed since publication, as they bear on published proposals.

    New groups of a person only add prototypes, which can only bring its proposals
    closer. Any other change to a person's named faces may move its prototypes away,
    and a new or withdrawn rejection for the person may change which faces it can
    claim, so its proposals wait for the next pass. Changed groups of other people
    are checked as competitors when a proposal is accepted.
    """

    def __init__(self, published: SuggestionInputs, current: dict, rejections: frozenset):
        own_groups = defaultdict(set)
        for _, person_id, group_id in published.named.values():
            own_groups[person_id].add(group_id)
        self.blocked = {person_id for _, person_id in published.rejections ^ rejections}
        self.groups = set()
        for before, after in changed_named_faces(published, current).values():
            if before is not None:
                self.blocked.add(before[1])
                self.groups.add(before[2])
            if after is not None:
                if after[2] in own_groups[after[1]]:
                    self.blocked.add(after[1])
                self.groups.add(after[2])

    def require_visible(self, person_id):
        if person_id in self.blocked:
            raise StalePersonSuggestionError(
                "Die Prüfdaten haben sich geändert. Sobald die Vorschläge aktualisiert sind, kannst du sie erneut prüfen."
            )

    def competitors(self, cur, person_id):
        """Current vectors of other people's changed groups."""
        self.require_visible(person_id)
        rows = cur.execute(
            f"""SELECT {comparable_embedding()} AS embedding FROM cluster c CROSS JOIN face f ON f.cluster_id = c.id
                WHERE c.id IN (SELECT value FROM json_each(?)) AND c.person_id IS NOT NULL AND c.person_id <> ?
                  AND f.review_status = ?""",
            (json.dumps(sorted(self.groups)), person_id, FACE_REVIEW_STATUS_ACTIVE),
        )
        return _valid_face_vectors(rows)[1]


_named_changes_cache: tuple | None = None


def _named_changes(cur, state, epoch: str, *, listing: bool = False) -> _NamedChanges | None:
    """Changes since publication when published proposals stay reviewable through them.

    Returns None when they do not: without the published inputs (after a
    restart) or after a settings change, proposals wait for the next pass.
    A ``listing`` read may use changes up to LISTING_CHANGES_MAX_AGE_SECONDS
    old while no review write followed them (see ``allow_listing_changes_reuse``):
    later generations then come from background work such as a regroup, and an
    accept always compares the current state.
    """
    global _named_changes_cache
    published = _published_basis(state, epoch)
    if published is None or suggestion_settings(cur) != published.settings:
        return None
    generation = int(state["generation"])
    cached = _named_changes_cache
    if cached is not None and cached[0] is published:
        if cached[1] == generation:
            return cached[2]
        age = monotonic() - cached[3]
        if (
            listing
            and cached[1] < generation
            and age <= LISTING_CHANGES_MAX_AGE_SECONDS
            and _review_writes_settled(age)
        ):
            return cached[2]
    computed_at = monotonic()
    changes = _NamedChanges(published, current_named_inputs(cur), current_rejections(cur))
    _named_changes_cache = (published, generation, changes, computed_at)
    return changes


LISTING_CHANGES_MAX_AGE_SECONDS = 10.0
# Whether no review write happened in the last given seconds; by default never assumed.
_review_writes_settled = lambda _seconds: False  # noqa: E731


def allow_listing_changes_reuse(review_writes_settled) -> None:
    """Let listing reads reuse recent named changes while ``review_writes_settled(age)`` holds."""
    global _review_writes_settled
    _review_writes_settled = review_writes_settled


# When the listing was last read; a regroup prepares named changes only while it is watched.
_listing_read_at = float("-inf")
LISTING_WATCH_SECONDS = 30.0
PREPARE_INTERVAL_SECONDS = 1.0
_prepared_at = float("-inf")


def prepare_named_changes_for_listing() -> None:
    """Compare named faces with the published ones now, so the next listing read need not.

    A regroup commits one person at a time, and each commit moves the generation.
    The first listing read after it would compare every named face (``_named_changes``),
    which takes seconds in a large library while the regroup computes. The writer
    calls this after its commit instead, but only while someone reads the listing,
    and at most once per PREPARE_INTERVAL_SECONDS, so quick pool commits stay quick.
    """
    global _prepared_at
    now = monotonic()
    if now - _listing_read_at > LISTING_WATCH_SECONDS or now - _prepared_at < PREPARE_INTERVAL_SECONDS:
        return
    with library_epoch_guard():
        epoch = get_library_epoch()
    try:
        with closing(get_conn()) as conn:
            conn.execute("BEGIN")
            state = _person_suggestion_generation(conn)
            if not (state["unchanged_references"] or state["continuing_review"]):
                _named_changes(conn, state, epoch)
    finally:
        _prepared_at = monotonic()


class StalePersonSuggestionError(ValueError):
    """A proposal changed after it was shown to the user."""

    def __init__(self, message="Mindestens ein Personenvorschlag hat sich geändert. Prüfe die aktualisierte Liste."):
        super().__init__(message)


class PersonSuggestionPhotoConflict(StalePersonSuggestionError):
    def __init__(self, conflicts: set[tuple[int, ...]]):
        super().__init__(
            "Die betroffenen Gesichtsausschnitte widersprechen einer Zuordnung auf demselben Foto oder einer Kopie davon. "
            "Prüfe die Ausschnitte oder ändere die Auswahl."
        )
        self.conflicts = sorted(conflicts)


def is_person_suggestion_epoch_current(proposal_token: str) -> bool:
    """Check the library part of a token without asserting proposal validity."""
    if not isinstance(proposal_token, str):
        return False
    epoch, _, snapshot = proposal_token.partition(".")
    return bool(snapshot) and epoch == get_library_epoch()


def _exact_photo_ids(row):
    return [(field, row[field]) for field in ("image_id", "content_hash", "visual_hash") if row[field]]


def _same_photo_keys(row):
    """Use exact photo identity and frame time when comparing crop coordinates."""
    keys = _exact_photo_ids(row)
    timestamp = row["video_time_ms"]
    return keys if timestamp is None else [(field, (value, timestamp)) for field, value in keys]


def _named_photo_conflict(person_id, other_person, other_trusted, overlap):
    return other_person == person_id and not overlap or overlap and other_trusted == other_person != person_id


def _proposal_appearance_centers(vectors, captures, trusted):
    center = FaceClustering._select_prototypes(vectors, max_prototypes=1)[0]
    centers = [vectors[int(np.argmax(vectors @ center))]]
    nearest = vectors @ centers[0]
    # Keep substantial or confirmed modes even when a legacy cluster mixes
    # appearances. Isolated, unconfirmed outliers do not become new anchors.
    secondary = np.argsort(nearest, kind="stable")
    candidates = dict.fromkeys([*secondary[trusted[secondary]], *secondary[:24]])
    for index in candidates:
        if len(centers) == 3:
            break
        if nearest[index] >= 0.68:
            continue
        close = vectors @ vectors[index]
        supporting = [captures[position] for position in np.flatnonzero(close >= 0.78)]
        if not trusted[index] and len(list(islice(distinct_capture_indexes(supporting), 2))) < 2:
            continue
        centers.append(vectors[index])
        nearest = np.maximum(nearest, close)
    return np.vstack(centers)


def _load_person_proposal_references(conn, can_continue):
    modes = defaultdict(list)
    examples = defaultdict(dict)
    photo_boxes = defaultdict(list)
    with_metadata = assignment_metadata_available(conn)
    trust_field = "m.trusted_person_id" if with_metadata else "NULL"
    metadata_join = "LEFT JOIN face_assignment_metadata m ON m.face_id = f.id" if with_metadata else ""
    rejection_field = (
        """EXISTS(SELECT 1 FROM face_person_rejection r
                                WHERE r.face_id = f.id AND r.person_id = c.person_id)"""
        if with_metadata
        else "0"
    )
    rows = conn.execute(
        f"""SELECT f.id, f.image_id, f.video_time_ms, {comparable_embedding()} AS embedding, f.cluster_id, c.person_id,
                   {trust_field} AS trusted_person_id,
                   {rejection_field} AS rejects_label, {_CAPTURE_FIELDS}, {_FACE_BOX_FIELDS}
           FROM face f JOIN cluster c ON c.id = f.cluster_id
           JOIN image i ON i.id = f.image_id
           {metadata_join}
           WHERE f.review_status = ? AND c.person_id IS NOT NULL
           ORDER BY c.person_id, f.cluster_id, f.id""",
        (FACE_REVIEW_STATUS_ACTIVE,),
    )

    for (person_id, _), group in groupby(rows, lambda row: (row["person_id"], row["cluster_id"])):
        group = list(group)
        for row in group:
            box = _proposal_box(row)
            if box is not None:
                for key in _same_photo_keys(row):
                    photo_boxes[key].append((person_id, row["trusted_person_id"], box))
        prepared = _valid_face_vectors([row for row in group if not row["rejects_label"]], can_continue)
        if prepared is None:
            return None
        valid, vectors = prepared
        if not valid:
            continue
        captures = [capture_evidence(row) for row in valid]
        trusted = np.asarray([row["trusted_person_id"] == person_id for row in valid])
        ranked_positions = sorted(range(len(valid)), key=lambda index: not trusted[index])
        unique_positions = [
            ranked_positions[index]
            for index in distinct_capture_indexes(
                [captures[index] for index in ranked_positions],
            )
        ]
        centers = _proposal_appearance_centers(
            vectors[unique_positions],
            [captures[index] for index in unique_positions],
            trusted[unique_positions],
        )
        appearances = np.argmax(vectors @ centers.T, axis=1)
        for mode, center in enumerate(centers):
            positions = np.flatnonzero(appearances == mode)
            if not len(positions):
                continue
            trusted_positions = positions[trusted[positions]]
            evidence = trusted_positions if len(trusted_positions) else positions
            representative = int(evidence[np.argmax(vectors[evidence] @ center)])
            center = vectors[representative]
            modes[person_id].append(center.copy())
            ranked = sorted(positions, key=lambda index: (not trusted[index], -float(vectors[index] @ center)))
            selected = distinct_capture_indexes([captures[index] for index in ranked])
            for capture_index in islice(selected, 3):
                position = ranked[capture_index]
                examples[person_id][valid[position]["id"]] = (
                    captures[position],
                    vectors[position].copy(),
                    trusted[position],
                )
    return {person_id: np.vstack(groups) for person_id, groups in modes.items()}, examples, photo_boxes


def _proposal_prototype_blocks(prototypes):
    """Pack consecutive people into blocks without splitting their identities."""
    person_ids = []
    starts = []
    modes = []
    mode_count = 0
    for person_id, person_modes in prototypes.items():
        if modes and mode_count + len(person_modes) > _PROPOSAL_SCORE_MODE_BATCH:
            yield np.asarray(person_ids), starts, np.vstack(modes)
            person_ids, starts, modes = [], [], []
            mode_count = 0
        person_ids.append(person_id)
        starts.append(mode_count)
        modes.append(person_modes)
        mode_count += len(person_modes)
    if modes:
        yield np.asarray(person_ids), starts, np.vstack(modes)


def _best_proposal_matches(vectors, prototype_blocks, can_continue):
    """Keep only each face's two best distinct identities."""
    best = np.full(len(vectors), np.inf, dtype=np.float32)
    second = best.copy()
    winners = np.zeros(len(vectors), dtype=np.int64)
    for start in range(0, len(vectors), _PROPOSAL_SCORE_FACE_BATCH):
        stop = start + _PROPOSAL_SCORE_FACE_BATCH
        part = vectors[start:stop]
        rows = np.arange(len(part))
        best_part, second_part = best[start:stop], second[start:stop]
        winner_part = winners[start:stop]
        for person_ids, starts, modes in prototype_blocks:
            if not can_continue():
                return None
            similarities = np.maximum.reduceat(part @ modes[:_PROPOSAL_SCORE_MODE_BATCH].T, starts, axis=1)
            # Only a block for one identity can exceed the mode batch size.
            for offset in range(_PROPOSAL_SCORE_MODE_BATCH, len(modes), _PROPOSAL_SCORE_MODE_BATCH):
                if not can_continue():
                    return None
                chunk = modes[offset : offset + _PROPOSAL_SCORE_MODE_BATCH]
                local = np.max(part @ chunk.T, axis=1, keepdims=True)
                np.maximum(similarities, local, out=similarities)

            distances = np.subtract(1.0, similarities, out=similarities)
            local_winners = np.argmin(distances, axis=1)
            local_best = distances[rows, local_winners]
            distances[rows, local_winners] = np.inf
            local_second = np.min(distances, axis=1)

            # Strict comparison retains the first identity on equal distances.
            better = local_best < best_part
            np.minimum(second_part, np.where(better, best_part, local_best), out=second_part)
            np.minimum(second_part, local_second, out=second_part)
            np.minimum(best_part, local_best, out=best_part)
            winner_part[better] = person_ids[local_winners[better]]
    return winners, best, second


def _reference_face_ids(examples, supported_vectors, *, hint_captures=None, limit=2):
    center = np.mean(supported_vectors, axis=0)
    nearby = (
        face_id
        for face_id, (capture, vector, _) in examples.items()
        if hint_captures is None
        or (
            np.all(supported_vectors @ vector >= 1 - 0.22)
            and not any(same_capture(capture, target) for target in hint_captures)
        )
    )
    ranked = sorted(
        nearby,
        key=lambda face_id: (
            -float(examples[face_id][1] @ center) - 0.02 * examples[face_id][2],
            face_id,
        ),
    )
    return [
        ranked[index]
        for index in islice(
            distinct_capture_indexes([examples[face_id][0] for face_id in ranked]),
            limit,
        )
    ]


def _score_person_proposal_groups(rows, prototypes, can_continue):
    pending = []
    pending_count = 0
    prototype_blocks = tuple(_proposal_prototype_blocks(prototypes))

    def score():
        matrix = np.vstack([vectors for _, _, _, vectors in pending])
        matches = _best_proposal_matches(matrix, prototype_blocks, can_continue)
        if matches is None:
            yield None
            return
        start = 0
        for cluster_id, group_size, valid, vectors in pending:
            stop = start + len(vectors)
            yield cluster_id, group_size, valid, vectors, tuple(values[start:stop] for values in matches)
            start = stop

    for cluster_id, group in groupby(rows, lambda row: row["cluster_id"]):
        group_rows = list(group)
        prepared = _valid_face_vectors(group_rows, can_continue)
        if prepared is None:
            yield None
            return
        valid, vectors = prepared
        if not valid:
            continue
        pending.append((cluster_id, len(group_rows), valid, vectors))
        pending_count += len(vectors)
        if pending_count >= _PROPOSAL_SCORE_FACE_BATCH:
            yield from score()
            pending.clear()
            pending_count = 0
    if pending:
        yield from score()


def _proposal_rejections(conn):
    rejected = set()
    rejected_crops = defaultdict(list)
    if assignment_metadata_available(conn):
        for row in conn.execute(f"""
            SELECT r.face_id, r.person_id, f.image_id, f.video_time_ms, i.content_hash, i.visual_hash, {_FACE_BOX_FIELDS}
            FROM face_person_rejection r JOIN face f ON f.id = r.face_id JOIN image i ON i.id = f.image_id
        """):
            rejected.add((row["face_id"], row["person_id"]))
            box = _proposal_box(row)
            if box is not None:
                for key in _same_photo_keys(row):
                    rejected_crops[row["person_id"], key].append(box)
    return rejected, rejected_crops


def _collect_person_proposals(conn, can_continue):
    """Score one proposal per original group without changing any assignment."""
    references = _load_person_proposal_references(conn, can_continue)
    if references is None:
        return None
    prototypes, examples, named_photo_boxes = references
    if not prototypes:
        return []
    profile = get_clustering_profile(conn)
    anchor_limit = profile["person_anchor_threshold"]
    required_margin = profile["ambiguity_margin"]
    rejected, rejected_crops = _proposal_rejections(conn)
    rows = conn.execute(
        f"""SELECT f.id, f.image_id, f.video_time_ms, {comparable_embedding()} AS embedding, f.cluster_id, {_CAPTURE_FIELDS},
                   {_FACE_BOX_FIELDS}
           FROM face f JOIN cluster c ON c.id = f.cluster_id
           JOIN image i ON i.id = f.image_id
           WHERE f.review_status = ? AND c.person_id IS NULL
           ORDER BY f.cluster_id, f.id""",
        (FACE_REVIEW_STATUS_ACTIVE,),
    )
    proposals = []
    for group in _score_person_proposal_groups(rows, prototypes, can_continue):
        if group is None or not can_continue():
            return None
        cluster_id, group_size, valid, vectors, matches = group
        face_ids = [row["id"] for row in valid]
        captures = [capture_evidence(row) for row in valid]
        winners, distances, runner_distances = matches
        if len(prototypes) > 1:
            margins = runner_distances - distances
            anchor = (distances <= anchor_limit) & (margins >= required_margin)
        else:
            margins = np.zeros(len(vectors), dtype=np.float32)
            anchor = distances <= min(anchor_limit, 0.34)
        if rejected:
            anchor &= np.asarray([(face_id, int(winner)) not in rejected for face_id, winner in zip(face_ids, winners)])
        group_photo_boxes = defaultdict(list)
        for index in sorted(np.flatnonzero(anchor), key=lambda position: (distances[position], face_ids[position])):
            row = valid[index]
            box = _proposal_box(row)
            if box is None:
                continue
            winner = int(winners[index])
            keys = _same_photo_keys(row)
            if (
                any(
                    _named_photo_conflict(winner, other_person, other_trusted, face_boxes_overlap(box, other_box))
                    for key in keys
                    for other_person, other_trusted, other_box in named_photo_boxes.get(key, ())
                )
                or any(
                    not face_boxes_overlap(box, other_box)
                    for key in keys
                    for other_box in group_photo_boxes[winner, key]
                )
                or any(
                    face_boxes_overlap(box, other_box)
                    for key in keys
                    for other_box in rejected_crops.get((winner, key), ())
                )
            ):
                anchor[index] = False
                continue
            for key in keys:
                group_photo_boxes[winner, key].append(box)

        qualified = []
        for person_id in np.unique(winners[anchor]):
            positions = np.flatnonzero(anchor & (winners == person_id))
            independent = sum(1 for _ in distinct_capture_indexes([captures[index] for index in positions]))
            if independent >= 3:
                qualified.append((-independent, -len(positions), int(person_id)))
        if qualified:
            negative_capture_count, _, winner = min(qualified)
            kind, independent_captures = "group", -negative_capture_count
        else:
            # With less evidence, show only a detail-only hint for one or two crops
            # that agree strongly, backed by two independent reference captures.
            winner = int(winners[0])
            strong = (distances <= min(anchor_limit, 0.22)) & (winners == winner)
            if len(prototypes) > 1:
                strong &= margins >= max(required_margin, 0.12)
            if group_size > 2 or len(valid) != group_size or not np.all(anchor & strong):
                continue
            hint_references = _reference_face_ids(examples[winner], vectors, hint_captures=captures)
            if len(hint_references) < 2:
                continue
            kind = "hint"
            independent_captures = sum(1 for _ in distinct_capture_indexes(captures))
        supported = anchor & (winners == winner)
        eligible = [face_ids[index] for index in np.flatnonzero(supported)]
        ratio = len(eligible) / group_size
        distance = float(np.median(distances[supported]))
        margin = float(np.median(margins[supported]))
        distance_quality = np.clip((anchor_limit - distance) / max(0.12, anchor_limit - 0.18), 0, 1)
        margin_quality = np.clip(margin / 0.16, 0, 1)
        if len(prototypes) > 1:
            score = float(0.40 * ratio + 0.25 * distance_quality + 0.35 * margin_quality)
        else:
            score = float(0.50 * ratio + 0.50 * distance_quality)
        reference_ids = hint_references if kind == "hint" else _reference_face_ids(examples[winner], vectors[supported])
        proposals.append(
            (
                cluster_id,
                winner,
                score,
                distance,
                margin,
                len(eligible),
                group_size,
                ratio,
                json.dumps(eligible),
                json.dumps(reference_ids),
                kind,
                independent_captures,
            )
        )
    return proposals


def refresh_pending_person_suggestions(can_publish=None, *, may_continue=None) -> bool:
    """Publish one coherent generation when it is still current after scoring.

    With ``may_continue``, scoring yields while only ``can_publish`` is false,
    for example during foreground reads (see ``YieldingPass``), and stops when
    ``may_continue`` is false. Any library write meanwhile changes the generation, so the result of
    such a pass is discarded and the next pass scores the new generation. When no
    input changed since the published generation (see ``suggestion_inputs``), the
    pass only advances the published proposals to the current generation.
    """
    # Readiness takes scheduler and queue locks: never evaluate it under the epoch lock.
    if may_continue is None and can_publish is not None and not can_publish():
        return False
    epoch = get_library_epoch()
    can_continue = YieldingPass(can_publish, may_continue, obsolete=lambda: epoch != get_library_epoch())
    started = monotonic()
    published = _refresh_pending_person_suggestions(can_continue, epoch)
    if published is not None:
        logger.info(
            "Group suggestion pass %s after %.1f s (paused %.1f s%s)",
            "published" if published else "discarded",
            monotonic() - started,
            can_continue.paused_seconds,
            f", {can_continue.stop_reason}" if can_continue.stop_reason else "",
        )
    return bool(published)


def _refresh_pending_person_suggestions(can_continue, epoch) -> bool | None:
    """Return None when nothing was pending, otherwise whether a generation was published."""
    with closing(get_conn()) as read:
        read.execute("BEGIN")
        state = _person_suggestion_generation(read)
        if state is None:
            return None
        if not state["pending"]:
            _remember_published_inputs(read, state, epoch, can_continue)
            return None
        generation = int(state["generation"])
        published = _published_basis(state, epoch)
        if not (state["unchanged_references"] or state["continuing_review"] or published):
            can_continue.stop_yielding_to_reads()  # The published list is hidden until this pass ends.
        inputs = read_suggestion_inputs(read, epoch, generation, can_continue)
        if inputs is None:
            return False
        # Equal inputs give equal proposals: only advance the generation of the published ones.
        unchanged = published is not None and published.digest == inputs.digest
        proposals = None if unchanged else _collect_person_proposals(read, can_continue)
        if proposals is None and not unchanged:
            return False
        previous_tokens = {}
        if not unchanged and (state["unchanged_references"] or state["continuing_review"]):
            # Preserve open reviews only when all published evidence and scores
            # are identical following a change tracked by one of the writers.
            previous_tokens = {
                tuple(row)[:-1]: row["snapshot_token"]
                for row in read.execute(
                    """SELECT cluster_id, person_id, confidence, best_distance, runner_up_margin, support_count,
                              face_count, support_ratio, eligible_face_ids, reference_face_ids, proposal_kind,
                              independent_capture_count, snapshot_token
                       FROM cluster_person_suggestion WHERE status = 'pending' AND generation = ?""",
                    (state["processed_generation"],),
                )
            }

    # Check readiness outside the lock: interactive accepts take it with a
    # short timeout. Under it, the epoch and the claimed generation decide.
    if not can_continue.wait_until_publishable(strict=False):
        return False
    global _published_inputs
    with library_epoch_guard() as current_epoch:
        if epoch != current_epoch:
            return False
        with closing(get_conn()) as write, write:
            write.execute("BEGIN IMMEDIATE")
            claimed = write.execute(
                """UPDATE person_suggestion_state SET processed_generation = ?
                   WHERE id = 1 AND generation = ? AND processed_generation < ?
                     AND (? OR processed_generation = ?)""",
                (generation, generation, generation, not unchanged, state["processed_generation"]),
            )
            if claimed.rowcount != 1:
                return False
            _published_inputs = None
            if unchanged:
                write.execute(
                    "UPDATE cluster_person_suggestion SET generation = ? WHERE status = 'pending' AND generation = ?",
                    (generation, state["processed_generation"]),
                )
                write.execute("DELETE FROM person_suggestion_review_cluster")
                _published_inputs = inputs
                return True
            dismissed = {
                row["cluster_id"]: (row["person_id"], row["eligible_face_ids"])
                for row in write.execute(
                    "SELECT cluster_id, person_id, eligible_face_ids FROM cluster_person_suggestion WHERE status = 'dismissed'"
                )
            }
            write.execute("DELETE FROM cluster_person_suggestion WHERE status = 'pending'")
            write.executemany(
                """INSERT OR REPLACE INTO cluster_person_suggestion(
                       cluster_id, person_id, confidence, best_distance, runner_up_margin, support_count,
                       face_count, support_ratio, eligible_face_ids, reference_face_ids,
                       proposal_kind, independent_capture_count, generation, snapshot_token
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    (*proposal, generation, previous_tokens.get(proposal) or uuid4().hex)
                    for proposal in proposals
                    if dismissed.get(proposal[0]) != (proposal[1], proposal[8])
                ),
            )
            write.execute("DELETE FROM person_suggestion_review_cluster")
        _published_inputs = inputs
        return True


def _remember_published_inputs(read, state, epoch, can_continue) -> None:
    """Learn the inputs of a current generation published before this process started.

    With them, the published proposals stay reviewable through later changes.
    """
    global _published_inputs
    if _published_basis(state, epoch) is not None:
        return
    inputs = read_suggestion_inputs(read, epoch, int(state["generation"]), can_continue)
    if inputs is not None:
        _published_inputs = inputs  # Inputs of a replaced library never describe its generation.


def remember_published_person_suggestion_inputs(may_continue=None) -> bool:
    """Learn the inputs of the published generation as soon as a library opens.

    Until this process knows them, a change that no accept tracked, such as a
    regroup, hides every published proposal until the next pass publishes (see
    ``_named_changes``), and that pass waits behind face scores and the regroup.
    Learning them at once keeps proposals of unchanged people reviewable. Once the
    generation moved on, its inputs can no longer be read and nothing changes.
    """
    epoch = get_library_epoch()

    def can_continue():
        return epoch == get_library_epoch() and (may_continue is None or may_continue())

    with sqlite_busy_timeout(100), closing(get_conn()) as read:
        try:
            read.execute("BEGIN")
            state = _person_suggestion_generation(read)
            if state is None or state["pending"]:
                return False
            _remember_published_inputs(read, state, epoch, can_continue)
            return _published_basis(state, epoch) is not None
        except sqlite3.OperationalError as error:
            if not sqlite_is_busy(error):
                raise
            return False


def suggestion_read_patience(patience: float) -> float:
    """How long reads alone may keep a suggestion pass from starting.

    While no face scores are published, "Pro Person" shows nothing and the open
    page keeps polling: the first pass starts without waiting for a pause in reads.
    """
    from .person_face_scoring import person_face_scores_published  # It imports this module.

    return patience if person_face_scores_published() else 0.0


def refresh_person_suggestions_in_background(can_publish, may_continue) -> bool:
    """Run one background pass; the worker retries a busy library on its next wake."""
    with sqlite_busy_timeout(100):
        try:
            return refresh_pending_person_suggestions(can_publish, may_continue=may_continue)
        except sqlite3.OperationalError as error:
            if not sqlite_is_busy(error):
                raise
            return False


_PUBLISHED_PERSON_SUGGESTIONS = """
    SELECT s.*, p.name AS person_name
    FROM cluster_person_suggestion s
    JOIN cluster c ON c.id = s.cluster_id AND c.person_id IS NULL
    JOIN person p ON p.id = s.person_id
    JOIN person_suggestion_state state ON state.id = 1
        AND s.generation = state.processed_generation
    WHERE s.status = 'pending' AND s.snapshot_token IS NOT NULL
        AND s.eligible_face_ids IS NOT NULL AND s.reference_face_ids IS NOT NULL
        AND s.proposal_kind IS NOT NULL AND s.independent_capture_count IS NOT NULL
"""
_UNCHANGED_SUGGESTION_MEMBERSHIP = """
    s.face_count = (SELECT COUNT(*) FROM face
                    WHERE cluster_id = s.cluster_id AND review_status = 'active')
"""


def _proposal_token(row, epoch: str | None = None) -> str:
    return f"{epoch or get_library_epoch()}.{row['snapshot_token']}"


# The order of the listing; the unique cluster id makes it total for keyset paging.
_PERSON_SUGGESTION_ORDER = "p.name COLLATE NOCASE, s.confidence DESC, s.face_count DESC, s.cluster_id"
_AFTER_PERSON_SUGGESTION = """
    AND (p.name COLLATE NOCASE > ? OR p.name COLLATE NOCASE = ? AND (
         s.confidence < ? OR s.confidence = ? AND (s.face_count < ? OR s.face_count = ? AND s.cluster_id > ?)))
"""
PERSON_SUGGESTION_PAGE_LIMIT = 200


def encode_person_suggestion_cursor(row) -> str:
    """An opaque position after ``row`` in the listing order."""
    key = [row["person_name"], float(row["confidence"]), int(row["face_count"]), int(row["cluster_id"])]
    return base64.urlsafe_b64encode(json.dumps(key, ensure_ascii=False).encode()).decode().rstrip("=")


def decode_person_suggestion_cursor(cursor: str) -> tuple:
    """Return (name, confidence, face count, cluster id); ValueError for anything else."""
    try:
        key = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
    except (binascii.Error, UnicodeDecodeError, ValueError) as error:
        raise ValueError("invalid cursor") from error
    if not (
        isinstance(key, list)
        and len(key) == 4
        and isinstance(key[0], str)
        and isinstance(key[1], (int, float))
        and not isinstance(key[1], bool)
        and all(type(value) is int and -(2**63) <= value < 2**63 for value in key[2:])
    ):
        raise ValueError("invalid cursor")
    try:
        confidence = float(key[1])
    except OverflowError as error:
        raise ValueError("invalid cursor") from error
    if not math.isfinite(confidence):
        raise ValueError("invalid cursor")
    return key[0], confidence, key[2], key[3]


def _person_suggestion_item(row, epoch: str, *, summary: bool) -> dict:
    face_ids = json.loads(row["eligible_face_ids"])
    item = {
        "cluster_id": int(row["cluster_id"]),
        "person_id": int(row["person_id"]),
        "person_name": row["person_name"],
        "confidence": float(row["confidence"]),
        "best_distance": float(row["best_distance"]),
        "runner_up_margin": float(row["runner_up_margin"]),
        "support_count": int(row["support_count"]),
        "face_count": int(row["face_count"]),
        "support_ratio": float(row["support_ratio"]),
        "recommended": row["proposal_kind"] == "group" and float(row["confidence"]) >= 0.72,
        "proposal_kind": row["proposal_kind"],
        "independent_capture_count": int(row["independent_capture_count"]),
        "proposal_token": _proposal_token(row, epoch),
        "face_ids": face_ids,
        "preview_face_ids": face_ids[:_PERSON_SUGGESTION_PREVIEW_LIMIT],
        "reference_face_ids": json.loads(row["reference_face_ids"]),
    }
    if summary:
        del item["face_ids"]
    return item


def list_person_suggestions() -> list[dict]:
    """Return current snapshots without presenting other cluster faces as evidence."""
    suggestions, _, _, _ = get_person_suggestion_snapshot()
    return suggestions


def read_person_suggestion_work_state() -> tuple[int, bool]:
    """Read the desired group-suggestion generation without loading proposals."""
    with closing(get_conn()) as conn:
        row = conn.execute(
            "SELECT generation, generation > processed_generation AS pending FROM person_suggestion_state WHERE id = 1"
        ).fetchone()
    return int(row["generation"]), bool(row["pending"])


def get_person_suggestion_snapshot(
    *,
    person_id: int | None = None,
    limit: int | None = None,
) -> tuple[list[dict], bool, str, bool]:
    """Read published suggestions and whether they can still be reviewed (see ``get_person_suggestion_page``)."""
    page = get_person_suggestion_page(person_id=person_id, limit=limit)
    return page["items"], page["pending"], page["library_id"], page["reviewable"]


def get_person_suggestion_page(
    *,
    person_id: int | None = None,
    cluster_id: int | None = None,
    limit: int | None = None,
    after: tuple | None = None,
    summary: bool = False,
) -> dict:
    """Read one page of published suggestions and whether they can still be reviewed.

    Pages follow the listing order; ``after`` is a decoded cursor. ``total``
    counts every listed suggestion and ``generation`` names the published
    generation: when it differs from an earlier page, paging starts over.
    ``summary`` leaves out ``face_ids``; one suggestion by ``cluster_id`` has them.

    Only the epoch is read under the lock: a long list must not keep accepts and
    undos (which wait briefly for that lock) busy. A publication meanwhile is
    atomic for this read transaction, and a replaced library invalidates its tokens.
    After other changes the published proposals stay reviewable while the next
    pass waits (see ``_NamedChanges``); accepting one checks those changes.
    """
    global _listing_read_at
    _listing_read_at = monotonic()
    with library_epoch_guard():
        epoch = get_library_epoch()
    with closing(get_conn()) as conn:
        conn.execute("BEGIN")
        state = _person_suggestion_generation(conn)
        pending = bool(state["pending"])
        page = {
            "items": [],
            "pending": pending,
            "library_id": epoch,
            "reviewable": False,
            "total": 0,
            "generation": int(state["processed_generation"]),
            "next_cursor": None,
        }
        changes = None
        if not (state["unchanged_references"] or state["continuing_review"]):
            changes = _named_changes(conn, state, epoch, listing=True)
            if changes is None:
                return page
        page["reviewable"] = True
        filters = f"AND {_UNCHANGED_SUGGESTION_MEMBERSHIP}" if pending else ""
        parameters = ()
        if person_id is not None:
            filters += " AND s.person_id = ?"
            parameters += (person_id,)
        if cluster_id is not None:
            filters += " AND s.cluster_id = ?"
            parameters += (cluster_id,)
        if changes is not None and changes.blocked:
            filters += " AND s.person_id NOT IN (SELECT value FROM json_each(?))"
            parameters += (json.dumps(sorted(changes.blocked)),)
        position, position_parameters = "", ()
        if after is not None:
            name, confidence, face_count, last_cluster = after
            position = _AFTER_PERSON_SUGGESTION
            position_parameters = (name, name, confidence, confidence, face_count, face_count, last_cluster)
        rows = conn.execute(
            f"""{_PUBLISHED_PERSON_SUGGESTIONS} {filters} {position}
                ORDER BY {_PERSON_SUGGESTION_ORDER} LIMIT ?""",
            (*parameters, *position_parameters, -1 if limit is None else limit + 1),
        ).fetchall()
        if limit is not None and len(rows) > limit:
            rows = rows[:limit]
            page["next_cursor"] = encode_person_suggestion_cursor(rows[-1])
        if limit is None and after is None:
            page["total"] = len(rows)
        else:
            (page["total"],) = conn.execute(
                f"SELECT COUNT(*) FROM ({_PUBLISHED_PERSON_SUGGESTIONS} {filters})",
                parameters,
            ).fetchone()
        page["items"] = [_person_suggestion_item(row, epoch, summary=summary) for row in rows]
        return page


def _require_person_suggestion(cur, cluster_id: int, proposal_token: str, state, changes):
    row = cur.execute(
        f"""{_PUBLISHED_PERSON_SUGGESTIONS}
            AND s.cluster_id = ?
            AND (state.generation = state.processed_generation OR {_UNCHANGED_SUGGESTION_MEMBERSHIP})""",
        (cluster_id,),
    ).fetchone()
    if row is None or proposal_token != _proposal_token(row):
        raise StalePersonSuggestionError()
    if not (state["unchanged_references"] or state["continuing_review"] or changes is not None):
        raise StalePersonSuggestionError(
            "Die Prüfdaten haben sich geändert. Sobald die Vorschläge aktualisiert sind, kannst du sie erneut prüfen."
        )
    return row


def _changes_since_publication(cur, state):
    """None while the published generation is current or followed only by tracked accepts."""
    if state["unchanged_references"] or state["continuing_review"]:
        return None
    return _named_changes(cur, state, get_library_epoch())


def dismiss_person_suggestion(cluster_id: int, proposal_token: str | None = None) -> None:
    """Dismiss the exact proposal the client reviewed."""
    if not proposal_token:
        raise StalePersonSuggestionError()
    with library_epoch_guard(interactive=True), closing(get_conn()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        state = _person_suggestion_generation(conn)
        changes = _changes_since_publication(conn, state)
        row = _require_person_suggestion(conn, cluster_id, proposal_token, state, changes)
        if changes is not None:
            changes.require_visible(row["person_id"])
        if state["continuing_review"]:
            competitors = _new_person_suggestion_competitors(conn, row["person_id"])
            if len(competitors):
                faces = conn.execute(
                    f"SELECT {comparable_embedding(None)} AS embedding FROM face WHERE cluster_id = ? AND review_status = ?",
                    (cluster_id, FACE_REVIEW_STATUS_ACTIVE),
                )
                _validate_new_competing_evidence(conn, row, faces, competitors)
        conn.execute(
            """UPDATE cluster_person_suggestion SET status = 'dismissed', updated_at = CURRENT_TIMESTAMP
               WHERE cluster_id = ?""",
            (cluster_id,),
        )
    invalidate_image_query_cache()


def accept_person_suggestions(person_id: int, cluster_ids: list[int]) -> int:
    """Reject legacy whole-cluster confirmation without an evidence snapshot."""
    raise StalePersonSuggestionError()


def _validate_proposal_photo_choices(cur, selections):
    choices = {row["id"]: (person_id, row, _proposal_box(row)) for person_id, row in selections}
    photos = defaultdict(set)
    for _, row, box in choices.values():
        if box is not None:
            for field, value in _exact_photo_ids(row):
                photos[field].add(value)
    if not photos:
        return
    with_metadata = assignment_metadata_available(cur)
    metadata_join = "LEFT JOIN face_assignment_metadata m ON m.face_id = f.id" if with_metadata else ""
    trust_field = "m.trusted_person_id" if with_metadata else "NULL"
    related = cur.execute(
        f"""
        SELECT f.id, f.image_id, f.video_time_ms, f.review_status, c.person_id, {trust_field} AS trusted_person_id,
               i.content_hash, i.visual_hash, {_FACE_BOX_FIELDS}
        FROM face f JOIN image i ON i.id = f.image_id LEFT JOIN cluster c ON c.id = f.cluster_id
        {metadata_join}
        WHERE f.image_id IN (
            SELECT value FROM json_each(?)
            UNION SELECT id FROM image WHERE content_hash IN (SELECT value FROM json_each(?))
            UNION SELECT id FROM image WHERE visual_hash IN (SELECT value FROM json_each(?))
        )
    """,
        tuple(json.dumps(sorted(photos[field])) for field in ("image_id", "content_hash", "visual_hash")),
    ).fetchall()
    rejected = defaultdict(set)
    if with_metadata:
        for row in cur.execute(
            """
            SELECT face_id, person_id FROM face_person_rejection WHERE face_id IN (SELECT value FROM json_each(?))
        """,
            (json.dumps([row["id"] for row in related]),),
        ):
            rejected[row["face_id"]].add(row["person_id"])
    by_photo = defaultdict(dict)
    for related_row in related:
        other_box = _proposal_box(related_row)
        if other_box is not None:
            for key in _same_photo_keys(related_row):
                by_photo[key][related_row["id"]] = (related_row, other_box)
    conflicts = set()
    for id_, (person_id, row, box) in choices.items():
        if box is None:
            continue
        neighbors = {}
        for key in _same_photo_keys(row):
            neighbors.update(by_photo.get(key, {}))
        for other_id, (other, other_box) in neighbors.items():
            if other_id == id_:
                continue
            overlap = face_boxes_overlap(box, other_box)
            if overlap and person_id in rejected.get(other_id, ()):
                conflicts.add((id_,))
            if other_id in choices:
                same_target = person_id == choices[other_id][0]
                if same_target != overlap:
                    conflicts.add(tuple(sorted((id_, other_id))))
            elif other["review_status"] == FACE_REVIEW_STATUS_ACTIVE and other["person_id"] is not None:
                if _named_photo_conflict(person_id, other["person_id"], other["trusted_person_id"], overlap):
                    conflicts.add((id_,))
    if conflicts:
        raise PersonSuggestionPhotoConflict(conflicts)


def _validate_person_proposal_proof(cur, row, active_faces, eligible_ids):
    references = json.loads(row["reference_face_ids"])
    if row["proposal_kind"] not in ("group", "hint") or not references or len(set(references)) != len(references):
        raise StalePersonSuggestionError()
    exclusion = (
        """AND NOT EXISTS (SELECT 1 FROM face_person_rejection r
                                    WHERE r.face_id = f.id AND r.person_id = c.person_id)"""
        if assignment_metadata_available(cur)
        else ""
    )
    reference_rows = cur.execute(
        f"""
        SELECT f.id, f.image_id, {comparable_embedding()} AS embedding, {_CAPTURE_FIELDS}
        FROM face f JOIN cluster c ON c.id = f.cluster_id JOIN image i ON i.id = f.image_id
        WHERE f.review_status = ? AND c.person_id = ? AND f.id IN (SELECT value FROM json_each(?))
        {exclusion}
    """,
        (FACE_REVIEW_STATUS_ACTIVE, row["person_id"], json.dumps(references)),
    ).fetchall()
    valid_refs, reference_vectors = _valid_face_vectors(reference_rows)
    usable, vectors = _valid_face_vectors([face for face in active_faces if face["id"] in eligible_ids])
    if len(valid_refs) != len(references) or len(usable) != len(eligible_ids):
        raise StalePersonSuggestionError()
    captures = [capture_evidence(face) for face in usable]
    independent = sum(1 for _ in distinct_capture_indexes(captures))
    if independent != row["independent_capture_count"] or (row["proposal_kind"] == "group" and independent < 3):
        raise StalePersonSuggestionError()
    if row["proposal_kind"] == "hint":
        reference_captures = [capture_evidence(face) for face in valid_refs]
        if (
            len(usable) > 2
            or len(list(distinct_capture_indexes(reference_captures))) < 2
            or any(same_capture(ref, target) for ref in reference_captures for target in captures)
            or not np.all(vectors @ reference_vectors.T >= 1 - 0.22 - 1e-6)
        ):
            raise StalePersonSuggestionError()


def _new_person_suggestion_competitors(cur, person_id):
    rows = cur.execute(
        f"""SELECT {comparable_embedding()} AS embedding FROM person_suggestion_review_cluster added
           JOIN cluster c ON c.id = added.cluster_id
           JOIN face f ON f.cluster_id = c.id
           WHERE c.person_id <> ? AND f.review_status = ?""",
        (person_id, FACE_REVIEW_STATUS_ACTIVE),
    )
    return _valid_face_vectors(rows)[1]


def _validate_new_competing_evidence(cur, proposal, active_faces, competitors):
    """Conservatively check added prototypes without rescoring the library."""
    if not len(competitors):
        return
    _, vectors = _valid_face_vectors(active_faces)
    profile = get_clustering_profile(cur)
    anchor = profile["person_anchor_threshold"]
    margin = profile["ambiguity_margin"]
    if proposal["proposal_kind"] == "hint":
        anchor, margin = min(anchor, 0.22), max(margin, 0.12)
    # Each new prototype is a normalized face from its newly named cluster.
    # Using all of that cluster's faces bounds the possible change to the margin.
    minimum_similarity = 1 - anchor - margin - 1e-6
    for start in range(0, len(vectors), 256):
        if np.any(vectors[start : start + 256] @ competitors.T >= minimum_similarity):
            raise StalePersonSuggestionError(
                "Eine gerade bestätigte Zuordnung kann zu denselben Gesichtern passen. "
                "Prüfe diesen Vorschlag nach der Aktualisierung erneut."
            )


def _continue_person_suggestion_review(cur, state, new_clusters):
    if not state["continuing_review"]:
        cur.execute("DELETE FROM person_suggestion_review_cluster")
    (prior_face_count,) = cur.execute(
        "SELECT COALESCE(SUM(face_count), 0) FROM person_suggestion_review_cluster"
    ).fetchone()
    if prior_face_count + sum(count for _, count in new_clusters) > _PERSON_SUGGESTION_REVIEW_FACE_LIMIT:
        # Waiting for the next published generation is safer than omitting evidence.
        return
    cur.executemany("INSERT INTO person_suggestion_review_cluster VALUES (?, ?)", new_clusters)
    cur.execute(
        """UPDATE person_suggestion_review_state
           SET generation = (SELECT generation FROM person_suggestion_state WHERE id = 1), processed_generation = ?
           WHERE id = 1""",
        (state["processed_generation"],),
    )


def accept_person_suggestion_assignments(assignments: list[dict], *, record_history: bool = False):
    """Assign only the explicitly confirmed faces from current proposals."""
    if not isinstance(assignments, list) or not assignments:
        raise ValueError("Wähle mindestens einen Personenvorschlag aus.")
    normalized = []
    seen_clusters = set()
    for assignment in assignments:
        if not isinstance(assignment, dict):
            raise ValueError("Die Auswahl der Personenvorschläge ist ungültig.")
        person_id = assignment.get("person_id")
        cluster_id = assignment.get("cluster_id")
        token = assignment.get("proposal_token")
        scope = assignment.get("scope")
        face_ids = assignment.get("face_ids")
        if (
            not _valid_proposal_id(person_id)
            or not _valid_proposal_id(cluster_id)
            or not isinstance(token, str)
            or not token
            or scope not in ("preview", "detail")
            or not isinstance(face_ids, list)
            or not face_ids
            or not all(map(_valid_proposal_id, face_ids))
        ):
            raise ValueError("Bestätige eine konkrete Auswahl geprüfter Gesichter.")
        if cluster_id in seen_clusters or len(face_ids) != len(set(face_ids)):
            raise ValueError("Jedes Gesicht und jeder Vorschlag darf nur einmal bestätigt werden.")
        seen_clusters.add(cluster_id)
        normalized.append((person_id, cluster_id, token, scope, face_ids))

    with library_epoch_guard(interactive=True), closing(get_conn()) as conn, conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        state = _person_suggestion_generation(cur)
        changes = _changes_since_publication(cur, state)
        # Validate every selection before changing any assignment or generation.
        selections = []
        competitors_by_person = {}
        for person_id, cluster_id, token, scope, face_ids in normalized:
            row = _require_person_suggestion(cur, cluster_id, token, state, changes)
            eligible = json.loads(row["eligible_face_ids"])
            proof_ids = set(eligible)
            if len(proof_ids) != len(eligible):
                raise StalePersonSuggestionError()
            if scope == "preview":
                if row["proposal_kind"] == "hint":
                    raise StalePersonSuggestionError()
                eligible = eligible[:_PERSON_SUGGESTION_PREVIEW_LIMIT]
            if row["person_id"] != person_id or not set(face_ids).issubset(eligible):
                raise StalePersonSuggestionError()
            if (
                assignment_metadata_available(cur)
                and cur.execute(
                    """SELECT 1 FROM face_person_rejection
                   WHERE person_id = ? AND face_id IN (SELECT value FROM json_each(?)) LIMIT 1""",
                    (person_id, json.dumps(face_ids)),
                ).fetchone()
                is not None
            ):
                raise StalePersonSuggestionError()
            active_faces = cur.execute(
                f"""SELECT f.id, f.image_id, f.video_time_ms, {comparable_embedding()} AS embedding, {_CAPTURE_FIELDS}, {_FACE_BOX_FIELDS}
                    FROM face f JOIN image i ON i.id = f.image_id
                    WHERE f.cluster_id = ? AND f.review_status = ? ORDER BY f.id""",
                (cluster_id, FACE_REVIEW_STATUS_ACTIVE),
            ).fetchall()
            if len(active_faces) != row["face_count"] or not set(face_ids).issubset(
                face["id"] for face in active_faces
            ):
                raise StalePersonSuggestionError()
            _validate_person_proposal_proof(cur, row, active_faces, proof_ids)
            if state["continuing_review"] or changes is not None:
                if person_id not in competitors_by_person:
                    competitors_by_person[person_id] = (
                        _new_person_suggestion_competitors(cur, person_id)
                        if changes is None
                        else changes.competitors(cur, person_id)
                    )
                _validate_new_competing_evidence(cur, row, active_faces, competitors_by_person[person_id])
            selected_ids = set(face_ids)
            selections.extend((person_id, face) for face in active_faces if face["id"] in selected_ids)

        _validate_proposal_photo_choices(cur, selections)
        new_clusters = []

        def mutate():
            for person_id, cluster_id, _token, _scope, face_ids in normalized:
                new_cluster = _create_cluster_for_faces(cur, face_ids, person_id=person_id)
                new_clusters.append((new_cluster, len(face_ids)))
                record_assignment_provenance(cur, face_ids, "accepted")
                cur.execute("DELETE FROM cluster_person_suggestion WHERE cluster_id = ?", (cluster_id,))
                cur.execute("DELETE FROM cluster_review_suggestion WHERE cluster_id = ?", (cluster_id,))
            _delete_empty_clusters(cur)
            mark_persons_dirty_for_recluster(cur, [person_id for person_id, *_ in normalized])
            return len(normalized)

        selected = [face_id for *_, face_ids in normalized for face_id in face_ids]
        result = record_face_action(cur, selected, "accept_person_suggestions", mutate) if record_history else mutate()
        if changes is None:
            # Otherwise the next accept checks every change since publication again.
            _continue_person_suggestion_review(cur, state, new_clusters)
    invalidate_image_query_cache()
    return result
