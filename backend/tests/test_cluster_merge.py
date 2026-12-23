import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import numpy as np

from backend.db import schema
from backend.models.clustering import FaceClustering, cluster_inbox_faces
from backend.services import clustering_profile, storage
from backend.services.cluster_merge import (
    MergeConstraints,
    derive_merge_thresholds,
    group_merge_threshold,
    load_merge_constraints,
    merge_clusters_by_centroid,
)


def _unit(values):
    values = np.asarray(values, dtype=np.float32)
    return values / np.linalg.norm(values, axis=-1, keepdims=True)


def _fragments(seed=3, sizes=(3, 2, 2), spread=0.18):
    """Return fragments of one appearance whose centroids lie about 0.03 apart."""
    random = np.random.default_rng(seed)
    center = _unit(random.standard_normal(512))
    rows = [_unit(center + spread * _unit(random.standard_normal((size, 512)))) for size in sizes]
    labels = np.concatenate([np.full(size, 10 * (index + 1)) for index, size in enumerate(sizes)])
    return np.vstack(rows), labels


class ClusterMergeGuardTest(unittest.TestCase):
    def test_close_fragments_join_under_the_largest_label(self):
        values, labels = _fragments()

        merged = merge_clusters_by_centroid(values, labels, 0.3, 0.6)

        np.testing.assert_array_equal(merged, np.full(len(labels), 10))

    def test_two_distinct_faces_of_one_photo_never_share_a_group(self):
        values, labels = _fragments()
        photos = [1, 2, 3, 1, 4, 5, 6]
        boxes = [
            (0, 0, 10, 10),
            (0, 0, 10, 10),
            (0, 0, 10, 10),
            (40, 0, 10, 10),
            (0, 0, 10, 10),
            (0, 0, 10, 10),
            (0, 0, 10, 10),
        ]

        merged = merge_clusters_by_centroid(values, labels, 0.3, 0.6, photo_ids=photos, boxes=boxes)

        self.assertNotEqual(merged[0], merged[3])
        self.assertEqual(merged[0], merged[5], "unrelated fragments still join")

    def test_the_same_box_in_an_exact_copy_may_join(self):
        values, labels = _fragments()
        photos = [1, 2, 3, 1, 4, 5, 6]
        boxes = [(0, 0, 10, 10)] * 7

        merged = merge_clusters_by_centroid(values, labels, 0.3, 0.6, photo_ids=photos, boxes=boxes)

        self.assertEqual(len(set(merged.tolist())), 1)

    def test_separated_faces_stay_apart(self):
        values, labels = _fragments()

        merged = merge_clusters_by_centroid(values, labels, 0.3, 0.6, cannot_link=[(0, 5)])

        self.assertNotEqual(merged[0], merged[5])

    def test_rejections_keep_a_dismissed_group_apart(self):
        values, labels = _fragments()
        rejections = [frozenset({7})] * 3 + [frozenset()] * 4

        merged = merge_clusters_by_centroid(values, labels, 0.3, 0.6, rejections=rejections)

        self.assertNotEqual(merged[0], merged[3])
        self.assertEqual(merged[3], merged[5])

    def test_groups_of_different_persons_never_join(self):
        values, labels = _fragments()

        merged = merge_clusters_by_centroid(values, labels, 0.3, 0.6, person_ids=[1, 1, 1, 2, 2, 1, 1])

        self.assertNotEqual(merged[0], merged[3])
        self.assertEqual(merged[0], merged[5])

    def test_member_spread_beyond_the_outlier_threshold_blocks_a_join(self):
        # Close centroids, but each group spans the opposite ends of a long axis.
        axis, other = np.eye(512, dtype=np.float32)[:2]
        values = _unit([axis + other, axis - other, axis + 0.9 * other, axis - 0.9 * other])
        labels = np.array([1, 1, 2, 2])
        self.assertGreater(float(1 - values[0] @ values[1]), 0.9)

        self.assertEqual(len(set(merge_clusters_by_centroid(values, labels, 0.3, 0.5).tolist())), 2)
        self.assertEqual(len(set(merge_clusters_by_centroid(values, labels, 0.3, 1.0).tolist())), 1)

    def test_distant_groups_stay_apart(self):
        values = np.eye(512, dtype=np.float32)[:4]

        merged = merge_clusters_by_centroid(values, np.array([1, 1, 2, 2]), 0.3, 1.0)

        self.assertEqual(len(set(merged.tolist())), 2)

    def test_merge_is_deterministic_and_independent_of_input_order(self):
        random = np.random.default_rng(5)
        centers = _unit(random.standard_normal((30, 512)))
        values = _unit(np.repeat(centers, 4, axis=0) + 0.2 * _unit(random.standard_normal((120, 512))))
        labels = np.arange(120)

        first = merge_clusters_by_centroid(values, labels, 0.3, 0.7)
        second = merge_clusters_by_centroid(values, labels, 0.3, 0.7)
        order = random.permutation(120)
        shuffled = merge_clusters_by_centroid(values[order], labels[order], 0.3, 0.7)

        np.testing.assert_array_equal(first, second)
        np.testing.assert_array_equal(shuffled, first[order])
        self.assertEqual(len(set(first.tolist())), 30)

    def test_rebuild_with_merge_is_deterministic(self):
        values, _ = _fragments(sizes=(4, 4, 4, 4), spread=0.35)
        ids = list(range(100, 116))
        constraints = MergeConstraints(cannot_link=((100, 115),))

        first = cluster_inbox_faces(values, 0.5, stable_ids=ids, merge_threshold=0.3, merge_constraints=constraints)
        order = np.random.default_rng(1).permutation(len(ids))
        shuffled = cluster_inbox_faces(
            values[order],
            0.5,
            stable_ids=[ids[row] for row in order],
            merge_threshold=0.3,
            merge_constraints=constraints,
        )
        partition = {frozenset(np.flatnonzero(first == label)) for label in set(first.tolist())}
        restored = np.empty_like(shuffled)
        restored[order] = shuffled

        self.assertEqual(partition, {frozenset(np.flatnonzero(restored == label)) for label in set(restored.tolist())})

    def test_rebuild_hands_separations_to_the_merge_by_face(self):
        values, _ = _fragments(sizes=(4, 4), spread=0.35)
        ids = list(range(100, 108))
        seen = {}

        def spy(embeddings, labels, *args, cannot_link, rejections, **kwargs):
            seen.update(pairs=cannot_link, rejections=rejections, values=embeddings)
            return labels

        with patch("backend.services.cluster_merge.merge_clusters_by_centroid", spy):
            cluster_inbox_faces(
                values,
                0.5,
                stable_ids=ids,
                merge_threshold=0.3,
                merge_constraints=MergeConstraints(cannot_link=((100, 107),), rejections={103: frozenset({7})}),
            )

        ((first, second),) = seen["pairs"]
        ordered = {tuple(np.round(row, 5)) for row in seen["values"][[first, second]]}
        self.assertEqual(ordered, {tuple(np.round(values[0], 5)), tuple(np.round(values[7], 5))})
        self.assertEqual(sum(bool(item) for item in seen["rejections"]), 1)

    def test_merge_reduces_fragments_without_mixing_people(self):
        random = np.random.default_rng(11)
        people = _unit(random.standard_normal((40, 512)))
        owners = np.repeat(np.arange(40), 12)
        values = _unit(people[owners] + 0.75 * _unit(random.standard_normal((len(owners), 512))))

        plain = cluster_inbox_faces(values, 0.5)
        merged = cluster_inbox_faces(values, 0.5, merge_threshold=0.3)

        self.assertLessEqual(len(set(merged.tolist())), len(set(plain.tolist())))
        for label in set(merged.tolist()):
            self.assertEqual(len(set(owners[merged == label].tolist())), 1)

    def test_thousands_of_groups_merge_within_seconds(self):
        random = np.random.default_rng(2)
        count = 34_002
        centers = _unit(random.standard_normal((count // 3, 512)))
        values = _unit(np.repeat(centers, 3, axis=0) + 0.3 * _unit(random.standard_normal((count, 512))))

        started = time.perf_counter()
        merged = merge_clusters_by_centroid(values, np.arange(count), 0.3, 0.7)

        self.assertLess(time.perf_counter() - started, 60)
        self.assertEqual(len(set(merged.tolist())), count // 3)


class NearTieTest(unittest.TestCase):
    def _clusterer(self):
        axis, other = np.eye(512, dtype=np.float32)[:2]
        left = _unit([axis + 0.12 * other, axis + 0.14 * other])
        right = _unit([axis - 0.12 * other, axis - 0.14 * other])
        clusterer = FaceClustering(capacity=16)
        clusterer.load_existing(np.vstack([left, right]), np.array([1, 1, 2, 2]))
        return clusterer, axis

    def test_a_tie_between_close_fragments_joins_the_better_one(self):
        clusterer, probe = self._clusterer()

        labels, _ = clusterer.add_and_assign(probe[None, :], 0.5, tie_merge_threshold=0.3)

        self.assertIn(int(labels[0]), {1, 2})

    def test_a_tie_without_a_merge_threshold_still_starts_a_new_group(self):
        clusterer, probe = self._clusterer()

        labels, _ = clusterer.add_and_assign(probe[None, :], 0.5)

        self.assertNotIn(int(labels[0]), {1, 2})

    def test_a_tie_between_distant_groups_stays_unresolved(self):
        clusterer, probe = self._clusterer()

        labels, _ = clusterer.add_and_assign(probe[None, :], 0.5, tie_merge_threshold=0.01)

        self.assertNotIn(int(labels[0]), {1, 2})


class MergeProfileTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        database = patch.object(schema, "DB_PATH", str(Path(folder.name) / "library.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        schema.init_db(scan_sources=False)

    def test_profile_scales_merge_thresholds_with_strictness(self):
        self.assertEqual(derive_merge_thresholds(0.5), {"merge_threshold": 0.25, "person_merge_threshold": 0.35})
        strict = storage.set_clustering_strictness(0.7)

        self.assertAlmostEqual(strict["merge_threshold"], 0.18)
        self.assertAlmostEqual(group_merge_threshold(strict, 4), 0.21)
        self.assertAlmostEqual(group_merge_threshold({"neighbor_threshold": 0.5}, None), 0.25)
        self.assertAlmostEqual(group_merge_threshold({"neighbor_threshold": 0.5, "merge_threshold": 0.2}, None), 0.2)

    def test_upgrade_keeps_a_manually_chosen_profile(self):
        chosen = storage.set_clustering_strictness(0.62)

        self.assertTrue(clustering_profile.clustering_profile_is_manual())
        with self.assertRaises(ValueError):
            clustering_profile.auto_tune_cluster_distance_threshold(keep_manual_profile=True)
        self.assertEqual(storage.get_clustering_profile(), chosen)

    def test_auto_tuning_marks_the_profile_automatic(self):
        storage.set_clustering_strictness(0.62)
        storage._persist_clustering_profile(storage._derive_clustering_profile(0.44), source="auto")

        self.assertFalse(clustering_profile.clustering_profile_is_manual())

    def test_constraints_read_separations_rejections_and_dismissals(self):
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("INSERT INTO person(id, name) VALUES (7, 'Anna')")
            conn.execute("INSERT INTO cluster(id) VALUES (1)")
            conn.execute("INSERT INTO image(id, path, directory, filename) VALUES (1, '/a.jpg', '/', 'a.jpg')")
            for face_id in (1, 2, 3):
                conn.execute(
                    "INSERT INTO face(id, image_id, cluster_id, bbox_x, bbox_y, bbox_w, bbox_h) "
                    "VALUES (?, 1, 1, ?, 0, 10, 10)",
                    (face_id, 20 * face_id),
                )
            conn.execute("INSERT INTO face_pair_separation VALUES (1, 2)")
            conn.execute("INSERT INTO face_person_rejection VALUES (3, 7)")
            conn.execute("""INSERT INTO cluster_person_suggestion(cluster_id, person_id, confidence, best_distance,
                            runner_up_margin, support_count, face_count, support_ratio, status)
                            VALUES (1, 7, 1, 0.1, 0.1, 3, 3, 1, 'dismissed')""")
            conn.execute("CREATE TEMP TABLE chosen(id INTEGER PRIMARY KEY)")
            conn.executemany("INSERT INTO chosen VALUES (?)", [(1,), (2,), (3,)])

            unnamed = load_merge_constraints(conn, "chosen", unnamed=True)
            named = load_merge_constraints(conn, "chosen", unnamed=False)

        self.assertEqual(unnamed.cannot_link, ((1, 2),))
        self.assertEqual(unnamed.rejections, {1: frozenset({7}), 2: frozenset({7}), 3: frozenset({7})})
        self.assertEqual(named.rejections, {})


class LegacyProfileSourceTest(unittest.TestCase):
    def _manual(self, settings):
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        conn.execute("CREATE TABLE app_settings (key TEXT PRIMARY KEY, value TEXT)")
        conn.executemany("INSERT INTO app_settings VALUES (?, ?)", settings.items())
        return clustering_profile.clustering_profile_is_manual(conn)

    def test_values_from_the_settings_count_as_manual(self):
        profile = storage._derive_clustering_profile(0.42)
        settings = {
            f"cluster_{key}": str(profile[key])
            for key in ("cohesion_threshold", "person_anchor_threshold", "ambiguity_margin", "outlier_threshold")
        }

        self.assertTrue(self._manual({"cluster_distance_threshold": "0.42", **settings}))
        self.assertTrue(self._manual({"cluster_distance_threshold": "0.42"}))

    def test_auto_tuned_values_and_defaults_stay_automatic(self):
        self.assertFalse(
            self._manual(
                {
                    "cluster_distance_threshold": "0.7",
                    "cluster_cohesion_threshold": "0.6004921197891235",
                    "cluster_person_anchor_threshold": "0.48",
                    "cluster_outlier_threshold": "0.7",
                }
            )
        )
        self.assertFalse(self._manual({}))

    def test_a_recorded_source_wins(self):
        self.assertFalse(self._manual({"cluster_distance_threshold": "0.42", "cluster_profile_source": "auto"}))


if __name__ == "__main__":
    unittest.main()
