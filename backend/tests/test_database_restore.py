"""Database restore retains a consistent copy of the previous library."""

from contextlib import ExitStack, closing
import asyncio
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import ANY, patch

from fastapi import HTTPException, Response
from fastapi.testclient import TestClient
from PIL import Image

from backend import app
from backend.api import library
from backend.db import schema
from backend.services import library_recovery, library_restore
from backend.services import preview_cache_budget as budget
from backend.services.import_queue import ImportJob, ImportJobRepository, ImportQueue
from backend.tests.router_endpoints import image_rename_endpoints


def make_database(path: Path, marker: str) -> None:
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript("""
            CREATE TABLE image (id INTEGER PRIMARY KEY, path TEXT, directory TEXT, filename TEXT);
            CREATE TABLE face (id INTEGER PRIMARY KEY, image_id INTEGER, cluster_id INTEGER,
                bbox_x INTEGER, bbox_y INTEGER, bbox_w INTEGER, bbox_h INTEGER);
            CREATE TABLE cluster (id INTEGER PRIMARY KEY, label TEXT, person_id INTEGER);
            CREATE TABLE person (id INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE photo_index_change_state (id INTEGER PRIMARY KEY CHECK (id = 1), epoch TEXT NOT NULL);
            INSERT INTO photo_index_change_state VALUES (1, 'fixture-journal-epoch');
        """)
        connection.execute("CREATE TABLE marker (value TEXT)")
        connection.execute("INSERT INTO marker VALUES (?)", (marker,))
        connection.commit()


def marker_at(path: Path) -> str:
    with closing(sqlite3.connect(path)) as connection:
        return connection.execute("SELECT value FROM marker").fetchone()[0]


def index_epoch_at(path: Path) -> str:
    with closing(sqlite3.connect(path)) as connection:
        return connection.execute("SELECT epoch FROM photo_index_change_state WHERE id = 1").fetchone()[0]


class DatabaseRestoreTest(unittest.TestCase):
    def test_database_export_downloads_snapshot_and_removes_temporary_file(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "library.sqlite"
            make_database(source, "exported")
            with (
                patch.object(app, "DB_PATH", str(source)),
                patch.object(app, "get_conn", side_effect=lambda: sqlite3.connect(source)),
                patch.object(tempfile, "tempdir", folder),
            ):
                response = TestClient(app.app).get("/api/database/export", headers={"Range": "invalid"})
                status = TestClient(app.app).get("/api/database/export-status")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["Content-Type"], "application/octet-stream")
            self.assertEqual(response.headers["Content-Length"], str(len(response.content)))
            self.assertEqual(
                response.headers["Content-Disposition"], 'attachment; filename="face-manager-database.sqlite"'
            )
            self.assertEqual(list(root.glob("face-manager-export-*.sqlite")), [])
            self.assertTrue(status.json()["generated_at"])
            downloaded = root / "downloaded.sqlite"
            downloaded.write_bytes(response.content)
            self.assertEqual(marker_at(downloaded), "exported")

    def test_database_export_removes_temporary_file_if_snapshot_fails(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(tempfile, "tempdir", folder),
            patch.object(app, "snapshot_database_backup", side_effect=sqlite3.OperationalError("backup failed")),
            patch.object(app, "record_library_export") as record,
            self.assertLogs("face_manager", level="ERROR"),
        ):
            with self.assertRaises(sqlite3.OperationalError):
                app.api_export_database()
            self.assertEqual(list(Path(folder).iterdir()), [])
            record.assert_not_called()

    def test_database_export_removes_temporary_file_after_interrupted_send(self):
        async def receive():
            return {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.body":
                raise asyncio.CancelledError

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "snapshot.sqlite"
            make_database(path, "interrupted")
            response = app._DatabaseExportResponse(path)
            scope = {"type": "http", "asgi": {"spec_version": "2.4"}}
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(response(scope, receive, send))
            self.assertFalse(path.exists())

    def test_waiting_actions_cannot_change_the_restored_library(self):
        class LibraryChangesBeforeLock:
            def acquire(self, *, timeout=None):
                library.generation += 1
                return True

            def release(self):
                pass

            def __enter__(self):
                self.acquire()

            def __exit__(self, *_):
                self.release()

        with (
            patch.object(library, "generation", 0),
            patch.object(library, "write_lock", LibraryChangesBeforeLock()),
            patch.object(app.auto_cluster_queue, "request_cancel"),
            patch.object(app, "delete_image") as delete_image,
            patch.object(app.import_queue, "clear_history") as clear_history,
            patch.object(app, "set_ui_theme") as set_ui_theme,
        ):
            with self.assertRaises(HTTPException) as deletion:
                app.remove_image(1)
            self.assertEqual(deletion.exception.status_code, 409)
            with self.assertRaises(HTTPException) as history:
                app.api_delete_import_history()
            self.assertEqual(history.exception.status_code, 409)
            with self.assertRaises(HTTPException) as settings:
                app.api_update_settings({"ui_theme": "light"})
            self.assertEqual(settings.exception.status_code, 409)
            delete_image.assert_not_called()
            clear_history.assert_not_called()
            set_ui_theme.assert_not_called()

    def test_stale_theme_save_does_not_overwrite_restored_library(self):
        with (
            patch.object(app, "get_library_epoch", return_value="new-library"),
            patch.object(app.auto_cluster_queue, "request_cancel"),
            patch.object(app, "set_ui_theme", return_value="dark") as set_ui_theme,
        ):
            with self.assertRaises(HTTPException) as stale:
                app.api_update_settings({"ui_theme": "light"}, expected_library_id="old-library")
            self.assertEqual(stale.exception.status_code, 409)
            set_ui_theme.assert_not_called()

            result = app.api_update_settings({"ui_theme": "dark"}, expected_library_id="new-library")
            self.assertEqual((result["ui_theme"], result["library_id"]), ("dark", "new-library"))
            set_ui_theme.assert_called_once_with("dark", conn=ANY)

    def test_database_restore_rotates_index_epoch_before_admitting_reads(self):
        with tempfile.TemporaryDirectory() as folder, ExitStack() as patches:
            current = Path(folder) / "database.sqlite"
            incoming = Path(folder) / "incoming.sqlite"
            make_database(current, "old")
            make_database(incoming, "new")
            before = index_epoch_at(current)
            self.assertEqual(index_epoch_at(incoming), before)
            self._isolate_restore(patches, current)
            patches.enter_context(patch.object(app, "init_db"))
            commit_restore = library_restore.commit_restore

            def commit_with_rotated_epoch(path):
                self.assertTrue(library.restoring)
                self.assertNotEqual(index_epoch_at(path), before)
                return commit_restore(path)

            commit = patches.enter_context(
                patch.object(library_restore, "commit_restore", side_effect=commit_with_rotated_epoch)
            )
            self.assertEqual(app.api_import_database(incoming.read_bytes()), {"status": "imported"})
            commit.assert_called_once_with(current)
            self.assertNotEqual(index_epoch_at(current), before)
            self.assertEqual(index_epoch_at(app._latest_restore_backup()), before)

    def test_database_restore_keeps_device_preview_policy(self):
        with tempfile.TemporaryDirectory() as folder, ExitStack() as patches:
            root = Path(folder)
            current = root / "database.sqlite"
            incoming = root / "incoming.sqlite"
            make_database(current, "old")
            make_database(incoming, "new")
            self._isolate_restore(patches, current)
            patches.enter_context(patch.object(app, "init_db"))
            patches.enter_context(patch.object(budget, "get_data_root", return_value=root))
            budget.set_preview_cache_limit_mib(None)

            self.assertEqual(app.api_import_database(incoming.read_bytes()), {"status": "imported"})

            self.assertEqual(marker_at(current), "new")
            backup = app._latest_restore_backup()
            self.assertIsNotNone(backup)
            self.assertEqual(marker_at(backup), "old")
            self.assertEqual(app.api_get_restore_backup(), {"available": True})
            budget._policies.pop(root / "thumbnails")
            self.assertEqual(budget.get_preview_cache_policy(), (None, False))

    def test_restore_reports_quarantined_rename_paths_without_scheduling_them(self):
        with tempfile.TemporaryDirectory() as folder, ExitStack() as patches:
            root = Path(folder)
            current, incoming = root / "database.sqlite", root / "incoming.sqlite"
            make_database(current, "old")
            make_database(incoming, "new")
            self._isolate_restore(patches, current)
            initialize = patches.enter_context(patch.object(app, "init_db"))
            quarantine = patches.enter_context(
                patch.object(
                    app,
                    "quarantine_restored_rename_intents",
                    side_effect=lambda: initialize.assert_called_once_with(recover=False, scan_sources=False),
                )
            )
            paths = [
                {
                    "source_path": "/mnt/c/Trip.jpg",
                    "target_path": "/mnt/c/Trip 2.jpg",
                    "staging_path": "/mnt/c/Stage.jpg",
                }
            ]
            interrupted = {"pending_count": 0, "pending": [], "quarantined_count": 1, "quarantined": paths}
            patches.enter_context(patch.object(app, "list_interrupted_image_renames", return_value=interrupted))
            schedule = patches.enter_context(patch.object(app.image_path_cleanup, "schedule"))
            reply = app.api_import_database(incoming.read_bytes())
            self.assertEqual(reply, {"status": "imported", "rename_quarantined_count": 1})
            quarantine.assert_called_once_with()
            schedule.assert_not_called()

            with (
                patch.object(app, "get_display_platform", return_value="windows"),
                patch("backend.api.image_renames.list_interrupted_image_renames", return_value=interrupted),
                patch("backend.api.image_renames.to_display_path", side_effect=lambda path: "converted:" + path),
            ):
                recovery = image_rename_endpoints()["api_list_interrupted_image_renames"](None)
            self.assertEqual(recovery["quarantined"][0]["source_path"], "converted:/mnt/c/Trip.jpg")

    def test_empty_restore_preview_returns_actionable_http_error_without_staging(self):
        client = TestClient(app.app)
        self.addCleanup(client.close)
        with patch.object(app, "_restore_work_file") as create_staging_file:
            response = client.post(
                "/api/database/restore-preview",
                content=b"",
                headers={"Content-Type": "application/octet-stream"},
            )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {"detail": "Die ausgewählte Sicherungsdatei ist leer."})
        create_staging_file.assert_not_called()

    def test_restore_preview_checks_schema_and_checksum_before_replacement(self):
        with tempfile.TemporaryDirectory() as folder, ExitStack() as patches:
            root = Path(folder)
            current = root / "database.sqlite"
            incoming = root / "incoming.sqlite"
            invalid = root / "invalid.sqlite"
            make_database(current, "old")
            make_database(incoming, "new")
            self._isolate_restore(patches, current)
            with closing(sqlite3.connect(invalid)) as connection:
                connection.execute("CREATE TABLE image (id INTEGER PRIMARY KEY)")
            with self.assertRaises(HTTPException) as bad_preview:
                app.api_preview_database_restore(invalid.read_bytes())
            self.assertEqual(bad_preview.exception.status_code, 400)
            preview = app.api_preview_database_restore(incoming.read_bytes())
            self.assertEqual(
                {key: preview[key] for key in ("photos", "people", "albums")}, {"photos": 0, "people": 0, "albums": 0}
            )
            make_database(root / "other.sqlite", "other")
            with self.assertRaises(HTTPException) as changed:
                app.api_import_database((root / "other.sqlite").read_bytes(), preview["checksum"])
            self.assertEqual(changed.exception.status_code, 409)
            self.assertEqual(marker_at(current), "old")
            self.assertEqual(app.api_get_restore_backup(), {"available": False})

    def test_backup_includes_uncheckpointed_wal_changes(self):
        with tempfile.TemporaryDirectory() as folder:
            source_path = Path(folder) / "source.sqlite"
            backup_path = Path(folder) / "backup.sqlite"
            with closing(sqlite3.connect(source_path)) as writer:
                writer.execute("PRAGMA journal_mode=WAL")
                writer.execute("CREATE TABLE marker (value TEXT)")
                writer.execute("INSERT INTO marker VALUES ('from-wal')")
                writer.commit()
                with patch.object(app, "get_conn", side_effect=lambda: sqlite3.connect(source_path)):
                    app.snapshot_database_backup(backup_path)
                self.assertEqual(marker_at(backup_path), "from-wal")
                self.assertFalse(backup_path.with_name("backup.sqlite-wal").exists())
                self.assertFalse(backup_path.with_name("backup.sqlite-shm").exists())

    def test_validation_does_not_create_sidecars_for_standalone_wal_snapshot(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "database.sqlite"
            make_database(path, "checkpointed")
            with closing(sqlite3.connect(path)) as connection:
                connection.execute("PRAGMA journal_mode=WAL")
            original = path.read_bytes()
            self.assertEqual(app.validate_database_file(path)["photos"], 0)
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(list(path.parent.iterdir()), [path])

    def _isolate_restore(self, patches, current):
        patches.enter_context(patch.object(app, "DB_PATH", str(current)))
        patches.enter_context(patch.object(library, "recovery_required", False))
        patches.enter_context(patch.object(app.shared_library_preview, "_restoring", False))
        patches.enter_context(patch.object(app, "get_conn", side_effect=lambda: sqlite3.connect(current)))
        patches.enter_context(patch.object(app, "quarantine_restored_rename_intents", return_value=0))
        patches.enter_context(
            patch.object(
                app,
                "list_interrupted_image_renames",
                return_value={
                    "pending_count": 0,
                    "pending": [],
                    "quarantined_count": 0,
                    "quarantined": [],
                },
            )
        )
        patches.enter_context(patch.object(app, "ensure_database_is_idle"))
        patches.enter_context(patch.object(app.auto_cluster_queue, "request_cancel", return_value=True))
        patches.enter_context(patch.object(app.auto_cluster_queue, "snapshot", return_value={"task": None}))
        patches.enter_context(patch.object(app.auto_cluster_queue, "notify_ready"))
        patches.enter_context(patch.object(app.image_path_cleanup, "stop", return_value=True))
        patches.enter_context(patch.object(app.image_path_cleanup, "resume"))
        patches.enter_context(patch.object(app.geo_backfill, "stop"))
        patches.enter_context(patch.object(app.geo_backfill, "start"))
        patches.enter_context(patch.object(app, "schedule_version_clustering_upgrade", return_value=True))
        patches.enter_context(patch.object(app, "reset_import_resources"))
        patches.enter_context(patch.object(app.app_cache, "clear"))
        patches.enter_context(patch.object(app.import_queue, "reload_from_library"))
        patches.enter_context(patch.object(app, "_import_was_busy", False))
        patches.enter_context(patch.object(app, "_last_import_progress", {}))

    def test_database_restore_replaces_import_history_and_pauses_restored_work(self):
        def connect(path):
            connection = sqlite3.connect(path)
            connection.row_factory = sqlite3.Row
            return connection

        with tempfile.TemporaryDirectory() as folder, ExitStack() as patches:
            current = Path(folder) / "database.sqlite"
            incoming = Path(folder) / "incoming.sqlite"
            make_database(current, "old")
            make_database(incoming, "new")
            old_repository = ImportJobRepository(lambda: connect(current))
            old_repository.insert(ImportJob(id="old", folder_path="/previous/photos", status="completed"))
            new_repository = ImportJobRepository(lambda: connect(incoming))
            new_repository.insert(ImportJob(id="new", folder_path="/restored/photos", status="running"))
            queue = ImportQueue(repository=old_repository, auto_start=False)
            self._isolate_restore(patches, current)
            patches.enter_context(patch.object(app, "import_queue", queue))
            patches.enter_context(patch.object(app, "init_db"))
            latest = {}
            patches.enter_context(patch.object(app.event_hub, "_latest", latest))

            self.assertEqual([job["id"] for job in queue.snapshot()["jobs"]], ["old"])
            app.api_import_database(incoming.read_bytes())
            snapshot = queue.snapshot()
            self.assertEqual([(job["id"], job["status"]) for job in snapshot["jobs"]], [("new", "paused")])
            self.assertEqual(snapshot["queued_count"], 0)
            self.assertEqual(latest["imports"]["jobs"][0]["id"], "new")

    def test_import_can_be_queued_after_restoring_a_library_without_hash_progress(self):
        with tempfile.TemporaryDirectory() as folder, ExitStack() as patches:
            root = Path(folder)
            current = root / "database.sqlite"
            incoming = root / "incoming.sqlite"
            photos = root / "Photos"
            photos.mkdir()
            Image.new("RGB", (16, 16)).save(photos / "photo.jpg")

            with patch.object(schema, "DB_PATH", str(incoming)):
                schema.init_db(scan_sources=False)
                ImportJobRepository().insert(ImportJob(id="restored", folder_path="/restored/photos", status="running"))
                with closing(schema.get_conn()) as conn, conn:
                    conn.execute("ALTER TABLE import_job DROP COLUMN hashed_images")
                    conn.execute("INSERT INTO person (name) VALUES ('Anna')")

            patches.enter_context(patch.object(schema, "DB_PATH", str(current)))
            schema.init_db(scan_sources=False)
            repository = ImportJobRepository(ensure_schema=False)
            queue = ImportQueue(repository=repository, auto_start=False)
            self._isolate_restore(patches, current)
            patches.enter_context(patch.object(app, "import_queue", queue))
            client = patches.enter_context(closing(TestClient(app.app)))

            response = client.post(
                "/api/database/import",
                content=incoming.read_bytes(),
                headers={"Content-Type": "application/octet-stream"},
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual([(job["id"], job["status"]) for job in queue.snapshot()["jobs"]], [("restored", "paused")])

            queued = client.post("/api/imports", json={"folder_path": str(photos)})
            self.assertEqual(queued.status_code, 202, queued.text)
            schema.init_db(scan_sources=False)
            reopened = ImportQueue(repository=repository, auto_start=False)
            self.assertEqual(
                {job["id"]: job["status"] for job in reopened.snapshot()["jobs"]},
                {"restored": "paused", queued.json()["id"]: "queued"},
            )
            with closing(schema.get_conn()) as conn:
                self.assertEqual(conn.execute("SELECT name FROM person").fetchone()[0], "Anna")
                self.assertEqual({row[0] for row in conn.execute("SELECT hashed_images FROM import_job")}, {0})

    def test_failed_install_restores_old_database_without_copying_file_metadata(self):
        with tempfile.TemporaryDirectory() as folder, ExitStack() as patches:
            current = Path(folder) / "database.sqlite"
            incoming = Path(folder) / "incoming.sqlite"
            make_database(current, "old")
            make_database(incoming, "new")
            self._isolate_restore(patches, current)
            patches.enter_context(patch.object(app, "init_db", side_effect=[RuntimeError("migration failed"), None]))

            with self.assertRaises(HTTPException) as raised:
                app.api_import_database(incoming.read_bytes())

            self.assertEqual(raised.exception.status_code, 500)
            self.assertEqual(marker_at(current), "old")
            self.assertFalse(list(current.parent.glob("*.pre-import-backup-*.sqlite")))
            self.assertTrue(
                all(call.kwargs == {"recover": False, "scan_sources": False} for call in app.init_db.call_args_list)
            )

    def test_incomplete_snapshot_keeps_live_database_and_older_recovery_copy(self):
        with tempfile.TemporaryDirectory() as folder, ExitStack() as patches:
            current = Path(folder) / "database.sqlite"
            incoming = Path(folder) / "incoming.sqlite"
            earlier_backup = Path(folder) / "database.pre-import-backup-earlier.sqlite"
            make_database(current, "old")
            make_database(incoming, "new")
            make_database(earlier_backup, "earlier")
            self._isolate_restore(patches, current)

            def fail_snapshot(path):
                path.write_bytes(b"partial")
                raise OSError("disk full")

            patches.enter_context(patch.object(app, "snapshot_database_backup", side_effect=fail_snapshot))
            with self.assertRaises(HTTPException) as raised:
                app.api_import_database(incoming.read_bytes())

            self.assertEqual(raised.exception.status_code, 500)
            self.assertEqual(marker_at(current), "old")
            self.assertEqual(marker_at(earlier_backup), "earlier")
            self.assertEqual(list(current.parent.glob("*.pre-import-backup-*.sqlite")), [earlier_backup])

    def test_failed_rollback_keeps_independent_valid_backup(self):
        with tempfile.TemporaryDirectory() as folder, ExitStack() as patches:
            current = Path(folder) / "database.sqlite"
            incoming = Path(folder) / "incoming.sqlite"
            make_database(current, "old")
            make_database(incoming, "new")
            self._isolate_restore(patches, current)
            patches.enter_context(patch.object(app, "init_db", side_effect=RuntimeError("migration failed")))
            original_replace = app.os.replace

            def fail_rollback(source, destination):
                if ".recovery-copy-" in Path(source).name:
                    raise PermissionError("file is in use")
                return original_replace(source, destination)

            patches.enter_context(patch.object(app.os, "replace", side_effect=fail_rollback))
            with self.assertRaises(HTTPException) as raised:
                app.api_import_database(incoming.read_bytes())

            self.assertEqual(raised.exception.status_code, 500)
            (backup,) = current.parent.glob("*.pre-import-backup-*.sqlite")
            self.assertEqual(marker_at(backup), "old")
            self.assertIn(str(backup), raised.exception.detail)
            self.assertTrue(library_recovery.has_pending_restore(current))
            self.assertTrue(library.recovery_required)
            with self.assertRaises(HTTPException) as unavailable:
                app.api_library_identity(Response())
            self.assertEqual(unavailable.exception.status_code, 503)
            app.geo_backfill.start.assert_not_called()

    def test_retry_after_failed_rollback_reopens_the_library(self):
        with tempfile.TemporaryDirectory() as folder, ExitStack() as patches:
            current = Path(folder) / "database.sqlite"
            incoming = Path(folder) / "incoming.sqlite"
            make_database(current, "old")
            make_database(incoming, "new")
            self._isolate_restore(patches, current)
            patches.enter_context(
                patch.object(
                    app,
                    "init_db",
                    side_effect=[RuntimeError("new failed"), RuntimeError("old failed"), None, None],
                )
            )
            with self.assertRaises(HTTPException):
                app.api_import_database(incoming.read_bytes())

            self.assertTrue(library.recovery_required)
            self.assertTrue(library_recovery.has_pending_restore(current))
            self.assertEqual(app.api_import_database(incoming.read_bytes()), {"status": "imported"})
            self.assertFalse(library.recovery_required)
            self.assertFalse(library_recovery.has_pending_restore(current))
            self.assertEqual(marker_at(current), "new")
            self.assertEqual(marker_at(app._latest_restore_backup()), "old")
            self.assertFalse(app.person_suggestion_worker.running)
            self.assertFalse(app.assignment_review_worker.running)

    def test_confirmed_external_backup_reopens_library_with_missing_rollback(self):
        with tempfile.TemporaryDirectory() as folder, ExitStack() as patches:
            root = Path(folder)
            current = root / "database.sqlite"
            previous = root / "database.pre-import-backup-previous.sqlite"
            incoming = root / "external.sqlite"
            make_database(current, "unresolved")
            make_database(previous, "old")
            make_database(incoming, "external")
            self._isolate_restore(patches, current)
            patches.enter_context(patch.object(app, "init_db"))
            library_recovery.arm_restore(current, previous, app.validate_database_file)
            marker = root / "database.sqlite.restore-recovery.json"
            saved_marker = marker.read_bytes()
            previous.unlink()
            library.set_recovery_required(True)
            payload = incoming.read_bytes()
            preview = app.api_preview_database_restore(payload)

            with self.assertRaises(HTTPException) as needs_confirmation:
                app.api_import_database(payload)
            self.assertEqual(needs_confirmation.exception.status_code, 409)
            self.assertEqual(marker.read_bytes(), saved_marker)

            self.assertEqual(app.api_import_database(payload, preview["checksum"]), {"status": "imported"})
            self.assertFalse(library.recovery_required)
            self.assertFalse(marker.exists())
            self.assertEqual(marker_at(current), "external")
            (evidence,) = root.glob("restore-unresolved-*")
            self.assertEqual(marker_at(evidence / current.name), "unresolved")
            self.assertEqual((evidence / marker.name).read_bytes(), saved_marker)
            self.assertEqual(list(root.glob("*.pre-import-backup-*.sqlite")), [])

    def test_active_path_check_prevents_replacing_database(self):
        with tempfile.TemporaryDirectory() as folder, ExitStack() as patches:
            current = Path(folder) / "database.sqlite"
            incoming = Path(folder) / "incoming.sqlite"
            make_database(current, "old")
            make_database(incoming, "new")
            self._isolate_restore(patches, current)
            app.image_path_cleanup.stop.return_value = False

            with self.assertRaises(HTTPException) as raised:
                app.api_import_database(incoming.read_bytes())

            self.assertEqual(raised.exception.status_code, 409)
            self.assertEqual(marker_at(current), "old")
            self.assertFalse(list(current.parent.glob("*.pre-import-backup-*.sqlite")))
            app.geo_backfill.stop.assert_not_called()
            app.image_path_cleanup.resume.assert_called_once()

    def test_person_suggestion_worker_drains_before_database_swap(self):
        with tempfile.TemporaryDirectory() as folder, ExitStack() as patches:
            current = Path(folder) / "database.sqlite"
            incoming = Path(folder) / "incoming.sqlite"
            make_database(current, "old")
            make_database(incoming, "new")
            self._isolate_restore(patches, current)
            patches.enter_context(patch.object(app, "init_db"))
            worker = patches.enter_context(patch.object(app, "person_suggestion_worker"))
            worker.stop.return_value = True
            original_replace = app.os.replace
            old_epoch = app.get_library_epoch()

            def assert_drained_then_replace(source, destination):
                worker.stop.assert_called_once()
                worker.start.assert_not_called()
                self.assertTrue(library.restoring)
                original_replace(source, destination)

            patches.enter_context(patch.object(app.os, "replace", side_effect=assert_drained_then_replace))

            self.assertEqual(app.api_import_database(incoming.read_bytes()), {"status": "imported"})
            self.assertEqual(marker_at(current), "new")
            self.assertNotEqual(app.get_library_epoch(), old_epoch)
            worker.start.assert_called_once()

    def test_library_identity_survives_coalescing_of_the_restore_event(self):
        with tempfile.TemporaryDirectory() as folder, ExitStack() as patches:
            current = Path(folder) / "database.sqlite"
            incoming = Path(folder) / "incoming.sqlite"
            make_database(current, "old")
            make_database(incoming, "new")
            self._isolate_restore(patches, current)
            patches.enter_context(patch.object(app, "init_db"))
            latest = {}
            patches.enter_context(patch.object(app.event_hub, "_latest", latest))

            response = Response()
            previous = app.api_library_identity(response)["library_id"]
            self.assertEqual(response.headers["cache-control"], "no-store")
            app.notify_clusters_changed("background_progress")
            self.assertEqual(latest["clusters"]["library_id"], previous)

            replace = app.os.replace

            def replace_while_identity_is_unavailable(source, destination):
                with self.assertRaises(HTTPException) as switching:
                    app.api_library_identity(Response())
                self.assertEqual(switching.exception.status_code, 409)
                app.notify_clusters_changed("background_progress")
                self.assertEqual(latest["clusters"]["library_id"], previous)
                return replace(source, destination)

            patches.enter_context(patch.object(app.os, "replace", side_effect=replace_while_identity_is_unavailable))
            app.api_import_database(incoming.read_bytes())
            current_identity = app.api_library_identity(Response())["library_id"]
            self.assertNotEqual(current_identity, previous)
            self.assertEqual(
                {key: latest["clusters"][key] for key in ("reason", "library_id")},
                {"reason": "database_import", "library_id": current_identity},
            )
            self.assertIn("persons_revision", latest["clusters"])

            app.notify_clusters_changed("background_progress")
            self.assertEqual(
                {key: latest["clusters"][key] for key in ("reason", "library_id")},
                {"reason": "background_progress", "library_id": current_identity},
            )

    def test_inflight_clustering_prevents_replacing_database(self):
        with tempfile.TemporaryDirectory() as folder, ExitStack() as patches:
            current = Path(folder) / "database.sqlite"
            incoming = Path(folder) / "incoming.sqlite"
            make_database(current, "old")
            make_database(incoming, "new")
            self._isolate_restore(patches, current)
            app.auto_cluster_queue.snapshot.return_value = {"task": {"status": "cancelling"}}

            with self.assertRaises(HTTPException) as raised:
                app.api_import_database(incoming.read_bytes())

            self.assertEqual(raised.exception.status_code, 409)
            self.assertEqual(marker_at(current), "old")
            app.image_path_cleanup.stop.assert_not_called()
            self.assertFalse(library.restoring)
