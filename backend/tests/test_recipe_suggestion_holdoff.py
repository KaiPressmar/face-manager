"""Person suggestion passes wait while the one-time clustering-recipe regroup runs.

Every person the regroup commits makes a suggestion pass obsolete, so starting
passes during it only starves the regroup of the shared work slot. The first
publication and passes after review writes still run.
"""

import threading
import unittest
from contextlib import ExitStack
from unittest.mock import Mock, patch

from backend import app
from backend.services.autocluster_queue import AutoClusterQueue
from backend.services.idle_recluster import IdleReclusterScheduler


class RecipeSuggestionHoldOffTest(unittest.TestCase):
    def setUp(self):
        self.now = 10_000.0
        self.published = True
        self.release = threading.Event()
        self.started = threading.Event()
        self.addCleanup(self.release.set)
        self.queue = AutoClusterQueue(
            count_callable=lambda: 5,
            repair_callable=self._repair,
            ready_gate=lambda: True,
        )
        self.addCleanup(self._join_queue)
        self.scheduler = IdleReclusterScheduler(lambda: False, lambda _reason: None, debounce_seconds=3600)
        self.addCleanup(self.scheduler.stop)
        self.pass_times = [float("-inf"), float("-inf")]
        clock = lambda: self.now  # noqa: E731
        stack = ExitStack()
        self.addCleanup(stack.close)
        for target, value in (
            ("backend.app.auto_cluster_queue", self.queue),
            ("backend.app.idle_recluster_scheduler", self.scheduler),
            ("backend.app._suggestion_pass_times", self.pass_times),
            ("backend.app.monotonic", clock),
            ("backend.services.idle_recluster.monotonic", clock),
            ("backend.app.person_face_scores_published", lambda: self.published),
            ("backend.app._clustering_lets_review_work_run", lambda: True),
            ("backend.app.suggestion_read_patience_for_next_pass", lambda patience: patience),
        ):
            stack.enter_context(patch(target, value))
        stack.enter_context(patch.object(app.photo_work, "may_start_background", return_value=True))
        stack.enter_context(patch.object(app.photo_work, "may_start", return_value=True))
        stack.enter_context(patch.object(app.photo_work, "writes_idle", return_value=True))

    def _repair(self, progress_callback=None):
        # Ignores cancellation until released, so a cancelled task stays "cancelling".
        self.started.set()
        self.release.wait(5)
        return 1

    def _join_queue(self):
        self.release.set()
        with self.queue._lock:
            thread = self.queue._thread
        if thread is not None:
            thread.join(2)

    def _run(self, reason):
        task = self.queue.start(reason, kind="full_recluster")
        self.assertTrue(self.started.wait(2))
        return task

    def test_due_waits_for_the_recipe_regroup_once_scores_are_published(self):
        self.assertTrue(app._person_suggestion_work_due())
        self._run(app.CLUSTERING_RECIPE_REASON)
        self.assertEqual(app.CLUSTERING_RECIPE_REASON, f"clustering_recipe:{app.CLUSTERING_RECIPE_VERSION}")
        self.pass_times[:] = [self.now - 200, self.now - 100]
        self.assertFalse(app._person_suggestion_work_due())

    def test_first_publication_still_runs_during_the_regroup(self):
        self._run(app.CLUSTERING_RECIPE_REASON)
        self.published = False
        self.pass_times[:] = [self.now - 20, self.now - 10]
        self.assertTrue(app._person_suggestion_work_due())

    def test_paused_or_cancelling_regroup_does_not_hold_off(self):
        task = self._run(app.CLUSTERING_RECIPE_REASON)
        self.pass_times[:] = [self.now - 20, self.now - 10]
        self.assertFalse(app._person_suggestion_work_due())
        self.queue.pause(task["id"])
        self.assertTrue(app._person_suggestion_work_due())
        self.queue.resume(task["id"])
        self.assertFalse(app._person_suggestion_work_due())
        self.assertEqual(self.queue.cancel(task["id"])["status"], "cancelling")
        self.assertTrue(app._person_suggestion_work_due())

    def test_idle_and_manual_regroups_do_not_hold_off(self):
        self.pass_times[:] = [self.now - 20, self.now - 10]
        for reason in (f"idle:{app.CLUSTERING_RECIPE_REASON}", "manual"):
            with self.subTest(reason=reason):
                self.started.clear()
                self._run(reason)
                self.assertTrue(app._person_suggestion_work_due())
                self.release.set()
                self._join_queue()
                self.release.clear()

    def test_a_started_pass_is_not_interrupted(self):
        self._run(app.CLUSTERING_RECIPE_REASON)
        self.pass_times[:] = [self.now - 20, self.now - 10]
        self.assertFalse(app._person_suggestion_work_due())
        # Only the start is held off: a running pass keeps its readiness and continuation checks.
        with patch("backend.app._review_changes_settled", return_value=True):
            self.assertTrue(app._person_suggestion_work_ready())
            self.assertTrue(app._review_work_may_continue(Mock(stopping=False)))

    def test_a_review_write_gets_a_pass_at_most_every_debounce_period(self):
        self._run(app.CLUSTERING_RECIPE_REASON)
        self.pass_times[:] = [self.now - 60, self.now - 30]
        self.scheduler.mark_dirty("assignment")  # A review write after the last pass started.
        self.now += app.REVIEW_QUIET_SECONDS + 1  # The write has settled; 35 s since the pass ended.
        self.assertFalse(app._person_suggestion_work_due())
        self.now = self.pass_times[1] + app.IDLE_RECLUSTER_DEBOUNCE_SECONDS
        self.assertTrue(app._person_suggestion_work_due())

        # That pass runs; without a newer write the next one waits for the regroup again.
        with patch("backend.app._run_person_suggestion_pass", side_effect=lambda: self._advance(30) or True):
            self.assertTrue(app._refresh_person_suggestion_work())
        self.assertEqual(self.pass_times, [self.now - 30, self.now])
        self.now += 1000
        self.assertFalse(app._person_suggestion_work_due())

    def test_a_write_during_a_pass_counts_for_the_next_one(self):
        self._run(app.CLUSTERING_RECIPE_REASON)
        self.published = True

        def run_pass():
            self._advance(5)
            self.scheduler.mark_dirty("assignment")  # Interrupts or misses this pass.
            self._advance(5)
            return False

        with patch("backend.app._run_person_suggestion_pass", side_effect=run_pass):
            app._refresh_person_suggestion_work()
        self.now += app.IDLE_RECLUSTER_DEBOUNCE_SECONDS - 1
        self.assertFalse(app._person_suggestion_work_due())
        self.now += 1
        self.assertTrue(app._person_suggestion_work_due())

    def _advance(self, seconds):
        self.now += seconds


if __name__ == "__main__":
    unittest.main()
