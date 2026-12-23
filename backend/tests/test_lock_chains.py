"""One slow lock holder must not stall unrelated requests or background work."""

import logging
import tempfile
import threading
import unittest
from contextlib import closing, contextmanager, nullcontext
from pathlib import Path
from time import monotonic
from unittest.mock import patch

import numpy as np
from fastapi.testclient import TestClient

from backend import app
from backend.tests.router_endpoints import api_assignment_review
from backend.api import library
from backend.db import schema
from backend.services import face_calibration as calibration
from backend.services import person_face_scoring as scoring
from backend.services import library_epoch, person_suggestions, storage
from backend.services.assignment_review_metadata import set_trusted_person
from backend.services.autocluster_queue import AutoClusterQueue
from backend.services.cache import app_cache
from backend.services.idle_recluster import IdleReclusterScheduler

_epoch_lock = library_epoch._epoch_lock


@contextmanager
def held_in_thread(lock):
    """Hold ``lock`` in a helper thread, like a slow background holder would."""
    held, release = threading.Event(), threading.Event()

    def hold():
        with lock:
            held.set()
            release.wait(10)

    holder = threading.Thread(target=hold, daemon=True)
    holder.start()
    assert held.wait(5)
    try:
        yield
    finally:
        release.set()
        holder.join(10)


def run_in_thread(function):
    """Start ``function`` in a thread; the test joins it with its own time budget."""
    result = {}

    def target():
        try:
            result["value"] = function()
        except BaseException as error:  # pragma: no cover - surfaced through the result
            result["error"] = error

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    return thread, result


def _vector(axis, rng, noise=0.02):
    vector = np.zeros(512, dtype=np.float32)
    vector[axis] = 1.0
    vector += noise * rng.standard_normal(512).astype(np.float32)
    return vector / np.linalg.norm(vector)


class LibraryTestCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        database = patch.object(schema, "DB_PATH", str(Path(folder.name) / "library.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        app_cache.clear()
        self.addCleanup(app_cache.clear)
        schema.init_db(scan_sources=False)

    def sql(self, statement, parameters=()):
        with closing(schema.get_conn()) as conn, conn:
            return [tuple(row) for row in conn.execute(statement, parameters)]


class InteractiveRequestLockTest(LibraryTestCase):
    def setUp(self):
        super().setUp()
        for name in ("reset_import_resources", "mark_cluster_assignments_dirty", "notify_clusters_changed"):
            patcher = patch.object(app, name)
            patcher.start()
            self.addCleanup(patcher.stop)
        history = patch.object(app.shared_library_preview, "local_face_history_allowed", return_value=nullcontext(True))
        history.start()
        self.addCleanup(history.stop)
        self.sql("INSERT INTO person(id, name) VALUES (1, 'Andrea')")
        self.sql("INSERT INTO cluster(id, label, person_id) VALUES (1, 'Andrea', 1)")
        for face_id in (1, 2):
            self.sql(
                "INSERT INTO image(id, path, directory, filename) VALUES (?, ?, '', ?)",
                (face_id, f"{face_id}.jpg", f"{face_id}.jpg"),
            )
            self.sql(
                "INSERT INTO face(id, image_id, cluster_id, bbox_x, bbox_y, bbox_w, bbox_h)"
                " VALUES (?, ?, 1, 10, 10, 80, 80)",
                (face_id, face_id),
            )
        self.client = TestClient(app.app)
        self.addCleanup(self.client.close)

    def reviewed_face(self, face_id):
        face = api_assignment_review(face_id=face_id)["face"]
        keys = ("cluster_id", "review_status", "person_name", "assignment_origin", "is_trusted")
        return {"id": face["face_id"], **{key: face[key] for key in keys}}

    def move_body(self):
        return {
            "action": "move_to_unnamed",
            "review_source_person_id": 1,
            "face_ids": [2],
            "expected_library_id": app.get_library_epoch(),
            "expected_faces": [self.reviewed_face(2)],
        }

    def assigned_people(self):
        return self.sql("SELECT f.id, c.person_id FROM face f LEFT JOIN cluster c ON c.id = f.cluster_id ORDER BY f.id")

    def test_face_batch_does_not_wait_for_a_held_suggestion_epoch(self):
        body = self.move_body()
        with held_in_thread(_epoch_lock):
            started = monotonic()
            thread, result = run_in_thread(lambda: self.client.post("/api/faces/batch", json=body))
            thread.join(0.5)
            self.assertFalse(thread.is_alive(), "faces/batch waited for the suggestion epoch lock")
            self.assertLess(monotonic() - started, 0.5)
        thread.join(10)
        response = result["value"]
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.assigned_people(), [(1, 1), (2, None)])

    def test_undo_reports_a_busy_library_instead_of_waiting(self):
        moved = self.client.post("/api/faces/batch", json=self.move_body())
        self.assertEqual(moved.status_code, 200, moved.text)
        history = self.client.get("/api/faces/action-history").json()
        replay = {
            "library_id": history["library_id"],
            "revision": history["revision"],
            "action_id": history["undo"]["id"],
        }
        for lock in (library.write_lock, _epoch_lock):
            with self.subTest(lock=lock), held_in_thread(lock):
                started = monotonic()
                thread, result = run_in_thread(lambda: self.client.post("/api/faces/action-history/undo", json=replay))
                thread.join(0.5)
                self.assertFalse(thread.is_alive(), "undo waited for a held library lock")
                self.assertLess(monotonic() - started, 0.5)
                response = result["value"]
                self.assertEqual(response.status_code, 503, response.text)
                self.assertEqual(response.headers["Retry-After"], "2")
            thread.join(10)
            self.assertEqual(self.assigned_people(), [(1, 1), (2, None)])
        undone = self.client.post("/api/faces/action-history/undo", json=replay)
        self.assertEqual(undone.status_code, 200, undone.text)
        self.assertEqual(self.assigned_people(), [(1, 1), (2, 1)])

    def test_face_image_does_not_wait_for_the_library_writer(self):
        with (
            patch.object(app, "api_image_detail", return_value={"faces": [{"id": 2}]}),
            held_in_thread(library.write_lock),
        ):
            thread, result = run_in_thread(lambda: self.client.get("/api/faces/2/image"))
            thread.join(0.5)
            self.assertFalse(thread.is_alive(), "face image waited for the library writer")
        thread.join(10)
        self.assertEqual(result["value"].status_code, 200, result["value"].text)


class ClusterEventLockTest(LibraryTestCase):
    def test_cluster_event_under_held_epoch_does_not_stall_other_requests(self):
        with closing(TestClient(app.app)) as client:
            with held_in_thread(_epoch_lock):
                notifier, _ = run_in_thread(lambda: app.notify_clusters_changed("lock_chain_test"))
                notifier.join(0.2)
                started = monotonic()
                reader, result = run_in_thread(lambda: client.get("/api/lock-chain-probe"))
                reader.join(1.0)
                self.assertFalse(reader.is_alive(), "a GET waited for the library state lock")
                self.assertLess(monotonic() - started, 1.0)
                self.assertLess(result["value"].status_code, 500)
            notifier.join(10)
            reader.join(10)


class PersonSuggestionReadLockTest(LibraryTestCase):
    def test_person_suggestions_do_not_wait_for_the_library_writer(self):
        embedding = np.zeros(512, dtype=np.float32)
        embedding[0] = 1
        self.sql("INSERT INTO person(id, name) VALUES (1, 'Anna')")
        self.sql("INSERT INTO cluster(id, person_id) VALUES (1, 1), (2, NULL)")
        for face_id, cluster_id in enumerate((1, 1, 2, 2, 2), start=1):
            self.sql(
                "INSERT INTO image(id, path, directory, filename) VALUES (?, ?, '/p', ?)",
                (face_id, f"/p/{face_id}.jpg", f"{face_id}.jpg"),
            )
            self.sql(
                "INSERT INTO face(id, image_id, cluster_id, embedding) VALUES (?, ?, ?, ?)",
                (face_id, face_id, cluster_id, embedding.tobytes()),
            )
        storage.set_trusted_assignment_examples([2], 1, record_history=False)
        self.assertTrue(person_suggestions.refresh_pending_person_suggestions())
        headers = (
            "X-Person-Suggestions-Pending",
            "X-Person-Suggestions-Reviewable",
            "X-Assignment-Library-Id",
            "Cache-Control",
        )
        with closing(TestClient(app.app)) as client:
            unlocked = client.get("/api/person-suggestions")
            self.assertEqual(unlocked.status_code, 200, unlocked.text)
            self.assertEqual(len(unlocked.json()), 1)
            with held_in_thread(library.write_lock):
                started = monotonic()
                reader, result = run_in_thread(lambda: client.get("/api/person-suggestions"))
                reader.join(1.0)
                self.assertFalse(reader.is_alive(), "person suggestions waited for the library writer")
                self.assertLess(monotonic() - started, 1.0)
            reader.join(10)
        response = result["value"]
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), unlocked.json())
        self.assertEqual(
            {name: response.headers[name] for name in headers},
            {
                "X-Person-Suggestions-Pending": "0",
                "X-Person-Suggestions-Reviewable": "1",
                "X-Assignment-Library-Id": app.get_library_epoch(),
                "Cache-Control": "no-store",
            },
        )


class BackgroundReadinessOutsideLocksTest(LibraryTestCase):
    def ready(self, calls):
        def can_publish():
            calls.append(_epoch_lock.locked())
            return True

        return can_publish

    def test_suggestion_publisher_checks_readiness_before_the_epoch_lock(self):
        rng = np.random.default_rng(3)
        self.sql("INSERT INTO person(id, name) VALUES (1, 'Anna')")
        self.sql("INSERT INTO cluster(id, person_id) VALUES (1, 1), (2, NULL)")
        for number in range(5):
            self.sql(
                "INSERT INTO image(id, path, directory, filename) VALUES (?, ?, '/p', ?)",
                (number + 1, f"/p/{number}.jpg", f"{number}.jpg"),
            )
            self.sql(
                "INSERT INTO face(image_id, cluster_id, embedding) VALUES (?, ?, ?)",
                (number + 1, 1 if number < 2 else 2, _vector(0, rng, 0.001).tobytes()),
            )
        calls = []
        self.assertTrue(person_suggestions.refresh_pending_person_suggestions(self.ready(calls)))
        self.assertTrue(calls)
        self.assertNotIn(True, calls, "can_publish ran while the suggestion epoch lock was held")

    def test_face_scoring_checks_readiness_before_the_epoch_lock(self):
        scoring.reset_person_face_scores()
        self.addCleanup(scoring.reset_person_face_scores)
        rng = np.random.default_rng(7)
        self.sql("INSERT INTO person(id, name) VALUES (1, 'Anna'), (2, 'Ben')")
        self.sql("INSERT INTO cluster(id, person_id) VALUES (1, 1), (2, 2), (3, NULL)")
        for number, (cluster, axis) in enumerate([(1, 0)] * 12 + [(2, 1)] * 12 + [(3, 0)] * 2, start=1):
            self.sql(
                "INSERT INTO image(id, path, directory, filename) VALUES (?, ?, '/p', ?)",
                (number, f"/p/{number}.jpg", f"{number}.jpg"),
            )
            self.sql(
                "INSERT INTO face(image_id, cluster_id, embedding, bbox_x, bbox_y, bbox_w, bbox_h)"
                " VALUES (?, ?, ?, 10, 10, 50, 50)",
                (number, cluster, _vector(axis, rng).tobytes()),
            )
        calls = []
        self.assertTrue(scoring.refresh_person_face_scores(self.ready(calls)))
        self.assertTrue(calls)
        self.assertNotIn(True, calls, "can_publish ran while the suggestion epoch lock was held")

    def test_face_calibration_checks_readiness_before_the_epoch_lock(self):
        self.sql("UPDATE face_calibration_state SET last_evaluated_at = 1")
        with closing(schema.get_conn()) as conn, conn:
            person = conn.execute("INSERT INTO person(name) VALUES ('Person 1')").lastrowid
            cluster = conn.execute("INSERT INTO cluster(person_id) VALUES (?)", (person,)).lastrowid
            image = conn.execute(
                "INSERT INTO image(path, directory, filename) VALUES ('/e/a.jpg', '/e', 'a.jpg')"
            ).lastrowid
            embedding = np.zeros(512, dtype=np.float32)
            embedding[0] = 1.0
            face = conn.execute(
                "INSERT INTO face(image_id, cluster_id, embedding, bbox_x, bbox_y, bbox_w, bbox_h)"
                " VALUES (?, ?, ?, 0, 0, 40, 40)",
                (image, cluster, embedding.tobytes()),
            ).lastrowid
            set_trusted_person(conn, [face], person, True)
        calls = []
        with patch.object(calibration, "_MIN_CHANGED_CAPTURES", 1):
            self.assertTrue(
                calibration.refresh_face_calibration(self.ready(calls), now=calibration._INTERVAL_SECONDS + 1)
            )
        self.assertTrue(calls)
        self.assertNotIn(True, calls, "can_continue ran while the suggestion epoch lock was held")


class SchedulerLockTest(unittest.TestCase):
    def test_idle_check_runs_outside_the_scheduler_lock(self):
        observed = []
        scheduler = IdleReclusterScheduler(
            lambda: observed.append(scheduler._lock.locked()) or True,
            lambda reason: {"reason": reason},
            debounce_seconds=60,
        )
        self.addCleanup(scheduler.stop)
        scheduler.mark_dirty("test")
        self.assertTrue(scheduler.check_now())
        self.assertEqual(observed, [False])

    def test_face_count_runs_outside_the_clustering_queue_lock(self):
        observed = []
        queue = AutoClusterQueue(
            count_callable=lambda: observed.append(queue._lock.locked()) or 3,
            repair_callable=lambda **_: 0,
            ready_gate=lambda: False,
        )
        self.assertEqual(queue.start("test")["status"], "queued")
        self.assertEqual(queue.start("again")["status"], "queued")
        self.assertEqual(observed, [False, False])


class PendingGeometryLockTest(unittest.TestCase):
    def test_geometry_is_stored_outside_the_state_lock_and_not_during_a_library_change(self):
        from backend.services.image_geometry_pending import PendingImageGeometry

        observed = []
        pending = PendingImageGeometry(library, lambda *args: observed.append((args, library.state_lock.locked())))
        self.addCleanup(pending.close)
        pending.remember(1, "hash", (1, 10, 10), library.generation)
        self.assertEqual(observed, [((1, "hash", (1, 10, 10)), False)])
        with patch.object(library, "restoring", True):
            pending.remember(2, "hash", (1, 10, 10), library.generation)
        self.assertEqual(len(observed), 1)


class LockWaitDiagnosticsTest(unittest.TestCase):
    def test_long_waits_name_the_waiting_and_the_holding_thread(self):
        from backend.services.lock_monitor import MonitoredLock

        lock = MonitoredLock("test.lock", warn_after=0.05)
        held, release = threading.Event(), threading.Event()

        def hold():
            with lock:
                held.set()
                release.wait(5)

        holder = threading.Thread(target=hold, name="slow-holder", daemon=True)
        holder.start()
        held.wait(5)
        threading.Timer(0.2, release.set).start()
        with self.assertLogs("face_manager.lock_monitor", logging.WARNING) as logs:
            self.assertTrue(lock.acquire(timeout=2))
        lock.release()
        holder.join(5)
        text = "\n".join(logs.output)
        self.assertIn("test.lock", text)
        self.assertIn("slow-holder", text)
        self.assertIn(threading.current_thread().name, text)
        self.assertFalse(lock.locked())

    def test_reentrant_lock_tracks_its_owner_until_the_last_release(self):
        from backend.services.lock_monitor import MonitoredLock

        lock = MonitoredLock("test.rlock", threading.RLock())
        with lock, lock:
            self.assertTrue(lock._is_owned())
        self.assertFalse(lock._is_owned())
        condition = threading.Condition(MonitoredLock("test.condition"))
        with condition:
            self.assertFalse(condition.wait(0.01))

    def test_one_slow_request_dumps_all_thread_stacks_once(self):
        from backend.services.lock_monitor import SlowRequestWatchdog

        watchdog = SlowRequestWatchdog(threshold_seconds=0.05, interval_seconds=0.01, min_dump_interval_seconds=60)
        self.addCleanup(watchdog.stop)
        with self.assertLogs("face_manager.lock_monitor", logging.WARNING) as logs:
            first = watchdog.begin("GET", "/api/slow")
            second = watchdog.begin("POST", "/api/slower")
            deadline = monotonic() + 2
            while monotonic() < deadline and not any("stack" in line for line in logs.output):
                threading.Event().wait(0.02)
            threading.Event().wait(0.1)
            watchdog.end(first)
            watchdog.end(second)
        dumps = [line for line in logs.output if "stack" in line]
        self.assertEqual(len(dumps), 1, logs.output)
        self.assertIn("/api/slow", dumps[0])
        self.assertIn("MainThread", dumps[0])


if __name__ == "__main__":
    unittest.main()
