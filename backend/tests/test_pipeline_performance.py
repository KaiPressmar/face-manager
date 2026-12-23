import os
import sqlite3
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image, PngImagePlugin

from backend.db import schema
from backend.services import image_listing, pipeline, reclustering
from backend.services import person_suggestions, storage
from backend.services.face_model_setup import FaceModelUnavailable
from backend.services.face_image_quality import LIMITED_COMPARISON_QUALITY
from backend.services.face_thumbnails import get_cached_face_thumbnail
from backend.services.image_thumbnails import get_cached_image_thumbnail
from backend.services.import_queue import ImportJob, ImportJobRepository, ImportQueue
from backend.services.person_suggestion_worker import PersonSuggestionWorker
from backend.services.source_availability import probe_photo_source
from backend.services.pipeline import (
    ImagePreparer,
    ImportCancelled,
    ImportFaceAnalysisPending,
    ImportFailed,
    ImportHashingInterrupted,
    ImportProcessor,
    ImportResources,
    ImportSourceUnavailable,
    _file_identity,
    _IMPORT_INDEX_LOCK,
    _filesystem_path,
    _matches_imported_identity,
    _stored_filesystem_path,
    check_import_source,
    get_import_worker_count,
)


class ImportDiscoveryTest(unittest.TestCase):
    def test_root_unavailable_before_or_during_scan_is_retryable(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            with self.assertRaises(ImportSourceUnavailable):
                ImportProcessor().process(str(root / "missing"), lambda _: None, threading.Event())

            error = PermissionError(13, "Permission denied", str(root))
            with patch("backend.services.pipeline.os.scandir", side_effect=error):
                with self.assertRaises(ImportSourceUnavailable) as failure:
                    ImportProcessor().process(str(root), lambda _: None, threading.Event())
            self.assertIs(failure.exception.__cause__, error)

    def test_discovery_reports_unreadable_directory_and_skips_private_staging(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            unreadable = root / "permission denied"
            staging = root / ".face-manager-rename-work"
            unreadable.mkdir()
            staging.mkdir()
            available = root / "available.jpg"
            available.touch()
            (unreadable / "inaccessible.jpg").touch()
            (staging / "staged.jpg").touch()
            real_scandir = os.scandir
            updates = []

            def scandir(path):
                if Path(_stored_filesystem_path(path)) == unreadable:
                    raise PermissionError(13, "Permission denied", path)
                return real_scandir(path)

            with patch("backend.services.pipeline.os.scandir", side_effect=scandir):
                found = ImportProcessor._find_images(root, updates.append, threading.Event())

            self.assertEqual(found, [available])
            self.assertEqual(
                [event["issue"] for event in updates if "issue" in event],
                [
                    {"path": str(unreadable), "kind": "directory_unavailable"},
                ],
            )

    def test_retry_only_discovers_recorded_files_and_directories_within_source(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "photos"
            root.mkdir()
            restored = root / "reconnected"
            restored.mkdir()
            nested = restored / "nested"
            nested.mkdir()
            restored_raw = nested / "skip.DNG"
            restored_photo = restored / "returned.jpg"
            retry_photo = root / "retry.jpg"
            other_photo = root / "already.jpg"
            external_photo = root.parent / "external.jpg"
            for photo in [restored_photo, retry_photo, other_photo, external_photo, restored_raw, root / "old.cr3"]:
                photo.touch()
            issues = [
                {"path": str(path), "kind": kind}
                for path, kind in [
                    (restored, "directory_unavailable"),
                    (nested, "directory_unavailable"),
                    (retry_photo, "image_unreadable"),
                    (external_photo, "image_unavailable"),
                ]
            ]
            updates = []
            skipped_paths = []

            found = ImportProcessor._retry_images(
                root,
                issues,
                updates.append,
                threading.Event(),
                on_unsupported=skipped_paths.append,
            )

            self.assertEqual(found, [restored_photo, retry_photo])
            self.assertEqual(skipped_paths, [restored_raw])
            self.assertEqual([event["issue"] for event in updates if "issue" in event], [issues[-1]])

    def test_interrupted_scan_reports_partial_format_counts(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "already-listed.dng").touch()
            more = root / "not-listed"
            more.mkdir()
            (more / "camera.cr3").touch()
            cancel_event = threading.Event()
            result = {}

            def progress(changes):
                result.update(changes)
                if changes.get("current_file") == str(root) and "stage" not in changes:
                    cancel_event.set()

            with patch.object(schema, "DB_PATH", str(root / "library.sqlite")):
                schema.init_db(scan_sources=False)
                with self.assertRaises(ImportCancelled):
                    ImportProcessor().process(str(root), progress, cancel_event)

            self.assertEqual(
                result["unsupported_format_scan"],
                {
                    "counts": {"dng": 1},
                    "scope": "folder",
                    "complete": False,
                },
            )


class ImportWorkerCountTest(unittest.TestCase):
    def test_gpu_uses_up_to_eight_workers(self):
        self.assertEqual(get_import_worker_count("gpu", cpu_count=12), 6)
        self.assertEqual(get_import_worker_count("gpu", cpu_count=6), 3)

    def test_cpu_uses_up_to_four_workers(self):
        self.assertEqual(get_import_worker_count("cpu", cpu_count=12), 4)
        self.assertEqual(get_import_worker_count("cpu", cpu_count=2), 1)

    @patch.dict(os.environ, {"FACE_MANAGER_IMPORT_WORKERS": "6"})
    def test_environment_override_is_honored(self):
        self.assertEqual(get_import_worker_count("gpu", cpu_count=2), 6)


class WindowsFilesystemPathTest(unittest.TestCase):
    @patch("backend.services.pipeline.os.name", "nt")
    def test_drive_and_unc_paths_use_extended_length_form(self):
        drive_path = r"C:\Users\Kai Prüfer\very long folder\photo 1.jpg"
        unc_path = r"\\server\Fotos mit Leerzeichen\Urlaub\bild.jpg"

        self.assertEqual(_filesystem_path(drive_path), rf"\\?\{drive_path}")
        self.assertEqual(
            _filesystem_path(unc_path),
            r"\\?\UNC\server\Fotos mit Leerzeichen\Urlaub\bild.jpg",
        )
        self.assertEqual(_stored_filesystem_path(_filesystem_path(drive_path)), drive_path)
        self.assertEqual(_stored_filesystem_path(_filesystem_path(unc_path)), unc_path)

    def test_windows_compares_the_open_handle_change_time(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            photo = Path(temp_dir) / "photo.jpg"
            photo.write_bytes(b"photo")
            original = photo.stat()
            changed = SimpleNamespace(
                st_dev=original.st_dev,
                st_ino=original.st_ino,
                st_size=original.st_size,
                st_mtime_ns=original.st_mtime_ns,
                st_ctime_ns=original.st_ctime_ns + 100,
            )
            identity = _file_identity(original)
            with (
                patch("backend.services.pipeline.os.name", "nt"),
                patch("backend.services.pipeline.os.stat", return_value=original) as path_stat,
                patch("backend.services.pipeline.os.fstat", side_effect=[original, changed]),
            ):
                self.assertTrue(_matches_imported_identity(str(photo), identity))
                self.assertFalse(_matches_imported_identity(str(photo), identity))
                path_stat.assert_not_called()

    def test_truncated_jpeg_is_decoded_best_effort(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            image_path = Path(temp_dir) / "truncated.jpg"
            Image.new("RGB", (64, 64), color=(100, 50, 25)).save(
                image_path,
                quality=90,
            )
            image_path.write_bytes(image_path.read_bytes()[:-8])

            decoded = ImagePreparer.decode(image_path)

            self.assertEqual(decoded.shape, (64, 64, 3))


class HashedImageIteratorTest(unittest.TestCase):
    @patch.object(ImagePreparer, "hash_image")
    def test_results_remain_in_input_order(self, prepare_image):
        def prepare(path):
            time.sleep(0.01 if path.name == "first.jpg" else 0)
            return path.name

        prepare_image.side_effect = prepare
        paths = [
            Path("first.jpg"),
            Path("second.jpg"),
            Path("third.jpg"),
        ]

        results = [(path.name, future.result()) for path, future in ImagePreparer(2).iter_hashed(paths)]

        self.assertEqual(
            results,
            [
                ("first.jpg", "first.jpg"),
                ("second.jpg", "second.jpg"),
                ("third.jpg", "third.jpg"),
            ],
        )

    @patch.object(ImagePreparer, "hash_image")
    def test_completed_iterator_yields_finished_hashes_first(self, prepare_image):
        second_hash_ready = threading.Event()

        def prepare(path):
            if path.name == "first.jpg":
                return path.name
            second_hash_ready.wait(1)
            return path.name

        prepare_image.side_effect = prepare
        paths = [
            Path("first.jpg"),
            Path("second.jpg"),
        ]

        results = []

        def run_iterator():
            for path, future in ImagePreparer(2).iter_hashed_completed(paths):
                results.append((path.name, future.result()))

        thread = threading.Thread(target=run_iterator)
        thread.start()

        deadline = time.monotonic() + 1
        while time.monotonic() < deadline and not results:
            time.sleep(0.01)

        self.assertEqual(results, [("first.jpg", "first.jpg")])
        second_hash_ready.set()
        thread.join(timeout=1)
        self.assertEqual(
            results,
            [
                ("first.jpg", "first.jpg"),
                ("second.jpg", "second.jpg"),
            ],
        )

    def test_hash_submission_only_recovers_executor_shutdown_errors(self):
        executor = Mock()
        path = Path("photo.png")
        preparer = ImagePreparer(1)
        unrelated = RuntimeError("an unrelated submission failure")
        executor.submit.side_effect = unrelated
        with self.assertRaises(RuntimeError) as caught:
            preparer._submit_hash(executor, path)
        self.assertIs(caught.exception, unrelated)
        interpreter_shutdown = RuntimeError("cannot schedule new futures after interpreter shutdown")
        executor.submit.side_effect = interpreter_shutdown
        with self.assertRaises(ImportHashingInterrupted) as interrupted:
            preparer._submit_hash(executor, path)
        self.assertIs(interrupted.exception.__cause__, interpreter_shutdown)


class ParallelImportIntegrationTest(unittest.TestCase):
    def test_import_releases_its_processing_slot_after_budget_reconfiguration(self):
        original_budget = threading.BoundedSemaphore(1)
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photos = root / "photos"
            photos.mkdir()
            Image.new("RGB", (32, 32), "red").save(photos / "photo.png")
            model = Mock()
            model.detect_and_embed.return_value = []
            resources = ImportResources()

            def reconfigure_during_processing(progress):
                if progress.get("stage") == "processing" and progress.get("current_file") is None:
                    self.assertFalse(original_budget.acquire(blocking=False))
                    pipeline.configure_processing_slots(2)

            with (
                patch.object(schema, "DB_PATH", str(root / "library.sqlite")),
                patch.object(resources, "get_model", return_value=model),
                patch.object(pipeline, "_PROCESSING_SLOT_COUNT", 1),
                patch.object(pipeline, "_PROCESSING_SLOT_SEMAPHORE", original_budget),
            ):
                schema.init_db(scan_sources=False)
                ImportProcessor(resources).process(str(photos), reconfigure_during_processing, threading.Event())
                self.assertEqual(pipeline._PROCESSING_SLOT_COUNT, 2)
                self.assertTrue(original_budget.acquire(blocking=False))
                original_budget.release()
                with (
                    pipeline.try_face_processing_slot() as first,
                    pipeline.try_face_processing_slot() as second,
                    pipeline.try_face_processing_slot() as third,
                ):
                    self.assertEqual((first, second, third), (True, True, False))

    def test_clusterer_invalidation_does_not_wait_for_the_index_loader(self):
        resources = ImportResources()
        loading = threading.Event()
        release = threading.Event()

        def delayed_connection():
            loading.set()
            if not release.wait(5):
                raise TimeoutError("Index load was not released")
            return schema.get_conn()

        with tempfile.TemporaryDirectory() as directory:
            with patch.object(schema, "DB_PATH", str(Path(directory) / "library.sqlite")):
                schema.init_db(scan_sources=False)
                with (
                    patch("backend.services.pipeline.get_conn", side_effect=delayed_connection),
                    ThreadPoolExecutor(max_workers=2) as executor,
                ):
                    load = executor.submit(resources.get_clusterer)
                    try:
                        self.assertTrue(loading.wait(3))
                        executor.submit(resources.reset_clusterer).result(timeout=2)
                    finally:
                        release.set()
                    previous = load.result(timeout=3)
                    self.assertIsNot(resources.get_clusterer(), previous)

    def test_executor_shutdown_between_hashes_preserves_work_across_restart(self):
        for interruption in ("unexpected", "shutdown", "pause", "cancel"):
            with self.subTest(interruption=interruption):
                self.check_executor_shutdown_recovery(interruption)

    def check_executor_shutdown_recovery(self, interruption):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photos = root / "photos"
            photos.mkdir()
            for filename, color in (("first.png", "red"), ("second.png", "green")):
                Image.new("RGB", (32, 32), color).save(photos / filename)
            resources = ImportResources()
            model = Mock()
            model.detect_and_embed.return_value = [
                {
                    "bbox": (4, 4, 20, 20),
                    "embedding": np.eye(1, 512, dtype=np.float32)[0],
                }
            ]
            failed_submit = threading.Event()

            class InterruptExecutor(ThreadPoolExecutor):
                submitted = 0

                def submit(self, fn, /, *args, **kwargs):
                    self.submitted += 1
                    if self.submitted == 2:
                        if interruption == "shutdown":
                            queue.request_stop()
                        elif interruption == "pause":
                            queue.pause(queue.snapshot()["active_job_id"])
                        self.shutdown()
                        failed_submit.set()
                    return super().submit(fn, *args, **kwargs)

            def wait_for_status(job_id, status):
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    snapshot = queue.snapshot()
                    job = next(item for item in snapshot["jobs"] if item["id"] == job_id)
                    if job["status"] == status and job_id not in snapshot["active_job_ids"]:
                        return job
                    time.sleep(0.02)
                self.fail(f"Expected {status} for {job_id}, found {snapshot}")

            with (
                patch.object(schema, "DB_PATH", str(root / "library.sqlite")),
                patch.object(resources, "get_model", return_value=model),
                patch("backend.services.pipeline.get_import_worker_count", return_value=1),
            ):
                schema.init_db(scan_sources=False)
                processor = ImportProcessor(resources)
                queue = ImportQueue(processor, auto_start=False, max_concurrent_jobs=1, processing_slots=1)
                job_id = queue.enqueue(str(photos))["id"]
                expected = "queued" if interruption == "shutdown" else "paused"
                try:
                    with (
                        patch("backend.services.pipeline.ThreadPoolExecutor", InterruptExecutor),
                        self.assertLogs("face_manager.import_queue", level="WARNING") as logs,
                    ):
                        queue.start()
                        self.assertTrue(failed_submit.wait(5))
                        state = wait_for_status(job_id, expected)
                        self.assertTrue(
                            any(
                                "cannot schedule new futures after shutdown" in entry
                                and f"shutdown={interruption == 'shutdown'}" in entry
                                for entry in logs.output
                            )
                        )
                    self.assertIsNone(state["finished_at"])
                    if interruption in {"unexpected", "cancel"}:
                        self.assertIn("Setze den Import fort", state["last_error"])
                    else:
                        self.assertIsNone(state["last_error"])
                    self.assertTrue(queue.stop())

                    with closing(schema.get_conn()) as conn:
                        self.assertEqual(
                            conn.execute("SELECT status FROM import_job WHERE id = ?", (job_id,)).fetchone()[0],
                            expected,
                        )
                        self.assertEqual(conn.execute("SELECT COUNT(*) FROM image").fetchone()[0], 1)
                        self.assertEqual(conn.execute("SELECT COUNT(*) FROM face").fetchone()[0], 1)

                    queue = ImportQueue(processor, auto_start=False, max_concurrent_jobs=1, processing_slots=1)
                    self.assertEqual(wait_for_status(job_id, expected)["status"], expected)
                    if interruption == "cancel":
                        self.assertEqual(queue.cancel(job_id)["status"], "cancelled")
                        self.assertIsNone(wait_for_status(job_id, "cancelled")["last_error"])
                        return
                    if expected == "paused":
                        self.assertEqual(queue.resume(job_id)["status"], "queued")
                    queue.start()
                    completed = wait_for_status(job_id, "completed")
                    self.assertIsNone(completed["last_error"])
                    self.assertEqual(completed["earlier_runs_added_images"], 1)
                    self.assertEqual(completed["added_images"], 1)
                    self.assertEqual(model.detect_and_embed.call_count, 2)
                    with closing(schema.get_conn()) as conn:
                        self.assertEqual(conn.execute("SELECT COUNT(*) FROM image").fetchone()[0], 2)
                        self.assertEqual(conn.execute("SELECT COUNT(*) FROM face").fetchone()[0], 2)
                        self.assertEqual(
                            conn.execute(
                                "SELECT COUNT(*) FROM import_photo WHERE job_id = ?",
                                (job_id,),
                            ).fetchone()[0],
                            2,
                        )
                finally:
                    self.assertTrue(queue.stop())

    def test_import_write_admission_parks_without_writer_and_resumes_once(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            originals, copies = root / "originals", root / "copies"
            originals.mkdir()
            copies.mkdir()
            original = originals / "photo.png"
            alias = copies / "copy.png"
            Image.new("RGB", (32, 32), "red").save(original)
            alias.write_bytes(original.read_bytes())
            denied = threading.Event()
            allow_write = threading.Event()
            loading_index = threading.Event()
            release_index = threading.Event()

            @contextmanager
            def write_slot():
                granted = allow_write.is_set()
                if not granted:
                    denied.set()
                yield granted

            def wait_for_status(job_id, status):
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    snapshot = queue.snapshot()
                    job = next(item for item in snapshot["jobs"] if item["id"] == job_id)
                    if job["status"] == status and job_id not in snapshot["active_job_ids"]:
                        return
                    time.sleep(0.02)
                self.fail(f"Expected {status} for {job_id}, found {snapshot}")

            def foreground_can_write(message):
                with closing(schema.get_conn()) as conn, conn:
                    conn.execute("PRAGMA busy_timeout = 100")
                    conn.execute("BEGIN IMMEDIATE")
                    conn.execute("INSERT INTO person(name) VALUES (?)", (message,))

            def assert_parked_without_locks(message):
                self.assertTrue(denied.wait(5))
                self.assertTrue(_IMPORT_INDEX_LOCK.acquire(timeout=1))
                _IMPORT_INDEX_LOCK.release()
                foreground_can_write(message)

            resources = ImportResources()
            real_get_clusterer = resources.get_clusterer

            def slow_get_clusterer():
                loading_index.set()
                if not release_index.wait(5):
                    raise AssertionError("Cold index load was not released")
                return real_get_clusterer()

            model = Mock()
            model.detect_and_embed.return_value = [
                {
                    "bbox": (4, 4, 20, 20),
                    "embedding": np.eye(1, 512, dtype=np.float32)[0],
                }
            ]
            with (
                patch.object(schema, "DB_PATH", str(root / "library.sqlite")),
                patch.object(resources, "get_model", return_value=model),
                patch.object(resources, "get_clusterer", side_effect=slow_get_clusterer),
                patch("backend.services.pipeline.get_import_worker_count", return_value=1),
            ):
                schema.init_db(scan_sources=False)
                processor = ImportProcessor(resources, write_slot=write_slot)
                queue = ImportQueue(processor, max_concurrent_jobs=1, processing_slots=1)
                try:
                    first_id = queue.enqueue(str(originals))["id"]
                    self.assertTrue(loading_index.wait(5))
                    self.assertFalse(denied.is_set(), "Writer permit was requested during cold index preparation")
                    foreground_can_write("foreground during index preparation")
                    release_index.set()
                    assert_parked_without_locks("foreground before analysis write")
                    queue.pause(first_id)
                    wait_for_status(first_id, "paused")
                    with closing(schema.get_conn()) as conn:
                        self.assertEqual(conn.execute("SELECT COUNT(*) FROM image").fetchone()[0], 0)
                    allow_write.set()
                    queue.resume(first_id)
                    wait_for_status(first_id, "completed")

                    denied.clear()
                    allow_write.clear()
                    alias_id = queue.enqueue(str(copies))["id"]
                    assert_parked_without_locks("foreground before duplicate attach")
                    queue.cancel(alias_id)
                    wait_for_status(alias_id, "cancelled")
                    with closing(schema.get_conn()) as conn:
                        self.assertEqual(conn.execute("SELECT path FROM image_location").fetchone()[0], str(original))
                        self.assertEqual(conn.execute("SELECT COUNT(*) FROM image_location").fetchone()[0], 1)

                    denied.clear()
                    retry_id = queue.enqueue(str(copies))["id"]
                    self.assertTrue(denied.wait(5))
                    allow_write.set()
                    wait_for_status(retry_id, "completed")
                    with closing(schema.get_conn()) as conn:
                        self.assertEqual(conn.execute("SELECT COUNT(*) FROM image").fetchone()[0], 1)
                        self.assertEqual(conn.execute("SELECT COUNT(*) FROM face").fetchone()[0], 1)
                        self.assertEqual(
                            {row[0] for row in conn.execute("SELECT path FROM image_location")},
                            {str(original), str(alias)},
                        )
                    self.assertEqual(model.detect_and_embed.call_count, 2)
                finally:
                    release_index.set()
                    self.assertTrue(queue.stop())

    def test_waiting_mount_does_not_block_other_imports_and_only_resumes_verified_root(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            volume, other = root / "volume", root / "other"
            for directory in (volume, other):
                directory.mkdir()
            Image.new("RGB", (20, 20), "red").save(volume / "photo.png")
            Image.new("RGB", (20, 20), "blue").save(other / "photo.png")
            original = volume / "photo.png"
            mounts = {str(volume)}
            model = Mock()
            model.detect_and_embed.return_value = []
            resources = ImportResources()

            def wait_for_status(job_id, status):
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    job = next(item for item in queue.snapshot()["jobs"] if item["id"] == job_id)
                    if job["status"] == status:
                        return
                    time.sleep(0.025)
                self.fail(f"Expected {status} for {job_id}, found {job['status']}")

            with (
                patch.object(schema, "DB_PATH", str(root / "db.sqlite")),
                patch.object(resources, "get_model", return_value=model),
                patch("backend.services.source_availability._linux_mountpoints", side_effect=lambda: mounts),
                patch("backend.services.pipeline.probe_photo_source_isolated", side_effect=probe_photo_source),
            ):
                schema.init_db(scan_sources=False)
                processor = ImportProcessor(resources)
                processor.process(str(volume), lambda _updates: None, threading.Event())
                info = volume.stat()
                with closing(schema.get_conn()) as conn, conn:
                    image_id = conn.execute("SELECT id FROM image").fetchone()[0]
                    conn.execute(
                        "INSERT INTO import_source(id, folder_path, device, inode, mountpoint) VALUES (?, ?, ?, ?, ?)",
                        ("external", str(volume), str(info.st_dev), str(info.st_ino), str(volume)),
                    )
                detached = volume.rename(root / "removed-volume")
                volume.mkdir()
                mounts.clear()
                queue = ImportQueue(processor, max_concurrent_jobs=1, processing_slots=1)
                try:
                    missing_job = queue.enqueue(str(volume))["id"]
                    other_job = queue.enqueue(str(other))["id"]
                    wait_for_status(missing_job, "waiting_for_source")
                    wait_for_status(other_job, "completed")
                    model.detect_and_embed.assert_called()
                    self.assertEqual(model.detect_and_embed.call_count, 2)

                    Image.new("RGB", (20, 20), "green").save(original)
                    mounts.add(str(volume))
                    probed = threading.Event()
                    rejected = []

                    def observe_probe(path):
                        try:
                            return check_import_source(path)
                        except ImportSourceUnavailable as error:
                            rejected.append(error)
                            raise
                        finally:
                            probed.set()

                    with patch("backend.services.import_queue.check_import_source", side_effect=observe_probe) as probe:
                        queue.retry_waiting_sources(str(volume))
                        self.assertTrue(probed.wait(2))
                        probe.assert_called_once_with(str(volume))
                        self.assertEqual(len(rejected), 1)
                    wait_for_status(missing_job, "waiting_for_source")
                    self.assertEqual(model.detect_and_embed.call_count, 2)

                    original.write_bytes((detached / "photo.png").read_bytes())
                    queue.retry_waiting_sources(str(volume))
                    wait_for_status(missing_job, "completed")
                    self.assertEqual(model.detect_and_embed.call_count, 2)
                    with closing(schema.get_conn()) as conn:
                        self.assertEqual(
                            conn.execute("SELECT id FROM image WHERE path = ?", (str(original),)).fetchone()[0],
                            image_id,
                        )
                        self.assertEqual(conn.execute("SELECT COUNT(*) FROM image").fetchone()[0], 2)
                finally:
                    self.assertTrue(queue.stop())

    def test_duplicate_import_does_not_prune_shadow_file_on_other_device(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            volume, other = root / "volume", root / "other"
            volume.mkdir()
            other.mkdir()
            original, duplicate = volume / "photo.png", other / "copy.png"
            Image.new("RGB", (20, 20), "red").save(original)
            duplicate.write_bytes(original.read_bytes())
            model = Mock()
            model.detect_and_embed.return_value = []
            resources = ImportResources()
            with (
                patch.object(schema, "DB_PATH", str(root / "db.sqlite")),
                patch.object(resources, "get_model", return_value=model),
            ):
                schema.init_db(scan_sources=False)
                processor = ImportProcessor(resources)
                processor.process(str(volume), lambda _updates: None, threading.Event())
                with closing(schema.get_conn()) as conn, conn:
                    conn.execute(
                        "UPDATE image_location SET file_device = ? WHERE path = ?",
                        (original.stat().st_dev + 1, str(original)),
                    )
                Image.new("RGB", (20, 20), "green").save(original)
                processor.process(str(other), lambda _updates: None, threading.Event())
                with closing(schema.get_conn()) as conn:
                    self.assertEqual(
                        {row[0] for row in conn.execute("SELECT path FROM image_location")},
                        {str(original), str(duplicate)},
                    )
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM image").fetchone()[0], 1)

    def test_paused_import_releases_worker_and_permit_then_resumes_review(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            first, second = root / "first", root / "second"
            first.mkdir()
            second.mkdir()
            (first / "0-corrupt.png").write_bytes(b"not an image")
            for path, red in [(first / "1.png", 50), (first / "2.png", 100), (second / "3.png", 150)]:
                Image.new("RGB", (32, 32), (red, 40, 20)).save(path)

            entered = threading.Event()
            release = threading.Event()
            permit = threading.BoundedSemaphore()
            calls = []

            @contextmanager
            def work_slot():
                granted = permit.acquire(blocking=False)
                try:
                    yield granted
                finally:
                    if granted:
                        permit.release()

            def detect(pixels):
                self.assertFalse(permit.acquire(blocking=False))
                red = int(pixels[0, 0, 0])
                calls.append(red)
                if red == 50:
                    entered.set()
                    self.assertTrue(release.wait(5))
                embedding = np.eye(1, 512, dtype=np.float32)[0]
                return [{"bbox": (4, 4, 20, 20), "embedding": embedding}]

            def wait_for_status(job_id, status):
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    snapshot = queue.snapshot()
                    job = next(item for item in snapshot["jobs"] if item["id"] == job_id)
                    if job["status"] == status and job_id not in snapshot["active_job_ids"]:
                        return job
                    time.sleep(0.02)
                self.fail(f"Expected {status} for {job_id}, found {snapshot}")

            model = Mock()
            model.detect_and_embed.side_effect = detect
            resources = ImportResources()
            with (
                patch.object(schema, "DB_PATH", str(root / "db.sqlite")),
                patch.object(resources, "get_model", return_value=model),
                patch("backend.services.pipeline.get_import_worker_count", return_value=1),
            ):
                schema.init_db(scan_sources=False)
                processor = ImportProcessor(resources, work_slot=work_slot)
                queue = ImportQueue(processor, max_concurrent_jobs=1, processing_slots=1)
                try:
                    first_id = queue.enqueue(str(first))["id"]
                    self.assertTrue(entered.wait(5))
                    second_id = queue.enqueue(str(second))["id"]
                    queue.pause(first_id)
                    release.set()
                    paused = wait_for_status(first_id, "paused")
                    self.assertEqual(paused["added_images"], 1)
                    self.assertEqual(paused["issue_counts"], {"image_unreadable": 1})
                    wait_for_status(second_id, "completed")
                    self.assertEqual(calls, [50, 150])
                    self.assertTrue(queue.stop())
                    queue = ImportQueue(processor, max_concurrent_jobs=1, processing_slots=1)
                    self.assertEqual(wait_for_status(first_id, "paused")["added_images"], 1)
                    self.assertEqual(queue.resume(first_id)["status"], "queued")
                    completed = wait_for_status(first_id, "completed")
                    self.assertEqual(completed["earlier_runs_added_images"], 1)
                    self.assertEqual(completed["earlier_runs_processed_faces"], 1)
                    self.assertEqual(completed["added_images"], 1)
                    self.assertEqual(completed["issue_counts"], paused["issue_counts"])
                    self.assertEqual(calls, [50, 150, 100])
                    with closing(schema.get_conn()) as conn:
                        self.assertEqual(conn.execute("SELECT COUNT(*) FROM image").fetchone()[0], 3)
                        self.assertEqual(
                            conn.execute(
                                "SELECT COUNT(*) FROM import_photo WHERE job_id = ?",
                                (first_id,),
                            ).fetchone()[0],
                            2,
                        )
                        self.assertEqual(
                            conn.execute(
                                "SELECT ready FROM import_review_run WHERE job_id = ?",
                                (first_id,),
                            ).fetchone()[0],
                            1,
                        )
                finally:
                    release.set()
                    self.assertTrue(queue.stop())

    def test_exact_copy_backfill_reloads_the_live_index(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "a.png"
            image = Image.new("RGB", (100, 100), "red")
            image.save(source)
            embedding = np.eye(1, 512, dtype=np.float32)[0]
            model = Mock()
            model.detect_and_embed.side_effect = [
                [{"bbox": (10, 10, 30, 30), "embedding": embedding}],
                [{"bbox": (60, 60, 30, 30), "embedding": embedding}],
            ]
            resources = ImportResources()
            with (
                patch.object(schema, "DB_PATH", str(root / "db.sqlite")),
                patch.object(resources, "get_model", return_value=model),
            ):
                schema.init_db(scan_sources=False)
                processor = ImportProcessor(resources)
                processor.process(str(root), lambda _: None, threading.Event())
                with closing(schema.get_conn()) as conn, conn:
                    conn.execute("UPDATE image SET visual_hash = NULL")
                resources.reset_clusterer()
                stale_index = resources.get_clusterer()
                (root / "b.png").write_bytes(source.read_bytes())
                processor.process(str(root), lambda _: None, threading.Event())
                self.assertIsNot(resources.get_clusterer(), stale_index)

                metadata = PngImagePlugin.PngInfo()
                metadata.add_text("Description", "Different file with identical pixels")
                image.save(root / "c.png", pnginfo=metadata)
                processor.process(str(root), lambda _: None, threading.Event())
                with closing(schema.get_conn()) as conn:
                    pairs = conn.execute(
                        "SELECT i.visual_hash, f.cluster_id FROM face f JOIN image i ON i.id = f.image_id"
                    ).fetchall()
                self.assertEqual(len(pairs), 2)
                self.assertTrue(pairs[0][0])
                self.assertEqual(pairs[0][0], pairs[1][0])
                self.assertNotEqual(pairs[0][1], pairs[1][1])

    def test_shared_model_result_retains_local_pixel_and_quality_evidence(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            Image.new("RGB", (64, 64), "red").save(root / "photo.png")
            embedding = np.eye(1, 512, dtype=np.float32)[0]
            shared = Mock()
            shared.available_for.return_value = True
            shared.analyze.return_value = SimpleNamespace(
                state="reused",
                faces=[{"bbox": (15, 15, 20, 20), "embedding": embedding}],
                geometry=(1, 64, 64),
            )
            resources = ImportResources()
            slot_state = threading.local()
            real_decode = ImagePreparer.decode

            @contextmanager
            def input_slot():
                slot_state.admitted = True
                try:
                    yield True
                finally:
                    slot_state.admitted = False

            def decode_in_slot(*args):
                self.assertTrue(slot_state.admitted)
                return real_decode(*args)

            with (
                patch.object(schema, "DB_PATH", str(root / "db.sqlite")),
                patch.object(resources, "get_model") as model,
                patch.object(ImagePreparer, "decode", side_effect=decode_in_slot) as decoder,
            ):
                schema.init_db(scan_sources=False)
                ImportProcessor(resources, shared_analysis=shared, input_slot=input_slot).process(
                    str(root),
                    lambda _: None,
                    threading.Event(),
                )
                decoder.assert_called_once()
                with closing(schema.get_conn()) as conn:
                    result = conn.execute(
                        "SELECT visual_hash, comparison_quality FROM image JOIN face ON image.id = face.image_id"
                    ).fetchone()
            self.assertTrue(result[0])
            self.assertEqual(result[1], LIMITED_COMPARISON_QUALITY)
            model.return_value.detect_and_embed.assert_not_called()

    def test_committed_import_triggers_person_suggestions_without_reclustering(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            embedding = np.zeros(512, dtype=np.float32)
            embedding[0] = 1
            for index in range(3):
                Image.new("RGB", (16, 16), color=(index + 1, 24, 28)).save(root / f"new-{index}.png")

            resources = Mock()
            resources.get_model.return_value.detect_and_embed.return_value = [
                {"embedding": embedding, "bbox": (0, 0, 8, 8)}
            ]
            resources.get_clusterer.return_value.add_and_assign.return_value = ([2], None)

            with patch.object(schema, "DB_PATH", str(root / "library.sqlite")):
                schema.init_db()
                with closing(schema.get_conn()) as conn, conn:
                    conn.execute("INSERT INTO person(id, name) VALUES (1, 'Anna')")
                    conn.execute("INSERT INTO cluster(id, person_id) VALUES (1, 1), (2, NULL)")
                    conn.execute(
                        "INSERT INTO image(id, path, filename, directory) VALUES (1, ?, 'reference.png', ?)",
                        (str(root / "reference.png"), str(root)),
                    )
                    conn.execute(
                        "INSERT INTO face(image_id, cluster_id, embedding) VALUES (1, 1, ?)", (embedding.tobytes(),)
                    )
                self.assertTrue(person_suggestions.refresh_pending_person_suggestions())
                self.assertEqual(person_suggestions.list_person_suggestions(), [])

                ImportProcessor(resources).process(str(root), lambda _: None, threading.Event())
                self.assertEqual(reclustering.count_scoped_reclusterable_faces(), 0)
                published = threading.Event()
                worker = PersonSuggestionWorker(
                    lambda: True, person_suggestions.refresh_pending_person_suggestions, published.set
                )
                worker.start()
                try:
                    self.assertTrue(published.wait(timeout=5))
                    [suggestion] = person_suggestions.list_person_suggestions()
                    self.assertEqual(suggestion["person_name"], "Anna")
                    self.assertEqual(suggestion["support_count"], 3)
                finally:
                    worker.stop()

    def test_unavailable_and_undecodable_files_are_counted_separately(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photo_dir = root / "photos"
            photo_dir.mkdir()
            Image.new("RGB", (16, 16), color=(20, 40, 60)).save(photo_dir / "valid.jpg")
            (photo_dir / "cache.jpg").write_text("not an image", encoding="utf-8")
            (photo_dir / "other.png").write_bytes(b"not a PNG")
            (photo_dir / "disconnected.jpg").touch()
            Image.new("RGB", (16, 16), color=(200, 3, 4)).save(photo_dir / "inference.png")
            hash_image = ImagePreparer.hash_image

            def hash_available_image(path):
                if path.name == "disconnected.jpg":
                    raise FileNotFoundError(path)
                return hash_image(path)

            def infer(image):
                if image[0, 0, 0] == 200:
                    raise OSError("inference failed")
                return []

            model = Mock(compute_mode="cpu")
            model.detect_and_embed.side_effect = infer
            resources = Mock()
            resources.get_model.return_value = model
            resources.get_clusterer.return_value = Mock()
            progress = {}
            db_path = root / "database.sqlite"

            with (
                patch.object(schema, "DB_PATH", str(db_path)),
                patch.object(ImagePreparer, "hash_image", side_effect=hash_available_image),
                patch(
                    "backend.services.pipeline.get_import_worker_count",
                    return_value=1,
                ),
            ):
                schema.init_db()
                with self.assertLogs("face_manager.pipeline", level="WARNING") as logs:
                    ImportProcessor(resources).process(
                        str(photo_dir),
                        progress.update,
                        threading.Event(),
                    )
                conn = schema.get_conn()
                stored_paths = [row["path"] for row in conn.execute("SELECT path FROM image").fetchall()]
                conn.close()

            self.assertEqual(model.detect_and_embed.call_count, 2)
            self.assertEqual(stored_paths, [str(photo_dir / "valid.jpg")])
            self.assertEqual(progress["unavailable_images"], 1)
            self.assertEqual(progress["unreadable_images"], 2)
            self.assertEqual(
                [record.getMessage() for record in logs.records if record.getMessage().endswith("as images")],
                ["Skipped 2 files that could not be decoded as images"],
            )
            self.assertFalse(any("Skipping undecodable image" in output for output in logs.output))
            self.assertTrue(any("inference failed" in output for output in logs.output))

    def test_all_undecodable_files_are_reported_with_one_warning(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photo_dir = root / "photos"
            photo_dir.mkdir()
            invalid_files = [photo_dir / ".hidden.jpg", photo_dir / "broken.png"]
            for path in invalid_files:
                path.write_bytes(b"not an image")
            resources = Mock()
            updates = []

            with patch.object(schema, "DB_PATH", str(root / "database.sqlite")):
                schema.init_db()
                with self.assertLogs("face_manager.pipeline", level="WARNING") as logs:
                    with self.assertRaisesRegex(ImportFailed, "Kein Bild konnte hinzugefügt werden"):
                        ImportProcessor(resources).process(str(photo_dir), updates.append, threading.Event())
            self.assertEqual(
                [record.getMessage() for record in logs.records],
                ["Skipped 2 files that could not be decoded as images"],
            )
            self.assertCountEqual(
                [update["issue"] for update in updates if "issue" in update],
                [{"path": str(path), "kind": "image_unreadable"} for path in invalid_files],
            )
            self.assertEqual(max(update.get("unreadable_images", 0) for update in updates), 2)
            resources.get_model.assert_not_called()

    def test_file_replaced_after_hash_is_not_committed(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photo = root / "photo.png"
            Image.new("RGB", (32, 32), "red").save(photo)
            resources = Mock()
            original_hash = ImagePreparer.hash_image

            def hash_then_replace(path):
                result = original_hash(path)
                replacement = root / "replacement.tmp"
                Image.new("RGB", (32, 32), "blue").save(replacement, format="PNG")
                os.utime(replacement, ns=(result.modified_at_ns, result.modified_at_ns))
                replacement.replace(path)
                return result

            with (
                patch.object(schema, "DB_PATH", str(root / "database.sqlite")),
                patch.object(ImagePreparer, "hash_image", side_effect=hash_then_replace),
            ):
                schema.init_db()
                with self.assertRaisesRegex(ImportFailed, "während des Imports geändert"):
                    ImportProcessor(resources).process(str(root), lambda _: None, threading.Event())
                conn = schema.get_conn()
                try:
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM image").fetchone()[0], 0)
                finally:
                    conn.close()

            resources.get_model.assert_not_called()

    def test_file_changed_during_inference_keeps_previous_library_entry(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photo = root / "photo.png"
            Image.new("RGB", (32, 32), "red").save(photo)
            model = Mock()
            model.detect_and_embed.return_value = []
            resources = Mock()
            resources.get_model.return_value = model
            processor = ImportProcessor(resources)

            def detect_after_change(_pixels):
                Image.new("RGB", (32, 32), "green").save(photo)
                return []

            with patch.object(schema, "DB_PATH", str(root / "database.sqlite")):
                schema.init_db()
                processor.process(str(root), lambda _: None, threading.Event())
                conn = schema.get_conn()
                try:
                    original = conn.execute("SELECT id, content_hash FROM image").fetchone()
                    Image.new("RGB", (48, 48), "blue").save(photo)
                    model.detect_and_embed.side_effect = detect_after_change
                    with self.assertRaises(ImportFailed):
                        processor.process(str(root), lambda _: None, threading.Event())
                    actual = conn.execute("SELECT id, content_hash FROM image").fetchall()
                    self.assertEqual([tuple(row) for row in actual], [tuple(original)])
                    location = conn.execute("SELECT path, image_id FROM image_location").fetchone()
                    self.assertEqual(tuple(location), (str(photo), original["id"]))
                finally:
                    conn.close()

    def test_source_change_after_index_mutation_discards_phantom_embedding(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            first = root / "a.png"
            second = root / "b.png"
            Image.new("RGB", (32, 32), "red").save(first)
            Image.new("RGB", (32, 32), "blue").save(second)
            model = Mock()
            model.detect_and_embed.return_value = [
                {"bbox": (1, 2, 10, 12), "embedding": np.ones(512, dtype=np.float32)}
            ]
            poisoned_index, fresh_index = Mock(), Mock()
            fresh_index.add_and_assign.return_value = (np.array([7]), None)

            def index_first_face(*_args, **_kwargs):
                Image.new("RGB", (48, 48), "green").save(first)
                return np.array([99]), None

            poisoned_index.add_and_assign.side_effect = index_first_face
            resources = Mock()
            resources.get_model.return_value = model
            resources.get_clusterer.side_effect = [poisoned_index, fresh_index]

            with (
                patch.object(schema, "DB_PATH", str(root / "database.sqlite")),
                patch("backend.services.pipeline.get_import_worker_count", return_value=1),
            ):
                schema.init_db()
                ImportProcessor(resources).process(str(root), lambda _: None, threading.Event())
                conn = schema.get_conn()
                try:
                    faces = conn.execute(
                        "SELECT image.path, face.cluster_id FROM image JOIN face ON face.image_id = image.id"
                    ).fetchall()
                    self.assertEqual([tuple(row) for row in faces], [(str(second), 7)])
                    self.assertIsNone(conn.execute("SELECT id FROM cluster WHERE id = 99").fetchone())
                finally:
                    conn.close()

            resources.reset_clusterer.assert_called_once_with(poisoned_index)
            fresh_index.add_and_assign.assert_called_once()

    def test_source_change_after_shared_analysis_preserves_previous_library_entry(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photos = root / "photos"
            photos.mkdir()
            photo = photos / "photo.png"
            Image.new("RGB", (24, 24), "red").save(photo)
            original_hash = ImagePreparer.hash_image(photo).content_hash
            alternate = root / "alternate.png"
            alternate.write_bytes(photo.read_bytes())
            embedding = np.zeros(512, dtype=np.float32)
            embedding[0] = 1
            resources = Mock()
            clusterer = resources.get_clusterer.return_value
            shared = Mock()
            shared.available_for.return_value = True
            shared.analyze.return_value = SimpleNamespace(
                state="reused",
                faces=[{"bbox": (1, 2, 10, 12), "embedding": embedding}],
                geometry=(1, 32, 32),
            )

            def replace_source_during_index_update(*_args, **_kwargs):
                replacement = root / "replacement.tmp"
                Image.new("RGB", (48, 48), "green").save(replacement, format="PNG")
                replacement.replace(photo)
                return np.array([99]), None

            clusterer.add_and_assign.side_effect = replace_source_during_index_update
            with patch.object(schema, "DB_PATH", str(root / "database.sqlite")):
                schema.init_db(scan_sources=False)
                with closing(schema.get_conn()) as conn, conn:
                    conn.execute("INSERT INTO person(id, name) VALUES (1, 'Anna')")
                    conn.execute("INSERT INTO cluster(id, person_id) VALUES (1, 1)")
                    conn.execute(
                        """INSERT INTO image(id, path, directory, filename, content_hash, processed_at,
                                             raw_width, raw_height, exif_orientation)
                           VALUES (1, ?, ?, ?, ?, 'processed', 24, 24, 1)""",
                        (str(photo), str(photos), photo.name, original_hash),
                    )
                    conn.executemany(
                        "INSERT INTO image_location(image_id, path, directory, filename) VALUES (1, ?, ?, ?)",
                        [(str(photo), str(photos), photo.name), (str(alternate), str(root), alternate.name)],
                    )
                    conn.execute(
                        "INSERT INTO face(id, image_id, cluster_id, embedding) VALUES (1, 1, 1, ?)",
                        (embedding.tobytes(),),
                    )

                Image.new("RGB", (32, 32), "blue").save(photo)
                analyzed_hash = ImagePreparer.hash_image(photo).content_hash
                with self.assertRaisesRegex(ImportFailed, "während des Imports geändert"):
                    ImportProcessor(resources, shared_analysis=shared).process(
                        str(photos), lambda _: None, threading.Event()
                    )

                with closing(schema.get_conn()) as conn:
                    images = conn.execute("SELECT id, content_hash, raw_width FROM image").fetchall()
                    locations = conn.execute("SELECT image_id, path FROM image_location").fetchall()
                    faces = conn.execute(
                        """SELECT f.id, f.cluster_id, p.name, f.embedding FROM face f
                           JOIN cluster c ON c.id = f.cluster_id JOIN person p ON p.id = c.person_id"""
                    ).fetchall()
                    self.assertEqual([tuple(row) for row in images], [(1, original_hash, 24)])
                    self.assertEqual({tuple(row) for row in locations}, {(1, str(photo)), (1, str(alternate))})
                    self.assertEqual([tuple(row) for row in faces], [(1, 1, "Anna", embedding.tobytes())])
                    self.assertIsNone(conn.execute("SELECT id FROM cluster WHERE id = 99").fetchone())
                self.assertNotEqual(ImagePreparer.hash_image(photo).content_hash, analyzed_hash)

            shared.analyze.assert_called_once_with(resources.get_model.return_value, str(photo), analyzed_hash)
            resources.get_model.return_value.detect_and_embed.assert_not_called()
            resources.reset_clusterer.assert_called_once_with(clusterer)

    def test_model_initialization_failure_is_fatal_without_partial_image(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            for index in range(2):
                Image.new("RGB", (32, 32), (index * 100, 0, 0)).save(root / f"{index}.png")
            resources = Mock()
            resources.get_model.side_effect = RuntimeError("model unavailable")
            progress = {}

            with patch.object(schema, "DB_PATH", str(root / "database.sqlite")):
                schema.init_db()
                with self.assertRaisesRegex(ImportFailed, "model unavailable"):
                    ImportProcessor(resources).process(str(root), progress.update, threading.Event())
                conn = schema.get_conn()
                try:
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM image").fetchone()[0], 0)
                finally:
                    conn.close()

            resources.get_model.assert_called_once()
            self.assertNotEqual(progress["stage"], "finalizing")

    def test_missing_face_model_registers_photos_and_resume_only_analyzes_matching_pending_files(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photos = root / "photos"
            photos.mkdir()
            one, two = photos / "one.png", photos / "two.png"
            Image.new("RGB", (42, 32), "red").save(one)
            Image.new("RGB", (32, 42), "blue").save(two)
            original_two = two.read_bytes()
            job_id = "deferred-test"

            with patch.object(schema, "DB_PATH", str(root / "database.sqlite")):
                schema.init_db()
                ImportJobRepository().insert(ImportJob(job_id, str(photos)))
                resources = ImportResources()
                with patch.object(resources, "get_model", side_effect=FaceModelUnavailable()) as load_model:
                    with self.assertRaises(ImportFaceAnalysisPending):
                        ImportProcessor(resources).process(
                            str(photos),
                            lambda _progress: None,
                            threading.Event(),
                            import_job_id=job_id,
                        )
                load_model.assert_called_once()

                with closing(schema.get_conn()) as conn:
                    saved = conn.execute(
                        """SELECT i.id, i.filename, i.processed_at, i.raw_width, pa.content_hash, i.content_hash
                           FROM image i JOIN pending_face_analysis pa ON pa.image_id = i.id ORDER BY i.filename"""
                    ).fetchall()
                    self.assertEqual(len(saved), 2)
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM image_location").fetchone()[0], 2)
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM face").fetchone()[0], 0)
                self.assertEqual([row["raw_width"] for row in saved], [42, 32])
                self.assertTrue(all(row["processed_at"] is None and row[4] == row[5] for row in saved))
                self.assertTrue(storage.get_image_detail_rows(saved[0]["id"])[0]["face_analysis_pending"])
                self.assertTrue(
                    all(
                        row["face_analysis_pending"]
                        for row in image_listing.list_images_page(all_photos=True, import_job_id=job_id)[0]
                    )
                )

                # Another process can reopen this library. A new file in the
                # folder and changed bytes at the old path are not this job.
                schema.init_db()
                model = Mock()
                model.detect_and_embed.return_value = []
                with patch.object(resources, "get_model", return_value=model) as restored_model:
                    with self.assertRaises(ImportFaceAnalysisPending):
                        ImportProcessor(resources).process(
                            str(photos),
                            lambda _progress: None,
                            threading.Event(),
                            import_job_id=job_id,
                        )
                    restored_model.assert_not_called()
                Image.new("RGB", (32, 40), "green").save(two)
                Image.new("RGB", (32, 32), "yellow").save(photos / "new.png")
                with patch.object(resources, "get_model", return_value=model):
                    with self.assertRaises(ImportFaceAnalysisPending):
                        ImportProcessor(resources).process(
                            str(photos),
                            lambda _progress: None,
                            threading.Event(),
                            import_job_id=job_id,
                            pending_analysis_only=True,
                        )
                    model.detect_and_embed.assert_called_once()
                    with closing(schema.get_conn()) as conn:
                        self.assertEqual(conn.execute("SELECT COUNT(*) FROM image").fetchone()[0], 2)
                        self.assertEqual(
                            conn.execute("SELECT image_id FROM pending_face_analysis").fetchone()[0], saved[1]["id"]
                        )
                    self.assertFalse(storage.get_image_detail_rows(saved[0]["id"])[0]["face_analysis_pending"])

                    two.write_bytes(original_two)
                    ImportProcessor(resources).process(
                        str(photos),
                        lambda _progress: None,
                        threading.Event(),
                        import_job_id=job_id,
                        pending_analysis_only=True,
                    )

                self.assertEqual(model.detect_and_embed.call_count, 2)
                with closing(schema.get_conn()) as conn:
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM pending_face_analysis").fetchone()[0], 0)
                    self.assertEqual(
                        [
                            row[0]
                            for row in conn.execute(
                                "SELECT id FROM image WHERE processed_at IS NOT NULL ORDER BY filename"
                            )
                        ],
                        [row["id"] for row in saved],
                    )

    def test_no_successful_inference_is_reported_as_failed(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            Image.new("RGB", (32, 32), "red").save(root / "photo.png")
            model = Mock()
            model.detect_and_embed.side_effect = RuntimeError("inference failed")
            resources = Mock()
            resources.get_model.return_value = model
            progress = {}

            with patch.object(schema, "DB_PATH", str(root / "database.sqlite")):
                schema.init_db()
                with self.assertRaisesRegex(ImportFailed, "inference failed"):
                    ImportProcessor(resources).process(str(root), progress.update, threading.Event())
                conn = schema.get_conn()
                try:
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM image").fetchone()[0], 0)
                finally:
                    conn.close()

            model.detect_and_embed.assert_called_once()
            self.assertNotEqual(progress["stage"], "finalizing")

    def test_parallel_preparation_imports_images_and_reports_progress(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photo_dir = root / "photos"
            photo_dir.mkdir()
            for index in range(3):
                Image.new("RGB", (32, 32), color=(index * 100, 0, 0)).save(photo_dir / f"photo-{index}.jpg")

            model = Mock(compute_mode="gpu")
            model.detect_and_embed.return_value = []
            resources = Mock()
            resources.get_model.return_value = model
            resources.get_clusterer.return_value = Mock()
            progress = {}
            stages = []

            def update(changes):
                progress.update(changes)
                if "stage" in changes:
                    stages.append(changes["stage"])

            db_path = root / "database.sqlite"
            with (
                patch.object(schema, "DB_PATH", str(db_path)),
                patch(
                    "backend.services.pipeline.get_import_worker_count",
                    return_value=2,
                ),
            ):
                schema.init_db()
                ImportProcessor(resources).process(
                    str(photo_dir),
                    update,
                    threading.Event(),
                )

                conn = schema.get_conn()
                processed_count = conn.execute("SELECT COUNT(*) FROM image WHERE processed_at IS NOT NULL").fetchone()[
                    0
                ]
                conn.close()

            self.assertEqual(processed_count, 3)
            self.assertEqual(model.detect_and_embed.call_count, 3)
            self.assertEqual(resources.get_clusterer.call_count, 3)
            self.assertEqual(progress["processed_images"], 3)
            self.assertEqual(progress["stage"], "finalizing")
            self.assertEqual(progress["stage_current"], 3)
            self.assertEqual(
                stages,
                [
                    "scanning",
                    "hashing",
                    "processing",
                    "loading_model",
                    "loading_index",
                    "processing",
                    "finalizing",
                ],
            )

    def test_stale_cluster_proposal_cannot_join_confirmed_person(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            db_path = root / "database.sqlite"
            image_path = root / "photo.jpg"
            Image.new("RGB", (32, 32), color=(80, 40, 20)).save(image_path)

            model = Mock()
            embedding = np.zeros(512, dtype=np.float32)
            model.detect_and_embed.return_value = [
                {"bbox": (1, 2, 10, 12), "embedding": embedding},
                {"bbox": (4, 5, 9, 11), "embedding": embedding},
            ]
            clusterer = Mock()
            clusterer.add_and_assign.return_value = (
                np.array([7]),
                None,
            )

            with patch.object(schema, "DB_PATH", str(db_path)):
                schema.init_db()
                conn = schema.get_conn()
                conn.execute("INSERT INTO person(id, name) VALUES (1, 'Anna')")
                conn.execute("INSERT INTO cluster(id, label, person_id) VALUES (7, 'Anna', 1)")
                image_id = conn.execute(
                    "INSERT INTO image(path, directory, filename) VALUES (?, ?, ?)",
                    (str(image_path), str(root), image_path.name),
                ).lastrowid
                conn.commit()

                ImportProcessor()._process_image(
                    conn.cursor(),
                    conn,
                    image_id,
                    np.zeros((32, 32, 3), dtype=np.uint8),
                    model,
                    clusterer,
                    lambda _changes: None,
                )

                rows = conn.execute(
                    """
                    SELECT f.cluster_id, c.person_id
                    FROM face f JOIN cluster c ON c.id = f.cluster_id
                    ORDER BY f.id
                    """
                ).fetchall()
                conn.close()

            self.assertEqual(len(rows), 2)
            self.assertTrue(all(row["cluster_id"] != 7 for row in rows))
            self.assertEqual(rows[0]["cluster_id"], rows[1]["cluster_id"])
            self.assertTrue(all(row["person_id"] is None for row in rows))

    def test_face_detection_does_not_hold_sqlite_writer(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            db_path = root / "database.sqlite"
            image_path = root / "photo.jpg"
            Image.new("RGB", (16, 16), color=(20, 40, 80)).save(image_path)
            detection_started = threading.Event()
            allow_detection_to_finish = threading.Event()
            failure = []

            model = Mock()

            def detect(_image):
                detection_started.set()
                allow_detection_to_finish.wait(2)
                return []

            model.detect_and_embed.side_effect = detect

            with patch.object(schema, "DB_PATH", str(db_path)):
                schema.init_db()
                seed = schema.get_conn()
                image_id = seed.execute(
                    "INSERT INTO image(path, directory, filename) VALUES (?, ?, ?)",
                    (str(image_path), str(root), image_path.name),
                ).lastrowid
                seed.commit()
                seed.close()

                def run_processing():
                    connection = schema.get_conn()
                    try:
                        ImportProcessor()._process_image(
                            connection.cursor(),
                            connection,
                            image_id,
                            np.zeros((16, 16, 3), dtype=np.uint8),
                            model,
                            Mock(),
                            lambda _changes: None,
                        )
                    except Exception as exc:  # pragma: no cover - asserted below
                        failure.append(exc)
                    finally:
                        connection.close()

                worker = threading.Thread(target=run_processing)
                worker.start()
                self.assertTrue(detection_started.wait(1))

                interactive = sqlite3.connect(db_path, timeout=0.2)
                try:
                    interactive.execute("INSERT INTO person(name) VALUES ('Bob')")
                    interactive.commit()
                finally:
                    interactive.close()
                    allow_detection_to_finish.set()
                worker.join(timeout=2)

            self.assertFalse(worker.is_alive())
            self.assertEqual(failure, [])

    def test_cancellation_stops_before_the_next_image(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photo_dir = root / "photos"
            photo_dir.mkdir()
            for index in range(3):
                Image.new("RGB", (32, 32), color=(index * 100, 0, 0)).save(photo_dir / f"photo-{index}.jpg")

            cancel_event = threading.Event()
            model = Mock(compute_mode="gpu")

            def detect(_):
                cancel_event.set()
                return []

            model.detect_and_embed.side_effect = detect
            resources = Mock()
            resources.get_model.return_value = model
            resources.get_clusterer.return_value = Mock()
            db_path = root / "database.sqlite"

            with (
                patch.object(schema, "DB_PATH", str(db_path)),
                patch(
                    "backend.services.pipeline.get_import_worker_count",
                    return_value=2,
                ),
            ):
                schema.init_db()
                with self.assertRaises(ImportCancelled):
                    ImportProcessor(resources).process(
                        str(photo_dir),
                        lambda changes: None,
                        cancel_event,
                    )

                conn = schema.get_conn()
                processed_count = conn.execute("SELECT COUNT(*) FROM image WHERE processed_at IS NOT NULL").fetchone()[
                    0
                ]
                conn.close()

            self.assertEqual(processed_count, 1)
            self.assertEqual(model.detect_and_embed.call_count, 1)

    def test_processing_can_start_before_all_hashes_finish(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photo_dir = root / "photos"
            photo_dir.mkdir()
            first = photo_dir / "first.jpg"
            second = photo_dir / "second.jpg"
            Image.new("RGB", (32, 32), color=(100, 0, 0)).save(first)
            Image.new("RGB", (32, 32), color=(0, 100, 0)).save(second)

            second_hash_blocked = threading.Event()
            model_called = threading.Event()

            real_hash_image = ImagePreparer.hash_image

            def slow_hash(path):
                if path == second:
                    second_hash_blocked.wait(1)
                return real_hash_image(path)

            model = Mock(compute_mode="gpu")
            model.detect_and_embed.return_value = []

            def detect(_):
                model_called.set()
                return []

            model.detect_and_embed.side_effect = detect
            resources = Mock()
            resources.get_model.return_value = model
            resources.get_clusterer.return_value = Mock()
            db_path = root / "database.sqlite"

            with (
                patch.object(schema, "DB_PATH", str(db_path)),
                patch.object(ImagePreparer, "hash_image", side_effect=slow_hash),
                patch(
                    "backend.services.pipeline.get_import_worker_count",
                    return_value=2,
                ),
            ):
                schema.init_db()

                def run_import():
                    ImportProcessor(resources).process(
                        str(photo_dir),
                        lambda changes: None,
                        threading.Event(),
                    )

                thread = threading.Thread(target=run_import)
                thread.start()

                deadline = time.monotonic() + 1
                while time.monotonic() < deadline and not model_called.is_set():
                    time.sleep(0.01)

                self.assertTrue(model_called.is_set())
                self.assertFalse(second_hash_blocked.is_set())
                second_hash_blocked.set()
                thread.join(timeout=5)
                self.assertFalse(thread.is_alive())

                conn = schema.get_conn()
                processed_count = conn.execute("SELECT COUNT(*) FROM image WHERE processed_at IS NOT NULL").fetchone()[
                    0
                ]
                conn.close()

                self.assertEqual(processed_count, 2)

            resumed_model = Mock(compute_mode="gpu")
            resumed_model.detect_and_embed.return_value = []
            resumed_resources = Mock()
            resumed_resources.get_model.return_value = resumed_model
            resumed_resources.get_clusterer.return_value = Mock()

            with (
                patch.object(schema, "DB_PATH", str(db_path)),
                patch(
                    "backend.services.pipeline.get_import_worker_count",
                    return_value=2,
                ),
            ):
                ImportProcessor(resumed_resources).process(
                    str(photo_dir),
                    lambda changes: None,
                    threading.Event(),
                )
                conn = schema.get_conn()
                resumed_count = conn.execute("SELECT COUNT(*) FROM image WHERE processed_at IS NOT NULL").fetchone()[0]
                conn.close()

            self.assertEqual(resumed_count, 2)
            self.assertEqual(resumed_model.detect_and_embed.call_count, 0)

    def test_common_photo_formats_are_analyzed_and_have_thumbnails(self):
        formats = {
            "photo.AVIF": "AVIF",
            "photo.bmp": "BMP",
            "photo.gif": "GIF",
            "photo.jfif": "JPEG",
            "photo.tif": "TIFF",
            "photo.tiff": "TIFF",
            "photo.WebP": "WEBP",
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photos = root / "photos"
            photos.mkdir()
            exif = Image.Exif()
            exif[274] = 6
            for index, (filename, image_format) in enumerate(formats.items()):
                with Image.new("RGB", (40, 24), color=(index * 30, 70, 120)) as image:
                    if image_format == "GIF":
                        with Image.new("RGB", image.size, "yellow") as second_frame:
                            image.save(photos / filename, image_format, save_all=True, append_images=[second_frame])
                    elif filename == "photo.tif":
                        image.save(photos / filename, image_format, exif=exif)
                    else:
                        image.save(photos / filename, image_format)
            resources = Mock()
            model = resources.get_model.return_value
            model.detect_and_embed.return_value = []
            progress = {}
            with (
                patch.object(schema, "DB_PATH", str(root / "library.sqlite")),
                patch.dict(os.environ, {"FACE_MANAGER_DATA_DIR": str(root)}),
            ):
                schema.init_db(scan_sources=False)
                ImportProcessor(resources).process(str(photos), progress.update, threading.Event())
                with closing(schema.get_conn()) as conn:
                    imported = conn.execute(
                        "SELECT id, filename, content_hash, raw_width, raw_height FROM image WHERE processed_at IS NOT NULL"
                    ).fetchall()
                self.assertEqual({row["filename"] for row in imported}, formats.keys())
                self.assertEqual(progress["added_images"], len(formats))
                for image in imported:
                    with self.subTest(filename=image["filename"]):
                        dimensions = (24, 40) if image["filename"] == "photo.tif" else (40, 24)
                        self.assertEqual((image["raw_width"], image["raw_height"]), dimensions)
                        thumbnail = get_cached_image_thumbnail(image["id"], image["content_hash"])
                        self.assertIsNotNone(thumbnail)
                        with Image.open(thumbnail) as preview:
                            self.assertEqual(preview.size, dimensions)
                            if image["filename"] == "photo.gif":
                                np.testing.assert_allclose(preview.getpixel((0, 0)), (60, 70, 120), atol=3)
            self.assertEqual(model.detect_and_embed.call_count, len(formats))

    def test_repeat_import_skips_unchanged_hashing_and_inference(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photo_dir = root / "photos"
            photo_dir.mkdir()
            for index in range(3):
                Image.new("RGB", (32, 32), color=(index * 100, 0, 0)).save(photo_dir / f"photo-{index}.jpg")
            raw = photo_dir / "unsupported.DNG"
            raw.touch()
            (photo_dir / "camera.CR3").touch()
            (photo_dir / "notes.txt").touch()
            staging = photo_dir / ".fm"
            staging.mkdir()
            (staging / "private.cr3").touch()

            model = Mock(compute_mode="gpu")
            model.detect_and_embed.return_value = []
            resources = Mock()
            resources.get_model.return_value = model
            resources.get_clusterer.return_value = Mock()
            processor = ImportProcessor(resources)
            db_path = root / "database.sqlite"
            result = {}

            with (
                patch.object(schema, "DB_PATH", str(db_path)),
                patch(
                    "backend.services.pipeline.get_import_worker_count",
                    return_value=2,
                ),
                patch.object(
                    ImagePreparer,
                    "hash_image",
                    wraps=ImagePreparer.hash_image,
                ) as hash_image,
            ):
                schema.init_db()
                processor.process(
                    str(photo_dir),
                    result.update,
                    threading.Event(),
                )
                self.assertEqual((result["added_images"], result["known_images"]), (3, 0))
                self.assertEqual(
                    result["unsupported_format_scan"],
                    {
                        "counts": {"cr3": 1, "dng": 1},
                        "scope": "folder",
                        "complete": True,
                    },
                )
                first_inference_count = model.detect_and_embed.call_count
                result.clear()
                raw.unlink()
                processor.process(
                    str(photo_dir),
                    result.update,
                    threading.Event(),
                )
                self.assertEqual((result["added_images"], result["known_images"]), (0, 3))
                self.assertEqual(
                    result["unsupported_format_scan"],
                    {
                        "counts": {"cr3": 1},
                        "scope": "folder",
                        "complete": True,
                    },
                )

            self.assertEqual(first_inference_count, 3)
            self.assertEqual(model.detect_and_embed.call_count, 3)
            self.assertEqual(hash_image.call_count, 3)

    def test_duplicate_content_in_one_request_is_inferred_once(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photo_dir = root / "photos"
            photo_dir.mkdir()
            first = photo_dir / "first.jpg"
            duplicate = photo_dir / "duplicate.jpg"
            Image.new("RGB", (32, 32), color=(100, 20, 30)).save(first)
            duplicate.write_bytes(first.read_bytes())
            (photo_dir / "damaged.jpg").write_bytes(b"not a JPEG")
            result = {}

            model = Mock(compute_mode="gpu")
            model.detect_and_embed.return_value = []
            resources = Mock()
            resources.get_model.return_value = model
            resources.get_clusterer.return_value = Mock()
            db_path = root / "database.sqlite"

            with (
                patch.object(schema, "DB_PATH", str(db_path)),
                patch(
                    "backend.services.pipeline.get_import_worker_count",
                    return_value=2,
                ),
            ):
                schema.init_db()
                ImportProcessor(resources).process(
                    str(photo_dir),
                    result.update,
                    threading.Event(),
                )
                conn = schema.get_conn()
                image_count = conn.execute("SELECT COUNT(*) FROM image").fetchone()[0]
                location_count = conn.execute("SELECT COUNT(*) FROM image_location").fetchone()[0]
                conn.close()

            self.assertEqual(model.detect_and_embed.call_count, 1)
            self.assertEqual(image_count, 1)
            self.assertEqual(location_count, 2)
            self.assertEqual((result["added_images"], result["known_images"], result["unreadable_images"]), (1, 1, 1))

    def test_moved_duplicate_is_registered_without_new_inference(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            first_dir = root / "first"
            second_dir = root / "second"
            first_dir.mkdir()
            second_dir.mkdir()
            first = first_dir / "photo.jpg"
            moved_copy = second_dir / "moved.jpg"
            Image.new("RGB", (32, 32), color=(100, 20, 30)).save(first)

            model = Mock(compute_mode="gpu")
            model.detect_and_embed.return_value = []
            resources = Mock()
            resources.get_model.return_value = model
            resources.get_clusterer.return_value = Mock()
            processor = ImportProcessor(resources)
            db_path = root / "database.sqlite"

            with (
                patch.object(schema, "DB_PATH", str(db_path)),
                patch(
                    "backend.services.pipeline.get_import_worker_count",
                    return_value=2,
                ),
            ):
                schema.init_db()
                processor.process(
                    str(first_dir),
                    lambda changes: None,
                    threading.Event(),
                )
                moved_copy.write_bytes(first.read_bytes())
                processor.process(
                    str(second_dir),
                    lambda changes: None,
                    threading.Event(),
                )
                conn = schema.get_conn()
                image_count = conn.execute("SELECT COUNT(*) FROM image").fetchone()[0]
                location_count = conn.execute("SELECT COUNT(*) FROM image_location").fetchone()[0]
                conn.close()

            self.assertEqual(model.detect_and_embed.call_count, 1)
            self.assertEqual(image_count, 1)
            self.assertEqual(location_count, 2)

    def test_new_location_removes_missing_old_location(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            first_dir = root / "first"
            second_dir = root / "second"
            first_dir.mkdir()
            second_dir.mkdir()
            first = first_dir / "photo.jpg"
            moved = second_dir / "moved.jpg"
            Image.new("RGB", (32, 32), color=(100, 20, 30)).save(first)

            model = Mock(compute_mode="gpu")
            model.detect_and_embed.return_value = []
            resources = Mock()
            resources.get_model.return_value = model
            resources.get_clusterer.return_value = Mock()
            processor = ImportProcessor(resources)
            db_path = root / "database.sqlite"

            with (
                patch.object(schema, "DB_PATH", str(db_path)),
                patch(
                    "backend.services.pipeline.get_import_worker_count",
                    return_value=2,
                ),
            ):
                schema.init_db()
                processor.process(
                    str(first_dir),
                    lambda changes: None,
                    threading.Event(),
                )
                moved.write_bytes(first.read_bytes())
                first.unlink()
                processor.process(
                    str(second_dir),
                    lambda changes: None,
                    threading.Event(),
                )
                conn = schema.get_conn()
                locations = [
                    row["path"] for row in conn.execute("SELECT path FROM image_location ORDER BY path").fetchall()
                ]
                canonical_path = conn.execute("SELECT path FROM image").fetchone()["path"]
                conn.close()

            self.assertEqual(model.detect_and_embed.call_count, 1)
            self.assertEqual(locations, [str(moved)])
            self.assertEqual(canonical_path, str(moved))

    def test_duplicate_preserves_offline_location_and_import_prewarms_committed_ids(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            first_dir, copy_dir = root / "first", root / "copy"
            first_dir.mkdir()
            copy_dir.mkdir()
            first, copy = first_dir / "photo.jpg", copy_dir / "photo.jpg"
            exif = Image.Exif()
            exif[274] = 6
            Image.new("RGB", (64, 32), "teal").save(first, exif=exif)
            copy.write_bytes(first.read_bytes())
            upright_box = (4, 5, 10, 12)
            raw_box = (5, 18, 12, 10)
            resources = Mock()
            model = resources.get_model.return_value
            model.detect_and_embed.return_value = [{"bbox": upright_box, "embedding": np.zeros(512, dtype=np.float32)}]
            resources.get_clusterer.return_value.add_and_assign.return_value = (np.array([1]), None)
            processor = ImportProcessor(resources)
            with (
                patch.object(schema, "DB_PATH", str(root / "db.sqlite")),
                patch.dict(os.environ, {"FACE_MANAGER_DATA_DIR": str(root)}),
            ):
                schema.init_db()
                processor.process(str(first_dir), lambda changes: None, threading.Event())
                first_dir.rename(root / "offline-volume")
                processor.process(str(copy_dir), lambda changes: None, threading.Event())
                copy.unlink()
                with closing(schema.get_conn()) as conn:
                    image = conn.execute(
                        "SELECT id, content_hash, raw_width, raw_height, exif_orientation FROM image"
                    ).fetchone()
                    face = conn.execute("SELECT id, bbox_x, bbox_y, bbox_w, bbox_h FROM face").fetchone()
                    paths = {row[0] for row in conn.execute("SELECT path FROM image_location")}
                self.assertEqual(paths, {str(first), str(copy)})
                self.assertEqual(tuple(image)[2:], (64, 32, 6))
                self.assertEqual(tuple(face)[1:], raw_box)
                thumbnail = get_cached_image_thumbnail(image["id"], image["content_hash"])
                self.assertIsNotNone(thumbnail)
                with Image.open(thumbnail) as preview:
                    self.assertEqual(preview.size, (32, 64))
                self.assertIsNotNone(get_cached_face_thumbnail(face["id"], image["content_hash"], raw_box))
            self.assertEqual(model.detect_and_embed.call_count, 1)
            self.assertEqual(model.detect_and_embed.call_args.args[0].shape, (64, 32, 3))

    def test_preview_failure_after_commit_does_not_undo_import(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            Image.new("RGB", (32, 32), "teal").save(root / "photo.jpg")
            resources = Mock()
            resources.get_model.return_value.detect_and_embed.return_value = []

            def fail_write(*_):
                with sqlite3.connect(root / "db.sqlite", timeout=0.1) as conn:
                    conn.execute("INSERT INTO person(name) VALUES ('Interactive')")
                raise OSError("cache is read-only")

            with (
                patch.object(schema, "DB_PATH", str(root / "db.sqlite")),
                patch("backend.services.pipeline.write_image_thumbnail", side_effect=fail_write),
            ):
                schema.init_db()
                ImportProcessor(resources).process(str(root), lambda changes: None, threading.Event())
                with closing(schema.get_conn()) as conn:
                    self.assertIsNotNone(conn.execute("SELECT processed_at FROM image").fetchone()[0])
                    self.assertEqual(conn.execute("SELECT name FROM person").fetchone()[0], "Interactive")

    def test_new_location_removes_only_verified_old_path_with_changed_content(self):
        for recorded_device in (True, False):
            with self.subTest(recorded_device=recorded_device):
                self.check_new_location_with_changed_old_path(recorded_device)

    def check_new_location_with_changed_old_path(self, recorded_device):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            first_dir = root / "first"
            second_dir = root / "second"
            first_dir.mkdir()
            second_dir.mkdir()
            first = first_dir / "photo.jpg"
            copy = second_dir / "copy.jpg"
            Image.new("RGB", (32, 32), color=(100, 20, 30)).save(first)
            original_bytes = first.read_bytes()

            model = Mock(compute_mode="gpu")
            model.detect_and_embed.return_value = []
            resources = Mock()
            resources.get_model.return_value = model
            resources.get_clusterer.return_value = Mock()
            processor = ImportProcessor(resources)
            db_path = root / "database.sqlite"

            with (
                patch.object(schema, "DB_PATH", str(db_path)),
                patch(
                    "backend.services.pipeline.get_import_worker_count",
                    return_value=2,
                ),
            ):
                schema.init_db()
                processor.process(
                    str(first_dir),
                    lambda changes: None,
                    threading.Event(),
                )
                if not recorded_device:
                    with closing(schema.get_conn()) as conn, conn:
                        conn.execute("UPDATE image_location SET file_device = NULL WHERE path = ?", (str(first),))
                Image.new("RGB", (32, 32), color=(200, 20, 30)).save(first)
                copy.write_bytes(original_bytes)
                processor.process(
                    str(second_dir),
                    lambda changes: None,
                    threading.Event(),
                )
                conn = schema.get_conn()
                locations = [
                    row["path"] for row in conn.execute("SELECT path FROM image_location ORDER BY path").fetchall()
                ]
                conn.close()

            self.assertEqual(model.detect_and_embed.call_count, 1)
            self.assertEqual(set(locations), {str(copy)} if recorded_device else {str(first), str(copy)})

    def test_changed_file_at_only_location_preserves_registered_photo(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photo_dir = root / "photos"
            photo_dir.mkdir()
            photo = photo_dir / "photo.jpg"
            Image.new("RGB", (32, 32), color=(10, 20, 30)).save(photo)
            photo.write_bytes(photo.read_bytes().ljust(1024, b"\0"))
            original = photo.stat()
            original_hash = ImagePreparer.hash_image(photo).content_hash

            model = Mock(compute_mode="gpu")
            model.detect_and_embed.return_value = []
            resources = Mock()
            resources.get_model.return_value = model
            resources.get_clusterer.return_value = Mock()
            processor = ImportProcessor(resources)
            db_path = root / "database.sqlite"

            with (
                patch.object(schema, "DB_PATH", str(db_path)),
                patch(
                    "backend.services.pipeline.get_import_worker_count",
                    return_value=1,
                ),
            ):
                schema.init_db()
                processor.process(
                    str(photo_dir),
                    lambda changes: None,
                    threading.Event(),
                )
                replacement = root / "replacement.jpg"
                Image.new("RGB", (32, 32), color=(200, 20, 30)).save(replacement)
                replacement.write_bytes(replacement.read_bytes().ljust(1024, b"\0"))
                os.utime(replacement, ns=(original.st_atime_ns, original.st_mtime_ns))
                replacement.replace(photo)
                self.assertEqual(photo.stat().st_size, original.st_size)
                self.assertEqual(photo.stat().st_mtime_ns, original.st_mtime_ns)
                with self.assertRaisesRegex(ImportFailed, "alte Bibliothekseintrag bleibt erhalten"):
                    processor.process(str(photo_dir), lambda _: None, threading.Event())
                conn = schema.get_conn()
                hashes = [row[0] for row in conn.execute("SELECT content_hash FROM image")]
                location_count = conn.execute("SELECT COUNT(*) FROM image_location").fetchone()[0]
                conn.close()

            self.assertEqual(model.detect_and_embed.call_count, 1)
            self.assertEqual(hashes, [original_hash])
            self.assertEqual(location_count, 1)

    def test_changed_duplicate_path_preserves_other_location(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photo_dir = root / "photos"
            photo_dir.mkdir()
            first = photo_dir / "first.jpg"
            second = photo_dir / "second.jpg"
            Image.new("RGB", (32, 32), color=(10, 20, 30)).save(first)
            second.write_bytes(first.read_bytes())

            model = Mock(compute_mode="gpu")
            model.detect_and_embed.return_value = []
            resources = Mock()
            resources.get_model.return_value = model
            resources.get_clusterer.return_value = Mock()
            processor = ImportProcessor(resources)
            db_path = root / "database.sqlite"

            with (
                patch.object(schema, "DB_PATH", str(db_path)),
                patch(
                    "backend.services.pipeline.get_import_worker_count",
                    return_value=2,
                ),
            ):
                schema.init_db()
                processor.process(
                    str(photo_dir),
                    lambda changes: None,
                    threading.Event(),
                )
                Image.new("RGB", (32, 32), color=(200, 20, 30)).save(first)
                processor.process(
                    str(photo_dir),
                    lambda changes: None,
                    threading.Event(),
                )
                conn = schema.get_conn()
                image_count = conn.execute("SELECT COUNT(*) FROM image").fetchone()[0]
                locations = conn.execute(
                    """
                    SELECT location.path, i.content_hash
                    FROM image_location location
                    JOIN image i ON i.id = location.image_id
                    ORDER BY location.path
                    """
                ).fetchall()
                conn.close()

            self.assertEqual(model.detect_and_embed.call_count, 2)
            self.assertEqual(image_count, 2)
            self.assertEqual(len(locations), 2)
            self.assertNotEqual(
                locations[0]["content_hash"],
                locations[1]["content_hash"],
            )
