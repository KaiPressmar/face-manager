import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image, TiffImagePlugin
from fastapi import HTTPException

from backend.db import schema
from backend.services import geo


class GeoMetadataTest(unittest.TestCase):
    def test_real_jpeg_round_trip_reads_nested_ifds(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "gps.jpg"
            rational = TiffImagePlugin.IFDRational
            exif = Image.Exif()
            exif[34853] = {1: "N", 2: tuple(map(rational, (52, 31, 12))),
                           3: "E", 4: tuple(map(rational, (13, 24, 18)))}
            exif[34665] = {36867: "2025:08:09 23:59:59"}
            Image.new("RGB", (8, 8)).save(path, exif=exif)
            latitude, longitude, captured = geo.extract_image_metadata(path)
            self.assertAlmostEqual(latitude, 52.52)
            self.assertAlmostEqual(longitude, 13.405)
            self.assertEqual(captured, "2025-08-09T23:59:59")

    def test_broken_exif_decoder_does_not_fail_image_import(self):
        with patch.object(geo.Image, "open", side_effect=SyntaxError("broken metadata")):
            self.assertEqual(geo.extract_image_metadata("corrupt.jpg"), (None, None, None))

    def test_missing_and_unreadable_files_have_no_metadata(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "broken.jpg"
            self.assertEqual(geo.extract_image_metadata(path), (None, None, None))
            path.write_bytes(b"not a JPEG")
            with self.assertNoLogs("face_manager.geo", level="DEBUG"):
                metadata = geo.extract_image_metadata(path, include_timing=True)
            self.assertEqual(metadata, (None, None, None, None, "missing"))

    def test_large_library_map_payload_is_bounded_without_losing_photos(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(schema, "DB_PATH", str(Path(folder) / "large.sqlite")):
                schema.init_db()
                conn = schema.get_conn()
                conn.executemany(
                    "INSERT INTO image(path,directory,filename,latitude,longitude,metadata_scanned_at) "
                    "VALUES (?, '', ?, ?, ?, 'done')",
                    [(str(i), str(i), -89 + (i % 100) * 1.78,
                      -179 + (i // 100) * 3.58) for i in range(10000)],
                )
                conn.commit()
                conn.close()
                result = geo.list_map_points(-180, 180, -90, 90)
                self.assertEqual((result["grid_columns"], result["grid_rows"]), (32, 32))
                self.assertEqual(result["total"], 10000)
                self.assertEqual(sum(point["count"] for point in result["points"]), 10000)
                self.assertLessEqual(len(result["points"]), 1024)
                self.assertEqual(len(geo.list_map_images(-180, 180, -90, 90)["items"]), 40)

    def test_maximum_date_and_stable_pagination(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(schema, "DB_PATH", str(Path(folder) / "test.sqlite")):
                schema.init_db()
                conn = schema.get_conn()
                conn.executemany(
                    "INSERT INTO image(path,directory,filename,latitude,longitude,captured_at) "
                    "VALUES (?, '', ?, 0, 0, ?)",
                    [(str(i), str(i), "2024-02-29T23:59:59") for i in range(45)] +
                    [("undated", "undated", None)],
                )
                conn.commit()
                conn.close()
                first = geo.list_map_images(-180, 180, -90, 90, None, date.max, 20, 0)
                second = geo.list_map_images(-180, 180, -90, 90, None, date.max, 20, 20)
                self.assertEqual(first["total"], 45)
                self.assertEqual(len(first["items"]), 20)
                self.assertFalse({i["id"] for i in first["items"]} &
                                 {i["id"] for i in second["items"]})
                self.assertEqual(geo.list_map_images(-180, 180, -90, 90)["total"], 46)

    def test_cursor_pages_survive_inserts_and_deletes_above_the_anchor(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(schema, "DB_PATH", str(Path(folder) / "cursor.sqlite")):
                schema.init_db()
                conn = schema.get_conn()
                insert = (
                    "INSERT INTO image(id, path, directory, filename, latitude, longitude, captured_at) "
                    "VALUES (?, ?, '', 'photo.jpg', ?, 0, ?)"
                )
                conn.executemany(insert, [
                    (1, "1.jpg", 0, None),
                    (2, "2.jpg", 0, None),
                    (3, "3.jpg", 0, None),
                    (4, "4.jpg", 0, "2024-01-01T00:00:00"),
                    (5, "5.jpg", 0, "2024-01-02T00:00:00"),
                    (6, "6.jpg", 0, "2024-01-02T00:00:00"),
                    (7, "7.jpg", 0, "2024-01-03T00:00:00"),
                    (8, "outside.jpg", 80, "2024-01-03T00:00:00"),
                ])
                conn.commit()

                bounds = (-10, 10, -10, 10)
                first = geo.list_map_images(*bounds, limit=2)
                self.assertEqual([item["id"] for item in first["items"]], [7, 6])
                self.assertEqual(first["next_cursor"], {
                    "before_id": 6, "before_captured_at": "2024-01-02T00:00:00",
                })
                conn.execute("DELETE FROM image WHERE id IN (6, 7)")
                conn.executemany(insert, [
                    (9, "9.jpg", 0, "2024-02-01T00:00:00"),
                    (10, "10.jpg", 0, "2024-02-02T00:00:00"),
                ])
                conn.commit()
                conn.close()

                second = geo.list_map_images(*bounds, limit=2, **first["next_cursor"])
                third = geo.list_map_images(*bounds, limit=2, **second["next_cursor"])
                self.assertEqual(third["next_cursor"], {"before_id": 2, "before_captured_at": None})
                last = geo.list_map_images(*bounds, limit=2, **third["next_cursor"])
                for page, expected in ((second, [5, 4]), (third, [3, 2]), (last, [1])):
                    self.assertEqual([item["id"] for item in page["items"]], expected)
                    self.assertEqual(page["total"], 7)
                self.assertIsNone(last["next_cursor"])


    def test_reads_nested_exif_gps_and_capture_date(self):
        class Exif(dict):
            def get_ifd(self, tag):
                if tag == 34853:
                    return {1: "S", 2: (12, 30, 0), 3: "E", 4: (179, 45, 0)}
                return {36867: "2021:03:04 05:06:07"}

        class Photo:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                pass

            def getexif(self):
                return Exif({34853: 1, 34665: 1})

        with patch.object(geo.Image, "open", return_value=Photo()):
            self.assertEqual(
                geo.extract_image_metadata("photo.jpg"),
                (-12.5, 179.75, "2021-03-04T05:06:07"),
            )

    def test_rejects_invalid_gps_without_losing_valid_date(self):
        class Exif(dict):
            def get_ifd(self, tag):
                if tag == 34853:
                    return {1: "N", 2: (10, 60, 0), 3: "E", 4: (4, 0, 0)}
                return {36867: "2020:01:02 03:04:05"}

        class Photo:
            def __enter__(self): return self
            def __exit__(self, *_): pass
            def getexif(self): return Exif({34853: 1, 34665: 1})

        with patch.object(geo.Image, "open", return_value=Photo()):
            self.assertEqual(geo.extract_image_metadata("photo.jpg"),
                             (None, None, "2020-01-02T03:04:05"))

    def test_queries_filter_dates_antimeridian_and_exact_cluster_bounds(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "geo.sqlite"
            with patch.object(schema, "DB_PATH", str(db_path)):
                schema.init_db()
                conn = schema.get_conn()
                rows = [
                    ("west.jpg", 10, 179.5, "2024-01-01T23:59:59"),
                    ("east.jpg", 10, -179.5, "2024-01-02T00:00:00"),
                    ("old.jpg", 10, 40, "2023-12-31T00:00:00"),
                    ("undated.jpg", 10, 41, None),
                ]
                conn.executemany(
                    """INSERT INTO image(path,directory,filename,latitude,longitude,
                       captured_at,metadata_scanned_at) VALUES (?, '', ?, ?, ?, ?, 'done')""",
                    ((name, name, lat, lon, captured) for name, lat, lon, captured in rows),
                )
                conn.commit()
                conn.close()

                result = geo.list_map_points(170, -170, 0, 20,
                                             date(2024, 1, 1), date(2024, 1, 2))
                self.assertEqual(result["total"], 2)
                self.assertEqual(result["library_total"], 4)
                self.assertEqual(result["located_total"], 4)
                self.assertEqual(result["pending_total"], 0)
                self.assertLessEqual(len(result["points"]), 1024)
                for point in result["points"]:
                    page = geo.list_map_images(point["west"], point["east"],
                                               point["south"], point["north"],
                                               date(2024, 1, 1), date(2024, 1, 2))
                    self.assertEqual(page["total"], point["count"])
                page = geo.list_map_images(-180, 180, -90, 90,
                                           date(2024, 1, 2), date(2024, 1, 2), 1, 0)
                self.assertEqual(page["total"], 1)
                self.assertEqual(page["items"][0]["filename"], "east.jpg")

    def test_backfill_indexes_existing_rows_and_retries_missing_files(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "geo.sqlite"
            photo = Path(temp_dir) / "photo.jpg"
            with patch.object(schema, "DB_PATH", str(db_path)):
                schema.init_db()
                conn = schema.get_conn()
                conn.execute(
                    "INSERT INTO image(path,directory,filename) VALUES (?, ?, ?)",
                    (str(photo), temp_dir, "photo.jpg"),
                )
                conn.commit()
                conn.close()
                worker = geo.GeoBackfill()
                worker.start()
                worker._thread.join(timeout=3)
                worker.stop()
                conn = schema.get_conn()
                self.assertEqual(conn.execute(
                    "SELECT metadata_scanned_at FROM image"
                ).fetchone()[0], "missing")
                conn.close()

                Image.new("RGB", (2, 2)).save(photo)
                with patch.object(geo, "extract_image_metadata",
                                  return_value=(1.5, 2.5, "2024-01-01T12:00:00")):
                    worker.start()
                    worker._thread.join(timeout=3)
                    worker.stop()
                conn = schema.get_conn()
                row = conn.execute(
                    "SELECT latitude, longitude, captured_at, metadata_scanned_at FROM image"
                ).fetchone()
                conn.close()
                self.assertEqual((row["latitude"], row["longitude"], row["captured_at"]),
                                 (1.5, 2.5, "2024-01-01T12:00:00"))
                self.assertNotEqual(row["metadata_scanned_at"], "missing")

    def test_backfill_retries_a_busy_metadata_write(self):
        with tempfile.TemporaryDirectory() as folder:
            photo = Path(folder) / "photo.jpg"
            photo.touch()
            with patch.object(schema, "DB_PATH", str(Path(folder) / "busy.sqlite")):
                schema.init_db()
                conn = schema.get_conn()
                conn.execute(
                    "INSERT INTO image(path, directory, filename) VALUES (?, ?, ?)",
                    (str(photo), folder, photo.name),
                )
                conn.commit()
                conn.close()

                write_attempts = 0

                def connect():
                    connection = schema.get_conn()
                    wrapped = Mock(wraps=connection)

                    def execute(sql, *parameters):
                        nonlocal write_attempts
                        if "SET latitude" in sql:
                            write_attempts += 1
                            if write_attempts == 1:
                                raise sqlite3.OperationalError("database is locked")
                        return connection.execute(sql, *parameters)

                    wrapped.execute.side_effect = execute
                    return wrapped

                worker = geo.GeoBackfill()
                with patch.object(geo, "get_conn", side_effect=connect), patch.object(
                    geo, "extract_image_metadata", return_value=(1.5, 2.5, None)
                ):
                    worker._run()

                conn = schema.get_conn()
                row = conn.execute("SELECT latitude, longitude FROM image").fetchone()
                conn.close()
                self.assertEqual(write_attempts, 2)
                self.assertEqual(tuple(row), (1.5, 2.5))

    def test_wrapped_marker_bounds_keep_exact_stored_longitudes(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(schema, "DB_PATH", str(Path(folder) / "wrapped.sqlite")):
                schema.init_db()
                conn = schema.get_conn()
                conn.executemany(
                    "INSERT INTO image(path,directory,filename,latitude,longitude) "
                    "VALUES (?, '', ?, 0, ?)",
                    [
                        ("positive.jpg", "positive.jpg", 180),
                        ("negative.jpg", "negative.jpg", -180),
                        ("fraction.jpg", "fraction.jpg", -1.1),
                    ],
                )
                conn.commit()
                conn.close()

                points = geo.list_map_points(170, 0, -10, 10)["points"]
                self.assertEqual(
                    [(point["west"], point["east"]) for point in points],
                    [(180, -180), (-1.1, -1.1)],
                )
                for point in points:
                    page = geo.list_map_images(
                        point["west"], point["east"], point["south"], point["north"]
                    )
                    self.assertEqual(page["total"], point["count"])

    def test_non_square_grid_resolves_narrow_wrapped_viewport_edges(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(schema, "DB_PATH", str(Path(folder) / "grid.sqlite")):
                schema.init_db()
                west, east, south, north = 179.99999995, -179.99999995, 10, 10.00000002
                bounds = (west, east, south, north)
                locations = [(west, south), (180, south), (-180, south), (east, north)]
                conn = schema.get_conn()
                conn.executemany(
                    "INSERT INTO image(path, directory, filename, longitude, latitude) "
                    "VALUES (?, '', 'photo.jpg', ?, ?)",
                    [(str(index), *location) for index, location in enumerate(locations)],
                )
                conn.commit()
                conn.close()

                result = geo.list_map_points(*bounds, grid_columns=3, grid_rows=2)
                self.assertEqual((result["grid_columns"], result["grid_rows"]), (3, 2))
                self.assertEqual(
                    [(point["x"], point["y"], point["count"]) for point in result["points"]],
                    [(0, 0, 1), (1, 0, 2), (2, 1, 1)],
                )
                self.assertEqual(result["total"], 4)
                for point in result["points"]:
                    page = geo.list_map_images(
                        point["west"], point["east"], point["south"], point["north"]
                    )
                    self.assertEqual(page["total"], point["count"])

                merged = geo.list_map_points(*bounds, grid_columns=1, grid_rows=1)["points"]
                self.assertEqual([(point["x"], point["y"], point["count"]) for point in merged],
                                 [(0, 0, 4)])

    def test_legacy_schema_adds_metadata_columns(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "old.sqlite"
            conn = sqlite3.connect(db_path)
            conn.execute("""CREATE TABLE image (id INTEGER PRIMARY KEY, path TEXT UNIQUE,
                         directory TEXT, filename TEXT, content_hash TEXT, processed_at TEXT)""")
            conn.execute(
                "INSERT INTO image VALUES (1, '/nas/legacy.jpg', '/nas', 'legacy.jpg', NULL, 'done')",
            )
            conn.commit()
            conn.close()
            with (
                patch.object(schema, "DB_PATH", str(db_path)),
                patch.object(schema, "calculate_file_hash", side_effect=AssertionError("source was hashed")),
                patch.object(schema, "get_file_created_at", side_effect=AssertionError("source was probed")),
            ):
                schema.init_db(scan_sources=False)
                schema.init_db(scan_sources=False)
                conn = schema.get_conn()
                columns = {row["name"] for row in conn.execute("PRAGMA table_info(image)")}
                location_columns = {row["name"] for row in conn.execute("PRAGMA table_info(image_location)")}
                self.assertEqual(
                    tuple(conn.execute("SELECT id, content_hash, raw_width FROM image").fetchone()),
                    (1, None, None),
                )
                conn.close()
            self.assertTrue({"latitude", "longitude", "captured_at", "metadata_scanned_at"} <= columns)
            self.assertTrue({"raw_width", "raw_height", "exif_orientation"} <= columns)
            self.assertTrue({"file_device", "file_inode", "file_changed_at_ns"} <= location_columns)


class GeoApiTest(unittest.IsolatedAsyncioTestCase):
    def test_cursor_rejects_conflicting_parameters(self):
        from backend.api import map as map_api

        for params in (
            dict(before_id=None, before_captured_at="2024-01-01T00:00:00", offset=0),
            dict(before_id=2, before_captured_at=None, offset=1),
        ):
            with self.subTest(params=params), self.assertRaises(HTTPException) as raised:
                map_api.get_map_images(-180, 180, -90, 90, limit=2, **params)
            self.assertEqual(raised.exception.status_code, 422)

    @patch("backend.app.get_cached_image_thumbnail")
    @patch("backend.app.get_image_preview_source", return_value={"image_id": 7, "content_hash": "registered"})
    async def test_thumbnail_endpoint_returns_jpeg(self, _source, cached):
        from backend import app
        with tempfile.TemporaryDirectory() as folder:
            thumbnail = Path(folder) / "thumbnails/images/0000/7-00000000000000000001.jpg"
            thumbnail.parent.mkdir(parents=True)
            with Image.new("RGB", (4, 4), "red") as preview:
                preview.save(thumbnail)
            cached.return_value = thumbnail
            response = await app.get_image_thumbnail(7, Mock(headers={}))
            self.assertEqual(response.media_type, "image/jpeg")
            self.assertEqual(response.headers["cache-control"], "private, no-cache")
            cached.assert_called_once_with(7, "registered")
            validated = await app.get_image_thumbnail(7, Mock(headers={"if-none-match": response.headers["etag"]}))
            self.assertEqual(validated.status_code, 304)

    @patch("backend.app.get_image_preview_source", return_value=None)
    async def test_thumbnail_endpoint_reports_missing_image(self, _source):
        from backend import app
        with self.assertRaises(HTTPException) as raised:
            await app.get_image_thumbnail(7, Mock(headers={}))
        self.assertEqual(raised.exception.status_code, 404)

    @patch("backend.app.get_image_preview_source", return_value={"image_id": 7, "content_hash": "registered"})
    async def test_evicted_preview_is_recreated_before_sending_headers(self, _source):
        from backend import app
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "thumbnails/images/0000"
            root.mkdir(parents=True)
            evicted = root / "7-00000000000000000001.jpg"
            recreated = root / "7-00000000000000000002.jpg"
            with Image.new("RGB", (4, 4), "red") as preview:
                preview.save(recreated)
            with (
                patch.object(app, "get_cached_image_thumbnail", side_effect=[evicted, None]),
                patch.object(app, "_load_registered_preview", return_value=(Mock(), (1, 200, 150))) as load,
                patch.object(app, "write_image_thumbnail", return_value=recreated) as render,
                patch.object(app, "_remember_image_geometry"),
            ):
                response = await app.get_image_thumbnail(7, Mock(headers={}))
            self.assertEqual(response.body, recreated.read_bytes())
            load.assert_called_once()
            render.assert_called_once()


if __name__ == "__main__":
    unittest.main()
