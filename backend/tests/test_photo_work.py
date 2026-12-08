from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from backend.services import photo_work
from backend.services.photo_work import PhotoWork, WorkCost


class PhotoWorkTest(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.work = PhotoWork(clock=lambda: self.now, wall_time=lambda: 100 + self.now,
                              boost_workers=2, boost_seconds=10, memory_headroom=lambda: 2048)

    def test_budget_is_shared_by_the_indices_and_released_after_exception(self):
        with self.assertRaises(RuntimeError):
            with self.work.background_slot(lambda: True) as mobile:
                self.assertTrue(mobile)
                with self.work.background_slot(lambda: True) as semantic:
                    self.assertFalse(semantic)
                raise RuntimeError("Stopped")
        with self.work.background_slot(lambda: True) as semantic:
            self.assertTrue(semantic)

    def test_boost_yields_on_foreground_and_expires(self):
        self.work.boost()
        self.assertEqual(self.work.status(), {"boosted": True, "automatic_boost": False, "workers": 2, "expires_at": 110,
                                              "effective_workers": 2, "active_workers": 0, "admission_paused": False})
        with self.work.background_slot(lambda: True) as first:
            with self.work.background_slot(lambda: True) as second:
                self.assertTrue(first and second)
                self.assertTrue(self.work.begin_request(foreground=True, mutation=False))
                self.assertEqual(self.work.status()["active_workers"], 2)
                self.assertTrue(self.work.status()["admission_paused"])
        with self.work.background_slot(lambda: True) as blocked:
            self.assertFalse(blocked)
        self.work.end_request(foreground=True, mutation=False)
        self.assertFalse(self.work.may_start())
        self.now = 1.0
        self.assertTrue(self.work.may_start())
        self.now = 10.0
        self.assertEqual(self.work.status(), {"boosted": False, "automatic_boost": False, "workers": 1, "expires_at": None,
                                              "effective_workers": 1, "active_workers": 0, "admission_paused": False})

    def test_long_recluster_can_share_a_single_index_slot_and_both_indexes_get_turns(self):
        with self.work.slot("recluster", cost=WorkCost(memory_mib=256)) as grouping:
            self.assertTrue(grouping)
            with self.work.background_slot(lambda: True, "similarity-index") as first:
                self.assertTrue(first)
                with self.work.background_slot(lambda: True, "semantic-index") as second:
                    self.assertFalse(second)
            with self.work.background_slot(lambda: True, "similarity-index") as first:
                self.assertFalse(first)
            with self.work.background_slot(lambda: True, "semantic-index") as second:
                self.assertTrue(second)

    def test_recluster_gets_a_turn_on_a_single_worker_and_abandoned_turns_expire(self):
        work = PhotoWork(clock=lambda: self.now, boost_workers=1, memory_headroom=lambda: 2048)
        with work.background_slot(lambda: True, "similarity-index") as reading:
            self.assertTrue(reading)
            with work.slot("recluster") as grouping:
                self.assertFalse(grouping)
        with work.background_slot(lambda: True, "similarity-index") as reading:
            self.assertFalse(reading)
        self.now += 3
        with work.background_slot(lambda: True, "similarity-index") as reading:
            self.assertTrue(reading)

    def test_idle_acceleration_yields_after_interaction_without_preempting_work(self):
        self.work.set_idle_acceleration(True)
        self.assertFalse(self.work.status()["automatic_boost"])
        self.work.note_interaction()
        self.now = 89
        self.assertEqual(self.work.parallelism(), 1)
        self.now = 90
        self.assertTrue(self.work.status()["automatic_boost"])
        self.assertFalse(self.work.boosted())
        with self.work.slot("photo-metadata") as first:
            with self.work.background_slot(lambda: True, "similarity-index") as second:
                self.assertTrue(first and second)
                self.work.note_interaction()
                self.assertFalse(self.work.status()["automatic_boost"])
                self.assertEqual(self.work.status()["active_workers"], 1)
            with self.work.background_slot(lambda: True, "similarity-index") as denied:
                self.assertFalse(denied)
        self.now = 180
        self.assertTrue(self.work.status()["automatic_boost"])
        self.work.reopen()
        self.assertFalse(self.work.status()["automatic_boost"])
        self.work.note_interaction()
        self.now = 270
        self.work.boost()
        self.assertTrue(self.work.status()["boosted"])
        self.assertFalse(self.work.status()["automatic_boost"])
        self.work.reset_boost()
        self.assertTrue(self.work.status()["automatic_boost"])

    def test_install_admission_precedes_drain_and_blocks_new_mutations(self):
        self.work.begin_request(foreground=False, mutation=True)
        self.assertFalse(self.work.reserve_installer())
        self.work.end_request(foreground=False, mutation=True)
        self.work.boost()
        with self.work.background_slot(lambda: True) as started:
            self.assertTrue(started)
            self.assertTrue(self.work.reserve_installer())
            self.assertFalse(self.work.drain_background(timeout=0))
            self.assertFalse(self.work.begin_request(foreground=False, mutation=True))
            with self.work.background_slot(lambda: True) as blocked:
                self.assertFalse(blocked)
        self.assertTrue(self.work.drain_background(timeout=0))
        self.assertFalse(self.work.status()["boosted"])
        self.work.release_installer()
        self.assertTrue(self.work.begin_request(foreground=False, mutation=True))
        self.work.end_request(foreground=False, mutation=True)

    def test_completion_mode_stays_on_after_the_timed_limit_until_stopped(self):
        self.work.boost(until_complete=True)
        self.now += 3 * 60 * 60
        self.assertTrue(self.work.boosted())
        self.assertIsNone(self.work.status()["expires_at"])
        original = self.work.active_boost()
        self.work.boost(until_complete=True)
        self.assertFalse(self.work.reset_boost(expected=original))
        self.assertTrue(self.work.boosted())
        self.work.reset_boost()
        self.assertFalse(self.work.boosted())


    def test_boost_expands_on_a_large_host_and_keeps_inflight_jobs_on_pressure(self):
        available = 8192
        with patch.object(photo_work, "_available_cpus", return_value=32):
            work = PhotoWork(clock=lambda: self.now, memory_headroom=lambda: available)
            self.assertEqual(work.parallelism(), 1)
            work.boost()
            with ExitStack() as stack:
                admitted = [stack.enter_context(work.background_slot(lambda: True)) for _ in range(13)]
                self.assertEqual(admitted, [True] * 12 + [False])
                self.assertEqual(work.status()["active_workers"], 12)
                available = 400
                self.now = 2.1
                self.assertEqual(work.status()["effective_workers"], 0)
                self.assertEqual(work.status()["active_workers"], 12)
                with work.background_slot(lambda: True) as denied:
                    self.assertFalse(denied)
            self.assertTrue(work.drain_background(timeout=0))
            available = 1000
            self.now = 4.2
            self.assertEqual(work.parallelism(), 3)

    @unittest.skipUnless(photo_work.sys.platform == "linux", "cgroups are Linux-specific")
    def test_cgroup_quota_and_memory_respect_hierarchical_limits(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            membership = root / "membership"
            membership.write_text("0::/apps/desktop/job\n", encoding="ascii")
            child = root / "apps" / "desktop" / "job"
            child.mkdir(parents=True)
            (root / "cpu.max").write_text("350000 100000\n", encoding="ascii")
            (child / "cpu.max").write_text("max 100000\n", encoding="ascii")
            (child.parent / "cpu.max").write_text("250000 100000\n", encoding="ascii")
            (child.parent / "memory.high").write_text(str(1024 * photo_work._MIB), encoding="ascii")
            (child.parent / "memory.current").write_text(str(420 * photo_work._MIB), encoding="ascii")
            (root / "memory.max").write_text(str(4096 * photo_work._MIB), encoding="ascii")
            (root / "memory.current").write_text(str(1500 * photo_work._MIB), encoding="ascii")
            cgroup_paths = photo_work._cgroup_paths
            with (
                patch.object(photo_work, "_cgroup_paths", side_effect=lambda kind: cgroup_paths(kind, root, membership)),
                patch.object(photo_work.os, "sched_getaffinity", return_value=set(range(32)), create=True),
            ):
                self.assertEqual(photo_work._available_cpus(), 2)
                self.assertEqual(photo_work._cgroup_memory_headroom(), 604)
                work = PhotoWork(clock=lambda: self.now, memory_headroom=photo_work._cgroup_memory_headroom)
                work.boost()
                self.assertEqual(work.parallelism(), 1)
                # The quota can expand without waiting for a process restart.
                (child.parent / "cpu.max").write_text("max 100000\n", encoding="ascii")
                (root / "cpu.max").write_text("850000 100000\n", encoding="ascii")
                (child.parent / "memory.current").write_text(str(100 * photo_work._MIB), encoding="ascii")
                self.now = 2.1
                self.assertEqual(work.status()["workers"], 7)
                self.assertEqual(work.parallelism(), 3)

    @unittest.skipUnless(photo_work.sys.platform == "linux", "cgroups are Linux-specific")
    def test_cgroup_v1_combined_cpu_controller_and_single_cpu_fallback(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            membership = root / "membership"
            membership.write_text("2:cpu,cpuacct:/desktop session\n", encoding="ascii")
            child = root / "cpu,cpuacct" / "desktop session"
            child.mkdir(parents=True)
            (child / "cpu.cfs_quota_us").write_text("50000\n", encoding="ascii")
            (child / "cpu.cfs_period_us").write_text("100000\n", encoding="ascii")
            cgroup_paths = photo_work._cgroup_paths
            with (
                patch.object(photo_work, "_cgroup_paths", side_effect=lambda kind: cgroup_paths(kind, root, membership)),
                patch.object(photo_work.os, "sched_getaffinity", return_value=set(range(32)), create=True),
            ):
                self.assertEqual(photo_work._available_cpus(), 1)
                work = PhotoWork(clock=lambda: self.now, memory_headroom=lambda: 4096)
                work.boost()
                self.assertEqual(work.parallelism(), 1)
                with work.background_slot(lambda: True) as first, work.background_slot(lambda: True) as second:
                    self.assertTrue(first)
                    self.assertFalse(second)

    def test_import_retries_a_denied_slot_when_release_precedes_wait(self):
        from contextlib import contextmanager
        from threading import Event

        from backend.services.pipeline import ImportProcessor

        attempts = 0

        @contextmanager
        def slot():
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                self.work.wake_waiters()
            yield attempts > 1

        processor = ImportProcessor(slot_waiter=self.work)
        with patch.object(self.work._lock, "wait", side_effect=AssertionError("Lost slot wake-up")):
            with processor._wait_for_slot(slot, Event()):
                self.assertEqual(attempts, 2)

    def test_slot_release_and_request_end_publish_resource_changes(self):
        token = self.work.change_token()
        with self.work.slot("preview", foreground_job=True) as admitted:
            self.assertTrue(admitted)
        self.assertNotEqual(self.work.change_token(), token)
        self.assertTrue(self.work.begin_request(foreground=True, mutation=True))
        token = self.work.change_token()
        self.work.end_request(foreground=True, mutation=True)
        self.assertNotEqual(self.work.change_token(), token)

    def test_metrics_keep_peak_and_aggregate_after_recent_samples_expire(self):
        for _ in range(32):
            self.work.observe("probe", "wait", 0.2)
        for _ in range(256):
            self.work.observe("probe", "wait", 0.001)
        summary = self.work.measurements()["durations"]["probe"]["wait"]
        self.assertEqual(summary["samples"], 128)
        self.assertEqual(summary["total_samples"], 288)
        self.assertEqual(summary["p95_ms"], 1.0)
        self.assertEqual(summary["aggregate_p95_ms"], 200.0)
        self.assertEqual(summary["max_ms"], 200.0)

    def test_device_budgets_are_shared_with_explicit_import_work(self):
        gpu = WorkCost(cpu=0, memory_mib=96, gpu=1)
        io = WorkCost(cpu=0, memory_mib=32, io=1)
        self.work.boost()
        with self.work.slot("import", cost=gpu, foreground_job=True) as admitted:
            self.assertTrue(admitted)
            with self.work.slot("other-gpu", cost=gpu, foreground_job=True) as denied:
                self.assertFalse(denied)
            with self.work.slot("source", cost=io) as independent:
                self.assertTrue(independent)
                self.assertEqual(self.work.measurements()["active_resources"],
                                 {"cpu": 0, "memory_mib": 128, "gpu": 1, "io": 1})
        self.assertTrue(self.work.drain_background(timeout=0))

    def test_import_compute_yields_to_the_normal_ui_but_can_be_boosted(self):
        self.assertTrue(self.work.begin_request(foreground=True, mutation=False))
        try:
            with self.work.slot("import", foreground_job=True, yield_to_foreground=True) as admitted:
                self.assertFalse(admitted)
            with self.work.slot("interactive-preview", foreground_job=True) as admitted:
                self.assertTrue(admitted)
            self.work.boost()
            with self.work.slot("import", foreground_job=True, yield_to_foreground=True) as admitted:
                self.assertTrue(admitted)
        finally:
            self.work.end_request(foreground=True, mutation=False)
        self.work.reset_boost()
        with self.work.slot("import", foreground_job=True, yield_to_foreground=True) as admitted:
            self.assertTrue(admitted)
            with self.work.slot("import", foreground_job=True, yield_to_foreground=True) as next_import:
                self.assertFalse(next_import)
            self.work.boost()
            with self.work.slot("import", foreground_job=True, yield_to_foreground=True) as next_import:
                self.assertTrue(next_import)

    def test_import_admits_a_waiting_quantum_during_reads_but_yields_to_writes(self):
        self.assertTrue(self.work.begin_request(foreground=True, mutation=False))
        try:
            with self.work.import_writer_slot(lambda: True) as first:
                self.assertFalse(first)
            with self.work.slot("import-source", foreground_job=True, yield_to_foreground=True) as first:
                self.assertFalse(first)

            self.now += 2
            with self.work.import_writer_slot(lambda: True) as admitted:
                self.assertTrue(admitted)
            with self.work.slot("import-source", foreground_job=True, yield_to_foreground=True) as admitted:
                self.assertTrue(admitted)

            self.assertTrue(self.work.begin_request(foreground=True, mutation=True))
            try:
                self.now += 10
                with self.work.import_writer_slot(lambda: True) as denied:
                    self.assertFalse(denied)
                with self.work.slot("import-source", foreground_job=True, yield_to_foreground=True) as denied:
                    self.assertFalse(denied)
            finally:
                self.work.end_request(foreground=True, mutation=True)
        finally:
            self.work.end_request(foreground=True, mutation=False)

    def test_import_writer_gives_waiting_interactive_changes_priority_in_boost(self):
        self.work.boost()
        with self.work.import_writer_slot(lambda: True) as first:
            self.assertTrue(first)
            self.assertFalse(self.work.drain_background(timeout=0))
            self.assertTrue(self.work.begin_request(foreground=True, mutation=True))
            with self.work.import_writer_slot(lambda: True) as next_writer:
                self.assertFalse(next_writer)
        try:
            with self.work.import_writer_slot(lambda: True) as next_writer:
                self.assertFalse(next_writer)
        finally:
            self.work.end_request(foreground=True, mutation=True)
        with self.work.import_writer_slot(lambda: True) as next_writer:
            self.assertTrue(next_writer)

    def test_memory_pressure_delays_index_and_releases_capacity_after_recovery(self):
        available = 300
        work = PhotoWork(clock=lambda: self.now, boost_workers=2, memory_headroom=lambda: available)
        with work.background_slot(lambda: True, "semantic") as denied:
            self.assertFalse(denied)
        available = 1024
        self.now = 2.1
        with work.background_slot(lambda: True, "semantic") as admitted:
            self.assertTrue(admitted)
            self.now += .1
        durations = work.measurements()["durations"]["semantic"]
        self.assertEqual(durations["wait"]["p95_ms"], 2100)
        self.assertEqual(durations["execution"]["p95_ms"], 100)

    def test_cold_model_memory_does_not_take_a_cpu_lane_and_still_requires_headroom(self):
        available = 1000
        work = PhotoWork(clock=lambda: self.now, boost_workers=1, memory_headroom=lambda: available)
        with work.reserve_model_memory("text-model", 1280) as denied:
            self.assertFalse(denied)
        available = 2048
        self.now = 2.1
        with work.background_slot(lambda: True) as indexing:
            self.assertTrue(indexing)
            self.assertTrue(work.begin_request(foreground=True, mutation=False))
            try:
                with work.reserve_model_memory("text-model", 1280) as admitted:
                    self.assertTrue(admitted)
                    self.assertEqual(work.measurements()["active_resources"],
                                     {"cpu": 1, "memory_mib": 1472, "gpu": 0, "io": 1})
                    self.assertFalse(work.drain_background(timeout=0))
                    available = 500
                # The loaded tower is now resident. The next caller must see
                # reduced capacity even within the usual sampling interval.
                self.assertEqual(work.measurements()["memory_limit_mib"], 244)
                with work.reserve_model_memory("image-model", 512) as denied:
                    self.assertFalse(denied)
            finally:
                work.end_request(foreground=True, mutation=False)
        self.assertTrue(work.drain_background(timeout=0))

    def test_index_setup_admits_cold_memory_without_reserving_decode_memory(self):
        available = 850
        work = PhotoWork(clock=lambda: self.now, boost_workers=1, memory_headroom=lambda: available)
        with work.index_preparation_slot(lambda: False, "semantic-index") as denied:
            self.assertFalse(denied)
        with work.index_preparation_slot(lambda: True, "semantic-index") as preparing:
            self.assertTrue(preparing)
            with work.reserve_model_memory("semantic-image-model", 512) as model:
                self.assertTrue(model)
                self.assertEqual(work.measurements()["active_resources"],
                                 {"cpu": 1, "memory_mib": 512, "gpu": 0, "io": 1})
                with work.background_slot(lambda: True, "similarity-index") as denied:
                    self.assertFalse(denied)
        with work.background_slot(lambda: True, "similarity-index") as decoding:
            self.assertTrue(decoding)

        work.begin_request(foreground=True, mutation=False)
        try:
            with work.index_preparation_slot(lambda: True, "semantic-index") as denied:
                self.assertFalse(denied)
        finally:
            work.end_request(foreground=True, mutation=False)
        available = 767
        self.now = 2.1
        with work.index_preparation_slot(lambda: True, "semantic-index") as preparing:
            self.assertTrue(preparing)
            with work.reserve_model_memory("semantic-image-model", 512) as denied:
                self.assertFalse(denied)
        self.assertTrue(work.drain_background(timeout=0))

    def test_close_rejects_work_and_keeps_inflight_reservations_visible(self):
        with self.work.slot("job", foreground_job=True) as admitted:
            self.assertTrue(admitted)
            self.work.close()
            self.assertFalse(self.work.begin_request(foreground=True, mutation=False))
            self.assertFalse(self.work.drain_background(timeout=0))
            with self.work.slot("new-job", foreground_job=True) as denied:
                self.assertFalse(denied)
        self.assertTrue(self.work.drain_background(timeout=0))
        self.work.reopen()
        with self.work.slot("later-job", foreground_job=True) as admitted:
            self.assertTrue(admitted)
