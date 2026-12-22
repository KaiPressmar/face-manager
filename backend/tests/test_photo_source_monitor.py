from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

from backend.services.photo_source_monitor import PhotoSourceMonitor
from backend.services.source_availability import (
    PhotoSourceProbe,
    VerifiedSourcePhoto,
    library_uses_photo_source,
    probe_photo_source,
)


class PhotoSourceMonitorTest(unittest.TestCase):
    def test_warning_for_observed_folder_clears_after_last_photo_is_relinked(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            old_folder = root / "backup"
            original = old_folder / "photo.jpg"
            relocated = root / "backup-new" / "photo.jpg"
            database = root / "library.db"
            warning = threading.Event()
            cleared = threading.Event()
            recovered = []

            def publish(snapshot):
                (warning if snapshot["unavailable"] else cleared).set()

            def probe(_generation, path, stop):
                with closing(sqlite3.connect(database)) as conn:
                    if not library_uses_photo_source(conn, path):
                        return None
                return probe_photo_source(path, stop=stop)

            with closing(sqlite3.connect(database)) as conn, conn:
                conn.execute("CREATE TABLE import_source (folder_path TEXT PRIMARY KEY)")
                conn.execute("CREATE TABLE image_location (path TEXT PRIMARY KEY)")
                conn.execute("INSERT INTO import_source VALUES (?)", (str(root / "empty-managed"),))
                conn.execute("INSERT INTO image_location VALUES (?)", (str(original),))
                self.assertTrue(library_uses_photo_source(conn, str(root / "empty-managed")))

            monitor = PhotoSourceMonitor(
                roots=lambda: (4, []),
                probe=probe,
                publish=publish,
                recovered=lambda *args: recovered.append(args),
            )
            monitor.observe_failure(str(original))
            monitor.start()
            try:
                self.assertTrue(warning.wait(3))
                self.assertTrue(monitor.is_unavailable(str(original)))
                with closing(sqlite3.connect(database)) as conn, conn:
                    conn.execute("UPDATE image_location SET path = ?", (str(relocated),))
                monitor.retry()
                self.assertTrue(cleared.wait(3))
                self.assertEqual(monitor.snapshot(), {"unavailable": []})
                self.assertFalse(monitor.is_unavailable(str(original)))
                self.assertEqual(recovered, [])
            finally:
                self.assertTrue(monitor.stop())

    def test_returning_folder_clears_warning_and_wakes_waiting_work(self):
        with TemporaryDirectory() as directory:
            source = Path(directory) / "Photos"
            warning = threading.Event()
            resumed = threading.Event()
            recovered = []

            def publish(snapshot):
                if snapshot["unavailable"]:
                    warning.set()

            def on_return(generation, path):
                recovered.append((generation, path))
                resumed.set()

            monitor = PhotoSourceMonitor(
                roots=lambda: (4, [str(source)]),
                probe=lambda _generation, path, stop: probe_photo_source(path, stop=stop),
                publish=publish,
                recovered=on_return,
            )
            monitor.start()
            try:
                self.assertTrue(warning.wait(3))
                self.assertTrue(monitor.is_unavailable(str(source / "sample.jpg")))
                self.assertEqual(
                    monitor.snapshot(),
                    {
                        "unavailable": [
                            {
                                "path": str(source),
                                "folders": [str(source)],
                                "reasons": ["Der Bilderordner ist nicht erreichbar"],
                            }
                        ],
                    },
                )
                source.mkdir()
                monitor.retry()
                self.assertTrue(resumed.wait(3))
                self.assertEqual(monitor.snapshot(), {"unavailable": []})
                self.assertEqual(recovered, [(4, str(source))])
            finally:
                self.assertTrue(monitor.stop())

    def test_verified_original_wakes_its_source_and_remains_available_to_later_probes(self):
        root = str(Path("test-sources") / "photos")
        photo = VerifiedSourcePhoto(str(Path(root) / "late.jpg"), (1, 2, 3, 4, 5))
        sibling = VerifiedSourcePhoto(str(Path(root).with_name("photos-other") / "copy.jpg"), photo.identity)
        warning = threading.Event()
        resumed = threading.Event()
        repeated_check = threading.Event()
        proofs = []

        def probe(generation, path, _stop):
            proof = monitor.verified_photo(generation, path)
            proofs.append(proof)
            if len(proofs) >= 3:
                repeated_check.set()
            return PhotoSourceProbe(proof == photo)

        monitor = PhotoSourceMonitor(
            roots=lambda: (4, [root]),
            probe=probe,
            publish=lambda state: warning.set() if state["unavailable"] else None,
            recovered=lambda *_: resumed.set(),
        )
        monitor.start()
        try:
            self.assertTrue(warning.wait(3))
            monitor.observe_verified_photo(3, photo)
            monitor.observe_verified_photo(4, sibling)
            self.assertIsNone(monitor.verified_photo(4, root))
            monitor.observe_verified_photo(4, photo)
            self.assertTrue(resumed.wait(3))
            self.assertEqual(monitor.snapshot(), {"unavailable": []})
            monitor.retry()
            self.assertTrue(repeated_check.wait(3))
            self.assertEqual(proofs[-1], photo)
        finally:
            self.assertTrue(monitor.stop())

    def test_manual_recheck_is_preserved_when_an_older_probe_finishes(self):
        path = "/test-photos"
        warning = threading.Event()
        probe_running = threading.Event()
        release_probe = threading.Event()
        recovered = threading.Event()
        calls = []

        def probe(*_):
            calls.append(None)
            if len(calls) == 1:
                return PhotoSourceProbe(False, reason="Der Datenträger ist nicht eingehängt.")
            if len(calls) == 2:
                probe_running.set()
                release_probe.wait(5)
                return PhotoSourceProbe(False)
            return PhotoSourceProbe(True)

        monitor = PhotoSourceMonitor(
            roots=lambda: (4, [path]),
            probe=probe,
            publish=lambda state: warning.set() if state["unavailable"] else None,
            recovered=lambda *_: recovered.set(),
        )
        with patch("backend.services.photo_source_monitor._FIRST_RETRY", 60):
            monitor.start()
            try:
                self.assertTrue(warning.wait(3))
                monitor.retry()
                self.assertTrue(probe_running.wait(3))
                self.assertTrue(monitor.snapshot()["rechecking"])
                monitor.retry()
                release_probe.set()
                self.assertTrue(recovered.wait(3))
                self.assertEqual(monitor.snapshot(), {"unavailable": []})
                self.assertEqual(len(calls), 3)
            finally:
                release_probe.set()
                self.assertTrue(monitor.stop())

    def test_missing_nested_mount_gates_only_its_photos(self):
        with TemporaryDirectory() as directory:
            source = Path(directory) / "Photos"
            nested = source / "Archive"
            warning = threading.Event()
            monitor = PhotoSourceMonitor(
                roots=lambda: (4, [str(source)]),
                probe=lambda *_: PhotoSourceProbe(False, mountpoint=str(nested)),
                recovered=lambda *_: None,
                publish=lambda status: warning.set() if status["unavailable"] else None,
            )
            monitor.start()
            try:
                self.assertTrue(warning.wait(3))
                self.assertTrue(monitor.is_unavailable(str(nested / "original.jpg")))
                self.assertFalse(monitor.is_unavailable(str(source / "other.jpg")))
            finally:
                monitor.stop()

    def test_transient_source_retry_emits_recovery_without_an_offline_snapshot(self):
        started = threading.Event()
        resumed = threading.Event()
        publications = []
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = str(Path(temporary.name) / "transient")

        def probe(*_):
            started.set()
            return PhotoSourceProbe(True)

        def transient(generation, path):
            publications.append((generation, path))
            resumed.set()

        monitor = PhotoSourceMonitor(
            roots=lambda: (4, [root]),
            probe=probe,
            publish=lambda *_: None,
            recovered=lambda *_: None,
            media_recovered=transient,
        )
        monitor.start()
        try:
            self.assertTrue(started.wait(3))
            monitor.observe_failure(str(Path(root) / "photo.jpg"), retry_on_reachable=True)
            monitor.retry()
            self.assertTrue(resumed.wait(3))
            self.assertEqual(publications, [(4, root)])
            self.assertEqual(monitor.snapshot(), {"unavailable": []})
        finally:
            monitor.stop()

    def test_temporary_resume_failure_is_retried_after_the_source_is_healthy(self):
        with TemporaryDirectory() as directory:
            source = Path(directory) / "Photos"
            warning = threading.Event()
            resumed = threading.Event()
            attempts = []

            def publish(snapshot):
                if snapshot["unavailable"]:
                    warning.set()

            def on_return(generation, path):
                attempts.append((generation, path))
                if len(attempts) == 1:
                    raise OSError("Temporary database busy")
                resumed.set()

            monitor = PhotoSourceMonitor(
                roots=lambda: (4, [str(source)]),
                probe=lambda _generation, path, stop: probe_photo_source(path, stop=stop),
                publish=publish,
                recovered=on_return,
            )
            monitor.start()
            try:
                self.assertTrue(warning.wait(3))
                source.mkdir()
                monitor.retry()
                self.assertTrue(resumed.wait(6))
                self.assertEqual(monitor.snapshot(), {"unavailable": []})
                self.assertEqual(attempts, [(4, str(source)), (4, str(source))])
            finally:
                monitor.stop()

    def test_late_probe_result_cannot_reappear_after_library_restore(self):
        generation = 1
        release_old = threading.Event()
        old_started = threading.Event()
        new_checked = threading.Event()
        warnings = []

        def probe(expected, path, _stop):
            if expected == 1:
                old_started.set()
                release_old.wait(5)
                return PhotoSourceProbe(False)
            new_checked.set()
            return PhotoSourceProbe(True)

        monitor = PhotoSourceMonitor(
            roots=lambda: (generation, [f"/test-source-{generation}"]),
            probe=probe,
            publish=warnings.append,
            recovered=lambda *_: None,
        )
        monitor.start()
        try:
            self.assertTrue(old_started.wait(3))
            generation = 2
            monitor.invalidate()
            self.assertTrue(new_checked.wait(3))
            release_old.set()
            monitor.stop()
            self.assertEqual(warnings, [])
            self.assertEqual(monitor.snapshot(), {"unavailable": []})
        finally:
            release_old.set()
            monitor.stop()
