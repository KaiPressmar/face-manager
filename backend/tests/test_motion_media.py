import base64
import hashlib
import os
import tempfile
import unittest
from contextlib import ExitStack, closing
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from fastapi.testclient import TestClient
from PIL import Image

from backend import app
from backend.db import schema
from backend.services.cache import app_cache
from backend.services.motion_export import create_motion_export


class MotionMediaTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(schema, "DB_PATH", str(self.root / "library.sqlite")))
        stack.enter_context(patch.dict(os.environ, {"FACE_MANAGER_DATA_DIR": str(self.root)}))
        schema.init_db(scan_sources=False)
        app_cache.clear()
        self.addCleanup(app_cache.clear)
        self.client = TestClient(app.app)
        self.addCleanup(self.client.close)

    def register(self, path, media_type, duration=None):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        with closing(schema.get_conn()) as conn, conn:
            row = conn.execute(
                """INSERT INTO image(path, directory, filename, content_hash, processed_at, media_type, duration_ms,
                                     raw_width, raw_height, exif_orientation)
                   VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP, ?, ?, 64, 48, 1)""",
                (str(path), str(self.root), path.name, digest, media_type, duration),
            )
            conn.execute(
                """INSERT INTO image_location(image_id, path, directory, filename, content_hash, created_at)
                   VALUES (?, ?, ?, ?, ?, '2026-10-12T10:00:00')""",
                (row.lastrowid, str(path), str(self.root), path.name, digest),
            )
            return row.lastrowid

    def test_video_is_listed_playable_and_cropped_at_the_face_timestamp(self):
        path = self.root / "clip.mp4"
        writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 4, (64, 48))
        if not writer.isOpened():
            self.skipTest("Test video encoder unavailable")
        try:
            for color in [(0, 0, 255)] * 4 + [(255, 0, 0)] * 4:
                writer.write(np.full((48, 64, 3), color, dtype=np.uint8))
        finally:
            writer.release()
        video = self.register(path, "video", 2000)
        with closing(schema.get_conn()) as conn, conn:
            face = conn.execute(
                """INSERT INTO face(image_id, bbox_x, bbox_y, bbox_w, bbox_h, video_time_ms)
                   VALUES (?, 4, 4, 28, 24, 1250)""",
                (video,),
            ).lastrowid

        still = self.root / "still.png"
        with Image.new("RGB", (64, 48), "white") as image:
            image.save(still)
        photo = self.register(still, "photo")

        for kind, expected in (("video", video), ("photo", photo)):
            parameters = {"all_photos": "true", "media_type": kind}
            page = self.client.get("/api/images", params=parameters).json()
            self.assertEqual([item["id"] for item in page["items"]], [expected])
            timeline = self.client.get("/api/images/timeline", params=parameters).json()
            self.assertEqual(timeline["total"], 1)

        detail = self.client.get(f"/api/images/{video}/detail").json()
        self.assertEqual((detail["media_type"], detail["duration_ms"]), ("video", 2000))
        self.assertEqual(detail["faces"][0]["video_time_ms"], 1250)
        stream = self.client.get(f"/api/images/{video}/file", headers={"Range": "bytes=0-63"})
        self.assertEqual(stream.status_code, 206)
        self.assertEqual(stream.headers["content-type"], "video/mp4")
        self.assertEqual(stream.content, path.read_bytes()[:64])

        frame = self.client.get(f"/api/images/{video}/frame?time_ms=1000&step=1")
        self.assertEqual(frame.status_code, 200, frame.text[:120] if frame.status_code != 200 else "")
        self.assertEqual(frame.headers["x-frame-time-ms"], "1250")
        with Image.open(BytesIO(frame.content)) as pixels:
            self.assertEqual(pixels.size, (64, 48))
            self.assertGreater(pixels.getpixel((20, 20))[2], 200)

        for route, color_channel in ((f"/api/images/{video}/thumbnail", 0), (f"/api/faces/{face}/crop", 2)):
            response = self.client.get(route)
            self.assertEqual(response.status_code, 200)
            with Image.open(BytesIO(response.content)) as pixels:
                self.assertGreater(pixels.getpixel((10, 10))[color_channel], 200)

    def test_gif_has_an_exact_timeline_and_can_be_exported_without_losing_alpha(self):
        path = self.root / "animation.gif"
        with Image.new("RGBA", (64, 48)) as first, Image.new("RGBA", (64, 48)) as second:
            first.paste("red", (0, 0, 32, 48))
            second.paste("blue", (32, 0, 64, 48))
            first.save(path, save_all=True, append_images=[second], duration=[100, 200], disposal=2)
        media_id = self.register(path, "animated_gif")
        metadata = self.client.get(f"/api/images/{media_id}/media").json()
        self.assertEqual(metadata["duration_ms"], 300)
        self.assertEqual(metadata["frame_times_ms"], [0, 100])
        frame = self.client.get(f"/api/images/{media_id}/frame?time_ms=170")
        self.assertEqual(frame.status_code, 200)
        self.assertEqual(frame.headers["x-frame-time-ms"], "100")
        with Image.open(BytesIO(frame.content)) as pixels:
            self.assertEqual(pixels.mode, "RGBA")
            self.assertEqual(pixels.getpixel((20, 20))[3], 0)

        still = self.root / "still.gif"
        with Image.new("RGB", (64, 48), "white") as photo:
            photo.save(still)
        still_id = self.register(still, "photo")
        self.assertEqual(self.client.get(f"/api/images/{still_id}/media").json()["media_type"], "photo")

    def test_native_export_uses_the_selected_destination_and_respects_cancellation(self):
        destination = self.root / "Einzelbild.png"
        suggested = []

        def choose(name, file_type):
            suggested.append((name, file_type))
            return str(destination)

        save = create_motion_export(choose, lambda _name: False)
        with Image.new("RGB", (64, 48), "red") as image, BytesIO() as data:
            image.save(data, "PNG")
            png = data.getvalue()
        encoded = base64.b64encode(png).decode("ascii")
        self.assertEqual(save("../clip-0-01.250.png", encoded), {"status": "saved"})
        self.assertEqual(suggested, [("clip-0-01.250.png", "PNG (*.png)")])
        self.assertEqual(destination.read_bytes(), png)
        self.assertEqual(save("another.png", encoded), {"status": "cancelled"})
        self.assertEqual(save("bad.png", "invalid")["status"], "error")
