import asyncio
import hashlib
import tempfile
import threading
import unittest
from collections import Counter
from contextlib import ExitStack, asynccontextmanager, closing
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException, Request
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from backend import app
from backend.api import library
from backend.db import schema
from backend.services import face_thumbnails, image_thumbnails
from backend.services.preview_cache import decode_verified_preview
from backend.services.preview_requests import PreviewBatch


class RegisteredPreviewConcurrencyTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        context = ExitStack()
        self.addCleanup(context.close)
        self.root = Path(context.enter_context(tempfile.TemporaryDirectory()))
        context.enter_context(patch.object(schema, "DB_PATH", str(self.root / "library.sqlite")))
        context.enter_context(patch.object(image_thumbnails, "get_data_root", return_value=self.root))
        context.enter_context(patch.object(face_thumbnails, "get_data_root", return_value=self.root))
        schema.init_db(recover=False, scan_sources=False)

        self.paths = {}
        self.hashes = {}
        self.boxes = {
            1: (32, 24, 305, 290),
            2: (430, 225, 160, 90),
            3: (2000, 2000, 20, 20),
        }
        with closing(schema.get_conn()) as conn, conn:
            for image_id, color in ((1, "red"), (2, "blue")):
                path = self.root / f"photo-{image_id}.png"
                with Image.new("RGB", (850, 620), color) as image:
                    image.paste("lime", (15, 20, 120, 310))
                    image.paste("orange", (420, 230, 610, 380))
                    exif = Image.Exif()
                    exif[274] = 7
                    image.save(path, exif=exif)
                self.paths[image_id] = path
                self.hashes[image_id] = hashlib.sha256(path.read_bytes()).hexdigest()
                conn.execute(
                    """INSERT INTO image (id,path,directory,filename,content_hash,raw_width,raw_height,exif_orientation)
                       VALUES (?,?,?,?,?,850,620,7)""",
                    (image_id, str(path), str(self.root), path.name, self.hashes[image_id]),
                )
                conn.execute(
                    "INSERT INTO image_location (image_id,path,directory,filename) VALUES (?,?,?,?)",
                    (image_id, str(path), str(self.root), path.name),
                )
            conn.executemany(
                "INSERT INTO face (id,image_id,bbox_x,bbox_y,bbox_w,bbox_h) VALUES (?,1,?,?,?,?)",
                [(face_id, *box) for face_id, box in self.boxes.items()],
            )

    @staticmethod
    def request(etag=None):
        headers = [] if etag is None else [(b"if-none-match", etag.encode("ascii"))]
        return Request({"type": "http", "headers": headers, "query_string": b""})

    def expected_previews(self):
        """Render reference bytes in a separate cache using the normal writers."""
        reference = self.root / "reference"
        previews = {}
        with (
            patch.object(image_thumbnails, "get_data_root", return_value=reference),
            patch.object(face_thumbnails, "get_data_root", return_value=reference),
        ):
            for image_id, path in self.paths.items():
                raw, (orientation, _, _) = decode_verified_preview(str(path), self.hashes[image_id])
                with raw:
                    previews[(image_id, False)] = image_thumbnails.write_image_thumbnail(
                        image_id,
                        self.hashes[image_id],
                        raw,
                        orientation,
                    )
                    if image_id == 1:
                        for face_id in (1, 2):
                            previews[(face_id, True)] = face_thumbnails.write_face_thumbnail(
                                face_id,
                                self.hashes[image_id],
                                self.boxes[face_id],
                                raw,
                                orientation,
                            )
        return previews

    def assert_preview(self, response, path):
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.media_type, "image/jpeg")
        self.assertEqual(response.body, path.read_bytes())
        self.assertEqual(response.headers["etag"], f'"{hashlib.sha256(path.name.encode()).hexdigest()}"')

    @asynccontextmanager
    async def blocked_decode(self, *, after_decode=False):
        loop = asyncio.get_running_loop()
        started = asyncio.Event()
        release = threading.Event()
        lock = threading.Lock()
        decoded = Counter()
        requests = []
        enrolled = asyncio.Queue()

        def wait_for_release():
            loop.call_soon_threadsafe(started.set)
            if not release.wait(7):
                raise AssertionError("The test did not release its source decode")

        def decode(path, content_hash):
            with lock:
                decoded[path] += 1
            blocked = Path(path) == self.paths[1]
            if blocked and not after_decode:
                wait_for_release()
            result = decode_verified_preview(path, content_hash)
            if blocked and after_decode:
                try:
                    wait_for_release()
                except BaseException:
                    result[0].close()
                    raise
            return result

        def spawn(preview_id, *, face=False):
            task = asyncio.create_task(app._serve_thumbnail(preview_id, self.request(), face=face))
            requests.append(task)
            return task

        add_to_batch = PreviewBatch.add

        def enroll(batch, request):
            result = add_to_batch(batch, request)
            if result is not None:
                enrolled.put_nowait(batch)
            return result

        async def wait_for_siblings(count):
            batches = [await asyncio.wait_for(enrolled.get(), 4) for _ in range(count)]
            self.assertTrue(all(batch is batches[0] for batch in batches))

        with (
            patch.object(app, "decode_verified_preview", side_effect=decode),
            patch.object(PreviewBatch, "add", new=enroll),
        ):
            try:
                yield started, release, decoded, spawn, wait_for_siblings
            finally:
                release.set()
                await asyncio.gather(*requests, return_exceptions=True)

    async def test_siblings_share_one_decode_while_an_unrelated_photo_finishes(self):
        expected = self.expected_previews()
        async with self.blocked_decode() as (started, release, decoded, spawn, wait_for_siblings):
            photo = spawn(1)
            await asyncio.wait_for(started.wait(), 4)
            siblings = [(1, True), (2, True), (1, True), (1, True), (1, False)]
            requests = [spawn(ident, face=face) for ident, face in siblings]
            await wait_for_siblings(1 + len(siblings))
            second = await asyncio.wait_for(spawn(2), 4)
            self.assert_preview(second, expected[(2, False)])
            self.assertFalse(photo.done())

            release.set()
            responses = await asyncio.gather(photo, *requests)
            for response, derivative in zip(responses, [(1, False), *siblings]):
                self.assert_preview(response, expected[derivative])

        self.assertEqual(decoded, {str(self.paths[1]): 1, str(self.paths[2]): 1})
        with patch.object(app, "_run_source_work", side_effect=AssertionError("warm cache touched the source")):
            actual = await app._serve_thumbnail(1, self.request(responses[0].headers["etag"]))
            self.assertEqual(actual.status_code, 304)

    async def test_cancelling_the_first_subscriber_keeps_siblings_and_duplicate_alive(self):
        expected = self.expected_previews()
        async with self.blocked_decode() as (started, release, decoded, spawn, wait_for_siblings):
            cancelled = spawn(1)
            await asyncio.wait_for(started.wait(), 4)
            duplicate = spawn(1)
            face = spawn(1, face=True)
            await wait_for_siblings(3)

            cancelled.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await cancelled
            release.set()
            self.assert_preview(await duplicate, expected[(1, False)])
            self.assert_preview(await face, expected[(1, True)])
        self.assertEqual(decoded, {str(self.paths[1]): 1})

    async def test_invalid_leading_crop_does_not_fail_the_rest_of_the_batch(self):
        expected = self.expected_previews()
        async with self.blocked_decode() as (started, release, decoded, spawn, wait_for_siblings):
            invalid = spawn(3, face=True)
            await asyncio.wait_for(started.wait(), 4)
            photo = spawn(1)
            face = spawn(2, face=True)
            await wait_for_siblings(3)
            release.set()
            with self.assertRaises(HTTPException) as raised:
                await invalid
            self.assertEqual(raised.exception.status_code, 422)
            self.assert_preview(await photo, expected[(1, False)])
            self.assert_preview(await face, expected[(2, True)])
        self.assertIsNone(face_thumbnails.get_cached_face_thumbnail(3, self.hashes[1], self.boxes[3]))
        self.assertEqual(decoded, {str(self.paths[1]): 1})

    async def test_timeout_detaches_the_batch_without_publishing_a_late_result(self):
        worker_finished = threading.Event()
        render = app._render_registered_previews

        def finish_signalled(*args):
            try:
                render(*args)
            finally:
                worker_finished.set()

        with (
            patch.object(app, "_SOURCE_TIMEOUT_SECONDS", 1),
            patch.object(app, "_render_registered_previews", new=finish_signalled),
        ):
            async with self.blocked_decode(after_decode=True) as (started, release, _, spawn, _):
                thumbnail = spawn(1)
                await asyncio.wait_for(started.wait(), 4)
                with self.assertRaises(HTTPException) as raised:
                    await thumbnail
                self.assertEqual(raised.exception.status_code, 503)
                self.assertEqual(raised.exception.headers["Retry-After"], "2")
                release.set()
                self.assertTrue(await asyncio.to_thread(worker_finished.wait, 4))

        self.assertIsNone(image_thumbnails.get_cached_image_thumbnail(1, self.hashes[1]))
        retried = await app._serve_thumbnail(1, self.request())
        self.assertEqual(retried.status_code, 200)

    async def test_cancelling_the_last_subscriber_keeps_the_source_worker_alive(self):
        worker_finished = threading.Event()
        workers = []
        render = app._render_registered_previews

        def finish_signalled(*args):
            workers.append(threading.current_thread())
            try:
                render(*args)
            finally:
                worker_finished.set()

        with patch.object(app, "_render_registered_previews", new=finish_signalled):
            async with self.blocked_decode(after_decode=True) as (started, release, _, spawn, _):
                thumbnail = spawn(1)
                await asyncio.wait_for(started.wait(), 4)
                thumbnail.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await thumbnail
                release.set()
                self.assertTrue(await asyncio.to_thread(worker_finished.wait, 4))

        # A cancelled coroutine must not terminate the shared thread after the
        # uninterruptible source call returns to the blocking worker.
        await asyncio.to_thread(workers[0].join, 0.25)
        self.assertTrue(workers[0].is_alive())
        self.assertIsNone(image_thumbnails.get_cached_image_thumbnail(1, self.hashes[1]))
        retried = await app._serve_thumbnail(1, self.request())
        self.assertEqual(retried.status_code, 200)

    async def test_alternate_verified_source_keeps_canonical_preview_identity(self):
        expected = self.expected_previews()
        copy = self.root / "alternate.png"
        with Image.open(self.paths[1]) as image:
            metadata = PngInfo()
            metadata.add_text("Description", "Alternate copy of the exact pixels")
            image.save(copy, pnginfo=metadata, exif=image.getexif())
        source_hash = hashlib.sha256(copy.read_bytes()).hexdigest()
        self.assertNotEqual(source_hash, self.hashes[1])
        with closing(schema.get_conn()) as conn, conn:
            conn.execute(
                "INSERT INTO image_location (image_id,path,directory,filename,content_hash) VALUES (1,?,?,?,?)",
                (str(copy), str(self.root), copy.name, source_hash),
            )
        self.paths[1].unlink()
        photo = await app._serve_thumbnail(1, self.request())
        self.assert_preview(photo, expected[(1, False)])
        self.assertIsNotNone(image_thumbnails.get_cached_image_thumbnail(1, self.hashes[1]))
        self.assertIsNone(image_thumbnails.get_cached_image_thumbnail(1, source_hash))

    async def test_old_content_is_never_published_when_image_changes_during_decode(self):
        async with self.blocked_decode(after_decode=True) as (started, release, _, spawn, _):
            thumbnail = spawn(1)
            await asyncio.wait_for(started.wait(), 4)
            with closing(schema.get_conn()) as conn, conn:
                conn.execute("UPDATE image SET content_hash = ? WHERE id = 1", ("a" * 64,))
            release.set()
            with self.assertRaises(HTTPException) as raised:
                await thumbnail
        self.assertEqual(raised.exception.status_code, 409)
        self.assertIsNone(image_thumbnails.get_cached_image_thumbnail(1, self.hashes[1]))

    async def test_old_face_box_is_never_published_when_face_changes_during_decode(self):
        expected = self.expected_previews()
        async with self.blocked_decode(after_decode=True) as (started, release, _, spawn, wait_for_siblings):
            thumbnail = spawn(1, face=True)
            await asyncio.wait_for(started.wait(), 4)
            sibling = spawn(2, face=True)
            await wait_for_siblings(2)
            with closing(schema.get_conn()) as conn, conn:
                conn.execute("UPDATE face SET bbox_x = 70 WHERE id = 1")
            release.set()
            with self.assertRaises(HTTPException) as raised:
                await thumbnail
            self.assert_preview(await sibling, expected[(2, True)])
        self.assertEqual(raised.exception.status_code, 409)
        self.assertIsNone(face_thumbnails.get_cached_face_thumbnail(1, self.hashes[1], self.boxes[1]))

    async def test_previous_library_does_not_publish_after_generation_changes(self):
        with patch.object(library, "generation", library.get_generation()):
            async with self.blocked_decode(after_decode=True) as (started, release, _, spawn, _):
                thumbnail = spawn(1)
                await asyncio.wait_for(started.wait(), 4)
                with library.state_lock:
                    library.generation += 1
                release.set()
                with self.assertRaises(HTTPException) as raised:
                    await thumbnail
        self.assertEqual(raised.exception.status_code, 409)
        self.assertIsNone(image_thumbnails.get_cached_image_thumbnail(1, self.hashes[1]))
