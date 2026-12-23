"""Photo decoding in helper processes survives native decoder crashes."""

import gc
import os
import runpy
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

from backend.db import schema
from backend.services import decode_workers
from backend.services.decode_workers import (
    DecodeWorkerCrashed,
    DecodeWorkerPool,
    ImageDecodeError,
    SourceChangedError,
    decode_file,
)
from backend.services.import_inflight import ANALYSIS_INTERRUPTED, AnalysisInterrupted
from backend.services.photo_identity import file_identity
from backend.services.pipeline import HashedImage, ImagePreparer, ImportProcessor, SourceUnavailableError

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SHM_DIRECTORY = Path("/dev/shm")
MAPS = Path("/proc/self/maps")


def _fault_command():
    return [sys.executable, "-E", "-s", "-m", "backend.tests.decode_worker_faults"], {"cwd": PROJECT_ROOT}


def _shared_blocks() -> set[str]:
    if not SHM_DIRECTORY.is_dir():
        return set()
    return {entry.name for entry in SHM_DIRECTORY.iterdir() if entry.name.startswith("psm_")}


def _mapped_blocks() -> list[str]:
    return [line for line in MAPS.read_text().splitlines() if "/psm_" in line]


class DecodeWorkerTestCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.blocks = _shared_blocks()
        self.addCleanup(lambda: self.assertEqual(_shared_blocks() - self.blocks, set()))

    def pool(self, **options) -> DecodeWorkerPool:
        pool = DecodeWorkerPool(**options)
        self.addCleanup(pool.shutdown)
        return pool

    def photo(self, name: str, size=(96, 64), color=(200, 40, 10)) -> Path:
        path = self.root / name
        Image.new("RGB", size, color).save(path)
        return path


class RealWorkerTest(DecodeWorkerTestCase):
    def test_worker_decodes_like_the_app_process(self):
        path = self.photo("photo.jpg")
        identity = file_identity(os.stat(path))
        pool = self.pool()

        pixels, geometry, visual_hash = pool.decode(str(path), identity, describe=True)

        expected = decode_file(str(path), identity, describe=True)
        np.testing.assert_array_equal(pixels, expected[0])
        self.assertEqual((geometry, visual_hash), expected[1:])
        self.assertEqual(geometry, (1, 96, 64))
        self.assertFalse(pool.unavailable)

    def test_pixels_are_shared_without_a_name_until_the_last_view_is_gone(self):
        pool = self.pool(max_workers=1)
        pool.decode(str(self.photo("small.png", (32, 32))))
        worker = pool._idle[0]

        pixels = pool.decode(str(self.photo("large.png", (2000, 1600), (1, 2, 3))))[0]
        self.assertIs(pool._idle[0], worker)
        self.assertEqual(pixels.shape, (1600, 2000, 3))
        self.assertTrue(pixels.flags.writeable)
        # The name is gone at once; only the mapping behind the array remains.
        self.assertEqual(_shared_blocks(), self.blocks)
        rows = pixels[10:20]
        view = np.asarray(rows)
        del pixels, rows
        gc.collect()
        self.assertEqual(view[0, 0].tolist(), [1, 2, 3])
        if MAPS.exists():
            self.assertEqual(len(_mapped_blocks()), 1)
            del view
            gc.collect()
            self.assertEqual(_mapped_blocks(), [])

    def test_errors_keep_their_types_and_the_worker(self):
        pool = self.pool(max_workers=1)
        photo = self.photo("photo.png")
        broken = self.root / "broken.jpg"
        broken.write_bytes(b"not an image")

        with self.assertRaises(ImageDecodeError):
            pool.decode(str(broken))
        with self.assertRaises(SourceChangedError):
            pool.decode(str(photo), (1, 2, 3, 4, 5), describe=True)
        with self.assertRaises(FileNotFoundError) as missing:
            pool.decode(str(self.root / "missing.jpg"))
        self.assertEqual(missing.exception.errno, 2)
        self.assertEqual(len(pool._idle), 1)

    def test_image_preparer_maps_worker_errors_like_before(self):
        pool = self.pool()
        photo = self.photo("photo.png")
        hashed = ImagePreparer.hash_image(photo)
        with patch.object(decode_workers, "_pool", pool), patch.dict(os.environ, {decode_workers.ISOLATION_ENV: "1"}):
            pixels = ImagePreparer.decode(photo, hashed)
            self.assertEqual(pixels.shape, (64, 96, 3))
            self.assertEqual(hashed.geometry, (1, 96, 64))
            self.assertTrue(hashed.visual_hash)
            self.assertEqual(pool._count, 1)

            with self.assertRaises(SourceUnavailableError):
                ImagePreparer.decode(self.root / "missing.png")
            changed = HashedImage(**{**hashed.__dict__, "identity": (0, 0, 0, 0, 0)})
            with self.assertRaises(SourceChangedError):
                ImagePreparer.decode(photo, changed)

    def test_release_of_the_last_import_stops_the_workers(self):
        pool = self.pool()
        pool.retain(2)
        pool.retain(2)
        pool.decode(str(self.photo("photo.png")))
        process = pool._idle[0].process
        pool.release()
        self.assertIsNone(process.poll())
        pool.release()
        self.assertIsNotNone(process.poll())
        self.assertEqual((pool._count, pool._idle), (0, []))


class WorkerFailureTest(DecodeWorkerTestCase):
    def test_crashing_photo_is_interrupted_and_next_photo_decodes(self):
        pool = self.pool(command=_fault_command, max_workers=1)
        good = self.photo("good.png")
        for name in ("exit.png", "abort.png", "late.png"):
            with self.subTest(name), self.assertLogs("face_manager.decode_workers", "WARNING") as logs:
                with self.assertRaises(DecodeWorkerCrashed) as crashed:
                    pool.decode(str(self.photo(name)))
                self.assertIsInstance(crashed.exception, AnalysisInterrupted)
                self.assertEqual(len(logs.records), 2)
                self.assertEqual(pool.decode(str(good))[0].shape, (64, 96, 3))
        self.assertFalse(pool.unavailable)
        self.assertEqual(pool._count, 1)

    def test_crashes_on_several_photos_in_a_row_fall_back_to_the_app_process(self):
        pool = self.pool(command=_fault_command, max_workers=1)
        with (
            patch.object(decode_workers, "_pool", pool),
            self.assertLogs("face_manager.decode_workers", "WARNING") as logs,
        ):
            for index in range(decode_workers.SYSTEMIC_CRASH_LIMIT):
                with self.assertRaises(DecodeWorkerCrashed):
                    pool.decode(str(self.photo(f"exit-{index}.png")))
            self.assertTrue(pool.unavailable)
            self.assertEqual(decode_workers.decode(str(self.photo("good.png")))[0].shape, (64, 96, 3))
        self.assertIn("in a row", logs.output[-1])

    def test_one_crash_is_retried_in_a_fresh_worker(self):
        pool = self.pool(command=_fault_command, max_workers=1)
        photo = self.photo("once.png")
        with self.assertLogs("face_manager.decode_workers", "WARNING"):
            pixels, _, _ = pool.decode(str(photo))
        self.assertEqual(pixels.shape, (64, 96, 3))
        self.assertTrue(Path(f"{photo}.attempted").exists())

    def test_hanging_decode_is_killed_after_the_timeout(self):
        pool = self.pool(command=_fault_command, timeout=0.5)
        started = time.monotonic()
        with self.assertLogs("face_manager.decode_workers", "WARNING") as logs, self.assertRaises(DecodeWorkerCrashed):
            pool.decode(str(self.photo("hang.png")))
        self.assertLess(time.monotonic() - started, 30)
        self.assertIn("did not finish in time", logs.output[0])
        self.assertEqual(pool.decode(str(self.photo("good.png")))[0].shape, (64, 96, 3))

    def test_spawn_failure_falls_back_to_the_app_process_once(self):
        photo = self.photo("photo.png")
        missing = self.root / "missing-interpreter"
        pool = self.pool(command=lambda: ([str(missing)], {}))
        with patch.object(decode_workers, "_pool", pool):
            with self.assertLogs("face_manager.decode_workers", "WARNING") as logs:
                self.assertEqual(decode_workers.decode(str(photo))[0].shape, (64, 96, 3))
                self.assertEqual(decode_workers.decode(str(photo))[0].shape, (64, 96, 3))
        self.assertEqual(len(logs.records), 1)
        self.assertTrue(pool.unavailable)
        self.assertEqual(pool._count, 0)

    def test_worker_without_greeting_counts_as_spawn_failure(self):
        pool = self.pool(command=lambda: ([sys.executable, "-c", "pass"], {}))
        with patch.object(decode_workers, "_pool", pool), self.assertLogs("face_manager.decode_workers", "WARNING"):
            self.assertEqual(decode_workers.decode(str(self.photo("photo.png")))[0].shape, (64, 96, 3))
        self.assertTrue(pool.unavailable)

    def test_missing_shared_memory_decodes_that_photo_in_the_app_process(self):
        pool = self.pool()
        photo = self.photo("photo.png")
        refused = Mock(side_effect=OSError(28, "No space left on device"))
        with (
            patch.object(decode_workers, "_pool", pool),
            patch.dict(os.environ, {decode_workers.ISOLATION_ENV: "1"}),
            patch.object(decode_workers.shared_memory, "SharedMemory", refused),
        ):
            self.assertEqual(decode_workers.decode(str(photo))[0].shape, (64, 96, 3))
        refused.assert_called_once()
        self.assertFalse(pool.unavailable)
        self.assertEqual(pool.decode(str(photo))[0].shape, (64, 96, 3))

    def test_environment_switch_decodes_in_the_app_process(self):
        with (
            patch.dict(os.environ, {decode_workers.ISOLATION_ENV: "0"}),
            patch.object(decode_workers.subprocess, "Popen") as spawn,
        ):
            self.assertIsNone(decode_workers.shared_pool())
            self.assertIsNone(decode_workers.retain(2))
            self.assertEqual(decode_workers.decode(str(self.photo("photo.png")))[0].shape, (64, 96, 3))
        spawn.assert_not_called()


class ImportWithCrashingDecoderTest(DecodeWorkerTestCase):
    def setUp(self):
        super().setUp()
        self.photos = self.root / "photos"
        self.photos.mkdir()
        database = patch.multiple(schema, DB_PATH=str(self.root / "database.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        worker_count = patch("backend.services.pipeline.get_import_worker_count", return_value=1)
        worker_count.start()
        self.addCleanup(worker_count.stop)
        schema.init_db(scan_sources=False)
        self.model = Mock(compute_mode="cpu")
        self.model.detect_and_embed.return_value = []
        self.resources = Mock()
        self.resources.get_model.return_value = self.model
        self.resources.get_clusterer.return_value = Mock()

    def test_import_reports_the_crashing_photo_and_continues(self):
        Image.new("RGB", (40, 30), "red").save(self.photos / "a-exit.png")
        Image.new("RGB", (40, 30), "blue").save(self.photos / "b-good.png")
        pool = DecodeWorkerPool(command=_fault_command)
        updates = []
        with (
            patch.object(decode_workers, "_pool", pool),
            patch.dict(os.environ, {decode_workers.ISOLATION_ENV: "1"}),
            self.assertLogs("face_manager.decode_workers", "WARNING"),
        ):
            ImportProcessor(self.resources).process(
                str(self.photos),
                updates.append,
                threading.Event(),
                import_job_id="job-1",
            )

        issues = [update["issue"] for update in updates if "issue" in update]
        self.assertEqual(issues, [{"path": str(self.photos / "a-exit.png"), "kind": ANALYSIS_INTERRUPTED}])
        self.model.detect_and_embed.assert_called_once()
        with closing(sqlite3.connect(schema.DB_PATH)) as connection:
            paths = [row[0] for row in connection.execute("SELECT path FROM image_location")]
            self.assertEqual(paths, [str(self.photos / "b-good.png")])
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM import_inflight").fetchone()[0], 0)
        self.assertEqual((pool._count, pool._idle), (0, []))


class WorkerEntryPointTest(unittest.TestCase):
    def test_frozen_command_uses_the_same_executable(self):
        with patch.object(sys, "frozen", True, create=True):
            command, options = decode_workers._worker_command()
        self.assertEqual(command, [sys.executable, "--decode-worker"])
        self.assertEqual(options["env"]["PYINSTALLER_RESET_ENVIRONMENT"], "1")

    def test_installed_ubuntu_command_keeps_the_private_launcher(self):
        with (
            patch.object(sys, "frozen", False, create=True),
            patch.object(decode_workers, "_PROJECT_ROOT", Path("/opt/face-manager")),
        ):
            command, options = decode_workers._worker_command()
        self.assertEqual(command, [sys.executable, "-I", "/opt/face-manager/launch.py", "--decode-worker"])
        self.assertEqual(options, {})

    def test_frozen_entry_point_dispatches_without_the_window(self):
        source = PROJECT_ROOT / "backend" / "desktop_main.py"
        worker = Mock(return_value=0)
        with (
            patch.object(sys, "frozen", True, create=True),
            patch.object(sys, "argv", [str(source), "--decode-worker"]),
            patch.dict(sys.modules, {"uvicorn": None, "webview": None}),
            patch.object(decode_workers, "worker_main", worker),
            self.assertRaises(SystemExit) as stopped,
        ):
            runpy.run_path(str(source), run_name="__main__")
        self.assertEqual(stopped.exception.code, 0)
        worker.assert_called_once_with([])

    def test_ubuntu_launcher_dispatches_without_gtk(self):
        source = PROJECT_ROOT / "packaging" / "linux" / "launch.py"
        worker = Mock(return_value=0)
        with (
            patch.object(sys, "path", list(sys.path)),
            patch.object(sys, "argv", [str(source), "--decode-worker"]),
            patch.dict("os.environ", {}, clear=False),
            patch.dict(sys.modules, {"gi": None, "uvicorn": None, "webview": None}),
            patch.object(decode_workers, "worker_main", worker),
            self.assertRaises(SystemExit) as stopped,
        ):
            runpy.run_path(str(source), run_name="__main__")
        self.assertEqual(stopped.exception.code, 0)
        worker.assert_called_once_with([])


if __name__ == "__main__":
    unittest.main()
