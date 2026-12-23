"""Groups created by an import are merged into matching existing groups afterwards (#294)."""

import unittest
from contextlib import closing
from unittest.mock import Mock

import numpy as np

from backend.db import schema
from backend.services import reclustering, storage
from backend.services.pipeline import ImportProcessor

from .test_inbox_placement import InboxPlacementTest, _vector

NEW_GROUP = 900
OTHER_NEW_GROUP = 901


class ImportPlacementTest(InboxPlacementTest):
    def _commit(self, axis, proposed, *, processor=None):
        """Commit one imported face that the online pass proposed for ``proposed``."""
        processor = processor or ImportProcessor(Mock())
        clusterer = Mock()
        clusterer.add_and_assign.return_value = (np.array([proposed]), None)
        embedding = np.frombuffer(_vector(axis, self.rng), dtype=np.float32)
        with closing(schema.get_conn()) as conn:
            self.image += 1
            conn.execute(
                "INSERT INTO image(id, path, directory, filename) VALUES (?, ?, '', ?)",
                (self.image, f"/p/{self.image}.jpg", f"{self.image}.jpg"),
            )
            conn.commit()
            _, _, faces = processor._commit_faces(
                conn.cursor(),
                conn,
                self.image,
                [{"embedding": embedding, "bbox": (10, 10, 40, 40)}],
                clusterer,
                0.5,
                None,
            )
        return faces[0][0]

    def _label(self, cluster_id):
        with closing(schema.get_conn()) as conn:
            return conn.execute("SELECT label FROM cluster WHERE id = ?", (cluster_id,)).fetchone()[0]

    def _import_group(self, axis, size, proposed=NEW_GROUP, processor=None):
        return [self._commit(axis, proposed, processor=processor) for _ in range(size)]


class ImportPlacementMergeTest(ImportPlacementTest):
    def test_import_group_is_queued_unlabelled_and_merged_into_the_matching_group(self):
        imported = self._import_group(0, 6)
        self.assertIsNone(self._label(NEW_GROUP))
        self.assertEqual(set(self._queued()), set(imported))
        self.assertEqual(self._pending_groups(), {NEW_GROUP})

        self.assertEqual(reclustering.place_pending_inbox_faces(), 6)

        self.assertEqual({self._cluster_of(face)["cluster_id"] for face in imported}, {self.pool_zero})
        self.assertEqual(self._queued(), {})
        for face in self.anna_faces:  # a person's group is never a target
            self.assertEqual(self._cluster_of(face)["cluster_id"], self.anna_cluster)

    def test_faces_attached_online_to_an_existing_group_are_not_queued(self):
        joined = self._commit(0, self.pool_zero)
        self.assertEqual(self._queued(), {})
        self.assertEqual(self._cluster_of(joined)["cluster_id"], self.pool_zero)

    def test_a_proposal_for_a_person_group_gets_a_new_queued_group(self):
        face = self._commit(0, self.anna_cluster)
        row = self._cluster_of(face)
        self.assertNotIn(row["cluster_id"], {self.anna_cluster, self.pool_zero})
        self.assertIsNone(row["person_id"])
        self.assertIsNone(self._label(row["cluster_id"]))
        self.assertIn(face, self._queued())
        self.assertEqual({self._cluster_of(f)["cluster_id"] for f in self.anna_faces}, {self.anna_cluster})

    def test_a_new_pipeline_instance_still_queues_faces_joining_a_temporary_group(self):
        first = self._commit(0, NEW_GROUP)
        second = self._commit(0, NEW_GROUP, processor=ImportProcessor(Mock()))  # restart between commits
        self.assertEqual(set(self._queued()), {first, second})
        self.assertEqual(self._pending_groups(), {NEW_GROUP})

    def test_faces_joining_a_group_that_a_person_decided_about_are_not_queued(self):
        first = self._commit(0, NEW_GROUP)
        storage.assign_cluster_to_person(NEW_GROUP, "Anna")
        self.assertEqual(self._pending_groups(), set())  # queue rows stay dormant
        late = self._commit(0, NEW_GROUP)
        self.assertNotEqual(self._cluster_of(late)["cluster_id"], NEW_GROUP)  # person group is skipped
        self.assertEqual(self._cluster_of(first)["person_id"], self.anna)
        reclustering.place_pending_inbox_faces()
        self.assertEqual(self._cluster_of(first)["cluster_id"], NEW_GROUP)

    def test_a_group_assigned_by_a_person_before_placement_does_not_move(self):
        imported = self._import_group(0, 3)
        storage.assign_cluster_to_person(NEW_GROUP, "Bert")
        self.assertEqual(reclustering.place_pending_inbox_faces(), 0)
        self.assertEqual({self._cluster_of(face)["cluster_id"] for face in imported}, {NEW_GROUP})
        self.assertEqual(self._cluster_of(imported[0])["person_id"], self.bert)

    def test_separated_faces_are_not_merged_into_the_group(self):
        imported = self._import_group(0, 3)
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("INSERT INTO face_pair_separation VALUES (?, ?)", sorted((imported[0], self.zero_faces[0])))
        reclustering.place_pending_inbox_faces()
        self.assertNotIn(self.pool_zero, {self._cluster_of(face)["cluster_id"] for face in imported})
        self.assertEqual(self._queued(), {})

    def test_a_rejected_person_never_gets_the_imported_faces(self):
        imported = self._import_group(0, 3)
        with closing(schema.get_conn()) as conn, conn:
            conn.executemany(
                "INSERT INTO face_person_rejection(face_id, person_id) VALUES (?, ?)",
                [(face, self.anna) for face in imported],
            )
        reclustering.place_pending_inbox_faces()
        for face in imported:
            self.assertNotEqual(self._cluster_of(face)["cluster_id"], self.anna_cluster)
            self.assertIsNone(self._cluster_of(face)["person_id"])


class ImportPlacementRegroupTest(ImportPlacementTest):
    def test_a_pool_regroup_after_an_import_resolves_the_queue_and_leaves_no_orphans(self):
        zero = self._import_group(0, 3)
        five = self._import_group(5, 3, OTHER_NEW_GROUP)
        self.assertEqual(self._pending_groups(), {NEW_GROUP, OTHER_NEW_GROUP})

        reclustering.recluster_all_active_faces()
        reclustering.place_pending_inbox_faces()

        self.assertEqual(self._queued(), {})
        zero_group = {self._cluster_of(face)["cluster_id"] for face in zero + self.zero_faces}
        five_group = {self._cluster_of(face)["cluster_id"] for face in five + self.five_faces}
        self.assertEqual(len(zero_group), 1)
        self.assertEqual(len(five_group), 1)
        self.assertNotEqual(zero_group, five_group)
        for face in zero + five:
            self.assertIsNone(self._cluster_of(face)["person_id"])

    def test_placement_after_a_regroup_still_places_imports_committed_later(self):
        self._import_group(0, 2)
        reclustering.recluster_all_active_faces()
        later = self._import_group(0, 3, OTHER_NEW_GROUP)
        self.assertEqual(set(self._queued()), set(later))
        reclustering.place_pending_inbox_faces()
        self.assertEqual(len({self._cluster_of(face)["cluster_id"] for face in later + self.zero_faces}), 1)


if __name__ == "__main__":
    unittest.main()
