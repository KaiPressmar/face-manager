"""The person filter list of the photo library matches the folder query."""

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from backend.db import schema
from backend.services.cache import app_cache
from backend.services.image_listing import _matching_images_cte, list_available_image_persons
from backend.services.storage import UNKNOWN_PERSON_LABEL

ACTIVE, NOT_FACE, UNKNOWN = (
    schema.FACE_REVIEW_STATUS_ACTIVE,
    schema.FACE_REVIEW_STATUS_NOT_FACE,
    schema.FACE_REVIEW_STATUS_UNKNOWN_PERSON,
)


def _legacy_persons(folders):
    """The query that served every call before the whole-library fast path."""
    cte, params = _matching_images_cte(folders=folders)
    with closing(schema.get_conn()) as conn:
        rows = conn.execute(
            f"""
            {cte}
            SELECT DISTINCT COALESCE(p.name, '{UNKNOWN_PERSON_LABEL}') AS person_name
            FROM matching_images
            JOIN face f ON f.image_id = matching_images.image_id
            LEFT JOIN cluster c ON f.cluster_id = c.id
            LEFT JOIN person p ON c.person_id = p.id
            WHERE f.review_status = ?
            ORDER BY person_name COLLATE NOCASE
            """,
            [*params, ACTIVE],
        ).fetchall()
    return [row["person_name"] for row in rows]


class AvailableImagePersonsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        database = patch.object(schema, "DB_PATH", str(self.root / "library.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        app_cache.clear()
        self.addCleanup(app_cache.clear)
        schema.init_db(scan_sources=False)
        self.next_image = 0

    def add_photo(self, *folders):
        """Add a photo listed at one path per folder (none: an unlisted photo)."""
        self.next_image += 1
        image_id = self.next_image
        name = f"{image_id}.jpg"
        with closing(schema.get_conn()) as conn, conn:
            conn.execute(
                "INSERT INTO image(id, path, directory, filename) VALUES (?, ?, ?, ?)",
                (image_id, str(self.root / "original" / name), str(self.root / "original"), name),
            )
            for folder in folders:
                directory = self.root / folder
                conn.execute(
                    "INSERT INTO image_location(image_id, path, directory, filename) VALUES (?, ?, ?, ?)",
                    (image_id, str(directory / name), str(directory), name),
                )
        return image_id

    def sql(self, statement, parameters=()):
        with closing(schema.get_conn()) as conn, conn:
            conn.execute(statement, parameters)

    def add_face(self, image_id, cluster_id, status=ACTIVE):
        self.sql(
            "INSERT INTO face(image_id, cluster_id, review_status) VALUES (?, ?, ?)", (image_id, cluster_id, status)
        )

    def add_people(self, *names):
        for person_id, name in enumerate(names, start=1):
            self.sql("INSERT INTO person(id, name) VALUES (?, ?)", (person_id, name))
            self.sql("INSERT INTO cluster(id, person_id) VALUES (?, ?)", (person_id, person_id))
        self.sql("INSERT INTO cluster(id, person_id) VALUES (100, NULL)")

    def assert_matches_legacy(self, expected):
        app_cache.clear()
        self.assertEqual(_legacy_persons([]), expected)
        self.assertEqual(list_available_image_persons([]), expected)
        for folder in ("a", "b"):
            app_cache.clear()
            self.assertEqual(
                list_available_image_persons([str(self.root / folder)]),
                _legacy_persons([str(self.root / folder)]),
            )

    def test_named_unnamed_and_archived_faces(self):
        # Anna: two photos, one listed in two folders.
        # bob: sorts case-insensitively between Anna and Carl.
        # Carl: only archived faces. Dora: no faces. Eve: only on an unlisted photo.
        self.add_people("Anna", "bob", "Carl", "Dora", "Eve", "Zoe")
        shared = self.add_photo("a", "b")
        self.add_face(shared, 1)
        self.add_face(shared, 100)
        self.add_face(self.add_photo("a"), 1)
        self.add_face(self.add_photo("b"), 2)
        archived = self.add_photo("a")
        self.add_face(archived, 3, NOT_FACE)
        self.add_face(archived, 3, UNKNOWN)
        self.add_face(self.add_photo(), 5)
        self.add_face(self.add_photo("b"), 6, UNKNOWN)
        self.assert_matches_legacy(["Anna", "bob", UNKNOWN_PERSON_LABEL])

    def test_unknown_label_needs_an_active_listed_face_without_person(self):
        self.add_people("Anna")
        self.add_face(self.add_photo("a"), 1)
        self.add_face(self.add_photo("a"), 100, NOT_FACE)
        self.add_face(self.add_photo("b"), None, UNKNOWN)
        self.add_face(self.add_photo(), None)
        self.add_face(self.add_photo(), 100)
        self.assert_matches_legacy(["Anna"])

    def test_faces_outside_any_cluster_count_as_unknown(self):
        self.add_people("Anna")
        self.add_face(self.add_photo("b"), None)
        self.assert_matches_legacy([UNKNOWN_PERSON_LABEL])

    def test_person_named_like_the_unknown_label_is_listed_once(self):
        self.add_people(UNKNOWN_PERSON_LABEL, "Anna")
        self.add_face(self.add_photo("a"), 1)
        self.add_face(self.add_photo("a"), 2)
        self.add_face(self.add_photo("b"), 100)
        self.assert_matches_legacy(["Anna", UNKNOWN_PERSON_LABEL])

    def test_empty_library(self):
        self.add_people("Anna")
        self.add_photo("a")
        self.assert_matches_legacy([])


if __name__ == "__main__":
    unittest.main()
