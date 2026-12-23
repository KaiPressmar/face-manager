import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from backend.services import photo_work
from backend.services.photo_work import PhotoWork, WorkCost


class PhotoWorkTest(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.work = PhotoWork(
            clock=lambda: self.now,
            wall_time=lambda: 100 + self.now,
            boost_workers=2,
            boost_seconds=10,
            memory_headroom=lambda: 2048,
        )

    def test_budget_is_shared_by_the_indices_and_released_after_exception(self):
        with self.assertRaises(RuntimeError):
            with self.work.background_slot(lambda: True) as mobile:
                self.assertTrue(mobile)
                with self.work.background_slot(lambda: True) as semantic:
                    self.assertFalse(semantic)
                raise RuntimeError("Stopped")
        with self.work.background_slot(lambda: True) as semantic:
            self.assertTrue(semantic)

    def test_foreground_reads_pause_but_writes_stop_started_background_reads(self):
        self.assertTrue(self.work.begin_request(foreground=True, mutation=False))
        self.assertFalse(self.work.may_start())
        self.assertTrue(self.work.writes_idle())
        self.assertTrue(self.work.begin_request(foreground=True, mutation=True))
        self.assertFalse(self.work.writes_idle())
        self.work.end_request(foreground=True, mutation=True)
        self.work.end_request(foreground=True, mutation=False)
        self.assertTrue(self.work.writes_idle())
        self.work.close()
        self.assertFalse(self.work.writes_idle())

    def test_steady_reads_only_delay_patient_background_work(self):
        self.assertTrue(self.work.begin_request(foreground=True, mutation=False))
        self.assertFalse(self.work.may_start_background("person-suggestions", 10))
        with self.work.slot("person-suggestions", read_patience=10) as admitted:
            self.assertFalse(admitted)
        self.now += 10
        with self.work.slot("other") as admitted:
            self.assertFalse(admitted)  # Without patience reads still hold work back.
        self.assertTrue(self.work.may_start_background("person-suggestions", 10))
        with self.work.slot("person-suggestions", read_patience=10) as admitted:
            self.assertTrue(admitted)
        # Admission restarts the wait; a write blocks it in any case.
        self.assertFalse(self.work.may_start_background("person-suggestions", 10))
        self.assertTrue(self.work.begin_request(foreground=True, mutation=True))
        self.now += 20
        self.assertFalse(self.work.may_start_background("person-suggestions", 10))
        self.assertTrue(self.work.accepting_background())
        self.work.end_request(foreground=True, mutation=True)
        self.assertTrue(self.work.may_start_background("person-suggestions", 10))
        self.work.end_request(foreground=True, mutation=False)
        self.now += 1
        self.assertTrue(self.work.may_start_background("person-suggestions", 10))
        self.work.close()
        self.assertFalse(self.work.accepting_background())

    def test_boost_has_one_bounded_lane_during_visible_reads_and_expires(self):
        self.work.boost()
        status = self.work.status()
        self.assertTrue(status["boosted"])
        self.assertFalse(status["automatic_boost"])
        self.assertEqual(status["expires_at"], 110)
        self.assertEqual(status["index_lane_limit"], 2)
        with self.work.background_slot(lambda: True) as first:
            with self.work.background_slot(lambda: True) as second:
                self.assertTrue(first and second)
                self.assertTrue(self.work.begin_request(foreground=True, mutation=False))
                self.assertEqual(self.work.status()["active_workers"], 2)
        status = self.work.status()
        self.assertTrue(status["admission_paused"])
        self.assertEqual(status["index_mode"], "foreground")
        self.assertEqual(status["index_lane_limit"], 1)
        self.assertIsNone(status["index_blocked_reason"])
        with self.work.background_slot(lambda: True) as admitted:
            self.assertTrue(admitted)
            with self.work.background_slot(lambda: True) as blocked:
                self.assertFalse(blocked)
        self.work.end_request(foreground=True, mutation=False)
        self.assertFalse(self.work.may_start())
        self.assertTrue(self.work.may_start_index())
        self.now = 1.0
        self.assertTrue(self.work.may_start())
        self.now = 10.0
        self.assertFalse(self.work.status()["boosted"])
        self.assertIsNone(self.work.status()["expires_at"])
        self.assertEqual(self.work.status()["index_lane_limit"], 1)

    def test_live_waiting_index_gets_next_compatible_turn_during_recluster(self):
        from threading import Event

        done = Event()
        got_turn = Event()

        def run_semantic():
            with self.work.background_slot(lambda: True, "semantic-index") as admitted:
                if admitted:
                    got_turn.set()
                    done.wait(2)
                return admitted

        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            patch.object(photo_work, "_ADMISSION_WAIT_SECONDS", 0.5),
            self.work.slot("recluster", cost=WorkCost(memory_mib=256)) as grouping,
        ):
            self.assertTrue(grouping)
            try:
                with self.work.background_slot(lambda: True, "similarity-index") as first:
                    self.assertTrue(first)
                    next_index = pool.submit(run_semantic)
                    with self.work._lock:
                        self.assertTrue(self.work._lock.wait_for(lambda: self.work._waiting_turns, timeout=1))
                with self.work.background_slot(lambda: True, "similarity-index") as first:
                    self.assertFalse(first)
                    self.assertTrue(got_turn.is_set())
            finally:
                done.set()
            self.assertTrue(next_index.result(timeout=2))

    def test_abandoned_worker_never_leaves_a_turn_reservation(self):
        work = PhotoWork(clock=lambda: self.now, boost_workers=1, memory_headroom=lambda: 2048)
        with work.background_slot(lambda: True, "similarity-index") as reading:
            self.assertTrue(reading)
            with work.slot("recluster") as grouping:
                self.assertFalse(grouping)
                self.assertEqual(work.status()["workers_status"]["recluster"]["blocked_reason"], "cpu_capacity")
        with work.background_slot(lambda: True, "similarity-index") as reading:
            self.assertTrue(reading)
        with work.slot("recluster") as grouping:
            self.assertTrue(grouping)

    def test_held_turn_keeps_a_retrying_pass_ahead_of_short_background_quanta(self):
        with patch.object(photo_work, "_ADMISSION_WAIT_SECONDS", 0.01):
            with self.work.slot("assignment-review") as review:
                self.assertTrue(review)
                with self.work.slot("person-suggestions", hold_turn=5) as turned_away:
                    self.assertFalse(turned_away)
            # The slot is free. Another quantum arriving before the retry must not take it.
            with self.work.slot("thumbnail-warmup") as intruder:
                self.assertFalse(intruder)
            with self.work.slot("person-suggestions", hold_turn=5) as retry:
                self.assertTrue(retry)
            self.assertFalse(self.work._waiting_turns)
            with self.work.slot("thumbnail-warmup") as later:
                self.assertTrue(later)

    def test_turn_is_not_held_by_default_or_after_the_hold_ran_out(self):
        with patch.object(photo_work, "_ADMISSION_WAIT_SECONDS", 0.01):
            with self.work.slot("assignment-review") as review:
                self.assertTrue(review)
                with self.work.slot("person-suggestions") as plain:
                    self.assertFalse(plain)
            with self.work.slot("thumbnail-warmup") as first:
                self.assertTrue(first)  # Without a hold the turn is gone.
            self.assertFalse(self.work._waiting_turns)
            with self.work.slot("assignment-review") as review:
                with self.work.slot("person-suggestions", hold_turn=0.05) as held:
                    self.assertFalse(held)
            self.assertIn(("held-turn", "person-suggestions"), self.work._waiting_turns)
            time.sleep(0.08)
            with self.work.slot("thumbnail-warmup") as expired:
                self.assertTrue(expired)
            self.assertFalse(self.work._waiting_turns)

    def test_held_turn_is_released_when_the_pass_is_no_longer_eligible(self):
        with patch.object(photo_work, "_ADMISSION_WAIT_SECONDS", 0.01):
            with self.work.slot("assignment-review") as review:
                self.assertTrue(review)
                with self.work.slot("person-suggestions", hold_turn=5) as turned_away:
                    self.assertFalse(turned_away)
            with self.work.slot("person-suggestions", lambda: False, hold_turn=5) as closed:
                self.assertFalse(closed)
            self.assertFalse(self.work._waiting_turns)
            with self.work.slot("thumbnail-warmup") as other:
                self.assertTrue(other)

    def test_incompatible_waiter_does_not_hold_a_free_cpu_lane(self):
        source_only = WorkCost(cpu=0, memory_mib=32, io=1)

        def wait_for_source():
            with self.work.slot("source-inventory", cost=source_only) as admitted:
                return admitted

        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            patch.object(photo_work, "_ADMISSION_WAIT_SECONDS", 0.5),
            self.work.slot("import-source", cost=source_only, foreground_job=True) as first,
            self.work.slot("preview-source", cost=source_only, foreground_job=True) as second,
        ):
            self.assertTrue(first and second)
            waiting = pool.submit(wait_for_source)
            with self.work._lock:
                self.assertTrue(self.work._lock.wait_for(lambda: self.work._waiting_turns, timeout=1))
            with self.work.slot("person-suggestions") as work:
                self.assertTrue(work)
            self.assertFalse(waiting.done())
        self.assertTrue(waiting.result(timeout=2))

    def test_index_uses_spare_capacity_during_import_without_starving_read_or_write_slots(self):
        self.work.boost()
        self.assertEqual(self.work.status(sharing_import=True)["index_lane_limit"], 1)
        with self.work.background_slot(lambda: True, "similarity-index", sharing_import=lambda: True) as index:
            self.assertTrue(index)
            with self.work.background_slot(lambda: True, "semantic-index", sharing_import=lambda: True) as next_index:
                self.assertFalse(next_index)
            # Both independent import stages and the writer can still use their permits.
            with self.work.slot(
                "import-inference", cost=WorkCost(memory_mib=192), foreground_job=True, yield_to_foreground=True
            ) as compute:
                self.assertTrue(compute)
                with self.work.slot(
                    "import-source",
                    cost=WorkCost(cpu=0, memory_mib=96, io=1),
                    foreground_job=True,
                    yield_to_foreground=True,
                ) as source:
                    self.assertTrue(source)
                    with self.work.import_writer_slot(lambda: True) as write:
                        self.assertTrue(write)
            self.assertTrue(self.work.begin_request(foreground=True, mutation=True))
            self.assertEqual(self.work.status()["index_blocked_reason"], "foreground_write")
            self.assertFalse(self.work.may_start_index(sharing_import=True))
            self.work.end_request(foreground=True, mutation=True)
        small = PhotoWork(clock=lambda: self.now, boost_workers=1, memory_headroom=lambda: 2048)
        self.assertFalse(small.may_start_index(sharing_import=True))
        self.assertEqual(small.status(sharing_import=True)["index_blocked_reason"], "concurrent_import")

    def test_interactive_search_blocks_new_index_work_without_becoming_a_write(self):
        self.work.begin_request(foreground=True, mutation=False, interactive_read=True)
        try:
            status = self.work.status()
            self.assertEqual(status["interactive_reads"], 1)
            self.assertEqual(status["foreground_writes"], 0)
            self.assertEqual(status["index_blocked_reason"], "interactive_read")
            self.assertFalse(self.work.may_start_index())
        finally:
            self.work.end_request(foreground=True, mutation=False, interactive_read=True)
        self.assertTrue(self.work.may_start_index())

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
                patch.object(
                    photo_work, "_cgroup_paths", side_effect=lambda kind: cgroup_paths(kind, root, membership)
                ),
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
                patch.object(
                    photo_work, "_cgroup_paths", side_effect=lambda kind: cgroup_paths(kind, root, membership)
                ),
                patch.object(photo_work.os, "sched_getaffinity", return_value=set(range(32)), create=True),
            ):
                self.assertEqual(photo_work._available_cpus(), 1)
                work = PhotoWork(clock=lambda: self.now, memory_headroom=lambda: 4096)
                work.boost()
                self.assertEqual(work.parallelism(), 1)
                with work.background_slot(lambda: True) as first, work.background_slot(lambda: True) as second:
                    self.assertTrue(first)
                    self.assertFalse(second)

    def _headroom_in(self, root: Path, membership: Path):
        cgroup_paths = photo_work._cgroup_paths
        with patch.object(photo_work, "_cgroup_paths", side_effect=lambda kind: cgroup_paths(kind, root, membership)):
            return photo_work._cgroup_memory_headroom()

    @staticmethod
    def _write(path: Path, text: object):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(text), encoding="ascii")

    @unittest.skipUnless(photo_work.sys.platform == "linux", "cgroups are Linux-specific")
    def test_cgroup_v2_headroom_ignores_reclaimable_page_cache(self):
        mib = photo_work._MIB
        with TemporaryDirectory() as directory:
            root = Path(directory)
            self._write(root / "membership", "0::/job\n")
            group = root / "job"
            self._write(group / "memory.max", 4096 * mib)
            self._write(group / "memory.current", 1500 * mib)
            self._write(group / "memory.stat", f"anon 1\nactive_file {900 * mib}\ninactive_file {1000 * mib}\n")
            self.assertEqual(self._headroom_in(root, root / "membership"), 3596)
            # Unreadable or missing values subtract nothing.
            for text in (
                "",
                "anon 1\n",
                "inactive_file\n",
                "inactive_file abc\n",
                f"inactive_file {'9' * 21}\n",
                f"total_inactive_file {1000 * mib}\n",
            ):
                self._write(group / "memory.stat", text)
                self.assertEqual(self._headroom_in(root, root / "membership"), 2596, text)
            (group / "memory.stat").unlink()
            self.assertEqual(self._headroom_in(root, root / "membership"), 2596)
            # More cache than usage never grows the headroom beyond the limit.
            self._write(group / "memory.stat", f"inactive_file {9000 * mib}\n")
            self.assertEqual(self._headroom_in(root, root / "membership"), 4096)

    @unittest.skipUnless(photo_work.sys.platform == "linux", "cgroups are Linux-specific")
    def test_cgroup_v1_headroom_uses_total_inactive_file_only(self):
        mib = photo_work._MIB
        with TemporaryDirectory() as directory:
            root = Path(directory)
            self._write(root / "membership", "4:memory:/job\n")
            group = root / "memory" / "job"
            self._write(group / "memory.limit_in_bytes", 4096 * mib)
            self._write(group / "memory.usage_in_bytes", 1500 * mib)
            self._write(group / "memory.stat", f"inactive_file {200 * mib}\ntotal_inactive_file {1000 * mib}\n")
            self.assertEqual(self._headroom_in(root, root / "membership"), 3596)
            self._write(group / "memory.stat", f"inactive_file {1000 * mib}\n")
            self.assertEqual(self._headroom_in(root, root / "membership"), 2596)

    @unittest.skipUnless(photo_work.sys.platform == "linux", "cgroups are Linux-specific")
    def test_cgroup_headroom_subtracts_cache_per_group_and_keeps_the_tightest_limit(self):
        mib = photo_work._MIB
        with TemporaryDirectory() as directory:
            root = Path(directory)
            self._write(root / "membership", "0::/parent/child\n")
            child, parent = root / "parent" / "child", root / "parent"
            self._write(child / "memory.max", "max")
            self._write(child / "memory.current", 500 * mib)
            self._write(parent / "memory.max", 2000 * mib)
            self._write(parent / "memory.current", 1800 * mib)
            self._write(root / "memory.max", "max")
            self._write(root / "memory.current", 1900 * mib)
            # Cache of the child must not be credited to the parent.
            self._write(child / "memory.stat", f"inactive_file {400 * mib}\n")
            self.assertEqual(self._headroom_in(root, root / "membership"), 200)
            self._write(parent / "memory.stat", f"inactive_file {1000 * mib}\n")
            self.assertEqual(self._headroom_in(root, root / "membership"), 1200)

    @unittest.skipUnless(photo_work.sys.platform == "linux", "cgroups are Linux-specific")
    def test_cgroup_headroom_without_limit_is_unchanged_by_page_cache(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            self._write(root / "membership", "0::/job\n")
            self._write(root / "job" / "memory.max", "max")
            self._write(root / "job" / "memory.current", 100 * photo_work._MIB)
            self._write(root / "job" / "memory.stat", f"inactive_file {50 * photo_work._MIB}\n")
            self.assertIsNone(self._headroom_in(root, root / "membership"))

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
                self.assertEqual(
                    self.work.measurements()["active_resources"], {"cpu": 0, "memory_mib": 128, "gpu": 1, "io": 1}
                )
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
            self.now += 0.1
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
                    self.assertEqual(
                        work.measurements()["active_resources"], {"cpu": 1, "memory_mib": 1472, "gpu": 0, "io": 1}
                    )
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
                self.assertEqual(
                    work.measurements()["active_resources"], {"cpu": 1, "memory_mib": 512, "gpu": 0, "io": 1}
                )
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


class PhotoWorkRequestTest(unittest.IsolatedAsyncioTestCase):
    async def test_middleware_distinguishes_visible_reads_prefetch_search_and_mutation(self):
        from starlette.requests import Request
        from starlette.responses import Response

        from backend import app

        work = PhotoWork(boost_workers=2, memory_headroom=lambda: 2048)
        library = Mock(restoring=False, recovery_required=False)
        cases = (
            ("GET", "/api/images", [], (1, 0, 0), True),
            ("GET", "/api/images", [(b"sec-purpose", b"prefetch;anonymous-client-ip")], (0, 0, 0), True),
            ("GET", "/api/assignment-review/status", [], (0, 0, 0), True),
            ("GET", "/api/assignment-review/activity", [], (0, 0, 0), True),
            ("GET", "/api/images/5/file", [], (1, 1, 0), True),
            ("POST", "/api/images/search", [], (1, 0, 0), True),
            ("POST", "/api/semantic-search/query", [], (1, 1, 0), True),
            ("POST", "/api/visual-search/query", [], (1, 1, 0), True),
            ("POST", "/api/visual-search/example", [], (1, 1, 0), False),
            ("DELETE", "/api/images/5", [(b"purpose", b"prefetch")], (0, 0, 1), False),
        )
        with patch.object(app, "photo_work", work), patch.object(app, "library", library):
            for method, path, headers, counters, reader in cases:
                with self.subTest(method=method, path=path, headers=headers):
                    library.reset_mock()

                    async def handler(_request):
                        status = work.status()
                        self.assertEqual(
                            tuple(
                                status[field]
                                for field in (
                                    "foreground_reads",
                                    "interactive_reads",
                                    "foreground_writes",
                                )
                            ),
                            counters,
                        )
                        self.assertEqual(library.start_read.called, reader)
                        self.assertFalse(library.finish_read.called)
                        return Response(status_code=204)

                    request = Request({"type": "http", "method": method, "path": path, "headers": headers})
                    response = await app.log_unhandled_request_errors(request, handler)
                    self.assertEqual(response.status_code, 204)
                    self.assertEqual(library.finish_read.called, reader)
                    status = work.status()
                    self.assertEqual(
                        status["foreground_reads"] + status["interactive_reads"] + status["foreground_writes"], 0
                    )

    async def test_status_reports_restore_without_taking_a_library_read_lease(self):
        from starlette.requests import Request
        from starlette.responses import JSONResponse

        from backend import app

        work = PhotoWork(boost_workers=2, memory_headroom=lambda: 2048)
        library = Mock(restoring=True, recovery_required=False)

        async def handler(_request):
            status = app.photo_work_status()
            self.assertEqual(status["index_blocked_reason"], "library_restore")
            self.assertFalse(app._visual_analysis_may_run())
            return JSONResponse(status)

        with (
            patch.object(app, "photo_work", work),
            patch.object(app, "library", library),
            patch.object(app.import_queue, "has_work", return_value=False),
        ):
            request = Request({"type": "http", "method": "GET", "path": "/api/photo-work/status", "headers": []})
            response = await app.log_unhandled_request_errors(request, handler)
            self.assertEqual(response.status_code, 200)
        library.start_read.assert_not_called()
        library.finish_read.assert_not_called()

    async def test_committed_index_work_can_share_import_but_audit_and_model_setup_wait(self):
        from backend import app

        work = PhotoWork(boost_workers=2, memory_headroom=lambda: 2048)
        library = Mock(restoring=False, recovery_required=False)
        with (
            patch.object(app, "photo_work", work),
            patch.object(app, "library", library),
            patch.object(app.import_queue, "has_work", return_value=True),
        ):
            self.assertTrue(app._visual_analysis_may_run())
            self.assertFalse(app._visual_scan_may_run())
            self.assertEqual(app._visual_index_parallelism(), 1)
            with app._visual_index_slot("similarity-index") as admitted:
                self.assertTrue(admitted)
            with work.index_preparation_slot(app._visual_scan_may_run, "similarity-index") as admitted:
                self.assertFalse(admitted)
            with patch.object(app, "_imports_finalizing", 1):
                self.assertFalse(app._visual_analysis_may_run())
                self.assertEqual(app.photo_work_status()["index_blocked_reason"], "import_finalizing")

    def test_link_to_one_import_never_waits_for_the_library_writer(self):
        from backend import app

        writer = Mock()
        with (
            patch.object(app.library, "write_lock", writer),
            patch.object(app.import_queue, "single_running_job_id", return_value="active-import") as lookup,
        ):
            writer.acquire.return_value = False
            self.assertIsNone(app._suggestion_blocking_import_job_id())
            writer.acquire.assert_called_once_with(blocking=False)
            writer.release.assert_not_called()
            lookup.assert_not_called()

            writer.acquire.return_value = True
            with patch.object(app, "_imports_finalizing", 2):
                self.assertIsNone(app._suggestion_blocking_import_job_id())
            writer.release.assert_called_once_with()
            lookup.assert_not_called()

            with patch.object(app, "_imports_finalizing", 0):
                self.assertEqual(app._suggestion_blocking_import_job_id(), "active-import")
            lookup.assert_called_once_with()
            self.assertEqual(writer.release.call_count, 2)
