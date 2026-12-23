"""Library schema versions, pre-migration copies and the downgrade guard."""

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.db import migrations, schema
from backend.db.migrations import (
    LEGACY_EMBEDDING_SPACE,
    PRE_MIGRATION_BACKUP_DIR,
    SCHEMA_VERSION,
    LibraryNewerThanAppError,
    Migration,
    PreMigrationBackupError,
    apply_migrations,
    read_schema_version,
    snapshot_before_migration,
)


def _legacy_library(path: Path) -> None:
    """Create a library as written before schema versions existed."""
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.executescript("""
            CREATE TABLE person (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE);
            CREATE TABLE cluster (id INTEGER PRIMARY KEY AUTOINCREMENT, label TEXT, person_id INTEGER);
            CREATE TABLE image (
                id INTEGER PRIMARY KEY AUTOINCREMENT, path TEXT NOT NULL UNIQUE, directory TEXT NOT NULL,
                filename TEXT NOT NULL, content_hash TEXT, processed_at TEXT
            );
            CREATE TABLE face (
                id INTEGER PRIMARY KEY AUTOINCREMENT, image_id INTEGER NOT NULL, bbox_x REAL, bbox_y REAL,
                bbox_w REAL, bbox_h REAL, cluster_id INTEGER, embedding BLOB
            );
            INSERT INTO image(id, path, directory, filename, content_hash)
            VALUES (1, '/photos/a.jpg', '/photos', 'a.jpg', 'hash-a');
            INSERT INTO person(id, name) VALUES (1, 'Kai');
            INSERT INTO cluster(id, label, person_id) VALUES (1, 'Kai', 1);
            INSERT INTO face(id, image_id, bbox_x, bbox_y, bbox_w, bbox_h, cluster_id, embedding)
            VALUES (1, 1, 0, 0, 10, 10, 1, X'0000803F'), (2, 1, 20, 0, 10, 10, 1, NULL);
        """)


def _columns(path: Path, table: str) -> set[str]:
    with closing(sqlite3.connect(path)) as conn:
        return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _schema_and_rows(path: Path) -> tuple[list, list]:
    with closing(sqlite3.connect(path)) as conn:
        return (
            conn.execute("SELECT type, name, sql FROM sqlite_master ORDER BY type, name").fetchall(),
            conn.execute("SELECT * FROM face ORDER BY id").fetchall(),
        )


def _version(path: Path) -> int:
    with closing(sqlite3.connect(path)) as conn:
        return read_schema_version(conn)


class SchemaVersioningTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.db_path = self.root / "database.sqlite"
        self.backups = self.root / PRE_MIGRATION_BACKUP_DIR
        override = patch.object(schema, "DB_PATH", str(self.db_path))
        override.start()
        self.addCleanup(override.stop)

    def snapshots(self) -> list[Path]:
        return sorted(self.backups.glob("*.sqlite")) if self.backups.exists() else []

    def test_migration_steps_are_numbered_in_order_above_the_baseline(self):
        versions = [step.version for step in migrations.MIGRATIONS]
        self.assertEqual(versions, list(range(migrations.BASELINE_SCHEMA_VERSION + 1, SCHEMA_VERSION + 1)))
        self.assertTrue(all(step.description for step in migrations.MIGRATIONS))

    def test_new_library_gets_current_version_without_snapshot(self):
        schema.init_db(scan_sources=False)

        self.assertEqual(_version(self.db_path), SCHEMA_VERSION)
        self.assertIn("embedding_space", _columns(self.db_path, "face"))
        self.assertEqual(self.snapshots(), [])

    def test_album_categories_migrate_existing_travel_albums_and_survive_reopening(self):
        with (
            patch.object(migrations, "MIGRATIONS", migrations.MIGRATIONS[:-1]),
            patch.object(schema, "SCHEMA_VERSION", 12),
        ):
            schema.init_db(scan_sources=False)
        self.assertEqual(_version(self.db_path), 12)
        with closing(schema.get_conn()) as conn, conn:
            conn.executemany(
                "INSERT INTO album(id, name, journey, layout_draft, created_at, updated_at) VALUES (?, ?, ?, ?, '', '')",
                [("a", "Reise", '{"detail":"trip"}', "{}"), ("b", "Fest", None, None)],
            )

        schema.init_db(scan_sources=False)
        schema.init_db(scan_sources=False)
        self.assertEqual(_version(self.db_path), SCHEMA_VERSION)
        self.assertEqual(len(self.snapshots()), 1)
        with closing(schema.get_conn()) as conn:
            self.assertEqual(
                [
                    tuple(row)
                    for row in conn.execute("SELECT id, kind, layout_draft, suggestion_id FROM album ORDER BY id")
                ],
                [("a", "trip", "{}", None), ("b", None, None, None)],
            )

    def test_unversioned_library_is_saved_before_migration_and_backfilled(self):
        _legacy_library(self.db_path)

        schema.init_db(scan_sources=False)

        snapshots = self.snapshots()
        self.assertEqual(len(snapshots), 1)
        self.assertRegex(snapshots[0].name, rf"^database-v0-to-v{SCHEMA_VERSION}-\d{{8}}-\d{{6}}-\d{{6}}\.sqlite$")
        # The copy shows the library before the baseline added any column.
        self.assertEqual(_version(snapshots[0]), 0)
        self.assertNotIn("review_status", _columns(snapshots[0], "face"))
        self.assertEqual(list(self.backups.glob("*.partial")), [])

        self.assertEqual(_version(self.db_path), SCHEMA_VERSION)
        with closing(sqlite3.connect(self.db_path)) as conn:
            spaces = conn.execute("SELECT id, embedding_space FROM face ORDER BY id").fetchall()
        self.assertEqual(spaces, [(1, LEGACY_EMBEDDING_SPACE), (2, None)])

    def test_second_start_creates_no_new_snapshot(self):
        _legacy_library(self.db_path)
        schema.init_db(scan_sources=False)
        first = self.snapshots()

        schema.init_db(scan_sources=False)

        self.assertEqual(self.snapshots(), first)

    def test_library_at_baseline_is_saved_before_numbered_steps(self):
        schema.init_db(scan_sources=False)
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("PRAGMA user_version = 1")

        with patch.object(schema, "apply_migrations", wraps=schema.apply_migrations) as apply:
            schema.init_db(scan_sources=False)

        apply.assert_called_once()
        self.assertEqual([path.name[: len("database-v1-to-")] for path in self.snapshots()], ["database-v1-to-"])
        self.assertEqual(_version(self.db_path), SCHEMA_VERSION)

    def test_version_five_library_gains_deferred_review_state_once(self):
        schema.init_db(scan_sources=False)
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("DROP TABLE face_inbox_placement")
            conn.execute("DROP TABLE face_action_created_person")
            conn.execute("DROP INDEX idx_face_person_rejection_person")
            conn.execute("DROP INDEX idx_face_assignment_metadata_trusted_person")
            conn.execute("PRAGMA user_version = 5")

        schema.init_db(scan_sources=False)
        schema.init_db(scan_sources=False)

        self.assertGreaterEqual(_version(self.db_path), 6)
        self.assertEqual(len(self.snapshots()), 1)
        with closing(sqlite3.connect(self.db_path)) as conn:
            names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master")}
        self.assertTrue(
            {
                "face_inbox_placement",
                "face_action_created_person",
                "idx_face_person_rejection_person",
                "idx_face_assignment_metadata_trusted_person",
            }
            <= names
        )

    def test_version_six_library_ignores_relabelled_missing_capture_times(self):
        schema.init_db(scan_sources=False)
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            # The trigger as version 6 shipped it fired on every source change.
            conn.execute("DROP TRIGGER person_suggestion_image_capture_evidence")
            conn.execute(
                """CREATE TRIGGER person_suggestion_image_capture_evidence
                   AFTER UPDATE OF capture_time_source ON image
                   WHEN OLD.capture_time_source IS NOT NEW.capture_time_source
                   BEGIN UPDATE person_suggestion_state SET generation = generation + 1 WHERE id = 1; END"""
            )
            conn.execute("PRAGMA user_version = 6")
        schema.init_db(scan_sources=False)
        self.assertEqual(_version(self.db_path), SCHEMA_VERSION)

        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            image_id = conn.execute(
                """INSERT INTO image (path, filename, directory, capture_time_source)
                   VALUES ('/p/a.jpg', 'a.jpg', '/p', 'unavailable')"""
            ).lastrowid
            generation = lambda: conn.execute("SELECT generation FROM person_suggestion_state").fetchone()[0]
            before = generation()
            conn.execute("UPDATE image SET capture_time_source = 'missing' WHERE id = ?", (image_id,))
            conn.execute("UPDATE image SET capture_time_source = NULL WHERE id = ?", (image_id,))
            self.assertEqual(generation(), before)
            conn.execute(
                "UPDATE image SET captured_at = '2020-01-01 10:00:00', capture_time_source = 'exif' WHERE id = ?",
                (image_id,),
            )
            self.assertEqual(generation(), before + 1)
            conn.execute("UPDATE image SET capture_time_source = 'unavailable' WHERE id = ?", (image_id,))
            self.assertEqual(generation(), before + 2)
        self.assertEqual(
            _columns(self.db_path, "face_inbox_placement"), {"face_id", "excluded_cluster_id", "queued_at"}
        )

    def test_newer_library_is_refused_and_left_unchanged(self):
        schema.init_db(scan_sources=False)
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
            conn.execute("CREATE TABLE future_feature (value TEXT)")
        before = self.db_path.read_bytes()

        with (
            patch.object(schema, "_initialize_schema") as baseline,
            self.assertRaises(LibraryNewerThanAppError) as caught,
        ):
            schema.init_db(scan_sources=False)

        baseline.assert_not_called()
        self.assertEqual(caught.exception.reason, "library_newer_than_app")
        self.assertEqual(caught.exception.library_version, SCHEMA_VERSION + 1)
        self.assertEqual(self.db_path.read_bytes(), before)
        self.assertEqual(self.snapshots(), [])

    def test_failed_snapshot_stops_before_the_library_changes(self):
        _legacy_library(self.db_path)
        before = _schema_and_rows(self.db_path)

        with (
            patch.object(schema, "snapshot_before_migration", side_effect=OSError("disk full")),
            self.assertRaises(PreMigrationBackupError) as caught,
        ):
            schema.init_db(scan_sources=False)

        self.assertIn("nicht gesichert", str(caught.exception))
        # Only the connection's journal mode may differ; schema and rows stay.
        self.assertEqual(_schema_and_rows(self.db_path), before)
        self.assertEqual(_version(self.db_path), 0)

    def test_failing_step_keeps_version_and_rolls_back_its_changes(self):
        schema.init_db(scan_sources=False)
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("PRAGMA user_version = 1")
            conn.execute("INSERT INTO person(name) VALUES ('Kai')")

        def add_column(conn):
            conn.execute("ALTER TABLE person ADD COLUMN migration_probe TEXT")

        def break_midway(conn):
            conn.execute("UPDATE person SET name = 'changed'")
            conn.execute("CREATE TABLE half_done (value TEXT)")
            raise RuntimeError("step failed")

        steps = (Migration(2, "adds a column", add_column), Migration(3, "fails midway", break_midway))
        with closing(sqlite3.connect(self.db_path)) as conn:
            with self.assertLogs("face_manager.db.migrations", "ERROR"), self.assertRaises(RuntimeError):
                apply_migrations(conn, steps)
            self.assertEqual(read_schema_version(conn), 2)
            self.assertEqual(conn.execute("SELECT name FROM person").fetchall(), [("Kai",)])
            self.assertIsNone(conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'half_done'").fetchone())
            self.assertIn("migration_probe", {row[1] for row in conn.execute("PRAGMA table_info(person)")})

    def test_snapshot_retention_keeps_the_newest_three(self):
        self.backups.mkdir()
        older = [self.backups / f"database-v0-to-v2-2020010{day}-000000-000000.sqlite" for day in range(1, 5)]
        for path in older:
            path.write_bytes(b"old")
        unrelated = self.backups / "notes.txt"
        unrelated.write_text("keep")
        with closing(sqlite3.connect(":memory:")) as conn:
            conn.execute("CREATE TABLE person (name TEXT)")
            newest = snapshot_before_migration(conn, self.root, 1, 2)

        self.assertEqual(self.snapshots(), sorted([older[2], older[3], newest]))
        self.assertTrue(unrelated.exists())
        self.assertEqual(_version(newest), 0)


class RestoreVersionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from backend import app

        cls.app = app

    def backup(self, folder: str, version: int) -> Path:
        path = Path(folder) / "backup.sqlite"
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.executescript("""
                CREATE TABLE image (id INTEGER PRIMARY KEY, path TEXT, directory TEXT, filename TEXT);
                CREATE TABLE face (id INTEGER PRIMARY KEY, image_id INTEGER, cluster_id INTEGER,
                    bbox_x INTEGER, bbox_y INTEGER, bbox_w INTEGER, bbox_h INTEGER);
                CREATE TABLE cluster (id INTEGER PRIMARY KEY, label TEXT, person_id INTEGER);
                CREATE TABLE person (id INTEGER PRIMARY KEY, name TEXT);
            """)
            conn.execute(f"PRAGMA user_version = {version}")
        return path

    def test_backup_from_newer_app_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(HTTPException) as caught:
                self.app.validate_database_file(self.backup(folder, SCHEMA_VERSION + 1))
        self.assertEqual(caught.exception.status_code, 400)
        self.assertIn("neueren Version", caught.exception.detail)

    def test_older_and_current_backups_remain_restorable(self):
        for version in (0, SCHEMA_VERSION):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as folder:
                summary = self.app.validate_database_file(self.backup(folder, version))
                self.assertEqual(summary, {"photos": 0, "people": 0, "albums": 0})

    def test_newer_library_is_reported_through_library_recovery(self):
        from backend.api import library

        library.set_recovery_required(True, reason="library_newer_than_app")
        self.addCleanup(library.set_recovery_required, False)

        response = TestClient(self.app.app).get("/api/settings")

        self.assertEqual(response.status_code, 503)
        body = response.json()
        self.assertEqual((body["code"], body["reason"]), ("library_recovery_required", "library_newer_than_app"))
        self.assertIn("neueren Version von Face Manager", body["detail"])
        library.set_recovery_required(True)
        self.assertEqual(library.recovery_reason, "interrupted_restore")
        self.assertIn("unterbrochenen Wiederherstellung", library.recovery_message())


if __name__ == "__main__":
    unittest.main()
