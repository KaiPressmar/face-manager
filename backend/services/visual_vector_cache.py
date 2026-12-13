"""Keep the photo vectors of one search index in memory for ranking.

Ranking a text query streams every stored vector out of SQLite and decodes it
in Python batches. The vectors only change when the index or the library
changes, so they are loaded once into one float16 matrix and ranked with a
few array operations. The cache is a performance layer: callers fall back to
the SQL ranking when it declines (too large) and results must be identical.

Scoring uses the same ``einsum`` over float32 rows as the SQL path, so the
scores are bit-identical and ties resolve the same way (best score first,
lowest photo id first).
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Hashable, Iterable
from typing import NamedTuple

import numpy as np

DEFAULT_MAX_BYTES = 150 * 1024 * 1024
_SCORE_CHUNK = 4096
_LOAD_CHUNK = 2048


class VectorMatrix(NamedTuple):
    """Every joined photo of an index. Rows that are not usable stay marked invalid."""

    ids: np.ndarray       # int64 photo ids
    vectors: np.ndarray   # float16, one row per id (zeros for unusable rows)
    valid: np.ndarray     # bool: right size, finite and unit length


class MatrixTooLarge(Exception):
    """Raised by a loader that stopped because the matrix would exceed the budget."""


class RankedVectors(NamedTuple):
    top: list[tuple[int, float]]   # (photo id, score), best first, at most ``limit``
    counted: int                   # usable photos in scope
    unusable: bool                 # a photo in scope had an unusable vector


def build_matrix(
    rows: Iterable[tuple[int, bytes | None]],
    dimensions: int,
    dtype: np.dtype,
    *,
    max_bytes: int = DEFAULT_MAX_BYTES,
    check: Callable[[], None] = lambda: None,
) -> VectorMatrix:
    """Decode ``(photo id, raw vector or None)`` rows. ``MatrixTooLarge`` when over budget."""
    row_bytes = dimensions * dtype.itemsize
    ids: list[int] = []
    chunks: list[np.ndarray] = []
    malformed: list[int] = []
    pending: list[bytes] = []
    total = 0

    def flush() -> None:
        if pending:
            chunks.append(np.frombuffer(b"".join(pending), dtype=dtype).reshape(len(pending), dimensions))
            pending.clear()

    for image_id, raw in rows:
        total += row_bytes
        if total > max_bytes:
            raise MatrixTooLarge
        if not isinstance(raw, bytes) or len(raw) != row_bytes:
            malformed.append(len(ids))
            raw = bytes(row_bytes)
        ids.append(int(image_id))
        pending.append(raw)
        if len(pending) >= _LOAD_CHUNK:
            flush()
            check()
    flush()
    vectors = np.concatenate(chunks) if chunks else np.empty((0, dimensions), dtype=dtype)
    chunks.clear()
    valid = np.ones(len(ids), dtype=bool)
    valid[malformed] = False
    for start in range(0, len(ids), _SCORE_CHUNK):
        part = vectors[start:start + _SCORE_CHUNK].astype(np.float32)
        square_norms = np.einsum("ij,ij->i", part, part)
        valid[start:start + len(part)] &= (square_norms >= 0.9) & (square_norms <= 1.1)
    return VectorMatrix(np.asarray(ids, dtype=np.int64), vectors, valid)


def rank_matrix(
    matrix: VectorMatrix,
    query: np.ndarray,
    limit: int,
    *,
    allowed_ids: Iterable[int] | None = None,
    exclude_id: int | None = None,
    check: Callable[[], None] = lambda: None,
) -> RankedVectors:
    """Rank the photos in scope by cosine score, best first, lowest id on ties."""
    in_scope = np.ones(len(matrix.ids), dtype=bool)
    if exclude_id is not None:
        in_scope &= matrix.ids != exclude_id
    if allowed_ids is not None:
        in_scope &= np.isin(matrix.ids, np.fromiter(allowed_ids, dtype=np.int64))
    usable = in_scope & matrix.valid
    scores = np.empty(len(matrix.ids), dtype=np.float32)
    for start in range(0, len(scores), _SCORE_CHUNK):
        check()
        part = matrix.vectors[start:start + _SCORE_CHUNK].astype(np.float32)
        scores[start:start + len(part)] = np.clip(np.einsum("ij,j->i", part, query), -1, 1)
    usable &= np.isfinite(scores)
    candidates = np.flatnonzero(usable)
    counted = int(candidates.size)
    unusable = bool((in_scope & ~matrix.valid).any())
    if not counted:
        return RankedVectors([], 0, unusable)
    candidate_scores = scores[candidates]
    if counted > limit:
        # Everything at or above the limit-th best score competes for the page.
        cutoff = np.partition(candidate_scores, counted - limit)[counted - limit]
        keep = candidate_scores >= cutoff
        candidates, candidate_scores = candidates[keep], candidate_scores[keep]
    ids = matrix.ids[candidates]
    order = np.lexsort((ids, -candidate_scores.astype(np.float64)))[:limit]
    top = [(int(ids[position]), float(candidate_scores[position])) for position in order]
    return RankedVectors(top, counted, unusable)


class VisualVectorCache:
    """One matrix per index, replaced when its key (signature, version, size) changes."""

    def __init__(self, max_bytes: int = DEFAULT_MAX_BYTES) -> None:
        self.max_bytes = max_bytes
        self._lock = threading.Lock()
        self._key: Hashable | None = None
        self._matrix: VectorMatrix | None = None
        self.loads = 0

    def matrix(self, key: Hashable, load: Callable[[int], VectorMatrix]) -> VectorMatrix | None:
        """Return the matrix for ``key``, loading it once; ``None`` if it exceeds the budget.

        ``load`` receives the byte budget and may raise ``MatrixTooLarge``.
        Concurrent callers wait for one load instead of repeating it. A load
        that fails leaves the previous matrix unused rather than half built.
        """
        with self._lock:
            if self._key == key:
                return self._matrix
            self._key, self._matrix = None, None
            try:
                matrix = load(self.max_bytes)
            except MatrixTooLarge:
                matrix = None
            self.loads += 1
            self._key, self._matrix = key, matrix
            return matrix

    def clear(self) -> None:
        with self._lock:
            self._key, self._matrix = None, None
