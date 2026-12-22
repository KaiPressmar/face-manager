import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi import HTTPException

from backend import app
from backend.db import schema
from backend.services import shared_sync_apply
from backend.services.shared_libraries import SharedLibraries
from backend.tests.router_endpoints import person_endpoints


class PersonActionHistoryTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        database_override = patch.object(schema, "DB_PATH", str(Path(temporary.name) / "test.sqlite"))
        database_override.start()
        self.addCleanup(database_override.stop)
        for name in ("notify_clusters_changed", "mark_cluster_assignments_dirty", "reset_import_resources"):
            patcher = patch.object(app, name)
            patcher.start()
            self.addCleanup(patcher.stop)
        schema.init_db(scan_sources=False)
        with closing(schema.get_conn()) as connection, connection:
            shared_sync_apply._create_tables(connection)
        self.execute("""
            INSERT INTO image(id, path, directory, filename)
            VALUES (1, 'photo-a.jpg', '', 'photo-a.jpg'), (2, 'photo-b.jpg', '', 'photo-b.jpg');
            INSERT INTO person(id, name) VALUES (1, 'Tom'), (2, 'Thomas');
            INSERT INTO cluster(id, label, person_id)
            VALUES (7, 'Tom am Strand', 1), (9, NULL, 2), (10, NULL, NULL), (11, 'leer', 1);
            INSERT INTO face(id, image_id, cluster_id, review_status, bbox_x, bbox_y, bbox_w, bbox_h)
            VALUES (1, 1, 7, 'active', 10, 10, 10, 10), (2, 2, 7, 'active', 10, 10, 10, 10),
                   (3, 1, 9, 'active', 30, 30, 10, 10), (4, 2, 10, 'active', 50, 50, 10, 10);
            INSERT INTO face_assignment_metadata(face_id, provenance, trusted_person_id)
            VALUES (1, 'automatic', 1), (3, 'manual', 2);
            INSERT INTO face_person_rejection(face_id, person_id) VALUES (2, 2), (4, 1), (3, 1);
            INSERT INTO shared_sync_person_link VALUES ('library', 'shared-tom', 1);
            INSERT INTO cluster_person_suggestion(
                cluster_id, person_id, confidence, best_distance, runner_up_margin, support_count,
                face_count, support_ratio, status
            ) VALUES (10, 1, 0.8, 0.3, 0.1, 2, 1, 0.5, 'dismissed');
        """)
        with closing(schema.get_conn()) as connection, connection:
            from backend.services.person_names import sync_person_name_parts

            sync_person_name_parts(connection.cursor())

    def execute(self, sql):
        with closing(schema.get_conn()) as connection, connection:
            connection.executescript(sql)

    def snapshot(self):
        queries = (
            "SELECT * FROM person ORDER BY id",
            "SELECT * FROM cluster ORDER BY id",
            "SELECT id, cluster_id, review_status FROM face ORDER BY id",
            "SELECT * FROM face_assignment_metadata ORDER BY face_id",
            "SELECT * FROM face_person_rejection ORDER BY face_id, person_id",
            "SELECT * FROM shared_sync_person_link ORDER BY scope, shared_person_key",
            "SELECT cluster_id, person_id, status FROM cluster_person_suggestion ORDER BY cluster_id",
        )
        with closing(schema.get_conn()) as connection:
            return [[tuple(row) for row in connection.execute(query)] for query in queries]

    def person(self, person_id):
        with closing(schema.get_conn()) as connection:
            row = connection.execute("SELECT * FROM person WHERE id = ?", (person_id,)).fetchone()
            return None if row is None else dict(row)

    def replay(self, *, redo=False):
        history = app.api_face_action_history()
        action = history["redo"] if redo else history["undo"]
        payload = app._FaceActionReplay(
            action_id=action["id"],
            revision=history["revision"],
            library_id=history["library_id"],
        )
        return (app.api_redo_face_action if redo else app.api_undo_face_action)(payload)

    def assert_conflict(self, *, redo=False):
        before = self.snapshot()
        with self.assertRaises(HTTPException) as conflict:
            self.replay(redo=redo)
        self.assertEqual(conflict.exception.status_code, 409)
        self.assertEqual(self.snapshot(), before)
        return conflict.exception.detail

    def rename(self, person_id, name, expected_name):
        return person_endpoints()["api_rename_person"](
            person_id,
            {
                "name": name,
                "first_name": None,
                "last_name": None,
                "nickname": name,
                "expected_name": expected_name,
            },
        )

    def merge(self):
        return person_endpoints()["api_rename_person"](
            1, {"name": "Thomas", "expected_target_person_id": 2, "expected_source_name": "Tom"}
        )

    def test_rename_undo_and_redo_restore_every_name_field(self):
        original = self.person(1)
        result = self.rename(1, "Tom M.", "Tom")
        renamed = self.person(1)
        self.assertEqual((renamed["name"], renamed["nickname"], renamed["name_needs_review"]), ("Tom M.", "Tom M.", 0))
        self.assertEqual(
            {key: result["history_action"][key] for key in ("action", "previous_name", "person_name")},
            {"action": "rename_person", "previous_name": "Tom", "person_name": "Tom M."},
        )
        self.assertEqual(app.api_face_action_history()["entries"][0], result["history_action"])
        self.replay()
        self.assertEqual(self.person(1), original)
        self.replay(redo=True)
        self.assertEqual(self.person(1), renamed)

        plain = person_endpoints()["api_rename_person"](
            1, {"name": "Tommy", "expected_target_person_id": None, "expected_source_name": "Tom M."}
        )
        self.assertEqual(plain["history_action"]["previous_name"], "Tom M.")
        split = self.person(1)
        self.replay()
        self.assertEqual(self.person(1), renamed)
        self.replay(redo=True)
        self.assertEqual(self.person(1), split)

    def test_rename_conflicts_after_a_later_change_or_deletion(self):
        self.rename(1, "Tom M.", "Tom")
        self.execute("UPDATE person SET last_name = 'Maier' WHERE id = 1;")
        self.assertIn("geändert", self.assert_conflict())
        self.execute("UPDATE person SET last_name = NULL WHERE id = 1;")
        self.replay()
        self.assertEqual(self.person(1)["name"], "Tom")
        self.execute(
            "DELETE FROM face_person_rejection WHERE person_id = 1; DELETE FROM shared_sync_person_link;"
            "DELETE FROM cluster_person_suggestion; UPDATE cluster SET person_id = NULL WHERE person_id = 1;"
            "UPDATE face_assignment_metadata SET trusted_person_id = NULL WHERE trusted_person_id = 1;"
            "DELETE FROM person WHERE id = 1;"
        )
        self.assert_conflict(redo=True)

    def test_undo_fails_cleanly_if_another_person_took_the_name(self):
        self.rename(1, "Tom M.", "Tom")
        self.execute("INSERT INTO person(id, name) VALUES (5, 'tom');")
        detail = self.assert_conflict()
        self.assertIn("„Tom“", detail)
        self.assertEqual(self.person(1)["name"], "Tom M.")

    def test_merge_undo_restores_the_person_and_every_reference(self):
        original = self.snapshot()
        result = self.merge()
        self.assertEqual(result["person_id"], 2)
        self.assertEqual(
            {key: result["history_action"][key] for key in ("action", "previous_name", "person_name", "face_count")},
            {"action": "merge_persons", "previous_name": "Tom", "person_name": "Thomas", "face_count": 2},
        )
        merged = self.snapshot()
        self.assertIsNone(self.person(1))
        self.assertEqual(merged[5], [("library", "shared-tom", None)])
        self.assertEqual(merged[6], [])
        self.replay()
        self.assertEqual(self.snapshot(), original)
        self.replay(redo=True)
        self.assertEqual(self.snapshot(), merged)
        self.replay()
        self.assertEqual(self.snapshot(), original)

    def test_merge_undo_after_import_keeps_new_faces_and_rejects_changed_groups(self):
        self.merge()
        self.execute("""
            INSERT INTO face(id, image_id, cluster_id, review_status, bbox_x, bbox_y, bbox_w, bbox_h)
            VALUES (8, 1, 9, 'active', 70, 70, 10, 10);
        """)
        self.replay()
        self.assertEqual(self.person(1)["name"], "Tom")
        with closing(schema.get_conn()) as connection:
            owner = connection.execute(
                "SELECT c.person_id FROM face f JOIN cluster c ON c.id = f.cluster_id WHERE f.id = 8",
            ).fetchone()[0]
        self.assertEqual(owner, 2)

        self.replay(redo=True)
        self.execute("""
            INSERT INTO face(id, image_id, cluster_id, review_status, bbox_x, bbox_y, bbox_w, bbox_h)
            VALUES (9, 2, 7, 'active', 70, 70, 10, 10);
        """)
        self.assert_conflict()

    def test_merge_undo_conflicts_after_later_person_or_face_changes(self):
        self.merge()
        self.execute("UPDATE person SET nickname = 'Tommi' WHERE id = 2;")
        self.assert_conflict()
        self.execute("UPDATE person SET nickname = NULL WHERE id = 2;")
        self.execute("INSERT INTO person(id, name) VALUES (6, 'TOM');")
        self.assertIn("„Tom“", self.assert_conflict())
        self.execute("DELETE FROM person WHERE id = 6; UPDATE face SET review_status = 'not_face' WHERE id = 1;")
        self.assert_conflict()
        self.execute("UPDATE face SET review_status = 'active' WHERE id = 1;")
        self.assert_conflict()  # A watched face changed, even though its value was restored.

    def test_redo_merge_conflicts_if_new_references_would_be_dropped(self):
        self.merge()
        self.replay()
        self.execute(
            "INSERT INTO cluster(id, label, person_id) VALUES (12, NULL, 1);"
            "INSERT INTO face(id, image_id, cluster_id, review_status, bbox_x, bbox_y, bbox_w, bbox_h)"
            " VALUES (10, 2, 12, 'active', 80, 80, 10, 10);"
        )
        self.assert_conflict(redo=True)

    def test_older_face_action_conflicts_while_the_rename_stands(self):
        app.api_batch_update_faces({"action": "assign_person", "face_ids": [4], "person_name": "Tom"})
        self.rename(1, "Tom M.", "Tom")
        history = app.api_face_action_history()
        self.assertEqual(history["undo"]["action"], "rename_person")
        self.execute("DELETE FROM face_action_history WHERE action = 'rename_person';")
        self.assertIn("Gesichter", self.assert_conflict())

    def test_replayed_rename_does_not_block_older_face_actions(self):
        assigned = app.api_batch_update_faces({"action": "assign_person", "face_ids": [4], "person_name": "Tom"})
        self.assertEqual(assigned["history_action"]["action"], "assign_person")
        self.rename(1, "Tom M.", "Tom")
        self.replay()
        self.assertEqual(self.person(1)["name"], "Tom")
        # With the name restored the face state matches again, so the older assignment can be undone.
        self.replay()
        self.replay(redo=True)
        self.replay(redo=True)
        app.api_batch_update_faces({"action": "mark_not_face", "face_ids": [3]})
        archived = self.snapshot()
        self.replay()
        self.assertEqual(self.snapshot()[2][2], (3, 9, "active"))
        self.replay(redo=True)
        self.assertEqual(self.snapshot(), archived)

    def test_writable_share_blocks_recording_and_replay(self):
        self.rename(1, "Tom M.", "Tom")
        coordinator = SharedLibraries()
        profile = Mock()
        profile.snapshot.return_value = {"source_path": "shared", "write_enabled": True, "paused": True}
        coordinator._profiles["library"] = profile
        history = app.api_face_action_history()
        with (
            patch("backend.app.shared_library_preview", coordinator),
            patch.object(coordinator, "write_available", return_value=True),
        ):
            self.assertTrue(app.api_face_action_history()["blocked_reason"])
            with self.assertRaises(HTTPException) as guarded:
                app.api_undo_face_action(
                    app._FaceActionReplay(
                        action_id=history["undo"]["id"],
                        revision=history["revision"],
                        library_id=history["library_id"],
                    )
                )
            self.assertEqual(guarded.exception.status_code, 409)
            self.assertNotIn("history_action", self.rename(1, "Tom B.", "Tom M."))
            merged = person_endpoints()["api_rename_person"](
                1,
                {"name": "Thomas", "expected_target_person_id": 2, "expected_source_name": "Tom B."},
            )
            self.assertNotIn("history_action", merged)
        self.assertEqual(app.api_face_action_history()["undo"]["id"], history["undo"]["id"])
        self.assert_conflict()


if __name__ == "__main__":
    unittest.main()
