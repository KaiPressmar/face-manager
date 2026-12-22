from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from backend.db import schema
from backend.services import assignment_review as review
from backend.services import assignment_review_worker as worker
from backend.services import background_pass
from backend.services import library_epoch
from backend.services.assignment_review_metadata import dismiss_evidence, record_person_rejection


class AssignmentReviewWorkerTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        db = patch.object(schema, "DB_PATH", str(Path(folder.name) / "library.sqlite"))
        db.start()
        self.addCleanup(db.stop)
        schema.init_db(scan_sources=False)
        with closing(schema.get_conn()) as conn, conn:
            conn.executescript("""
                INSERT INTO person(id, name) VALUES (1, 'Andrea'), (2, 'Ben');
                INSERT INTO cluster(id, person_id) VALUES (1, 1), (2, 2);
                INSERT INTO image(id, path, directory, filename)
                VALUES (1, 'a.jpg', '', 'a.jpg'), (2, 'b.jpg', '', 'b.jpg'), (3, 'c.jpg', '', 'c.jpg');
                INSERT INTO face(id, cluster_id, image_id)
                VALUES (1, 1, 1), (2, 1, 2), (3, 2, 3);
            """)
            record_person_rejection(conn, [2], 1)

    def test_activity_reports_only_regular_calculation_and_durable_progress(self):
        def assert_activity(phase, checked_faces):
            self.assertEqual(
                worker.assignment_review_activity(),
                {
                    "library_id": library_epoch.get_library_epoch(),
                    "phase": phase,
                    "checked_faces": checked_faces,
                },
            )

        scan_window = review.assignment_review_window

        def scan(**arguments):
            assert_activity("running", 0)
            return scan_window(**arguments)

        def await_publication():
            assert_activity("waiting", 0)
            return True

        assert_activity("waiting", 0)
        self.assertFalse(worker.refresh_assignment_review(lambda: False))
        assert_activity("waiting", 0)
        with (
            patch.object(worker, "_WINDOW_SIZE", 1),
            patch.object(review, "assignment_review_window", side_effect=scan),
            patch.object(worker.YieldingPass, "wait_until_publishable", side_effect=await_publication),
        ):
            self.assertTrue(worker.refresh_assignment_review(lambda: True))
        assert_activity("waiting", 1)
        self.assertTrue(worker.refresh_assignment_review(lambda: True))
        assert_activity("idle", 3)

        profile_window = review.profile_comparison_window

        def scan_profile(**arguments):
            assert_activity("idle", 3)
            return profile_window(**arguments)

        with patch.object(review, "profile_comparison_window", side_effect=scan_profile):
            self.assertTrue(worker.refresh_assignment_review(lambda: True, profile_comparisons=True))
        assert_activity("idle", 3)

    def test_activity_is_scoped_to_library_and_drops_the_window_after_failure(self):
        def fail_window(**_arguments):
            self.assertEqual(worker.assignment_review_activity()["phase"], "running")
            with patch.object(library_epoch, "get_library_epoch", return_value="replacement"):
                self.assertEqual(
                    worker.assignment_review_activity(),
                    {
                        "library_id": "replacement",
                        "phase": "waiting",
                        "checked_faces": 0,
                    },
                )
            raise RuntimeError("could not scan")

        with patch.object(review, "assignment_review_window", side_effect=fail_window):
            with self.assertRaisesRegex(RuntimeError, "could not scan"):
                worker.refresh_assignment_review(lambda: True)
        self.assertEqual(worker.assignment_review_activity()["phase"], "waiting")

    def test_activity_does_not_report_calculation_for_an_outdated_generation(self):
        scan_window = review.assignment_review_window

        def scan(**arguments):
            self.assertEqual(worker.assignment_review_activity()["phase"], "running")
            with closing(schema.get_conn()) as conn, conn:
                conn.execute("UPDATE person_suggestion_state SET generation = generation + 1 WHERE id = 1")
            self.assertEqual(worker.assignment_review_activity()["phase"], "waiting")
            return scan_window(**arguments)

        with patch.object(review, "assignment_review_window", side_effect=scan):
            self.assertFalse(worker.refresh_assignment_review(lambda: True))

    def test_resume_publish_scope_dismissal_and_invalidation(self):
        with patch.object(worker, "_WINDOW_SIZE", 1):
            self.assertTrue(worker.refresh_assignment_review(lambda: True))
            result, status = worker.cached_assignment_review()
            self.assertIsNone(result)
            self.assertEqual(status, {"pending": True, "checked_faces": 1, "suggestions": 0, "complete": False})
            self.assertTrue(worker.refresh_assignment_review(lambda: True))
            self.assertTrue(worker.refresh_assignment_review(lambda: True))
            self.assertFalse(worker.refresh_assignment_review(lambda: True))

        result, status = worker.cached_assignment_review(person_id=1)
        self.assertEqual(status, {"pending": False, "checked_faces": 3, "suggestions": 1, "complete": True})
        [hint] = result["items"]
        self.assertEqual(hint["reason_code"], "explicit_rejection")
        self.assertEqual(hint["faces"][0]["face_id"], 2)
        self.assertEqual(worker.cached_assignment_review(person_id=2)[0]["items"], [])
        with closing(schema.get_conn()) as conn, conn:
            self.assertEqual(
                tuple(conn.execute("SELECT cluster_id, review_status FROM face WHERE id = 2").fetchone()), (1, "active")
            )
        dismiss_evidence(hint["id"])
        self.assertEqual(worker.cached_assignment_review()[0]["items"], [])
        self.assertEqual(worker.assignment_review_status()["suggestions"], 0)
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("DELETE FROM assignment_review_dismissal")
        finished, _ = worker.cached_assignment_review()
        self.assertEqual(finished["items"], [hint])
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("UPDATE face SET cluster_id = 2 WHERE id = 2")
        # The finished result keeps serving while the next scan is pending,
        # without the case whose face moved to another person.
        stale, status = worker.cached_assignment_review()
        self.assertTrue(status["pending"])
        self.assertEqual((stale["items"], stale["set_id"]), ([], finished["set_id"]))
        self.assertTrue(worker.refresh_assignment_review(lambda: True))
        self.assertEqual(worker.cached_assignment_review()[0]["items"], [])
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("""
                INSERT INTO app_settings(key, value) VALUES ('cluster_outlier_threshold', '0.65')
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """)
        self.assertTrue(worker.cached_assignment_review()[1]["pending"])
        self.assertEqual(worker.cached_assignment_review()[0]["items"], [])
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("DELETE FROM assignment_review_scan")
        self.assertIsNone(worker.cached_assignment_review()[0])

    def test_refuses_publication_if_work_or_data_changes_during_scan(self):
        readiness = iter([True, False])
        self.assertFalse(worker.refresh_assignment_review(lambda: next(readiness)))
        self.assertEqual(worker.assignment_review_status()["checked_faces"], 0)

        readiness = iter([False, True])

        def change_assignment():
            if next(readiness):
                with closing(schema.get_conn()) as conn, conn:
                    conn.execute("UPDATE face SET cluster_id = 2 WHERE id = 2")
            return True

        self.assertFalse(worker.refresh_assignment_review(change_assignment))
        self.assertEqual(worker.assignment_review_status()["checked_faces"], 0)
        self.assertTrue(worker.refresh_assignment_review(lambda: True))
        self.assertEqual(worker.cached_assignment_review()[0]["items"], [])

    def test_foreground_read_pauses_a_scanned_window_instead_of_discarding_it(self):
        readiness = iter([True, False, False, True, True])
        with patch.object(background_pass, "sleep") as wait:
            self.assertTrue(worker.refresh_assignment_review(lambda: next(readiness), may_continue=lambda: True))
        self.assertEqual(wait.call_count, 2)
        self.assertEqual(worker.assignment_review_status()["checked_faces"], 3)

        with closing(schema.get_conn()) as conn, conn:
            conn.execute("UPDATE face SET cluster_id = 2 WHERE id = 2")
        readiness = iter([True, False])
        with patch.object(background_pass, "sleep"):
            self.assertFalse(worker.refresh_assignment_review(lambda: next(readiness), may_continue=lambda: False))
        self.assertTrue(worker.assignment_review_status()["pending"])

    def test_library_wide_limit_is_not_attributed_to_an_individual_profile(self):
        with patch.object(review, "_MAX_PEERS", 1):
            self.assertTrue(worker.refresh_assignment_review(lambda: True))
            result, status = worker.cached_assignment_review()
            self.assertTrue(result["comparison_limited"])
            self.assertFalse(status["complete"])
            # A library-wide limit still serves the finished per-person result
            # and reports the limit; a scoped live scan can show full coverage.
            person, _ = worker.cached_assignment_review(person_id=2)
            self.assertEqual(person["items"], [])
            self.assertTrue(person["comparison_limited"])
            scoped = review.list_assignment_review(person_id=2)
            self.assertFalse(scoped["comparison_limited"])
            self.assertTrue(scoped["complete"])

    def test_profile_comparisons_are_cached_separately_and_invalidated(self):
        vectors = np.eye(2, 512, dtype=np.float32)
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("UPDATE face SET embedding = ? WHERE id = 1", (vectors[0].tobytes(),))
            conn.execute("UPDATE face SET embedding = ? WHERE id = 2", (vectors[1].tobytes(),))
            for number in (4, 5):
                filename = f"archive-{number}.jpg"
                conn.execute(
                    "INSERT INTO image(id, path, directory, filename) VALUES (?, ?, '.', ?)",
                    (number, filename, filename),
                )
                conn.execute(
                    "INSERT INTO face(image_id, cluster_id, embedding) VALUES (?, 1, ?)",
                    (number, vectors[0].tobytes()),
                )
        self.assertTrue(worker.refresh_assignment_review(lambda: True))
        self.assertTrue(worker.refresh_assignment_review(lambda: True, profile_comparisons=True))
        [regular] = worker.cached_assignment_review()[0]["items"]
        self.assertEqual(regular["kind"], "recurrence")
        [neutral] = worker.cached_assignment_review(profile_comparisons=True)[0]["items"]
        self.assertEqual(neutral["kind"], "profile_comparison")
        self.assertEqual(neutral["id"], review.list_profile_comparisons()["items"][0]["id"])
        self.assertTrue(dismiss_evidence(neutral["id"]))
        self.assertEqual(worker.cached_assignment_review(profile_comparisons=True)[0]["items"], [])
        self.assertEqual(worker.cached_assignment_review()[0]["items"], [regular])
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("UPDATE face SET embedding = ? WHERE id = 2", (vectors[0].tobytes(),))
        self.assertTrue(worker.cached_assignment_review(profile_comparisons=True)[1]["pending"])
        self.assertTrue(worker.refresh_assignment_review(lambda: True, profile_comparisons=True))
        self.assertEqual(worker.cached_assignment_review(profile_comparisons=True)[0]["items"], [])
