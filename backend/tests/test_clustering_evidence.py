import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

from backend.db import schema
from backend.models.clustering import (
    FaceClustering,
    _exact_crop_representatives,
    cluster_inbox_faces,
    consolidate_small_clusters,
    split_heterogeneous_clusters,
)
from backend.services.capture_evidence import capture_evidence
from backend.services.pipeline import ImportProcessor, ImportResources
from backend.services.reclustering import recluster_unassigned_faces


def vector(degrees, dimension=2):
    radians = np.deg2rad(degrees)
    result = np.zeros(dimension, dtype=np.float32)
    result[:2] = np.cos(radians), np.sin(radians)
    return result


class ClusteringEvidenceTest(unittest.TestCase):
    def test_exact_equivalent_copies_do_not_change_the_original_rebuild_partition(self):
        angles = [-71, -27, 2, 22, 46, 71, 84, 91]
        values = np.vstack([vector(angle) for angle in angles + [84] * 16])
        photos = list(range(len(values)))
        captures = [
            capture_evidence({"image_id": photo, "visual_hash": "copy" if photo == 6 or photo >= 8 else None})
            for photo in photos
        ]
        boxes = [(0, 0, 30, 30)] * len(photos)
        original = cluster_inbox_faces(
            values[:8],
            0.3,
            photo_ids=photos[:8],
            capture_ids=captures[:8],
            boxes=boxes[:8],
        )
        order = np.random.default_rng(78).permutation(len(values))
        copied = cluster_inbox_faces(
            values[order],
            0.3,
            photo_ids=np.asarray(photos)[order],
            capture_ids=np.asarray(captures)[order],
            boxes=np.asarray(boxes)[order],
        )[np.argsort(order)]
        np.testing.assert_array_equal(original[:, None] == original, copied[:8, None] == copied[:8])
        self.assertTrue(np.all(copied[8:] == copied[6]))

    def test_seed_crops_require_exact_photo_and_valid_overlapping_boxes(self):
        photos = list(range(7))
        captures = [
            capture_evidence(
                {
                    "image_id": photo,
                    "visual_hash": "exact" if photo < 6 else "different",
                    "directory": "/photos",
                    "captured_at": "2024-10-01T12:00:00",
                }
            )
            for photo in photos
        ]
        boxes = [(0, 0, 30, 30), (2, 2, 30, 30), (50, 50, 30, 30), (52, 52, 30, 30), None, (0, 0, 0, 0), (0, 0, 30, 30)]
        representatives = _exact_crop_representatives(range(7), photos, captures, boxes)
        self.assertEqual(list(representatives.values()), [0, 0, 2, 2, 4, 5, 6])
        overlap_chain = [(0, 0, 30, 30), (8, 0, 30, 30), (-8, 0, 30, 30)]
        representatives = _exact_crop_representatives(range(3), photos[:3], captures[:3], overlap_chain)
        self.assertEqual(list(representatives.values()), [0, 0, 2])

    def test_exact_copies_do_not_dominate_final_split_centers_or_radius(self):
        angles = [0, 1, -1, 2, 59, 60, 61, 62] + [60] * 16
        values = np.vstack([vector(angle) for angle in angles])
        photos = list(range(len(angles)))
        boxes = [(0, 0, 30, 30)] * len(angles)
        captures = [
            capture_evidence({"image_id": photo, "visual_hash": "copy" if photo == 5 or photo >= 8 else None})
            for photo in photos
        ]
        labels = np.ones(len(angles), dtype=int)
        independent = split_heterogeneous_clusters(values, labels, 0.3, photo_ids=photos, boxes=boxes)
        aliases = split_heterogeneous_clusters(
            values,
            labels,
            0.3,
            capture_ids=captures,
            photo_ids=photos,
            boxes=boxes,
        )
        self.assertEqual(independent[:8].tolist(), [1] * 4 + [2] * 4)
        np.testing.assert_array_equal(aliases, labels)

    def test_final_tiny_split_counts_independent_crops_and_carries_eligible_copies(self):
        angles = [0] * 12 + [130, 131, 132, 130]
        values = np.vstack([vector(angle) for angle in angles])
        photos = list(range(len(angles)))
        labels = np.ones(len(angles), dtype=int)
        boxes = [(0, 0, 30, 30)] * 14 + [(50, 50, 30, 30), (1, 1, 30, 30)]
        captures = [
            capture_evidence({"image_id": photo, "visual_hash": "copy" if photo >= 12 else None}) for photo in photos
        ]
        kwargs = {"capture_ids": captures, "photo_ids": photos, "boxes": boxes, "separate_small_outliers": True}
        split = split_heterogeneous_clusters(values, labels, 0.5, **kwargs)
        self.assertEqual(split.tolist(), [1] * 12 + [2, 2, 3, 2])
        protected = split_heterogeneous_clusters(
            values,
            labels,
            0.5,
            movable_mask=np.arange(len(angles)) != 15,
            **kwargs,
        )
        np.testing.assert_array_equal(protected, labels)

    def test_exact_photo_aliases_protect_disjoint_boxes_but_allow_overlapping_crops(self):
        values = np.vstack([vector(0), vector(5)])
        photos = [10, 11]
        for field in ("visual_hash", "content_hash", "captured_at"):
            ordinary = capture_evidence({"image_id": 10, "directory": "/photos", field: "2024-01-01T10:00:00"})
            duplicate = capture_evidence({"image_id": 11, "directory": "/photos", field: "2024-01-01T10:00:00"})
            for second_box in ((2, 2, 20, 20), (50, 50, 20, 20)):
                expect_group = second_box[0] == 2 or field == "captured_at"
                context = {
                    "capture_ids": [ordinary, duplicate],
                    "photo_ids": photos,
                    "boxes": [(0, 0, 20, 20), second_box],
                }
                with self.subTest(field=field, second_box=second_box):
                    offline = cluster_inbox_faces(values, **context)
                    self.assertEqual(offline[0] == offline[1], expect_group)
                    online = FaceClustering(dim=2, capacity=len(values))
                    online.load_existing(values[:1], np.array([7]), **{key: rows[:1] for key, rows in context.items()})
                    labels, _ = online.add_and_assign(
                        values[1:],
                        allow_person_matches=False,
                        **{key: rows[1:] for key, rows in context.items()},
                    )
                    self.assertEqual(labels[0] == 7, expect_group)

    def test_consolidation_keeps_distinct_boxes_across_aliases(self):
        values = np.vstack([vector(angle) for angle in (0, 5, 10, 18)])
        photos = [1, 2, 3, 4]
        captures = [
            capture_evidence({"image_id": photo, "visual_hash": "exact" if photo in (1, 4) else None})
            for photo in photos
        ]
        labels = consolidate_small_clusters(
            values,
            np.array([1, 1, 1, 2]),
            0.02,
            capture_ids=captures,
            photo_ids=photos,
            boxes=[(0, 0, 20, 20)] * 3 + [(50, 50, 20, 20)],
        )
        self.assertEqual(labels.tolist(), [1, 1, 1, 2])

        values = np.vstack([vector(angle) for angle in (0, 1, 2, 7, 8)])
        photos = [1, 2, 3, 4, 5]
        captures = [
            capture_evidence({"image_id": photo, "visual_hash": "exact" if photo > 3 else None}) for photo in photos
        ]
        legacy_source = consolidate_small_clusters(
            values,
            np.array([1, 1, 1, 2, 2]),
            0.5,
            capture_ids=captures,
            photo_ids=photos,
            boxes=[(0, 0, 20, 20)] * 4 + [(50, 50, 20, 20)],
        )
        self.assertEqual(legacy_source.tolist(), [1, 1, 1, 2, 2])

    def test_exact_copies_have_one_centroid_vote_after_streaming_or_replay(self):
        values = np.vstack([vector(angle) for angle in [0, -1] + [35] * 24])
        photos = list(range(1, 27))
        captures = [
            capture_evidence({"image_id": photo, "visual_hash": "copies" if photo > 2 else None}) for photo in photos
        ]
        boxes = [(0, 0, 20, 20)] * len(photos)
        online = FaceClustering(dim=2, capacity=27)
        labels, _ = online.add_and_assign(
            values, allow_person_matches=False, capture_ids=captures, photo_ids=photos, boxes=boxes
        )
        replay = FaceClustering(dim=2, capacity=27)
        replay.load_existing(values, labels, capture_ids=captures, photo_ids=photos, boxes=boxes)
        np.testing.assert_array_equal(replay._cluster_centroid(1), online._cluster_centroid(1))
        for model in (online, replay):
            self.assertEqual(model.add_and_assign(vector(-28)[None, :], allow_person_matches=False)[0].tolist(), [1])

    def test_import_and_full_rebuild_keep_distinct_crops_from_exact_photo_copies_apart(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(schema, "DB_PATH", str(root / "library.sqlite")):
                schema.init_db(scan_sources=False)
                with closing(schema.get_conn()) as conn, conn:
                    resources = ImportResources()
                    processor = ImportProcessor(resources)
                    for filename, hash_letter, angle, x in (("original.jpg", "a", 0, 10), ("copy.png", "b", 5, 100)):
                        image_id = conn.execute(
                            """INSERT INTO image(path, filename, directory, content_hash, visual_hash)
                               VALUES (?, ?, ?, ?, ?)""",
                            (str(root / filename), filename, directory, hash_letter * 64, "identical pixels"),
                        ).lastrowid
                        conn.commit()
                        processor._commit_faces(
                            conn.cursor(),
                            conn,
                            image_id,
                            [{"embedding": vector(angle, 512), "bbox": (x, 10, 30, 30)}],
                            resources.get_clusterer(),
                            0.5,
                            None,
                        )
                    self.assertEqual(conn.execute("SELECT COUNT(DISTINCT cluster_id) FROM face").fetchone()[0], 2)
                    self.assertEqual(recluster_unassigned_faces(), 2)
                    self.assertEqual(conn.execute("SELECT COUNT(DISTINCT cluster_id) FROM face").fetchone()[0], 2)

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
        repeated = consolidate_small_clusters(values, labels, 0.02, capture_ids=["burst", "burst", "burst", "new"])
        independent = consolidate_small_clusters(values, labels, 0.02, capture_ids=["a", "b", "c", "new"])
        self.assertEqual(repeated.tolist(), [1, 1, 1, 2])
        self.assertEqual(independent.tolist(), [1, 1, 1, 1])

    def test_consolidation_needs_two_independent_cross_group_links(self):
        for angles, captures in (
            ((0, 1, 2, 57, 63), ["a", "b", "c", "d", "e"]),
            ((0, 6, 9, 67.5, 68.5), ["a", "b", "c", "d", "e"]),
            ((0, 2, 8, 60.5, 61.5), ["a", "b", "c", "b", "c"]),
        ):
            with self.subTest(angles=angles):
                values = np.vstack([vector(angle) for angle in angles])
                result = consolidate_small_clusters(
                    values,
                    np.array([1, 1, 1, 2, 2]),
                    0.5,
                    capture_ids=captures,
                )
                self.assertEqual(result.tolist(), [1, 1, 1, 2, 2])

    def test_consolidation_keeps_independent_support_and_checks_distinct_boxes(self):
        values = np.vstack([vector(angle) for angle in (0, 1, 2, 57, 58)])
        labels = np.array([1, 1, 1, 2, 2])
        captures = ["a", "b", "c", "d", "e"]
        supported = consolidate_small_clusters(values, labels, 0.5, capture_ids=captures)
        same_photo = consolidate_small_clusters(
            values,
            labels,
            0.5,
            capture_ids=captures,
            photo_ids=[1, 2, 3, 4, 1],
            boxes=[(0, 0, 20, 20)] * 4 + [(50, 50, 20, 20)],
        )
        self.assertEqual(supported.tolist(), [1, 1, 1, 1, 1])
        self.assertEqual(same_photo.tolist(), [1, 1, 1, 2, 2])

    def test_named_neighbors_do_not_consume_unknown_neighbor_budget(self):
        known = np.tile(vector(0), (64, 1))
        unknown = np.tile(vector(20), (3, 1))
        clusterer = FaceClustering(dim=2)
        clusterer.load_existing(
            np.vstack([known, unknown]),
            np.array([50] * len(known) + [7] * len(unknown)),
            person_ids=np.array([3] * len(known) + [-1] * len(unknown)),
        )
        labels, _ = clusterer.add_and_assign(vector(0)[None, :], allow_person_matches=False)
        self.assertEqual(labels.tolist(), [7])

    def test_inbox_retries_only_saturated_capture_neighborhoods_with_a_bounded_budget(self):
        rng = np.random.default_rng(43)
        for copies, expected_label, budgets in (
            (63, 7, [64]),
            (64, 7, [64, 66]),
            (200, 7, [64, 202]),
            (300, 8, [64, 256]),
        ):
            captures = np.array(["burst"] * copies + ["first", "second"])
            for shuffled in (False, True):
                burst = np.linspace(-2, 2, copies) if shuffled else [0] * copies
                values = np.vstack([vector(angle) for angle in burst] + [vector(20), vector(21)])
                order = rng.permutation(len(values)) if shuffled else np.arange(len(values))
                with self.subTest(copies=copies, shuffled=shuffled):
                    model = FaceClustering(dim=2, capacity=len(values) + 1)
                    model.load_existing(values[order], np.full(len(values), 7), capture_ids=captures[order])
                    model.index = Mock(wraps=model.index)
                    labels, _ = model.add_and_assign(vector(0)[None, :], allow_person_matches=False)
                    self.assertEqual(labels.tolist(), [expected_label])
                    self.assertEqual([call.kwargs["k"] for call in model.index.knn_query.call_args_list], budgets)

    def test_burst_retry_keeps_ambiguity_and_same_photo_guards(self):
        values = np.vstack([vector(0)] * 64 + [vector(20)] * 2 + [vector(8)])
        labels = np.array([7] * 66 + [8])
        captures = ["burst"] * 64 + ["first", "second", "rival"]
        model = FaceClustering(dim=2, capacity=len(values) + 1)
        model.load_existing(values, labels, capture_ids=captures)
        model.index = Mock(wraps=model.index)
        result, _ = model.add_and_assign(vector(0)[None, :], allow_person_matches=False)
        self.assertEqual(result.tolist(), [9])
        self.assertEqual([call.kwargs["k"] for call in model.index.knn_query.call_args_list], [64, 67])

        photo_ids = [None] * 64 + [33, None]
        boxes = [None] * 64 + [(0, 0, 20, 20), None]
        model = FaceClustering(dim=2, capacity=len(values))
        model.load_existing(values[:66], labels[:66], capture_ids=captures[:66], photo_ids=photo_ids, boxes=boxes)
        model.index = Mock(wraps=model.index)
        result, _ = model.add_and_assign(
            vector(0)[None, :],
            allow_person_matches=False,
            photo_ids=[33],
            boxes=[(50, 50, 20, 20)],
        )
        self.assertEqual(result.tolist(), [8])
        self.assertEqual([call.kwargs["k"] for call in model.index.knn_query.call_args_list], [64])

    def test_capped_burst_search_does_not_choose_an_unopposed_runner_up(self):
        vectors = [vector(0)] * 251 + [vector(20)] * 4 + [vector(40)] * 2 + [vector(6)]
        captures = ["burst"] * 255 + ["first", "second", "rival"]
        model = FaceClustering(dim=2, capacity=len(vectors) + 1)
        model.load_existing(np.vstack(vectors), np.array([7] * 257 + [8]), capture_ids=captures)
        model.index = Mock(wraps=model.index)
        result, _ = model.add_and_assign(vector(0)[None, :], allow_person_matches=False)
        self.assertEqual(result.tolist(), [9])
        self.assertEqual([call.kwargs["k"] for call in model.index.knn_query.call_args_list], [64, 256])

    def test_incomplete_burst_index_search_leaves_face_unassigned(self):
        values = np.vstack([vector(0)] * 64 + [vector(20), vector(21)])
        model = FaceClustering(dim=2, capacity=len(values) + 1)
        model.load_existing(values, np.full(len(values), 7), capture_ids=["burst"] * 64 + ["first", "second"])
        native = model.index
        model.index = Mock(wraps=native)

        def query(row, *, k):
            if k > 64:
                raise RuntimeError("HNSW returned too few neighbors; increase ef")
            return native.knn_query(row, k=k)

        model.index.knn_query.side_effect = query
        result, _ = model.add_and_assign(vector(0)[None, :], allow_person_matches=False)
        self.assertEqual(result.tolist(), [8])
        self.assertEqual([call.kwargs["k"] for call in model.index.knn_query.call_args_list], [64, 66])

    def test_clear_minor_appearance_group_requires_a_supported_core(self):
        values = np.vstack([vector(0)] * 24 + [vector(130)] * 2)
        labels = np.ones(len(values), dtype=int)
        split = split_heterogeneous_clusters(values, labels, 0.5, separate_small_outliers=True)
        repeated = split_heterogeneous_clusters(
            values,
            labels,
            0.5,
            separate_small_outliers=True,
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
                        conn.cursor(),
                        conn,
                        68,
                        [
                            {"embedding": vector(0, 512), "bbox": box}
                            for box in ((0, 0, 20, 20), (1, 1, 20, 20), (50, 50, 20, 20))
                        ],
                        resources.get_clusterer(),
                        0.5,
                        None,
                    )
                    imported = [
                        tuple(row)
                        for row in conn.execute(
                            """SELECT f.cluster_id, c.person_id FROM face f
                           JOIN cluster c ON c.id = f.cluster_id WHERE image_id = 68 ORDER BY f.id"""
                        )
                    ]
                    self.assertEqual(imported[:2], [(7, None), (7, None)])
                    self.assertEqual(len(imported), 3)
                    self.assertGreater(imported[2][0], 50)
                    self.assertIsNone(imported[2][1])
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM face WHERE cluster_id = 50").fetchone()[0], 64)
