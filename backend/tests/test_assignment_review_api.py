import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from backend import app
from backend.db import schema
from backend.services.cache import app_cache


class AssignmentReviewApiTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        database = patch.object(schema, "DB_PATH", str(self.root / "library.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        for name in ("reset_import_resources", "mark_cluster_assignments_dirty", "notify_clusters_changed"):
            patcher = patch.object(app, name)
            patcher.start()
            self.addCleanup(patcher.stop)
        app_cache.clear()
        self.addCleanup(app_cache.clear)
        schema.init_db(scan_sources=False)
        with closing(schema.get_conn()) as conn, conn:
            conn.executescript("""
                INSERT INTO person(id, name) VALUES (1, 'Andrea'), (2, 'Ben');
                INSERT INTO cluster(id, label, person_id) VALUES (1, 'Andrea', 1), (2, 'Andrea früher', 1), (3, 'Ben', 2);
                INSERT INTO image(id, path, directory, filename, content_hash, processed_at,
                                  raw_width, raw_height, exif_orientation)
                VALUES (1, 'a.jpg', '', 'a.jpg', printf('%064d', 1), '2024-05-05', 500, 500, 1),
                       (2, 'b.jpg', '', 'b.jpg', printf('%064d', 2), '2025-05-07', 500, 500, 1),
                       (3, 'c.jpg', '', 'c.jpg', printf('%064d', 3), '2026-06-03', 500, 500, 1);
                INSERT INTO face(id, image_id, cluster_id, bbox_x, bbox_y, bbox_w, bbox_h)
                VALUES (1, 1, 1, 15, 30, 80, 80), (2, 2, 1, 200, 30, 80, 80), (3, 3, 2, 50, 30, 80, 80);
            """)
        self.library_id = app.get_person_suggestion_epoch()

    def change(self, sql):
        with closing(schema.get_conn()) as conn, conn:
            conn.execute(sql)

    def test_profile_comparison_scope_does_not_run_the_archive_scan(self):
        with patch.object(app, "preview_archive_repair", side_effect=AssertionError("unexpected archive scan")):
            result = app.api_assignment_review(person_id=1, include_profile_comparisons=True)
        self.assertEqual(result["person"], {"id": 1, "name": "Andrea"})
        self.assertNotIn("background_status", result)
        self.assertEqual(result["archive"]["items"], [])
        with self.assertRaises(HTTPException) as ambiguous:
            app.api_assignment_review(include_weak_pairs=True, include_profile_comparisons=True)
        self.assertEqual(ambiguous.exception.status_code, 422)

    def assignments(self):
        with closing(schema.get_conn()) as conn:
            return [tuple(row) for row in conn.execute("""
                SELECT f.id, c.person_id, f.review_status FROM face f LEFT JOIN cluster c ON c.id=f.cluster_id
                ORDER BY f.id
            """)]

    def reviewed_face(self, face_id):
        face = app.api_assignment_review(face_id=face_id)["face"]
        keys = ("cluster_id", "review_status", "person_name", "assignment_origin", "is_trusted")
        return {"id": face["face_id"], **{key: face[key] for key in keys}}

    def backup(self, name):
        backup = self.root / "update-backups" / name
        backup.parent.mkdir(exist_ok=True)
        with closing(schema.get_conn()) as source, closing(sqlite3.connect(backup)) as target:
            source.backup(target)
            target.execute("PRAGMA journal_mode = DELETE")

    def test_scoped_backup_only_repairs_selected_faces_and_undo_restores_them(self):
        self.change("UPDATE face SET cluster_id=NULL, review_status='unknown_person' WHERE id IN (2, 3)")
        self.backup("database-before.sqlite")
        self.change("UPDATE face SET cluster_id=CASE id WHEN 2 THEN 1 ELSE 2 END, review_status='active' WHERE id IN (2, 3)")

        scoped = app.api_assignment_review(person_id=1)
        self.assertEqual(scoped["person"], {"id": 1, "name": "Andrea"})
        self.assertEqual(scoped["archive"]["total"], 2)
        case = scoped["archive"]["items"][0]
        self.assertEqual([face["face_id"] for face in case["faces"]], [2])
        self.assertEqual(app.api_assignment_review(person_id=2)["archive"]["total"], 0)
        self.assertEqual(app.api_assignment_review(face_id=2)["archive"]["items"][0]["id"], case["id"])
        batch = app.api_apply_assignment_review_archive(app._AssignmentReviewArchive(
            library_id=self.library_id, person_id=1, tokens=[case["archive_token"]],
        ))
        self.assertEqual(self.assignments(), [(1, 1, "active"), (2, None, "unknown_person"), (3, 1, "active")])
        archived_face = app.api_assignment_review(face_id=2)
        self.assertIsNone(archived_face["face"])
        self.assertEqual(archived_face["archive"]["latest_batch"], batch)
        app.api_undo_assignment_review_archive(app._AssignmentReviewArchiveUndo(
            library_id=self.library_id, batch_id=batch["batch_id"],
        ))
        self.assertEqual(self.assignments(), [(1, 1, "active"), (2, 1, "active"), (3, 1, "active")])

    def test_conflicting_backups_only_offer_manual_review(self):
        self.change("UPDATE face SET cluster_id=NULL, review_status='unknown_person' WHERE id=2")
        self.backup("database-archived.sqlite")
        self.change("UPDATE face SET cluster_id=1, review_status='active' WHERE id=2")
        self.backup("database-named.sqlite")
        [case] = app.api_assignment_review(person_id=1)["archive"]["items"]
        self.assertEqual(case["reason_code"], "conflicting_backup_evidence")
        self.assertEqual(case["faces"][0]["face_id"], 2)
        self.assertNotIn("archive_token", case)
        with self.assertRaises(HTTPException) as refused:
            app.api_apply_assignment_review_archive(app._AssignmentReviewArchive(
                library_id=self.library_id, person_id=1, tokens=[case["id"]],
            ))
        self.assertEqual(refused.exception.status_code, 409)
        self.assertEqual(self.assignments()[1], (2, 1, "active"))

    def test_cross_group_move_is_explicit_and_undoable(self):
        source_faces = [self.reviewed_face(2), self.reviewed_face(3)]
        body = {
            "action": "move_to_unnamed", "review_source_person_id": 1, "face_ids": [2, 3],
            "expected_library_id": self.library_id, "expected_faces": source_faces,
        }
        with self.assertRaises(HTTPException) as stale:
            app.api_batch_update_faces({**body, "expected_library_id": "earlier-library"})
        self.assertEqual(stale.exception.status_code, 409)
        with self.assertRaises(HTTPException):
            app.api_batch_update_faces({**body, "expected_faces": source_faces[:1]})
        self.assertEqual(self.assignments(), [(1, 1, "active"), (2, 1, "active"), (3, 1, "active")])

        moved = app.api_batch_update_faces(body)
        self.assertEqual(moved["updated_count"], 2)
        self.assertEqual(moved["history_action"]["action"], "move_to_unnamed")
        self.assertEqual(self.assignments(), [(1, 1, "active"), (2, None, "active"), (3, None, "active")])
        history = app.api_face_action_history()
        app.api_undo_face_action(app._FaceActionReplay(
            library_id=history["library_id"], revision=history["revision"], action_id=history["undo"]["id"],
        ))
        self.assertEqual(self.assignments(), [(1, 1, "active"), (2, 1, "active"), (3, 1, "active")])

    def test_review_reassignment_refuses_changed_target(self):
        body = {
            "action": "assign_person", "review_source_person_id": 1, "face_ids": [2],
            "expected_library_id": self.library_id, "expected_faces": [self.reviewed_face(2)],
            "person_name": "Ben", "expected_target_person_id": 2,
        }
        self.change("UPDATE person SET name='Bent' WHERE id=2")
        with self.assertRaises(HTTPException) as stale:
            app.api_batch_update_faces(body)
        self.assertEqual(stale.exception.status_code, 409)
        self.assertEqual(self.assignments()[1], (2, 1, "active"))
        self.assertNotIn("Ben", [person["name"] for person in app.list_persons()])

    def test_late_reference_confirmation_blocks_an_old_batch_correction(self):
        old_faces = [self.reviewed_face(2), self.reviewed_face(3)]
        app.api_confirm_assignment_review_references(app._AssignmentReviewReferences(
            library_id=self.library_id, person_id=1, face_ids=[2], expected_faces=old_faces[:1],
        ))
        with self.assertRaises(HTTPException) as stale:
            app.api_batch_update_faces({
                "action": "move_to_unnamed", "review_source_person_id": 1, "face_ids": [2, 3],
                "expected_library_id": self.library_id, "expected_faces": old_faces,
            })
        self.assertEqual(stale.exception.status_code, 409)
        self.assertTrue(self.reviewed_face(2)["is_trusted"])
        self.assertEqual(self.assignments(), [(1, 1, "active"), (2, 1, "active"), (3, 1, "active")])
