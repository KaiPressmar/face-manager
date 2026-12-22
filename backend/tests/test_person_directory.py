import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException

from backend import app
from backend.db import schema
from backend.services import storage
from backend.tests.router_endpoints import person_endpoints


class PersonDirectoryTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        database = patch.object(schema, "DB_PATH", str(Path(folder.name) / "library.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        storage.app_cache.clear()
        self.addCleanup(storage.app_cache.clear)
        schema.init_db()

        with closing(schema.get_conn()) as conn, conn:
            conn.executemany(
                "INSERT INTO person(id, name) VALUES (?, ?)",
                [
                    (10, "Ben"),
                    (20, "Zoë %"),
                    (30, "Anna"),
                    (40, "Änne"),
                ],
            )
            conn.executemany(
                "INSERT INTO cluster(id, person_id) VALUES (?, ?)",
                [
                    (101, 10),
                    (102, 10),
                    (201, 20),
                ],
            )
            for image_id in range(1, 6):
                filename = f"photo-{image_id}.jpg"
                path = f"/pictures/{filename}"
                values = (image_id, path, "/pictures", filename)
                conn.execute("INSERT INTO image(id, path, directory, filename) VALUES (?, ?, ?, ?)", values)
                if image_id != 5:
                    conn.execute(
                        "INSERT INTO image_location(image_id, path, directory, filename) VALUES (?, ?, ?, ?)", values
                    )
            conn.execute(
                "INSERT INTO image_location(image_id, path, directory, filename) VALUES (1, '/copies/first.jpg', '/copies', 'first.jpg')"
            )
            conn.executemany(
                "INSERT INTO face(id, image_id, cluster_id, review_status) VALUES (?, ?, ?, ?)",
                [
                    (1, 3, 101, "unknown_person"),
                    (2, 1, 101, "active"),
                    (3, 1, 102, "active"),
                    (4, 2, 102, "active"),
                    (5, 3, 101, "not_face"),
                    (6, 4, 201, "active"),
                    (7, 5, 102, "active"),
                ],
            )

    def test_directory_reports_cheap_review_counts_without_building_the_overview(self):
        self.assertEqual(
            person_endpoints()["api_person_directory"]()["review_counts"], {"open_groups": 0, "suggestions": 0}
        )
        with closing(schema.get_conn()) as conn, conn:
            conn.executemany("INSERT INTO cluster(id, person_id) VALUES (?, NULL)", [(301,), (302,), (303,), (304,)])
            conn.executemany(
                "INSERT INTO face(id, image_id, cluster_id, review_status) VALUES (?, ?, ?, ?)",
                [
                    (31, 1, 301, "active"),
                    (32, 2, 301, "active"),
                    (33, 1, 302, "not_face"),
                    (34, 2, 303, "active"),
                    (35, 3, 304, "active"),
                ],
            )
            conn.execute("UPDATE person_suggestion_state SET processed_generation = generation")
            conn.executemany(
                """INSERT INTO cluster_person_suggestion(
                       cluster_id, person_id, confidence, best_distance, runner_up_margin, support_count,
                       face_count, support_ratio, status, generation, snapshot_token, eligible_face_ids,
                       reference_face_ids, proposal_kind, independent_capture_count)
                   SELECT ?, 10, 0.8, 0.3, 0.1, 2, 1, 0.5, ?, processed_generation, 'token', '[]', '[]', 'group', 2
                   FROM person_suggestion_state""",
                [(303, "pending"), (304, "dismissed")],
            )
        storage.app_cache.clear()
        with (
            patch("backend.services.cluster_overview.cluster_overview_json", side_effect=AssertionError) as overview,
            patch.object(storage, "list_face_review_groups", side_effect=AssertionError),
        ):
            result = person_endpoints()["api_person_directory"]()
            self.assertEqual(result["review_counts"], {"open_groups": 3, "suggestions": 1})
            self.assertEqual(result["total"], 4)
            overview.assert_not_called()

    def test_search_pagination_and_representative_faces(self):
        first = person_endpoints()["api_person_directory"](limit=2)
        second = person_endpoints()["api_person_directory"](limit=2, offset=2)
        self.assertEqual((first["total"], first["offset"], first["limit"], first["has_more"]), (4, 0, 2, True))
        self.assertEqual([person["id"] for person in first["items"]], [30, 40])
        self.assertEqual([person["id"] for person in second["items"]], [10, 20])
        self.assertFalse(second["has_more"])
        name_fields = {"first_name": None, "last_name": None, "nickname": None, "name_needs_review": False}
        self.assertEqual(
            first["items"][0],
            {
                "id": 30,
                "name": "Anna",
                "representative_face_id": None,
                "photo_count": 0,
                **name_fields,
                "label": "Anna",
            },
        )
        self.assertEqual(
            person_endpoints()["api_person_profile"](10),
            {
                **second["items"][0],
                "assignment_library_id": app.get_library_epoch(),
            },
        )
        self.assertEqual(
            second["items"][0],
            {
                "id": 10,
                "name": "Ben",
                "representative_face_id": 2,
                "photo_count": 2,
                **name_fields,
                "label": "Ben",
            },
        )
        self.assertEqual(
            [item["id"] for item in person_endpoints()["api_person_directory"](search=" ÄN ")["items"]], [30, 40]
        )
        self.assertEqual([item["id"] for item in person_endpoints()["api_person_directory"](search="%")["items"]], [20])
        self.assertEqual(person_endpoints()["api_person_directory"](offset=20)["items"], [])

    def test_photos_are_distinct_and_profile_is_scoped_by_id(self):
        request = SimpleNamespace(headers={})
        first = person_endpoints()["api_person_photos"](request, 10, limit=1)
        second = person_endpoints()["api_person_photos"](request, 10, limit=1, offset=1)
        self.assertEqual({first["items"][0]["id"], second["items"][0]["id"]}, {1, 2})
        self.assertEqual((first["total"], second["total"]), (2, 2))
        self.assertEqual((first["has_more"], second["has_more"]), (True, False))
        self.assertEqual(person_endpoints()["api_person_photos"](request, 30)["items"], [])
        with self.assertRaises(HTTPException) as missing:
            person_endpoints()["api_person_profile"](999)
        self.assertEqual(missing.exception.status_code, 404)
        with self.assertRaises(HTTPException) as missing_photos:
            person_endpoints()["api_person_photos"](request, 999)
        self.assertEqual(missing_photos.exception.status_code, 404)

    def test_cluster_summary_uses_a_representative_active_face(self):
        list_item = next(item for item in storage.list_cluster_summaries() if item["cluster_id"] == 101)
        self.assertEqual((list_item["face_count"], list_item["representative_face_id"]), (1, 2))
        self.assertEqual(storage.get_cluster_summary(101), list_item)

    def test_guarded_rename_and_merge_invalidate_directory_and_keep_exact_scope(self):
        request = SimpleNamespace(headers={})
        self.assertEqual(person_endpoints()["api_person_profile"](10)["photo_count"], 2)
        self.assertEqual(person_endpoints()["api_person_photos"](request, 20)["total"], 1)
        self.assertEqual(person_endpoints()["api_person_directory"](search="Ben")["total"], 1)

        with patch.object(app, "notify_clusters_changed"), patch.object(app.person_suggestion_worker, "wake"):
            for payload in (
                {"name": "Zoë %", "expected_target_person_id": None},
                {"name": "Zoë %", "expected_target_person_id": 30},
                {"name": "Ein freier Name", "expected_target_person_id": 20},
            ):
                with self.assertRaises(HTTPException) as stale:
                    person_endpoints()["api_rename_person"](10, payload)
                self.assertEqual(stale.exception.status_code, 409)
                self.assertEqual(person_endpoints()["api_person_profile"](10)["name"], "Ben")

            renamed = person_endpoints()["api_rename_person"](
                10,
                {
                    "name": "Benn",
                    "expected_target_person_id": None,
                    "expected_library_id": app.get_library_epoch(),
                },
            )
            self.assertEqual(renamed["person_id"], 10)
            self.assertEqual(person_endpoints()["api_person_profile"](10)["name"], "Benn")
            self.assertEqual(person_endpoints()["api_person_directory"](search="Benn")["items"][0]["id"], 10)
            merged = person_endpoints()["api_rename_person"](10, {"name": "ZOË %", "expected_target_person_id": 20})
            self.assertEqual(merged["person_id"], 20)
            self.assertEqual(person_endpoints()["api_person_photos"](request, 20)["total"], 3)
            with self.assertRaises(HTTPException) as merged_source:
                person_endpoints()["api_person_profile"](10)
            self.assertEqual(merged_source.exception.status_code, 404)

    def test_person_management_rejects_a_replaced_library_even_when_ids_match(self):
        previous_library = person_endpoints()["api_person_profile"](10)["assignment_library_id"]
        with patch("backend.api.persons.get_library_epoch", return_value="replacement-library"):
            with self.assertRaises(HTTPException) as stale_rename:
                person_endpoints()["api_rename_person"](
                    10,
                    {
                        "name": "Zoë %",
                        "expected_target_person_id": 20,
                        "expected_library_id": previous_library,
                    },
                )
            self.assertEqual(stale_rename.exception.status_code, 409)
            with self.assertRaises(HTTPException) as stale_delete:
                person_endpoints()["api_delete_person"](10, "unassigned", expected_library_id=previous_library)
            self.assertEqual(stale_delete.exception.status_code, 409)
        self.assertEqual(person_endpoints()["api_person_profile"](10)["name"], "Ben")

    def _delete_person_into(self, group):
        from backend.services.person_directory import delete_person

        with closing(schema.get_conn()) as conn:
            faces_before = conn.execute("SELECT COUNT(*) FROM face").fetchone()[0]
        delete_person(10, group)
        with closing(schema.get_conn()) as conn:
            self.assertIsNone(conn.execute("SELECT 1 FROM person WHERE id = 10").fetchone())
            self.assertIsNone(conn.execute("SELECT 1 FROM cluster WHERE person_id = 10").fetchone())
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM face").fetchone()[0], faces_before)
            self.assertEqual(conn.execute("SELECT person_id FROM cluster WHERE id = 201").fetchone()[0], 20)

    def test_delete_person_into_unassigned_releases_emptied_clusters(self):
        self._delete_person_into("unassigned")
        with closing(schema.get_conn()) as conn:
            statuses = {row[0] for row in conn.execute("SELECT review_status FROM face WHERE id IN (2, 3, 4, 7)")}
        self.assertEqual(statuses, {"active"})

    def test_delete_person_into_unknown_person(self):
        self._delete_person_into("unknown_person")

    def test_delete_person_into_not_face(self):
        self._delete_person_into("not_face")
