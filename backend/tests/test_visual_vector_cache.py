import heapq
import unittest

import numpy as np

from backend.services import visual_vector_cache
from backend.services.visual_vector_cache import (
    MatrixTooLarge,
    VisualVectorCache,
    build_matrix,
    rank_matrix,
)

DTYPE = np.dtype("<f2")


def unit_rows(count, dimensions, seed):
    rng = np.random.default_rng(seed)
    rows = rng.normal(size=(count, dimensions)).astype(np.float32)
    rows /= np.linalg.norm(rows, axis=1, keepdims=True)
    return rows


def reference_rank(ids, rows, query, limit, allowed=None, exclude=None):
    """The ranking of ``VisualSearchService._rank_batches``: 256-row batches and a heap."""
    top, counted = [], 0
    for start in range(0, len(ids), 256):
        batch = [
            (int(image_id), raw)
            for image_id, raw in zip(ids[start : start + 256], rows[start : start + 256])
            if image_id != exclude and (allowed is None or image_id in allowed)
        ]
        if not batch:
            continue
        vectors = np.frombuffer(b"".join(raw for _, raw in batch), dtype=DTYPE).reshape(len(batch), query.size)
        vectors = vectors.astype(np.float32)
        norms = np.einsum("ij,ij->i", vectors, vectors)
        valid = (norms >= 0.9) & (norms <= 1.1)
        scores = np.clip(np.einsum("ij,j->i", vectors, query), -1, 1)
        for position, ((image_id, _), score) in enumerate(zip(batch, scores)):
            if not valid[position] or not np.isfinite(score):
                continue
            counted += 1
            candidate = (0.0, float(score), -image_id)
            if len(top) < limit + 1:
                heapq.heappush(top, candidate)
            elif candidate > top[0]:
                heapq.heapreplace(top, candidate)
    return [(-image_id, score) for _, score, image_id in sorted(top, reverse=True)[:limit]], counted


class VectorMatrixRankingTest(unittest.TestCase):
    def test_scores_ties_and_counts_are_identical_to_the_batch_ranking(self):
        for dimensions in (7, 512, 768):
            count = 9000 + dimensions  # More than two score chunks and no batch multiple.
            rows = unit_rows(count, dimensions, dimensions).astype(DTYPE)
            rows[100:140] = rows[99]  # Many exact ties.
            ids = np.random.default_rng(1).permutation(count * 3)[:count] + 1
            raw = [row.tobytes() for row in rows]
            matrix = build_matrix(zip(map(int, ids), raw), dimensions, DTYPE)
            self.assertTrue(matrix.valid.all())
            query = unit_rows(1, dimensions, 99)[0]
            allowed = {int(image_id) for image_id in ids[::3]}
            for limit in (1, 24, 200):
                for options in ({}, {"allowed": allowed}, {"exclude": int(ids[99])}):
                    with self.subTest(dimensions=dimensions, limit=limit, options=list(options)):
                        expected, counted = reference_rank(ids, raw, query, limit, **options)
                        ranked = rank_matrix(
                            matrix,
                            query,
                            limit,
                            allowed_ids=options.get("allowed"),
                            exclude_id=options.get("exclude"),
                        )
                        self.assertEqual(ranked.top, expected)
                        self.assertEqual(ranked.counted, counted)
                        self.assertFalse(ranked.unusable)

    def test_unusable_rows_are_marked_and_never_ranked(self):
        rows = unit_rows(6, 16, 3).astype(DTYPE)
        raw = [row.tobytes() for row in rows]
        raw[1] = None  # Wrong stored size.
        raw[2] = (rows[2] * 2).astype(DTYPE).tobytes()  # Not unit length.
        raw[3] = np.full(16, np.nan, dtype=DTYPE).tobytes()
        matrix = build_matrix(enumerate(raw, start=1), 16, DTYPE)
        self.assertEqual(matrix.valid.tolist(), [True, False, False, False, True, True])
        query = unit_rows(1, 16, 4)[0]
        ranked = rank_matrix(matrix, query, 10)
        self.assertEqual(sorted(image_id for image_id, _ in ranked.top), [1, 5, 6])
        self.assertEqual((ranked.counted, ranked.unusable), (3, True))
        # An unusable row outside the scope is not reported.
        scoped = rank_matrix(matrix, query, 10, allowed_ids=[1, 5])
        self.assertEqual((scoped.counted, scoped.unusable), (2, False))
        self.assertEqual(rank_matrix(matrix, query, 10, allowed_ids=[]).top, [])
        self.assertEqual(rank_matrix(build_matrix([], 16, DTYPE), query, 10).top, [])

    def test_budget_and_cancellation_stop_the_load(self):
        raw = unit_rows(4, 8, 5).astype(DTYPE)
        with self.assertRaises(MatrixTooLarge):
            build_matrix(enumerate((row.tobytes() for row in raw), start=1), 8, DTYPE, max_bytes=3 * 16)
        checks = []
        with patch_chunk(2):
            build_matrix(enumerate((row.tobytes() for row in raw), start=1), 8, DTYPE, check=lambda: checks.append(1))
        self.assertEqual(len(checks), 2)
        with patch_chunk(2), self.assertRaises(RuntimeError):
            build_matrix(
                enumerate((row.tobytes() for row in raw), start=1),
                8,
                DTYPE,
                check=lambda: (_ for _ in ()).throw(RuntimeError("stale request")),
            )


class patch_chunk:
    def __init__(self, size):
        self.size = size

    def __enter__(self):
        self.saved = visual_vector_cache._LOAD_CHUNK
        visual_vector_cache._LOAD_CHUNK = self.size

    def __exit__(self, *exc):
        visual_vector_cache._LOAD_CHUNK = self.saved


class VisualVectorCacheTest(unittest.TestCase):
    def test_loads_once_per_key_and_remembers_a_refusal(self):
        cache = VisualVectorCache(max_bytes=1000)
        loads = []

        def load(budget):
            loads.append(budget)
            return build_matrix([(1, unit_rows(1, 4, 1)[0].astype(DTYPE).tobytes())], 4, DTYPE)

        first = cache.matrix("a", load)
        self.assertIs(cache.matrix("a", load), first)
        self.assertIsNot(cache.matrix("b", load), first)
        self.assertEqual(loads, [1000, 1000])

        def too_large(budget):
            raise MatrixTooLarge

        self.assertIsNone(cache.matrix("c", too_large))
        self.assertIsNone(cache.matrix("c", load))
        self.assertEqual(len(loads), 2)
        cache.clear()
        self.assertIsNotNone(cache.matrix("c", load))

    def test_failed_load_leaves_nothing_behind(self):
        cache = VisualVectorCache()
        cache.matrix("a", lambda budget: build_matrix([(1, bytes(8))], 4, DTYPE))

        def broken(budget):
            raise RuntimeError("cancelled")

        with self.assertRaises(RuntimeError):
            cache.matrix("b", broken)
        loads = []
        cache.matrix("a", lambda budget: loads.append(1) or build_matrix([], 4, DTYPE))
        self.assertEqual(loads, [1])


if __name__ == "__main__":
    unittest.main()
