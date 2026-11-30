import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import numpy as np

from backend.db import schema
from backend.models.clustering import (
    FaceClustering,
    cluster_inbox_faces,
    consolidate_small_clusters,
    split_heterogeneous_clusters,
)
from backend.services.pipeline import ImportProcessor, ImportResources


def vector(degrees, dimension=2):
    radians = np.deg2rad(degrees)
    result = np.zeros(dimension, dtype=np.float32)
    result[:2] = np.cos(radians), np.sin(radians)
    return result


class ClusteringEvidenceTest(unittest.TestCase):
    def test_permutations_preserve_partition_without_bridging_appearance_cores(self):
        values = np.vstack([vector(degrees) for degrees in (0, 38, 76, 0, 76, 0, 76)])
        labels = cluster_inbox_faces(values)
        np.testing.assert_array_equal(labels[[0, 3, 5]], [labels[0]] * 3)
        np.testing.assert_array_equal(labels[[2, 4, 6]], [labels[2]] * 3)
        self.assertNotEqual(labels[0], labels[2])

        rng = np.random.default_rng(17)
        for _ in range(12):
            order = rng.permutation(len(values))
            reordered = cluster_inbox_faces(values[order])[np.argsort(order)]
            np.testing.assert_array_equal(
                labels[:, None] == labels[None, :],
                reordered[:, None] == reordered[None, :],
            )

    def test_streaming_bridge_does_not_absorb_a_conflicting_core(self):
        clusterer = FaceClustering(dim=2)
        values = np.vstack([vector(degrees) for degrees in (0, 34, 68, 0, 68, 0, 68)])
        labels, _ = clusterer.add_and_assign(values, allow_person_matches=False)
        np.testing.assert_array_equal(labels[[0, 3, 5]], [labels[0]] * 3)
        np.testing.assert_array_equal(labels[[2, 4, 6]], [labels[2]] * 3)
        self.assertNotEqual(labels[0], labels[2])

    def test_duplicate_capture_does_not_create_consolidation_consensus(self):
        values = np.vstack([vector(degrees) for degrees in (0, 5, 10, 18)])
        labels = np.array([1, 1, 1, 2])
        repeated = consolidate_small_clusters(
            values, labels, 0.02, capture_ids=["burst", "burst", "burst", "new"]
        )
        independent = consolidate_small_clusters(
            values, labels, 0.02, capture_ids=["a", "b", "c", "new"]
        )
        self.assertEqual(repeated.tolist(), [1, 1, 1, 2])
        self.assertEqual(independent.tolist(), [1, 1, 1, 1])

    def test_named_neighbors_do_not_consume_unknown_neighbor_budget(self):
        known = np.tile(vector(0), (64, 1))
        unknown = np.tile(vector(20), (3, 1))
        clusterer = FaceClustering(dim=2)
        clusterer.load_existing(
            np.vstack([known, unknown]),
            np.array([50] * len(known) + [7] * len(unknown)),
            person_ids=np.array([3] * len(known) + [-1] * len(unknown)),
        )
        labels, _ = clusterer.add_and_assign(
            vector(0)[None, :], allow_person_matches=False
        )
        self.assertEqual(labels.tolist(), [7])

    def test_clear_minor_appearance_group_requires_a_supported_core(self):
        values = np.vstack([vector(0)] * 24 + [vector(130)] * 2)
        labels = np.ones(len(values), dtype=int)
        split = split_heterogeneous_clusters(values, labels, 0.5, separate_small_outliers=True)
        repeated = split_heterogeneous_clusters(
            values, labels, 0.5, separate_small_outliers=True,
            capture_ids=["one-burst"] * 24 + ["a", "b"],
        )
        self.assertEqual(split.tolist(), [1] * 24 + [2, 2])
        np.testing.assert_array_equal(repeated, labels)

    def test_import_reuses_inbox_without_merging_distinct_boxes_or_writing_to_named_group(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(schema, "DB_PATH", str(root / "library.sqlite")):
                schema.init_db(scan_sources=False)
                with closing(schema.get_conn()) as conn, conn:
                    conn.execute("INSERT INTO person(id, name) VALUES (1, 'Anna')")
                    conn.execute("INSERT INTO cluster(id, person_id) VALUES (7, NULL), (50, 1)")
                    for image_id in range(1, 69):
                        filename = f"{image_id}.jpg"
                        conn.execute(
                            "INSERT INTO image(id, path, directory, filename) VALUES (?, ?, ?, ?)",
                            (image_id, str(root / filename), directory, filename),
                        )
                        if image_id == 68:
                            continue
                        named = image_id <= 64
                        conn.execute(
                            """INSERT INTO face(image_id, cluster_id, embedding, bbox_x, bbox_y, bbox_w, bbox_h)
                               VALUES (?, ?, ?, 0, 0, 20, 20)""",
                            (image_id, 50 if named else 7, vector(0 if named else 20, 512).tobytes()),
                        )
                    conn.commit()
                    resources = ImportResources()
                    processor = ImportProcessor(resources)
                    processor._commit_faces(
                        conn.cursor(), conn, 68,
                        [{"embedding": vector(0, 512), "bbox": box} for box in
                         ((0, 0, 20, 20), (1, 1, 20, 20), (50, 50, 20, 20))],
                        resources.get_clusterer(), 0.5, None,
                    )
                    imported = [tuple(row) for row in conn.execute(
                        """SELECT f.cluster_id, c.person_id FROM face f
                           JOIN cluster c ON c.id = f.cluster_id WHERE image_id = 68 ORDER BY f.id"""
                    )]
                    self.assertEqual(imported[:2], [(7, None), (7, None)])
                    self.assertEqual(len(imported), 3)
                    self.assertGreater(imported[2][0], 50)
                    self.assertIsNone(imported[2][1])
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM face WHERE cluster_id = 50").fetchone()[0], 64)
