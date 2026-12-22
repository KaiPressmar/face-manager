"""What person suggestion passes read, to tell relevant changes from generation bumps.

Every write a suggestion could depend on bumps ``person_suggestion_state.generation``,
including many that do not change anything a pass reads in a way that matters, for
example a photo metadata retry that marks a capture time unavailable where none was
known, or a review setting. A pass first compares a digest of its inputs with the
published one: equal inputs give equal suggestions, so it only advances the generation.

The named-face part also tells an accept which named faces changed since publication,
so published suggestions can stay reviewable while the next pass waits, for example
for a regroup. The per-face part (``FaceInputs``) lets the face score pass rescore only
the faces that changed (see ``person_face_score_index``); in it, a new group of a face is
kept apart from everything else, because regrouping alone changes no vote.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

import numpy as np

from ..db import schema
from ..db.schema import FACE_REVIEW_STATUS_ACTIVE
from .assignment_review_metadata import assignment_metadata_available
from .comparable_embeddings import active_embedding_space
from .storage import get_clustering_profile

_CHUNK = 4096
# Everything per face that proposals and face scores depend on. The leading bytes of
# the vector stand in for the vector: a recomputed vector differs there. As in
# capture_evidence, a capture time marked conflicting or unavailable counts as none.
_FACE_INPUTS = """
    SELECT f.id, f.cluster_id, c.person_id, {trust} AS trusted_person_id, {rejects} AS rejects_label,
           f.embedding_space, length(f.embedding), substr(f.embedding, 1, 16),
           f.bbox_x, f.bbox_y, f.bbox_w, f.bbox_h, f.image_id, i.content_hash, i.visual_hash, i.directory,
           {suppressed} THEN NULL ELSE i.captured_at END, {suppressed} THEN NULL ELSE i.captured_at_utc END
    {source} JOIN image i ON i.id = f.image_id {join}
    WHERE f.review_status = ? {named}
"""
_ALL_FACES = "FROM face f LEFT JOIN cluster c ON c.id = f.cluster_id"
# Driven from the named groups: scanning all active faces takes several times as long.
_NAMED_FACES = "FROM cluster c CROSS JOIN face f ON f.cluster_id = c.id"


@dataclass(frozen=True)
class FaceInputs:
    """Every active face, sorted by id: a per-process hash of its inputs without its group.

    ``person_ids`` is 0 for an unnamed face and ``cluster_ids`` -1 for a face without a group.
    """

    face_ids: np.ndarray
    hashes: np.ndarray
    cluster_ids: np.ndarray
    person_ids: np.ndarray

    @classmethod
    def build(cls, face_ids, hashes, cluster_ids, person_ids) -> "FaceInputs":
        face_ids = np.asarray(face_ids, dtype=np.int64)
        order = np.argsort(face_ids, kind="stable")
        return cls(
            face_ids[order],
            np.asarray(hashes, dtype=np.int64)[order],
            np.asarray(cluster_ids, dtype=np.int64)[order],
            np.asarray(person_ids, dtype=np.int64)[order],
        )


@dataclass(frozen=True)
class SuggestionInputs:
    database: str
    epoch: str
    generation: int
    # Stable across processes; the per-face hashes in ``named`` are not and stay in memory.
    digest: int
    settings: tuple
    # Named face id -> (hash of its inputs, person id, group id).
    named: dict[int, tuple[int, int, int]]
    # (face id, person id) pairs a reviewer ruled out.
    rejections: frozenset
    # Per face, in memory only; None where not read.
    faces: FaceInputs | None = field(default=None, compare=False, repr=False)

    def describes(self, epoch: str, generation: int) -> bool:
        """Whether these are the inputs of that generation of the open library."""
        return self.database == schema.DB_PATH and self.epoch == epoch and self.generation == generation


_cache: SuggestionInputs | None = None


def _face_query(conn, *, named: bool) -> str:
    metadata = assignment_metadata_available(conn)
    return _FACE_INPUTS.format(
        trust="m.trusted_person_id" if metadata else "NULL",
        rejects="""EXISTS(SELECT 1 FROM face_person_rejection r
                          WHERE r.face_id = f.id AND r.person_id = c.person_id)"""
        if metadata
        else "0",
        source=_NAMED_FACES if named else _ALL_FACES,
        join="LEFT JOIN face_assignment_metadata m ON m.face_id = f.id" if metadata else "",
        named="AND c.person_id IS NOT NULL" if named else "",
        suppressed="CASE WHEN i.capture_time_source IN ('conflict', 'unavailable')",
    )


def _table_rows(conn, table, columns, where="") -> tuple:
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone() is None:
        return ()
    return tuple(map(tuple, conn.execute(f"SELECT {columns} FROM {table} {where} ORDER BY {columns}")))


def suggestion_settings(conn) -> tuple:
    return tuple(sorted(get_clustering_profile(conn).items())), active_embedding_space()


def read_suggestion_inputs(conn, epoch: str, generation: int, can_continue=None) -> SuggestionInputs | None:
    """Digest the inputs as of ``generation`` in the caller's read transaction.

    Returns None when ``can_continue`` stops the scan. Both passes of one
    generation share the result.
    """
    global _cache
    cached = _cache
    if cached is not None and cached.describes(epoch, generation):
        return cached
    # Unlike hash(), which differs per process for text, the digest stays the same across
    # restarts, so stored face scores (see person_face_score_store) can be reused.
    digest = hashlib.blake2b(digest_size=16)
    named = {}
    face_ids, hashes, cluster_ids, person_ids = [], [], [], []
    cursor = conn.execute(_face_query(conn, named=False), (FACE_REVIEW_STATUS_ACTIVE,))
    while True:
        if can_continue is not None and not can_continue():
            return None
        rows = cursor.fetchmany(_CHUNK)
        if not rows:
            break
        rows = tuple(map(tuple, rows))
        digest.update(repr(rows).encode())
        for row in rows:
            face_ids.append(row[0])
            hashes.append(hash(row[:1] + row[2:]))
            cluster_ids.append(-1 if row[1] is None else row[1])
            person_ids.append(row[2] or 0)
            if row[2] is not None:
                named[row[0]] = (hash(row), row[2], row[1])
    settings = suggestion_settings(conn)
    rejections = current_rejections(conn)
    decisions = (
        tuple(sorted(rejections)),
        _table_rows(conn, "face_pair_separation", "first_face_id, second_face_id"),
        _table_rows(conn, "person_batch_dismissal", "face_id, person_id"),
        _table_rows(
            conn, "cluster_person_suggestion", "cluster_id, person_id, eligible_face_ids", "WHERE status = 'dismissed'"
        ),
    )
    digest.update(repr((settings, decisions)).encode())
    inputs = SuggestionInputs(
        schema.DB_PATH,
        epoch,
        generation,
        int.from_bytes(digest.digest(), "big"),
        settings,
        named,
        rejections,
        FaceInputs.build(face_ids, hashes, cluster_ids, person_ids),
    )
    _cache = inputs
    return inputs


def cached_inputs() -> SuggestionInputs | None:
    """The inputs read last in this process, if any."""
    return _cache


def current_rejections(conn) -> frozenset:
    return frozenset(_table_rows(conn, "face_person_rejection", "face_id, person_id"))


def current_named_inputs(conn) -> dict[int, tuple[int, int, int]]:
    """The named part of ``read_suggestion_inputs`` as of now."""
    return {
        row[0]: (hash(row), row[2], row[1])
        for row in map(tuple, conn.execute(_face_query(conn, named=True), (FACE_REVIEW_STATUS_ACTIVE,)))
    }


def changed_named_faces(published: SuggestionInputs, current: dict) -> dict[int, tuple[tuple | None, tuple | None]]:
    """Named faces that were added, removed or changed: face id -> (published, current)."""
    before = published.named
    changed = {
        face_id: (value, current.get(face_id)) for face_id, value in before.items() if current.get(face_id) != value
    }
    changed.update((face_id, (None, value)) for face_id, value in current.items() if face_id not in before)
    return changed
