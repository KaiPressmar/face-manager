import tempfile
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from pydantic import ValidationError

from backend import app as app
from backend.api import map as map_api
from backend.api.photo_selection import _GeoSelectionBody
from backend.db import schema
from backend.services import image_listing
from backend.services import storage
from backend.services.storage import app_cache
from backend.tests.router_endpoints import image_endpoints


class GeoPhotoSelectionTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "photos"
        db = Path(temp.name) / "selection.sqlite"
        database = patch.object(schema, "DB_PATH", str(db))
        database.start()
        self.addCleanup(database.stop)
        app_cache.clear()
        self.addCleanup(app_cache.clear)
        schema.init_db()
        self.request = SimpleNamespace(headers={})
        with closing(schema.get_conn()) as conn, conn:
            conn.executemany("INSERT INTO person(id, name) VALUES (?, ?)", [(1, "Anna"), (2, "Ben")])
            conn.executemany("INSERT INTO cluster(id, person_id) VALUES (?, ?)", [(1, 1), (2, 2)])
            for image_id, longitude, captured, cluster, review_status in [
                (1, 179, "2026-05-04T23:59:59", 1, "active"),
                (2, -179, "2026-05-04T23:59:59", 2, "active"),
                (3, 170, "2026-05-04T10:00:00", 1, "active"),
                (4, 179, "2026-05-05T01:00:00", 1, "active"),
                (5, None, "2026-05-04T10:00:00", 2, "active"),
                (6, 179, None, 1, "active"),
                (7, 179, "2026-05-04T12:00:00", None, "not_face"),
            ]:
                folder = self.folder / ("west" if image_id == 2 else "east")
                filename = f"photo-{image_id}.jpg"
                path = folder / filename
                conn.execute(
                    """INSERT INTO image(id, path, directory, filename, latitude, longitude, captured_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        image_id,
                        str(path),
                        str(folder),
                        filename,
                        10 if longitude is not None else None,
                        longitude,
                        captured,
                    ),
                )
                conn.execute(
                    "INSERT INTO image_location(image_id, path, directory, filename) VALUES (?, ?, ?, ?)",
                    (image_id, str(path), str(folder), filename),
                )
                conn.execute(
                    """INSERT INTO face(image_id, cluster_id, review_status, bbox_x, bbox_y, bbox_w, bbox_h)
                    VALUES (?, ?, ?, 0, 0, 1, 1)""",
                    (image_id, cluster, review_status),
                )

    def list_images(self, **kwargs):
        filters = dict(folders=[], persons=[], face_statuses=[], limit=40, offset=0, all_photos=True)
        filters.update(kwargs)
        return image_endpoints()["get_images"](self.request, **filters)

    def test_date_line_bounds_and_inclusive_dates_intersect_existing_filters(self):
        geo = dict(west=178, east=-178, south=9, north=11, from_date=date(2026, 5, 4), to_date=date(2026, 5, 4))
        self.assertEqual({item["id"] for item in self.list_images(**geo)["items"]}, {1, 2, 7})
        self.assertEqual(self.list_images(**geo, persons=["Anna"], folders=[str(self.folder / "west")])["total"], 0)
        self.assertEqual([item["id"] for item in self.list_images(**geo, persons=["Ben"])["items"]], [2])
        archived = self.list_images(**geo, face_statuses=["not_face"])["items"]
        self.assertEqual([item["id"] for item in archived], [7])
        self.assertEqual(archived[0]["faces"][0]["review_status"], "not_face")

    def test_date_only_keeps_dated_photos_without_gps(self):
        page = self.list_images(from_date=date(2026, 5, 4), to_date=date(2026, 5, 4))
        self.assertEqual({item["id"] for item in page["items"]}, {1, 2, 3, 5, 7})

    def test_literal_search_combines_filters_and_displays_matching_location(self):
        archive = self.folder / "Stadt Museum"
        alias = "Muse\u0301um Straße %_2026"
        album_id = "a" * 32
        with closing(schema.get_conn()) as conn, conn:
            conn.execute(
                "INSERT INTO album(id, name, created_at, updated_at) VALUES (?, 'Reise', '', '')",
                (album_id,),
            )
            conn.executemany(
                "INSERT INTO album_photo(album_id, image_id, position) VALUES (?, ?, ?)",
                [(album_id, image_id, position) for position, image_id in enumerate((1, 2, 4))],
            )
            for image_id in (1, 2, 4):
                filename = f"{alias} ({image_id}).jpg"
                conn.execute(
                    """INSERT INTO image_location(image_id, path, directory, filename, created_at)
                    VALUES (?, ?, ?, ?, '2026-01-01')""",
                    (image_id, str(archive / filename), str(archive), filename),
                )

        query = "  MUSÉUM STRASSE %_2026  "
        first = self.list_images(search=query, offset=0, limit=1)
        second = self.list_images(search=query, offset=1, limit=1)
        self.assertEqual(first["total"], 3)
        self.assertEqual(second["total"], 3)
        self.assertEqual([first["items"][0]["id"], second["items"][0]["id"]], [1, 2])
        self.assertEqual(first["items"][0]["filename"], f"{alias} (1).jpg")
        self.assertEqual(first["items"][0]["location_count"], 2)
        overshot = self.list_images(search=query, offset=3, limit=1)
        self.assertEqual((overshot["items"], overshot["total"], overshot["has_more"]), ([], 3, False))
        self.assertEqual(self.list_images(search="%x2026")["total"], 0)
        self.assertEqual(self.list_images(search="%_2026", folders=[str(self.folder / "east")])["total"], 0)
        self.assertEqual(self.list_images(search="stadt museum")["total"], 3)

        scoped = dict(
            folders=[str(archive)],
            persons=["Anna"],
            search=query,
            album_id=album_id,
            from_date=date(2026, 5, 4),
            to_date=date(2026, 5, 4),
        )
        self.assertEqual([item["id"] for item in self.list_images(**scoped)["items"]], [1])
        explicit_selection = _GeoSelectionBody(image_ids=[1, 4])
        page = image_endpoints()["search_selected_images"](
            self.request,
            explicit_selection,
            folders=[],
            persons=[],
            face_statuses=[],
            all_photos=True,
            search="(4).jpg",
        )
        self.assertEqual([item["id"] for item in page["items"]], [4])

    def test_materialized_photo_search_preserves_legacy_row_shape_and_count(self):
        selection = _GeoSelectionBody(image_ids=[1, 2, 4, 7]).to_selection()
        opts = dict(all_photos=True, search="PHOTO-", selection=selection, sort_by="folder", sort_direction="desc")
        for statuses, expected in (([], 4), (["not_face"], 1)):
            for offset in (0, 2, 4, 10):
                with self.subTest(face_statuses=statuses, offset=offset):
                    page = dict(**opts, limit=2, offset=offset, face_statuses=statuses)
                    rows, total = image_listing.list_images_page(**page)
                    with patch("backend.services.storage.sqlite3.sqlite_version_info", (3, 34, 0)):
                        legacy_rows, legacy_total = image_listing.list_images_page(**page)
                    self.assertEqual(total, legacy_total)
                    self.assertEqual(total, expected)
                    self.assertEqual(rows, legacy_rows)
                    self.assertTrue(all(isinstance(row, storage.sqlite3.Row) for row in rows))
                    self.assertTrue(all("total" not in row.keys() for row in rows))

    def test_photo_search_accepts_windows_display_paths_for_stored_wsl_locations(self):
        folder = "/mnt/e/Fotoarchiv/Über den Dächern"
        filename = "IMG_002.JPG"
        with closing(schema.get_conn()) as conn, conn:
            conn.execute(
                "INSERT INTO image_location(image_id, path, directory, filename) VALUES (2, ?, ?, ?)",
                (f"{folder}/{filename}", folder, filename),
            )
        with patch("backend.services.desktop.is_windows_host", return_value=False):
            for search in (r"E:\Fotoarchiv\Über den Dächern\IMG_002.JPG", "/MNT/E/FOTOARCHIV"):
                with self.subTest(search=search):
                    page = self.list_images(search=search)
                    self.assertEqual([item["filename"] for item in page["items"]], [filename])

    def test_exact_sets_use_one_id_bind_and_keep_map_cursor(self):
        selection = _GeoSelectionBody(image_ids=[*range(10, 2510), 1, 2, 4, 5, 4])
        page = image_endpoints()["search_selected_images"](
            self.request, selection, folders=[], persons=[], face_statuses=[], all_photos=True
        )
        self.assertEqual({item["id"] for item in page["items"]}, {1, 2, 4, 5})
        first = map_api.get_selected_map_images(selection, limit=2)
        second = map_api.get_selected_map_images(selection, limit=2, **first["next_cursor"])
        self.assertEqual([item["id"] for item in first["items"]], [4, 2])
        self.assertEqual([item["id"] for item in second["items"]], [1, 5])
        self.assertEqual(first["total"], 4)
        self.assertEqual(first["total"], second["total"])

        empty = _GeoSelectionBody(image_ids=[])
        self.assertEqual(
            image_endpoints()["search_selected_images"](
                self.request,
                empty,
                folders=[],
                persons=[],
                face_statuses=[],
                all_photos=True,
            )["total"],
            0,
        )

    def test_map_previews_use_only_selected_photos_in_each_cell(self):
        viewport = dict(west=160, east=-160, south=0, north=20, grid_columns=4, grid_rows=2)
        selection = _GeoSelectionBody(image_ids=[1, 2, 4, 6], from_date=date(2026, 5, 4))
        points = map_api.get_selected_map_points(selection, **viewport)["points"]
        self.assertEqual(
            [(point["x"], point["count"], point["preview_id"]) for point in points],
            [(1, 2, 4), (2, 1, 2)],
        )

    def test_scoped_map_points_preserve_viewport_grid_and_album_totals(self):
        album_id = "b" * 32
        with closing(schema.get_conn()) as conn, conn:
            conn.execute(
                "INSERT INTO album(id, name, created_at, updated_at) VALUES (?, 'Inselreise', '', '')",
                (album_id,),
            )
            conn.executemany(
                "INSERT INTO album_photo(album_id, image_id, position) VALUES (?, ?, ?)",
                [(album_id, image_id, image_id - 1) for image_id in range(1, 7)],
            )
        filters = dict(
            bounds={"west": 178, "east": -178, "south": 9, "north": 11},
            from_date=date(2026, 5, 4),
            to_date=date(2026, 5, 4),
            album_id=album_id,
        )
        viewport = dict(west=160, east=-160, south=0, north=20, grid_columns=4, grid_rows=2)

        scoped = map_api.get_selected_map_points(_GeoSelectionBody(**filters), **viewport)
        self.assertEqual(scoped["total"], 2)
        self.assertEqual(scoped["library_total"], 6)
        self.assertEqual(scoped["located_total"], 5)
        self.assertEqual(
            [(point["x"], point["y"], point["longitude"]) for point in scoped["points"]],
            [(1, 1, 179.0), (2, 1, -179.0)],
        )

        exact = map_api.get_selected_map_points(_GeoSelectionBody(image_ids=[2, 5, 7, 2], **filters), **viewport)
        self.assertEqual(exact["total"], 1)
        self.assertEqual(exact["points"], [scoped["points"][1]])
        self.assertEqual(
            map_api.get_selected_map_points(_GeoSelectionBody(image_ids=[], **filters), **viewport)["total"], 0
        )

    def test_invalid_bounds_dates_and_exact_ids_fail_closed(self):
        for kwargs in (
            dict(west=-180, east=180),
            dict(west=-180, east=180, south=11, north=9),
            dict(from_date=date(2026, 5, 5), to_date=date(2026, 5, 4)),
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(HTTPException) as raised:
                self.list_images(**kwargs)
            self.assertEqual(raised.exception.status_code, 422)
        for value in (0, -1, True, "1", 2**63):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                _GeoSelectionBody(image_ids=[value])
