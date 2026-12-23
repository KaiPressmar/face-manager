import sys
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image

from backend.services import decode_workers
from backend.services.video_decode import GifReader, VideoReader, _validate_video_header


class VideoDecodeTest(unittest.TestCase):
    def test_video_helper_exit_is_bounded_and_other_reads_survive(self):
        project = Path(__file__).resolve().parents[2]
        command = [sys.executable, "-E", "-s", "-m", "backend.tests.video_worker_faults"]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "clip.mp4"
            writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 4, (64, 48))
            self.assertTrue(writer.isOpened())
            try:
                for _ in range(4):
                    writer.write(np.zeros((48, 64, 3), dtype=np.uint8))
            finally:
                writer.release()

            with patch.object(decode_workers, "_worker_command", return_value=(command, {"cwd": project})):
                with VideoReader(path) as video:
                    with (
                        self.assertLogs("face_manager.decode_workers", "WARNING") as logs,
                        self.assertRaises(decode_workers.VideoDecodeInterrupted),
                    ):
                        video.frame_at(500)
                    self.assertEqual(len(logs.records), 2)
                    self.assertEqual(video.frame_at(250).timestamp_ms, 250)

    def test_seek_uses_the_visible_frame_and_leaves_the_handle_open(self):
        colors = ((255, 0, 0), (0, 255, 0), (0, 0, 255), (200, 200, 200))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "clip.mp4"
            writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 4, (64, 48))
            self.assertTrue(writer.isOpened(), "The packaged FFmpeg backend must be available")
            try:
                for red, green, blue in colors:
                    writer.write(np.full((48, 64, 3), (blue, green, red), dtype=np.uint8))
            finally:
                writer.release()

            with path.open("rb") as source:
                with VideoReader(source) as video:
                    self.assertEqual((video.metadata.width, video.metadata.height), (64, 48))
                    self.assertEqual(video.metadata.frame_count, 4)
                    self.assertEqual(video.metadata.duration_ms, 1000)
                    for target, step, index in ((249, 0, 0), (249, 1, 1), (250, 0, 1), (300, -1, 0), (1000, 1, 3)):
                        with self.subTest(target=target, step=step):
                            frame = video.frame_at(target, step=step)
                            self.assertEqual(frame.timestamp_ms, index * 250)
                            np.testing.assert_allclose(frame.pixels[0, 0], colors[index], atol=8)
                    self.assertEqual([frame.timestamp_ms for frame in video.sample_frames()], [0, 500])
                self.assertFalse(source.closed)

    def test_rejects_nonvideo_bytes_before_opening_the_decoder(self):
        with self.assertRaises(OSError), VideoReader(BytesIO(b"#EXTM3U\ninvalid playlist\n")):
            self.fail("A playlist cannot be read as a local video")

    def test_reads_movie_duration_from_the_container_timebase(self):
        def atom(name, body):
            return (8 + len(body)).to_bytes(4, "big") + name + body

        movie_header = bytes(12) + (1000).to_bytes(4, "big") + (3200).to_bytes(4, "big")
        with BytesIO(
            atom(b"ftyp", b"isom") + atom(b"mdat", bytes(64)) + atom(b"moov", atom(b"mvhd", movie_header))
        ) as source:
            self.assertEqual(_validate_video_header(source), 3200)
            self.assertEqual(source.tell(), 0)

    def test_gif_metadata_and_stepping_preserve_variable_delays_and_alpha(self):
        with (
            BytesIO() as source,
            Image.new("RGBA", (16, 8), "red") as first,
            Image.new("RGBA", (16, 8), "blue") as second,
        ):
            first.putpixel((0, 0), (0, 0, 0, 0))
            second.putpixel((0, 0), (0, 0, 0, 0))
            first.save(source, "GIF", save_all=True, append_images=[second], duration=[100, 300], disposal=2)
            with GifReader(source) as gif:
                with patch.object(gif._image, "seek", wraps=gif._image.seek) as seek:
                    self.assertEqual(gif.frame_at(99).timestamp_ms, 0)
                    self.assertEqual({call.args[0] for call in seek.call_args_list}, {0})
                self.assertEqual(gif.frame_timestamps_ms, (0, 100))
                self.assertEqual(gif.metadata.duration_ms, 400)
                self.assertEqual(gif.metadata.frame_count, 2)
                self.assertEqual(gif.frame_at(99).timestamp_ms, 0)
                frame = gif.frame_at(99, step=1)
                self.assertEqual(frame.timestamp_ms, 100)
                self.assertEqual(frame.pixels[0, 0, 3], 0)
                self.assertEqual(tuple(frame.pixels[0, 1]), (0, 0, 255, 255))
            self.assertFalse(source.closed)
