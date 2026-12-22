import asyncio
import hashlib
import json
import tempfile
import time
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient
import numpy as np
from PIL import Image
from pydantic import ValidationError

from backend import app
from backend.api import albums as album_api, favorites as favorite_api, library, map as map_api
from backend.api import semantic_search as semantic_api, visual_search as visual_api
from backend.api.photo_selection import _GeoSelectionBody
from backend.db import schema
from backend.services import favorites, storage
from backend.services.geo_query import GeoPhotoSelection, photo_selection_sql
from backend.services.image_path_cleanup import ImagePathCleanup
from backend.services.journey import get_journey
from backend.services.shared_sync_outbox import initialize_outbox, pending_changes, register_scope
from backend.services.storage import QUERY_CACHE_TAG_CLUSTERS, QUERY_CACHE_TAG_IMAGES, app_cache
from backend.services.ui_preferences import _valid_saved_filter
from backend.services.visual_search import PhotoSearchScope, VisualSearchService
from backend.tests.router_endpoints import image_endpoints, person_endpoints

ALBUM_ID = "a" * 32
EVERYWHERE = dict(west=-180, east=180, south=-90, north=90)


class ColourEncoder:
    version = "test-colour-v1"

    def encode(self, image):
        result = np.zeros(1280, dtype=np.float32)
        result[:3] = np.asarray(image).mean(axis=(0, 1))
        return result


class FavoritesTestCase(unittest.TestCase):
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
        self.request = SimpleNamespace(headers={})

    def _photos(self, rows):
        with closing(schema.get_conn()) as conn, conn:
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

    def _fixture(self):
        """Five photos; 1, 3 and 4 are favorites. Anna is on 1, 2 and 4, Ben on 3 and 5."""
        self._photos(
            [
                (1, 10, 179, "2026-05-04T10:00:00"),
                (2, 10, -179, "2026-05-04T11:00:00"),
                (3, 10, 170, "2026-05-05T10:00:00"),
                (4, None, None, "2026-05-05T12:00:00"),
                (5, 10, 179, "2025-01-01T09:00:00"),
            ]
        )
        with closing(schema.get_conn()) as conn, conn:
            conn.executemany("INSERT INTO person(id, name) VALUES (?, ?)", [(1, "Anna"), (2, "Ben")])
            conn.executemany("INSERT INTO cluster(id, person_id) VALUES (?, ?)", [(1, 1), (2, 2)])
            for image_id, cluster in ((1, 1), (2, 1), (3, 2), (4, 1), (5, 2)):
                conn.execute(
                    """INSERT INTO face(id, image_id, cluster_id, review_status, bbox_x, bbox_y, bbox_w, bbox_h)
                       VALUES (?, ?, ?, 'active', 0, 0, 1, 1)""",
                    (image_id, image_id, cluster),
                )
            conn.execute("INSERT INTO album(id, name, created_at, updated_at) VALUES (?, 'Album', '', '')", (ALBUM_ID,))
            conn.executemany(
                "INSERT INTO album_photo VALUES (?, ?, ?)", [(ALBUM_ID, 1, 0), (ALBUM_ID, 2, 1), (ALBUM_ID, 5, 2)]
            )
        favorites.set_favorites([1, 3, 4], True)
        app_cache.clear()

    def _favorite_ids(self):
        with closing(schema.get_conn()) as conn:
            return [row[0] for row in conn.execute("SELECT image_id FROM image_favorite ORDER BY image_id")]

    def _images(self, **kwargs):
        filters = dict(folders=[], persons=[], face_statuses=[], limit=40, offset=0, all_photos=True)
        filters.update(kwargs)
        return image_endpoints()["get_images"](self.request, **filters)

    @staticmethod
    def _ids(page):
        return {item["id"] for item in page["items"]}


class FavoriteWriteTest(FavoritesTestCase):
    def test_set_unset_and_idempotency(self):
        self._photos([(1, 0, 0, None), (2, 0, 0, None)])
        with patch.object(app.event_hub, "publish"):
            first = favorite_api.add_favorite(1)
            again = favorite_api.add_favorite(1)
            self.assertEqual((first["image_id"], first["favorite"]), (1, True))
            self.assertEqual(again["revision"], first["revision"] + 1)
            self.assertEqual(self._favorite_ids(), [1])
            removed = favorite_api.remove_favorite(1)
            self.assertEqual((removed["image_id"], removed["favorite"]), (1, False))
            self.assertEqual(favorite_api.remove_favorite(1)["favorite"], False)
            self.assertEqual(self._favorite_ids(), [])
        self.assertEqual(favorites.set_favorites([2], True), {"favorite": True, "image_ids": [2], "changed": 1})
        self.assertEqual(favorites.set_favorites([2], True)["changed"], 0)
        self.assertEqual(favorites.set_favorites([2], False)["changed"], 1)
        self.assertEqual(favorites.set_favorites([2], False)["changed"], 0)

    def test_unknown_photo_is_a_german_404(self):
        self._photos([(1, 0, 0, None)])
        with patch.object(app.event_hub, "publish") as event:
            for call in (favorite_api.add_favorite, favorite_api.remove_favorite):
                with self.subTest(call=call.__name__), self.assertRaises(HTTPException) as missing:
                    call(99)
                self.assertEqual(missing.exception.status_code, 404)
                self.assertEqual(missing.exception.detail, "Das Foto wurde nicht gefunden.")
            event.assert_not_called()
        self.assertEqual(self._favorite_ids(), [])

    def test_bulk_ignores_unknown_ids_and_reports_real_changes(self):
        self._photos([(1, 0, 0, None), (2, 0, 0, None), (3, 0, 0, None)])
        with patch.object(app.event_hub, "publish"):
            result = favorite_api.set_favorites(favorite_api._FavoritesBody(favorite=True, image_ids=[3, 99, 1, 3]))
            self.assertEqual((result["favorite"], result["image_ids"], result["changed"]), (True, [3, 1], 2))
            again = favorite_api.set_favorites(favorite_api._FavoritesBody(favorite=True, image_ids=[1, 2, 100]))
            self.assertEqual((again["image_ids"], again["changed"]), ([1, 2], 1))
            removed = favorite_api.set_favorites(favorite_api._FavoritesBody(favorite=False, image_ids=[1, 2, 100, 3]))
            self.assertEqual((removed["image_ids"], removed["changed"], removed["favorite"]), ([1, 2, 3], 3, False))
            nothing = favorite_api.set_favorites(favorite_api._FavoritesBody(favorite=True, image_ids=[98, 99]))
            self.assertEqual((nothing["image_ids"], nothing["changed"]), ([], 0))
        self.assertEqual(self._favorite_ids(), [])

    def test_bulk_write_does_not_cross_a_library_switch(self):
        self._photos([(1, 0, 0, None)])
        request = favorite_api._FavoritesBody(favorite=True, image_ids=[1], library_id="older-library")
        with patch.object(favorite_api, "get_library_epoch", return_value="current-library"):
            with self.assertRaises(HTTPException) as changed:
                favorite_api.set_favorites(request)
        self.assertEqual(changed.exception.status_code, 409)
        self.assertEqual(self._favorite_ids(), [])

    def test_limits_are_validated(self):
        for ids in ([], list(range(1, 10_002)), [0], [-3], [1.5], ["1"]):
            with self.subTest(ids=str(ids)[:20]), self.assertRaises(ValidationError):
                favorite_api._FavoritesBody(favorite=True, image_ids=ids)
        with self.assertRaises(ValidationError):
            favorite_api._FavoritesBody(favorite=True, image_ids=[1], extra=1)
        self.assertEqual(
            len(favorite_api._FavoritesBody(favorite=True, image_ids=list(range(1, 10_001))).image_ids), 10_000
        )
        with self.assertRaises(ValueError):
            favorites.set_favorites([], True)

    def test_http_routes_and_status_codes(self):
        self._photos([(1, 0, 0, None), (2, 0, 0, None)])
        with closing(TestClient(app.app)) as client, patch.object(app.event_hub, "publish"):
            put = client.put("/api/images/1/favorite")
            self.assertEqual(put.status_code, 200)
            self.assertEqual(set(put.json()), {"image_id", "favorite", "revision"})
            self.assertEqual((put.json()["image_id"], put.json()["favorite"]), (1, True))
            self.assertEqual(client.put("/api/images/1/favorite").status_code, 200)
            self.assertEqual(client.put("/api/images/99/favorite").status_code, 404)
            self.assertEqual(client.delete("/api/images/99/favorite").status_code, 404)
            self.assertEqual(client.put("/api/images/0/favorite").status_code, 422)
            bulk = client.post("/api/favorites", json={"favorite": True, "image_ids": [1, 2, 77]})
            self.assertEqual(bulk.status_code, 200)
            self.assertEqual(set(bulk.json()), {"favorite", "image_ids", "changed", "revision"})
            self.assertEqual((bulk.json()["image_ids"], bulk.json()["changed"]), ([1, 2], 1))
            self.assertEqual(client.post("/api/favorites", json={"favorite": True, "image_ids": []}).status_code, 422)
            too_many = client.post("/api/favorites", json={"favorite": True, "image_ids": list(range(1, 10_002))})
            self.assertEqual(too_many.status_code, 422)
            self.assertEqual(client.delete("/api/images/1/favorite").json()["favorite"], False)
        self.assertEqual(self._favorite_ids(), [2])

    def test_write_follows_the_album_error_mapping(self):
        self._photos([(1, 0, 0, None)])
        with patch.object(app.event_hub, "publish") as event:
            with patch.object(library, "restoring", True), self.assertRaises(HTTPException) as changing:
                favorite_api.add_favorite(1)
            self.assertEqual(changing.exception.status_code, 409)
            with patch.object(favorites, "get_conn", side_effect=favorites.FavoriteWriteBusyError()):
                with self.assertRaises(HTTPException) as busy:
                    favorite_api.add_favorite(1)
            self.assertEqual(busy.exception.status_code, 503)
            self.assertEqual(busy.exception.headers, {"Retry-After": "2"})
            event.assert_not_called()
        self.assertEqual(self._favorite_ids(), [])


class FavoriteEventTest(FavoritesTestCase):
    def test_event_payload_revision_and_cache_scope(self):
        self._photos([(1, 0, 0, None), (2, 0, 0, None)])
        with patch.object(app.event_hub, "publish") as event:
            first = favorite_api.add_favorite(1)
            second = favorite_api.set_favorites(favorite_api._FavoritesBody(favorite=False, image_ids=[2, 1, 9]))
        self.assertGreater(first["revision"], 10**15)  # Microseconds since the epoch
        self.assertEqual(second["revision"], first["revision"] + 1)
        library_id = app.get_library_epoch()
        self.assertEqual(
            event.call_args_list[0].args,
            (
                "favorites",
                {
                    "library_id": library_id,
                    "revision": first["revision"],
                    "image_ids": [1],
                    "favorite": True,
                },
            ),
        )
        self.assertEqual(
            event.call_args_list[1].args,
            (
                "favorites",
                {
                    "library_id": library_id,
                    "revision": second["revision"],
                    "image_ids": [2, 1],
                    "favorite": False,
                },
            ),
        )
        self.assertEqual({call.args[0] for call in event.call_args_list}, {"favorites"})

    def test_unknown_only_write_keeps_revision_and_publishes_nothing(self):
        self._photos([(1, 0, 0, None)])
        with patch.object(app.event_hub, "publish") as event:
            before = favorite_api.add_favorite(1)["revision"]
            event.reset_mock()
            result = favorite_api.set_favorites(favorite_api._FavoritesBody(favorite=True, image_ids=[50, 51]))
            self.assertEqual(result["revision"], before)
            event.assert_not_called()

    def test_large_changes_announce_every_id(self):
        count = 501
        self._photos([(index, 0, 0, None) for index in range(1, count + 1)])
        with patch.object(app.event_hub, "publish") as event:
            result = favorite_api.set_favorites(
                favorite_api._FavoritesBody(favorite=True, image_ids=list(range(1, count + 1)))
            )
        self.assertEqual(result["changed"], count)
        payload = event.call_args.args[1]
        self.assertEqual(payload["image_ids"], list(range(1, count + 1)))
        self.assertEqual(payload["revision"], result["revision"])

    def test_events_endpoint_streams_and_replays_the_favorites_topic(self):
        self._photos([(1, 0, 0, None)])
        result = favorite_api.add_favorite(1)

        async def read_until_favorites():
            stream = app.event_hub.stream()
            try:
                async for frame in stream:
                    if frame.startswith("event: favorites\n"):
                        return frame
            finally:
                await stream.aclose()

        previous_loop = app.event_hub._loop
        self.addCleanup(setattr, app.event_hub, "_loop", previous_loop)
        frame = asyncio.run(asyncio.wait_for(read_until_favorites(), 3))
        payload = json.loads(frame.split("data: ", 1)[1])
        self.assertEqual(
            payload,
            {
                "library_id": app.get_library_epoch(),
                "revision": result["revision"],
                "image_ids": [1],
                "favorite": True,
            },
        )

    def test_toggle_invalidates_only_the_image_cache_and_pages_show_the_new_state(self):
        self._fixture()
        sentinel = app_cache.get_or_set(("sentinel",), lambda: ["kept"], tags={QUERY_CACHE_TAG_CLUSTERS})
        self.assertEqual(sentinel, ["kept"])
        stale = {item["id"]: item["is_favorite"] for item in self._images()["items"]}
        self.assertEqual(stale, {1: True, 2: False, 3: True, 4: True, 5: False})
        self.assertIsNotNone(
            app_cache.get(next(iter(key for key in app_cache._entries if key and key[0] == "image_page")))
        )
        with patch.object(app.event_hub, "publish"):
            favorite_api.add_favorite(2)
            favorite_api.remove_favorite(1)
        fresh = {item["id"]: item["is_favorite"] for item in self._images()["items"]}
        self.assertEqual(fresh, {1: False, 2: True, 3: True, 4: True, 5: False})
        self.assertEqual(app_cache.get(("sentinel",)), ["kept"])
        # The images tag is the only one the write clears.
        with patch.object(storage, "invalidate_query_cache_tags") as invalidate:
            with (
                patch.object(favorites, "invalidate_query_cache_tags", invalidate),
                patch.object(app.event_hub, "publish"),
            ):
                favorite_api.add_favorite(5)
        invalidate.assert_called_once_with(QUERY_CACHE_TAG_IMAGES)


class FavoriteFilterTest(FavoritesTestCase):
    def setUp(self):
        super().setUp()
        self._fixture()

    def test_photo_selection_sql_alias_and_clause(self):
        where, params = photo_selection_sql(GeoPhotoSelection(favorites_only=True), alias="image")
        self.assertIn("image.id IN (SELECT image_id FROM image_favorite)", where)
        self.assertIn("FROM catalog_image_location WHERE image_id = image.id", where)
        self.assertEqual(params, [])
        where, _ = photo_selection_sql(GeoPhotoSelection(from_date=date(2026, 1, 1), favorites_only=True))
        self.assertIn("i.captured_at >= ?", where)
        self.assertIn("i.id IN (SELECT image_id FROM image_favorite)", where)
        self.assertEqual(photo_selection_sql(GeoPhotoSelection(), include_hidden=True)[0], "1 = 1")

    def test_get_images_filters_alone_and_combined_and_reports_is_favorite(self):
        page = self._images(favorites_only=True)
        self.assertEqual((self._ids(page), page["total"]), ({1, 3, 4}, 3))
        self.assertTrue(all(item["is_favorite"] is True for item in page["items"]))
        everything = self._images()
        self.assertEqual(
            {item["id"]: item["is_favorite"] for item in everything["items"]},
            {1: True, 2: False, 3: True, 4: True, 5: False},
        )
        self.assertEqual(self._ids(self._images(favorites_only=True, album_id=ALBUM_ID)), {1})
        self.assertEqual(self._ids(self._images(favorites_only=True, from_date=date(2026, 5, 5))), {3, 4})
        self.assertEqual(self._ids(self._images(favorites_only=True, persons=["Anna"])), {1, 4})
        self.assertEqual(self._ids(self._images(favorites_only=True, west=170, east=180, south=0, north=20)), {1, 3})
        # The listing without a selection is cached. A selection never is.
        self.assertEqual(self._ids(self._images(favorites_only=False)), {1, 2, 3, 4, 5})

    def test_post_selection_search(self):
        def search(**selection):
            return image_endpoints()["search_selected_images"](
                self.request,
                _GeoSelectionBody(**selection),
                folders=[],
                persons=[],
                face_statuses=[],
                all_photos=True,
            )

        self.assertEqual(self._ids(search(favorites_only=True)), {1, 3, 4})
        self.assertEqual(self._ids(search(favorites_only=True, image_ids=[1, 2, 3])), {1, 3})
        self.assertEqual(self._ids(search(favorites_only=True, album_id=ALBUM_ID)), {1})
        self.assertEqual(self._ids(search(favorites_only=False, image_ids=[1, 2])), {1, 2})
        self.assertTrue(all(item["is_favorite"] for item in search(favorites_only=True)["items"]))

    def test_person_photos_filter_and_flag(self):
        everyone = person_endpoints()["api_person_photos"](self.request, 1)
        self.assertEqual({item["id"]: item["is_favorite"] for item in everyone["items"]}, {1: True, 2: False, 4: True})
        only = person_endpoints()["api_person_photos"](self.request, 1, favorites_only=True)
        self.assertEqual(({item["id"] for item in only["items"]}, only["total"]), ({1, 4}, 2))
        self.assertEqual(person_endpoints()["api_person_photos"](self.request, 2, favorites_only=True)["total"], 1)

    def test_detail_and_face_image_carry_the_flag(self):
        self.assertIs(app.api_image_detail(self.request, 1)["is_favorite"], True)
        self.assertIs(app.api_image_detail(self.request, 2)["is_favorite"], False)
        self.assertIs(app.api_face_image(self.request, 4)["is_favorite"], True)
        self.assertIs(app.api_face_image(self.request, 5)["is_favorite"], False)

    def test_map_years_points_totals_images_and_selection(self):
        self.assertEqual(map_api.get_map_years()["years"], ["2026", "2025"])
        self.assertEqual(map_api.get_map_years(favorites_only=True)["years"], ["2026"])
        self.assertEqual(map_api.get_map_years(album_id=ALBUM_ID, favorites_only=True)["years"], ["2026"])

        points = dict(zoom=2, grid_columns=8, grid_rows=8, from_date=None, to_date=None, album_id=None, **EVERYWHERE)
        everything = map_api.get_map_points(**points, favorites_only=False)
        self.assertEqual((everything["total"], everything["library_total"], everything["located_total"]), (4, 5, 4))
        only = map_api.get_map_points(**points, favorites_only=True)
        self.assertEqual((only["total"], only["library_total"], only["located_total"]), (2, 3, 2))
        scoped = map_api.get_map_points(**{**points, "album_id": ALBUM_ID}, favorites_only=True)
        self.assertEqual((scoped["total"], scoped["library_total"], scoped["located_total"]), (1, 1, 1))

        page = dict(
            limit=40,
            offset=0,
            before_id=None,
            before_captured_at=None,
            from_date=None,
            to_date=None,
            album_id=None,
            **EVERYWHERE,
        )
        images = map_api.get_map_images(**page, favorites_only=False)
        self.assertEqual(
            {item["id"]: item["is_favorite"] for item in images["items"]}, {1: True, 2: False, 3: True, 5: False}
        )
        liked = map_api.get_map_images(**page, favorites_only=True)
        self.assertEqual(({item["id"] for item in liked["items"]}, liked["total"]), ({1, 3}, 2))

        selected_points = map_api.get_selected_map_points(
            _GeoSelectionBody(favorites_only=True), grid_columns=8, grid_rows=8
        )
        self.assertEqual((selected_points["total"], selected_points["library_total"]), (2, 3))
        selected = map_api.get_selected_map_images(_GeoSelectionBody(favorites_only=True))
        self.assertEqual(({item["id"] for item in selected["items"]}, selected["total"]), ({1, 3}, 2))
        self.assertTrue(all(item["is_favorite"] for item in selected["items"]))
        exact = map_api.get_selected_map_images(_GeoSelectionBody(favorites_only=True, image_ids=[1, 2, 3, 4]))
        self.assertEqual({item["id"] for item in exact["items"]}, {1, 3, 4})

    def test_observed_places(self):
        def cells(**options):
            query = dict(from_date=None, to_date=None, album_id=None, limit=150, offset=0)
            places = map_api.get_observed_places(**query, **options)["places"]
            return {(place["latitude"], place["longitude"]): place["photo_count"] for place in places}

        self.assertEqual(cells(), {(10.0, 179.0): 2, (10.0, -179.0): 1, (10.0, 170.0): 1})
        self.assertEqual(cells(favorites_only=True), {(10.0, 179.0): 1, (10.0, 170.0): 1})

    def test_album_add_by_a_selection_with_only_the_favorite_filter(self):
        album = album_api.create_album(album_api._AlbumCreateBody(name="Herzen"))
        with self.assertRaises(HTTPException) as empty:
            album_api.add_album_photos(
                album["id"], album_api._AlbumPhotoSelectionBody(selection={"favorites_only": False})
            )
        self.assertEqual(empty.exception.status_code, 422)
        added = album_api.add_album_photos(
            album["id"], album_api._AlbumPhotoSelectionBody(selection={"favorites_only": True})
        )
        self.assertEqual(added["photo_count"], 3)
        with closing(schema.get_conn()) as conn:
            members = {
                row[0] for row in conn.execute("SELECT image_id FROM album_photo WHERE album_id = ?", (album["id"],))
            }
        self.assertEqual(members, {1, 3, 4})
        created = album_api.create_album(
            album_api._AlbumCreateBody(
                name="Album-Herzen",
                selection={"favorites_only": True, "album_id": ALBUM_ID},
            )
        )
        self.assertEqual(created["photo_count"], 1)

    def test_album_draft_source_accepts_and_keeps_the_favorite_filter(self):
        source = {
            "bounds": {"west": 0, "east": 10, "south": 0, "north": 10},
            "viewport": {"west": -180, "east": 180, "south": -90, "north": 90},
            "hasSelection": False,
        }
        album = album_api.create_album(album_api._AlbumCreateBody(name="Buch"))
        stored = album_api.update_album(
            album["id"],
            album_api._AlbumUpdateBody(
                layout_draft={"version": 1, "source": {**source, "favoritesOnly": True}},
            ),
        )
        self.assertIs(stored["layout_draft"]["source"]["favoritesOnly"], True)
        plain = album_api.update_album(
            album["id"], album_api._AlbumUpdateBody(layout_draft={"version": 1, "source": source})
        )
        self.assertEqual(plain["layout_draft"]["source"], source)
        with self.assertRaises(ValidationError):
            album_api._AlbumLayoutDraftBody(version=1, source={**source, "favoritesOnly": "ja"})
        with self.assertRaises(ValidationError):
            album_api._AlbumLayoutDraftBody(version=1, source={**source, "unknown": True})

    def test_semantic_and_visual_scopes_count_the_favorite_filter(self):
        self.assertIsNone(semantic_api._scope(semantic_api.SemanticQuery(text="Strand")))
        scope = semantic_api._scope(semantic_api.SemanticQuery(text="Strand", favorites_only=True))
        self.assertTrue(scope.selection.favorites_only)
        with self.assertRaises(ValidationError):
            semantic_api.SemanticQuery(text="Strand", favorite=True)
        self.assertIsNone(visual_api._scope(None, None))
        self.assertIsNone(visual_api._scope(None, None, False))
        self.assertTrue(visual_api._scope(None, None, True).selection.favorites_only)
        self.assertTrue(visual_api.VisualSearchPhoto(image_id=1, favorites_only=True).favorites_only)
        self.assertFalse(visual_api.VisualSearchPhoto(image_id=1).favorites_only)

    def test_saved_filter_validation_accepts_the_optional_favorite_key(self):
        def entry(**predicates):
            return {
                "id": "f",
                "libraryId": "lib",
                "name": "Herzen",
                "filter": {
                    "search": "",
                    "folders": [],
                    "persons": [],
                    "statuses": [],
                    **predicates,
                },
            }

        self.assertTrue(_valid_saved_filter(entry(), "photos"))
        self.assertTrue(_valid_saved_filter(entry(favoritesOnly=True), "photos"))
        self.assertTrue(_valid_saved_filter(entry(favoritesOnly=False, fromDate="2026-01-01"), "photos"))
        for invalid in ("true", 1, None, []):
            with self.subTest(value=invalid):
                self.assertFalse(_valid_saved_filter(entry(favoritesOnly=invalid), "photos"))
        review = {"id": "f", "libraryId": "lib", "name": "x", "filter": {"view": "open", "search": ""}}
        self.assertTrue(_valid_saved_filter(review, "review"))
        review["filter"]["favoritesOnly"] = True
        self.assertFalse(_valid_saved_filter(review, "review"))


class FavoriteVisualSearchTest(FavoritesTestCase):
    def test_favorite_scope_ranks_covers_and_flags_results(self):
        rows = []
        for name, colour in (
            ("source", (255, 0, 0)),
            ("near", (250, 10, 0)),
            ("far", (200, 30, 0)),
            ("other", (240, 20, 0)),
        ):
            path = self.root / f"{name}.png"
            with Image.new("RGB", (22, 16), colour) as image:
                image.save(path)
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            with closing(schema.get_conn()) as conn, conn:
                image_id = conn.execute(
                    "INSERT INTO image(path, directory, filename, content_hash, processed_at) VALUES (?, ?, ?, ?, 'now')",
                    (str(path), str(self.root), path.name, digest),
                ).lastrowid
                conn.execute(
                    "INSERT INTO image_location(image_id, path, directory, filename) VALUES (?, ?, ?, ?)",
                    (image_id, str(path), str(self.root), path.name),
                )
            rows.append(image_id)
        source, near, far, other = rows
        favorites.set_favorites([source, far, other], True)
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("INSERT INTO album(id, name, created_at, updated_at) VALUES (?, 'A', '', '')", (ALBUM_ID,))
            conn.executemany("INSERT INTO album_photo VALUES (?, ?, ?)", [(ALBUM_ID, near, 0), (ALBUM_ID, far, 1)])

        service = VisualSearchService(
            self.root / "visual",
            is_idle=lambda: True,
            generation=library.get_generation,
            model_loader=ColourEncoder,
            encoder_version=ColourEncoder.version,
            fingerprints=False,
        )
        self.addCleanup(service.stop)
        service.set_enabled(True)
        deadline = time.monotonic() + 5
        while service.status()["state"] != "ready" and time.monotonic() < deadline:
            time.sleep(0.025)
        self.assertEqual(service.status()["state"], "ready")

        scope = PhotoSearchScope(GeoPhotoSelection(favorites_only=True))
        sources, source_params, remaining = scope.sources()
        self.assertTrue(sources.startswith("image_favorite"))
        self.assertEqual((source_params, remaining.selection.favorites_only), ([], False))
        ranked = service.similar(source, eligible_ids=scope)
        self.assertEqual([item["id"] for item in ranked["items"]], [other, far])
        combined = PhotoSearchScope(GeoPhotoSelection(album_id=ALBUM_ID, favorites_only=True))
        self.assertEqual([item["id"] for item in service.similar(source, eligible_ids=combined)["items"]], [far])
        with service._read_index(service._request_state()) as conn:
            self.assertEqual(service._coverage(conn, ColourEncoder.version, scope), {"indexed": 3, "total": 3})
            self.assertEqual(service._coverage(conn, ColourEncoder.version, combined), {"indexed": 1, "total": 1})
        unfiltered = service.similar(source, eligible_ids=None)
        named = visual_api._with_photo_names(service, unfiltered, library.get_generation())
        self.assertEqual(
            {item["id"]: item["is_favorite"] for item in named["items"]}, {near: False, far: True, other: True}
        )
        self.assertTrue(all(item["filename"].endswith(".png") for item in named["items"]))


class FavoriteDataModelTest(FavoritesTestCase):
    def test_older_database_without_the_table_gets_it_and_keeps_favorites_on_reopen(self):
        self._photos([(1, 0, 0, None)])
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("DROP TABLE image_favorite")
        schema.init_db(scan_sources=False)
        self.assertEqual(self._favorite_ids(), [])
        favorites.set_favorites([1], True)
        schema.init_db(scan_sources=False)
        self.assertEqual(self._favorite_ids(), [1])
        with closing(schema.get_conn()) as conn:
            columns = {row["name"]: row for row in conn.execute("PRAGMA table_info(image_favorite)")}
            self.assertEqual(set(columns), {"image_id", "favorited_at"})
            self.assertEqual(columns["image_id"]["pk"], 1)
            self.assertEqual(columns["favorited_at"]["notnull"], 1)

    def test_deleting_a_photo_removes_its_favorite(self):
        self._photos([(1, 0, 0, None), (2, 0, 0, None)])
        favorites.set_favorites([1, 2], True)
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("DELETE FROM image WHERE id = 1")
        self.assertEqual(self._favorite_ids(), [2])

    def _duplicates(self, pairs):
        """Insert photo pairs of identical content, favorited as the pair describes."""
        self._photos([(image_id, 0, 0, None) for pair in pairs for image_id in pair[:2]])
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("DROP INDEX idx_image_content_hash")
            for index, (first, second, *_) in enumerate(pairs):
                conn.execute(
                    "UPDATE image SET content_hash = ? WHERE id IN (?, ?)",
                    (format(index + 1, "064x"), first, second),
                )
            for first, second, first_time, second_time in pairs:
                for image_id, favorited_at in ((first, first_time), (second, second_time)):
                    if favorited_at:
                        conn.execute("INSERT INTO image_favorite VALUES (?, ?)", (image_id, favorited_at))

    def test_duplicate_merge_keeps_the_favorite_of_either_copy(self):
        self._duplicates(
            [
                (1, 2, "2024-02-01", "2024-01-01"),  # both
                (3, 4, None, "2024-03-01"),  # only the duplicate
                (5, 6, "2024-04-01", None),  # only the canonical photo
                (7, 8, None, None),  # none
            ]
        )
        schema.init_db(scan_sources=False)
        with closing(schema.get_conn()) as conn:
            self.assertEqual({row[0] for row in conn.execute("SELECT id FROM image")}, {1, 3, 5, 7})
            self.assertEqual(
                {row[0]: row[1] for row in conn.execute("SELECT image_id, favorited_at FROM image_favorite")},
                {1: "2024-01-01", 3: "2024-03-01", 5: "2024-04-01"},
            )

    def test_merge_helper_is_idempotent_and_takes_the_earliest_time(self):
        self._photos([(1, 0, 0, None), (2, 0, 0, None)])
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("INSERT INTO image_favorite VALUES (2, '2023-01-01')")
            schema._merge_duplicate_favorites(conn.cursor(), 1, 2)
            schema._merge_duplicate_favorites(conn.cursor(), 1, 2)
            self.assertEqual(
                [
                    tuple(row)
                    for row in conn.execute("SELECT image_id, favorited_at FROM image_favorite ORDER BY image_id")
                ],
                [(1, "2023-01-01"), (2, "2023-01-01")],
            )

    def test_favorite_toggle_creates_no_shared_sync_outbox_entry(self):
        self._photos([(1, 0, 0, None), (2, 0, 0, None)])
        with closing(schema.get_conn()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            with conn:
                initialize_outbox(conn)
                register_scope(conn, "scope-a")
            conn.execute("BEGIN IMMEDIATE")
            with conn:
                conn.execute("UPDATE image SET raw_width = 1 WHERE id = 1")
            conn.execute("BEGIN")
            with conn:
                baseline = pending_changes(conn, "scope-a")
        self.assertEqual([item.image_id for item in baseline], [1])

        def outbox_state():
            with closing(schema.get_conn()) as conn:
                revision = conn.execute("SELECT revision FROM shared_sync_outbox_scope").fetchone()[0]
                dirty = [tuple(row) for row in conn.execute("SELECT * FROM shared_sync_dirty_image ORDER BY image_id")]
            return revision, dirty

        before = outbox_state()
        with patch.object(app.event_hub, "publish"):
            favorite_api.add_favorite(1)
            favorite_api.set_favorites(favorite_api._FavoritesBody(favorite=True, image_ids=[2]))
            favorite_api.remove_favorite(1)
            favorite_api.set_favorites(favorite_api._FavoritesBody(favorite=False, image_ids=[2]))
        self.assertEqual(outbox_state(), before)


class FavoriteCleanupTest(FavoritesTestCase):
    def _cleanup_review(self, cleanup, reason, **options):
        cleanup.start(reason, **options)
        worker = cleanup._worker
        if worker is not None:
            worker.join(3)
            self.assertFalse(worker.is_alive())
        state = cleanup.snapshot()
        self.assertIn(state["status"], ("completed", "failed"))
        return state

    def test_review_counts_favorites_and_detects_a_toggle_before_apply(self):
        # Both photos are missing on disk: nothing exists below self.root.
        self._photos([(1, 0, 0, None), (2, 0, 0, None)])
        favorites.set_favorites([1], True)
        cleanup = ImagePathCleanup(is_idle=lambda: True, check_delay_seconds=0)
        initial = self._cleanup_review(cleanup, "manual_review", generation=1)
        self.assertEqual(initial["review"]["photos"], 2)
        self.assertEqual(initial["review"]["favorites"], 1)

        favorites.set_favorites([2], True)
        stale = self._cleanup_review(cleanup, "manual", generation=1, review_token=initial["review"]["token"])
        self.assertEqual(stale["status"], "failed")
        self.assertEqual(self._favorite_ids(), [1, 2])
        with closing(schema.get_conn()) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM image").fetchone()[0], 2)

        latest = self._cleanup_review(cleanup, "manual_review", generation=1)
        self.assertEqual(latest["review"]["favorites"], 2)
        favorites.set_favorites([1], False)
        stale_again = self._cleanup_review(cleanup, "manual", generation=1, review_token=latest["review"]["token"])
        self.assertEqual(stale_again["status"], "failed")

        final = self._cleanup_review(cleanup, "manual_review", generation=1)
        self.assertEqual(final["review"]["favorites"], 1)
        applied = self._cleanup_review(cleanup, "manual", generation=1, review_token=final["review"]["token"])
        self.assertEqual(applied["removed_images"], 2)
        self.assertEqual(self._favorite_ids(), [])


class FavoriteJourneyTest(FavoritesTestCase):
    def _journey_photos(self, *, hidden_is_favorite):
        rows = [
            # id, latitude, longitude, captured_at, captured_at_utc
            (201, 0, 0, "2024-01-01T08:00:00", "2024-01-01T08:00:00+00:00"),
            (202, None, None, "2024-01-01T08:05:00", "2024-01-01T08:05:00+00:00"),
            (203, 0, 0, "2024-01-01T08:10:00", "2024-01-01T08:10:00+00:00"),
            (204, 0, 0, "2024-01-01T08:07:00", "2024-01-01T08:07:00+00:00"),
            (205, 1, 1, None, None),
            (206, 1, 1, None, None),
        ]
        with closing(schema.get_conn()) as conn, conn:
            for image_id, latitude, longitude, captured_at, utc in rows:
                conn.execute(
                    """INSERT INTO image(id, path, directory, filename, latitude, longitude, captured_at,
                                         captured_at_utc, capture_time_source)
                       VALUES (?, ?, '', '', ?, ?, ?, ?, ?)""",
                    (image_id, str(image_id), latitude, longitude, captured_at, utc, "gps_utc" if utc else None),
                )
        favorites.set_favorites([201, 202, 203, 206, *([204] if hidden_is_favorite else [])], True)

    def test_hidden_non_favorite_between_favorite_stops_blocks_location_inference(self):
        self._journey_photos(hidden_is_favorite=False)
        everything = get_journey()
        self.assertEqual(everything["inferred_location_count"], 1)
        filtered = get_journey(favorites_only=True)
        self.assertEqual([stop["image_ids"] for stop in filtered["stops"]], [[201, 203]])
        self.assertEqual(filtered["inferred_location_count"], 0)
        self.assertEqual(filtered["stops"][0]["inferred_image_ids"], [])
        self.assertEqual(filtered["photo_count"], 2)

        via_route = map_api.get_map_journey(
            from_date=None,
            to_date=None,
            west=None,
            east=None,
            south=None,
            north=None,
            detail="trip",
            album_id=None,
            favorites_only=True,
        )
        self.assertEqual(via_route, filtered)

    def test_visible_favorite_in_between_allows_inference(self):
        self._journey_photos(hidden_is_favorite=True)
        filtered = get_journey(favorites_only=True)
        self.assertEqual(filtered["inferred_location_count"], 1)
        self.assertEqual(filtered["stops"][0]["inferred_image_ids"], [202])

    def test_missing_time_count_honours_the_filter(self):
        self._journey_photos(hidden_is_favorite=False)
        self.assertEqual(get_journey()["missing_time_count"], 2)
        self.assertEqual(get_journey(favorites_only=True)["missing_time_count"], 1)


if __name__ == "__main__":
    unittest.main()
