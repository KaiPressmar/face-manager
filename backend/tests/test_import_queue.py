import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from backend.services.import_queue import (
    ImportJob,
    ImportJobRepository,
    ImportQueue,
    LiveStageTiming,
    StableEta,
    WAITING_FOR_SOURCE,
)
from backend.services.pipeline import ImportCancelled, ImportFaceAnalysisPending, ImportSourceUnavailable


class RecordingProcessor:
    def __init__(self):
        self.started = []
        self.release = threading.Event()
        self.active_count = 0
        self.max_active_count = 0

    def process(self, folder_path, progress_callback, cancel_event):
        self.started.append(folder_path)
        self.active_count += 1
        self.max_active_count = max(self.max_active_count, self.active_count)
        progress_callback(
            {
                "stage": "processing",
                "stage_current": 1,
                "stage_total": 2,
                "current_file": f"{folder_path}/photo.jpg",
                "total_images": 2,
                "processed_images": 1,
            }
        )
        try:
            while not self.release.wait(0.01):
                wait_if_paused = getattr(cancel_event, "wait_if_paused", None)
                if callable(wait_if_paused) and wait_if_paused():
                    raise ImportCancelled()
                if cancel_event.is_set():
                    raise ImportCancelled()
        finally:
            self.active_count -= 1


class ImportQueueTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "queue.sqlite"

        def connection_factory():
            connection = sqlite3.connect(self.db_path, timeout=30)
            connection.row_factory = sqlite3.Row
            return connection

        self.repository = ImportJobRepository(connection_factory)
        self.processor = RecordingProcessor()
        self.queue = ImportQueue(
            self.processor,
            repository=self.repository,
        )

    def tearDown(self):
        self.processor.release.set()
        self.queue.stop()
        self.temp_dir.cleanup()

    def wait_for(self, predicate, timeout=1.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(0.01)
        self.fail("Timed out waiting for queue state")

    def test_jobs_run_serially_in_queue_order(self):
        first = self.queue.enqueue("/photos/first")
        second = self.queue.enqueue("/photos/second")
        self.wait_for(
            lambda: any(
                job["id"] == first["id"] and job["stage"] == "processing" for job in self.queue.snapshot()["jobs"]
            )
        )
        self.assertEqual(self.processor.started, ["/photos/first"])
        self.assertTrue(self.queue.has_work(include_paused=False))

        snapshot = self.queue.snapshot()
        queued = next(job for job in snapshot["jobs"] if job["id"] == second["id"])
        self.assertEqual(queued["queue_position"], 1)
        self.assertEqual(self.processor.max_active_count, 1)
        running = next(job for job in snapshot["jobs"] if job["id"] == first["id"])
        self.assertEqual(running["stage"], "processing")
        self.assertEqual(running["stage_current"], 1)
        self.assertEqual(running["current_file"], "/photos/first/photo.jpg")
        self.assertIsNotNone(running["elapsed_seconds"])
        self.assertTrue(all(station["job_id"] == first["id"] for station in running["stations"]))

        self.processor.release.set()
        self.wait_for(lambda: len(self.processor.started) == 2)
        self.assertEqual(first["status"], "queued")

    def test_locked_dispatch_keeps_queued_jobs_in_fifo_order(self):
        self.queue.stop()

        def nonblocking_connection():
            conn = sqlite3.connect(self.db_path, timeout=0)
            conn.row_factory = sqlite3.Row
            return conn

        repository = ImportJobRepository(nonblocking_connection)
        self.queue = ImportQueue(self.processor, repository=repository, auto_start=False)
        first = self.queue.enqueue("/photos/first")["id"]
        second = self.queue.enqueue("/photos/second")["id"]
        previous = self.queue._jobs[first]
        previous.issue_counts = {"image_unreadable": 1}
        previous.issues = [{"path": "/photos/first/broken.jpg", "kind": "image_unreadable"}]
        repository.update(previous)
        attempted = threading.Event()
        update = repository.update

        def record_conflict(job):
            try:
                return update(job)
            except sqlite3.OperationalError:
                attempted.set()
                raise

        with patch.object(repository, "update", side_effect=record_conflict):
            with closing(nonblocking_connection()) as writer, writer:
                writer.execute("BEGIN IMMEDIATE")
                self.queue.start()
                self.assertTrue(attempted.wait(1.0))
                self.assertEqual(self.processor.started, [])
                pending = self.queue.snapshot()["jobs"]
                self.assertEqual(
                    [(job["id"], job["status"]) for job in pending], [(first, "queued"), (second, "queued")]
                )
                self.assertEqual(
                    pending[0]["issues"], [{"path": "/photos/first/broken.jpg", "kind": "image_unreadable"}]
                )
                self.assertEqual(pending[0]["issue_counts"], {"image_unreadable": 1})
                self.assertEqual(
                    writer.execute("SELECT status FROM import_job WHERE id = ?", (first,)).fetchone()[0], "queued"
                )
            self.processor.release.set()
            self.wait_for(lambda: all(job["status"] == "completed" for job in self.queue.snapshot()["jobs"]))
        self.assertEqual(self.processor.started, ["/photos/first", "/photos/second"])

    def test_failed_terminal_write_releases_slot_and_reports_error(self):
        first = self.queue.enqueue("/photos/first")
        second = self.queue.enqueue("/photos/second")
        self.wait_for(lambda: self.processor.started == ["/photos/first"])
        real_update = self.repository.update

        def fail_first_terminal_update(job):
            if job.id == first["id"] and job.status == "completed":
                raise sqlite3.OperationalError("database or disk is full")
            return real_update(job)

        with patch.object(self.repository, "update", side_effect=fail_first_terminal_update):
            self.processor.release.set()
            self.wait_for(lambda: self.processor.started == ["/photos/first", "/photos/second"])
            self.wait_for(lambda: self.queue.snapshot()["active_job_ids"] == [])
            jobs = {job["id"]: job for job in self.queue.snapshot()["jobs"]}

        self.assertEqual(jobs[first["id"]]["status"], "failed")
        self.assertIn("database or disk is full", jobs[first["id"]]["last_error"])
        self.assertEqual(jobs[second["id"]]["status"], "completed")

    def test_offline_job_reconnects_without_blocking_another_import(self):
        attempted_probes = []
        probe_started = threading.Event()
        reconnect = threading.Event()
        self.addCleanup(reconnect.set)

        def process(folder, update, _control):
            self.processor.started.append(folder)
            if folder == "/photos/offline" and not reconnect.is_set():
                update(
                    {
                        "total_images": 3,
                        "processed_images": 2,
                        "added_images": 2,
                        "known_images": 0,
                        "processed_faces_increment": 1,
                    }
                )
                raise ImportSourceUnavailable(folder)
            if folder == "/photos/offline":
                update({"total_images": 2, "processed_images": 2, "added_images": 0, "known_images": 2})

        def check(folder):
            attempted_probes.append(folder)
            if len(attempted_probes) == 1:
                raise ImportSourceUnavailable(folder)
            probe_started.set()
            reconnect.wait(3)

        with (
            patch.object(self.queue, "SOURCE_PROBE_INITIAL_DELAY", 0.02),
            patch.object(self.processor, "process", side_effect=process),
            patch("backend.services.import_queue.check_import_source", side_effect=check),
        ):
            waiting = self.queue.enqueue("/photos/offline")
            self.assertTrue(probe_started.wait(2))
            self.assertEqual(self.queue.snapshot()["waiting_for_source_count"], 1)
            self.assertEqual(self.queue.snapshot()["running_count"], 0)
            online = self.queue.enqueue("/photos/online")
            self.wait_for(
                lambda: any(
                    job["id"] == online["id"] and job["status"] == "completed" for job in self.queue.snapshot()["jobs"]
                )
            )
            self.assertEqual(self.processor.started, ["/photos/offline", "/photos/online"])
            reconnect.set()
            self.wait_for(
                lambda: any(
                    job["id"] == waiting["id"] and job["status"] == "completed" for job in self.queue.snapshot()["jobs"]
                )
            )
        self.assertEqual(self.processor.started, ["/photos/offline", "/photos/online", "/photos/offline"])
        self.assertEqual(attempted_probes, ["/photos/offline", "/photos/offline"])
        self.queue.stop()
        self.queue = ImportQueue(self.processor, repository=self.repository, auto_start=False)
        completed = next(job for job in self.queue.snapshot()["jobs"] if job["id"] == waiting["id"])
        self.assertTrue(completed["has_earlier_run"])
        self.assertEqual((completed["earlier_runs_added_images"], completed["earlier_runs_processed_faces"]), (2, 1))
        self.assertEqual(
            (completed["added_images"], completed["known_images"], completed["processed_faces"]), (0, 2, 0)
        )

    def test_parked_job_survives_restart_and_pauses_after_restore(self):
        self.queue.stop()
        self.repository.insert(ImportJob("saved", "/photos/offline", status=WAITING_FOR_SOURCE))
        self.repository.insert(ImportJob("manual", "/photos/manual", status=WAITING_FOR_SOURCE))
        self.queue = ImportQueue(self.processor, repository=self.repository, auto_start=False)
        self.assertEqual(self.queue.snapshot()["waiting_for_source_count"], 2)
        self.assertEqual(self.queue.snapshot()["queued_count"], 0)
        self.assertFalse(self.queue.has_work())
        self.assertEqual(self.queue.resume("manual")["status"], "queued")
        self.assertTrue(self.queue.has_work(include_paused=False))
        self.assertEqual(self.queue.cancel("manual")["status"], "cancelled")

        self.queue.reload_from_library()
        self.assertEqual(self.queue.snapshot()["waiting_for_source_count"], 0)
        self.assertEqual(self.queue.snapshot()["jobs"][0]["status"], "paused")
        self.assertTrue(self.queue.has_work())
        self.assertFalse(self.queue.has_work(include_paused=False))
        [stored, manual], pending = self.repository.load()
        self.assertEqual(stored.status, "paused")
        self.assertEqual(manual.status, "cancelled")
        self.assertEqual(pending, [])
        self.assertEqual(self.queue.resume("saved")["status"], "queued")

    def test_stop_and_restore_do_not_wait_for_a_stalled_source_probe(self):
        self.queue.stop()
        self.repository.insert(ImportJob("saved", "/photos/offline", status=WAITING_FOR_SOURCE))
        resume_lock = threading.RLock()
        probe_started = threading.Event()
        release_probe = threading.Event()
        self.addCleanup(release_probe.set)

        def check(_folder):
            probe_started.set()
            release_probe.wait(3)

        with (
            patch.object(ImportQueue, "SOURCE_PROBE_INITIAL_DELAY", 0.02),
            patch("backend.services.import_queue.check_import_source", side_effect=check),
        ):
            self.queue = ImportQueue(self.processor, repository=self.repository, source_resume_lock=resume_lock)
            self.assertTrue(probe_started.wait(2))
            with resume_lock:
                stopping = time.monotonic()
                self.queue.stop(timeout=0.1)
                self.assertLess(time.monotonic() - stopping, 2)
                self.queue.reload_from_library()
                self.queue.start()
                release_probe.set()
            self.wait_for(lambda: not self.queue._source_probes)
        self.assertEqual(self.processor.started, [])
        self.assertEqual(self.queue.snapshot()["jobs"][0]["status"], "paused")

    def test_relocation_retargets_dormant_jobs_atomically(self):
        self.queue.stop()
        self.repository.insert(ImportJob("wait", "/old", status=WAITING_FOR_SOURCE))
        retry_paths = [{"path": "/old/nested/photo.jpg", "kind": "image_unavailable"}]
        self.repository.insert(ImportJob("paused", "/old", status="paused", retry_paths=retry_paths))
        self.queue = ImportQueue(self.processor, repository=self.repository, auto_start=False)

        def fail(connection):
            connection.execute("CREATE TABLE registry_change (source_path TEXT)")
            raise RuntimeError("could not update registry")

        with self.assertRaisesRegex(RuntimeError, "could not update registry"):
            self.queue.relocate_source("/old", "/new", persist=fail)
        self.assertEqual([job["folder_path"] for job in self.queue.snapshot()["jobs"]], ["/old", "/old"])
        self.assertEqual(self.queue.snapshot()["waiting_for_source_count"], 1)
        [waiting, paused], _ = self.repository.load()
        self.assertEqual((waiting.folder_path, paused.retry_paths), ("/old", retry_paths))

        def save(connection):
            connection.execute("CREATE TABLE registry_change (source_path TEXT)")
            connection.execute("INSERT INTO registry_change VALUES ('/new')")

        self.assertEqual(self.queue.relocate_source("/old", "/new", persist=save), 2)
        [waiting, paused], pending = self.repository.load()
        self.assertEqual(
            [(job.folder_path, job.status) for job in (waiting, paused)],
            [
                ("/new", "queued"),
                ("/new", "paused"),
            ],
        )
        self.assertEqual(
            paused.retry_paths,
            [
                {
                    "path": str(Path("/new") / "nested" / "photo.jpg"),
                    "kind": "image_unavailable",
                }
            ],
        )
        self.assertEqual(pending, ["wait"])
        self.assertEqual(self.queue.snapshot()["waiting_for_source_count"], 0)
        self.assertEqual(
            self.queue.relocate_source(
                "/unused", "/new", persist=lambda c: c.execute("INSERT INTO registry_change VALUES ('/second')")
            ),
            0,
        )
        with sqlite3.connect(self.db_path) as connection:
            self.assertEqual(
                connection.execute("SELECT source_path FROM registry_change").fetchall(),
                [
                    ("/new",),
                    ("/second",),
                ],
            )

    def test_relocation_rejects_active_source_without_changing_queued_jobs(self):
        self.queue.enqueue("/old")
        self.queue.enqueue("/old")
        self.wait_for(lambda: self.processor.started == ["/old"])
        with patch.object(self.repository, "update_sources") as relocate:
            with self.assertRaisesRegex(ValueError, "muss erst beendet werden"):
                self.queue.relocate_source("/old", "/new")
        relocate.assert_not_called()
        self.assertEqual([job["folder_path"] for job in self.queue.snapshot()["jobs"]], ["/old", "/old"])

    def test_all_requested_source_paths_survive_restart_and_relocation(self):
        self.queue.stop()
        self.queue = ImportQueue(self.processor, repository=self.repository, auto_start=False)
        old_root = Path(self.temp_dir.name) / "old"
        new_root = old_root.with_name("new")
        filenames = [f"photo-{index}.jpg" for index in range(64)]
        job = self.queue.enqueue(
            str(old_root),
            retry_paths=[{"path": str(old_root / filename), "kind": "image_unavailable"} for filename in filenames],
        )
        self.assertNotIn("retry_paths", job)

        self.queue = ImportQueue(self.processor, repository=self.repository, auto_start=False)
        self.assertEqual(self.queue.relocate_source(str(old_root), str(new_root)), 1)
        self.queue = ImportQueue(self.processor, repository=self.repository, auto_start=False)
        with patch.object(self.processor, "process") as process:
            self.queue.start()
            self.wait_for(lambda: self.queue.snapshot()["jobs"][0]["status"] == "completed")
        self.assertEqual(process.call_count, 1)
        self.assertEqual(process.call_args.args[0], str(new_root))
        self.assertEqual(
            process.call_args.kwargs["retry_paths"],
            [{"path": str(new_root / filename), "kind": "image_unavailable"} for filename in filenames],
        )

    def test_user_pause_and_cancel_take_precedence_over_worker_source_failure(self):
        for action, expected in [(self.queue.pause, "paused"), (self.queue.cancel, "cancelled")]:
            with self.subTest(expected=expected):
                started = threading.Event()
                release = threading.Event()
                self.addCleanup(release.set)

                def process(folder, _update, _control):
                    started.set()
                    release.wait(2)
                    raise ImportSourceUnavailable(folder)

                with patch.object(self.processor, "process", side_effect=process):
                    job = self.queue.enqueue(f"/photos/{expected}")
                    self.assertTrue(started.wait(1))
                    action(job["id"])
                    release.set()
                    self.wait_for(lambda: self.queue.snapshot()["running_count"] == 0)
                self.assertEqual(self.queue.snapshot()["jobs"][-1]["status"], expected)
                self.assertEqual(self.queue.snapshot()["waiting_for_source_count"], 0)

    def test_old_warning_does_not_disable_progress_throttling(self):
        self.queue.stop()
        self.queue = ImportQueue(self.processor, repository=self.repository, auto_start=False)
        job = self.queue.enqueue("/photos/warning")
        update = self.queue._progress_callback(job["id"])

        with (
            patch("backend.services.import_queue.time.monotonic", return_value=10.0),
            patch.object(self.repository, "update", wraps=self.repository.update) as persist,
        ):
            update({"last_error": "one file was skipped"})
            update({"processed_images": 2})
            update({"processed_images": 3})
            self.assertEqual(persist.call_count, 1)

    def test_import_summary_counts_survive_reloading_completed_job(self):
        def report_skips(_folder, update, _cancel):
            update({"unavailable_images": 1, "unreadable_images": 2, "last_error": "one skipped file"})

        with patch.object(self.processor, "process", side_effect=report_skips):
            self.queue.enqueue("/photos")
            self.wait_for(lambda: self.queue.snapshot()["jobs"][0]["status"] == "completed")

        stored, _ = self.repository.load()
        self.assertEqual(stored[0].to_dict()["unavailable_images"], 1)
        self.assertEqual(stored[0].to_dict()["unreadable_images"], 2)

    def test_jobs_can_run_in_parallel_when_configured(self):
        self.processor.release.clear()
        self.queue.stop()
        self.queue = ImportQueue(
            self.processor,
            repository=self.repository,
            max_concurrent_jobs=2,
        )

        self.queue.enqueue("/photos/first")
        self.queue.enqueue("/photos/second")
        self.wait_for(lambda: len(self.processor.started) == 2)

        snapshot = self.queue.snapshot()
        self.assertEqual(snapshot["running_count"], 2)
        self.assertEqual(snapshot["max_concurrent_jobs"], 2)
        self.assertEqual(self.processor.max_active_count, 2)
        self.assertIsNone(self.queue.single_running_job_id())

    def test_only_one_running_import_without_other_work_can_be_linked(self):
        self.assertIsNone(self.queue.single_running_job_id())
        running = self.queue.enqueue("/photos/running")
        self.wait_for(lambda: self.queue.snapshot()["jobs"][0]["stage"] == "processing")

        # A nonblocking lookup may skip a dispatcher's brief lock acquisition.
        # Hold the reentrant condition while asserting exact, uncontended states.
        with self.queue._condition:
            self.assertEqual(self.queue.single_running_job_id(), running["id"])

        with patch.object(self.queue._condition, "acquire", return_value=False) as acquire:
            self.assertIsNone(self.queue.single_running_job_id())
        acquire.assert_called_once_with(False)

        with self.queue._condition:
            queued = self.queue.enqueue("/photos/queued")
            self.assertIsNone(self.queue.single_running_job_id())
            self.queue.pause(queued["id"])
            self.assertEqual(self.queue.single_running_job_id(), running["id"])

            self.queue._progress_callback(running["id"])({"stage": "finalizing"})
            self.assertIsNone(self.queue.single_running_job_id())
            self.queue._progress_callback(running["id"])({"stage": "unknown"})
            self.assertIsNone(self.queue.single_running_job_id())

    def test_overall_eta_uses_parallel_critical_path_instead_of_sum(self):
        self.queue.stop()
        self.queue = ImportQueue(
            self.processor,
            repository=self.repository,
            auto_start=False,
            max_concurrent_jobs=2,
        )
        first = self.queue.enqueue("/photos/first")
        second = self.queue.enqueue("/photos/second")
        third = self.queue.enqueue("/photos/third")
        durations = {
            "/photos/first": 120.0,
            "/photos/second": 90.0,
            "/photos/third": 60.0,
        }

        with patch.object(
            self.queue,
            "_estimate_job_total_seconds",
            side_effect=lambda job, _average: durations[job.folder_path],
        ):
            snapshot = self.queue.snapshot()

        etas = {job["id"]: job["eta_seconds"] for job in snapshot["jobs"]}
        self.assertEqual(etas[first["id"]], 120)
        self.assertEqual(etas[second["id"]], 90)
        self.assertEqual(etas[third["id"]], 150)
        self.assertEqual(snapshot["overall_eta_seconds"], 150)

    def test_large_import_eta_uses_recent_throughput_and_ignores_outlier(self):
        job = ImportJob(
            id="large-import",
            folder_path="/photos/large",
            status="running",
            created_at="2026-01-01T00:00:00+00:00",
            stage="processing",
            total_images=1000,
            processed_images=100,
            stage_current=100,
            stage_total=1000,
        )
        tracker = LiveStageTiming(
            stage="processing",
            last_progress=100,
            last_sample_at=100.0,
            samples=[1.0, 1.0, 1.0, 1.0, 1.0],
        )
        self.queue._live_stage_timing[job.id] = tracker

        with patch("backend.services.import_queue.time.monotonic", return_value=100.0):
            first_eta = self.queue._estimate_stage_remaining_seconds(job, 1000)
        tracker.observe(110, 110.0)
        job.processed_images = 110
        job.stage_current = 110
        with patch("backend.services.import_queue.time.monotonic", return_value=110.0):
            steady_eta = self.queue._estimate_stage_remaining_seconds(job, 1000)

        tracker.observe(111, 210.0)
        job.processed_images = 111
        job.stage_current = 111
        with patch("backend.services.import_queue.time.monotonic", return_value=210.0):
            outlier_eta = self.queue._estimate_stage_remaining_seconds(job, 1000)

        self.assertEqual(first_eta, 900.0)
        self.assertLess(steady_eta, first_eta)
        self.assertLess(outlier_eta, steady_eta)

    def test_live_eta_adds_only_overdue_current_image_time(self):
        job = ImportJob(
            id="slow-current-image",
            folder_path="/photos/variable",
            status="running",
            created_at="2026-01-01T00:00:00+00:00",
            stage="processing",
            total_images=20,
            processed_images=10,
            stage_current=10,
            stage_total=20,
        )
        self.queue._live_stage_timing[job.id] = LiveStageTiming(
            stage="processing",
            last_progress=10,
            last_sample_at=100.0,
            samples=[2.0] * 10,
        )

        with patch("backend.services.import_queue.time.monotonic", return_value=110.0):
            eta = self.queue._estimate_stage_remaining_seconds(job, 20)

        # Ten normal images need 20 seconds; the currently slow image adds its
        # eight overdue seconds once instead of multiplying that delay by ten.
        self.assertEqual(eta, 28.0)

    def test_stable_eta_limits_fast_upward_and_downward_jumps(self):
        eta = StableEta(seconds=600.0, updated_at=100.0)

        corrected_up = eta.update(900.0, 101.0)
        corrected_down = eta.update(300.0, 102.0)

        self.assertGreater(corrected_up, 599.0)
        self.assertLess(corrected_up, 610.0)
        self.assertLess(corrected_down, corrected_up)
        self.assertGreater(corrected_down, 570.0)

    def test_stable_eta_countdown_is_independent_of_snapshot_frequency(self):
        frequent = StableEta(seconds=600.0, updated_at=100.0)
        sparse = StableEta(seconds=600.0, updated_at=100.0)

        for observed_at in range(101, 111):
            frequent.update(900.0, float(observed_at))
        sparse.update(900.0, 110.0)

        self.assertAlmostEqual(frequent.seconds, sparse.seconds, delta=1.0)

    def test_live_eta_calibrates_from_three_positive_intervals(self):
        tracker = LiveStageTiming(
            stage="processing",
            last_progress=0,
            last_sample_at=10.0,
        )

        tracker.observe(1, 10.1)
        tracker.observe(2, 10.1)
        tracker.observe(4, 14.1)
        self.assertIsNone(tracker.seconds_per_unit)

        tracker.observe(5, 16.1)
        self.assertEqual(tracker.seconds_per_unit, 2.0)

    def test_running_eta_waits_for_size_and_live_throughput(self):
        scanning = ImportJob(
            id="scanning",
            folder_path="/photos/scanning",
            status="running",
            created_at="2026-01-01T00:00:00+00:00",
            stage="scanning",
            stage_current=500,
        )
        processing = ImportJob(
            id="calibrating",
            folder_path="/photos/calibrating",
            status="running",
            created_at="2026-01-01T00:00:00+00:00",
            stage="processing",
            total_images=1000,
            processed_images=100,
            stage_current=100,
            stage_total=1000,
        )
        tracker = LiveStageTiming(
            stage="processing",
            last_progress=100,
            last_sample_at=10.0,
        )
        self.queue._live_stage_timing[processing.id] = tracker
        self.queue._stage_stats["processing"].avg_seconds_per_unit = 0.07

        self.assertFalse(self.queue._has_reliable_live_eta(scanning))
        self.assertFalse(self.queue._has_reliable_live_eta(processing))

        tracker.observe(101, 12.0)
        tracker.observe(102, 14.0)
        self.assertFalse(self.queue._has_reliable_job_eta(processing))

        tracker.observe(103, 16.0)
        self.assertTrue(self.queue._has_reliable_live_eta(processing))
        self.assertTrue(self.queue._has_reliable_job_eta(processing))

    def test_import_eta_calibrates_and_stays_useful_after_a_short_first_interval(self):
        self.queue.stop()
        self.queue = ImportQueue(repository=self.repository, auto_start=False)
        self.queue._stage_stats["processing"].avg_seconds_per_unit = 0.07
        observed_at = 100.0
        with patch("backend.services.import_queue.time.monotonic", side_effect=lambda: observed_at):
            job_id = self.queue.enqueue("/photos/mixed-sizes")["id"]
            self.assertIsNotNone(self.queue.snapshot()["jobs"][0]["eta_seconds"])
            self.queue._pending.remove(job_id)
            self.queue._active_job_ids.add(job_id)
            self.queue._jobs[job_id].status = "running"
            report = self.queue._progress_callback(job_id)
            report({"stage": "loading_model", "total_images": 68, "known_images": 0, "added_images": 0})
            observed_at += 2.0
            report({"stage": "loading_index"})
            observed_at += 2.0
            report({"stage": "processing", "stage_total": 68})

            # The first callback times only the end of one image. Later
            # callbacks include full inference, with slower files near the end.
            intervals = [0.07] + [1.6] * 24 + [2.0] * 26 + [3.8] * 17
            checkpoints = {}
            for completed, interval in enumerate(intervals, start=1):
                next_at = observed_at + interval
                while observed_at + 0.5 < next_at:
                    observed_at += 0.5
                    self.queue.snapshot()
                observed_at = next_at
                report({"processed_images": completed, "stage_current": completed, "added_images": completed})
                snapshot = self.queue.snapshot()
                job = snapshot["jobs"][0]
                station = next(item for item in job["stations"] if item["key"] == "processing")
                checkpoints[completed] = (job["eta_seconds"], station["eta_seconds"])

        self.assertEqual(checkpoints[1], (None, None))
        self.assertEqual(checkpoints[2], (None, None))
        for completed, expected in ((3, 104), (25, 70), (51, 36), (65, 11)):
            for eta in checkpoints[completed]:
                self.assertAlmostEqual(eta, expected, delta=3)

    def test_smb_reimport_does_not_extrapolate_short_inference_burst_to_all_remaining_files(self):
        self.queue.stop()
        self.queue = ImportQueue(repository=self.repository, auto_start=False)
        observed_at = 100.0
        known = 14_244
        total = 15_308
        with patch("backend.services.import_queue.time.monotonic", side_effect=lambda: observed_at):
            job_id = self.queue.enqueue("/photos/smb-reimport")["id"]
            self.queue._pending.remove(job_id)
            self.queue._active_job_ids.add(job_id)
            self.queue._jobs[job_id].status = "running"
            report = self.queue._progress_callback(job_id)
            report(
                {
                    "stage": "hashing",
                    "total_images": total,
                    "processed_images": known,
                    "known_images": known,
                    "added_images": 0,
                }
            )
            observed_at += 1.0
            report({"stage": "processing", "stage_total": total})
            for added in range(1, 31):
                observed_at += 0.618
                report({"processed_images": known + added, "known_images": known, "added_images": added})
            job = self.queue.snapshot()["jobs"][0]
            station = next(item for item in job["stations"] if item["key"] == "processing")
            unweighted_rate = self.queue._live_stage_timing[job_id].seconds_per_unit

        # A burst at the observed rate was the only basis for the old
        # 639-second estimate at this point of the 108-second import.
        self.assertEqual(round(unweighted_rate * (total - known - 30)), 639)
        self.assertEqual(job["processed_images"], 14_274)
        self.assertIsNone(job["eta_seconds"])
        self.assertIsNone(station["eta_seconds"])

    def test_mixed_processing_eta_weights_calibrated_outcomes(self):
        self.queue.stop()
        self.queue = ImportQueue(repository=self.repository, auto_start=False)
        observed_at = 100.0
        with patch("backend.services.import_queue.time.monotonic", side_effect=lambda: observed_at):
            job_id = self.queue.enqueue("/photos/mixed")["id"]
            self.queue._pending.remove(job_id)
            self.queue._active_job_ids.add(job_id)
            self.queue._jobs[job_id].status = "running"
            report = self.queue._progress_callback(job_id)
            report({"stage": "processing", "total_images": 200, "known_images": 0, "added_images": 0})
            for completed in range(1, 51):
                observed_at += 0.6 if completed % 10 == 0 else 0.01
                added = completed // 10
                report({"processed_images": completed, "known_images": completed - added, "added_images": added})
            snapshot = self.queue.snapshot()
            job = snapshot["jobs"][0]
            station = next(item for item in job["stations"] if item["key"] == "processing")

        # Median-only would apply the 10 ms rate to every file. The mixed
        # estimate includes recent inference work without assuming every
        # remaining file needs it.
        self.assertAlmostEqual(station["eta_seconds"], 12, delta=1)
        self.assertAlmostEqual(job["eta_seconds"], 13, delta=1)
        self.assertEqual(snapshot["overall_eta_seconds"], job["eta_seconds"])

    def test_mixed_processing_eta_remains_visible_near_the_admission_threshold(self):
        tracker = LiveStageTiming(
            stage="processing",
            last_progress=1000,
            last_sample_at=100.0,
            last_outcomes=(975, 25),
            known_rates=[0.01] * 3,
            new_rates=[0.6] * 3,
            recent_outcomes=[(1, 0), (0, 1)] + [(1, 0)] * 23,
        )
        tracker.observe(1001, 100.01, (976, 25))
        self.assertIsNotNone(tracker.processing_rate((976, 25)))
        # The older slow sample leaves the recent window. A 2.5x difference
        # is too high for the initial estimate, but keeps an active one stable.
        tracker.observe(1002, 100.02, (977, 25))
        self.assertAlmostEqual(tracker.processing_rate((977, 25)), 0.01)

        # A sustained shift back to model work still suspends the estimate.
        for added in range(1, 8):
            tracker.observe(1002 + added, 100.02 + 0.6 * added, (977, 25 + added))
        self.assertIsNone(tracker.processing_rate((977, 32)))

    def test_station_eta_does_not_guess_unmeasured_processing_time(self):
        job = ImportJob(
            id="hashing-first-import",
            folder_path="/photos/first",
            status="running",
            created_at="2026-01-01T00:00:00+00:00",
            stage="hashing",
            total_images=1000,
            hashed_images=100,
            stage_current=100,
            stage_total=1000,
        )
        self.queue._live_stage_timing[job.id] = LiveStageTiming(
            stage="hashing",
            last_progress=100,
            last_sample_at=12.0,
            samples=[0.02] * 5,
        )

        with patch("backend.services.import_queue.time.monotonic", return_value=12.0):
            etas = self.queue._estimate_station_etas(job)

        self.assertIsNotNone(etas["hashing"])
        self.assertIsNotNone(etas["loading_model"])
        self.assertIsNone(etas["processing"])
        self.assertIsNone(etas["finalizing"])
        self.assertFalse(self.queue._has_reliable_job_eta(job))

    def test_hashing_stage_does_not_reuse_past_inference_rates_for_known_photos(self):
        job = ImportJob(
            id="hashing-known-photos",
            folder_path="/photos/known",
            status="running",
            created_at="2026-01-01T00:00:00+00:00",
            stage="hashing",
            total_images=1000,
            hashed_images=100,
            stage_current=100,
            stage_total=1000,
            known_images=100,
            added_images=0,
        )
        self.queue._stage_stats["processing"].avg_seconds_per_unit = 0.6
        self.queue._live_stage_timing[job.id] = LiveStageTiming(
            stage="hashing",
            last_progress=100,
            last_sample_at=12.0,
            samples=[0.02] * 5,
        )
        with patch("backend.services.import_queue.time.monotonic", return_value=12.0):
            etas = self.queue._estimate_station_etas(job)
        self.assertEqual(etas["hashing"], 18.0)
        self.assertIsNone(etas["processing"])
        self.assertIsNone(etas["finalizing"])
        self.assertFalse(self.queue._has_reliable_job_eta(job))

    def test_resume_during_pause_unwind_does_not_dispatch_twice(self):
        reached_checkpoint = threading.Event()
        leave_checkpoint = threading.Event()
        attempts = []

        def process(path, _progress, control):
            attempts.append(path)
            if len(attempts) == 1:
                try:
                    self.assertTrue(reached_checkpoint.wait(2))
                    control.wait_if_paused()
                finally:
                    leave_checkpoint.wait(2)

        with patch.object(self.processor, "process", side_effect=process):
            job = self.queue.enqueue("/photos/resume")
            self.wait_for(lambda: len(attempts) == 1)
            self.queue.pause(job["id"])
            reached_checkpoint.set()
            try:
                self.assertIsNone(self.queue.single_running_job_id())
                self.assertEqual(self.queue.resume(job["id"])["status"], "queued")
                self.assertIsNone(self.queue.single_running_job_id())
                self.assertEqual(len(attempts), 1)
            finally:
                leave_checkpoint.set()
            self.wait_for(lambda: self.queue.snapshot()["jobs"][0]["status"] == "completed")
        self.assertEqual(attempts, ["/photos/resume", "/photos/resume"])

    def test_on_change_fires_on_enqueue_and_progress(self):
        self.processor.release.clear()
        self.queue.stop()
        changes = threading.Event()
        change_count = {"n": 0}

        def on_change():
            change_count["n"] += 1
            changes.set()

        self.queue = ImportQueue(
            self.processor,
            repository=self.repository,
            on_change=on_change,
        )

        changes.clear()
        self.queue.enqueue("/photos/notify")
        self.assertTrue(changes.wait(1.0), "enqueue did not notify on_change")
        # Progress updates from the running job must also notify subscribers.
        self.wait_for(lambda: self.processor.started == ["/photos/notify"])
        self.assertGreaterEqual(change_count["n"], 2)

    def test_queued_job_can_be_removed(self):
        self.queue.enqueue("/photos/running")
        queued = self.queue.enqueue("/photos/remove")
        self.wait_for(lambda: self.processor.started == ["/photos/running"])

        result = self.queue.cancel_or_remove(queued["id"])

        self.assertEqual(result["status"], "removed")
        self.assertNotIn(
            queued["id"],
            [job["id"] for job in self.queue.snapshot()["jobs"]],
        )

    def test_running_job_can_be_cancelled(self):
        job = self.queue.enqueue("/photos/running")
        self.wait_for(lambda: self.processor.started == ["/photos/running"])

        result = self.queue.cancel_or_remove(job["id"])
        self.assertEqual(result["status"], "cancelling")
        self.wait_for(lambda: self.queue.snapshot()["jobs"][0]["status"] == "cancelled")

    def test_running_job_can_be_paused_resumed_and_cancelled(self):
        job = self.queue.enqueue("/photos/running")
        self.wait_for(lambda: self.processor.started == ["/photos/running"])

        paused = self.queue.pause(job["id"])
        self.assertEqual(paused["status"], "paused")
        self.assertEqual(self.queue.snapshot()["jobs"][0]["status"], "paused")

        resumed = self.queue.resume(job["id"])
        self.assertEqual(resumed["status"], "queued")
        self.wait_for(lambda: self.processor.started == ["/photos/running", "/photos/running"])

        self.queue.pause(job["id"])
        cancelling = self.queue.cancel(job["id"])
        self.assertIn(cancelling["status"], {"cancelling", "cancelled"})
        self.wait_for(lambda: self.queue.snapshot()["jobs"][0]["status"] == "cancelled")

    def test_paused_queued_job_keeps_its_place_until_resumed(self):
        self.queue.enqueue("/photos/running")
        paused_job = self.queue.enqueue("/photos/paused")
        later_job = self.queue.enqueue("/photos/later")
        self.wait_for(lambda: self.processor.started == ["/photos/running"])

        self.queue.pause(paused_job["id"])
        self.processor.release.set()
        self.wait_for(lambda: "/photos/later" in self.processor.started)
        self.assertNotIn("/photos/paused", self.processor.started)

        self.queue.resume(paused_job["id"])
        self.wait_for(lambda: "/photos/paused" in self.processor.started)
        jobs = {job["id"]: job for job in self.queue.snapshot()["jobs"]}
        self.assertIn(jobs[later_job["id"]]["status"], {"running", "completed"})

    def test_face_analysis_parks_without_rescanning_until_explicit_resume(self):
        self.queue.stop()
        calls = []

        def process(folder_path, progress_callback, _cancel_event, *, pending_analysis_only=False):
            calls.append(pending_analysis_only)
            with closing(sqlite3.connect(self.db_path)) as connection, connection:
                if pending_analysis_only:
                    connection.execute("DELETE FROM pending_face_analysis")
                else:
                    connection.execute("CREATE TABLE image(id INTEGER PRIMARY KEY)")
                    connection.execute("INSERT INTO image VALUES (1)")
                    connection.execute(
                        """
                        INSERT INTO pending_face_analysis(image_id, job_id, content_hash, path)
                        SELECT 1, id, 'face-pending-digest', ? FROM import_job WHERE folder_path = ?
                    """,
                        (f"{folder_path}/photo.jpg", folder_path),
                    )
            if not pending_analysis_only:
                progress_callback({"total_images": 1, "processed_images": 1, "added_images": 1})
                raise ImportFaceAnalysisPending()

        self.processor.process = process
        self.queue = ImportQueue(self.processor, repository=self.repository)
        job_id = self.queue.enqueue("/photos/deferred")["id"]
        self.wait_for(lambda: self.queue.snapshot()["jobs"][0]["status"] == "paused")
        self.assertFalse(self.queue.has_work())
        self.assertEqual(self.queue.snapshot()["jobs"][0]["pending_face_analysis"], 1)
        self.queue.stop()

        self.queue = ImportQueue(self.processor, repository=self.repository)
        restored = self.queue.snapshot()
        job = restored["jobs"][0]
        self.assertEqual(restored["queued_count"], 0)
        self.assertEqual(job["status"], "paused")
        self.assertEqual(job["added_images"], 1)
        self.assertTrue(job["face_analysis_only"])
        self.assertEqual(job["pending_face_analysis"], 1)
        self.assertEqual(calls, [False])
        self.assertEqual(self.queue.resume(job_id)["status"], "queued")
        self.wait_for(lambda: self.queue.snapshot()["jobs"][0]["status"] == "completed")
        self.assertEqual(calls, [False, True])
        self.assertEqual(self.queue.snapshot()["jobs"][0]["pending_face_analysis"], 0)

    def test_cancelling_deferred_analysis_preserves_photos_and_protects_history(self):
        self.queue.stop()
        job = ImportJob("pending", "/photos/deferred", status="paused")
        self.repository.insert(job)
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("CREATE TABLE image(id INTEGER PRIMARY KEY)")
            connection.execute("INSERT INTO image VALUES (1)")
            connection.execute("""
                INSERT INTO pending_face_analysis VALUES (1, 'pending', 'digest', '/photos/deferred/photo.jpg')
            """)
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("DELETE FROM import_job WHERE id = 'pending'")

        self.queue = ImportQueue(self.processor, repository=self.repository, auto_start=False)
        self.assertEqual(self.queue.cancel(job.id)["status"], "cancelled")
        self.assertIsNone(self.queue.cancel_or_remove(job.id))
        self.assertIsNone(self.queue.delete_terminal(job.id))
        self.assertEqual(self.queue.clear_history(), 0)
        self.assertEqual(self.repository.trim_terminal_history(0), set())
        stopped = self.queue.snapshot()["jobs"][0]
        self.assertEqual(stopped["pending_face_analysis"], 1)
        self.assertFalse(stopped["face_analysis_only"])
        self.assertEqual(self.queue.resume(job.id)["status"], "queued")
        self.assertTrue(self.queue.snapshot()["jobs"][0]["face_analysis_only"])

        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("DELETE FROM image WHERE id = 1")
        self.assertEqual(self.queue.snapshot()["jobs"][0]["pending_face_analysis"], 0)
        self.assertEqual(self.queue.cancel(job.id)["status"], "cancelled")
        self.assertEqual(self.queue.clear_history(), 1)

    def test_terminal_history_can_be_deleted_individually_or_together(self):
        self.processor.release.set()
        first = self.queue.enqueue("/photos/first")
        self.queue.enqueue("/photos/second")
        self.wait_for(lambda: all(job["status"] == "completed" for job in self.queue.snapshot()["jobs"]))

        self.assertEqual(self.queue.delete_terminal(first["id"])["status"], "removed")
        self.assertEqual(self.queue.clear_history(), 1)
        self.assertEqual(self.queue.snapshot()["jobs"], [])

    def test_terminal_history_is_bounded(self):
        self.processor.release.set()
        self.queue.stop()
        self.queue = ImportQueue(
            self.processor,
            repository=self.repository,
            history_limit=2,
        )

        for index in range(4):
            self.queue.enqueue(f"/photos/{index}")

        self.wait_for(lambda: len(self.processor.started) >= 4 and self.queue.snapshot()["queued_count"] == 0)
        self.wait_for(lambda: all(job["status"] == "completed" for job in self.queue.snapshot()["jobs"]))

        jobs = self.queue.snapshot()["jobs"]
        self.assertEqual(len(jobs), 2)
        self.assertEqual(
            [job["folder_path"] for job in jobs],
            ["/photos/2", "/photos/3"],
        )

    def test_interrupted_job_is_requeued_after_restart(self):
        self.processor.release.set()
        self.queue.stop()
        interrupted = ImportJob(
            id="interrupted",
            folder_path="/photos/interrupted",
            status="running",
            created_at="2026-01-01T00:00:00+00:00",
            started_at="2026-01-01T00:01:00+00:00",
            total_images=100,
            processed_images=40,
            unavailable_images=2,
            unreadable_images=3,
            total_faces=20,
            processed_faces=20,
        )
        queued = ImportJob(
            id="queued",
            folder_path="/photos/queued",
            status="queued",
            created_at="2026-01-01T00:02:00+00:00",
        )
        self.repository.insert(interrupted)
        self.repository.insert(queued)

        restarted_processor = RecordingProcessor()
        restarted_processor.release.set()
        self.processor = restarted_processor
        self.queue = ImportQueue(
            restarted_processor,
            repository=self.repository,
            auto_start=False,
        )

        snapshot = self.queue.snapshot()
        recovered = snapshot["jobs"][0]
        self.assertEqual(recovered["status"], "queued")
        self.assertIsNone(recovered["started_at"])
        self.assertEqual(recovered["processed_images"], 0)
        self.assertEqual(recovered["unavailable_images"], 0)
        self.assertEqual(recovered["unreadable_images"], 0)
        self.assertEqual(snapshot["queued_count"], 2)

        self.queue.start()
        self.wait_for(lambda: len(restarted_processor.started) == 2)
        self.assertEqual(
            restarted_processor.started,
            ["/photos/interrupted", "/photos/queued"],
        )

    def test_shutdown_preserves_running_and_paused_jobs(self):
        running = self.queue.enqueue("/photos/running")
        self.wait_for(lambda: self.processor.started == ["/photos/running"])
        paused = self.queue.enqueue("/photos/paused")
        self.queue.pause(paused["id"])

        self.queue.stop()

        jobs, pending = self.repository.load()
        self.assertEqual(
            [(job.id, job.status) for job in jobs],
            [
                (running["id"], "queued"),
                (paused["id"], "paused"),
            ],
        )
        self.assertEqual(pending, [running["id"]])
        self.assertIsNone(jobs[0].finished_at)

    def test_shutdown_preserves_an_actively_paused_job(self):
        job = self.queue.enqueue("/photos/paused")
        self.wait_for(lambda: self.processor.started == ["/photos/paused"])
        self.assertEqual(self.queue.pause(job["id"])["status"], "paused")

        self.queue.stop()

        jobs, pending = self.repository.load()
        self.assertEqual([(job.id, job.status) for job in jobs], [(job["id"], "paused")])
        self.assertEqual(pending, [])

    def test_stop_deadline_does_not_wait_for_uninterruptible_worker(self):
        entered = threading.Event()
        release = threading.Event()

        def slow_process(*_args):
            entered.set()
            release.wait(5)

        with patch.object(self.processor, "process", side_effect=slow_process):
            job = self.queue.enqueue("/photos/blocked")
            self.assertTrue(entered.wait(2))
            started = time.monotonic()
            try:
                self.assertFalse(self.queue.stop(timeout=0.05))
                self.assertLess(time.monotonic() - started, 0.5)
            finally:
                release.set()
            self.assertTrue(self.queue.stop(timeout=2))
        jobs, pending = self.repository.load()
        self.assertEqual([(item.id, item.status) for item in jobs], [(job["id"], "queued")])
        self.assertEqual(pending, [job["id"]])

    def test_interrupted_explicit_cancellation_remains_cancelled(self):
        self.repository.insert(ImportJob(id="cancelled", folder_path="/photos/cancelled", status="cancelling"))

        jobs, pending = self.repository.load()

        self.assertEqual(jobs[0].status, "cancelled")
        self.assertIsNotNone(jobs[0].finished_at)
        self.assertEqual(pending, [])

    def test_restored_history_replaces_memory_and_pauses_work(self):
        self.processor.release.set()
        old = self.queue.enqueue("/photos/old")
        self.wait_for(lambda: self.queue.snapshot()["jobs"][0]["status"] == "completed")
        self.repository.delete(old["id"])
        self.repository.insert(ImportJob(id="saved", folder_path="/photos/saved", status="completed"))
        self.repository.insert(ImportJob(id="restored", folder_path="/photos/restored", status="running"))

        self.queue.reload_from_library()

        snapshot = self.queue.snapshot()
        self.assertEqual(
            [(job["id"], job["status"]) for job in snapshot["jobs"]],
            [
                ("saved", "completed"),
                ("restored", "paused"),
            ],
        )
        self.assertEqual(snapshot["queued_count"], 0)
        self.assertEqual(self.processor.started, ["/photos/old"])
        self.assertEqual(self.queue.resume("restored")["status"], "queued")
        self.wait_for(lambda: self.processor.started == ["/photos/old", "/photos/restored"])

    def test_completed_skips_survive_restart_and_can_be_retried_selectively(self):
        self.queue.stop()
        self.queue = ImportQueue(self.processor, repository=self.repository, auto_start=False)
        issue = {"path": "/photos/partial/damaged.jpg", "kind": "image_unreadable"}
        formats = {"counts": {"heic": 4}, "scope": "folder", "complete": True}
        self.repository.insert(
            ImportJob(
                id="partial",
                folder_path="/photos/partial",
                status="completed",
                issues=[issue],
                issue_counts={"image_unreadable": 1},
                unsupported_format_scan=formats,
            )
        )
        self.queue.reload_from_library()

        self.assertTrue(self.queue.snapshot()["jobs"][0]["can_retry_issues"])
        retry = self.queue.retry_issues("partial")

        jobs, pending = self.repository.load()
        self.assertEqual(jobs[0].issues, [issue])
        self.assertEqual(jobs[0].to_dict()["unsupported_format_scan"], formats)
        self.assertEqual(jobs[1].retry_paths, [issue])
        self.assertIsNone(jobs[1].to_dict()["unsupported_format_scan"])
        self.assertNotIn("retry_paths", retry)
        self.assertEqual(pending, [retry["id"]])

    def test_issue_count_is_durable_when_visible_paths_are_bounded(self):
        def report_skips(_folder, update, _cancel):
            for index in range(46):
                update({"issue": {"path": f"/photos/partial/{index}", "kind": "directory_unavailable"}})

        with patch.object(self.processor, "process", side_effect=report_skips):
            job = self.queue.enqueue("/photos/partial")
            self.wait_for(lambda: self.queue.snapshot()["jobs"][0]["status"] == "completed")

        stored, _ = self.repository.load()
        self.assertEqual(stored[0].issue_counts, {"directory_unavailable": 46})
        self.assertEqual(len(stored[0].issues), 40)
        with self.assertRaises(ValueError):
            self.queue.retry_issues(job["id"])

    def test_import_outcome_counts_survive_restart(self):
        def report_result(_folder, update, _cancel):
            update({"total_images": 3, "processed_images": 3, "added_images": 2, "known_images": 1})

        with patch.object(self.processor, "process", side_effect=report_result):
            job = self.queue.enqueue("/photos/outcomes")
            self.wait_for(lambda: self.queue.snapshot()["jobs"][0]["status"] == "completed")

        self.queue.stop()
        self.queue = ImportQueue(self.processor, repository=self.repository, auto_start=False)
        stored = next(item for item in self.queue.snapshot()["jobs"] if item["id"] == job["id"])
        self.assertEqual((stored["added_images"], stored["known_images"]), (2, 1))

    def test_running_import_outcomes_are_retained_once_on_recovery(self):
        self.queue.stop()
        self.repository.insert(
            ImportJob(
                id="interrupted-outcomes",
                folder_path="/photos/outcomes",
                status="running",
                started_at="2026-01-01T00:00:00+00:00",
                added_images=2,
                known_images=1,
                processed_faces=4,
                unsupported_format_scan={"counts": {"tiff": 1}, "scope": "retry", "complete": False},
            )
        )

        for _ in range(2):
            jobs, pending = self.repository.load()
            job = jobs[0]
            self.assertEqual(pending, [job.id])
            self.assertTrue(job.has_earlier_run)
            self.assertEqual((job.earlier_runs_added_images, job.earlier_runs_processed_faces), (2, 4))
            self.assertEqual((job.added_images, job.known_images, job.processed_faces), (None, None, 0))
            self.assertIsNone(job.unsupported_format_scan)

    def test_repository_migrates_existing_import_job_table(self):
        self.queue.stop()
        legacy_path = Path(self.temp_dir.name) / "legacy.sqlite"
        connection = sqlite3.connect(legacy_path)
        connection.executescript(
            """
            CREATE TABLE import_job (
                id TEXT PRIMARY KEY,
                folder_path TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT,
                total_images INTEGER NOT NULL DEFAULT 0,
                processed_images INTEGER NOT NULL DEFAULT 0,
                total_faces INTEGER NOT NULL DEFAULT 0,
                processed_faces INTEGER NOT NULL DEFAULT 0,
                last_error TEXT,
                queue_order INTEGER NOT NULL
            );
            INSERT INTO import_job(id, folder_path, status, created_at, processed_images, queue_order)
            VALUES ('legacy', '/photos/legacy', 'completed', '', 9, 1);
            """
        )
        connection.close()

        def legacy_connection_factory():
            legacy_connection = sqlite3.connect(legacy_path)
            legacy_connection.row_factory = sqlite3.Row
            return legacy_connection

        repo = ImportJobRepository(legacy_connection_factory)
        jobs, _ = repo.load()
        self.assertEqual(jobs[0].processed_images, 9)
        self.assertIsNone(jobs[0].added_images)
        self.assertIsNone(jobs[0].known_images)
        self.assertFalse(jobs[0].face_analysis_only)
        self.assertEqual(jobs[0].pending_face_analysis, 0)
        connection = legacy_connection_factory()
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(import_job)").fetchall()}
        connection.close()

        self.assertTrue(
            {
                "stage",
                "stage_started_at",
                "stage_current",
                "stage_total",
                "current_file",
                "issue_report",
                "retry_paths",
            }.issubset(columns)
        )
