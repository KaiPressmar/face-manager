import sqlite3
import tempfile
import unittest
from contextlib import closing, nullcontext
from pathlib import Path
from unittest.mock import patch

import numpy as np
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend import app
from backend.api import assignment_review as assignment_review_api
from backend.tests.router_endpoints import api_assignment_review
from backend.db import schema
from backend.services import person_directory
from backend.services import assignment_review
from backend.services.assignment_review_metadata import dismiss_evidence, record_person_rejection
from backend.services.assignment_review_worker import refresh_assignment_review
from backend.services.cache import app_cache
from backend.services.face_action_history import face_action_history, replay_face_action
from backend.services.person_suggestions import refresh_pending_person_suggestions
from backend.services.reclustering import recluster_all_active_faces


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
        self.library_id = app.get_library_epoch()

    def change(self, sql):
        with closing(schema.get_conn()) as conn, conn:
            conn.execute(sql)

    def test_activity_route_uses_the_current_library_and_is_not_cached(self):
        with closing(TestClient(app.app)) as client:
            awaiting = client.get("/api/assignment-review/activity")
            self.assertTrue(refresh_assignment_review(lambda: True))
            finished = client.get("/api/assignment-review/activity")
            with patch.object(assignment_review_api, "get_library_epoch", return_value="replacement"):
                stale = client.get("/api/assignment-review/activity")

        for response, phase, checked_faces in ((awaiting, "waiting", 0), (finished, "idle", 3)):
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertEqual(
                response.json(),
                {
                    "library_id": self.library_id,
                    "phase": phase,
                    "checked_faces": checked_faces,
                },
            )
        self.assertEqual(stale.status_code, 409)

    def test_profile_comparison_scope_does_not_run_the_archive_scan(self):
        with patch.object(
            assignment_review_api, "preview_archive_repair", side_effect=AssertionError("unexpected archive scan")
        ):
            result = api_assignment_review(person_id=1, include_profile_comparisons=True)
        self.assertEqual(result["person"], {"id": 1, "name": "Andrea"})
        self.assertNotIn("background_status", result)
        self.assertEqual(result["archive"]["items"], [])
        with self.assertRaises(HTTPException) as ambiguous:
            api_assignment_review(include_weak_pairs=True, include_profile_comparisons=True)
        self.assertEqual(ambiguous.exception.status_code, 422)

    def test_profile_preview_limits_current_findings_without_scanning_backups(self):
        with closing(schema.get_conn()) as conn, conn:
            record_person_rejection(conn, [1, 2], 1)
            record_person_rejection(conn, [3], 2)

        with (
            patch.object(
                assignment_review_api, "preview_archive_repair", side_effect=AssertionError("unexpected archive scan")
            ),
            closing(TestClient(app.app)) as client,
        ):
            response = client.get("/api/assignment-review?person_id=1&include_archive=false&limit=1")

        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(result["person"], {"id": 1, "name": "Andrea"})
        self.assertEqual(result["total"], 2)
        self.assertTrue(result["has_more"])
        self.assertEqual([(item["person_id"], item["kind"]) for item in result["items"]], [(1, "recurrence")])
        self.assertFalse(result["archive"]["items"])
        self.assertEqual(result["archive"]["total"], 0)

    def test_suggestion_preview_validates_query_and_reports_snapshot_status(self):
        with closing(TestClient(app.app)) as client:
            response = client.get("/api/person-suggestions?person_id=1&limit=3")
            for query in ("person_id=0", "person_id=9223372036854775808", "limit=0", "limit=201"):
                with self.subTest(query=query):
                    self.assertEqual(client.get(f"/api/person-suggestions?{query}").status_code, 422)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [])
        self.assertEqual(response.headers["X-Assignment-Library-Id"], self.library_id)
        self.assertEqual(response.headers["X-Person-Suggestions-Pending"], "1")
        self.assertEqual(response.headers["X-Person-Suggestions-Reviewable"], "0")

    def test_pagination_pins_window_while_cache_finishes_and_rejects_stale_offsets(self):
        with closing(schema.get_conn()) as conn, conn:
            conn.executescript("""
                UPDATE face SET cluster_id = 3 WHERE id = 3;
                INSERT INTO face(id, image_id, cluster_id, bbox_x, bbox_y, bbox_w, bbox_h)
                VALUES (4, 1, 1, 245, 30, 80, 80), (5, 2, 1, 15, 30, 80, 80), (6, 3, 1, 220, 30, 80, 80);
            """)
            record_person_rejection(conn, [6], 1)
        with (
            patch.object(assignment_review, "_MAX_SCAN", 4),
            patch.object(assignment_review_api, "ASSIGNMENT_REVIEW_PAGE", 1),
        ):
            first = api_assignment_review(person_id=1)
            self.assertEqual((first["page_source"], first["next_scan_after"]), ("window", 5))
            self.assertEqual(first["items"][0]["kind"], "same_photo")
            while refresh_assignment_review(lambda: True):
                pass
            pinned = dict(page_source=first["page_source"], page_generation=first["page_generation"])
            second = api_assignment_review(person_id=1, offset=1, **pinned)
            self.assertEqual(second["page_source"], "window")
            self.assertEqual(second["items"][0]["kind"], "same_photo")
            self.assertNotEqual(first["items"][0]["id"], second["items"][0]["id"])
            last = api_assignment_review(person_id=1, scan_after=5, **pinned)
            self.assertEqual(last["items"][0]["kind"], "recurrence")
            automatic = api_assignment_review(person_id=1)
            self.assertEqual(automatic["page_source"], "cache")
            self.assertEqual(automatic["items"][0]["kind"], "recurrence")

            self.assertTrue(dismiss_evidence(second["items"][0]["id"]))
            with self.assertRaises(HTTPException) as stale:
                api_assignment_review(person_id=1, offset=1, **pinned)
            self.assertEqual(stale.exception.status_code, 409)
            refreshed = api_assignment_review(person_id=1)
            self.change("DELETE FROM assignment_review_scan")
            with self.assertRaises(HTTPException) as reset:
                api_assignment_review(
                    person_id=1,
                    offset=1,
                    page_source="cache",
                    page_generation=refreshed["page_generation"],
                )
            self.assertEqual(reset.exception.status_code, 409)

    def test_person_sort_orders_before_current_offsets_in_window_and_cache(self):
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("UPDATE person SET name = CASE id WHEN 1 THEN 'Zoë' ELSE 'Äna' END")
            conn.execute("UPDATE face SET cluster_id = 3 WHERE id = 3")
            record_person_rejection(conn, [1, 2], 1)
            record_person_rejection(conn, [3], 2)

        for source in ("window", "cache"):
            with self.subTest(source=source):
                if source == "cache":
                    while refresh_assignment_review(lambda: True):
                        pass
                defaults = {"page_source": source, "include_archive": False}
                priority = api_assignment_review(**defaults)
                self.assertEqual([item["faces"][0]["face_id"] for item in priority["items"]], [1, 2, 3])
                for direction, face_ids in (("asc", [3, 1, 2]), ("desc", [1, 2, 3])):
                    page_ids = []
                    for offset in range(3):
                        page = api_assignment_review(
                            person_sort=direction,
                            offset=offset,
                            limit=1,
                            **defaults,
                        )
                        self.assertEqual(page["total"], 3)
                        self.assertEqual(page["has_more"], offset < 2)
                        page_ids.append(page["items"][0]["faces"][0]["face_id"])
                    self.assertEqual(page_ids, face_ids)

    def resolve(self, case, face_ids, action, *, expected_faces=None, **scope):
        return app.api_resolve_assignment_review(
            app._AssignmentReviewResolve(
                library_id=self.library_id,
                case_id=case["id"],
                kind=case["kind"],
                person_id=case["person_id"],
                case_anchor_id=case["faces"][0]["face_id"],
                face_ids=face_ids,
                action=action,
                expected_faces=expected_faces
                if expected_faces is not None
                else [self.reviewed_face(face_id) for face_id in face_ids],
                **scope,
            )
        )

    def test_exact_photo_conflict_keeps_both_crops_but_resolution_stays_face_scoped(self):
        self.change("UPDATE face SET cluster_id = 3 WHERE id = 3")
        self.change("UPDATE image SET visual_hash = 'same-pixels' WHERE id IN (1, 2)")
        result = api_assignment_review(face_id=1)
        case = next(item for item in result["items"] if item["kind"] == "same_photo")
        self.assertEqual([face["face_id"] for face in case["faces"]], [1, 2])
        with self.assertRaises(HTTPException) as outside:
            self.resolve(case, [2], "move_to_unnamed", face_id=1)
        self.assertEqual(outside.exception.status_code, 409)
        with self.assertRaises(HTTPException) as unrelated:
            self.resolve(case, [3], "move_to_unnamed")
        self.assertEqual(unrelated.exception.status_code, 409)
        with self.assertRaises(HTTPException) as cannot_confirm_both:
            self.resolve(case, [1, 2], "confirm_references")
        self.assertEqual(cannot_confirm_both.exception.status_code, 409)
        self.change("UPDATE image SET visual_hash = 'same-pixels' WHERE id = 3")
        self.change("UPDATE face SET bbox_x = 400 WHERE id = 3")
        with self.assertRaises(HTTPException) as target_on_photo:
            self.resolve(case, [1], "assign_person", face_id=1, target_person_id=2, target_person_name="Ben")
        self.assertEqual(target_on_photo.exception.status_code, 409)
        with patch.object(app.shared_library_preview, "local_face_history_allowed", return_value=nullcontext(False)):
            with self.assertRaises(HTTPException) as shared:
                self.resolve(case, [1], "confirm_references", face_id=1)
            self.assertEqual(shared.exception.status_code, 409)
        self.assertEqual(self.assignments(), [(1, 1, "active"), (2, 1, "active"), (3, 2, "active")])
        saved = self.resolve(case, [1], "confirm_references", face_id=1)
        self.assertTrue(api_assignment_review(face_id=1)["face"]["is_trusted"])
        self.assertIsNotNone(saved["history_action"])
        replay_face_action(
            saved["history_action"]["id"], face_action_history(self.library_id)["revision"], self.library_id
        )
        self.assertFalse(api_assignment_review(face_id=1)["face"]["is_trusted"])

    def test_neutral_resolution_rechecks_whole_cohort_and_assigns_only_selected_face(self):
        vectors = np.eye(2, 512, dtype=np.float32)
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("UPDATE face SET cluster_id = 3 WHERE id = 3")
            for index, axis in ((1, 0), (2, 1)):
                conn.execute("UPDATE face SET embedding = ? WHERE id = ?", (vectors[axis].tobytes(), index))
            for number in (4, 5):
                name = f"reference-{number}.jpg"
                conn.execute(
                    "INSERT INTO image(id, path, directory, filename) VALUES (?, ?, '.', ?)", (number, name, name)
                )
                conn.execute(
                    """
                    INSERT INTO face(id, image_id, cluster_id, embedding, bbox_x, bbox_y, bbox_w, bbox_h)
                    VALUES (?, ?, 1, ?, 0, 0, 60, 60)
                """,
                    (number, number, vectors[0].tobytes()),
                )
        [case] = api_assignment_review(face_id=2, include_profile_comparisons=True)["items"]
        self.assertEqual(case["comparison_face_count"], 3)
        self.change("UPDATE face SET bbox_x = 10 WHERE id = 5")
        with self.assertRaises(HTTPException) as stale:
            self.resolve(case, [2], "assign_person", face_id=2, target_person_id=2, target_person_name="Ben")
        self.assertEqual(stale.exception.status_code, 409)

        [case] = api_assignment_review(face_id=2, include_profile_comparisons=True)["items"]
        confirmed = self.resolve(case, [2], "confirm_references", face_id=2)
        replay_face_action(
            confirmed["history_action"]["id"], face_action_history(self.library_id)["revision"], self.library_id
        )
        self.assertTrue(refresh_assignment_review(lambda: True, profile_comparisons=True))
        comparison = api_assignment_review(person_id=1, include_profile_comparisons=True)
        self.assertEqual(comparison["page_source"], "cache")
        [case] = comparison["items"]
        original_preview = self.reviewed_face(2)

        recluster_all_active_faces()
        # The finished result stays pinned while regrouping is rescanned; it shows the current groups.
        pinned = api_assignment_review(
            person_id=1,
            include_profile_comparisons=True,
            page_source="cache",
            page_generation=comparison["page_generation"],
        )
        fresh = api_assignment_review(person_id=1, include_profile_comparisons=True)
        self.assertEqual(fresh["page_source"], "cache")
        self.assertEqual(fresh["page_generation"], comparison["page_generation"])
        self.assertEqual(pinned["items"], fresh["items"])
        self.assertEqual(fresh["items"][0]["id"], case["id"])
        self.assertNotEqual(fresh["items"][0]["faces"][0]["cluster_id"], original_preview["cluster_id"])
        window = api_assignment_review(person_id=1, include_profile_comparisons=True, page_source="window")
        self.assertEqual(window["items"], fresh["items"])
        self.assertTrue(refresh_pending_person_suggestions())
        self.assertTrue(refresh_assignment_review(lambda: True, profile_comparisons=True))
        cache = api_assignment_review(person_id=1, include_profile_comparisons=True)
        self.assertEqual(cache["page_source"], "cache")
        self.assertNotEqual(cache["page_generation"], fresh["page_generation"])
        self.assertEqual(cache["items"], fresh["items"])

        moved = self.resolve(case, [2], "move_to_unnamed", face_id=2, expected_faces=[original_preview])
        self.assertEqual(self.assignments()[1], (2, None, "active"))
        replay_face_action(
            moved["history_action"]["id"], face_action_history(self.library_id)["revision"], self.library_id
        )
        self.assertEqual(self.assignments()[1], (2, 1, "active"))

        saved = self.resolve(
            case,
            [2],
            "assign_person",
            face_id=2,
            target_person_id=2,
            target_person_name="Ben",
            expected_faces=[original_preview],
        )
        self.assertEqual(
            self.assignments(),
            [(1, 1, "active"), (2, 2, "active"), (3, 2, "active"), (4, 1, "active"), (5, 1, "active")],
        )
        replay_face_action(
            saved["history_action"]["id"], face_action_history(self.library_id)["revision"], self.library_id
        )
        self.assertEqual(self.assignments()[1], (2, 1, "active"))

    def assignments(self):
        with closing(schema.get_conn()) as conn:
            return [
                tuple(row)
                for row in conn.execute("""
                SELECT f.id, c.person_id, f.review_status FROM face f LEFT JOIN cluster c ON c.id=f.cluster_id
                ORDER BY f.id
            """)
            ]

    def reviewed_face(self, face_id):
        face = api_assignment_review(face_id=face_id)["face"]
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
        self.change(
            "UPDATE face SET cluster_id=CASE id WHEN 2 THEN 1 ELSE 2 END, review_status='active' WHERE id IN (2, 3)"
        )

        scoped = api_assignment_review(person_id=1)
        self.assertEqual(scoped["person"], {"id": 1, "name": "Andrea"})
        self.assertEqual(scoped["archive"]["total"], 2)
        case = scoped["archive"]["items"][0]
        self.assertEqual([face["face_id"] for face in case["faces"]], [2])
        self.assertEqual(api_assignment_review(person_id=2)["archive"]["total"], 0)
        self.assertEqual(api_assignment_review(face_id=2)["archive"]["items"][0]["id"], case["id"])
        batch = app.api_apply_assignment_review_archive(
            app._AssignmentReviewArchive(
                library_id=self.library_id,
                person_id=1,
                tokens=[case["archive_token"]],
            )
        )
        self.assertEqual(self.assignments(), [(1, 1, "active"), (2, None, "unknown_person"), (3, 1, "active")])
        archived_face = api_assignment_review(face_id=2)
        self.assertIsNone(archived_face["face"])
        self.assertEqual(archived_face["archive"]["latest_batch"], batch)
        app.api_undo_assignment_review_archive(
            app._AssignmentReviewArchiveUndo(
                library_id=self.library_id,
                batch_id=batch["batch_id"],
            )
        )
        self.assertEqual(self.assignments(), [(1, 1, "active"), (2, 1, "active"), (3, 1, "active")])

    def test_conflicting_backups_only_offer_manual_review(self):
        self.change("UPDATE face SET cluster_id=NULL, review_status='unknown_person' WHERE id=2")
        self.backup("database-archived.sqlite")
        self.change("UPDATE face SET cluster_id=1, review_status='active' WHERE id=2")
        self.backup("database-named.sqlite")
        [case] = api_assignment_review(person_id=1)["archive"]["items"]
        self.assertEqual(case["reason_code"], "conflicting_backup_evidence")
        self.assertEqual(case["faces"][0]["face_id"], 2)
        self.assertNotIn("archive_token", case)
        with self.assertRaises(HTTPException) as refused:
            app.api_apply_assignment_review_archive(
                app._AssignmentReviewArchive(
                    library_id=self.library_id,
                    person_id=1,
                    tokens=[case["id"]],
                )
            )
        self.assertEqual(refused.exception.status_code, 409)
        self.assertEqual(self.assignments()[1], (2, 1, "active"))

    def test_person_sort_interleaves_archived_conflicts_and_candidates_before_offsets(self):
        self.change("UPDATE person SET name = CASE id WHEN 1 THEN 'Zoë' ELSE 'Äna' END")
        self.change("UPDATE face SET cluster_id=NULL, review_status='unknown_person'")
        self.backup("database-archived.sqlite")
        self.change("UPDATE face SET review_status='not_face' WHERE id=3")
        self.backup("database-disagreeing.sqlite")
        self.change("UPDATE face SET cluster_id=CASE id WHEN 3 THEN 3 ELSE 1 END, review_status='active'")

        default = api_assignment_review()["archive"]
        self.assertEqual([item["faces"][0]["face_id"] for item in default["items"]], [1, 2, 3])
        candidate, _, conflict = default["items"]
        self.assertIn("archive_token", candidate)
        self.assertNotIn("archive_token", conflict)
        with patch.object(assignment_review_api, "ASSIGNMENT_REVIEW_PAGE", 2):
            first = api_assignment_review(person_sort="asc")["archive"]
            second = api_assignment_review(person_sort="asc", archive_offset=2)["archive"]
            descending = api_assignment_review(person_sort="desc")["archive"]
        self.assertEqual(first["items"], [conflict, candidate])
        self.assertEqual(second["items"], default["items"][1:2])
        self.assertEqual(descending["items"], default["items"][:2])
        self.assertEqual(first["total"], 3)
        self.assertTrue(first["has_more"])
        self.assertFalse(second["has_more"])

    def test_cross_group_move_is_explicit_and_undoable(self):
        source_faces = [self.reviewed_face(2), self.reviewed_face(3)]
        body = {
            "action": "move_to_unnamed",
            "review_source_person_id": 1,
            "face_ids": [2, 3],
            "expected_library_id": self.library_id,
            "expected_faces": source_faces,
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
        app.api_undo_face_action(
            app._FaceActionReplay(
                library_id=history["library_id"],
                revision=history["revision"],
                action_id=history["undo"]["id"],
            )
        )
        self.assertEqual(self.assignments(), [(1, 1, "active"), (2, 1, "active"), (3, 1, "active")])

    def test_gallery_assignment_guards_existing_and_new_targets_without_review_scope(self):
        body = {
            "action": "assign_person",
            "face_ids": [2],
            "expected_library_id": self.library_id,
            "expected_faces": [{"id": 2, "cluster_id": 1, "review_status": "active", "person_name": "Andrea"}],
            "person_name": "Ben",
        }
        for target in (None, 1):
            with self.assertRaises(HTTPException) as stale:
                app.api_batch_update_faces({**body, "expected_target_person_id": target})
            self.assertEqual(stale.exception.status_code, 409)
        self.assertEqual(self.assignments()[1], (2, 1, "active"))
        app.api_batch_update_faces({**body, "expected_target_person_id": 2})
        self.assertEqual(self.assignments(), [(1, 1, "active"), (2, 2, "active"), (3, 1, "active")])

    def test_review_reassignment_refuses_changed_target(self):
        body = {
            "action": "assign_person",
            "review_source_person_id": 1,
            "face_ids": [2],
            "expected_library_id": self.library_id,
            "expected_faces": [self.reviewed_face(2)],
            "person_name": "Ben",
            "expected_target_person_id": 2,
        }
        self.change("UPDATE person SET name='Bent' WHERE id=2")
        with self.assertRaises(HTTPException) as stale:
            app.api_batch_update_faces(body)
        self.assertEqual(stale.exception.status_code, 409)
        self.assertEqual(self.assignments()[1], (2, 1, "active"))
        self.assertNotIn("Ben", [person["name"] for person in person_directory.list_persons()])

    def test_late_reference_confirmation_blocks_an_old_batch_correction(self):
        old_faces = [self.reviewed_face(2), self.reviewed_face(3)]
        app.api_confirm_assignment_review_references(
            app._AssignmentReviewReferences(
                library_id=self.library_id,
                person_id=1,
                face_ids=[2],
                expected_faces=old_faces[:1],
            )
        )
        with self.assertRaises(HTTPException) as stale:
            app.api_batch_update_faces(
                {
                    "action": "move_to_unnamed",
                    "review_source_person_id": 1,
                    "face_ids": [2, 3],
                    "expected_library_id": self.library_id,
                    "expected_faces": old_faces,
                }
            )
        self.assertEqual(stale.exception.status_code, 409)
        self.assertTrue(self.reviewed_face(2)["is_trusted"])
        self.assertEqual(self.assignments(), [(1, 1, "active"), (2, 1, "active"), (3, 1, "active")])
