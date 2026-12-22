import threading
import unittest
from contextlib import contextmanager, nullcontext
from unittest.mock import Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api import person_batch
from backend.services import person_face_scoring, person_suggestions
from backend.services.person_suggestion_worker import PersonSuggestionWorker


class PersonSuggestionWorkerTest(unittest.TestCase):
    def test_skips_refresh_when_busy_and_wakes_when_ready(self):
        busy_checked = threading.Event()
        ready = threading.Event()
        published = threading.Event()

        def is_ready():
            if ready.is_set():
                return True
            busy_checked.set()
            return False

        refresh = Mock(return_value=True)
        worker = PersonSuggestionWorker(is_ready, refresh, published.set, interval_seconds=60)
        self.addCleanup(worker.stop)
        worker.start()
        self.assertTrue(busy_checked.wait(2))
        refresh.assert_not_called()

        ready.set()
        worker.wake()
        self.assertTrue(published.wait(2))
        worker.stop()
        refresh.assert_called_once_with()

    def test_wakes_during_refresh_coalesce_into_one_check(self):
        refreshing = threading.Event()
        release = threading.Event()
        published = threading.Event()

        def run_refresh():
            if refreshing.is_set():
                return True
            refreshing.set()
            release.wait(2)
            return False

        refresh = Mock(side_effect=run_refresh)
        worker = PersonSuggestionWorker(lambda: True, refresh, published.set, interval_seconds=60)
        self.addCleanup(worker.stop)
        self.addCleanup(release.set)
        worker.start()
        self.assertTrue(refreshing.wait(2))
        worker.start()
        for _ in range(5):
            worker.wake()
        release.set()

        self.assertTrue(published.wait(2))
        worker.stop()
        self.assertEqual(refresh.call_count, 2)

    def test_poll_retries_failed_refresh_and_notification(self):
        published = threading.Event()
        attempts = 0

        def publish():
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("temporary notification failure")
            published.set()

        refresh_results = iter([RuntimeError("temporary refresh failure"), True])

        def refresh():
            result = next(refresh_results, False)
            if isinstance(result, Exception):
                raise result
            return result

        worker = PersonSuggestionWorker(lambda: True, refresh, publish, interval_seconds=0.01)
        self.addCleanup(worker.stop)
        with self.assertLogs("face_manager.person_suggestion_worker", level="ERROR") as logs:
            worker.start()
            self.assertTrue(published.wait(2))
            worker.stop()
        self.assertEqual(len(logs.records), 2)
        self.assertEqual(attempts, 2)

    def test_stop_and_restart_check_for_persisted_work(self):
        checked = threading.Event()

        def refresh():
            checked.set()
            return False

        publish = Mock()
        worker = PersonSuggestionWorker(lambda: True, refresh, publish, interval_seconds=60)
        self.addCleanup(worker.stop)
        self.assertFalse(worker.stop())
        worker.start()
        self.assertTrue(checked.wait(2))
        self.assertTrue(worker.stop())
        self.assertFalse(worker.stop())
        checked.clear()

        worker.wake()
        self.assertFalse(checked.is_set())
        worker.start()
        self.assertTrue(checked.wait(2))
        worker.stop()
        publish.assert_not_called()

    def test_prepare_runs_once_per_start_before_and_outside_the_work_slot(self):
        events = []
        refreshed = threading.Event()

        @contextmanager
        def work_slot():
            events.append("slot")
            yield True

        def prepare(may_continue):
            events.append(("prepare", may_continue()))

        def refresh():
            events.append("refresh")
            refreshed.set()
            return False

        worker = PersonSuggestionWorker(
            lambda: True, refresh, Mock(), interval_seconds=60, work_slot=work_slot, prepare=prepare
        )
        self.addCleanup(worker.stop)
        worker.start()
        self.assertTrue(refreshed.wait(2))
        refreshed.clear()
        worker.wake()
        self.assertTrue(refreshed.wait(2))
        self.assertTrue(worker.stop())
        self.assertEqual(events, [("prepare", True), "slot", "refresh", "slot", "refresh"])

    def test_failed_or_stopped_prepare_still_lets_the_worker_run_and_stop(self):
        refreshed = threading.Event()
        worker = PersonSuggestionWorker(
            lambda: True,
            lambda: refreshed.set() or False,
            Mock(),
            interval_seconds=60,
            prepare=Mock(side_effect=RuntimeError("busy")),
        )
        self.addCleanup(worker.stop)
        with self.assertLogs("face_manager.person_suggestion_worker", level="ERROR"):
            worker.start()
            self.assertTrue(refreshed.wait(2))
        self.assertTrue(worker.stop())

        stopped = []
        started = threading.Event()
        release = threading.Event()

        def slow_prepare(may_continue):
            started.set()
            release.wait(2)
            stopped.append(may_continue())

        worker = PersonSuggestionWorker(
            lambda: True, Mock(return_value=False), Mock(), interval_seconds=60, prepare=slow_prepare
        )
        worker.start()
        self.assertTrue(started.wait(2))
        worker.request_stop()
        release.set()
        self.assertTrue(worker.stop())
        self.assertEqual(stopped, [False])

    def test_turned_away_by_the_work_slot_it_retries_soon_instead_of_after_the_interval(self):
        turns = iter([False, False, True])
        refreshed = threading.Event()

        @contextmanager
        def work_slot():
            yield next(turns, True)

        worker = PersonSuggestionWorker(
            lambda: True,
            lambda: refreshed.set() or False,
            Mock(),
            interval_seconds=60,
            work_slot=work_slot,
            retry_seconds=0.01,
        )
        self.addCleanup(worker.stop)
        worker.start()
        self.assertTrue(refreshed.wait(2))
        self.assertTrue(worker.stop())

        checks = []
        idle = PersonSuggestionWorker(
            lambda: checks.append(1) or False, Mock(), Mock(), interval_seconds=60, retry_seconds=0.01
        )
        self.addCleanup(idle.stop)
        idle.start()
        threading.Event().wait(0.2)  # Not ready: it waits the whole interval.
        self.assertTrue(idle.stop())
        self.assertEqual(len(checks), 1)

    def test_read_patience_is_zero_until_face_scores_are_published(self):
        with patch.object(person_face_scoring, "person_face_scores_published", return_value=False):
            self.assertEqual(person_suggestions.suggestion_read_patience(10.0), 0.0)
        with patch.object(person_face_scoring, "person_face_scores_published", return_value=True):
            self.assertEqual(person_suggestions.suggestion_read_patience(10.0), 10.0)

    def test_next_check_wakes_a_waiting_worker_when_changes_settle(self):
        ready = threading.Event()
        refreshed = threading.Event()
        checks = []

        def is_ready():
            checks.append(1)
            return ready.is_set()

        def next_check():
            ready.set()  # Ready once the reported delay has passed.
            return 0.05

        worker = PersonSuggestionWorker(
            is_ready, lambda: refreshed.set() or False, Mock(), interval_seconds=60, next_check=next_check
        )
        self.addCleanup(worker.stop)
        worker.start()
        self.assertTrue(refreshed.wait(2))  # Without a wake, long before the interval.
        self.assertTrue(worker.stop())

        # Nothing to wait for (0) or unknown (None): the whole interval, never a busy loop.
        for value in (0.0, None):
            checks.clear()
            idle = PersonSuggestionWorker(
                lambda: checks.append(1) or False,
                Mock(),
                Mock(),
                interval_seconds=60,
                next_check=lambda value=value: value,
            )
            idle.start()
            threading.Event().wait(0.2)
            self.assertTrue(idle.stop())
            self.assertEqual(len(checks), 1)

    def test_an_incremental_face_pass_comes_first_after_a_short_read_patience(self):
        from backend.services import person_suggestion_worker as worker_module

        published = patch.object(person_face_scoring, "person_face_scores_published", return_value=True)
        for incremental, first, patience, recheck in ((True, True, 2.0, 1.0), (False, False, 10.0, None)):
            with published, patch.object(person_face_scoring, "next_pass_is_incremental", return_value=incremental):
                self.assertEqual(worker_module.face_scores_first(), first)
                self.assertEqual(worker_module.suggestion_read_patience_for_next_pass(10.0), patience)
                self.assertEqual(worker_module.next_suggestion_check(lambda: 0.0), recheck)
                self.assertAlmostEqual(worker_module.next_suggestion_check(lambda: 3.0), 3.05)
        # Before the first publication the face pass comes first and reads do not hold it off.
        with patch.object(person_face_scoring, "person_face_scores_published", return_value=False):
            self.assertTrue(worker_module.face_scores_first())
            self.assertEqual(worker_module.suggestion_read_patience_for_next_pass(10.0), 0.0)


class PersonBatchWakeTest(unittest.TestCase):
    def _get(self, reviewable):
        wake = Mock()
        app = FastAPI()
        app.include_router(
            person_batch.create_person_batch_router(
                safe_cluster_mutation=lambda *args, **_kwargs: args[0] if args and callable(args[0]) else (lambda f: f),
                handle_sqlite_write_contention=nullcontext,
                shared_library_preview=Mock(),
                notify_clusters_changed=Mock(),
                mark_cluster_assignments_dirty=Mock(),
                reset_import_resources=Mock(),
                wake_person_suggestions=wake,
            )
        )
        result = {
            "library_id": "epoch",
            "generation": None,
            "pending": True,
            "reviewable": reviewable,
            "total": 0,
            "offset": 0,
            "limit": 10,
            "items": [],
        }
        with patch.object(person_batch, "get_person_batch_suggestions", return_value=result):
            reply = TestClient(app).get("/api/person-batch-suggestions")
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.headers["x-person-batch-suggestions-reviewable"], "1" if reviewable else "0")
        return wake

    def test_listing_wakes_the_worker_only_while_nothing_is_reviewable(self):
        self._get(reviewable=False).assert_called_once_with()
        self._get(reviewable=True).assert_not_called()
