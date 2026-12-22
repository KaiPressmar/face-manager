"""Behaviour of the clustering queue's never-drop scheduling.

The queue must accept every reclustering request. While the SQLite writer is
busy (an import is running) a request stays visibly ``queued`` and starts on its
own once the readiness gate opens. Requests that arrive while another pass runs
are coalesced into a single pending slot, with higher priority winning.
"""

import threading
import time
import unittest

from backend.services.autocluster_queue import (
    AutoClusterQueue,
    PRIORITY_IDLE_RECLUSTER,
    PRIORITY_MANUAL_RECLUSTER,
)


def _wait_for(predicate, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


class AutoClusterQueueTest(unittest.TestCase):
    def _new_queue(self, **kwargs) -> AutoClusterQueue:
        queue = AutoClusterQueue(**kwargs)
        self.addCleanup(self._join_worker, queue)
        return queue

    @staticmethod
    def _join_worker(queue: AutoClusterQueue) -> None:
        queue.request_cancel()
        for _ in range(3):
            with queue._lock:
                thread = queue._thread
            if thread is None:
                return
            thread.join(2.0)
            if not thread.is_alive():
                return

    def _status(self, queue: AutoClusterQueue):
        task = queue.snapshot()["task"]
        return task["status"] if task else None

    def test_shutdown_cancels_active_and_discards_pending(self):
        entered = threading.Event()
        exited = threading.Event()
        calls = []

        def repair(progress_callback=None, cancel_token=None):
            calls.append("active")
            entered.set()
            while not cancel_token.is_set():
                cancel_token.wait_if_paused()
                time.sleep(0.01)
            exited.set()
            return 0

        queue = self._new_queue(count_callable=lambda: 1, repair_callable=repair)
        queue.start("active")
        self.assertTrue(entered.wait(2))
        queue.start("pending", repair_callable=lambda progress_callback=None: calls.append("pending") or 1)
        queue.stop(timeout=2)
        self.assertTrue(exited.is_set())
        self.assertEqual(calls, ["active"])
        self.assertEqual(self._status(queue), "cancelled")
        self.assertIsNone(queue.start("late"))
        queue.resume_after_shutdown()
        self.assertIsNotNone(queue.start("restarted", repair_callable=lambda progress_callback=None: 1))

    def test_shutdown_cancels_deferred_task(self):
        for pause_before_start in (False, True):
            with self.subTest(pause_before_start=pause_before_start):
                queue = self._new_queue(count_callable=lambda: 1, ready_gate=lambda: False)
                task = queue.start("deferred")
                if pause_before_start:
                    self.assertEqual(queue.pause(task["id"])["status"], "paused")
                queue.stop(timeout=1)
                queue.notify_ready()
                self.assertEqual(self._status(queue), "cancelled")

    def _cancellable_repair(self, entered):
        def repair(progress_callback=None, cancel_token=None):
            entered.set()
            while not cancel_token.is_set():
                cancel_token.wait_if_paused()
                time.sleep(0.01)
            return 0

        return repair

    def test_cancel_reason_tells_superseded_user_and_shutdown_cancellations_apart(self):
        entered = threading.Event()
        queue = self._new_queue(count_callable=lambda: 1, repair_callable=self._cancellable_repair(entered))
        task = queue.start("running")
        self.assertTrue(entered.wait(2))
        self.assertIsNone(queue.snapshot()["task"]["cancel_reason"])
        self.assertTrue(queue.request_cancel(timeout=2))
        cancelled = queue.snapshot()["task"]
        self.assertEqual((cancelled["status"], cancelled["cancel_reason"]), ("cancelled", "superseded"))

        for cancel, reason in (
            (lambda task_id: queue.cancel(task_id), "user"),
            (lambda task_id: queue.request_stop(), "shutdown"),
        ):
            with self.subTest(reason=reason):
                entered.clear()
                queue.resume_after_shutdown()
                queue.dismiss(task["id"])
                task = queue.start("running")
                self.assertTrue(entered.wait(2))
                cancel(task["id"])
                self.assertTrue(_wait_for(lambda: self._status(queue) == "cancelled"))
                self.assertEqual(queue.snapshot()["task"]["cancel_reason"], reason)

    def test_cancel_reason_of_a_deferred_task_and_stronger_reasons_win(self):
        queue = self._new_queue(count_callable=lambda: 1, ready_gate=lambda: False)
        queue.start("deferred")
        self.assertTrue(queue.request_cancel())
        self.assertEqual(
            (self._status(queue), queue.snapshot()["task"]["cancel_reason"]),
            ("cancelled", "superseded"),
        )
        entered = threading.Event()
        running = self._new_queue(count_callable=lambda: 1, repair_callable=self._cancellable_repair(entered))
        task = running.start("running")
        self.assertTrue(entered.wait(2))
        running.request_cancel()
        self.assertEqual(running.cancel(task["id"])["cancel_reason"], "user")
        running.request_cancel()
        self.assertEqual(running.snapshot()["task"]["cancel_reason"], "user")
        self.assertTrue(_wait_for(lambda: self._status(running) == "cancelled"))

    def test_noncooperative_worker_blocks_restart_after_shutdown_timeout(self):
        entered = threading.Event()
        release = threading.Event()

        def repair(progress_callback=None, cancel_token=None):
            entered.set()
            release.wait(2)
            return 0

        queue = self._new_queue(count_callable=lambda: 1, repair_callable=repair)
        queue.start("active")
        self.assertTrue(entered.wait(2))
        try:
            with self.assertRaisesRegex(TimeoutError, "did not stop"):
                queue.stop(timeout=0.01)
            with self.assertRaisesRegex(RuntimeError, "still running"):
                queue.resume_after_shutdown()
            self.assertIsNone(queue.start("late"))
        finally:
            release.set()
        queue.stop(timeout=2)
        queue.resume_after_shutdown()

    def test_request_runs_immediately_when_gate_open(self):
        ran = threading.Event()
        queue = self._new_queue(
            count_callable=lambda: 5,
            repair_callable=lambda progress_callback=None: ran.set() or 5,
            ready_gate=lambda: True,
        )

        task = queue.start("manual", kind="full_recluster")

        self.assertIsNotNone(task)
        self.assertTrue(ran.wait(2.0))
        self.assertTrue(_wait_for(lambda: self._status(queue) == "completed"))

    def test_request_stays_queued_until_gate_opens(self):
        gate_open = threading.Event()
        ran = threading.Event()
        queue = self._new_queue(
            count_callable=lambda: 5,
            repair_callable=lambda progress_callback=None: ran.set() or 5,
            ready_gate=gate_open.is_set,
        )

        task = queue.start("manual", kind="full_recluster")

        # Accepted and visible as queued, but not started while the gate is shut.
        self.assertEqual(task["status"], "queued")
        self.assertFalse(ran.wait(0.2))
        self.assertEqual(self._status(queue), "queued")

        # Opening the gate and nudging the queue starts the deferred task.
        gate_open.set()
        queue.notify_ready()
        self.assertTrue(ran.wait(2.0))
        self.assertTrue(_wait_for(lambda: self._status(queue) == "completed"))

    def test_request_never_returns_none_while_work_exists(self):
        queue = self._new_queue(
            count_callable=lambda: 0,
            repair_callable=lambda progress_callback=None: 0,
            ready_gate=lambda: True,
        )

        self.assertIsNone(queue.start("manual", kind="full_recluster"))

    def test_higher_priority_request_supersedes_deferred_one(self):
        gate_open = threading.Event()
        seen_kinds: list[str] = []

        def repair(progress_callback=None):
            seen_kinds.append("ran")
            return 3

        queue = self._new_queue(
            count_callable=lambda: 3,
            repair_callable=repair,
            ready_gate=gate_open.is_set,
        )

        queue.start("idle", kind="unassigned_recluster", priority=PRIORITY_IDLE_RECLUSTER)
        superseded = queue.start("manual", kind="full_recluster", priority=PRIORITY_MANUAL_RECLUSTER)

        self.assertEqual(superseded["kind"], "full_recluster")
        self.assertEqual(self._status(queue), "queued")

    def test_pending_request_runs_after_active_task_finishes(self):
        release_first = threading.Event()
        first_started = threading.Event()
        second_ran = threading.Event()

        def first(progress_callback=None):
            first_started.set()
            release_first.wait(2.0)
            return 4

        def second(progress_callback=None):
            second_ran.set()
            return 2

        queue = self._new_queue(
            count_callable=lambda: 4,
            repair_callable=first,
            ready_gate=lambda: True,
        )

        queue.start("first", kind="full_recluster", priority=PRIORITY_IDLE_RECLUSTER)
        self.assertTrue(first_started.wait(2.0))

        # Arrives while the first pass runs: it must be coalesced, not dropped.
        queue.start(
            "second",
            kind="full_recluster",
            count_callable=lambda: 2,
            repair_callable=second,
            priority=PRIORITY_MANUAL_RECLUSTER,
        )
        self.assertFalse(second_ran.is_set())

        release_first.set()
        self.assertTrue(second_ran.wait(2.0))

    def _start_first_and_queue_second(self, queue, second_count, second_repair, release_first):
        """Run a first task and coalesce a second request behind it."""
        first_started = threading.Event()

        def first(progress_callback=None):
            first_started.set()
            release_first.wait(2.0)
            return 1

        task = queue.start("first", repair_callable=first)
        self.assertTrue(first_started.wait(2.0))
        queue.start("second", count_callable=second_count, repair_callable=second_repair)
        return task

    def test_counting_a_promoted_request_does_not_hold_the_queue_lock(self):
        release_first, count_entered, release_count, ran = (threading.Event() for _ in range(4))

        def blocking_count():
            count_entered.set()
            release_count.wait(2.0)
            return 7

        def second(progress_callback=None):
            ran.set()
            return 7

        queue = self._new_queue(count_callable=lambda: 1)
        self.addCleanup(release_count.set)
        self.addCleanup(release_first.set)
        self._start_first_and_queue_second(queue, blocking_count, second, release_first)
        release_first.set()
        self.assertTrue(count_entered.wait(2.0))

        # The count is running in the worker; every queue operation still answers at once.
        acquired = []
        probe = threading.Thread(target=lambda: acquired.append(queue._lock.acquire(timeout=1.0)), daemon=True)
        probe.start()
        probe.join(2.0)
        self.assertEqual(acquired, [True])
        queue._lock.release()
        task = queue.snapshot()["task"]
        self.assertEqual((task["reason"], task["stage"], task["total_faces"]), ("second", "preparing", 0))
        self.assertIsNotNone(queue.start("third", priority=PRIORITY_MANUAL_RECLUSTER))
        self.assertFalse(ran.is_set())

        release_count.set()
        self.assertTrue(ran.wait(2.0))
        # The request that arrived during the count runs after the counted one.
        self.assertTrue(_wait_for(lambda: (queue.snapshot()["task"] or {}).get("reason") == "third"))

    def test_promoted_request_without_faces_is_dropped_and_keeps_the_finished_task_visible(self):
        release_first, ran = threading.Event(), threading.Event()
        queue = self._new_queue(count_callable=lambda: 1)
        first = self._start_first_and_queue_second(
            queue,
            lambda: 0,
            lambda progress_callback=None: ran.set() or 0,
            release_first,
        )
        release_first.set()
        self.assertTrue(_wait_for(lambda: self._status(queue) == "completed"))
        self.assertTrue(_wait_for(lambda: queue._thread is None or not queue._thread.is_alive()))
        task = queue.snapshot()["task"]
        self.assertEqual((task["id"], task["reason"]), (first["id"], "first"))
        self.assertFalse(ran.is_set())

    def test_request_arriving_while_an_empty_promoted_request_counts_still_runs(self):
        release_first, count_entered, release_count, ran = (threading.Event() for _ in range(4))

        def empty_count():
            count_entered.set()
            release_count.wait(2.0)
            return 0

        queue = self._new_queue(count_callable=lambda: 1)
        self.addCleanup(release_count.set)
        self.addCleanup(release_first.set)
        self._start_first_and_queue_second(queue, empty_count, lambda progress_callback=None: 0, release_first)
        release_first.set()
        self.assertTrue(count_entered.wait(2.0))
        queue.start("third", count_callable=lambda: 3, repair_callable=lambda progress_callback=None: ran.set() or 3)
        release_count.set()
        self.assertTrue(ran.wait(2.0))
        self.assertEqual(queue.snapshot()["task"]["reason"], "third")

    def test_failing_count_of_a_promoted_request_fails_that_task(self):
        release_first = threading.Event()

        def broken_count():
            raise RuntimeError("count failed")

        queue = self._new_queue(count_callable=lambda: 1)
        self._start_first_and_queue_second(queue, broken_count, lambda progress_callback=None: 0, release_first)
        release_first.set()
        self.assertTrue(
            _wait_for(
                lambda: (queue.snapshot()["task"] or {}).get("reason") == "second" and self._status(queue) == "failed"
            )
        )
        task = queue.snapshot()["task"]
        self.assertEqual((task["last_error"], task["stage"]), ("count failed", "failed"))

    def test_terminal_dismissal_does_not_strand_the_pending_request(self):
        for terminal in ("completed", "failed", "cancelled"):
            with self.subTest(terminal=terminal):
                entered, release, ran = threading.Event(), threading.Event(), threading.Event()
                dismissed = []
                calls = []

                def first(progress_callback=None):
                    entered.set()
                    release.wait(2)
                    if terminal == "failed":
                        raise RuntimeError("test repair failure")
                    return 1

                def second(progress_callback=None):
                    calls.append("second")
                    ran.set()
                    return 1

                def on_change():
                    task = queue.snapshot()["task"]
                    if task and task["reason"] == "first" and task["status"] == terminal:
                        dismissed.append(queue.dismiss(task["id"]))

                queue = self._new_queue(count_callable=lambda: 1, on_change=on_change)
                task = queue.start("first", repair_callable=first)
                self.assertTrue(entered.wait(2))
                first_worker = queue._thread
                queue.start("second", repair_callable=second)
                if terminal == "cancelled":
                    self.assertEqual(queue.cancel(task["id"])["status"], "cancelling")
                release.set()
                self.assertTrue(ran.wait(2))
                first_worker.join(2)
                self.assertEqual(dismissed, [True])
                self.assertEqual(calls, ["second"])

    def test_queue_is_idle_only_once_the_worker_has_exited(self):
        # After its task is completed the worker still notifies listeners (and may read the
        # library); a caller removing the library folder must wait for the worker itself.
        notifying, release = threading.Event(), threading.Event()
        queue = None

        def on_change():
            task = queue.snapshot()["task"] if queue is not None else None
            if task and task["status"] == "completed" and not notifying.is_set():
                notifying.set()
                release.wait(2)

        queue = self._new_queue(count_callable=lambda: 1, repair_callable=lambda **_kwargs: 1, on_change=on_change)
        self.assertTrue(queue.is_idle())
        queue.start("placement")
        self.assertTrue(notifying.wait(2))
        self.assertEqual(queue.snapshot()["task"]["status"], "completed")
        self.assertFalse(queue.is_idle())
        release.set()
        self.assertTrue(_wait_for(queue.is_idle))

    def test_running_task_can_pause_resume_cancel_and_be_dismissed(self):
        started = threading.Event()

        def repair(progress_callback=None, cancel_token=None):
            started.set()
            processed = 0
            while processed < 20:
                if cancel_token.wait_if_paused() or cancel_token.is_set():
                    return processed
                processed += 1
                progress_callback(processed, 20)
                time.sleep(0.01)
            return processed

        queue = self._new_queue(
            count_callable=lambda: 20,
            repair_callable=repair,
            ready_gate=lambda: True,
        )
        task = queue.start("manual", kind="full_recluster")
        self.assertTrue(started.wait(1))

        self.assertEqual(queue.pause(task["id"])["status"], "paused")
        paused_progress = queue.snapshot()["task"]["processed_faces"]
        time.sleep(0.05)
        self.assertEqual(queue.snapshot()["task"]["processed_faces"], paused_progress)

        self.assertEqual(queue.resume(task["id"])["status"], "running")
        self.assertTrue(_wait_for(lambda: queue.snapshot()["task"]["processed_faces"] > paused_progress))
        queue.pause(task["id"])
        queue.cancel(task["id"])
        self.assertTrue(_wait_for(lambda: self._status(queue) == "cancelled"))
        self.assertTrue(queue.dismiss(task["id"]))
        self.assertIsNone(queue.snapshot()["task"])

    def test_running_reason_names_only_a_running_task(self):
        gate_open = threading.Event()
        started = threading.Event()
        release = threading.Event()

        def repair(progress_callback=None, cancel_token=None):
            started.set()
            while not release.is_set():
                if cancel_token.wait_if_paused() or cancel_token.is_set():
                    return 0
                time.sleep(0.01)
            return 1

        queue = self._new_queue(count_callable=lambda: 5, repair_callable=repair, ready_gate=gate_open.is_set)
        self.assertIsNone(queue.running_reason())
        task = queue.start("clustering_recipe:9", kind="full_recluster")
        self.assertEqual(task["status"], "queued")
        self.assertIsNone(queue.running_reason())

        gate_open.set()
        queue.notify_ready()
        self.assertTrue(started.wait(2))
        self.assertEqual(queue.running_reason(), "clustering_recipe:9")
        queue.pause(task["id"])
        self.assertIsNone(queue.running_reason())
        queue.resume(task["id"])
        self.assertEqual(queue.running_reason(), "clustering_recipe:9")

        release.set()
        self.assertTrue(_wait_for(lambda: self._status(queue) == "completed"))
        self.assertIsNone(queue.running_reason())

    def test_running_task_reports_refining_saving_and_finalizing(self):
        phases = []

        def capture_stage():
            task = queue.snapshot()["task"]
            if task is not None and task["stage"] not in phases:
                phases.append(task["stage"])

        def repair(progress_callback, stage_callback):
            progress_callback(109729, 109730)
            stage_callback("refining")
            stage_callback("saving")
            progress_callback(109730, 109730)
            stage_callback("finalizing")
            return 109730

        queue = self._new_queue(count_callable=lambda: 109730, repair_callable=repair, on_change=capture_stage)
        queue.start("manual", kind="full_recluster")
        self.assertTrue(_wait_for(lambda: self._status(queue) == "completed"))
        self.assertEqual(phases, ["processing", "refining", "saving", "finalizing", "completed"])

    def test_pending_recipe_can_finalize_without_rebuilding_faces(self):
        finalized = threading.Event()

        def repair(progress_callback):
            finalized.set()
            return 0

        queue = self._new_queue(count_callable=lambda: 0, repair_callable=repair)
        self.assertIsNone(queue.start("ordinary"))
        self.assertIsNotNone(queue.start("recipe", run_when_empty=True))
        self.assertTrue(finalized.wait(1))
        self.assertTrue(_wait_for(lambda: self._status(queue) == "completed"))
        self.assertEqual(queue.snapshot()["task"]["processed_faces"], 0)


class YieldingRegroupTest(unittest.TestCase):
    """A regroup that yields to writes (#294-2, review B1/S1)."""

    def _new_queue(self, **kwargs) -> AutoClusterQueue:
        queue = AutoClusterQueue(**kwargs)
        self.addCleanup(queue.stop, 2.0)
        return queue

    def _regroup(self, phase, release):
        """A regroup that reports its phases: planning, waiting, writing."""
        seen = {}

        def repair(progress_callback=None, cancel_token=None, regroup_activity=None):
            seen["activity"] = regroup_activity
            phase.put("planning")
            while not release.is_set() and not cancel_token.is_set():
                regroup_activity.checkpoint(holding_work_slot=True)
                time.sleep(0.01)
            regroup_activity.writing(True)
            phase.put("writing")
            while not cancel_token.is_set():
                cancel_token.wait_if_paused()
                time.sleep(0.01)
            regroup_activity.writing(False)
            return 0

        return repair, seen

    def test_writes_do_not_cancel_a_yielding_regroup_and_planning_is_not_busy(self):
        import queue as queue_module

        phase, release = queue_module.Queue(), threading.Event()
        repair, seen = self._regroup(phase, release)
        queue = self._new_queue(count_callable=lambda: 1)
        task = queue.start(
            "idle",
            kind="full_recluster",
            repair_callable=repair,
            priority=PRIORITY_IDLE_RECLUSTER,
            yields_to_writes=True,
        )
        self.assertTrue(task["yields_to_writes"])
        self.assertEqual(phase.get(timeout=2), "planning")
        self.assertIsNotNone(seen["activity"])
        # Planning or waiting: other background work may run, and writes need not wait.
        self.assertFalse(queue.blocks_background_work())
        self.assertTrue(queue.request_cancel(timeout=0.5, writes_only=True))
        self.assertEqual(queue.snapshot()["task"]["status"], "running")

        release.set()
        self.assertEqual(phase.get(timeout=2), "writing")
        self.assertTrue(queue.blocks_background_work())
        self.assertEqual(queue.pause(task["id"])["status"], "paused")
        # Paused between chunks the regroup holds nothing.
        seen["activity"].writing(False)
        self.assertFalse(queue.blocks_background_work())
        queue.resume(task["id"])
        seen["activity"].writing(True)
        self.assertTrue(queue.blocks_background_work())

        # Cancelling for an exclusive operation (restore, shutdown) still stops it.
        self.assertTrue(queue.request_cancel(timeout=2))
        self.assertEqual(queue.snapshot()["task"]["status"], "cancelled")
        self.assertFalse(queue.blocks_background_work())

    def test_ordinary_tasks_stay_busy_and_are_cancelled_by_writes(self):
        entered = threading.Event()

        def repair(progress_callback=None, cancel_token=None, regroup_activity=None):
            self.assertIsNone(regroup_activity)
            entered.set()
            while not cancel_token.is_set():
                time.sleep(0.01)
            return 0

        queue = self._new_queue(count_callable=lambda: 1, repair_callable=repair)
        queue.start("manual", kind="full_recluster", priority=PRIORITY_MANUAL_RECLUSTER)
        self.assertTrue(entered.wait(2))
        self.assertTrue(queue.blocks_background_work())
        self.assertTrue(queue.request_cancel(timeout=2, writes_only=True))
        self.assertEqual(queue.snapshot()["task"]["status"], "cancelled")

    def test_pending_placement_runs_inline_at_a_safe_point(self):
        import queue as queue_module

        phase, release = queue_module.Queue(), threading.Event()
        repair, _seen = self._regroup(phase, release)
        placed, successes, busy_inside = [], [], []
        queue = None

        def place(progress_callback=None, cancel_token=None, work_slot="default"):
            busy_inside.append(queue.blocks_background_work())
            placed.append(work_slot)
            return 3

        queue = self._new_queue(count_callable=lambda: 1, repair_callable=place, on_success=successes.append)
        queue.start(
            "idle",
            kind="full_recluster",
            repair_callable=repair,
            priority=PRIORITY_IDLE_RECLUSTER,
            yields_to_writes=True,
        )
        self.assertEqual(phase.get(timeout=2), "planning")
        queue.start("inbox_placement:import")
        self.assertTrue(_wait_for(lambda: placed == [None]))
        self.assertEqual(successes, [3])
        self.assertEqual(busy_inside, [True])
        self.assertEqual(queue.snapshot()["task"]["kind"], "full_recluster")
        # A regroup request is never run inline: it waits for the running one.
        queue.start(
            "idle-again",
            kind="full_recluster",
            repair_callable=repair,
            priority=PRIORITY_IDLE_RECLUSTER,
            yields_to_writes=True,
        )
        time.sleep(0.05)
        self.assertEqual(placed, [None])
        release.set()
        self.assertEqual(phase.get(timeout=2), "writing")

    def test_a_regroup_queued_behind_other_work_still_yields_to_writes(self):
        import queue as queue_module

        phase, release = queue_module.Queue(), threading.Event()
        repair, seen = self._regroup(phase, release)
        blocker_release, blocker_entered = threading.Event(), threading.Event()

        def blocker(progress_callback=None, cancel_token=None):
            blocker_entered.set()
            blocker_release.wait(2)
            return 1

        queue = self._new_queue(count_callable=lambda: 1, repair_callable=blocker)
        queue.start("placement")
        self.assertTrue(blocker_entered.wait(2))
        # The regroup waits behind the running task and is promoted when it ends.
        queue.start(
            "idle",
            kind="full_recluster",
            repair_callable=repair,
            priority=PRIORITY_IDLE_RECLUSTER,
            yields_to_writes=True,
        )
        blocker_release.set()
        self.assertEqual(phase.get(timeout=2), "planning")
        self.assertTrue(queue.snapshot()["task"]["yields_to_writes"])
        self.assertIsNotNone(seen["activity"])
        self.assertFalse(queue.blocks_background_work())
        self.assertTrue(queue.request_cancel(timeout=0.5, writes_only=True))
        self.assertEqual(queue.snapshot()["task"]["status"], "running")
        release.set()
        self.assertEqual(phase.get(timeout=2), "writing")

    def test_shutdown_stops_a_regroup_waiting_for_a_quiet_writer(self):
        from backend.services.pool_regroup_writer import PoolSnapshot, PoolWritePlan, write_pool_plan

        results, entered = [], threading.Event()

        class _NoConnection:
            def cursor(self):
                class _Cursor:
                    def execute(self, *_args):
                        return self

                    def fetchone(self):
                        return None

                return _Cursor()

        def repair(progress_callback=None, cancel_token=None, regroup_activity=None):
            plan = PoolWritePlan([1], [-1], frozenset(), PoolSnapshot({1: 5}, {5: None}))
            entered.set()
            results.append(
                write_pool_plan(
                    _NoConnection(),
                    plan,
                    may_write=lambda: False,
                    cancel_token=cancel_token,
                    activity=regroup_activity,
                )
            )
            return 0

        queue = AutoClusterQueue(count_callable=lambda: 1, repair_callable=repair)
        queue.start("idle", kind="full_recluster", yields_to_writes=True)
        self.assertTrue(entered.wait(2))
        self.assertTrue(_wait_for(lambda: queue.snapshot()["task"]["status"] == "running"))
        self.assertFalse(queue.blocks_background_work())
        queue.stop(timeout=2)
        self.assertEqual(queue.snapshot()["task"]["status"], "cancelled")
        self.assertFalse(results[0].completed)
        self.assertFalse(results[0].stalled)


if __name__ == "__main__":
    unittest.main()
