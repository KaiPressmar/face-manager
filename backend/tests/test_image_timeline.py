"""The photo timeline must describe exactly the order and offsets of ``list_images_page``."""

import tempfile
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from backend.db import schema
from backend.services import image_listing, image_timeline
from backend.services.geo_query import GeoPhotoSelection
from backend.services.storage import app_cache
from backend.tests.router_endpoints import image_endpoints

# (file date of the preferred location, folder, person cluster)
PHOTOS = [
    ("2024-03-31T23:30:00+00:00", "east", 1),
    ("2024-03-01T00:00:00+00:00", "east", 2),
    ("2024-04-15T12:00:00+00:00", "west", 1),
    ("2023-12-24T08:00:00+00:00", "east", 1),
    ("2023-12-25T09:00:00+00:00", "west", 2),
    ("2023-12-26T10:00:00+00:00", "east", 1),
    ("2021-07-04T10:00:00+00:00", "west", 1),
    (None, "east", 2),
    (None, "west", 1),
    ("2024-03-15T18:00:00+00:00", "east", 1),
]


class ImageTimelineTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "photos"
        database = patch.object(schema, "DB_PATH", str(Path(temp.name) / "timeline.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        app_cache.clear()
        self.addCleanup(app_cache.clear)
        schema.init_db()
        self.request = SimpleNamespace(headers={})
        with closing(schema.get_conn()) as conn, conn:
            conn.executemany("INSERT INTO person(id, name) VALUES (?, ?)", [(1, "Anna"), (2, "Ben")])
            conn.executemany("INSERT INTO cluster(id, person_id) VALUES (?, ?)", [(1, 1), (2, 2)])
            for number, (created, folder_name, cluster) in enumerate(PHOTOS, start=1):
                self._add_photo(conn, number, created, folder_name, cluster)
            # A second, later-sorting path must not change the preferred location's month.
            conn.execute(
                "INSERT INTO image_location(image_id, path, directory, filename, created_at) VALUES (?, ?, ?, ?, ?)",
                (
                    1,
                    str(self.folder / "zz" / "copy.jpg"),
                    str(self.folder / "zz"),
                    "copy.jpg",
                    "2010-01-01T00:00:00+00:00",
                ),
            )

    def _add_photo(self, conn, number, created, folder_name, cluster):
        directory = self.folder / folder_name
        filename = f"photo-{number:02d}.jpg"
        path = directory / filename
        conn.execute(
            "INSERT INTO image(id, path, directory, filename, captured_at) VALUES (?, ?, ?, ?, ?)",
            (number, str(path), str(directory), filename, "2000-01-01T00:00:00"),
        )
        conn.execute(
            "INSERT INTO image_location(image_id, path, directory, filename, created_at) VALUES (?, ?, ?, ?, ?)",
            (number, str(path), str(directory), filename, created),
        )
        conn.execute(
            "INSERT INTO face(image_id, cluster_id, review_status, bbox_x, bbox_y, bbox_w, bbox_h) "
            "VALUES (?, ?, 'active', 0, 0, 1, 1)",
            (number, cluster),
        )

    def timeline(self, **kwargs):
        return image_timeline.list_timeline_buckets(all_photos=True, **kwargs)

    def page(self, offset, limit=1, **kwargs):
        rows, total = image_listing.list_images_page(all_photos=True, limit=limit, offset=offset, **kwargs)
        return rows, total

    def assert_buckets_match_list(self, timeline, **filters):
        direction = timeline["sort_direction"]
        rows, total = self.page(0, limit=200, sort_direction=direction, **filters)
        self.assertEqual(timeline["total"], total)
        self.assertEqual(sum(bucket["count"] for bucket in timeline["buckets"]), total)
        months = [row["created_at"][:7] if row["created_at"] else None for row in rows]
        offset = 0
        for bucket in timeline["buckets"]:
            self.assertEqual(bucket["offset"], offset)
            expected = months[offset : offset + bucket["count"]]
            self.assertEqual(expected, [bucket["month"]] * bucket["count"], bucket)
            # Fetching the list at the bucket's offset starts with that month.
            first, _ = self.page(bucket["offset"], limit=1, sort_direction=direction, **filters)
            first_month = first[0]["created_at"][:7] if first[0]["created_at"] else None
            self.assertEqual(first_month, bucket["month"])
            offset += bucket["count"]
        self.assertEqual(offset, total)
        return months

    def test_descending_buckets_follow_list_order_with_undated_last(self):
        timeline = self.timeline(sort_direction="desc")
        self.assertEqual(
            [(bucket["month"], bucket["count"], bucket["offset"]) for bucket in timeline["buckets"]],
            [("2024-04", 1, 0), ("2024-03", 3, 1), ("2023-12", 3, 4), ("2021-07", 1, 7), (None, 2, 8)],
        )
        self.assertEqual(timeline["total"], 10)
        self.assert_buckets_match_list(timeline)

    def test_ascending_buckets_mirror_the_list_and_keep_undated_last(self):
        timeline = self.timeline(sort_direction="asc")
        self.assertEqual(
            [(bucket["month"], bucket["offset"]) for bucket in timeline["buckets"]],
            [("2021-07", 0), ("2023-12", 1), ("2024-03", 4), ("2024-04", 7), (None, 8)],
        )
        self.assert_buckets_match_list(timeline)

    def test_file_date_of_the_preferred_location_decides_not_captured_at_or_other_locations(self):
        timeline = self.timeline(sort_direction="desc")
        months = {bucket["month"] for bucket in timeline["buckets"]}
        self.assertNotIn("2000-01", months)
        self.assertNotIn("2010-01", months)

    def test_filters_match_the_list(self):
        cases = [
            dict(persons=["Anna"]),
            dict(persons=["Ben"]),
            dict(folders=[str(self.folder / "west")]),
            dict(search="photo-0"),
            dict(search="PHOTO-1"),
            dict(persons=["Anna"], folders=[str(self.folder / "east")]),
        ]
        for filters in cases:
            for direction in ("desc", "asc"):
                with self.subTest(filters=filters, direction=direction):
                    timeline = self.timeline(sort_direction=direction, **filters)
                    self.assert_buckets_match_list(timeline, **filters)
        self.assertEqual(self.timeline(persons=["Ben"])["total"], 3)

    def test_selection_filter_matches_the_list(self):
        selection = GeoPhotoSelection(from_date=date(2000, 1, 1), to_date=date(2000, 1, 1))
        for direction in ("desc", "asc"):
            timeline = self.timeline(sort_direction=direction, selection=selection)
            self.assertEqual(timeline["total"], 10)
            self.assert_buckets_match_list(timeline, selection=selection)
        empty = self.timeline(selection=GeoPhotoSelection(from_date=date(2001, 1, 1)))
        self.assertEqual((empty["total"], empty["buckets"]), (0, []))

    def test_folder_sort_has_no_months(self):
        timeline = self.timeline(sort_by="folder")
        self.assertEqual((timeline["total"], timeline["buckets"], timeline["sort_by"]), (10, [], "folder"))

    def test_marker_changes_with_the_buckets(self):
        before = self.timeline()
        self.assertEqual(before["marker"], self.timeline()["marker"])
        with closing(schema.get_conn()) as conn, conn:
            self._add_photo(conn, 11, "2024-04-02T00:00:00+00:00", "east", 1)
        app_cache.clear()
        after = self.timeline()
        self.assertNotEqual(before["marker"], after["marker"])
        self.assertEqual(after["total"], before["total"] + 1)
        self.assertEqual(self.timeline(sort_direction="asc")["marker"] != after["marker"], True)

    def test_endpoint_takes_the_list_filters_and_reports_a_generation(self):
        endpoints = image_endpoints()
        payload = endpoints["get_images_timeline"](
            folders=[],
            persons=["Anna"],
            sort_by="date",
            sort_direction="desc",
            face_statuses=[],
            all_photos=True,
            west=None,
            east=None,
            south=None,
            north=None,
            from_date=None,
            to_date=None,
            album_id=None,
            favorites_only=False,
            import_job_id=None,
            search=None,
        )
        self.assertNotIn("marker", payload)
        self.assertTrue(payload["generation"])
        listing = endpoints["get_images"](
            self.request,
            folders=[],
            persons=["Anna"],
            face_statuses=[],
            limit=200,
            offset=0,
            all_photos=True,
        )
        self.assertEqual(payload["total"], listing["total"])
        for bucket in payload["buckets"]:
            first = endpoints["get_images"](
                self.request,
                folders=[],
                persons=["Anna"],
                face_statuses=[],
                limit=1,
                offset=bucket["offset"],
                all_photos=True,
            )["items"][0]
            self.assertEqual(listing["items"][bucket["offset"]]["id"], first["id"])
        dated = endpoints["get_images_timeline"](
            folders=[],
            persons=[],
            sort_by="date",
            sort_direction="asc",
            face_statuses=[],
            all_photos=True,
            west=None,
            east=None,
            south=None,
            north=None,
            from_date=date(2000, 1, 1),
            to_date=date(2000, 1, 1),
            album_id=None,
            favorites_only=False,
            import_job_id=None,
            search=None,
        )
        self.assertEqual(dated["total"], 10)


if __name__ == "__main__":
    unittest.main()
