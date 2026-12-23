"""Propose unnamed faces for named people by a vote of their nearest named faces.

A background pass compares every active unnamed face with all named faces in
chunked matrix products. A face is proposed for a person when its nearest face
of that person is at most ``MAX_DISTANCE`` away and at least ``MIN_VOTES`` of
its ``NEIGHBOURS`` nearest named faces belong to that person. Several faces of
one person from the same photo copy or burst count as one neighbour. The same
pass ranks each person's own faces from least to most typical.

The results are derived data. They are kept in memory, keyed by the library
epoch and the suggestion generation, and a copy is kept in a file outside the
library (``person_face_score_store``) so that the first pass after a restart can
reuse it when nothing it depends on changed. Only dismissals, which are human
decisions, are stored in the library, per face so that they survive regrouping.
Nothing here moves a face on its own: an assignment happens only when a person
accepts an explicit selection.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import threading
from collections import defaultdict
from contextlib import closing, contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime
from time import monotonic

import numpy as np

from ..db.errors import sqlite_is_busy
from ..db.schema import FACE_REVIEW_STATUS_ACTIVE, get_conn, sqlite_busy_timeout
from .assignment_review_metadata import assignment_metadata_available, record_assignment_provenance
from .background_pass import YieldingPass
from .capture_evidence import capture_evidence
from .comparable_embeddings import comparable_embedding, comparable_embedding_condition
from .face_action_history import record_face_action
from .library_epoch import get_library_epoch, library_epoch_guard
from . import person_face_score_index as score_index, person_face_score_store
from .person_mixed_groups import split_mixed_units
from .face_geometry import face_boxes_overlap
from .person_suggestions import (
    _named_photo_conflict,
    _same_photo_keys,
    _validate_proposal_photo_choices,
)
from .suggestion_inputs import cached_inputs, read_suggestion_inputs
from .storage import (
    _create_cluster_for_faces,
    _proposal_box,
    _valid_proposal_id,
    invalidate_image_query_cache,
    mark_persons_dirty_for_recluster,
)

NEIGHBOURS = 10
MIN_VOTES = 7
MAX_DISTANCE = 0.5
# A face about as close to another person is left for manual review.
MIN_MARGIN = 0.05
APPEARANCE_MODES = 8
PREVIEW_LIMIT = 6
MAX_ACCEPT_FACES = 5000
HISTORY_ACTION = "accept_person_batch"
_BURST_SECONDS = 3.0
# Candidates kept per face before merging copies and bursts into one vote. Equally
# similar references are taken and ordered by face id, so that a face's candidates
# do not depend on which other references exist (see person_face_score_index).
_CANDIDATES = 40
_CANDIDATE_ORDER = "similarity,face_id"
_QUERY_CHUNK = 1024
# Reads pause an incremental pass for at most this long in total (a full one: background_pass).
INCREMENTAL_MAX_PAUSE_SECONDS = 2.0
_MODE_ITERATIONS = 10
_ATYPICAL_DISTANCE = 0.45
# Groups of one person whose centres lie closer than this form one component.
# Fragments of the same person lie a median 0.115 (p75 0.17) apart.
_COMPONENT_LINK = 0.4
# A component this far from the person's core is treated as someone else. In a
# real library of 28 people, distinct people's centres were at least 0.66 apart
# (p1 0.78), while one person's group with a new beard in dim light lay 0.665
# from that person's core. The value errs towards missing lookalike siblings;
# a person photographed as a child and as an adult may still exceed it, so
# flagged groups are only listed, never moved.
FOREIGN_GROUP_DISTANCE = 0.7
FOREIGN_GROUP_MIN_FACES = 3
# A flagged group this close to another person's core is suggested for that person.
_SUGGEST_GROUP_DISTANCE = 0.4
FOREIGN_GROUP_REASON = "Gruppe passt nicht zu den übrigen Gesichtern"
# Faces of the core offered as references when nothing of a person is confirmed (#294-7).
CORE_REFERENCE_FACES = 12
# A named face outside every flagged group. Group ids of split-off sides are negative.
_NO_GROUP = int(np.iinfo(np.int64).min)

STALE_MESSAGE = "Die Vorschläge haben sich geändert. Lade sie neu und prüfe die Auswahl erneut."
OUTDATED_MESSAGE = (
    "Die Gesichter wurden inzwischen geändert. Sobald die Vorschläge aktualisiert sind, kannst du sie erneut prüfen."
)


class StalePersonBatchError(ValueError):
    """The reviewed batch no longer matches the published proposals or the library."""

    def __init__(self, message: str = STALE_MESSAGE):
        super().__init__(message)


@dataclass
class _References:
    """Named faces used as voters, sorted so that each person is contiguous."""

    vectors: np.ndarray
    person_index: np.ndarray
    persons: np.ndarray
    starts: np.ndarray
    groups: np.ndarray
    folders: np.ndarray
    dedupe_keys: np.ndarray
    face_ids: np.ndarray

    @classmethod
    def build(cls, vectors, person_ids, groups, folders, face_ids=None):
        persons, person_index = np.unique(person_ids, return_inverse=True)
        order = np.argsort(person_index, kind="stable")
        if not np.array_equal(order, np.arange(len(order))):
            raise ValueError("References must be sorted by person")
        starts = np.searchsorted(person_index, np.arange(len(persons)))
        groups = np.asarray(groups, dtype=np.int64)
        face_ids = np.arange(len(groups), dtype=np.int64) if face_ids is None else np.asarray(face_ids, dtype=np.int64)
        return cls(
            vectors,
            person_index.astype(np.int64),
            persons.astype(np.int64),
            starts,
            groups,
            np.asarray(folders, dtype=np.int64),
            groups * max(1, len(persons)) + person_index,
            face_ids,
        )


@dataclass
class _Votes:
    rows: np.ndarray
    person_max: np.ndarray
    votes: np.ndarray
    counted: np.ndarray
    kth_similarity: np.ndarray
    # Similarity of each row's last candidate.
    tau: np.ndarray


def _candidates(similarities, face_ids, width):
    """Each row's ``width`` most similar columns, ties broken by face id, most similar first.

    The choice and order depend only on (similarity, face id) of the columns, not on
    their positions, which shift when references are added or removed.
    """
    count = similarities.shape[1]
    if width < count:
        candidates = np.argpartition(similarities, count - width, axis=1)[:, count - width :]
        boundary = np.take_along_axis(similarities, candidates, axis=1).min(axis=1, initial=np.inf)
        # Rows with more equal values at the boundary than places left: take the lowest face ids.
        tied = np.flatnonzero((boundary > -1.5) & (np.count_nonzero(similarities >= boundary[:, None], axis=1) > width))
        for row in tied:
            above = np.flatnonzero(similarities[row] > boundary[row])
            equal = np.flatnonzero(similarities[row] == boundary[row])
            equal = equal[np.argsort(face_ids[equal], kind="stable")][: width - len(above)]
            candidates[row] = np.concatenate([above, equal])
    else:
        candidates = np.broadcast_to(np.arange(count), (len(similarities), count)).copy()
    candidate_similarity = np.take_along_axis(similarities, candidates, axis=1)
    order = np.lexsort((face_ids[candidates], -candidate_similarity), axis=1)
    return np.take_along_axis(candidates, order, axis=1), np.take_along_axis(candidate_similarity, order, axis=1)


def _vote(queries, refs, *, self_columns=None, query_groups=None, query_folders=None, min_similarity=None):
    """Count each query's nearest named faces per person, one vote per capture and person.

    Rows that cannot reach ``min_similarity`` are dropped early; ``rows``
    lists the query rows that remain.
    """
    count = len(refs.vectors)
    similarities = score_index.similarities(queries, refs.vectors)
    if self_columns is not None:
        own = np.flatnonzero(self_columns >= 0)
        similarities[own, self_columns[own]] = -2.0
    if query_groups is not None:
        similarities[query_groups[:, None] == refs.groups[None, :]] = -2.0
    if query_folders is not None:
        similarities[(query_folders[:, None] == refs.folders[None, :]) & (query_folders[:, None] >= 0)] = -2.0
    rows = np.arange(len(queries))
    if min_similarity is not None:
        rows = np.flatnonzero(similarities.max(axis=1, initial=-2.0) >= min_similarity)
        similarities = similarities[rows]
    size = len(rows)
    person_count = len(refs.persons)
    person_max = np.maximum.reduceat(similarities, refs.starts, axis=1) if size else np.empty((0, person_count))
    width = min(_CANDIDATES, count)
    candidates, candidate_similarity = _candidates(similarities, refs.face_ids, width)
    keys = refs.dedupe_keys[candidates]
    by_key = np.argsort(keys, axis=1, kind="stable")
    sorted_keys = np.take_along_axis(keys, by_key, axis=1)
    first_sorted = np.ones(sorted_keys.shape, dtype=bool)
    first_sorted[:, 1:] = sorted_keys[:, 1:] != sorted_keys[:, :-1]
    first = np.empty_like(first_sorted)
    np.put_along_axis(first, by_key, first_sorted, axis=1)
    valid = first & (candidate_similarity > -1.5)
    counted_mask = valid & (np.cumsum(valid, axis=1) <= NEIGHBOURS)
    persons = refs.person_index[candidates]
    flat = (np.arange(size)[:, None] * person_count + persons)[counted_mask]
    votes = np.bincount(flat, minlength=size * person_count).reshape(size, person_count)
    counted = counted_mask.sum(axis=1)
    kth = np.where(counted_mask, candidate_similarity, np.inf).min(axis=1, initial=np.inf)
    kth[counted < NEIGHBOURS] = -1.0
    tau = candidate_similarity[:, -1] if width else np.full(size, -2.0, dtype=np.float32)
    return _Votes(rows, person_max, votes, counted, kth, tau)


def _winners(result):
    """Return majority person index, its votes, distances and the closest other person."""
    size = len(result.rows)
    index = np.arange(size)
    best = np.argmax(result.votes + 1e-3 * result.person_max, axis=1) if size else np.zeros(0, dtype=np.int64)
    best_votes = result.votes[index, best]
    best_distance = 1.0 - result.person_max[index, best]
    others = result.person_max.copy()
    others[index, best] = -np.inf
    if others.shape[1] > 1:
        second = np.argmax(others, axis=1)
        second_distance = 1.0 - others[index, second]
    else:
        second = np.full(size, -1)
        second_distance = np.full(size, 2.0)
    return best, best_votes, best_distance, second, np.minimum(second_distance, 2.0)


def _qualifies(votes, distance, margin):
    return (votes >= MIN_VOTES) & (distance <= MAX_DISTANCE) & (margin >= MIN_MARGIN)


def _confidence(votes, counted, distance, margin):
    vote_quality = votes / np.maximum(counted, NEIGHBOURS)
    distance_quality = np.clip((MAX_DISTANCE - distance) / 0.3, 0, 1)
    margin_quality = np.clip(margin / 0.25, 0, 1)
    return np.round(0.5 * vote_quality + 0.3 * distance_quality + 0.2 * margin_quality, 4)


def _parse_vectors(blobs):
    """Normalize stored embeddings; return the valid positions and their vectors."""
    positions = [index for index, blob in enumerate(blobs) if isinstance(blob, bytes) and len(blob) == 2048]
    if not positions:
        return np.zeros(0, dtype=np.int64), np.zeros((0, 512), dtype=np.float32)
    matrix = np.frombuffer(b"".join(blobs[index] for index in positions), dtype=np.float32).reshape(-1, 512)
    norms = np.linalg.norm(matrix, axis=1)
    usable = np.isfinite(norms) & (norms > 1e-12)
    vectors = (matrix[usable] / norms[usable, None]).astype(np.float32, copy=False)
    return np.asarray(positions, dtype=np.int64)[usable], np.ascontiguousarray(vectors)


def _instant_seconds(evidence):
    instant = evidence.instant
    if instant is None:
        return None
    if instant.tzinfo is None:
        return False, (instant - datetime(1970, 1, 1)).total_seconds()
    return True, instant.timestamp()


def capture_groups(evidence):
    """Label photo copies and bursts so that each label counts as one capture."""
    parent = list(range(len(evidence)))

    def find(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(first, second):
        first, second = find(first), find(second)
        if first != second:
            parent[max(first, second)] = min(first, second)

    seen = {}
    timed = []
    for index, item in enumerate(evidence):
        for key in (("image", item.image_id), ("content", item.content_hash), ("visual", item.visual_hash)):
            if key[1] is not None:
                union(index, seen.setdefault(key, index))
        moment = _instant_seconds(item)
        if item.directory is not None and moment is not None:
            timed.append((item.directory, moment[0], moment[1], index))
    timed.sort()
    for previous, current in zip(timed, timed[1:]):
        if previous[:2] == current[:2] and current[2] - previous[2] <= _BURST_SECONDS:
            union(previous[3], current[3])
    return np.asarray([find(index) for index in range(len(evidence))], dtype=np.int64)


def appearance_modes(vectors, modes=APPEARANCE_MODES):
    """Return supported spherical k-means centres of one person's faces.

    Centres backed by fewer than max(3, 5 %) of the faces are dropped, so a few
    stray faces cannot define a typical appearance of their own.
    """
    count = len(vectors)
    if count == 0:
        return np.zeros((0, vectors.shape[1] if vectors.ndim == 2 else 512), dtype=np.float32)
    mean = vectors.mean(axis=0)
    norm = np.linalg.norm(mean)
    if count <= 2 or norm <= 1e-12:
        return (mean / max(norm, 1e-12))[None, :].astype(np.float32)
    random = np.random.default_rng(0)
    centres = [vectors[int(np.argmax(vectors @ (mean / norm)))]]
    closest = vectors @ centres[0]
    # About ten faces per centre: small people keep a single typical appearance.
    for _ in range(min(modes, max(1, count // 10)) - 1):
        weights = np.clip(1.0 - closest, 0, None) ** 2
        if weights.sum() <= 1e-9:
            break
        choice = int(random.choice(count, p=weights / weights.sum()))
        centres.append(vectors[choice])
        np.maximum(closest, vectors @ vectors[choice], out=closest)
    centres = np.vstack(centres)
    for _ in range(_MODE_ITERATIONS):
        assignment = np.argmax(vectors @ centres.T, axis=1)
        updated = centres.copy()
        for mode in range(len(centres)):
            members = vectors[assignment == mode]
            if len(members):
                total = members.sum(axis=0)
                length = np.linalg.norm(total)
                if length > 1e-12:
                    updated[mode] = total / length
        if np.allclose(updated, centres, atol=1e-5):
            break
        centres = updated
    assignment = np.argmax(vectors @ centres.T, axis=1)
    support = np.bincount(assignment, minlength=len(centres))
    supported = support >= max(3, int(np.ceil(0.05 * count)))
    if not supported.any():
        supported = support == support.max()
    return centres[supported].astype(np.float32)


@dataclass
class _Proposal:
    face_id: int
    image_id: int
    cluster_id: int | None
    person_id: int
    confidence: float
    distance: float
    votes: int
    neighbours: int
    margin: float
    kth_similarity: float
    # The crop the vote was computed for; a changed box means a changed vector.
    box: tuple = ()


@dataclass
class _Outlier:
    face_id: int
    image_id: int
    cluster_id: int | None
    score: float
    mode_distance: float
    agreement: float
    margin: float
    reason_code: str
    related_person_id: int | None
    suggested_person_id: int | None
    group_id: int | None = None
    distance_to_core: float | None = None


@dataclass
class _ForeignGroup:
    """A coherent component of a person's faces far away from the person's core."""

    group_id: int
    faces: list[tuple[int, int]]
    distance_to_core: float
    core_face_count: int
    nearest_other_person_id: int | None = None
    nearest_other_distance: float | None = None
    suggested_person_id: int | None = None


@dataclass
class _Core:
    """The faces a person's flagged groups were compared with, as chosen without a human."""

    face_count: int
    # Whether a confirmed reference decided the choice; otherwise the largest component won.
    confirmed: bool
    # Up to ``CORE_REFERENCE_FACES`` core faces closest to the core's centre: (face id, image id).
    preview: list[tuple[int, int]]


class _OutlierJob:
    """What ranking the outliers of a published snapshot still needs (two-phase publication)."""

    def __init__(self, named, refs, columns):
        self.named, self.refs, self.columns = named, refs, columns

    def run(self, can_continue):
        return _rank_outliers(self.named, self.refs, self.columns, can_continue)


@dataclass
class _Snapshot:
    epoch: str
    generation: int
    proposals: dict[int, list[_Proposal]]
    digests: dict[int, str]
    # None while the outliers of a published snapshot are still being ranked.
    outliers: dict[int, list[_Outlier]] | None
    stats: dict
    foreign_groups: dict[int, list[_ForeignGroup]] = field(default_factory=dict)
    # Every voting named face as scored: face id -> (person, reference, box, vector space).
    named: dict[int, tuple] = field(default_factory=dict)
    # Digest of the inputs it was scored from (see suggestion_inputs).
    inputs: int | None = None
    # What the next pass needs to rescore only affected faces (person_face_score_index).
    index: score_index.ScoreIndex | None = field(default=None, compare=False, repr=False)
    # Persons with flagged groups: the core they were compared with.
    cores: dict[int, _Core] = field(default_factory=dict)
    # Independent captures (copies and bursts once) that can vote for each person.
    reference_captures: dict[int, int] = field(default_factory=dict)
    # Ranks the outliers while ``outliers`` is None.
    outlier_job: _OutlierJob | None = field(default=None, compare=False, repr=False)

    def proposal(self, person_id, face_id):
        return self._index.get((person_id, face_id))

    def __post_init__(self):
        self._index = {(person_id, item.face_id): item for person_id, items in self.proposals.items() for item in items}


_state_lock = threading.Lock()
_snapshot: _Snapshot | None = None
_face_work: dict[object, tuple[str, str]] = {}
logger = logging.getLogger("face_manager.person_face_scoring")


def _current_snapshot(epoch=None) -> _Snapshot | None:
    epoch = epoch or get_library_epoch()
    with _state_lock:
        snapshot = _snapshot
    return snapshot if snapshot is not None and snapshot.epoch == epoch else None


@contextmanager
def _face_work_phase(epoch: str, phase: str):
    token = object()
    with _state_lock:
        _face_work[token] = (epoch, phase)
    try:
        yield
    finally:
        with _state_lock:
            del _face_work[token]


def read_face_suggestion_work(epoch: str, desired_generation: int) -> dict[str, str]:
    """Describe the face proposal and ranking stages without reading face data."""
    with _state_lock:
        snapshot = _snapshot
        phases = {phase for work_epoch, phase in _face_work.values() if work_epoch == epoch}
    if snapshot is not None and snapshot.epoch != epoch:
        snapshot = None
    batch_pending = snapshot is None or snapshot.generation < desired_generation
    ranking_pending = snapshot is not None and snapshot.outliers is None
    return {
        "batch": "running" if "scoring" in phases else "waiting" if batch_pending else "idle",
        "outliers": "running" if "ranking" in phases else "waiting" if ranking_pending else "idle",
    }


def person_face_scores_published() -> bool:
    """Whether scores for the current library exist, even if they are older than its last change."""
    return _current_snapshot() is not None


def reset_person_face_scores() -> None:
    """Forget published scores, for example in tests or after replacing a library."""
    global _snapshot
    with _state_lock:
        _snapshot = None


def _generation(conn) -> int:
    return int(conn.execute("SELECT generation FROM person_suggestion_state WHERE id = 1").fetchone()[0])


def _table_exists(conn, name) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def _digest(person_id, face_ids) -> str:
    payload = f"{person_id}:" + ",".join(map(str, sorted(face_ids)))
    return hashlib.blake2b(payload.encode(), digest_size=8).hexdigest()


def _token(epoch, person_id, digest) -> str:
    return f"{epoch}.{person_id}.{digest}"


@dataclass
class _Named:
    face_ids: np.ndarray
    image_ids: np.ndarray
    cluster_ids: list
    person_ids: np.ndarray
    vectors: np.ndarray
    groups: np.ndarray
    folders: np.ndarray
    is_reference: np.ndarray
    rejections: set
    photo_boxes: dict
    trusted: np.ndarray
    fingerprints: dict = field(default_factory=dict)
    core: np.ndarray = None
    group_ids: np.ndarray = None
    group_distances: dict = field(default_factory=dict)
    cores: dict = field(default_factory=dict)


def _rejects_label(conn) -> str:
    """SQL for a named face whose person a reviewer ruled out for it; such a face does not vote."""
    if not assignment_metadata_available(conn):
        return "0"
    return """EXISTS(SELECT 1 FROM face_person_rejection r
                     WHERE r.face_id = f.id AND r.person_id = c.person_id)"""


def _fingerprint(row) -> tuple:
    """What decides how a named face votes, apart from its vector, which follows its box and space."""
    return (
        int(row["person_id"]),
        not row["rejects_label"],
        row["bbox_x"],
        row["bbox_y"],
        row["bbox_w"],
        row["bbox_h"],
        row["embedding_space"],
    )


def _load_named(conn, can_continue):
    """Load every active named face with a comparable vector, sorted by person."""
    with_metadata = assignment_metadata_available(conn)
    trust = "m.trusted_person_id" if with_metadata else "NULL"
    join = "LEFT JOIN face_assignment_metadata m ON m.face_id = f.id" if with_metadata else ""
    cursor = conn.execute(
        f"""
        SELECT f.id, f.image_id, f.video_time_ms, f.cluster_id, c.person_id, {comparable_embedding()} AS embedding,
               i.content_hash, i.visual_hash, i.directory, i.captured_at, i.captured_at_utc,
               i.capture_time_source, f.bbox_x, f.bbox_y, f.bbox_w, f.bbox_h, f.embedding_space,
               {trust} AS trusted_person_id, {_rejects_label(conn)} AS rejects_label
        FROM face f JOIN cluster c ON c.id = f.cluster_id JOIN image i ON i.id = f.image_id
        {join}
        WHERE f.review_status = ? AND c.person_id IS NOT NULL
        ORDER BY c.person_id, f.id
    """,
        (FACE_REVIEW_STATUS_ACTIVE,),
    )
    rows = []
    while True:
        if not can_continue():
            return None
        part = cursor.fetchmany(2048)
        if not part:
            break
        rows.extend(part)
    photo_boxes = defaultdict(list)
    for row in rows:
        box = _proposal_box(row)
        if box is not None:
            for key in _same_photo_keys(row):
                photo_boxes[key].append((row["person_id"], row["trusted_person_id"], box))
    positions, vectors = _parse_vectors([row["embedding"] for row in rows])
    rows = [rows[index] for index in positions]
    evidence = [capture_evidence(row) for row in rows]
    folder_ids = {}
    folders = np.asarray(
        [folder_ids.setdefault(item.directory, len(folder_ids)) if item.directory else -1 for item in evidence],
        dtype=np.int64,
    )
    return _Named(
        face_ids=np.asarray([row["id"] for row in rows], dtype=np.int64),
        image_ids=np.asarray([row["image_id"] for row in rows], dtype=np.int64),
        cluster_ids=[row["cluster_id"] for row in rows],
        person_ids=np.asarray([row["person_id"] for row in rows], dtype=np.int64),
        vectors=vectors,
        groups=capture_groups(evidence),
        folders=folders,
        is_reference=np.asarray([not row["rejects_label"] for row in rows], dtype=bool),
        rejections=set(),
        photo_boxes=photo_boxes,
        trusted=np.asarray([row["trusted_person_id"] == row["person_id"] for row in rows], dtype=bool),
        fingerprints={int(row["id"]): _fingerprint(row) for row in rows},
    )


def _references(named):
    """Build voters; faces outside their person's core vote for a stand-in (-person id)."""
    labels = named.person_ids if named.core is None else np.where(named.core, named.person_ids, -named.person_ids)
    rows = np.flatnonzero(named.is_reference)
    rows = rows[np.argsort(labels[rows], kind="stable")]
    refs = _References.build(
        named.vectors[rows],
        labels[rows],
        named.groups[rows],
        named.folders[rows],
        named.face_ids[rows],
    )
    columns = np.full(len(named.face_ids), -1, dtype=np.int64)
    columns[rows] = np.arange(len(rows))
    return refs, columns


def _exclusions(conn):
    """Return human decisions that rule out a face for a person."""
    excluded = set()
    separations = []
    if assignment_metadata_available(conn):
        excluded.update(conn.execute("SELECT face_id, person_id FROM face_person_rejection").fetchall())
        if _table_exists(conn, "face_pair_separation"):
            separations = conn.execute("SELECT first_face_id, second_face_id FROM face_pair_separation").fetchall()
    if _table_exists(conn, "person_batch_dismissal"):
        excluded.update(conn.execute("SELECT face_id, person_id FROM person_batch_dismissal").fetchall())
    for row in conn.execute(
        "SELECT person_id, eligible_face_ids FROM cluster_person_suggestion WHERE status = 'dismissed'"
    ):
        try:
            face_ids = json.loads(row[1] or "[]")
        except ValueError:
            continue
        excluded.update((face_id, row[0]) for face_id in face_ids if isinstance(face_id, int))
    return {tuple(item) for item in excluded}, [tuple(pair) for pair in separations]


def _score_unnamed(conn, refs, can_continue, log=None, select=None, face_ids=None):
    """Stream unnamed faces in chunks and keep those that pass the vote.

    ``select(face_ids, vectors)``, if given, returns a mask of the rows of a
    chunk to vote; ``face_ids`` limits the stream to those faces. ``log``
    records what each vote depended on (``person_face_score_index.VoteLog``).
    """
    only = "AND f.id IN (SELECT value FROM json_each(?))" if face_ids is not None else ""
    cursor = conn.execute(
        f"""
        SELECT f.id, f.image_id, f.video_time_ms, f.cluster_id, {comparable_embedding()} AS embedding,
               i.content_hash, i.visual_hash, f.bbox_x, f.bbox_y, f.bbox_w, f.bbox_h
        FROM face f JOIN image i ON i.id = f.image_id LEFT JOIN cluster c ON c.id = f.cluster_id
        WHERE f.review_status = ? AND c.person_id IS NULL {only}
    """,
        (FACE_REVIEW_STATUS_ACTIVE,) + ((_json_ids(face_ids),) if face_ids is not None else ()),
    )
    proposals = []
    scored = 0
    while True:
        if not can_continue():
            return None
        rows = cursor.fetchmany(_QUERY_CHUNK)
        if not rows:
            return proposals, scored
        positions, vectors = _parse_vectors([row["embedding"] for row in rows])
        scored += len(positions)
        if select is not None and len(positions):
            chosen = np.flatnonzero(select(np.asarray([rows[index]["id"] for index in positions], np.int64), vectors))
            positions, vectors = positions[chosen], vectors[chosen]
        if not len(positions):
            continue
        result = _vote(vectors, refs, min_similarity=1.0 - MAX_DISTANCE)
        best, votes, distance, _second, second_distance = _winners(result)
        if log is not None:
            log.add([rows[index]["id"] for index in positions], result.rows, result, best, refs.persons)
        margin = second_distance - distance
        confidence = _confidence(votes, result.counted, distance, margin)
        # A stand-in winner means the face resembles a group that does not fit its person.
        for local in np.flatnonzero(_qualifies(votes, distance, margin) & (refs.persons[best] > 0)):
            row = rows[positions[result.rows[local]]]
            proposals.append(
                (
                    row,
                    _Proposal(
                        face_id=int(row["id"]),
                        image_id=int(row["image_id"]),
                        cluster_id=row["cluster_id"],
                        person_id=int(refs.persons[best[local]]),
                        confidence=float(confidence[local]),
                        distance=round(float(distance[local]), 4),
                        votes=int(votes[local]),
                        neighbours=int(result.counted[local]),
                        margin=round(float(margin[local]), 4),
                        kth_similarity=float(result.kth_similarity[local]),
                        box=_box(row),
                    ),
                )
            )


def _box(row) -> tuple:
    return row["bbox_x"], row["bbox_y"], row["bbox_w"], row["bbox_h"]


def _respect_decisions(candidates, named, excluded, separations):
    """Drop proposals that contradict a rejection, dismissal, separation or photo."""
    kept = [(row, item) for row, item in candidates if (item.face_id, item.person_id) not in excluded]
    named_person = dict(zip(named.face_ids.tolist(), named.person_ids.tolist()))
    proposed = {item.face_id: item.person_id for _, item in kept}
    dropped = set()
    for first, second in separations:
        for face_id, other in ((first, second), (second, first)):
            person_id = proposed.get(face_id)
            if person_id is not None and person_id in (named_person.get(other), proposed.get(other)):
                dropped.add(face_id)
    by_photo = defaultdict(list)
    for row, item in kept:
        box = _proposal_box(row)
        if box is None:
            continue
        for key in _same_photo_keys(row):
            if any(
                _named_photo_conflict(item.person_id, other_person, other_trusted, face_boxes_overlap(box, other_box))
                for other_person, other_trusted, other_box in named.photo_boxes.get(key, ())
            ):
                dropped.add(item.face_id)
            for other_id, other_box in by_photo[item.person_id, key]:
                if other_id != item.face_id and not face_boxes_overlap(box, other_box):
                    dropped.update((item.face_id, other_id))
            by_photo[item.person_id, key].append((item.face_id, box))
    return [item for _, item in kept if item.face_id not in dropped]


def _unit_centroids(vectors, keys):
    """Return the unique keys and the normalized centre of each key's vectors."""
    units, inverse = np.unique(keys, return_inverse=True)
    order = np.argsort(inverse, kind="stable")
    sums = np.add.reduceat(vectors[order].astype(np.float64), np.searchsorted(inverse[order], np.arange(len(units))))
    norms = np.linalg.norm(sums, axis=1, keepdims=True)
    return units, inverse, (sums / np.maximum(norms, 1e-12)).astype(np.float32)


def _linked_components(centroids, link):
    """Single-linkage components of centres closer than ``link``, labelled by their lowest index.

    Each centre repeatedly takes the lowest label among its close centres;
    pointer jumping keeps the number of rounds small.
    """
    count = len(centroids)
    labels = np.arange(count)
    while True:
        lowest = labels.copy()
        for start in range(0, count, 1024):
            close = centroids[start : start + 1024] @ centroids.T >= 1.0 - link
            lowest[start : start + 1024] = np.where(close, labels[None, :], count).min(axis=1)
        while not np.array_equal(lowest[lowest], lowest):
            lowest = lowest[lowest]
        if np.array_equal(lowest, labels):
            return labels
        labels = lowest


def _normalized(vector):
    return vector / max(float(np.linalg.norm(vector)), 1e-12)


def _detect_foreign_groups(named, can_continue, *, split_units=True):
    """Split each person's faces into a core and components that look like someone else.

    First a group that holds two clearly separate sets of faces is split in two
    (``person_mixed_groups``; ``split_units=False`` skips that, for comparisons).
    Groups closer than ``_COMPONENT_LINK`` form a component. The core is the
    component with trusted examples, otherwise the one with most independent
    captures. Components closer than ``FOREIGN_GROUP_DISTANCE`` to the core join
    it; larger ones extend it further. The rest leave the core so they cannot
    vouch for themselves, and those with ``FOREIGN_GROUP_MIN_FACES`` faces or
    more are reported as foreign groups. For persons with such groups,
    ``named.cores`` records the core they were compared with.
    """
    named.core = np.ones(len(named.face_ids), dtype=bool)
    named.group_ids = np.full(len(named.face_ids), _NO_GROUP, dtype=np.int64)
    named.group_distances = {}
    named.cores = {}
    cluster_keys = np.asarray([-1 if value is None else value for value in named.cluster_ids], dtype=np.int64)
    if split_units:
        cluster_keys = split_mixed_units(
            cluster_keys,
            named.face_ids,
            named.vectors,
            named.trusted,
            min_faces=FOREIGN_GROUP_MIN_FACES,
            can_continue=can_continue,
        )
        if cluster_keys is None:
            return None
    groups = {}
    core_centres = {}
    for person_id in np.unique(named.person_ids):
        if not can_continue():
            return None
        rows = np.flatnonzero(named.person_ids == person_id)
        units, inverse, centroids = _unit_centroids(named.vectors[rows], cluster_keys[rows])
        labels = _linked_components(centroids, _COMPONENT_LINK)[inverse]
        components = []
        for label in np.unique(labels):
            members = rows[labels == label]
            components.append(
                {
                    "rows": members,
                    "centre": _normalized(named.vectors[members].sum(axis=0)),
                    "weight": (bool(named.trusted[members].any()), len(np.unique(named.groups[members])), len(members)),
                }
            )
        components.sort(key=lambda item: item["weight"], reverse=True)
        core = [components[0]]
        bridges = [components[0]["centre"]]
        remaining = components[1:]
        while True:
            for component in remaining:
                component["distance"] = 1.0 - float(np.max(np.vstack(bridges) @ component["centre"]))
            joining = [component for component in remaining if component["distance"] < FOREIGN_GROUP_DISTANCE]
            if not joining:
                break
            core.extend(joining)
            # Only substantial components extend the core; a stray face is too noisy to bridge.
            bridges.extend(item["centre"] for item in joining if len(item["rows"]) >= FOREIGN_GROUP_MIN_FACES)
            remaining = [component for component in remaining if component["distance"] >= FOREIGN_GROUP_DISTANCE]
        core_rows = np.concatenate([component["rows"] for component in core])
        core_centres[int(person_id)] = _normalized(named.vectors[core_rows].sum(axis=0))
        if any(len(component["rows"]) >= FOREIGN_GROUP_MIN_FACES for component in remaining):
            central = core_rows[np.argsort(-(named.vectors[core_rows] @ core_centres[int(person_id)]), kind="stable")]
            named.cores[int(person_id)] = _Core(
                face_count=int(len(core_rows)),
                confirmed=bool(named.trusted[core_rows].any()),
                preview=[
                    (int(named.face_ids[row]), int(named.image_ids[row])) for row in central[:CORE_REFERENCE_FACES]
                ],
            )
        for component in remaining:
            members = component["rows"]
            named.core[members] = False
            if len(members) < FOREIGN_GROUP_MIN_FACES:
                continue
            group_id = int(cluster_keys[members].min())
            named.group_ids[members] = group_id
            named.group_distances[group_id] = component["distance"]
            order = members[np.argsort(-(named.vectors[members] @ component["centre"]), kind="stable")]
            groups.setdefault(int(person_id), []).append(
                (
                    _ForeignGroup(
                        group_id=group_id,
                        faces=[(int(named.face_ids[row]), int(named.image_ids[row])) for row in order],
                        distance_to_core=round(component["distance"], 4),
                        core_face_count=int(len(core_rows)),
                    ),
                    component["centre"],
                )
            )
    result = {}
    for person_id, items in groups.items():
        others = [(other_id, centre) for other_id, centre in core_centres.items() if other_id != person_id]
        for group, centre in items:
            if others:
                distances = [1.0 - float(other_centre @ centre) for _, other_centre in others]
                nearest = int(np.argmin(distances))
                group.nearest_other_person_id = others[nearest][0]
                group.nearest_other_distance = round(distances[nearest], 4)
                if distances[nearest] <= _SUGGEST_GROUP_DISTANCE:
                    group.suggested_person_id = others[nearest][0]
        result[person_id] = sorted(
            (group for group, _ in items),
            key=lambda group: (-len(group.faces), -group.distance_to_core),
        )
    return result


def _rank_outliers(named, refs, columns, can_continue):
    """Score each named face by how little it resembles the rest of its person."""
    # Only core faces define a person's typical appearance and count as agreeing neighbours.
    modes = {}
    real = refs.persons > 0
    for index, person_id in enumerate(refs.persons):
        if person_id <= 0:
            continue
        stop = refs.starts[index + 1] if index + 1 < len(refs.starts) else len(refs.vectors)
        modes[int(person_id)] = appearance_modes(refs.vectors[refs.starts[index] : stop])
        if not can_continue():
            return None
    position = {int(person_id): index for index, person_id in enumerate(refs.persons)}
    outliers = defaultdict(list)
    for start in range(0, len(named.face_ids), _QUERY_CHUNK):
        if not can_continue():
            return None
        stop = min(start + _QUERY_CHUNK, len(named.face_ids))
        vectors = named.vectors[start:stop]
        result = _vote(vectors, refs, self_columns=columns[start:stop], query_groups=named.groups[start:stop])
        best, votes, best_distance, _second, _ = _winners(result)
        for local in range(stop - start):
            face = start + local
            person_id = int(named.person_ids[face])
            own = position.get(person_id)
            centres = modes.get(person_id)
            mode_distance = (
                1.0 - float(np.max(centres @ vectors[local])) if centres is not None and len(centres) else 1.0
            )
            counted = int(result.counted[local])
            own_votes = int(result.votes[local, own]) if own is not None else 0
            agreement = own_votes / counted if counted else 0.0
            own_distance = 1.0 - float(result.person_max[local, own]) if own is not None else 2.0
            others = np.where(real, result.person_max[local], -np.inf)
            if own is not None:
                others[own] = -np.inf
            nearest_other = int(np.argmax(others)) if np.isfinite(others).any() else None
            other_distance = 1.0 - float(others[nearest_other]) if nearest_other is not None else 2.0
            margin = float(np.clip(other_distance - min(own_distance, 2.0), -2.0, 2.0))
            winner = int(best[local])
            suggested = None
            # The same rule as for unnamed faces, measured against the face's own person.
            if (
                winner != own
                and refs.persons[winner] > 0
                and _qualifies(votes[local], best_distance[local], min(own_distance, 2.0) - best_distance[local])
                and (int(named.face_ids[face]), int(refs.persons[winner])) not in named.rejections
            ):
                suggested = int(refs.persons[winner])
            # Neighbour evidence dominates; distance from the typical appearance breaks ties
            # among faces whose neighbours all agree, such as rare angles.
            score = (
                0.25 * min(max(mode_distance, 0.0) / 0.8, 1.0)
                + 0.45 * (1.0 - agreement)
                + 0.30 * min(max((0.2 - margin) / 0.4, 0.0), 1.0)
            )
            related = int(refs.persons[nearest_other]) if nearest_other is not None and other_distance < 2.0 else None
            group_id = (
                int(named.group_ids[face])
                if named.group_ids is not None and named.group_ids[face] != _NO_GROUP
                else None
            )
            core_distance = named.group_distances.get(group_id) if group_id is not None else None
            if core_distance is not None:
                # The whole group looks like someone else; rank it above single doubtful faces.
                score = max(score, 0.8 + 0.2 * min(max((core_distance - FOREIGN_GROUP_DISTANCE) / 0.3, 0.0), 1.0))
                reason = "foreign_group"
                if suggested is not None:
                    related = suggested
            elif suggested is not None:
                reason, related = "other_person", suggested
            elif margin < 0 and related is not None:
                reason = "closer_to_other"
            elif mode_distance >= _ATYPICAL_DISTANCE:
                reason = "atypical"
            elif agreement < 0.5:
                reason = "few_similar"
            else:
                reason = "typical"
            outliers[person_id].append(
                _Outlier(
                    face_id=int(named.face_ids[face]),
                    image_id=int(named.image_ids[face]),
                    cluster_id=named.cluster_ids[face],
                    score=round(float(score), 4),
                    mode_distance=round(mode_distance, 4),
                    agreement=round(agreement, 4),
                    margin=round(margin, 4),
                    reason_code=reason,
                    related_person_id=related,
                    suggested_person_id=suggested,
                    group_id=group_id,
                    distance_to_core=None if core_distance is None else round(core_distance, 4),
                )
            )
    for items in outliers.values():
        items.sort(key=lambda item: (-item.score, item.face_id))
    return dict(outliers)


@dataclass
class _Prepared:
    """The named side of a pass: the same for a full and an incremental one."""

    named: _Named
    excluded: set
    separations: list
    foreign_groups: dict
    refs: _References = None
    columns: np.ndarray = None


def _prepare(conn, can_continue):
    named = _load_named(conn, can_continue)
    if named is None:
        return None
    excluded, separations = _exclusions(conn)
    named.rejections = excluded
    foreign_groups = _detect_foreign_groups(named, can_continue)
    if foreign_groups is None:
        return None
    prepared = _Prepared(named, excluded, separations, foreign_groups)
    if (named.is_reference & named.core).any():
        prepared.refs, prepared.columns = _references(named)
    return prepared


def _empty_snapshot(conn, generation, epoch):
    conn.rollback()
    return _Snapshot(epoch, generation, {}, {}, {}, {"named_faces": 0, "scored_faces": 0, "seconds": 0.0})


def _complete(snapshot, can_continue):
    """Rank the outliers of ``snapshot`` in place, if still pending; False if the pass stopped."""
    if snapshot.outliers is not None:
        return True
    outliers = snapshot.outlier_job.run(can_continue)
    if outliers is None:
        return False
    snapshot.outliers, snapshot.outlier_job = outliers, None
    return True


def _named_exclusions(prepared) -> frozenset:
    """The decisions the outlier ranking reads: those about named faces."""
    named_ids = set(prepared.named.face_ids.tolist())
    return frozenset(pair for pair in prepared.excluded if pair[0] in named_ids)


def _reference_captures(refs) -> dict[int, int]:
    """Per person, how many independent captures (copies and bursts once) can vote for them."""
    keys, first = np.unique(refs.dedupe_keys, return_index=True)
    owners = refs.persons[refs.person_index[first]]
    people, counts = np.unique(owners[owners > 0], return_counts=True)
    return {int(person): int(count) for person, count in zip(people, counts)}


def _compute(conn, can_continue, generation, epoch, clock):
    """Score one generation inside the caller's read transaction, then release it.

    The outliers are not ranked yet (``outlier_job``): the proposals can be
    published first. ``_complete`` ranks them.
    """
    started = clock()
    prepared = _prepare(conn, can_continue)
    if prepared is None:
        return None
    if prepared.refs is None:
        return _empty_snapshot(conn, generation, epoch)
    log = score_index.VoteLog()
    scored = _score_unnamed(conn, prepared.refs, can_continue, log=log)
    if scored is None:
        return None
    # Everything below works on memory only; end the read snapshot early.
    conn.rollback()
    candidates, _scored_count = scored
    index = score_index.ScoreIndex(
        score_index.ReferenceSet.build(prepared.named, prepared.refs, prepared.columns),
        log.votes(),
        {item.face_id: (row, item) for row, item in candidates},
        _named_exclusions(prepared),
    )
    return _finish(prepared, index, None, can_continue, generation, epoch, clock, started, mode="full")


def _finish(prepared, index, outliers, can_continue, generation, epoch, clock, started, *, mode):
    """Apply decisions to the scored candidates and build the snapshot.

    Without ``outliers`` (None) the snapshot carries the job that ranks them.
    """
    named, refs, foreign_groups = prepared.named, prepared.refs, prepared.foreign_groups
    candidates = [index.candidates[face_id] for face_id in sorted(index.candidates)]
    proposals = defaultdict(list)
    for item in _respect_decisions(candidates, named, prepared.excluded, prepared.separations):
        proposals[item.person_id].append(item)
    for items in proposals.values():
        items.sort(key=lambda item: (-item.confidence, item.distance, item.face_id))
    digests = {
        person_id: _digest(person_id, [item.face_id for item in items]) for person_id, items in proposals.items()
    }
    stats = {
        "named_faces": int(len(refs.vectors)),
        "scored_faces": len(index.queries),
        "proposed_faces": sum(map(len, proposals.values())),
        "persons": len(proposals),
        "seconds": round(clock() - started, 3),
    }
    stats["foreign_groups"] = sum(map(len, foreign_groups.values()))
    stats["foreign_faces"] = sum(len(group.faces) for items in foreign_groups.values() for group in items)
    stats["mode"] = mode
    if mode != "full":
        stats["rescored_faces"] = index.rescored
    return _Snapshot(
        epoch,
        generation,
        dict(proposals),
        digests,
        outliers,
        stats,
        foreign_groups=foreign_groups,
        named=named.fingerprints,
        index=index,
        cores=named.cores,
        reference_captures=_reference_captures(refs),
        outlier_job=None if outliers is not None else _OutlierJob(named, refs, prepared.columns),
    )


def _compute_incremental(conn, previous, plan, inputs, can_continue, generation, epoch, clock, *, release=True):
    """Like ``_compute``, but vote only the unnamed faces ``plan`` and the changed references can affect.

    Falls back to voting every unnamed face (with the named side already loaded)
    when too many references changed. With ``release=False`` the read
    transaction stays open, for a verifying full pass on the same snapshot.
    """
    started = clock()
    prepared = _prepare(conn, can_continue)
    if prepared is None:
        return None
    if prepared.refs is None:
        return _empty_snapshot(conn, generation, epoch)
    old = plan.index
    references = score_index.ReferenceSet.build(prepared.named, prepared.refs, prepared.columns)
    changes = score_index.changed_references(old.references, references, _CANDIDATES)
    log = score_index.VoteLog()
    min_similarity = 1.0 - MAX_DISTANCE
    if changes is None:
        mode = "full"
        scored = _score_unnamed(conn, prepared.refs, can_continue, log=log)
    elif len(changes):
        mode = "incremental"

        def select(face_ids, vectors):
            return score_index.affected_rows(old.queries, face_ids, vectors, plan.changed, changes, min_similarity)

        scored = _score_unnamed(conn, prepared.refs, can_continue, log=log, select=select)
    else:
        mode = "incremental"
        scored = (
            _score_unnamed(conn, prepared.refs, can_continue, log=log, face_ids=plan.changed.tolist())
            if len(plan.changed)
            else ([], 0)
        )
    if scored is None:
        return None
    if release:
        conn.rollback()
    added, _scored_count = scored
    votes = log.votes()
    if mode == "full":
        queries, candidates = votes, {item.face_id: (row, item) for row, item in added}
    else:
        dropped = np.union1d(np.union1d(plan.removed, plan.changed), votes.face_ids)
        queries = score_index.QueryVotes.concatenate([old.queries.without(dropped), votes])
        candidates = score_index.merge_candidates(old.candidates, dropped.tolist(), added, plan.regrouped)
    index = score_index.ScoreIndex(references, queries, candidates, _named_exclusions(prepared), rescored=log.rescored)
    outliers = None
    # Outliers depend on the named faces and the decisions about them only.
    if (
        mode != "full"
        and previous.outliers is not None
        and old.named_inputs == inputs.named
        and old.named_exclusions == index.named_exclusions
    ):
        outliers = previous.outliers
    return _finish(prepared, index, outliers, can_continue, generation, epoch, clock, started, mode=mode)


def next_pass_is_incremental() -> bool:
    """Cheap guess whether the next pass can rescore only affected faces (published index, same settings)."""
    snapshot = _current_snapshot()
    index = snapshot.index if snapshot is not None else None
    if index is None or not index.complete:
        return False
    inputs = cached_inputs()
    return inputs is None or inputs.settings == index.settings


def _score(read, current, inputs, can_continue, generation, epoch, clock):
    """Score incrementally from ``current`` when possible, otherwise in full."""
    plan = score_index.plan_incremental(current.index if current is not None else None, inputs)
    if plan is None:
        snapshot = _compute(read, can_continue, generation, epoch, clock)
    else:
        verify = score_index.verify_enabled()
        snapshot = _compute_incremental(
            read, current, plan, inputs, can_continue, generation, epoch, clock, release=not verify
        )
        if verify and snapshot is not None and snapshot.stats.get("mode") == "incremental":
            # Compared whole, so published whole: verification is a debugging aid.
            if _complete(snapshot, can_continue):
                _verify(read, snapshot, can_continue, generation, epoch, clock)
            else:
                read.rollback()
                snapshot = None
        elif verify:
            read.rollback()
    if snapshot is not None and snapshot.index is not None:
        snapshot.index.attach(inputs)
    return snapshot


def _verify(read, snapshot, can_continue, generation, epoch, clock):
    """Debug aid: compare an incremental result with a full pass on the same read snapshot."""
    started = monotonic()
    reference = _compute(read, can_continue, generation, epoch, clock)
    if reference is not None and not _complete(reference, can_continue):
        reference = None
    if reference is None:
        read.rollback()
        logger.info("Incremental face scores of generation %s not verified: pass stopped", generation)
        return
    differences = score_index.snapshot_differences(snapshot, reference)
    if differences:
        logger.error(
            "Incremental face scores of generation %s differ from a full pass: %s", generation, "; ".join(differences)
        )
    else:
        logger.info(
            "Incremental face scores of generation %s verified (%d of %d faces rescored, full pass %.1f s)",
            generation,
            snapshot.stats.get("rescored_faces", 0),
            snapshot.stats.get("scored_faces", 0),
            monotonic() - started,
        )


def refresh_person_face_scores(
    can_publish=None, *, may_continue=None, may_progress=None, clock=None, on_proposals=None
) -> bool:
    """Score the current generation once and publish the result unless a newer one is out.

    Changes made while the pass runs do not discard it: a published snapshot of
    an older generation stays reviewable (see ``accept_person_batch``) and the
    next pass scores the newer generation. Only a replaced library stops it.
    With ``may_continue`` the pass yields to foreground work as described in
    ``YieldingPass``; without it the pass only runs while ``can_publish`` holds.

    Publication has two phases: the proposals and flagged groups first, with
    the outliers pending, then the ranked outliers (``on_proposals`` runs in
    between, for example to tell waiting views). A pass stopped in between
    leaves the outliers pending; the next call ranks them. Only a complete
    snapshot is stored for the next start.
    """
    clock = clock or monotonic
    if may_continue is None and can_publish is not None and not can_publish():
        return False
    epoch = get_library_epoch()
    # A pass that rescores only affected faces takes seconds; someone who just decided waits for it.
    can_continue = YieldingPass(
        can_publish,
        may_continue,
        may_progress=may_progress,
        obsolete=lambda: epoch != get_library_epoch(),
        max_pause_seconds=INCREMENTAL_MAX_PAUSE_SECONDS if next_pass_is_incremental() else None,
    )
    started = monotonic()
    with closing(get_conn()) as read:
        read.execute("BEGIN")
        generation = _generation(read)
        current = _current_snapshot(epoch)
        if current is not None and current.generation >= generation:
            if current.outliers is None and current.outlier_job is not None:
                read.rollback()
                return _publish_ranked_outliers(current, can_continue, epoch, started)
            return False
        if current is None:
            can_continue.stop_yielding_to_reads()  # Nothing to review until this pass publishes.
        inputs = read_suggestion_inputs(read, epoch, generation, can_continue)
        computed = False
        if inputs is None:
            snapshot = None
        elif current is not None and current.epoch == epoch and current.inputs == inputs.digest:
            snapshot = replace(current, generation=generation)  # Only irrelevant changes since then.
        elif current is None and (stored := person_face_score_store.load_snapshot(epoch, generation, inputs.digest)):
            snapshot = stored  # Scored by an earlier run from the same inputs.
        else:
            with _face_work_phase(epoch, "scoring"):
                snapshot = _score(read, current, inputs, can_continue, generation, epoch, clock)
            snapshot = snapshot and replace(snapshot, inputs=inputs.digest)
            computed = snapshot is not None
    published = snapshot is not None and _publish(snapshot, can_continue, epoch)
    mode = snapshot.stats.get("mode") if computed else None
    logger.info(
        "Face score pass for generation %s %s after %.1f s (paused %.1f s%s%s%s)",
        generation,
        ("published" if computed else "reused") if published else "discarded",
        monotonic() - started,
        can_continue.paused_seconds,
        f", {can_continue.stop_reason}" if can_continue.stop_reason else "",
        f", {mode}" + (f", {snapshot.stats['rescored_faces']} faces rescored" if mode == "incremental" else "")
        if mode
        else "",
        ", outliers pending" if published and snapshot.outliers is None else "",
    )
    if not published:
        return False
    if snapshot.outliers is None:
        if on_proposals is not None:
            on_proposals()
        _publish_ranked_outliers(snapshot, can_continue, epoch, started)
    elif computed and epoch == get_library_epoch():
        person_face_score_store.save_snapshot(snapshot)  # Outside every lock; only the next start reads it.
    return True


def _publish_ranked_outliers(pending, can_continue, epoch, started) -> bool:
    """Rank the outliers of the published ``pending`` snapshot and publish them; then store it."""
    with _face_work_phase(epoch, "ranking"):
        outliers = pending.outlier_job.run(can_continue)
    complete = None if outliers is None else _publish_outliers(pending, outliers, can_continue, epoch)
    logger.info(
        "Face score outliers for generation %s %s after %.1f s",
        pending.generation,
        "published" if complete is not None else "pending",
        monotonic() - started,
    )
    if complete is not None and complete.inputs is not None and epoch == get_library_epoch():
        person_face_score_store.save_snapshot(complete)  # Only complete snapshots are stored.
    return complete is not None


def _publish(snapshot, can_continue, epoch) -> bool:
    global _snapshot
    # Readiness takes scheduler and queue locks: check it before the epoch lock.
    if not can_continue.wait_until_publishable(strict=False):
        return False
    with library_epoch_guard() as current_epoch:
        if current_epoch != epoch:
            return False
        with _state_lock:
            if _snapshot is not None and _snapshot.epoch == epoch and _snapshot.generation >= snapshot.generation:
                return False
            _snapshot = snapshot
        return True


def _publish_outliers(pending, outliers, can_continue, epoch) -> _Snapshot | None:
    """Replace the published ``pending`` snapshot by one with ``outliers``, unless anything replaced it."""
    global _snapshot
    if not can_continue.wait_until_publishable(strict=False):
        return None
    with library_epoch_guard() as current_epoch:
        if current_epoch != epoch:
            return None
        with _state_lock:
            # The same generation may be replaced only to complete it; a newer one or a reset wins.
            if _snapshot is not pending or pending.outliers is not None:
                return None
            _snapshot = replace(pending, outliers=outliers, outlier_job=None)
            return _snapshot


def refresh_person_face_scores_in_background(can_publish, may_continue, may_progress=None, on_proposals=None) -> bool:
    """Run one background pass; a busy library is retried on the worker's next wake."""
    with sqlite_busy_timeout(100):
        try:
            return refresh_person_face_scores(
                can_publish, may_continue=may_continue, may_progress=may_progress, on_proposals=on_proposals
            )
        except sqlite3.OperationalError as error:
            if not sqlite_is_busy(error):
                raise
            return False


def _review_state(conn, snapshot):
    """Return (pending, reviewable) for the published snapshot and current generation.

    An older snapshot stays reviewable while the next pass runs: listings drop
    faces that were decided meanwhile and an accept checks the remaining votes.
    """
    if snapshot is None:
        return True, False
    return _generation(conn) != snapshot.generation, True


def _json_ids(values) -> str:
    return json.dumps([int(value) for value in values])


def _still_proposable(conn, pairs, clusters=None):
    """Keep (face, person) pairs that are still active, unnamed and not ruled out.

    ``clusters``, if given, receives the current group of each open face.
    """
    if not pairs:
        return set()
    face_ids = _json_ids({face_id for face_id, _ in pairs})
    open_faces = dict(
        conn.execute(
            """
        SELECT f.id, f.cluster_id FROM json_each(?) j CROSS JOIN face f ON f.id = j.value
        LEFT JOIN cluster c ON c.id = f.cluster_id
        WHERE f.review_status = ? AND c.person_id IS NULL
    """,
            (face_ids, FACE_REVIEW_STATUS_ACTIVE),
        ).fetchall()
    )
    if clusters is not None:
        clusters.update(open_faces)
    ruled_out = set()
    if _table_exists(conn, "person_batch_dismissal"):
        ruled_out.update(
            map(
                tuple,
                conn.execute(
                    "SELECT face_id, person_id FROM person_batch_dismissal WHERE face_id IN (SELECT value FROM json_each(?))",
                    (face_ids,),
                ),
            )
        )
    if assignment_metadata_available(conn):
        ruled_out.update(
            map(
                tuple,
                conn.execute(
                    "SELECT face_id, person_id FROM face_person_rejection WHERE face_id IN (SELECT value FROM json_each(?))",
                    (face_ids,),
                ),
            )
        )
        if _table_exists(conn, "face_pair_separation"):
            # Drive the lookup from the given faces; the planner would scan faces otherwise.
            separated = conn.execute(
                """
                SELECT j.value, s.second_face_id FROM json_each(?) j
                CROSS JOIN face_pair_separation s ON s.first_face_id = j.value
                UNION ALL
                SELECT j.value, s.first_face_id FROM json_each(?) j
                CROSS JOIN face_pair_separation s ON s.second_face_id = j.value
            """,
                (face_ids, face_ids),
            ).fetchall()
            if separated:
                partners = dict(
                    conn.execute(
                        """
                    SELECT f.id, c.person_id FROM json_each(?) j CROSS JOIN face f ON f.id = j.value
                    JOIN cluster c ON c.id = f.cluster_id
                    WHERE f.review_status = ? AND c.person_id IS NOT NULL
                """,
                        (_json_ids({other for _, other in separated}), FACE_REVIEW_STATUS_ACTIVE),
                    ).fetchall()
                )
                ruled_out.update((face_id, partners[other]) for face_id, other in separated if other in partners)
    return {pair for pair in pairs if pair[0] in open_faces and pair not in ruled_out}


def _group_payload(cluster_id, items):
    confidences = [item.confidence for item in items]
    face_ids = [item.face_id for item in items]
    return {
        "cluster_id": cluster_id,
        "face_ids": face_ids,
        "face_confidences": confidences,
        "preview_face_ids": face_ids[:PREVIEW_LIMIT],
        "face_count": len(items),
        "confidence": round(sum(confidences) / len(confidences), 4),
        "min_confidence": min(confidences),
        "best_distance": min(item.distance for item in items),
        "min_votes": min(item.votes for item in items),
        "min_margin": min(item.margin for item in items),
    }


def get_person_batch_suggestions(
    *,
    person_id: int | None = None,
    limit: int = 10,
    offset: int = 0,
    group_limit: int = 40,
    group_offset: int = 0,
) -> dict:
    """Return one paged entry per person with their proposed faces grouped by cluster."""
    epoch = get_library_epoch()
    snapshot = _current_snapshot(epoch)
    with closing(get_conn()) as conn:
        conn.execute("BEGIN")
        pending, reviewable = _review_state(conn, snapshot)
        result = {
            "library_id": epoch,
            "generation": snapshot.generation if snapshot else None,
            "pending": pending,
            "reviewable": reviewable,
            "total": 0,
            "offset": offset,
            "limit": limit,
            "items": [],
        }
        if not reviewable:
            return result
        if person_id is not None:
            result["references"] = {
                "person_id": person_id,
                "captures": snapshot.reference_captures.get(person_id, 0),
                "needed": MIN_VOTES,
            }
        selected = {person_id: snapshot.proposals.get(person_id, [])} if person_id is not None else snapshot.proposals
        pairs = {(item.face_id, pid) for pid, items in selected.items() for item in items}
        clusters = {}
        valid = _still_proposable(conn, pairs, clusters)
        names = dict(conn.execute("SELECT id, name FROM person").fetchall())
    entries = []
    for pid, items in selected.items():
        open_items = [item for item in items if (item.face_id, pid) in valid]
        if not open_items or pid not in names:
            continue
        groups = defaultdict(list)
        for item in open_items:
            # Group by the current group: regrouping may have changed it since scoring.
            groups[clusters.get(item.face_id, item.cluster_id)].append(item)
        ordered = sorted(
            (_group_payload(cluster_id, members) for cluster_id, members in groups.items()),
            key=lambda group: (-group["confidence"], -group["face_count"], group["face_ids"][0]),
        )
        entries.append(
            {
                "person_id": pid,
                "person_name": names[pid],
                "face_count": len(open_items),
                "group_count": len(ordered),
                "token": _token(epoch, pid, snapshot.digests[pid]),
                "group_offset": group_offset,
                "groups": ordered[group_offset : group_offset + group_limit],
            }
        )
    entries.sort(key=lambda entry: (-entry["face_count"], entry["person_name"].casefold(), entry["person_id"]))
    result["total"] = len(entries)
    result["items"] = entries[offset : offset + limit]
    return result


def _parse_token(token):
    if not isinstance(token, str):
        return None
    parts = token.split(".")
    if len(parts) != 3 or not parts[1].isdigit():
        return None
    return parts[0], int(parts[1]), parts[2]


def _normalize_selection(person_id, face_ids):
    if not _valid_proposal_id(person_id):
        raise ValueError("Wähle eine gültige Person aus.")
    if not isinstance(face_ids, list) or not face_ids or not all(map(_valid_proposal_id, face_ids)):
        raise ValueError("Wähle mindestens ein Gesicht aus.")
    if len(face_ids) != len(set(face_ids)):
        raise ValueError("Jedes Gesicht darf nur einmal ausgewählt werden.")
    if len(face_ids) > MAX_ACCEPT_FACES:
        raise ValueError(f"Bestätige höchstens {MAX_ACCEPT_FACES} Gesichter auf einmal.")
    return sorted(face_ids)


def _current_named(cur) -> dict[int, tuple]:
    """Fingerprints of the named faces that could vote now, keyed by face id.

    Driven from the named groups: scanning all active faces takes three times as long.
    """
    return {
        int(row["id"]): _fingerprint(row)
        for row in cur.execute(
            f"""
        SELECT f.id, c.person_id, f.bbox_x, f.bbox_y, f.bbox_w, f.bbox_h, f.embedding_space,
               {_rejects_label(cur)} AS rejects_label
        FROM cluster c CROSS JOIN face f ON f.cluster_id = c.id
        WHERE c.person_id IS NOT NULL AND f.review_status = ? AND {comparable_embedding_condition()}
          AND length(f.embedding) = 2048
    """,
            (FACE_REVIEW_STATUS_ACTIVE,),
        )
    }


def _comparable_vectors(cur, face_ids) -> dict[int, np.ndarray]:
    rows = cur.execute(
        f"SELECT id, {comparable_embedding(None)} AS embedding FROM face WHERE id IN (SELECT value FROM json_each(?))",
        (_json_ids(face_ids),),
    ).fetchall()
    positions, vectors = _parse_vectors([row["embedding"] for row in rows])
    return {int(rows[index]["id"]): vector for index, vector in zip(positions, vectors)}


def _check_continuation(cur, snapshot, person_id, face_ids, generation):
    """After changes since publication, make sure none of them could change the vote for the selection.

    The votes depend only on the named faces (person, reference flag and
    vector) and on the selected faces' own vectors. Decisions about the selected
    faces themselves are checked separately with ``_still_proposable``.
    """
    if generation == snapshot.generation:
        return
    selected = _comparable_vectors(cur, face_ids)
    boxes = dict(
        (int(row[0]), tuple(row[1:]))
        for row in cur.execute(
            "SELECT id, bbox_x, bbox_y, bbox_w, bbox_h FROM face WHERE id IN (SELECT value FROM json_each(?))",
            (_json_ids(face_ids),),
        )
    )
    proposals = [snapshot.proposal(person_id, face_id) for face_id in face_ids]
    if len(selected) != len(face_ids) or any(boxes.get(item.face_id) != item.box for item in proposals):
        raise StalePersonBatchError(OUTDATED_MESSAGE)
    current = _current_named(cur)
    before = snapshot.named
    # A face named after scoring votes now. Faces accepted from this snapshot for
    # the same person only add votes for that person and are left out.
    added = [
        face_id
        for face_id, key in current.items()
        if before.get(face_id) != key
        and not (key[0] == person_id and snapshot.proposal(person_id, face_id) is not None)
    ]
    # A face of the proposed person that stopped voting may have carried the vote.
    # Losing a voter of another person only widens the margin.
    lost = [face_id for face_id, key in before.items() if key[0] == person_id and current.get(face_id) != key]
    if not added and not lost:
        return
    for face_id in lost:
        # The stored vector is the one that voted as long as box and vector space are unchanged.
        if face_id in current and current[face_id][2:] == before[face_id][2:]:
            continue
        row = cur.execute(
            "SELECT bbox_x, bbox_y, bbox_w, bbox_h, embedding_space FROM face WHERE id = ?",
            (face_id,),
        ).fetchone()
        if row is None or tuple(row) != before[face_id][2:]:
            raise StalePersonBatchError(OUTDATED_MESSAGE)
    others = _comparable_vectors(cur, added + lost)
    if not others:
        return
    # A changed voter matters once it could be one of the ten counted neighbours
    # or could shrink the margin to the proposed person below the minimum.
    vectors = np.vstack([selected[face_id] for face_id in face_ids])
    threshold = np.asarray([min(item.kth_similarity, 1.0 - item.distance - MIN_MARGIN) - 1e-3 for item in proposals])
    changed = np.vstack(list(others.values()))
    for start in range(0, len(vectors), 512):
        closest = (vectors[start : start + 512] @ changed.T).max(axis=1)
        if np.any(closest >= threshold[start : start + 512]):
            raise StalePersonBatchError(OUTDATED_MESSAGE)


def accept_person_batch(
    person_id, token, face_ids, *, record_history: bool = False, continue_history: str | None = None
):
    """Assign an explicitly reviewed selection of proposed faces in one transaction.

    ``continue_history`` names the history entry of the previous part of the same
    selection, so that the parts can be undone as one step (``record_face_action``).
    Returns ``(accepted_count, new_cluster_ids, history_entry)``.
    """
    face_ids = _normalize_selection(person_id, face_ids)
    parsed = _parse_token(token)
    if parsed is None or parsed[1] != person_id:
        raise StalePersonBatchError()
    with library_epoch_guard(interactive=True) as epoch:
        snapshot = _current_snapshot(epoch)
        if snapshot is None or parsed[0] != epoch or snapshot.digests.get(person_id) != parsed[2]:
            raise StalePersonBatchError()
        if any(snapshot.proposal(person_id, face_id) is None for face_id in face_ids):
            raise StalePersonBatchError()
        with closing(get_conn()) as conn, conn:
            cur = conn.cursor()
            cur.execute("BEGIN IMMEDIATE")
            generation = _generation(cur)
            if cur.execute("SELECT 1 FROM person WHERE id = ?", (person_id,)).fetchone() is None:
                raise StalePersonBatchError("Die Person wurde inzwischen geändert oder gelöscht.")
            if _still_proposable(cur, {(face_id, person_id) for face_id in face_ids}) != {
                (face_id, person_id) for face_id in face_ids
            }:
                raise StalePersonBatchError(OUTDATED_MESSAGE)
            _check_continuation(cur, snapshot, person_id, face_ids, generation)
            rows = cur.execute(
                """
                SELECT f.id, f.image_id, f.video_time_ms, f.cluster_id, i.content_hash, i.visual_hash,
                       f.bbox_x, f.bbox_y, f.bbox_w, f.bbox_h
                FROM face f JOIN image i ON i.id = f.image_id
                WHERE f.id IN (SELECT value FROM json_each(?)) ORDER BY f.id
            """,
                (_json_ids(face_ids),),
            ).fetchall()
            _validate_proposal_photo_choices(cur, [(person_id, row) for row in rows])

            def mutate():
                by_cluster = defaultdict(list)
                for row in rows:
                    by_cluster[row["cluster_id"]].append(row["id"])
                created = [
                    _create_cluster_for_faces(cur, members, person_id=person_id)
                    for _, members in sorted(by_cluster.items(), key=lambda entry: entry[1][0])
                ]
                record_assignment_provenance(cur, face_ids, "accepted")
                cur.execute(
                    """
                    DELETE FROM cluster WHERE id IN (SELECT value FROM json_each(?))
                      AND NOT EXISTS (SELECT 1 FROM face WHERE face.cluster_id = cluster.id)
                """,
                    (_json_ids(key for key in by_cluster if key is not None),),
                )
                # Only this person's groups are rebuilt; the unnamed pool stays as it is (#273).
                mark_persons_dirty_for_recluster(cur, [person_id])
                return created

            if record_history:
                created, entry = record_face_action(
                    cur, face_ids, HISTORY_ACTION, mutate, continue_entry=continue_history
                )
            else:
                created, entry = mutate(), None
        # Later accepts may continue on this snapshot; _check_continuation weighs this one.
    invalidate_image_query_cache()
    return len(face_ids), created, entry


def dismiss_person_batch(person_id, face_ids) -> int:
    """Remember per face that the person declined these proposals."""
    face_ids = _normalize_selection(person_id, face_ids)
    with closing(get_conn()) as conn, conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        if cur.execute("SELECT 1 FROM person WHERE id = ?", (person_id,)).fetchone() is None:
            raise LookupError("Die Person wurde nicht gefunden.")
        cur.execute(
            """
            INSERT OR IGNORE INTO person_batch_dismissal(face_id, person_id)
            SELECT id, ? FROM face WHERE id IN (SELECT value FROM json_each(?))
        """,
            (person_id, _json_ids(face_ids)),
        )
        return cur.rowcount


def list_person_batch_dismissals(person_id, *, limit: int = 100, offset: int = 0) -> dict:
    """Faces the reviewer declined for this person with „Nicht diese Person“, newest first."""
    if not _valid_proposal_id(person_id):
        raise ValueError("Wähle eine gültige Person aus.")
    with closing(get_conn()) as conn:
        person = conn.execute("SELECT name FROM person WHERE id = ?", (person_id,)).fetchone()
        if person is None:
            raise LookupError("Die Person wurde nicht gefunden.")
        total = conn.execute(
            "SELECT COUNT(*) FROM person_batch_dismissal WHERE person_id = ?",
            (person_id,),
        ).fetchone()[0]
        rows = conn.execute(
            """
            SELECT face_id, dismissed_at FROM person_batch_dismissal WHERE person_id = ?
            ORDER BY dismissed_at DESC, face_id LIMIT ? OFFSET ?
        """,
            (person_id, limit, offset),
        ).fetchall()
    return {
        "person_id": person_id,
        "person_name": person[0],
        "total": total,
        "offset": offset,
        "limit": limit,
        "items": [{"face_id": row[0], "dismissed_at": row[1]} for row in rows],
    }


def restore_person_batch_dismissals(person_id, face_ids) -> int:
    """Propose these faces to the person again. Only the dismissal itself is removed.

    Other decisions (assignments, rejections, separations) stay as they are; the next scoring
    pass takes the faces up again.
    """
    face_ids = _normalize_selection(person_id, face_ids)
    with closing(get_conn()) as conn, conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        if cur.execute("SELECT 1 FROM person WHERE id = ?", (person_id,)).fetchone() is None:
            raise LookupError("Die Person wurde nicht gefunden.")
        cur.execute(
            """
            DELETE FROM person_batch_dismissal WHERE person_id = ?
              AND face_id IN (SELECT value FROM json_each(?))
        """,
            (person_id, _json_ids(face_ids)),
        )
        return cur.rowcount


def _person_review_state(person_id):
    """Read the snapshot and the person's current faces for the read-only outlier views."""
    epoch = get_library_epoch()
    snapshot = _current_snapshot(epoch)
    with closing(get_conn()) as conn:
        conn.execute("BEGIN")
        person = conn.execute("SELECT name FROM person WHERE id = ?", (person_id,)).fetchone()
        if person is None:
            raise LookupError("Die Person wurde nicht gefunden.")
        base = {
            "person_id": person_id,
            "person_name": person[0],
            "library_id": epoch,
            "generation": snapshot.generation if snapshot else None,
            "pending": snapshot is None or _generation(conn) != snapshot.generation,
        }
        if snapshot is None:
            return base, None, {}, {}
        metadata = assignment_metadata_available(conn)
        fields = "m.provenance, m.trusted_person_id" if metadata else "NULL AS provenance, NULL AS trusted_person_id"
        join = "LEFT JOIN face_assignment_metadata m ON m.face_id = f.id" if metadata else ""
        current = {
            row["id"]: row
            for row in conn.execute(
                f"""
            SELECT f.id, f.cluster_id, {fields}, {_rejects_label(conn)} AS rejects_label
            FROM face f JOIN cluster c ON c.id = f.cluster_id {join}
            WHERE c.person_id = ? AND f.review_status = ?
        """,
                (person_id, FACE_REVIEW_STATUS_ACTIVE),
            )
        }
        names = dict(conn.execute("SELECT id, name FROM person").fetchall())
    return base, snapshot, current, names


def _current_foreign_groups(snapshot, person_id, current):
    """Yield each flagged group with the faces that still belong to the person."""
    for group in snapshot.foreign_groups.get(person_id, []):
        faces = [(face_id, image_id) for face_id, image_id in group.faces if face_id in current]
        if faces:
            yield group, faces


def _can_confirm(row, person_id) -> bool:
    """Confirming the face as the person's reference would overwrite no other human decision."""
    return not row["rejects_label"] and row["trusted_person_id"] in (None, person_id)


def _core_payload(snapshot, person_id, current, group_faces):
    """The core the person's flagged groups were compared with, limited to faces still with the person."""
    core = snapshot.cores.get(person_id)
    if core is None:
        return None
    confirmed = sum(
        row["trusted_person_id"] == person_id for face_id, row in current.items() if face_id not in group_faces
    )
    return {
        "face_count": core.face_count,
        "confirmed": core.confirmed,
        "confirmed_face_count": confirmed,
        "preview_faces": [
            {
                "face_id": face_id,
                "image_id": image_id,
                "cluster_id": current[face_id]["cluster_id"],
                "provenance": current[face_id]["provenance"],
                "is_manual": current[face_id]["provenance"] == "manual",
                "is_confirmed": current[face_id]["trusted_person_id"] == person_id,
                "can_confirm": _can_confirm(current[face_id], person_id),
            }
            for face_id, image_id in core.preview
            if face_id in current
        ],
    }


def get_person_outliers(person_id: int, *, limit: int = 50, offset: int = 0) -> dict:
    """Return the person's faces, least typical first, from the published snapshot.

    While the outliers of the published snapshot are still ranked, ``outliers_pending``
    is true and the list is empty; the flagged groups are already counted.
    """
    base, snapshot, current, names = _person_review_state(person_id)
    result = {
        **base,
        "total": 0,
        "offset": offset,
        "limit": limit,
        "items": [],
        "foreign_group_count": 0,
        "foreign_face_count": 0,
        "outliers_pending": snapshot is None,
        "core_confirmed": None,
    }
    if snapshot is None:
        return result
    group_sizes = {group.group_id: len(faces) for group, faces in _current_foreign_groups(snapshot, person_id, current)}
    result["foreign_group_count"] = len(group_sizes)
    result["foreign_face_count"] = sum(group_sizes.values())
    core = snapshot.cores.get(person_id)
    result["core_confirmed"] = None if core is None else core.confirmed
    if snapshot.outliers is None:
        result["outliers_pending"] = True
        return result
    remaining = [item for item in snapshot.outliers.get(person_id, []) if item.face_id in current]
    result["total"] = len(remaining)
    for item in remaining[offset : offset + limit]:
        row = current[item.face_id]
        related_name = names.get(item.related_person_id)
        if item.reason_code == "foreign_group":
            reason = FOREIGN_GROUP_REASON
        elif item.reason_code == "other_person" and related_name:
            reason = f"Ähnelt eher {related_name}"
        elif item.reason_code == "closer_to_other" and related_name:
            reason = f"Liegt nah an {related_name}"
        elif item.reason_code in ("atypical", "other_person", "closer_to_other"):
            reason = "Weit vom typischen Aussehen"
        elif item.reason_code == "few_similar":
            reason = "Wenige ähnliche Gesichter dieser Person"
        else:
            reason = "Passt zum typischen Aussehen"
        suggested = item.suggested_person_id if item.suggested_person_id in names else None
        result["items"].append(
            {
                "face_id": item.face_id,
                "image_id": item.image_id,
                "cluster_id": row["cluster_id"],
                "score": item.score,
                "reason": reason,
                "reason_code": item.reason_code,
                "suggested_person_id": suggested,
                "suggested_person_name": names.get(suggested),
                "related_person_id": item.related_person_id if related_name else None,
                "mode_distance": item.mode_distance,
                "neighbour_agreement": item.agreement,
                "margin": item.margin,
                "group_id": item.group_id,
                "group_face_count": group_sizes.get(item.group_id),
                "distance_to_core": item.distance_to_core,
                "provenance": row["provenance"],
                "is_manual": row["provenance"] == "manual",
                "is_confirmed": row["trusted_person_id"] == person_id,
            }
        )
    return result


def get_person_outlier_groups(person_id: int) -> dict:
    """List the person's coherent groups that look like someone else, largest first.

    ``core`` describes what the groups were compared with, so that a view can
    say when that choice is only a guess (no confirmed reference).
    """
    base, snapshot, current, names = _person_review_state(person_id)
    result = {**base, "items": [], "core": None, "outliers_pending": snapshot is None}
    if snapshot is None:
        return result
    result["outliers_pending"] = snapshot.outliers is None
    flagged = list(_current_foreign_groups(snapshot, person_id, current))
    result["core"] = (
        _core_payload(snapshot, person_id, current, {face_id for _, faces in flagged for face_id, _ in faces})
        if flagged
        else None
    )
    core_size = result["core"]["face_count"] if result["core"] else None
    for group, faces in flagged:
        rows = [current[face_id] for face_id, _ in faces]
        confirmed = sum(row["trusted_person_id"] == person_id for row in rows)
        manual = sum(row["provenance"] == "manual" for row in rows)
        nearest = group.nearest_other_person_id if group.nearest_other_person_id in names else None
        suggested = group.suggested_person_id if group.suggested_person_id in names else None
        result["items"].append(
            {
                "group_id": group.group_id,
                "cluster_ids": sorted({row["cluster_id"] for row in rows}),
                "face_count": len(faces),
                "face_ids": [face_id for face_id, _ in faces],
                "faces": [
                    {
                        "face_id": face_id,
                        "image_id": image_id,
                        "cluster_id": row["cluster_id"],
                        "provenance": row["provenance"],
                        "is_manual": row["provenance"] == "manual",
                        "is_confirmed": row["trusted_person_id"] == person_id,
                        "can_confirm": _can_confirm(row, person_id),
                    }
                    for (face_id, image_id), row in zip(faces, rows)
                ],
                "preview_face_ids": [face_id for face_id, _ in faces[:PREVIEW_LIMIT]],
                "distance_to_core": group.distance_to_core,
                "core_face_count": group.core_face_count,
                "larger_than_core": len(faces) > (group.core_face_count if core_size is None else core_size),
                "nearest_other_person_id": nearest,
                "nearest_other_person_name": names.get(nearest),
                "nearest_other_distance": group.nearest_other_distance if nearest is not None else None,
                "suggested_person_id": suggested,
                "suggested_person_name": names.get(suggested),
                "contains_confirmed": confirmed > 0,
                "confirmed_face_count": confirmed,
                "contains_manual": manual > 0,
                "manual_face_count": manual,
                "reason": FOREIGN_GROUP_REASON,
                "reason_code": "foreign_group",
            }
        )
    return result


def person_face_score_stats() -> dict | None:
    """Expose the last pass's size and duration for diagnostics."""
    snapshot = _current_snapshot()
    return None if snapshot is None else dict(snapshot.stats, generation=snapshot.generation)
