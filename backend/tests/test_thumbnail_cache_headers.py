import tempfile
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from backend import app
from backend.api import visual_search as visual_api
from backend.db import schema
from backend.services import albums, geo, storage
from backend.services.thumbnail_cache_headers import (
    IMMUTABLE,
    REVALIDATE,
    photo_thumbnail_cache_control,
    photo_thumbnail_version,
)


def _request(version=None, etag=None):
    return SimpleNamespace(
        headers={"if-none-match": etag} if etag else {},
        query_params={} if version is None else {"v": version},
    )


class PhotoThumbnailVersionTest(unittest.TestCase):
    def test_version_is_short_stable_and_follows_the_content(self):
        version = photo_thumbnail_version("a" * 64)
        self.assertRegex(version, r"^[0-9a-f]{16}$")
        self.assertEqual(photo_thumbnail_version("a" * 64), version)
        self.assertNotEqual(photo_thumbnail_version("b" * 64), version)
        self.assertIsNone(photo_thumbnail_version(None))
        self.assertIsNone(photo_thumbnail_version(""))

    def test_version_covers_the_rendering(self):
        current = photo_thumbnail_version("a" * 64)
        with patch("backend.services.thumbnail_cache_headers.PHOTO_THUMBNAIL_RENDER_TAG", "other-rendering"):
            self.assertNotEqual(photo_thumbnail_version("a" * 64), current)

    def test_only_the_current_version_is_cacheable(self):
        current = photo_thumbnail_version("a" * 64)
        self.assertEqual(photo_thumbnail_cache_control(_request(current), "a" * 64), IMMUTABLE)
        self.assertEqual(photo_thumbnail_cache_control(_request(), "a" * 64), REVALIDATE)
        self.assertEqual(photo_thumbnail_cache_control(_request("0" * 16), "a" * 64), REVALIDATE)
        self.assertEqual(photo_thumbnail_cache_control(_request(current), "b" * 64), REVALIDATE)
        self.assertEqual(photo_thumbnail_cache_control(_request(""), None), REVALIDATE)
        self.assertEqual(photo_thumbnail_cache_control(SimpleNamespace(headers={}), "a" * 64), REVALIDATE)


class ThumbnailEndpointCacheTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.thumbnail = Path(folder.name) / "thumbnails/images/0000/7-00000000000000000001.jpg"
        self.thumbnail.parent.mkdir(parents=True)
        with Image.new("RGB", (4, 4), "red") as preview:
            preview.save(self.thumbnail)
        self.source = {"image_id": 7, "content_hash": "a" * 64}
        for target, value in (
            ("get_image_preview_source", lambda _id: dict(self.source) if self.source else None),
            ("get_cached_image_thumbnail", lambda *_args: self.thumbnail),
            (
                "get_face_preview_source",
                lambda _id: {**self.source, "bbox_x": 0, "bbox_y": 0, "bbox_w": 2, "bbox_h": 2},
            ),
            ("get_cached_face_thumbnail", lambda *_args: self.thumbnail),
        ):
            patcher = patch.object(app, target, side_effect=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    async def test_matching_version_is_immutable_and_others_revalidate(self):
        current = photo_thumbnail_version("a" * 64)
        cached = await app.get_image_thumbnail(7, _request(current))
        self.assertEqual(cached.status_code, 200)
        self.assertEqual(cached.headers["cache-control"], "private, max-age=31536000, immutable")
        etag = cached.headers["etag"]
        for request in (_request(), _request("0" * 16)):
            response = await app.get_image_thumbnail(7, request)
            self.assertEqual(response.headers["cache-control"], "private, no-cache")
            self.assertEqual(response.headers["etag"], etag)

        validated = await app.get_image_thumbnail(7, _request(etag=etag))
        self.assertEqual((validated.status_code, validated.headers["cache-control"]), (304, "private, no-cache"))
        validated = await app.get_image_thumbnail(7, _request(current, etag))
        self.assertEqual((validated.status_code, validated.headers["cache-control"]), (304, IMMUTABLE))

    async def test_changed_content_needs_a_new_version(self):
        old = photo_thumbnail_version("a" * 64)
        self.source = {"image_id": 7, "content_hash": "b" * 64}
        stale = await app.get_image_thumbnail(7, _request(old))
        self.assertEqual(stale.headers["cache-control"], REVALIDATE)
        fresh = await app.get_image_thumbnail(7, _request(photo_thumbnail_version("b" * 64)))
        self.assertEqual(fresh.headers["cache-control"], IMMUTABLE)

    async def test_face_crops_are_immutable_only_under_the_current_media_token(self):
        async def token(**_kwargs):
            return "e.1.abc"

        with patch.object(app, "media_token", side_effect=token):
            self.source = {**self.source, "exif_orientation": 1, "raw_width": 10, "raw_height": 10}
            response = await app.api_face_crop(9, _request(photo_thumbnail_version("a" * 64)))
            self.assertEqual(response.headers["cache-control"], REVALIDATE)
            response = await app.api_face_crop(9, SimpleNamespace(headers={}, query_params={"m": "e.1.abc"}))
            self.assertEqual(response.headers["cache-control"], IMMUTABLE)
            response = await app.api_face_crop(9, SimpleNamespace(headers={}, query_params={"m": "e.0.abc"}))
            self.assertEqual(response.headers["cache-control"], REVALIDATE)


class ThumbnailVersionPayloadTest(unittest.TestCase):
    def test_photo_and_map_payloads_name_the_thumbnail_version(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(schema, "DB_PATH", str(Path(folder) / "library.sqlite")),
        ):
            storage.app_cache.clear()
            self.addCleanup(storage.app_cache.clear)
            schema.init_db()
            with closing(schema.get_conn()) as conn:
                for image_id, content_hash in ((1, "a" * 64), (2, None)):
                    values = (image_id, f"/photos/{image_id}.jpg", "/photos", f"{image_id}.jpg", content_hash)
                    conn.execute(
                        "INSERT INTO image(id,path,directory,filename,content_hash,latitude,longitude,"
                        "metadata_scanned_at) VALUES (?,?,?,?,?,50,8,'done')",
                        values,
                    )
                    conn.execute(
                        "INSERT INTO image_location(image_id,path,directory,filename,content_hash) VALUES (?,?,?,?,?)",
                        values,
                    )
                conn.commit()

            request = SimpleNamespace(headers={})
            self.assertEqual(app.api_image_detail(request, 1)["thumbnail_version"], photo_thumbnail_version("a" * 64))
            self.assertIsNone(app.api_image_detail(request, 2)["thumbnail_version"])
            items = {item["id"]: item for item in geo.list_map_images(-180, 180, -90, 90)["items"]}
            self.assertEqual(items[1]["thumbnail_version"], photo_thumbnail_version("a" * 64))
            self.assertIsNone(items[2]["thumbnail_version"])
            self.assertNotIn("content_hash", items[1])

    def _library(self, folder, photos):
        database = patch.object(schema, "DB_PATH", str(Path(folder) / "library.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        storage.app_cache.clear()
        self.addCleanup(storage.app_cache.clear)
        schema.init_db(scan_sources=False)
        with closing(schema.get_conn()) as conn, conn:
            for image_id, content_hash in photos:
                values = (image_id, f"/photos/{image_id}.jpg", "/photos", f"{image_id}.jpg", content_hash)
                conn.execute("INSERT INTO image(id,path,directory,filename,content_hash) VALUES (?,?,?,?,?)", values)
                conn.execute(
                    "INSERT INTO image_location(image_id,path,directory,filename,content_hash) VALUES (?,?,?,?,?)",
                    values,
                )

    def test_album_covers_name_the_cover_thumbnail_version(self):
        with tempfile.TemporaryDirectory() as folder:
            self._library(folder, ((1, "a" * 64), (2, None)))
            covered = albums.create_album("Urlaub", image_ids=[1, 2])
            self.assertEqual(
                (covered["cover_image_id"], covered["cover_thumbnail_version"]), (1, photo_thumbnail_version("a" * 64))
            )
            plain = albums.create_album("Ohne Hash", image_ids=[2])
            self.assertIsNone(plain["cover_thumbnail_version"])
            empty = albums.create_album("Leer")
            self.assertEqual((empty["cover_image_id"], empty["cover_thumbnail_version"]), (None, None))
            listed = {album["name"]: album for album in albums.list_albums()}
            self.assertEqual(listed["Urlaub"]["cover_thumbnail_version"], photo_thumbnail_version("a" * 64))
            self.assertNotIn("cover_content_hash", listed["Urlaub"])
            self.assertEqual(albums.update_album(plain["id"], {"cover_image_id": 2})["cover_thumbnail_version"], None)

    def test_restored_library_with_the_same_photo_id_gets_another_url(self):
        # After a restore or library switch the same id can name another photo: its content differs.
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            self._library(first, ((1, "a" * 64),))
            before = albums.create_album("A", image_ids=[1])["cover_thumbnail_version"]
            self._library(second, ((1, "b" * 64),))
            after = albums.create_album("A", image_ids=[1])["cover_thumbnail_version"]
            request = SimpleNamespace(headers={})
            self.assertNotEqual(before, after)
            self.assertEqual(app.api_image_detail(request, 1)["thumbnail_version"], after)
            self.assertEqual(photo_thumbnail_cache_control(_request(before), "b" * 64), REVALIDATE)

    def test_visual_and_content_search_results_name_the_thumbnail_version(self):
        with tempfile.TemporaryDirectory() as folder:
            self._library(folder, ((1, "a" * 64), (2, None)))

            class Service:
                @contextmanager
                def library_read(self, _generation):
                    with closing(schema.get_conn()) as conn:
                        yield conn

            result = visual_api._with_photo_names(
                Service(),
                {
                    "items": [
                        {"id": 1, "score": 0.9},
                        {"id": 2, "score": 0.8},
                        {"id": 3, "score": 0.7},
                    ]
                },
                app.library.get_generation(),
            )
            self.assertEqual(
                [(item["id"], item["filename"], item["thumbnail_version"]) for item in result["items"]],
                [(1, "1.jpg", photo_thumbnail_version("a" * 64)), (2, "2.jpg", None)],
            )


if __name__ == "__main__":
    unittest.main()
