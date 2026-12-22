"""Which unnamed faces a change can affect, so that a face score pass rescores only those.

A full pass (``person_face_scoring._compute``) votes every unnamed face against
every reference (named face that votes). After an assignment, an undo or a
regroup almost all of those votes stay the same. This module keeps, per scored
unnamed face, what its last vote depended on and decides exactly which faces
must be voted again; ``person_face_scoring`` votes them with the same code and
the complete new references, so the result equals a full pass.

Per scored unnamed face ``q`` the index stores ``kept`` (some reference reached
``1 - MAX_DISTANCE``), the winning label ``best`` (person id, negative for a
stand-in), ``tau`` (similarity of its last candidate, the 40th nearest
reference) and ``pm2`` (highest similarity to a reference of any other label,
-1 if there is none). ``C_old`` are the old vectors and labels of removed or
changed references, ``C_new`` the new ones of added or changed references. A
reference changed when its label (including the stand-in sign), its capture
group (canonical: lowest face id of the group) or its vector changed.

``q`` is voted again if and only if one of these holds:

1. ``q`` is new, or something it is scored from (vector, box, photo) changed;
2. ``kept`` and some ``r`` in ``C_old`` or ``C_new`` with another label than
   ``best`` has ``s(q, r) >= min(tau, pm2) - EPSILON``;
3. ``kept`` and some ``r`` in ``C_old`` or ``C_new`` with label ``best`` has
   ``s(q, r) >= tau - EPSILON``;
4. not ``kept`` and some ``r`` in ``C_new`` has
   ``s(q, r) >= 1 - MAX_DISTANCE - EPSILON``.

Why nothing else can change a vote: candidates are ordered by similarity, then
by reference face id, so a reference below ``tau`` is no candidate before or
after the change; candidates, their labels and capture groups, the votes, the
counted neighbours and the kth similarity stay the same. Merging copies only
compares capture groups of candidates for equality, and a candidate whose
canonical group changed is itself a changed reference at or above ``tau``. The
winner has the most votes (between equal votes the larger maximum, both at
least ``tau``, decides), and every label with a vote has its maximum among the
candidates, so references below ``tau`` cannot change the winner or its
distance. The margin uses the highest maximum of the other labels (``pm2``):
a reference of another label below it can neither raise it nor, being no
maximum, lower it; a removed reference that was that maximum lies at ``pm2``
and is caught by rule 2. A face that reached no reference stays so unless a
new reference reaches the bound; removing one cannot raise a maximum. With
fewer than ``_CANDIDATES`` references before or after, every reference is a
candidate and the pass is full.

Nothing here reads or writes the library. Faces whose only change is their
group are not voted again: their proposals take the new group.
"""

from __future__ import annotations

import logging
import math
import os
from dataclasses import dataclass, field, replace

import numpy as np

# Generous against rounding of a different matrix product (other BLAS libraries).
EPSILON = 1e-5
# Beyond this many changed references a full pass is about as fast and simpler.
MAX_CHANGED_REFERENCES = 2000
MAX_CHANGED_REFERENCE_SHARE = 0.15
# A pass that would vote more than this share of the unnamed faces again is run in full.
MAX_RESCORED_SHARE = 0.4
# Index memory grows with the faces; libraries beyond this always score in full.
INDEX_MAX_FACES = 500_000
VERIFY_ENVIRONMENT = "FACE_MANAGER_VERIFY_INCREMENTAL_SCORES"
# Fields rounded to 4 decimals move one step (1e-4) when the raw value moves by a
# float32 ulp across a rounding edge. Some BLAS kernels (OpenBLAS on AVX2: Haswell,
# Zen) give such last-bit differences by product shape, so allow one step.
FLOAT_TOLERANCE = 1.5e-4
logger = logging.getLogger("face_manager.person_face_score_index")


def similarities(queries: np.ndarray, references: np.ndarray) -> np.ndarray:
    """``queries @ references.T``, with the same value per pair whatever else is in the product.

    A product with a single row or column, or a small one, takes another BLAS
    path whose results differ in the last bits (OpenBLAS: up to about 1,200
    result values); pad such operands with zero rows and slice. Some kernels
    (OpenBLAS on AVX2) still differ in the last bit by position in the product,
    so callers compare results within ``FLOAT_TOLERANCE``, never bit for bit.
    """
    rows, columns = len(queries), len(references)
    if rows == 0 or columns == 0:
        return np.zeros((rows, columns), dtype=np.float32)
    if columns == 1:
        references = _padded(references, 2)
    if rows == 1 or rows * len(references) < _SMALL_PRODUCT:
        queries = _padded(queries, max(2, -(-_SMALL_PRODUCT // len(references))))
    return (queries @ references.T)[:rows, :columns]


_SMALL_PRODUCT = 4096


def _padded(matrix, rows):
    if len(matrix) >= rows:
        return matrix
    return np.vstack([matrix, np.zeros((rows - len(matrix), matrix.shape[1]), dtype=matrix.dtype)])


def verify_enabled() -> bool:
    return os.environ.get(VERIFY_ENVIRONMENT, "").strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class ReferenceSet:
    """The voting references of one pass, by face id."""

    face_ids: np.ndarray
    vectors: np.ndarray
    labels: np.ndarray
    groups: np.ndarray

    @classmethod
    def build(cls, named, refs, columns) -> "ReferenceSet":
        rows = np.flatnonzero(columns >= 0)
        rows = rows[np.argsort(columns[rows])]  # Column order of ``refs``.
        canonical = np.full(len(named.face_ids), np.iinfo(np.int64).max, dtype=np.int64)
        np.minimum.at(canonical, named.groups, named.face_ids)
        labels = refs.persons[refs.person_index]
        return cls(refs.face_ids, refs.vectors, labels, canonical[named.groups][rows])

    def __len__(self) -> int:
        return len(self.face_ids)


@dataclass
class ReferenceChanges:
    vectors: np.ndarray
    labels: np.ndarray
    # Whether the column is a current reference (``C_new``) rather than a former one.
    current: np.ndarray

    def __len__(self) -> int:
        return len(self.labels)


def changed_references(old: ReferenceSet, new: ReferenceSet, candidates: int) -> ReferenceChanges | None:
    """Return ``C_old`` and ``C_new`` together, or None when a full pass is due."""
    if len(old) < candidates or len(new) < candidates:
        return None
    common, old_at, new_at = np.intersect1d(old.face_ids, new.face_ids, assume_unique=True, return_indices=True)
    same = (old.labels[old_at] == new.labels[new_at]) & (old.groups[old_at] == new.groups[new_at])
    for start in range(0, len(common), 4096):
        part = slice(start, start + 4096)
        same[part] &= np.all(old.vectors[old_at[part]] == new.vectors[new_at[part]], axis=1)
    old_changed = np.ones(len(old), dtype=bool)
    old_changed[old_at[same]] = False
    new_changed = np.ones(len(new), dtype=bool)
    new_changed[new_at[same]] = False
    count = int(old_changed.sum() + new_changed.sum())
    if count > max(MAX_CHANGED_REFERENCES, MAX_CHANGED_REFERENCE_SHARE * len(new)):
        return None
    dimension = new.vectors.shape[1] if new.vectors.ndim == 2 else 512
    vectors = (
        np.vstack([old.vectors[old_changed], new.vectors[new_changed]])
        if count
        else np.zeros((0, dimension), dtype=np.float32)
    )
    return ReferenceChanges(
        np.ascontiguousarray(vectors, dtype=np.float32),
        np.concatenate([old.labels[old_changed], new.labels[new_changed]]).astype(np.int64),
        np.concatenate([np.zeros(int(old_changed.sum()), bool), np.ones(int(new_changed.sum()), bool)]),
    )


@dataclass
class QueryVotes:
    """What the last vote of each scored unnamed face depended on, sorted by face id."""

    face_ids: np.ndarray
    kept: np.ndarray
    best: np.ndarray
    tau: np.ndarray
    pm2: np.ndarray

    @classmethod
    def empty(cls) -> "QueryVotes":
        return cls(
            np.zeros(0, np.int64),
            np.zeros(0, bool),
            np.zeros(0, np.int64),
            np.zeros(0, np.float32),
            np.zeros(0, np.float32),
        )

    @classmethod
    def concatenate(cls, parts) -> "QueryVotes":
        parts = [part for part in parts if len(part.face_ids)]
        if not parts:
            return cls.empty()
        merged = cls(
            *(
                np.concatenate([getattr(part, name) for part in parts])
                for name in ("face_ids", "kept", "best", "tau", "pm2")
            )
        )
        order = np.argsort(merged.face_ids, kind="stable")
        return merged.select(order)

    def select(self, rows) -> "QueryVotes":
        return QueryVotes(self.face_ids[rows], self.kept[rows], self.best[rows], self.tau[rows], self.pm2[rows])

    def without(self, face_ids) -> "QueryVotes":
        return self.select(~np.isin(self.face_ids, face_ids))

    def __len__(self) -> int:
        return len(self.face_ids)


class VoteLog:
    """Collects ``QueryVotes`` while a pass votes chunks of unnamed faces."""

    def __init__(self):
        self.parts = []
        self.rescored = 0

    def add(self, face_ids, kept_rows, result, best, labels):
        """Record one ``_vote`` result; ``kept_rows`` are the voted rows that passed the bound."""
        face_ids = np.asarray(face_ids, dtype=np.int64)
        self.rescored += len(face_ids)
        size = len(face_ids)
        kept = np.zeros(size, dtype=bool)
        kept[kept_rows] = True
        best_label = np.zeros(size, dtype=np.int64)
        tau = np.full(size, -2.0, dtype=np.float32)
        pm2 = np.full(size, -1.0, dtype=np.float32)
        if len(kept_rows):
            index = np.arange(len(kept_rows))
            best_label[kept_rows] = labels[best]
            tau[kept_rows] = result.tau
            if result.person_max.shape[1] > 1:
                others = result.person_max.copy()
                others[index, best] = -np.inf
                pm2[kept_rows] = others.max(axis=1)
        self.parts.append(QueryVotes(face_ids, kept, best_label, tau, pm2))

    def votes(self) -> QueryVotes:
        return QueryVotes.concatenate(self.parts)


@dataclass
class ScoreIndex:
    """What an incremental pass needs from the published one, kept in memory only."""

    references: ReferenceSet
    queries: QueryVotes
    # Proposals before human decisions were applied: face id -> (row, proposal).
    candidates: dict
    # Rejections and dismissals of named faces, which the outlier ranking reads.
    named_exclusions: frozenset
    # Set once the inputs are known (see ``attach``).
    # Unnamed faces voted in the pass that built this index.
    rescored: int = 0
    faces: object = None
    settings: tuple | None = None
    named_inputs: dict | None = field(default=None, repr=False)

    def attach(self, inputs) -> "ScoreIndex":
        self.faces, self.settings, self.named_inputs = inputs.faces, inputs.settings, inputs.named
        return self

    @property
    def complete(self) -> bool:
        return self.faces is not None and self.settings is not None and self.named_inputs is not None


@dataclass
class Plan:
    """The unnamed faces that changed since the published pass, from the per-face inputs."""

    index: ScoreIndex
    # Unnamed faces that are new or whose inputs other than the group changed.
    changed: np.ndarray
    # Faces that are no longer active and unnamed.
    removed: np.ndarray
    # Unnamed faces whose only change is their group: face id -> new group (or None).
    regrouped: dict
    unnamed_count: int


def plan_incremental(index: ScoreIndex | None, inputs) -> Plan | None:
    """Return what changed for an incremental pass, or None when the next pass must be full."""
    if index is None or not index.complete or inputs is None or inputs.faces is None:
        return None
    if inputs.settings != index.settings:
        return None
    old, new = index.faces, inputs.faces
    old_unnamed = old.person_ids == 0
    new_unnamed = new.person_ids == 0
    unnamed_count = int(new_unnamed.sum())
    if unnamed_count > INDEX_MAX_FACES:
        return None
    old_ids, new_ids = old.face_ids[old_unnamed], new.face_ids[new_unnamed]
    common, old_at, new_at = np.intersect1d(old_ids, new_ids, assume_unique=True, return_indices=True)
    old_hash, new_hash = old.hashes[old_unnamed][old_at], new.hashes[new_unnamed][new_at]
    old_cluster, new_cluster = old.cluster_ids[old_unnamed][old_at], new.cluster_ids[new_unnamed][new_at]
    changed = np.concatenate([np.setdiff1d(new_ids, common, assume_unique=True), common[old_hash != new_hash]])
    regrouped_at = (old_hash == new_hash) & (old_cluster != new_cluster)
    regrouped = {
        int(face_id): (None if cluster < 0 else int(cluster))
        for face_id, cluster in zip(common[regrouped_at], new_cluster[regrouped_at])
    }
    if len(changed) > MAX_RESCORED_SHARE * max(1, unnamed_count):
        return None
    return Plan(index, np.sort(changed), np.setdiff1d(old_ids, common, assume_unique=True), regrouped, unnamed_count)


def affected_rows(
    queries: QueryVotes, face_ids, vectors, changed_faces, changes: ReferenceChanges, min_similarity: float
) -> np.ndarray:
    """Return a mask of the rows that must be voted again (rules 1-4 of the module docstring)."""
    face_ids = np.asarray(face_ids, dtype=np.int64)
    if not len(queries):
        return np.ones(len(face_ids), dtype=bool)
    position = np.minimum(np.searchsorted(queries.face_ids, face_ids), len(queries) - 1)
    known = queries.face_ids[position] == face_ids
    affected = ~known | np.isin(face_ids, changed_faces)
    if not len(changes):
        return affected
    scores = similarities(vectors, changes.vectors)
    kept = known & queries.kept[position]
    best = queries.best[position]
    tau = queries.tau[position].astype(np.float64)
    other = np.minimum(tau, queries.pm2[position].astype(np.float64))
    same_label = changes.labels[None, :] == best[:, None]
    threshold = np.where(same_label, tau[:, None], other[:, None]) - EPSILON
    affected |= kept & (scores >= threshold).any(axis=1)
    reaches = (scores[:, changes.current] >= min_similarity - EPSILON).any(axis=1)
    affected |= known & ~queries.kept[position] & reaches
    return affected


def merge_candidates(old: dict, drop, added, regrouped: dict) -> dict:
    """Old proposals minus ``drop``, plus ``added``; proposals of regrouped faces take the new group."""
    merged = dict(old)
    for face_id in drop:
        merged.pop(int(face_id), None)
    for face_id, cluster_id in regrouped.items():
        entry = merged.get(face_id)
        if entry is not None and entry[1].cluster_id != cluster_id:
            merged[face_id] = (entry[0], replace(entry[1], cluster_id=cluster_id))
    merged.update((item.face_id, (row, item)) for row, item in added)
    return merged


# Stats that describe how a pass ran rather than what it found.
RUN_STATS = frozenset({"seconds", "mode", "rescored_faces"})


def _close(first, second, tolerance) -> bool:
    if isinstance(first, float) or isinstance(second, float):
        if first is None or second is None:
            return first is second
        return math.isclose(float(first), float(second), rel_tol=0.0, abs_tol=tolerance)
    if isinstance(first, (list, tuple)) and isinstance(second, (list, tuple)):
        return len(first) == len(second) and all(_close(a, b, tolerance) for a, b in zip(first, second))
    if hasattr(first, "__dataclass_fields__") and type(first) is type(second):
        return all(
            _close(getattr(first, name), getattr(second, name), tolerance) for name in first.__dataclass_fields__
        )
    return first == second


def snapshot_differences(first, second, tolerance: float = FLOAT_TOLERANCE, limit: int = 10) -> list[str]:
    """Describe where two snapshots differ: exact on ids, sets and order, floats within ``tolerance``."""
    found = []
    for name in ("proposals", "outliers", "foreign_groups", "cores"):
        left, right = getattr(first, name), getattr(second, name)
        if left is None or right is None:
            if (left is None) != (right is None):
                found.append(f"{name}: pending in only one snapshot")
            continue
        if set(left) != set(right):
            found.append(f"{name}: persons {sorted(set(left) ^ set(right))[:5]}")
            continue
        for person_id in sorted(left):
            items, others = left[person_id], right[person_id]
            if not isinstance(items, list):
                items, others = [items], [others]
            if len(items) != len(others):
                found.append(f"{name}[{person_id}]: {len(items)} != {len(others)} items")
                continue
            for item, other in zip(items, others):
                if not _close(item, other, tolerance):
                    found.append(f"{name}[{person_id}]: {item} != {other}")
                    break
    for name in ("digests", "named"):
        if getattr(first, name) != getattr(second, name):
            found.append(f"{name} differ")
    left = {key: value for key, value in first.stats.items() if key not in RUN_STATS}
    right = {key: value for key, value in second.stats.items() if key not in RUN_STATS}
    if left != right:
        found.append(f"stats: {left} != {right}")
    return found[:limit]
