import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from backend.db import schema
from backend.services import storage
from backend.services.person_directory import list_person_directory


class PersonDirectorySortTest(unittest.TestCase):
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
                    (20, "Zoë"),
                    (30, "Anna"),
                    (40, "Änne"),
                ],
            )
            conn.executemany("INSERT INTO cluster(id, person_id) VALUES (?, ?)", [(101, 10), (102, 10), (201, 20)])
            conn.execute("INSERT INTO image(id, path, directory, filename) VALUES (1, '/p/1.jpg', '/p', '1.jpg')")
            conn.execute(
                "INSERT INTO image_location(image_id, path, directory, filename) VALUES (1, '/p/1.jpg', '/p', '1.jpg')"
            )
            # Ben: three active faces in two groups; Zoë: one active and one hidden face.
            conn.executemany(
                "INSERT INTO face(id, image_id, cluster_id, review_status) VALUES (?, 1, ?, ?)",
                [
                    (1, 101, "active"),
                    (2, 101, "active"),
                    (3, 102, "active"),
                    (4, 201, "active"),
                    (5, 201, "not_face"),
                ],
            )

    def ids(self, **options):
        return [item["id"] for item in list_person_directory(**options)["items"]]

    def test_name_is_the_default_and_faces_puts_the_most_faces_first(self):
        self.assertEqual(self.ids(), [30, 40, 10, 20])
        self.assertEqual(self.ids(sort="name"), [30, 40, 10, 20])
        # Ben (3 faces), Zoë (1), then Anna and Änne without faces by name.
        self.assertEqual(self.ids(sort="faces"), [10, 20, 30, 40])
        self.assertEqual(self.ids(sort="unknown"), [30, 40, 10, 20], "An unknown sort falls back to the name")

    def test_sorted_pages_continue_each_other_and_keep_search_and_cache_apart(self):
        first = list_person_directory(limit=2, sort="faces")
        second = list_person_directory(limit=2, offset=2, sort="faces")
        self.assertEqual([item["id"] for item in first["items"] + second["items"]], [10, 20, 30, 40])
        self.assertEqual((first["total"], first["has_more"], second["has_more"]), (4, True, False))
        self.assertEqual(self.ids(search="n", sort="faces"), [10, 30, 40])
        self.assertEqual(
            self.ids(sort="name", limit=2), [30, 40], "The sorted page must not be served for the name order"
        )
        self.assertEqual(self.ids(needs_review=True, sort="faces"), [])


if __name__ == "__main__":
    unittest.main()
