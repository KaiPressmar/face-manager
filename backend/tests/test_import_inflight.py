"""A photo whose analysis ends the app is traced, skipped and checkable again."""

import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from backend.db import schema
from backend.db.migrations import SCHEMA_VERSION, read_schema_version
from backend.services import import_inflight
from backend.services.import_inflight import ANALYSIS_INTERRUPTED, crash_key
from backend.services.import_queue import ImportJob, ImportJobRepository, ImportQueue
from backend.services.pipeline import ImportCancelled, ImportFailed, ImportProcessor
from backend.services.task_control import ImportPaused


class ImportInflightTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.photos = self.root / "photos"
        self.photos.mkdir()
        self.photo = self.photos / "photo.png"
        Image.new("RGB", (32, 32), "red").save(self.photo)
        for target, value in ((schema, {"DB_PATH": str(self.root / "database.sqlite")}),):
            override = patch.multiple(target, **value)
            override.start()
            self.addCleanup(override.stop)
        worker_count = patch("backend.services.pipeline.get_import_worker_count", return_value=1)
        worker_count.start()
        self.addCleanup(worker_count.stop)
        schema.init_db(scan_sources=False)
        self.model = Mock(compute_mode="cpu")
        self.model.detect_and_embed.return_value = []
        self.resources = Mock()
        self.resources.get_model.return_value = self.model
        self.resources.get_clusterer.return_value = Mock()

    def rows(self, sql: str, *args) -> list[tuple]:
        with closing(schema.get_conn()) as conn:
            return [tuple(row) for row in conn.execute(sql, args)]

    def leave_marker(self, path: Path, job_id: str = "job") -> None:
        with closing(schema.get_conn()) as conn, conn:
            conn.execute(
                "INSERT INTO import_inflight(path, job_id, started_at) VALUES (?, ?, '2026-12-09T00:00:00+00:00')",
                (crash_key(path), job_id),
            )

    def run_import(self, updates: list, **options):
        ImportProcessor(self.resources).process(
            str(self.photos),
            updates.append,
            options.pop("cancel_event", threading.Event()),
            import_job_id="job-1",
            **options,
        )

    def test_leftover_marker_counts_one_crash_at_startup(self):
        repository = ImportJobRepository(schema.get_conn)
        self.leave_marker(self.photo, "job-a")
        self.leave_marker(self.photo, "job-b")
        with self.assertLogs("face_manager.import_inflight", "WARNING"):
            repository.load()
        self.assertEqual(self.rows("SELECT path, crash_count FROM import_crash"), [(crash_key(self.photo), 1)])
        self.assertEqual(self.rows("SELECT * FROM import_inflight"), [])

        self.leave_marker(self.photo)
        with self.assertLogs("face_manager.import_inflight", "WARNING"):
            repository.load()
        self.assertEqual(self.rows("SELECT crash_count FROM import_crash"), [(2,)])

    def test_restored_library_markers_are_not_crashes(self):
        self.leave_marker(self.photo)
        ImportJobRepository(schema.get_conn).load(pause_pending=True)
        self.assertEqual(self.rows("SELECT * FROM import_inflight"), [])
        self.assertEqual(self.rows("SELECT * FROM import_crash"), [])

    def test_second_crash_skips_the_photo_and_reports_it(self):
        other = self.photos / "other.png"
        Image.new("RGB", (32, 32), "blue").save(other)
        for _ in range(2):
            self.leave_marker(self.photo)
            with self.assertLogs("face_manager.import_inflight", "WARNING"):
                ImportJobRepository(schema.get_conn).load()
        updates = []

        with self.assertLogs("face_manager.pipeline", "WARNING"):
            self.run_import(updates)

        issues = [update["issue"] for update in updates if "issue" in update]
        self.assertEqual(issues, [{"path": str(self.photo), "kind": ANALYSIS_INTERRUPTED}])
        self.assertEqual(max(update.get("unreadable_images", 0) for update in updates), 1)
        self.assertEqual(self.model.detect_and_embed.call_count, 1)
        self.assertEqual(self.rows("SELECT path FROM image"), [(str(other),)])
        self.assertEqual(self.rows("SELECT * FROM import_inflight"), [])

    def test_single_crash_retries_and_success_forgets_it(self):
        self.leave_marker(self.photo)
        with self.assertLogs("face_manager.import_inflight", "WARNING"):
            ImportJobRepository(schema.get_conn).load()

        self.run_import([])

        self.model.detect_and_embed.assert_called_once()
        self.assertEqual(self.rows("SELECT * FROM import_crash"), [])

    def test_explicit_recheck_resets_the_crash_count(self):
        with closing(schema.get_conn()) as conn, conn:
            conn.execute(
                "INSERT INTO import_crash VALUES (?, 2, '2026-12-09T00:00:00+00:00')", (crash_key(self.photo),)
            )
        queue = ImportQueue(Mock(), repository=ImportJobRepository(schema.get_conn), auto_start=False)
        issue = {"path": str(self.photo), "kind": ANALYSIS_INTERRUPTED}
        job = ImportJob(
            id="done",
            folder_path=str(self.photos),
            status="completed",
            issues=[issue],
            issue_counts={ANALYSIS_INTERRUPTED: 1},
        )
        queue._jobs[job.id] = job

        retried = queue.retry_issues(job.id)

        self.assertEqual(self.rows("SELECT * FROM import_crash"), [])
        self.assertEqual(queue._jobs[retried["id"]].retry_paths, [issue])
        self.run_import([], retry_paths=[issue])
        self.model.detect_and_embed.assert_called_once()

    def test_normal_import_marks_only_during_analysis(self):
        seen = []

        def infer(_pixels):
            seen.extend(self.rows("SELECT path, job_id FROM import_inflight"))
            return []

        self.model.detect_and_embed.side_effect = infer
        self.run_import([])

        self.assertEqual(seen, [(crash_key(self.photo), "job-1")])
        self.assertEqual(self.rows("SELECT * FROM import_inflight"), [])
        self.assertEqual(self.rows("SELECT * FROM import_crash"), [])

    def test_pause_cancel_and_ordinary_failure_leave_no_marker(self):
        for error, raised in (
            (ImportPaused(), ImportPaused),
            (ImportCancelled(), ImportCancelled),
            (RuntimeError("inference failed"), ImportFailed),
        ):
            with self.subTest(error=type(error).__name__):
                self.model.detect_and_embed.reset_mock()
                self.model.detect_and_embed.side_effect = error
                with self.assertRaises(raised), self.assertNoLogs("face_manager.import_inflight", "WARNING"):
                    with patch("backend.services.pipeline.logger"):
                        self.run_import([])
                self.model.detect_and_embed.assert_called_once()
                self.assertEqual(self.rows("SELECT * FROM image"), [])
                self.assertEqual(self.rows("SELECT * FROM import_inflight"), [])
                self.assertEqual(self.rows("SELECT * FROM import_crash"), [])

    def test_cancel_before_marking_writes_no_marker(self):
        cancel = threading.Event()
        processor = ImportProcessor(self.resources)
        original = processor._attach_processed_content

        def cancel_then_attach(*args, **kwargs):
            result = original(*args, **kwargs)
            cancel.set()
            return result

        with patch.object(processor, "_attach_processed_content", side_effect=cancel_then_attach):
            with self.assertRaises(ImportCancelled):
                processor.process(str(self.photos), lambda _: None, cancel, import_job_id="job-1")
        self.model.detect_and_embed.assert_not_called()
        self.assertEqual(self.rows("SELECT * FROM import_inflight"), [])

    def test_parallel_workers_clear_only_their_own_markers(self):
        with (
            closing(import_inflight.open_marker_connection(schema.get_conn)) as first,
            closing(import_inflight.open_marker_connection(schema.get_conn)) as second,
        ):
            mine = import_inflight.mark(first, str(self.photo), "job-a")
            theirs = import_inflight.mark(second, str(self.photo), "job-b")
            self.assertTrue(import_inflight.clear(first, mine))
        self.assertEqual(self.rows("SELECT id, job_id FROM import_inflight"), [(theirs.id, "job-b")])

    def test_shutdown_after_deadline_clears_markers_of_unfinished_analysis(self):
        queue = ImportQueue(Mock(), repository=ImportJobRepository(schema.get_conn), auto_start=False)
        self.leave_marker(self.photo)
        with patch.object(queue, "_drain", return_value=False):
            self.assertFalse(queue.stop(timeout=0))
        self.assertEqual(self.rows("SELECT * FROM import_inflight"), [])
        self.assertEqual(self.rows("SELECT * FROM import_crash"), [])


class CrashTrackingMigrationTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.db_path = Path(temporary.name) / "database.sqlite"
        override = patch.object(schema, "DB_PATH", str(self.db_path))
        override.start()
        self.addCleanup(override.stop)

    def tables(self) -> set[str]:
        with closing(sqlite3.connect(self.db_path)) as conn:
            return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}

    def test_new_library_gets_crash_tracking(self):
        schema.init_db(scan_sources=False)
        self.assertLessEqual({"import_inflight", "import_crash"}, self.tables())
        with closing(sqlite3.connect(self.db_path)) as conn:
            self.assertEqual(read_schema_version(conn), SCHEMA_VERSION)
        self.assertGreaterEqual(SCHEMA_VERSION, 3)

    def test_library_at_version_two_gains_crash_tracking(self):
        schema.init_db(scan_sources=False)
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("DROP TABLE import_inflight")
            conn.execute("DROP TABLE import_crash")
            conn.execute("PRAGMA user_version = 2")

        schema.init_db(scan_sources=False)

        self.assertLessEqual({"import_inflight", "import_crash"}, self.tables())
        with closing(sqlite3.connect(self.db_path)) as conn:
            self.assertEqual(read_schema_version(conn), SCHEMA_VERSION)
        self.assertEqual(len(list((self.db_path.parent / "pre-migration-backups").glob("database-v2-to-*"))), 1)


if __name__ == "__main__":
    unittest.main()
