import unittest
from unittest.mock import patch

import numpy as np

from backend.models.clustering import FaceClustering


class ClusteringCapacityTest(unittest.TestCase):
    def test_inbox_growth_matches_a_preallocated_index(self):
        embeddings = np.eye(12, dtype=np.float32)
        grown = FaceClustering(dim=12, capacity=2)
        control = FaceClustering(dim=12, capacity=len(embeddings))

        for embedding in embeddings:
            expected = control.add_and_assign(embedding[None], allow_person_matches=False)
            actual = grown.add_and_assign(embedding[None], allow_person_matches=False)
            np.testing.assert_array_equal(actual, expected)

        self.assertEqual(grown.index.get_current_count(), len(embeddings))
        self.assertGreaterEqual(grown.index.get_max_elements(), len(embeddings))

    def test_mixed_load_grows_both_existing_indexes_and_named_append(self):
        def vectors(angles):
            radians = np.deg2rad(angles)
            return np.column_stack((np.cos(radians), np.sin(radians))).astype(np.float32)

        grown = FaceClustering(dim=2, capacity=2)
        control = FaceClustering(dim=2, capacity=20)
        for clusterer in (grown, control):
            clusterer.load_existing(vectors([0, 5, 180, 185]), np.array([10, 10, 20, 20]),
                                    np.array([1, 1, -1, -1]))
            clusterer.load_existing(vectors([4, 182]), np.array([10, 20]), np.array([1, -1]))
            self.assertEqual(clusterer.index.get_current_count(), 3)
            self.assertEqual(clusterer._named_index.get_current_count(), 3)

        expected = control.add_and_assign(vectors([3, 183]), distance_threshold=0.1)
        actual = grown.add_and_assign(vectors([3, 183]), distance_threshold=0.1)
        np.testing.assert_array_equal(actual, expected)
        self.assertEqual(actual[0].tolist(), [10, 20])
        self.assertEqual(grown.index.get_current_count(), 4)
        self.assertEqual(grown._named_index.get_current_count(), 4)

    def test_first_load_reserves_each_graph_for_valid_vectors_only(self):
        clusterer = FaceClustering(dim=2, capacity=1)
        clusterer.load_existing(
            np.array([[1, 0], [1, 0], [-1, 0], [-1, 0], [0, 0]], dtype=np.float32),
            np.array([10, 10, 20, 20, 30]),
            np.array([1, 1, -1, -1, -1]),
        )

        self.assertEqual(clusterer.index.get_current_count(), 2)
        self.assertEqual(clusterer._named_index.get_current_count(), 2)
        self.assertNotIn(4, clusterer._internal_to_cluster)

    def test_failed_reserve_leaves_current_embeddings_and_assignment_ids_intact(self):
        clusterer = FaceClustering(dim=2, capacity=1)
        first, second = np.eye(2, dtype=np.float32)
        clusterer.add_and_assign(first[None])

        with patch.object(clusterer, "_reserve_index", side_effect=MemoryError):
            with self.assertRaises(MemoryError):
                clusterer.add_and_assign(second[None])

        self.assertEqual(clusterer.index.get_current_count(), 1)
        labels, ids = clusterer.add_and_assign(second[None])
        self.assertEqual(labels.tolist(), [2])
        self.assertEqual(ids.tolist(), [1])
