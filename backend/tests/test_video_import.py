import os
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import numpy as np
from PIL import Image

from backend.db import schema
from backend.models.clustering import _photo_keys
from backend.services.capture_evidence import capture_evidence, distinct_capture_indexes
from backend.services.decode_workers import DecodeWorkerCrashed
from backend.services.embedding_refresh import EmbeddingRefresh
from backend.services.face_model_setup import FaceModelUnavailable
from backend.services.face_thumbnails import face_preview_content_version, get_cached_face_thumbnail
from backend.services.image_thumbnails import get_cached_image_thumbnail
from backend.services.import_queue import ImportJob, ImportJobRepository
from backend.services.person_suggestions import PersonSuggestionPhotoConflict, _validate_proposal_photo_choices
from backend.services.pipeline import ImportFaceAnalysisPending, ImportProcessor, ImportResources
from backend.services.video_import import sample_video_faces

BOX = (8, 8, 32, 32)
EMBEDDING = np.eye(1, 512, dtype=np.float32)[0]


class VideoImportTest(unittest.TestCase):
    def test_import_continues_after_a_video_decoder_worker_ends(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            source.mkdir()
            failed = source / "01-clip.mp4"
            failed.write_bytes(b"fixture for an interrupted video decode")
            with Image.new("RGB", (16, 16), "red") as photo:
                photo.save(source / "02-photo.jpg")

            resources = Mock()
            resources.get_model.return_value.detect_and_embed.return_value = []
            updates = []
            with (
                patch.object(schema, "DB_PATH", str(root / "library.sqlite")),
                patch.dict(os.environ, {"FACE_MANAGER_DATA_DIR": str(root)}),
                patch("backend.services.pipeline.open_import_video", side_effect=DecodeWorkerCrashed(str(failed))),
            ):
                schema.init_db(scan_sources=False)
                ImportProcessor(resources).process(str(source), updates.append, threading.Event())
                with closing(schema.get_conn()) as conn:
                    self.assertEqual(
                        [row["filename"] for row in conn.execute("SELECT filename FROM image")],
                        ["02-photo.jpg"],
                    )
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM import_inflight").fetchone()[0], 0)
            self.assertIn(
                {"path": str(failed), "kind": "analysis_interrupted"},
                [update["issue"] for update in updates if "issue" in update],
            )

    def test_only_animated_gifs_receive_the_animation_marker(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            source.mkdir()
            with Image.new("RGB", (16, 16), "red") as first, Image.new("RGB", (16, 16), "green") as second:
                first.save(source / "still.gif")
                first.save(source / "loop.GIF", save_all=True, append_images=[second], duration=100)
            resources = Mock()
            resources.get_model.return_value.detect_and_embed.return_value = []
            with (
                patch.object(schema, "DB_PATH", str(root / "library.sqlite")),
                patch.dict(os.environ, {"FACE_MANAGER_DATA_DIR": str(root)}),
            ):
                schema.init_db(scan_sources=False)
                ImportProcessor(resources).process(str(source), lambda _: None, threading.Event())
                with closing(schema.get_conn()) as conn:
                    rows = dict(conn.execute("SELECT filename, media_type FROM image"))
        self.assertEqual(rows, {"still.gif": "photo", "loop.GIF": "animated_gif"})

    def test_import_defers_and_resumes_analysis_with_verified_timed_face_crops(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            source.mkdir()
            path = source / "clip.MP4"
            writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 4, (64, 48))
            try:
                self.assertTrue(writer.isOpened())
                writer.write(np.zeros((48, 64, 3), dtype=np.uint8))
                for _ in range(11):
                    writer.write(np.full((48, 64, 3), (0, 0, 220), dtype=np.uint8))
            finally:
                writer.release()
            original = path.read_bytes()

            model = Mock()
            model.detect_and_embed.side_effect = lambda pixels: (
                [{"bbox": BOX, "embedding": EMBEDDING}] if int(pixels[20, 20, 0]) > 120 else []
            )
            resources = ImportResources()
            processor = ImportProcessor(resources)
            job_id = "video-import-test"
            with (
                patch.object(schema, "DB_PATH", str(root / "library.sqlite")),
                patch.dict(os.environ, {"FACE_MANAGER_DATA_DIR": str(root)}),
            ):
                schema.init_db(scan_sources=False)
                ImportJobRepository().insert(ImportJob(job_id, str(source)))
                with patch.object(resources, "get_model", side_effect=FaceModelUnavailable()):
                    with self.assertRaises(ImportFaceAnalysisPending):
                        processor.process(str(source), lambda _: None, threading.Event(), import_job_id=job_id)

                with closing(schema.get_conn()) as conn:
                    image = conn.execute(
                        """SELECT i.id, i.content_hash, i.media_type, i.duration_ms, i.raw_width, i.raw_height
                           FROM image i JOIN pending_face_analysis pa ON pa.image_id = i.id"""
                    ).fetchone()
                    self.assertIsNotNone(image)
                    self.assertEqual(tuple(image)[2:], ("video", 3000, 64, 48))
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM face").fetchone()[0], 0)
                thumb = get_cached_image_thumbnail(image["id"], image["content_hash"])
                with Image.open(thumb) as poster:
                    self.assertLess(max(poster.getpixel((20, 20))), 25)

                with patch.object(resources, "get_model", return_value=model):
                    processor.process(
                        str(source),
                        lambda _: None,
                        threading.Event(),
                        import_job_id=job_id,
                        pending_analysis_only=True,
                    )

                with closing(schema.get_conn()) as conn:
                    face_rows = conn.execute("SELECT id, image_id, video_time_ms FROM face").fetchall()
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM pending_face_analysis").fetchone()[0], 0)
                self.assertEqual(len(face_rows), 1)
                face_id, image_id, timestamp = tuple(face_rows[0])
                self.assertEqual(image_id, image["id"])
                self.assertGreater(timestamp, 0)
                self.assertLess(timestamp, image["duration_ms"])
                crop_path = get_cached_face_thumbnail(
                    face_id, face_preview_content_version(image["content_hash"], timestamp), BOX
                )
                with Image.open(crop_path) as crop:
                    red, green, blue = crop.getpixel((crop.width // 2, crop.height // 2))
                    self.assertGreater(red, 180)
                    self.assertLess(max(green, blue), 25)

                # Another discovery pass uses the registered content and never repeats inference.
                with patch.object(resources, "get_model", side_effect=AssertionError("repeated analysis")):
                    processor.process(str(source), lambda _: None, threading.Event())
                self.assertEqual(path.read_bytes(), original)

                with closing(schema.get_conn()) as conn, conn:
                    conn.execute("UPDATE face SET embedding_space = 'old-model' WHERE id = ?", (face_id,))
                refresh = EmbeddingRefresh(
                    get_model=lambda: model,
                    generation=lambda expected=None: expected,
                    write_lock=threading.RLock(),
                )
                state = SimpleNamespace(model=model, space="new-model")
                self.assertEqual(refresh._refresh_image(state, image_id, 0), 1)
                with closing(schema.get_conn()) as conn:
                    refreshed = conn.execute(
                        "SELECT embedding_space, video_time_ms FROM face WHERE id = ?", (face_id,)
                    ).fetchone()
                self.assertEqual(tuple(refreshed), ("new-model", timestamp))

    def test_consecutive_faces_collapse_but_a_new_appearance_can_be_reviewed(self):
        frames = [
            SimpleNamespace(timestamp_ms=index * 1000, pixels=np.zeros((48, 64, 3), dtype=np.uint8))
            for index in range(4)
        ]
        video = SimpleNamespace(sample_frames=lambda: iter(frames))
        model = Mock()
        face = {"bbox": BOX, "embedding": EMBEDDING}
        model.detect_and_embed.side_effect = [[face], [face], [], [face]]
        result = sample_video_faces(video, model, lambda: None)
        self.assertEqual([entry["video_time_ms"] for entry in result], [0, 3000])

    def test_video_frames_share_capture_evidence_but_only_conflict_at_the_same_time(self):
        image = {"image_id": 1, "content_hash": "clip", "visual_hash": None}
        first = capture_evidence({**image, "video_time_ms": 0})
        second = capture_evidence({**image, "video_time_ms": 500})
        self.assertEqual(list(distinct_capture_indexes((first, second))), [0])
        self.assertFalse(set(_photo_keys(1, first, BOX)) & set(_photo_keys(1, second, BOX)))

        with tempfile.TemporaryDirectory() as directory:
            with patch.object(schema, "DB_PATH", str(Path(directory) / "library.sqlite")):
                schema.init_db(scan_sources=False)
                with closing(schema.get_conn()) as conn, conn:
                    conn.execute(
                        """INSERT INTO image(id, path, directory, filename, content_hash, media_type)
                           VALUES (1, '/clip.mp4', '/', 'clip.mp4', 'clip', 'video')"""
                    )
                    conn.executemany(
                        """INSERT INTO face(id, image_id, bbox_x, bbox_y, bbox_w, bbox_h, video_time_ms)
                           VALUES (?, 1, ?, 0, 20, 20, ?)""",
                        [(1, 0, 0), (2, 40, 500)],
                    )
                    proposal = (
                        """SELECT f.*, i.content_hash, i.visual_hash FROM face f JOIN image i ON i.id = f.image_id"""
                    )
                    selected = [(1, row) for row in conn.execute(proposal)]
                    _validate_proposal_photo_choices(conn, selected)
                    conn.execute("UPDATE face SET video_time_ms = 0 WHERE id = 2")
                    same_frame = [(1, row) for row in conn.execute(proposal)]
                    with self.assertRaises(PersonSuggestionPhotoConflict):
                        _validate_proposal_photo_choices(conn, same_frame)
