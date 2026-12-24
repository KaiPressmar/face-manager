import tempfile
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from pydantic import ValidationError

from backend import app
from backend.api import albums as album_api, library, map as map_api
from backend.api.photo_selection import _GeoSelectionBody
from backend.db import schema
from backend.services import albums
from backend.tests.router_endpoints import image_endpoints


class AlbumsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        database = patch.object(schema, "DB_PATH", str(self.root / "library.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        schema.init_db(scan_sources=False)

    def _photos(self, rows):
        with closing(schema.get_conn()) as conn:
            for image_id, latitude, longitude, captured_at in rows:
                name = f"{image_id}.jpg"
                path = str(self.root / name)
                conn.execute(
                    """INSERT INTO image(id,path,directory,filename,latitude,longitude,
                                         captured_at,metadata_scanned_at,processed_at)
                       VALUES (?,?,?,?,?,?,?,'checked','imported')""",
                    (image_id, path, str(self.root), name, latitude, longitude, captured_at),
                )
                conn.execute(
                    "INSERT INTO image_location(image_id,path,directory,filename) VALUES (?,?,?,?)",
                    (image_id, path, str(self.root), name),
                )
            conn.commit()

    def test_album_write_busy_retains_changes_for_a_manual_retry(self):
        self._photos([(1, 0, 0, None)])
        request = album_api._AlbumCreateBody(name="Urlaub", image_ids=[1])

        def nonblocking_connection():
            conn = schema.get_conn()
            conn.execute("PRAGMA busy_timeout = 0")
            return conn

        with patch.object(app.event_hub, "publish") as event:
            with closing(schema.get_conn()) as writer, writer:
                writer.execute("BEGIN IMMEDIATE")
                with patch.object(albums, "get_conn", side_effect=nonblocking_connection):
                    with self.assertRaises(HTTPException) as busy:
                        album_api.create_album(request)
                self.assertEqual(busy.exception.status_code, 503)
                self.assertEqual(busy.exception.headers, {"Retry-After": "2"})
                self.assertIn("Versuche es gleich erneut", busy.exception.detail)
                event.assert_not_called()
                self.assertEqual(albums.list_albums(), [])
            album = album_api.create_album(request)
            event.assert_called_once()
        self.assertEqual(album["photo_count"], 1)
        self.assertEqual(albums.list_albums(), [album])

    def test_suggestion_album_can_be_retried_and_category_changed(self):
        self._photos([(1, 0, 0, None), (2, 0, 0, None)])
        original = album_api._AlbumCreateBody(
            name="Ausflug",
            kind="trip",
            suggestion_id="a" * 32,
            expected_library_id=album_api.get_library_epoch(),
            image_ids=[1],
        )
        created = album_api.create_album(original)
        self.assertEqual(created["kind"], "trip")
        self.assertEqual(created["suggestion_id"], original.suggestion_id)
        changed = album_api.update_album(created["id"], album_api._AlbumUpdateBody(name="Urlaub", kind="vacation"))
        retry = original.model_copy(update={"image_ids": [2]})
        self.assertEqual(album_api.create_album(retry), changed)
        with closing(schema.get_conn()) as conn:
            self.assertEqual([row[0] for row in conn.execute("SELECT image_id FROM album_photo")], [1])
        self.assertEqual(album_api.update_album(created["id"], album_api._AlbumUpdateBody(kind=None))["kind"], None)

    def test_map_album_snapshot_keeps_original_ids_and_rejects_replaced_library(self):
        self._photos([(1, 0, 0, None), (2, 20, 20, None)])
        selection = _GeoSelectionBody(bounds={"south": -1, "north": 1, "west": -1, "east": 1})
        snapshot = album_api.get_album_photo_selection(selection)
        self.assertEqual(snapshot["image_ids"], [1])
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("UPDATE image SET latitude = 20 WHERE id = 1")
            conn.execute("UPDATE image SET latitude = 0, longitude = 0 WHERE id = 2")
        self.assertEqual(album_api.get_album_photo_selection(selection)["image_ids"], [2])

        request = album_api._AlbumCreateBody(name="Fest", **snapshot)
        with patch.object(album_api, "get_library_epoch", return_value="replaced-library"):
            with self.assertRaises(HTTPException) as stale:
                album_api.create_album(request)
        self.assertEqual(stale.exception.status_code, 409)
        self.assertEqual(albums.list_albums(), [])
        album = album_api.create_album(request)
        self.assertEqual(album["photo_count"], 1)
        self.assertEqual(album["cover_image_id"], 1)

    def test_membership_and_cover_are_idempotent_and_album_deletion_keeps_photos(self):
        self._photos([(1, 0, 0, None), (2, 0, 0, None), (3, 0, 0, None)])
        with patch.object(app.event_hub, "publish") as event:
            album = album_api.create_album(album_api._AlbumCreateBody(name="  Urlaub  ", image_ids=[3, 1, 3]))
            event.assert_called_once()
            topic, payload = event.call_args.args
            self.assertEqual(topic, "clusters")
            self.assertEqual(
                {key: payload[key] for key in ("reason", "library_id")},
                {
                    "reason": "albums_changed",
                    "library_id": app.get_library_epoch(),
                },
            )
        album_id = album["id"]
        self.assertEqual((album["name"], album["photo_count"], album["cover_image_id"]), ("Urlaub", 2, 3))
        self.assertEqual(album_api.get_album(album_id), album)
        self.assertEqual(
            album_api.add_album_photos(album_id, album_api._AlbumPhotoSelectionBody(image_ids=[1, 3])), album
        )
        album = album_api.add_album_photos(album_id, album_api._AlbumPhotoSelectionBody(image_ids=[2, 1]))
        self.assertEqual(album["photo_count"], 3)
        album = album_api.update_album(album_id, album_api._AlbumUpdateBody(name="Sommer", cover_image_id=1))
        self.assertEqual((album["name"], album["cover_image_id"]), ("Sommer", 1))
        album = album_api.remove_album_photos(album_id, album_api._AlbumRemovePhotosBody(image_ids=[1, 1]))
        self.assertEqual((album["photo_count"], album["cover_image_id"]), (2, 3))
        self.assertEqual(album_api.delete_album(album_id), {"status": "deleted"})
        self.assertEqual(album_api.get_albums(), {"albums": []})
        with closing(schema.get_conn()) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM image").fetchone()[0], 3)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM album_photo").fetchone()[0], 0)

    def test_invalid_sources_and_stale_ids_are_atomic(self):
        self._photos([(1, 0, 0, None), (2, 0, 0, None)])
        with self.assertRaises(HTTPException) as stale:
            album_api.create_album(album_api._AlbumCreateBody(name="Alt", image_ids=[1, 99]))
        self.assertEqual(stale.exception.status_code, 409)
        self.assertEqual(album_api.get_albums()["albums"], [])
        album = album_api.create_album(album_api._AlbumCreateBody(name="Neu", image_ids=[1]))
        album_id = album["id"]
        with self.assertRaises(HTTPException) as no_member:
            album_api.update_album(album_id, album_api._AlbumUpdateBody(cover_image_id=2))
        self.assertEqual(no_member.exception.status_code, 422)
        with self.assertRaises(HTTPException) as empty_selection:
            album_api.add_album_photos(album_id, album_api._AlbumPhotoSelectionBody(selection={}))
        self.assertEqual(empty_selection.exception.status_code, 422)
        with self.assertRaises(HTTPException) as changing:
            with patch.object(library, "restoring", True):
                album_api.add_album_photos(album_id, album_api._AlbumPhotoSelectionBody(image_ids=[2]))
        self.assertEqual(changing.exception.status_code, 409)
        self.assertEqual(album_api.get_album(album_id), album)

    def test_date_area_and_album_scopes_share_sql_without_a_page_limit(self):
        day = date(2024, 1, 1)
        self._photos(
            [
                *((index, 1, 179, "2024-01-01T12:00:00") for index in range(1, 242)),
                (242, 1, -179, "2024-01-01T12:00:00"),
                (243, 1, 179, "2024-01-02T12:00:00"),
                (244, 1, 0, "2024-01-01T12:00:00"),
                (245, None, None, "2024-01-01T12:00:00"),
            ]
        )
        area = {"west": 170, "east": -170, "south": 0, "north": 2}
        album = album_api.create_album(
            album_api._AlbumCreateBody(
                name="Datumsgrenze",
                selection={"bounds": area, "from_date": day, "to_date": day},
            )
        )
        album_id = album["id"]
        self.assertEqual(album["photo_count"], 242)
        request = SimpleNamespace(headers={})
        library = image_endpoints()["get_images"](
            request,
            folders=[],
            persons=[],
            face_statuses=[],
            all_photos=True,
            limit=3,
            offset=0,
            album_id=album_id,
            **area,
        )
        self.assertEqual((library["total"], len(library["items"])), (242, 3))
        mapped = map_api.get_map_images(
            album_id=album_id,
            limit=1,
            offset=0,
            before_id=None,
            before_captured_at=None,
            **area,
        )
        self.assertEqual(mapped["total"], 242)
        self.assertEqual(mapped["items"][0]["id"], 242)
        points = map_api.get_map_points(
            album_id=album_id,
            zoom=2,
            grid_columns=8,
            grid_rows=8,
            **area,
        )
        self.assertEqual((points["library_total"], points["located_total"], points["total"]), (242, 242, 242))
        journey = map_api.get_map_journey(album_id=album_id, from_date=day, to_date=day, **area)
        self.assertEqual({photo_id for stop in journey["stops"] for photo_id in stop["image_ids"]}, set(range(1, 243)))
        exact = map_api.get_selected_map_images(_GeoSelectionBody(album_id=album_id, image_ids=[1, 243, 244]))
        self.assertEqual([item["id"] for item in exact["items"]], [1])
        other = album_api.create_album(album_api._AlbumCreateBody(name="Gefilterte Kopie"))
        copied = album_api.add_album_photos(
            other["id"],
            album_api._AlbumPhotoSelectionBody(
                selection={"album_id": album_id, "image_ids": [242, 243, 244]},
            ),
        )
        self.assertEqual((copied["photo_count"], copied["cover_image_id"]), (1, 242))

    def test_merge_and_cascade_preserve_canonical_membership_and_cover(self):
        self._photos([(1, 0, 0, None), (2, 0, 0, None), (3, 0, 0, None)])
        first = albums.create_album("Erstes", image_ids=[2, 3, 1])
        second = albums.create_album("Zweites", image_ids=[2])
        albums.update_album(first["id"], {"cover_image_id": 2})
        with closing(schema.get_conn()) as conn:
            conn.execute("DROP INDEX idx_image_content_hash")
            conn.execute("UPDATE image SET content_hash = ? WHERE id IN (1, 2)", ("a" * 64,))
            conn.commit()
        schema.init_db(scan_sources=False)
        self.assertEqual(albums.get_album(first["id"])["cover_image_id"], 1)
        self.assertEqual(albums.get_album(second["id"])["photo_count"], 1)
        with closing(schema.get_conn()) as conn:
            self.assertEqual(
                [
                    row["image_id"]
                    for row in conn.execute(
                        "SELECT image_id FROM album_photo WHERE album_id = ? ORDER BY position",
                        (first["id"],),
                    )
                ],
                [1, 3],
            )
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
            conn.execute("DELETE FROM image WHERE id = 1")
            conn.commit()
        self.assertEqual(albums.get_album(first["id"])["cover_image_id"], 3)
        self.assertIsNone(albums.get_album(second["id"])["cover_image_id"])

    def test_journey_and_validated_draft_round_trip(self):
        album = album_api.create_album(
            album_api._AlbumCreateBody(
                name="Tour",
                journey={"detail": "city", "from_date": "2024-01-01", "title": " Reise "},
            )
        )
        self.assertEqual(album["journey"], {"detail": "city", "from_date": "2024-01-01", "title": "Reise"})
        self.assertIsNone(album["layout_draft"])
        draft = {
            "version": 1,
            "title": "Route",
            "palette": "coast",
            "style": "satellite",
            "format": "square-300",
            "formatting": {"typeface": "sans"},
            "transports": {"1:2": "train", "2:3": "motorcycle"},
            "showStopsList": False,
        }
        result = album_api.update_album(album["id"], album_api._AlbumUpdateBody(layout_draft=draft))
        self.assertEqual(result["layout_draft"], draft)
        with self.assertRaises(ValidationError):
            album_api._AlbumUpdateBody(layout_draft={"version": 1, "unknown": "/path"})
        with self.assertRaises(ValidationError):
            album_api._AlbumUpdateBody(
                layout_draft={"version": 1, "framing": {"zoom": 401, "horizontal": 0, "vertical": 0}}
            )
        framed = {
            **draft,
            "fullBleed": True,
            "framing": {"zoom": 160, "horizontal": 18, "vertical": -9},
            "useViewport": True,
            "viewportSnapshot": {"west": 178, "east": -177, "south": -4, "north": 3},
            "markerStyle": "dots",
            "showPlaceNames": False,
            "showRoute": True,
            "placeNames": {"1": "Zum Hafen"},
        }
        self.assertEqual(
            album_api.update_album(album["id"], album_api._AlbumUpdateBody(layout_draft=framed))["layout_draft"], framed
        )
        anchored = {**framed, "stopAnchors": {"1": ["1", "3"], "2": ["2", "5"]}}
        self.assertEqual(
            album_api.update_album(album["id"], album_api._AlbumUpdateBody(layout_draft=anchored))["layout_draft"],
            anchored,
        )
        for invalid_anchors in ({"1": []}, {"1": ["1"] * 9}, {"1": [1]}, {"1": ["wrong"]}, {"wrong": ["1"]}):
            with self.assertRaises(ValidationError):
                album_api._AlbumUpdateBody(layout_draft={**anchored, "stopAnchors": invalid_anchors})
        large = {"version": 1, "transports": {f"{index:019}:{index:019}": "train" for index in range(6000)}}
        with self.assertRaises(HTTPException) as too_big:
            album_api.update_album(album["id"], album_api._AlbumUpdateBody(layout_draft=large))
        self.assertEqual(too_big.exception.status_code, 422)
        self.assertEqual(album_api.get_album(album["id"])["layout_draft"], anchored)

        scoped = {
            **framed,
            "source": {
                "bounds": {"west": 175, "east": -176, "south": -12, "north": 35},
                "viewport": {"west": -180, "east": 180, "south": -90, "north": 90},
                "hasSelection": True,
                "fromDate": "2024-02-29",
                "toDate": "2024-03-01",
                "journey": {"detail": "city", "includeInferred": False, "fromDate": "2024-02-29"},
                "trip": {"detail": "trip", "firstStopId": "4", "lastStopId": "18"},
            },
        }
        self.assertEqual(
            album_api.update_album(album["id"], album_api._AlbumUpdateBody(layout_draft=scoped))["layout_draft"], scoped
        )
        with self.assertRaises(ValidationError):
            album_api._AlbumUpdateBody(layout_draft={**scoped, "source": {**scoped["source"], "toDate": "2024-02-28"}})
        with self.assertRaises(ValidationError):
            album_api._AlbumUpdateBody(
                layout_draft={**scoped, "source": {**scoped["source"], "fromDate": "2023-02-29"}}
            )

        cleared = album_api.update_album(album["id"], album_api._AlbumUpdateBody(layout_draft=None, journey=None))
        self.assertIsNone(cleared["layout_draft"])
        self.assertIsNone(cleared["journey"])

    def test_photobook_stop_overrides_and_book_format_round_trip(self):
        draft = {
            "version": 1,
            "palette": "ink",
            "format": "book-landscape",
            "stopAnchors": {"1": ["1", "3"], "2": ["2"]},
            "stopOverrides": {
                "1": {"latitude": -90, "longitude": 180, "hidden": True},
                "2": {"hidden": True},
                "3": {"latitude": 0.0, "longitude": 0.0},
            },
        }
        created = album_api.create_album(album_api._AlbumCreateBody(name="Buch", layout_draft=draft))
        self.assertEqual(created["layout_draft"], draft)
        portrait = {**draft, "format": "book-portrait"}
        album_api.update_album(created["id"], album_api._AlbumUpdateBody(layout_draft=portrait))
        self.assertEqual(album_api.get_album(created["id"])["layout_draft"], portrait)
        spread = {**draft, "format": "book-spread", "foldGuide": False, "foldWidth": 22}
        album_api.update_album(created["id"], album_api._AlbumUpdateBody(layout_draft=spread))
        self.assertEqual(album_api.get_album(created["id"])["layout_draft"], spread)
        for invalid_width in (2, 13, 32, "22"):
            with self.subTest(fold_width=invalid_width), self.assertRaises(ValidationError):
                album_api._AlbumUpdateBody(layout_draft={**spread, "foldWidth": invalid_width})

        invalid_overrides = (
            {"x": {"hidden": True}},
            {"1": {"latitude": 12}},
            {"1": {"longitude": 12, "hidden": True}},
            {"1": {"latitude": 90.01, "longitude": 30}},
            {"1": {"latitude": 30, "longitude": -180.01}},
            {"1": {"latitude": float("nan"), "longitude": 30}},
            {"1": {"latitude": 30, "longitude": float("inf")}},
            {"1": {"latitude": "30", "longitude": 30}},
            {"1": {"latitude": True, "longitude": 30}},
            {"1": {"hidden": "true"}},
            {"1": {"unknown": True}},
            {str(index): {"hidden": True} for index in range(513)},
        )
        for invalid in invalid_overrides:
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                album_api._AlbumUpdateBody(layout_draft={**draft, "stopOverrides": invalid})
        self.assertEqual(album_api.get_album(created["id"])["layout_draft"], spread)

    def test_large_photobook_draft_saves_all_stop_corrections_and_anchors(self):
        stop_ids = range(10**18, 10**18 + 512)
        draft = {
            "version": 1,
            "format": "book-portrait",
            "palette": "ink",
            "stopAnchors": {str(stop_id): [str(stop_id * 2 + offset) for offset in range(8)] for stop_id in stop_ids},
            "stopOverrides": {
                str(stop_id): {"latitude": 51.123456789, "longitude": -112.456789123, "hidden": True}
                for stop_id in stop_ids
            },
        }
        created = album_api.create_album(album_api._AlbumCreateBody(name="Große Reise", layout_draft=draft))
        self.assertEqual(created["layout_draft"], draft)
        updated = {**draft, "title": "Reise mit vielen Stopps"}
        album_api.update_album(created["id"], album_api._AlbumUpdateBody(layout_draft=updated))
        self.assertEqual(album_api.get_album(created["id"])["layout_draft"], updated)

    def test_safety_backup_retains_album_reference_and_layout_draft(self):
        self._photos([(1, 0, 0, "2024-01-01T12:00:00")])
        album = album_api.create_album(
            album_api._AlbumCreateBody(
                name="Urlaub",
                image_ids=[1],
                journey={"detail": "trip"},
                layout_draft={"version": 1, "title": "Am Meer", "style": "satellite"},
            )
        )
        backup = self.root / "backup.sqlite"
        app.snapshot_database_backup(backup)
        app.validate_database_file(backup)
        with patch.object(schema, "DB_PATH", str(backup)):
            schema.init_db(scan_sources=False)
            self.assertEqual(album_api.get_album(album["id"]), album)
            with closing(schema.get_conn()) as conn:
                self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])


if __name__ == "__main__":
    unittest.main()
