from contextlib import closing
import json
import os
import subprocess
import sys
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from backend.services import library_recovery as recovery


class LibraryRecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.current = self.root / "database.sqlite"
        self.backup = self.root / "database.pre-import-backup-archive.sqlite"
        self.incoming = self.root / "replacement.sqlite"
        self.marker = self.root / "database.sqlite.restore-recovery.json"

    def snapshot(self, path, value):
        with closing(sqlite3.connect(path)) as database, database:
            database.execute("CREATE TABLE library (value TEXT NOT NULL)")
            database.execute("INSERT INTO library VALUES (?)", (value,))

    def validate(self, path):
        with closing(sqlite3.connect(path.resolve().as_uri() + "?immutable=1", uri=True)) as database:
            self.assertEqual(database.execute("PRAGMA quick_check").fetchone(), ("ok",))
            return database.execute("SELECT value FROM library").fetchone()[0]

    def arm(self):
        self.snapshot(self.current, "previous")
        self.snapshot(self.backup, "previous")
        self.snapshot(self.incoming, "incoming")
        recovery.arm_restore(self.current, self.backup, self.validate)

    def test_interrupted_replacement_is_recovered_without_consuming_the_backup(self):
        self.arm()
        backup_bytes = self.backup.read_bytes()
        recovery.replace_restore_database(self.current, self.incoming)
        self.assertEqual(self.validate(self.current), "incoming")
        sidecars = [self.current.with_name(self.current.name + suffix) for suffix in ("-wal", "-shm", "-journal")]
        for sidecar in sidecars:
            sidecar.write_bytes(b"belongs to interrupted library")

        self.assertTrue(recovery.recover_interrupted_restore(self.current, self.validate))
        self.assertEqual(self.validate(self.current), "previous")
        self.assertTrue(self.marker.is_file())
        self.assertTrue(all(not path.exists() for path in sidecars))
        self.assertTrue(recovery.recover_interrupted_restore(self.current, self.validate))
        recovery.commit_restore(self.current)
        self.assertFalse(recovery.recover_interrupted_restore(self.current, self.validate))
        self.assertEqual(self.backup.read_bytes(), backup_bytes)

    def test_failed_rollback_retains_snapshot_and_marker_for_retry(self):
        self.arm()
        backup_bytes = self.backup.read_bytes()
        recovery.replace_restore_database(self.current, self.incoming)
        with patch.object(recovery, "_replace_and_sync", side_effect=OSError("disk failure")):
            with self.assertRaisesRegex(OSError, "disk failure"):
                recovery.recover_interrupted_restore(self.current, self.validate)
        self.assertTrue(self.marker.is_file())
        self.assertEqual(self.backup.read_bytes(), backup_bytes)
        self.assertEqual(self.validate(self.current), "incoming")
        self.assertTrue(recovery.recover_interrupted_restore(self.current, self.validate))
        recovery.commit_restore(self.current)
        self.assertEqual(self.validate(self.current), "previous")

    def test_successful_restore_removes_marker_and_preserves_backup(self):
        self.arm()
        recovery.replace_restore_database(self.current, self.incoming)
        recovery.commit_restore(self.current)
        self.assertFalse(self.marker.exists())
        self.assertFalse(recovery.recover_interrupted_restore(self.current, self.validate))
        self.assertEqual(self.validate(self.current), "incoming")
        self.assertEqual(self.validate(self.backup), "previous")

    def test_tampered_snapshot_is_rejected_before_touching_live_database(self):
        self.arm()
        self.backup.unlink()
        self.snapshot(self.backup, "different")
        before = self.current.read_bytes()
        with self.assertRaisesRegex(recovery.LibraryRecoveryError, "changed"):
            recovery.recover_interrupted_restore(self.current, self.validate)
        self.assertEqual(self.current.read_bytes(), before)
        self.assertTrue(self.marker.is_file())
        self.assertEqual(self.validate(self.backup), "different")

    def test_published_marker_remains_detectable_when_arming_reports_sync_failure(self):
        self.snapshot(self.current, "previous")
        self.snapshot(self.backup, "previous")
        with patch.object(recovery, "_sync_directory", side_effect=OSError("directory sync failed")):
            if recovery.os.name != "nt":
                with self.assertRaisesRegex(OSError, "directory sync failed"):
                    recovery.arm_restore(self.current, self.backup, self.validate)
            else:
                recovery.arm_restore(self.current, self.backup, self.validate)
        self.assertTrue(recovery.has_pending_restore(self.current))
        self.assertEqual(self.validate(self.backup), "previous")
        self.assertTrue(recovery.recover_interrupted_restore(self.current, self.validate))

    def test_marker_cannot_replace_live_database_using_an_external_path(self):
        self.arm()
        record = json.loads(self.marker.read_text())
        record["backup"] = "../" + self.backup.name
        self.marker.write_text(json.dumps(record))
        before = self.current.read_bytes()
        with self.assertRaisesRegex(recovery.LibraryRecoveryError, "record"):
            recovery.recover_interrupted_restore(self.current, self.validate)
        self.assertEqual(self.current.read_bytes(), before)
        self.assertTrue(self.marker.is_file())

    def test_no_previous_library_never_deletes_the_interrupted_candidate(self):
        self.snapshot(self.incoming, "incoming")
        recovery.arm_restore(self.current, None, self.validate)
        self.assertTrue(recovery.recover_interrupted_restore(self.current, self.validate))
        recovery.replace_restore_database(self.current, self.incoming)
        with self.assertRaisesRegex(recovery.LibraryRecoveryError, "no previous snapshot"):
            recovery.recover_interrupted_restore(self.current, self.validate)
        self.assertTrue(self.marker.is_file())
        self.assertEqual(self.validate(self.current), "incoming")

    def test_cannot_use_retained_backup_as_replace_candidate(self):
        self.arm()
        with self.assertRaisesRegex(recovery.LibraryRecoveryError, "candidate"):
            recovery.replace_restore_database(self.current, self.backup)
        self.assertTrue(self.backup.is_file())


class LibraryRecoveryStartupTests(unittest.TestCase):
    def test_application_restart_recovers_a_real_interrupted_library(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        marker = root / "database.sqlite.restore-recovery.json"
        backup = root / "database.pre-import-backup-archive.sqlite"
        env = {**os.environ, "FACE_MANAGER_DATA_DIR": str(root)}
        interrupted = subprocess.run([sys.executable, "-c", """
from contextlib import closing
import os
from pathlib import Path
import sqlite3

from backend.config import DB_PATH
from backend.db.schema import init_db
from backend.services.library_recovery import arm_restore, replace_restore_database

init_db()
database = Path(DB_PATH)
backup = database.with_name("database.pre-import-backup-archive.sqlite")
candidate = database.with_name("replacement.sqlite")
with closing(sqlite3.connect(database)) as source, source:
    source.execute("CREATE TABLE restore_test (value TEXT)")
    source.execute("INSERT INTO restore_test VALUES ('before interruption')")
    source.commit()
    with closing(sqlite3.connect(backup)) as target:
        source.backup(target)
        target.execute("PRAGMA journal_mode = DELETE")
    with closing(sqlite3.connect(candidate)) as target:
        source.backup(target)
        target.execute("PRAGMA journal_mode = DELETE")
        target.execute("UPDATE restore_test SET value = 'incoming'")
        target.commit()
arm_restore(database, backup, lambda _: None)
replace_restore_database(database, candidate)
os._exit(23)
"""], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(interrupted.returncode, 23, interrupted.stderr)
        self.assertTrue(marker.is_file())
        restarted = subprocess.run([sys.executable, "-c", """
from contextlib import closing
from backend.app import get_conn
with closing(get_conn()) as conn:
    assert conn.execute("SELECT value FROM restore_test").fetchone()[0] == "before interruption"
"""], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(restarted.returncode, 0, restarted.stderr)
        self.assertFalse(marker.exists())
        self.assertTrue(backup.is_file())


class LibraryRecoveryAdmissionTests(unittest.TestCase):
    def test_gate_requires_explicit_recovery_and_invalidates_old_generations(self):
        from fastapi import HTTPException

        from backend.api import library

        with patch.multiple(library, restoring=False, generation=15, recovery_required=False):
            self.assertEqual(library.get_generation(), 15)
            library.set_recovery_required(True)
            with self.assertRaises(HTTPException) as blocked:
                library.get_generation()
            self.assertEqual(blocked.exception.status_code, 503)
            self.assertEqual(library.generation, 16)
            with library.reserve_restore(), self.assertRaises(HTTPException):
                with library.reserve_restore():
                    self.fail("A concurrent restore was admitted")
            library.set_recovery_required(False)
            with self.assertRaises(HTTPException):
                library.get_generation(15)
            self.assertEqual(library.get_generation(), 17)
