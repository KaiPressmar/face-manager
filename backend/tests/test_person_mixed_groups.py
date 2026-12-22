"""A foreign subset inside one named group is split off before the foreign-group check (#294-6)."""

import unittest
from unittest.mock import patch

import numpy as np

from backend.services import person_face_scoring as scoring
from backend.services import person_mixed_groups as mixed


def _centre(distance, axis=1):
    """A unit vector ``distance`` (1 - cosine) away from axis 0."""
    vector = np.zeros(512, dtype=np.float32)
    vector[0] = 1.0 - distance
    vector[axis] = np.sqrt(1.0 - (1.0 - distance) ** 2)
    return vector


def _faces(rng, centre, count, noise=0.02):
    vectors = centre + noise * rng.standard_normal((count, 512)).astype(np.float32)
    return (vectors / np.linalg.norm(vectors, axis=1, keepdims=True)).astype(np.float32)


class SplitUnitTest(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(294)

    def test_one_appearance_is_never_split(self):
        # 20 faces about 0.2 from their centre, as real faces of one person are.
        tight = _faces(self.rng, _centre(0.0), 20, noise=0.033)
        spread = 1.0 - tight @ (tight.sum(axis=0) / np.linalg.norm(tight.sum(axis=0)))
        self.assertAlmostEqual(float(np.median(spread)), 0.2, delta=0.06)
        self.assertIsNone(mixed.split_unit(tight))

    def test_small_or_close_sides_are_not_split(self):
        self.assertIsNone(
            mixed.split_unit(np.vstack([_faces(self.rng, _centre(0.0), 4), _faces(self.rng, _centre(0.9), 2)]))
        )
        self.assertIsNone(
            mixed.split_unit(np.vstack([_faces(self.rng, _centre(0.0), 10), _faces(self.rng, _centre(0.3), 10)]))
        )
        self.assertIsNone(mixed.split_unit(_faces(self.rng, _centre(0.0), 5)))

    def test_a_coherent_foreign_side_is_split_off(self):
        vectors = np.vstack([_faces(self.rng, _centre(0.0), 16), _faces(self.rng, _centre(0.8), 4)])
        mask = mixed.split_unit(vectors, np.arange(1, 21))
        self.assertEqual(np.flatnonzero(mask).tolist(), [16, 17, 18, 19])

    def test_the_result_does_not_depend_on_the_row_order(self):
        vectors = np.vstack([_faces(self.rng, _centre(0.0), 9), _faces(self.rng, _centre(0.7), 5)])
        face_ids = np.arange(100, 114)
        expected = set(face_ids[mixed.split_unit(vectors, face_ids)].tolist())
        self.assertEqual(expected, set(range(109, 114)))
        for seed in range(5):
            order = np.random.default_rng(seed).permutation(14)
            mask = mixed.split_unit(vectors[order], face_ids[order])
            self.assertEqual(set(face_ids[order][mask].tolist()), expected)

    def test_equal_sides_split_off_the_side_without_the_lowest_face_id(self):
        vectors = np.vstack([_faces(self.rng, _centre(0.8), 4), _faces(self.rng, _centre(0.0), 4)])
        mask = mixed.split_unit(vectors, np.asarray([8, 7, 6, 5, 4, 3, 2, 1]))
        self.assertEqual(np.flatnonzero(mask).tolist(), [0, 1, 2, 3])

    def test_confirmed_faces_are_never_split_off(self):
        vectors = np.vstack([_faces(self.rng, _centre(0.0), 16), _faces(self.rng, _centre(0.8), 4)])
        trusted = np.zeros(20, dtype=bool)
        trusted[17] = True
        # The person confirmed a face of the small side: the other side is the stranger.
        mask = mixed.split_unit(vectors, np.arange(1, 21), trusted)
        self.assertEqual(np.flatnonzero(mask).tolist(), list(range(16)))
        trusted[3] = True
        self.assertIsNone(mixed.split_unit(vectors, np.arange(1, 21), trusted))


class SplitMixedUnitsTest(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(6)
        mixed.reset_split_cache()
        self.addCleanup(mixed.reset_split_cache)

    def _library(self):
        vectors = np.vstack(
            [
                _faces(self.rng, _centre(0.0), 12),
                _faces(self.rng, _centre(0.8), 3),  # Group 7: mixed.
                _faces(self.rng, _centre(0.0, 2), 8),  # Group 9: one person.
                _faces(self.rng, _centre(0.8, 3), 5),  # Group 11: too small to split.
            ]
        )
        keys = np.asarray([7] * 15 + [9] * 8 + [11] * 5)
        return keys, np.arange(10, 10 + len(keys)), vectors, np.zeros(len(keys), dtype=bool)

    def test_split_sides_get_a_stable_negative_key_and_results_are_reused(self):
        keys, face_ids, vectors, trusted = self._library()
        split = mixed.split_mixed_units(keys, face_ids, vectors, trusted)
        self.assertEqual(split[12:15].tolist(), [-(22 + 1)] * 3)
        self.assertEqual(split[:12].tolist(), [7] * 12)
        self.assertEqual(split[15:].tolist(), keys[15:].tolist())
        # Unchanged groups are not split again.
        with patch.object(mixed, "split_unit", side_effect=AssertionError):
            self.assertEqual(mixed.split_mixed_units(keys, face_ids, vectors, trusted).tolist(), split.tolist())
        # A changed vector or confirmation re-splits only its group.
        vectors = vectors.copy()
        vectors[0] = _faces(self.rng, _centre(0.0), 1)[0]
        with patch.object(mixed, "split_unit", wraps=mixed.split_unit) as split_unit:
            self.assertEqual(mixed.split_mixed_units(keys, face_ids, vectors, trusted).tolist(), split.tolist())
        self.assertEqual(split_unit.call_count, 1)
        trusted = trusted.copy()
        trusted[13] = True
        changed = mixed.split_mixed_units(keys, face_ids, vectors, trusted)
        self.assertEqual(changed[:12].tolist(), [-(10 + 1)] * 12)
        self.assertEqual(changed[12:15].tolist(), [7] * 3)

    def test_a_stopped_pass_returns_none(self):
        keys, face_ids, vectors, trusted = self._library()
        self.assertIsNone(mixed.split_mixed_units(keys, face_ids, vectors, trusted, can_continue=lambda: False))


class MixedGroupDetectionTest(unittest.TestCase):
    """``_detect_foreign_groups`` on in-memory faces, as the lookalike benchmark calls it."""

    def setUp(self):
        mixed.reset_split_cache()
        self.addCleanup(mixed.reset_split_cache)
        self.rng = np.random.default_rng(3)

    def _named(self, own=16, injected=4, trusted_rows=()):
        vectors = np.vstack(
            [
                _faces(self.rng, _centre(0.0), own),
                _faces(self.rng, _centre(0.85), injected),
                _faces(self.rng, _centre(0.0, 5), 12),  # Another person.
            ]
        )
        count = len(vectors)
        persons = np.asarray([1] * (own + injected) + [2] * 12)
        trusted = np.zeros(count, dtype=bool)
        trusted[list(trusted_rows)] = True
        return scoring._Named(
            face_ids=np.arange(1, count + 1),
            image_ids=np.arange(1, count + 1),
            cluster_ids=[40] * (own + injected) + [50] * 12,
            person_ids=persons,
            vectors=vectors,
            groups=np.arange(count),
            folders=np.full(count, -1),
            is_reference=np.ones(count, dtype=bool),
            rejections=set(),
            photo_boxes={},
            trusted=trusted,
        )

    def test_the_foreign_side_of_one_group_is_reported_with_a_negative_id(self):
        named = self._named()
        groups = scoring._detect_foreign_groups(named, lambda: True)
        [group] = groups[1]
        self.assertEqual(sorted(face for face, _ in group.faces), [17, 18, 19, 20])
        self.assertEqual(group.group_id, -(17 + 1))
        self.assertEqual(group.core_face_count, 16)
        self.assertEqual(named.group_ids[16:20].tolist(), [group.group_id] * 4)
        self.assertFalse(named.core[16:20].any())
        core = named.cores[1]
        self.assertEqual((core.face_count, core.confirmed), (16, False))
        self.assertEqual(len(core.preview), 12)
        self.assertTrue(all(face <= 16 for face, _ in core.preview))
        # The same faces give the same id in the next pass; without the split nothing is reported.
        self.assertEqual(scoring._detect_foreign_groups(self._named(), lambda: True)[1][0].group_id, group.group_id)
        self.assertEqual(scoring._detect_foreign_groups(self._named(), lambda: True, split_units=False), {})
        # The split-off faces no longer vouch for each other in the ranking.
        refs, columns = scoring._references(named)
        ranked = scoring._rank_outliers(named, refs, columns, lambda: True)[1]
        self.assertEqual({item.face_id for item in ranked[:4]}, {17, 18, 19, 20})
        self.assertTrue(
            all(item.reason_code == "foreign_group" and item.group_id == group.group_id for item in ranked[:4])
        )

    def test_a_confirmed_face_keeps_its_side_in_the_core(self):
        named = self._named(trusted_rows=[17])
        [group] = scoring._detect_foreign_groups(named, lambda: True)[1]
        # The person confirmed one of the four: the other sixteen look like someone else.
        self.assertEqual(sorted(face for face, _ in group.faces), list(range(1, 17)))
        self.assertTrue(named.cores[1].confirmed)
        self.assertEqual(named.cores[1].face_count, 4)

    def test_one_person_in_one_group_is_not_split(self):
        named = self._named(own=20, injected=0)
        self.assertEqual(scoring._detect_foreign_groups(named, lambda: True), {})
        self.assertEqual(named.cores, {})


if __name__ == "__main__":
    unittest.main()
