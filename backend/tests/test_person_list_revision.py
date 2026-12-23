import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi import Response

from backend.api import library
from backend.db import schema
from backend.services import events, storage
from backend.services.person_directory import (
    delete_person,
    list_persons,
    person_list_revision,
    rename_person,
    update_person_names,
)
from backend.tests.router_endpoints import person_endpoints


class PersonListRevisionTest(unittest.TestCase):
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
            conn.executemany("INSERT INTO person(id, name) VALUES (?, ?)", [(1, "Anna"), (2, "Ben")])
            conn.execute("INSERT INTO cluster(id, person_id) VALUES (10, 1)")
            conn.execute("INSERT INTO image(id, path, directory, filename) VALUES (1, '/p/a.jpg', '/p', 'a.jpg')")
            conn.execute("INSERT INTO face(id, image_id, cluster_id, review_status) VALUES (1, 1, 10, 'active')")

    def _changes(self, action) -> bool:
        before = person_list_revision()
        action()
        storage.invalidate_query_cache_tags(storage.QUERY_CACHE_TAG_PERSONS)
        return person_list_revision() != before

    def test_revision_follows_the_person_rows_only(self):
        revision = person_list_revision()
        self.assertRegex(revision, r"^[0-9a-f]{16}$")
        self.assertEqual(person_list_revision(), revision)

        def assign():
            with closing(schema.get_conn()) as conn, conn:
                conn.execute("INSERT INTO cluster(id, person_id) VALUES (11, 2)")
                conn.execute("UPDATE face SET cluster_id = 11 WHERE id = 1")

        self.assertFalse(self._changes(assign))  # Assigning faces does not touch persons.
        self.assertTrue(self._changes(lambda: rename_person(1, "Anna Neu", expected_target_person_id=None)))
        self.assertTrue(
            self._changes(lambda: update_person_names(1, expected_name="Anna Neu", name_parts={"nickname": "Anni"}))
        )
        self.assertTrue(self._changes(lambda: rename_person(2, "Anna Neu", expected_target_person_id=1)))  # Merge.
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("INSERT INTO person(id, name) VALUES (3, 'Cara')")
        self.assertTrue(self._changes(lambda: None))
        self.assertTrue(self._changes(lambda: delete_person(3, storage.REVIEW_GROUP_UNASSIGNED)))

    def test_list_endpoint_sends_the_revision_of_its_content(self):
        response = Response()
        persons = person_endpoints()["api_persons"](response)
        self.assertEqual(response.headers["x-persons-revision"], person_list_revision())
        self.assertEqual(persons, list_persons())

    def test_cluster_events_carry_the_revision(self):
        published = []
        with patch.object(library, "publish_cluster_change", lambda *a, **k: published.append((a, k))):
            library.publish_active_cluster_change("assign_person")
            library.publish_active_cluster_change("background_progress", source="x")
        revision = person_list_revision()
        self.assertEqual([item[1]["persons_revision"] for item in published], [revision, revision])

    def test_payload_without_database_has_no_revision(self):
        with (
            patch.object(library, "person_list_revision", create=True),
            patch("backend.services.person_directory.person_list_revision", side_effect=OSError),
        ):
            self.assertIsNone(library._current_persons_revision())

    def test_publish_cluster_change_adds_the_revision_to_the_payload(self):
        with (
            patch.object(events.event_hub, "publish") as publish,
            patch("backend.services.library_epoch.get_library_epoch", return_value="lib"),
        ):
            events.publish_cluster_change("assign_person", persons_revision="abc")
            events.publish_cluster_change("assign_person")
        self.assertEqual(
            publish.call_args_list[0].args[1],
            {"reason": "assign_person", "library_id": "lib", "persons_revision": "abc"},
        )
        self.assertNotIn("persons_revision", publish.call_args_list[1].args[1])


if __name__ == "__main__":
    unittest.main()
