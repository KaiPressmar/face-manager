import unittest
from unittest.mock import Mock, patch

import hnswlib

import numpy as np

from backend.models.clustering import consolidate_small_clusters


class ClusterConsolidationTest(unittest.TestCase):
    @staticmethod
    def _vector(angle_degrees: float) -> np.ndarray:
        angle = np.deg2rad(angle_degrees)
        return np.array([np.cos(angle), np.sin(angle)], dtype=np.float32)

    def test_singleton_joins_larger_cluster_with_neighbor_consensus(self):
        embeddings = np.vstack([self._vector(0), self._vector(5), self._vector(10), self._vector(18)])

        result = consolidate_small_clusters(
            embeddings,
            np.array([1, 1, 1, 2]),
            distance_threshold=0.02,
        )

        self.assertEqual(result.tolist(), [1, 1, 1, 1])

    def test_two_face_cluster_requires_both_members_to_agree(self):
        embeddings = np.vstack(
            [
                self._vector(0),
                self._vector(5),
                self._vector(10),
                self._vector(18),
                self._vector(80),
            ]
        )

        result = consolidate_small_clusters(
            embeddings,
            np.array([1, 1, 1, 2, 2]),
            distance_threshold=0.02,
        )

        self.assertEqual(result.tolist(), [1, 1, 1, 2, 2])

    def test_ambiguous_singleton_is_not_merged(self):
        embeddings = np.vstack(
            [
                self._vector(0),
                self._vector(4),
                self._vector(8),
                self._vector(32),
                self._vector(36),
                self._vector(40),
                self._vector(20),
            ]
        )

        result = consolidate_small_clusters(
            embeddings,
            np.array([1, 1, 1, 2, 2, 2, 3]),
            distance_threshold=0.08,
        )

        self.assertEqual(result[-1], 3)

    def test_immovable_existing_cluster_is_not_changed(self):
        embeddings = np.vstack([self._vector(0), self._vector(5), self._vector(10), self._vector(18)])

        result = consolidate_small_clusters(
            embeddings,
            np.array([1, 1, 1, 2]),
            distance_threshold=0.02,
            movable_mask=np.array([False, False, False, False]),
        )

        self.assertEqual(result.tolist(), [1, 1, 1, 2])

    def test_dense_targets_need_no_refinement_graph(self):
        embeddings = np.vstack([self._vector(angle) for angle in [0, 1, 2, 20, 21, 22]])
        labels = np.array([1, 1, 1, 2, 2, 2])

        with patch("backend.models.clustering.hnswlib.Index") as index:
            np.testing.assert_array_equal(consolidate_small_clusters(embeddings, labels, 0.1), labels)
        index.assert_not_called()

    def test_queries_only_movable_source_rows_and_preserves_merges(self):
        embeddings = np.vstack([self._vector(angle) for angle in [0, 5, 10, 18, 19]])
        labels = np.array([1, 1, 1, 2, 3])
        index = Mock(wraps=hnswlib.Index(space="cosine", dim=2))

        with patch("backend.models.clustering.hnswlib.Index", return_value=index):
            result = consolidate_small_clusters(
                embeddings,
                labels,
                0.02,
                movable_mask=np.array([True, True, True, True, False]),
            )

        self.assertEqual(result.tolist(), [1, 1, 1, 1, 3])
        self.assertEqual(len(index.add_items.call_args.args[0]), 5)
        self.assertEqual(len(index.knn_query.call_args.args[0]), 1)

    def test_refinement_can_cancel_without_querying_remaining_batches(self):
        rng = np.random.default_rng(42)
        embeddings = rng.standard_normal((1100, 16)).astype(np.float32)
        labels = np.concatenate((np.zeros(3, dtype=int), np.arange(1, len(embeddings) - 2)))
        index = Mock(wraps=hnswlib.Index(space="cosine", dim=16))

        class Cancelled(Exception):
            pass

        def check_cancelled():
            if index.knn_query.called:
                raise Cancelled

        with patch("backend.models.clustering.hnswlib.Index", return_value=index):
            with self.assertRaises(Cancelled):
                consolidate_small_clusters(embeddings, labels, 0.02, check_cancelled=check_cancelled)

        index.knn_query.assert_called_once()
        self.assertEqual(len(index.knn_query.call_args.args[0]), 1024)


if __name__ == "__main__":
    unittest.main()
