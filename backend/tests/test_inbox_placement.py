"""Faces moved back to the unnamed pool are placed after a short write (#300)."""

import tempfile
import time
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

import numpy as np

from backend.db import schema
from backend.models.clustering import FaceClustering
from backend.services import inbox_placement, person_directory, reclustering, storage
from backend.services.face_action_history import face_action_history, replay_face_action
from backend.services.library_epoch import get_library_epoch

FILLER_FACES = 20_000
NOISE = 0.004


def _vector(axis: int, rng: np.random.Generator) -> bytes:
    values = np.zeros(512, dtype=np.float32)
    values[axis] = 1.0
    values += rng.normal(0, NOISE, 512).astype(np.float32)
    return (values / np.linalg.norm(values)).tobytes()


class InboxPlacementTest(unittest.TestCase):
    filler_faces = 0

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        database = patch.object(schema, "DB_PATH", str(Path(directory.name) / "database.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        storage.app_cache.clear()
        self.addCleanup(storage.app_cache.clear)
        schema.init_db(scan_sources=False)
        self.rng = np.random.default_rng(300)
        self.image = 0
        with closing(schema.get_conn()) as conn, conn:
            self.anna = conn.execute("INSERT INTO person(name) VALUES ('Anna')").lastrowid
            self.bert = conn.execute("INSERT INTO person(name) VALUES ('Bert')").lastrowid
            self.anna_cluster, self.anna_faces = self._group(conn, 0, 4, person_id=self.anna)
            self.bert_cluster, self.bert_faces = self._group(conn, 5, 3, person_id=self.bert)
            self.pool_zero, self.zero_faces = self._group(conn, 0, 4)
            self.pool_five, self.five_faces = self._group(conn, 5, 4)
            self.hidden_cluster, self.hidden_faces = self._group(conn, 5, 2, status="unknown_person")
            self._filler(conn)

    def _group(self, conn, axis, size, *, person_id=None, status="active"):
        cluster_id = conn.execute("INSERT INTO cluster(person_id) VALUES (?)", (person_id,)).lastrowid
        faces = [self._face(conn, cluster_id, _vector(axis, self.rng), status) for _ in range(size)]
        return cluster_id, faces

    def _face(self, conn, cluster_id, embedding, status="active"):
        self.image += 1
        conn.execute(
            "INSERT INTO image(id, path, directory, filename) VALUES (?, ?, '', ?)",
            (self.image, f"/p/{self.image}.jpg", f"{self.image}.jpg"),
        )
        return conn.execute(
            """
            INSERT INTO face(image_id, cluster_id, review_status, embedding, bbox_x, bbox_y, bbox_w, bbox_h)
            VALUES (?, ?, ?, ?, 10, 10, 40, 40)
        """,
            (self.image, cluster_id, status, embedding),
        ).lastrowid

    def _filler(self, conn):
        """Many unnamed pairs on unrelated axes; an index over them would be slow to build."""
        if not self.filler_faces:
            return
        first_image = self.image + 1
        count = self.filler_faces
        conn.executemany(
            "INSERT INTO image(id, path, directory, filename) VALUES (?, ?, '', ?)",
            ((image, f"/p/{image}.jpg", f"{image}.jpg") for image in range(first_image, first_image + count)),
        )
        first_cluster = conn.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM cluster").fetchone()[0]
        conn.executemany(
            "INSERT INTO cluster(id, person_id) VALUES (?, NULL)",
            ((first_cluster + index,) for index in range(count // 2)),
        )
        vectors = self.rng.normal(0, 1, (count, 512)).astype(np.float32)
        vectors[:, :10] = 0
        vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
        conn.executemany(
            """
            INSERT INTO face(image_id, cluster_id, review_status, embedding, bbox_x, bbox_y, bbox_w, bbox_h)
            VALUES (?, ?, 'active', ?, 10, 10, 40, 40)
        """,
            ((first_image + index, first_cluster + index // 2, vectors[index].tobytes()) for index in range(count)),
        )
        self.image += count

    def _cluster_of(self, face_id):
        with closing(schema.get_conn()) as conn:
            return conn.execute(
                """
                SELECT f.cluster_id, c.person_id, f.review_status FROM face f
                LEFT JOIN cluster c ON c.id = f.cluster_id WHERE f.id = ?
            """,
                (face_id,),
            ).fetchone()

    def _queued(self):
        with closing(schema.get_conn()) as conn:
            return {
                row[0]: row[1] for row in conn.execute("SELECT face_id, excluded_cluster_id FROM face_inbox_placement")
            }

    def _pending_groups(self):
        with closing(schema.get_conn()) as conn:
            return inbox_placement.pending_placement_cluster_ids(conn)

    def _expected(self, face_ids, person_name):
        with closing(schema.get_conn()) as conn:
            return {
                row[0]: (row[1], row[2], person_name)
                for row in conn.execute(
                    f"SELECT id, cluster_id, review_status FROM face WHERE id IN ({','.join('?' * len(face_ids))})",
                    face_ids,
                )
            }

    def _replay(self, *, redo=False):
        library_id = get_library_epoch()
        history = face_action_history(library_id)
        head = history["redo" if redo else "undo"]
        return replay_face_action(head["id"], history["revision"], library_id, redo=redo)

    def _move_to_unnamed(self, face_ids):
        return storage.move_faces_to_unnamed(
            face_ids,
            self.anna,
            expected_faces=self._expected(face_ids, "Anna"),
            reject_previous=True,
        )


class ShortReviewWriteTest(InboxPlacementTest):
    filler_faces = FILLER_FACES

    @contextmanager
    def _no_pool_index_while_writing(self):
        """Fail if the write transaction would load or index the unnamed pool."""
        connections = []
        original_get_conn = schema.get_conn

        def tracked_conn():
            conn = original_get_conn()
            connections.append(conn)
            return conn

        def forbidden(*_args, **_kwargs):
            if any(conn.in_transaction for conn in connections):
                raise AssertionError("The review write must not index the unnamed pool")
            raise AssertionError("Unexpected pool index outside the write")

        with (
            patch.object(storage, "get_conn", tracked_conn),
            patch.object(FaceClustering, "load_existing", forbidden),
            patch.object(storage, "_load_recluster_candidates", forbidden),
        ):
            started = time.monotonic()
            yield
            self.assertLess(time.monotonic() - started, 1.0)

    def test_move_to_unnamed_and_restore_hold_the_writer_briefly_and_place_afterwards(self):
        moved = self.anna_faces[:2]
        with self._no_pool_index_while_writing():
            self._move_to_unnamed(moved)
        temporary = self._cluster_of(moved[0])["cluster_id"]
        self.assertEqual(self._pending_groups(), {temporary})
        self.assertEqual(self._queued(), dict.fromkeys(moved, self.anna_cluster))
        summary = next(item for item in storage.list_cluster_summaries() if item["cluster_id"] == temporary)
        self.assertTrue(summary["placement_pending"])

        with self._no_pool_index_while_writing():
            storage.restore_faces_to_manual_review(self.hidden_faces)
        self.assertEqual(len(self._pending_groups()), 2)

        self.assertEqual(reclustering.repair_active_inbox_faces(), 4)
        self.assertEqual({self._cluster_of(face)["cluster_id"] for face in moved}, {self.pool_zero})
        self.assertEqual({self._cluster_of(face)["cluster_id"] for face in self.hidden_faces}, {self.pool_five})
        self.assertEqual(self._queued(), {})
        storage.app_cache.clear()
        self.assertFalse(any(item.get("placement_pending") for item in storage.list_cluster_summaries()))


class PlacementDecisionTest(InboxPlacementTest):
    def test_a_removed_face_never_returns_to_its_group_or_into_a_person(self):
        face = self.zero_faces[0]
        storage.remove_faces_from_cluster(self.pool_zero, [face])
        self.assertEqual(self._queued(), {face: self.pool_zero})

        reclustering.repair_active_inbox_faces()

        row = self._cluster_of(face)
        self.assertNotIn(row["cluster_id"], {self.pool_zero, self.anna_cluster})
        self.assertIsNone(row["person_id"])
        self.assertEqual(self._queued(), {})

    def test_separated_faces_stay_apart(self):
        moved = self.anna_faces[0]
        with closing(schema.get_conn()) as conn, conn:
            for other in self.zero_faces[:1]:
                conn.execute("INSERT INTO face_pair_separation VALUES (?, ?)", sorted((moved, other)))
        self._move_to_unnamed([moved])

        reclustering.repair_active_inbox_faces()

        self.assertNotEqual(self._cluster_of(moved)["cluster_id"], self.pool_zero)
        self.assertEqual(self._queued(), {})

    def test_undo_and_redo_still_work_after_placement(self):
        moved = self.anna_faces[:2]
        self._move_to_unnamed(moved)
        reclustering.repair_active_inbox_faces()
        self.assertEqual({self._cluster_of(face)["cluster_id"] for face in moved}, {self.pool_zero})

        self._replay()
        self.assertEqual({self._cluster_of(face)["person_id"] for face in moved}, {self.anna})
        self._replay(redo=True)
        self.assertEqual({tuple(self._cluster_of(face))[1:] for face in moved}, {(None, "active")})

        storage.restore_faces_to_manual_review(
            self.hidden_faces, record_history=True, history_action="restore_to_review"
        )
        reclustering.repair_active_inbox_faces()
        self._replay()
        self.assertEqual({self._cluster_of(face)["review_status"] for face in self.hidden_faces}, {"unknown_person"})
        self._replay(redo=True)
        self.assertEqual({self._cluster_of(face)["review_status"] for face in self.hidden_faces}, {"active"})

    def test_placement_skips_faces_changed_after_planning_and_keeps_them_queued(self):
        moved = self.anna_faces[:1]
        self._move_to_unnamed(moved)
        with closing(schema.get_conn()) as conn:
            plan = inbox_placement.plan_inbox_placement(inbox_placement.read_placement_inputs(conn.cursor()))
        self.assertEqual([unit.target_cluster_id for unit in plan.units], [self.pool_zero])

        self._replay()  # The person undoes the move while the plan is computed.
        with closing(schema.get_conn()) as conn, conn:
            cur = conn.cursor()
            cur.execute("BEGIN IMMEDIATE")
            self.assertEqual(inbox_placement.apply_inbox_placement(cur, plan), (0, 1))
        self.assertEqual(self._cluster_of(moved[0])["cluster_id"], self.anna_cluster)
        self.assertEqual(set(self._queued()), set(moved))

        self._replay(redo=True)
        self.assertEqual(reclustering.repair_active_inbox_faces(), 1)
        self.assertEqual(self._cluster_of(moved[0])["cluster_id"], self.pool_zero)

    def test_a_face_assigned_after_planning_keeps_its_person(self):
        moved = self.anna_faces[:1]
        self._move_to_unnamed(moved)
        with closing(schema.get_conn()) as conn:
            plan = inbox_placement.plan_inbox_placement(inbox_placement.read_placement_inputs(conn.cursor()))
        storage.assign_faces_to_person(moved, "Bert")
        with closing(schema.get_conn()) as conn, conn:
            cur = conn.cursor()
            cur.execute("BEGIN IMMEDIATE")
            self.assertEqual(inbox_placement.apply_inbox_placement(cur, plan), (0, 1))
        self.assertEqual(self._cluster_of(moved[0])["person_id"], self.bert)
        self.assertEqual(self._queued(), {})

    def test_deleting_a_person_to_unassigned_queues_placement(self):
        person_directory.delete_person(self.bert, storage.REVIEW_GROUP_UNASSIGNED)
        self.assertEqual(set(self._queued()), set(self.bert_faces))
        self.assertEqual(len(self._pending_groups()), 1)

        reclustering.repair_active_inbox_faces()

        self.assertEqual({self._cluster_of(face)["cluster_id"] for face in self.bert_faces}, {self.pool_five})
        self.assertEqual(self._queued(), {})
        self.assertEqual(storage.count_active_inbox_faces(), 0)

    def test_interactive_cleanup_only_probes_the_touched_groups(self):
        with closing(schema.get_conn()) as conn, conn:
            stray = conn.execute("INSERT INTO cluster(person_id) VALUES (NULL)").lastrowid
        storage.remove_faces_from_cluster(self.pool_zero, self.zero_faces)
        with closing(schema.get_conn()) as conn:
            remaining = {row[0] for row in conn.execute("SELECT id FROM cluster")}
        self.assertNotIn(self.pool_zero, remaining)
        self.assertIn(stray, remaining)  # The global sweep belongs to background passes.


if __name__ == "__main__":
    unittest.main()


class ClusterIsPendingTest(InboxPlacementTest):
    def test_only_unlabelled_unnamed_groups_with_every_face_queued_are_pending(self):
        with closing(schema.get_conn()) as conn, conn:
            cur = conn.cursor()
            inbox_placement.queue_import_placement(cur, self.zero_faces[:3])
            self.assertFalse(inbox_placement.cluster_is_pending(cur, self.pool_zero))
            inbox_placement.queue_import_placement(cur, self.zero_faces)
            self.assertTrue(inbox_placement.cluster_is_pending(cur, self.pool_zero))
            self.assertEqual(inbox_placement.pending_placement_cluster_ids(cur), {self.pool_zero})
            cur.execute("UPDATE cluster SET label = 'Cluster 1' WHERE id = ?", (self.pool_zero,))
            self.assertFalse(inbox_placement.cluster_is_pending(cur, self.pool_zero))
            self.assertFalse(inbox_placement.cluster_is_pending(cur, self.anna_cluster))
            self.assertFalse(inbox_placement.cluster_is_pending(cur, 99_999))
            empty = cur.execute("INSERT INTO cluster(person_id) VALUES (NULL)").lastrowid
            self.assertTrue(inbox_placement.cluster_is_pending(cur, empty))
