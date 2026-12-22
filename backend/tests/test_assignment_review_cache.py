"""The assignment review serves its finished background result quickly and safely."""

from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
import unittest
from unittest.mock import patch

import numpy as np

from backend import app as app
from backend.api import assignment_review as assignment_review_api
from backend.db import schema
from backend.services import assignment_review as review
from backend.services import assignment_review_worker as worker
from backend.services.assignment_review_metadata import record_person_rejection
from backend.services.cache import app_cache
from backend.tests.router_endpoints import api_assignment_review

_PEOPLE = 6
_FACES_PER_PERSON = 400


class AssignmentReviewCacheTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        database = patch.object(schema, "DB_PATH", str(Path(folder.name) / "library.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        app_cache.clear()
        self.addCleanup(app_cache.clear)
        self.addCleanup(worker._forget_sets)
        schema.init_db(scan_sources=False)
        rng = np.random.default_rng(7)
        with closing(schema.get_conn()) as conn, conn:
            face_id = 0
            for person in range(1, _PEOPLE + 1):
                conn.execute("INSERT INTO person(id, name) VALUES (?, ?)", (person, f"Person {person}"))
                conn.execute(
                    "INSERT INTO cluster(id, label, person_id) VALUES (?, ?, ?)", (person, f"P{person}", person)
                )
                center = rng.normal(size=512)
                for _ in range(_FACES_PER_PERSON):
                    face_id += 1
                    conn.execute(
                        """
                        INSERT INTO image(id, path, directory, filename, content_hash, raw_width, raw_height,
                                          exif_orientation)
                        VALUES (?, ?, '', ?, printf('%064d', ?), 500, 500, 1)
                    """,
                        (face_id, f"{face_id}.jpg", f"{face_id}.jpg", face_id),
                    )
                    vector = (center + rng.normal(scale=0.3, size=512)).astype(np.float32)
                    conn.execute(
                        """
                        INSERT INTO face(id, image_id, cluster_id, embedding, bbox_x, bbox_y, bbox_w, bbox_h)
                        VALUES (?, ?, ?, ?, 10, 10, 80, 80)
                    """,
                        (face_id, face_id, person, vector.tobytes()),
                    )
            # Every 50th face was once rejected for its person: a recurrence case.
            for person in range(1, _PEOPLE + 1):
                first = (person - 1) * _FACES_PER_PERSON + 1
                record_person_rejection(conn, list(range(first, first + _FACES_PER_PERSON, 50)), person)

    def finish_scan(self):
        while worker.refresh_assignment_review(lambda: True):
            pass

    def change(self, sql, *parameters):
        with closing(schema.get_conn()) as conn, conn:
            conn.execute(sql, parameters)

    def test_warm_request_is_served_from_the_finished_scan(self):
        self.finish_scan()
        api_assignment_review(limit=20)
        started = perf_counter()
        result = api_assignment_review(limit=20)
        elapsed = perf_counter() - started
        self.assertEqual(result["page_source"], "cache")
        self.assertEqual(result["total"], _PEOPLE * _FACES_PER_PERSON // 50)
        self.assertLess(elapsed, 0.3)

    def test_changed_case_disappears_before_the_next_scan(self):
        self.finish_scan()
        first = api_assignment_review(limit=20)
        moved = first["items"][0]
        self.assertEqual(moved["kind"], "recurrence")
        self.change("UPDATE face SET cluster_id = 2 WHERE id = ?", moved["faces"][0]["face_id"])
        after = api_assignment_review(limit=20)
        self.assertTrue(after["background_status"]["pending"])
        self.assertEqual(after["page_source"], "cache")
        self.assertEqual(after["page_generation"], first["page_generation"])
        self.assertEqual(after["total"], first["total"] - 1)
        self.assertNotIn(moved["id"], [item["id"] for item in after["items"]])
        # A renamed person makes the recorded evidence unusable as well.
        self.change("UPDATE person SET name = 'Renamed' WHERE id = 3")
        renamed = api_assignment_review(limit=24, person_id=3)
        self.assertEqual(renamed["items"], [])

    def test_paging_stays_on_one_result_across_background_changes(self):
        self.finish_scan()
        first = api_assignment_review(limit=10)
        pinned = {"page_source": first["page_source"], "page_generation": first["page_generation"]}
        # An unrelated assignment changes the generation and starts a new scan.
        self.change("UPDATE face SET cluster_id = 1 WHERE id = ?", _FACES_PER_PERSON + 2)
        worker.refresh_assignment_review(lambda: True)
        second = api_assignment_review(limit=10, offset=10, **pinned)
        self.assertEqual(second["page_source"], "cache")
        self.assertEqual(second["page_generation"], first["page_generation"])
        ids = [item["id"] for item in first["items"] + second["items"]]
        self.assertEqual(len(set(ids)), 20)
        # Once the new scan is published, the old result still serves pinned pages.
        self.finish_scan()
        newest = api_assignment_review(limit=10)
        self.assertNotEqual(newest["page_generation"], first["page_generation"])
        self.assertEqual(api_assignment_review(limit=10, offset=10, **pinned)["items"], second["items"])

    def test_person_request_uses_the_finished_scan_when_the_library_scan_is_limited(self):
        with patch.object(review, "_MAX_PEERS", 1):
            self.finish_scan()
        result = api_assignment_review(person_id=2, include_archive=False)
        self.assertEqual(result["page_source"], "cache")
        self.assertTrue(result["comparison_limited"])
        self.assertEqual(result["total"], _FACES_PER_PERSON // 50)
        self.assertTrue(all(item["person_id"] == 2 for item in result["items"]))

    def test_without_a_finished_scan_the_live_window_is_bounded(self):
        with patch.object(assignment_review_api, "FOREGROUND_SCAN", 60):
            result = api_assignment_review(include_archive=False)
        self.assertEqual(result["page_source"], "window")
        self.assertEqual(result["scanned_count"], 60)
        self.assertEqual(result["next_scan_after"], 60)
        self.assertEqual(result["total"], 2)

    def test_restart_keeps_the_previous_result_until_the_new_scan_starts(self):
        self.finish_scan()
        before = api_assignment_review(limit=5)
        worker._forget_sets()
        self.change("UPDATE face SET cluster_id = 1 WHERE id = ?", _FACES_PER_PERSON + 2)
        after = api_assignment_review(limit=5)
        self.assertEqual(after["page_source"], "cache")
        self.assertEqual([item["id"] for item in after["items"]], [item["id"] for item in before["items"]])

    def test_person_scope_matches_a_full_scan(self):
        everything = {"items": []}
        scan_after = None
        while True:
            window = review.assignment_review_window(include_dismissed=True, scan_after=scan_after)
            everything["items"].extend(window["items"])
            if (scan_after := window["next_scan_after"]) is None:
                break
        for person in (1, 4):
            with self.subTest(person=person):
                scoped = review.assignment_review_window(person_id=person, include_dismissed=True)
                self.assertEqual(
                    [item["id"] for item in scoped["items"]],
                    [item["id"] for item in everything["items"] if item["person_id"] == person],
                )


if __name__ == "__main__":
    unittest.main()
