"""Library media revision: face crop caching and every change that must end it (#317)."""

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.testclient import TestClient
from PIL import Image

from backend import app
from backend.api.media_revision_header import MediaRevisionHeaderMiddleware, install_media_revision_header
from backend.db import migrations, schema
from backend.services import library_epoch, media_revision, storage
from backend.services.media_revision import (
    MEDIA_REVISION_HEADER,
    crop_cache_control,
    current_media_token,
    forget_media_token,
)
from backend.services.thumbnail_cache_headers import IMMUTABLE, REVALIDATE


def _request(token=None, etag=None):
    return SimpleNamespace(
        headers={"if-none-match": etag} if etag else {},
        query_params={} if token is None else {"m": token},
    )


class MediaRevisionLibraryCase(unittest.IsolatedAsyncioTestCase):
    """A real library with two registered photos and three faces."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.db_path = self.root / "library.sqlite"
        database = patch.object(schema, "DB_PATH", str(self.db_path))
        database.start()
        self.addCleanup(database.stop)
        storage.app_cache.clear()
        self.addCleanup(storage.app_cache.clear)
        forget_media_token()
        self.addCleanup(forget_media_token)
        schema.init_db(scan_sources=False)
        self.sql("""
            INSERT INTO image(id, path, directory, filename, content_hash, exif_orientation, raw_width, raw_height)
            VALUES (1, '/p/a.jpg', '/p', 'a.jpg', 'hash-a', 1, 100, 80),
                   (2, '/p/b.jpg', '/p', 'b.jpg', 'hash-b', 1, 100, 80),
                   (3, '/p/c.jpg', '/p', 'c.jpg', NULL, NULL, NULL, NULL);
            INSERT INTO cluster(id, label) VALUES (1, 'G');
            INSERT INTO face(id, image_id, bbox_x, bbox_y, bbox_w, bbox_h, cluster_id)
            VALUES (1, 1, 10, 10, 20, 20, 1), (2, 1, 50, 10, 20, 20, 1), (3, 2, 10, 10, 20, 20, 1);
        """)
        crop = self.root / "thumbnails/faces/0000/1-000000000000000000000001.jpg"
        crop.parent.mkdir(parents=True)
        with Image.new("RGB", (4, 4), "red") as preview:
            preview.save(crop)
        cached = patch.object(app, "get_cached_face_thumbnail", side_effect=lambda *_args, **_kw: crop)
        cached.start()
        self.addCleanup(cached.stop)

    def sql(self, script, params=None):
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("PRAGMA foreign_keys = ON")
            if params is None:
                conn.executescript(script)
            else:
                conn.execute(script, params)

    def revision(self):
        with closing(sqlite3.connect(self.db_path)) as conn:
            return media_revision.read_media_revision(conn)

    def token(self):
        return current_media_token(max_age=0)

    async def crop_cache(self, face_id, token):
        response = await app.api_face_crop(face_id, _request(token))
        return response.headers["cache-control"]

    async def assert_change_ends_cached_crops(self, change, face_id=1):
        before = self.token()
        self.assertIsNotNone(before)
        self.assertEqual(await self.crop_cache(face_id, before), IMMUTABLE)
        change()
        after = self.token()
        self.assertNotEqual(after, before)
        self.assertEqual(await self.crop_cache(face_id, before), REVALIDATE, "stale token must revalidate")
        self.assertEqual(await self.crop_cache(face_id, after), IMMUTABLE)
        return before, after

    async def assert_change_keeps_token(self, change):
        before = self.token()
        change()
        self.assertEqual(self.token(), before)
        self.assertEqual(await self.crop_cache(1, before), IMMUTABLE)


class MediaRevisionSchemaTest(MediaRevisionLibraryCase):
    async def test_new_library_has_the_counter_and_its_triggers(self):
        self.assertEqual(self.revision(), 1)
        with closing(sqlite3.connect(self.db_path)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], migrations.SCHEMA_VERSION)
            triggers = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'trigger' AND name GLOB 'media_revision_*'"
                )
            }
        self.assertEqual(triggers, {name for name, _ in migrations.MEDIA_REVISION_TRIGGERS})

    async def test_version_seven_library_gains_the_counter_once(self):
        self.sql("""
            DROP TRIGGER media_revision_face_box; DROP TRIGGER media_revision_face_delete;
            DROP TRIGGER media_revision_manual_face; DROP TRIGGER media_revision_image;
            DROP TABLE media_revision; PRAGMA user_version = 7;
        """)
        self.assertIsNone(self.token(), "no token without the counter")
        schema.init_db(scan_sources=False)
        self.assertEqual(self.revision(), 1)
        self.sql("UPDATE face SET bbox_x = 11 WHERE id = 1")
        schema.init_db(scan_sources=False)
        self.assertEqual(self.revision(), 2, "a second start must not reset the counter")

    async def test_token_names_epoch_counter_and_renderer(self):
        token = self.token()
        epoch = library_epoch.get_library_epoch()
        self.assertTrue(token.startswith(f"{epoch[:8]}.1."))
        with patch.object(media_revision, "CROP_RENDER_TAG", "other-renderer"):
            self.assertNotEqual(self.token(), token)


class MediaRevisionMutationTest(MediaRevisionLibraryCase):
    """One test per change that alters an existing crop or the face-to-photo mapping."""

    async def test_face_box_edit(self):
        # Box rewrites happen through shared-library sync and archive repair.
        await self.assert_change_ends_cached_crops(lambda: self.sql("UPDATE face SET bbox_w = 30 WHERE id = 1"))

    async def test_face_moved_to_another_photo(self):
        # Duplicate photo merges move faces to the canonical photo.
        await self.assert_change_ends_cached_crops(lambda: self.sql("UPDATE face SET image_id = 2 WHERE id = 1"))

    async def test_manual_face_add(self):
        def mark():
            face_id, _ = storage.create_manual_face(1, "hash-a", (1, 100, 80), (70, 50, 20, 20), "Mira")
            self.assertGreater(face_id, 3)

        await self.assert_change_ends_cached_crops(mark)

    async def test_face_delete(self):
        await self.assert_change_ends_cached_crops(lambda: self.sql("DELETE FROM face WHERE id = 2"))

    async def test_photo_delete_removes_its_faces(self):
        await self.assert_change_ends_cached_crops(lambda: storage.delete_image(2))

    async def test_redetection(self):
        def redetect():
            self.sql("""DELETE FROM face WHERE image_id = 1 AND is_manual = 0;
                        INSERT INTO face(image_id, bbox_x, bbox_y, bbox_w, bbox_h) VALUES (1, 12, 12, 18, 18);""")

        await self.assert_change_ends_cached_crops(redetect, face_id=3)

    async def test_reused_face_id(self):
        def reuse():
            self.sql("DELETE FROM face WHERE id = 3")
            self.sql("DELETE FROM sqlite_sequence WHERE name = 'face'")
            self.sql("INSERT INTO face(id, image_id, bbox_x, bbox_y, bbox_w, bbox_h) VALUES (3, 1, 70, 40, 20, 20)")

        await self.assert_change_ends_cached_crops(reuse, face_id=3)

    async def test_photo_content_change(self):
        await self.assert_change_ends_cached_crops(
            lambda: self.sql("UPDATE image SET content_hash = 'hash-a2' WHERE id = 1")
        )

    async def test_photo_rotation(self):
        await self.assert_change_ends_cached_crops(
            lambda: self.sql("UPDATE image SET exif_orientation = 6 WHERE id = 1")
        )

    async def test_photo_raw_size_change(self):
        await self.assert_change_ends_cached_crops(
            lambda: self.sql("UPDATE image SET raw_width = 200, raw_height = 160 WHERE id = 2")
        )

    async def test_restore_or_library_switch(self):
        before, after = await self.assert_change_ends_cached_crops(library_epoch.invalidate_library_epoch)
        self.assertEqual(before.split(".")[1:], after.split(".")[1:], "only the epoch distinguishes the libraries")

    async def test_restored_backup_with_an_equal_counter(self):
        old = self.token()
        backup = self.root / "backup.sqlite"
        with closing(sqlite3.connect(self.db_path)) as source, closing(sqlite3.connect(backup)) as target:
            source.backup(target)
        self.sql("UPDATE face SET bbox_x = 11 WHERE id = 1")
        self.assertNotEqual(self.token(), old)
        # Restore the older backup: the counter goes back, the epoch does not.
        library_epoch.invalidate_library_epoch()
        backup.replace(self.db_path)
        restored = self.token()
        self.assertEqual(self.revision(), 1)
        self.assertNotEqual(restored, old)
        self.assertEqual(await self.crop_cache(1, old), REVALIDATE)

    async def test_app_restart(self):
        def restart():
            with patch.object(library_epoch, "_epoch", "f" * 32):
                self.restarted = self.token()

        before = self.token()
        restart()
        self.assertNotEqual(self.restarted, before)


class MediaRevisionUnchangedTest(MediaRevisionLibraryCase):
    async def test_new_detections_assignments_and_reviews_keep_the_token(self):
        await self.assert_change_keeps_token(
            lambda: self.sql("""
            INSERT INTO face(image_id, bbox_x, bbox_y, bbox_w, bbox_h) VALUES (2, 60, 10, 20, 20);
            INSERT INTO cluster(id, label) VALUES (2, 'H');
            UPDATE face SET cluster_id = 2 WHERE id = 2;
            UPDATE face SET review_status = 'not_face' WHERE id = 3;
            UPDATE face SET bbox_x = 10 WHERE id = 1;
        """)
        )

    async def test_first_hash_and_geometry_of_a_photo_keep_the_token(self):
        await self.assert_change_keeps_token(
            lambda: self.sql(
                "UPDATE image SET content_hash = 'hash-c', exif_orientation = 1, raw_width = 9, raw_height = 9 WHERE id = 3"
            )
        )


class CropCacheControlTest(MediaRevisionLibraryCase):
    async def test_only_the_current_token_with_stored_content_is_immutable(self):
        token = self.token()
        self.assertEqual(crop_cache_control(_request(token), token, "hash", False), IMMUTABLE)
        self.assertEqual(crop_cache_control(_request(), token, "hash", False), REVALIDATE)
        self.assertEqual(crop_cache_control(_request("x"), token, "hash", False), REVALIDATE)
        self.assertEqual(crop_cache_control(_request(token), None, "hash", False), REVALIDATE)
        self.assertEqual(crop_cache_control(_request(token), token, None, False), REVALIDATE)
        self.assertEqual(crop_cache_control(_request(token), token, "hash", True), REVALIDATE)
        self.assertEqual(crop_cache_control(SimpleNamespace(headers={}), token, "hash", False), REVALIDATE)

    async def test_endpoint_keeps_etag_validation(self):
        token = self.token()
        fresh = await app.api_face_crop(1, _request(token))
        self.assertEqual((fresh.status_code, fresh.headers["cache-control"]), (200, IMMUTABLE))
        etag = fresh.headers["etag"]
        validated = await app.api_face_crop(1, _request(token, etag))
        self.assertEqual((validated.status_code, validated.headers["cache-control"]), (304, IMMUTABLE))
        validated = await app.api_face_crop(1, _request("stale", etag))
        self.assertEqual((validated.status_code, validated.headers["cache-control"]), (304, REVALIDATE))
        missing = await app.api_face_crop(1, _request())
        self.assertEqual(missing.headers["cache-control"], REVALIDATE)

    async def test_photo_without_stored_geometry_revalidates(self):
        self.sql("""UPDATE image SET content_hash = 'hash-c' WHERE id = 3;
                    INSERT INTO face(id, image_id, bbox_x, bbox_y, bbox_w, bbox_h) VALUES (9, 3, 1, 1, 5, 5);""")
        self.assertEqual(await self.crop_cache(9, self.token()), REVALIDATE)

    async def test_token_is_read_before_the_face_row(self):
        calls = []
        real_source = app.get_face_preview_source

        async def token():
            calls.append("token")
            return "t"

        def source(face_id):
            calls.append("source")
            return real_source(face_id)

        with (
            patch.object(app, "media_token", side_effect=token),
            patch.object(app, "get_face_preview_source", side_effect=source),
        ):
            response = await app.api_face_crop(1, _request("t"))
        self.assertEqual(calls, ["token", "source"])
        self.assertEqual(response.headers["cache-control"], IMMUTABLE)

    async def test_photo_thumbnails_need_no_token(self):
        with (
            patch.object(app, "media_token") as token,
            patch.object(app, "get_cached_image_thumbnail", side_effect=lambda *_a: app.get_cached_face_thumbnail()),
        ):
            await app.get_image_thumbnail(1, _request())
        token.assert_not_called()


class MediaTokenCacheTest(MediaRevisionLibraryCase):
    async def test_cached_token_is_reused_and_refreshed_after_the_limit(self):
        first = current_media_token()
        self.sql("UPDATE face SET bbox_x = 11 WHERE id = 1")
        with patch.object(media_revision, "_open_existing_library", side_effect=AssertionError("no query")):
            self.assertEqual(current_media_token(), first)
            self.assertEqual(await media_revision.media_token(), first)
        self.assertNotEqual(await media_revision.media_token(fresh=True), first)
        self.assertEqual(current_media_token(), self.token())

    async def test_epoch_change_skips_the_cache(self):
        first = current_media_token()
        library_epoch.invalidate_library_epoch()
        self.assertNotEqual(current_media_token(), first)

    async def test_unreadable_library_gives_no_token_and_creates_nothing(self):
        with patch.object(schema, "DB_PATH", str(self.root / "missing" / "library.sqlite")):
            forget_media_token()
            self.assertIsNone(current_media_token(max_age=0))
        self.assertFalse((self.root / "missing").exists())


def _header_app(read_token):
    application = FastAPI()
    install_media_revision_header(application, read_token=read_token)

    @application.get("/api/items")
    def items():
        return {"items": []}

    @application.post("/api/items")
    def change():
        return {"ok": True}

    @application.get("/api/events")
    def events():
        return StreamingResponse(iter(["data: {}\n\n"]), media_type="text/event-stream")

    @application.get("/api/faces/1/crop")
    def crop():
        return Response(b"jpeg", media_type="image/jpeg")

    @application.get("/outside")
    def outside():
        return JSONResponse({})

    return application


class MediaRevisionHeaderTest(unittest.TestCase):
    def test_json_api_responses_name_the_token_and_writes_read_it_fresh(self):
        reads = []

        async def read_token(*, fresh=False):
            reads.append(fresh)
            return "e.2.abc"

        client = TestClient(_header_app(read_token))
        self.assertEqual(client.get("/api/items").headers[MEDIA_REVISION_HEADER], "e.2.abc")
        self.assertEqual(client.post("/api/items").headers[MEDIA_REVISION_HEADER], "e.2.abc")
        self.assertEqual(reads, [False, True])
        for path in ("/api/events", "/api/faces/1/crop", "/outside"):
            self.assertNotIn(MEDIA_REVISION_HEADER, client.get(path).headers, path)
        self.assertEqual(reads, [False, True])

    def test_unknown_or_failing_token_leaves_the_response_alone(self):
        async def missing(*, fresh=False):
            return None

        async def failing(*, fresh=False):
            raise sqlite3.OperationalError("database is locked")

        for read_token in (missing, failing):
            response = TestClient(_header_app(read_token)).get("/api/items")
            self.assertEqual(response.status_code, 200)
            self.assertNotIn(MEDIA_REVISION_HEADER, response.headers)

    def test_app_installs_the_middleware_and_exposes_the_header(self):
        self.assertTrue(any(entry.cls is MediaRevisionHeaderMiddleware for entry in app.app.user_middleware))
        cors = next(entry for entry in app.app.user_middleware if entry.cls.__name__ == "CORSMiddleware")
        self.assertIn(MEDIA_REVISION_HEADER, cors.kwargs["expose_headers"])


if __name__ == "__main__":
    unittest.main()
