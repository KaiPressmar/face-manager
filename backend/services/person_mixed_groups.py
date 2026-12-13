"""Find a foreign subset inside one of a person's groups (#294-6).

The foreign-group check of the face scores (``person_face_scoring._detect_foreign_groups``)
compares a person's groups as wholes. When a few faces of someone else sit in
the same group as the person's own faces, typically after a mixed group was
named as a whole, the group's centre follows the majority and the subset is
never reported. This module splits such a group in two before that check.

A group is split only when a deterministic 2-means finds two clearly separate
sides: each with at least ``min_faces`` faces and their centres at least
``SPLIT_DISTANCE`` apart. On real faces (LFW, 163 single-person groups of at
least six faces) no such split occurred; the same person with another look
lies well below that distance, unrelated people well above it. Confirmed
references are human decisions: a side holding one is never the side split
off, and a group with confirmed references on both sides is not split.

The split only changes what is shown. The split-off side gets a synthetic
negative unit key, stable while the same faces are there; nothing is written.
"""

from __future__ import annotations

import hashlib
import threading

import numpy as np

# Two sides of one group this far apart (1 - cosine of their centres) are two people.
# Faces lie a median 0.18 from their own person's centre (LFW); relatives 0.55-0.89
# and unrelated people at least 0.64 (p1 0.82) apart.
SPLIT_DISTANCE = 0.5
SPLIT_ITERATIONS = 10
# The same as ``person_face_scoring.FOREIGN_GROUP_MIN_FACES``.
MIN_SIDE_FACES = 3
# Unit keys: cluster ids are positive, -1 marks a face without a group; a split-off side
# gets -(lowest face id + 1), so face ids >= 1 give keys <= -2.
NO_UNIT = -1

_cache_lock = threading.Lock()
# Split results of the last call, keyed by what decides them (see ``_unit_key``).
_cache: dict[bytes, np.ndarray | None] = {}


def _normalized_sum(vectors) -> np.ndarray:
    total = vectors.sum(axis=0, dtype=np.float64)
    return total / max(float(np.linalg.norm(total)), 1e-12)


def split_unit(vectors, face_ids=None, trusted=None, *, min_faces: int = MIN_SIDE_FACES) -> np.ndarray | None:
    """Return a mask of the faces to split off one group, or None to keep it whole.

    Deterministic 2-means on the normalized vectors: the seeds are the face
    farthest from the group's centre and the face farthest from that one. The
    rows are taken in face id order, so the result does not depend on their
    order. The smaller side is split off; between equal sides, the one without
    the lowest face id. A side with a confirmed (``trusted``) face is never
    split off: the other side is, unless it holds one as well.
    """
    vectors = np.asarray(vectors, dtype=np.float32)
    count = len(vectors)
    if count < 2 * min_faces:
        return None
    face_ids = np.arange(count) if face_ids is None else np.asarray(face_ids, dtype=np.int64)
    order = np.argsort(face_ids, kind="stable")
    ordered = vectors[order].astype(np.float64)
    first = int(np.argmin(ordered @ _normalized_sum(ordered)))
    second = int(np.argmin(ordered @ ordered[first]))
    if first == second:
        return None
    centres = np.vstack([ordered[first], ordered[second]])
    side = None
    for _ in range(SPLIT_ITERATIONS):
        similarity = ordered @ centres.T
        assigned = similarity[:, 1] > similarity[:, 0]
        if side is not None and np.array_equal(assigned, side):
            break
        side = assigned
        if side.all() or not side.any():
            return None
        centres = np.vstack([_normalized_sum(ordered[~side]), _normalized_sum(ordered[side])])
    sizes = (int((~side).sum()), int(side.sum()))
    if min(sizes) < min_faces or 1.0 - float(centres[0] @ centres[1]) < SPLIT_DISTANCE:
        return None
    # Split off the smaller side; between equal sides the one without the lowest face id (row 0).
    off = side if sizes[1] < sizes[0] or (sizes[1] == sizes[0] and not side[0]) else ~side
    if trusted is not None:
        confirmed = np.asarray(trusted, dtype=bool)[order]
        if confirmed[off].any():
            if confirmed[~off].any():
                return None  # Someone confirmed faces on both sides as this person.
            off = ~off
    mask = np.zeros(count, dtype=bool)
    mask[order[off]] = True
    return mask


def _unit_key(unit, face_ids, trusted, vectors, min_faces) -> bytes:
    """What decides a unit's split; the leading values of each vector stand in for it."""
    digest = hashlib.blake2b(digest_size=16)
    for part in (np.asarray([unit, min_faces], dtype=np.int64), face_ids, trusted,
                 np.asarray([SPLIT_DISTANCE, SPLIT_ITERATIONS], dtype=np.float64),
                 np.ascontiguousarray(vectors[:, :8])):
        digest.update(np.ascontiguousarray(part).tobytes())
    return digest.digest()


def split_mixed_units(unit_keys, face_ids, vectors, trusted, *, min_faces: int = MIN_SIDE_FACES,
                      can_continue=lambda: True) -> np.ndarray | None:
    """Return the unit key of every row after splitting mixed groups.

    ``unit_keys`` are the rows' group ids (``NO_UNIT`` for none); rows of one
    unit belong to one person. A split-off side gets the key ``-(lowest face
    id of the side + 1)``. Results are reused for units whose faces, vectors
    and confirmations did not change since the last call, so that a pass
    after a small change re-splits only the groups it touched.
    Returns None when ``can_continue`` turns false.
    """
    keys = np.asarray(unit_keys, dtype=np.int64).copy()
    face_ids = np.asarray(face_ids, dtype=np.int64)
    trusted = np.asarray(trusted, dtype=bool)
    if len(keys) < 2 * min_faces:
        return keys
    units, inverse, counts = np.unique(keys, return_inverse=True, return_counts=True)
    candidates = np.flatnonzero((counts >= 2 * min_faces) & (units != NO_UNIT))
    if not len(candidates):
        with _cache_lock:
            _cache.clear()
        return keys
    order = np.argsort(inverse, kind="stable")
    starts = np.concatenate([[0], np.cumsum(counts)])
    with _cache_lock:
        previous = dict(_cache)
    current = {}
    for position, unit in enumerate(candidates):
        if position % 64 == 0 and not can_continue():
            return None
        rows = order[starts[unit]:starts[unit + 1]]
        unit_vectors = vectors[rows]
        key = _unit_key(int(units[unit]), face_ids[rows], trusted[rows], unit_vectors, min_faces)
        if key in previous:
            off = previous[key]
        else:
            mask = split_unit(unit_vectors, face_ids[rows], trusted[rows], min_faces=min_faces)
            off = None if mask is None else np.sort(face_ids[rows][mask])
        current[key] = off
        if off is not None:
            keys[rows[np.isin(face_ids[rows], off)]] = -(int(off[0]) + 1)
    with _cache_lock:
        _cache.clear()
        _cache.update(current)
    return keys


def reset_split_cache() -> None:
    with _cache_lock:
        _cache.clear()
