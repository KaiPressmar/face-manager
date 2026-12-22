"""Background reclusters keep cluster IDs of groups whose faces did not change."""

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import numpy as np

from backend.db import schema
from backend.services import person_suggestions, reclustering
from backend.services.storage import UNASSIGNED_DIRTY_SENTINEL
from backend.services.cluster_identity import match_cluster_identities, reuse_cluster_ids


class ClusterIdentityMatchingTest(unittest.TestCase):
    def test_unchanged_groups_keep_their_ids(self):
        previous = {1: 10, 2: 10, 3: 10, 4: 20, 5: 20}
        matched = match_cluster_identities({"a": [1, 2, 3], "b": [4, 5]}, previous, {10: 3, 20: 2})
        self.assertEqual(matched, {"a": 10, "b": 20})

    def test_split_keeps_the_id_for_the_majority_part_only(self):
        previous = {face: 10 for face in range(1, 6)}
        matched = match_cluster_identities({"big": [1, 2, 3], "small": [4, 5]}, previous, {10: 5})
        self.assertEqual(matched, {"big": 10})

    def test_even_split_keeps_no_id(self):
        previous = {face: 10 for face in range(1, 5)}
        self.assertEqual(match_cluster_identities({"a": [1, 2], "b": [3, 4]}, previous, {10: 4}), {})

    def test_merge_keeps_the_dominant_old_id(self):
        previous = {1: 10, 2: 10, 3: 10, 4: 20}
        self.assertEqual(match_cluster_identities({"m": [1, 2, 3, 4]}, previous, {10: 3, 20: 1}), {"m": 10})

    def test_merge_without_a_dominant_cluster_keeps_no_id(self):
        previous = {1: 10, 2: 10, 3: 20, 4: 20}
        self.assertEqual(match_cluster_identities({"m": [1, 2, 3, 4]}, previous, {10: 2, 20: 2}), {})

    def test_cluster_with_faces_outside_the_group_is_not_reused(self):
        previous = {1: 10, 2: 10}
        self.assertEqual(match_cluster_identities({"a": [1, 2]}, previous, {10: 3}), {})

    def test_unmatched_labels_never_collide_with_stored_ids(self):
        # Planner label 20 equals an unrelated stored cluster ID.
        partition = ([1, 2, 3], [20, 20, 7], [4])
        relabeled, reused = reuse_cluster_ids(partition, {1: 10, 2: 10, 4: 30}, {10: 2, 30: 1})
        face_ids, labels, without_embeddings = relabeled
        self.assertEqual(reused, [10, 30])
        self.assertEqual(dict(zip(face_ids, labels)), {1: 10, 2: 10, 3: -2, 4: 30})
        self.assertEqual(without_embeddings, [])


class ReclusterIdentityTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        database = patch.object(schema, "DB_PATH", str(Path(directory.name) / "database.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        schema.init_db()
        self.image_number = 0

    def _group(self, name=None):
        with closing(schema.get_conn()) as conn, conn:
            person_id = None
            if name is not None:
                person_id = conn.execute("INSERT INTO person(name) VALUES (?)", (name,)).lastrowid
            cluster_id = conn.execute("INSERT INTO cluster(person_id) VALUES (?)", (person_id,)).lastrowid
        return person_id, cluster_id

    def _faces(self, cluster_id, points, review_status="active"):
        ids = []
        with closing(schema.get_conn()) as conn, conn:
            for point in points:
                self.image_number += 1
                filename = f"{self.image_number}.jpg"
                image_id = conn.execute(
                    "INSERT INTO image(path,directory,filename) VALUES (?, '/pictures', ?)",
                    (f"/pictures/{filename}", filename),
                ).lastrowid
                vector = np.zeros(512, dtype=np.float32)
                vector[:2] = point
                ids.append(
                    conn.execute(
                        "INSERT INTO face(image_id,cluster_id,embedding,review_status) VALUES (?,?,?,?)",
                        (image_id, cluster_id, (vector / np.linalg.norm(vector)).tobytes(), review_status),
                    ).lastrowid
                )
        return ids

    def _membership(self):
        with closing(schema.get_conn()) as conn:
            return {
                row["id"]: (row["cluster_id"], row["person_id"])
                for row in conn.execute(
                    "SELECT f.id, f.cluster_id, c.person_id FROM face f LEFT JOIN cluster c ON c.id=f.cluster_id"
                )
            }

    def test_unchanged_membership_keeps_every_cluster_id(self):
        anna, anna_group = self._group("Anna")
        _, first = self._group()
        _, second = self._group()
        self._faces(anna_group, [(-1, 0)] * 3)
        self._faces(first, [(1, 0)] * 3)
        self._faces(second, [(0, 1)] * 3)
        before = self._membership()
        self.assertEqual({group for group, _ in before.values()}, {anna_group, first, second})

        reclustering.recluster_all_active_faces()
        self.assertEqual(self._membership(), before)

        with closing(schema.get_conn()) as conn, conn:
            conn.execute(
                "INSERT INTO recluster_dirty_person(person_id) VALUES (?), (?)", (anna, UNASSIGNED_DIRTY_SENTINEL)
            )
        reclustering.recluster_all_active_faces(scoped=True)
        self.assertEqual(self._membership(), before)

    def test_split_keeps_the_id_for_the_majority_part_only(self):
        _, mixed = self._group()
        majority = self._faces(mixed, [(1, 0)] * 3)
        minority = self._faces(mixed, [(0, 1)] * 2)

        reclustering.recluster_all_active_faces()
        groups = self._membership()
        self.assertEqual({groups[face][0] for face in majority}, {mixed})
        [split_off] = {groups[face][0] for face in minority}
        self.assertNotEqual(split_off, mixed)

    def test_merge_keeps_the_id_of_the_dominant_old_cluster(self):
        _, dominant = self._group()
        _, fragment = self._group()
        faces = self._faces(dominant, [(1, 0)] * 3) + self._faces(fragment, [(1, 0)])

        reclustering.recluster_all_active_faces()
        groups = self._membership()
        self.assertEqual({groups[face][0] for face in faces}, {dominant})
        with closing(schema.get_conn()) as conn:
            self.assertIsNone(conn.execute("SELECT id FROM cluster WHERE id = ?", (fragment,)).fetchone())

    def test_cluster_holding_hidden_faces_keeps_them_and_is_not_reused(self):
        _, mixed = self._group()
        active = self._faces(mixed, [(1, 0)] * 3)
        [hidden] = self._faces(mixed, [(1, 0)], review_status="not_face")

        reclustering.recluster_all_active_faces()
        groups = self._membership()
        self.assertEqual(groups[hidden], (mixed, None))
        [rebuilt] = {groups[face][0] for face in active}
        self.assertNotEqual(rebuilt, mixed)

    def test_dismissal_survives_a_recluster_with_unchanged_membership(self):
        _, confirmed = self._group("Anna")
        _, open_group = self._group()
        self._faces(confirmed, [(1, 0)] * 2)
        open_faces = self._faces(open_group, [(1, 0)] * 3)
        self.assertTrue(person_suggestions.refresh_pending_person_suggestions())
        [proposal] = person_suggestions.list_person_suggestions()
        person_suggestions.dismiss_person_suggestion(open_group, proposal["proposal_token"])

        reclustering.recluster_all_active_faces()
        person_suggestions.refresh_pending_person_suggestions()

        self.assertEqual({self._membership()[face][0] for face in open_faces}, {open_group})
        self.assertEqual(person_suggestions.list_person_suggestions(), [])
        with closing(schema.get_conn()) as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT status FROM cluster_person_suggestion WHERE cluster_id = ?", (open_group,)
                ).fetchone()["status"],
                "dismissed",
            )


if __name__ == "__main__":
    unittest.main()
