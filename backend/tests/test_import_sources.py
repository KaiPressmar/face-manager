import hashlib
import json
import ntpath
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from dataclasses import asdict
from pathlib import Path
from threading import Event, RLock, Thread
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import HTTPException
from PIL import Image

from backend.api.import_sources import _edit
from backend.db import schema
from backend.services.albums import create_album, get_album
from backend.services.folder_exclusions import FolderExclusions
from backend.services.face_model_setup import FaceModelUnavailable
from backend.services.geo import list_selected_map_images
from backend.services.geo_query import GeoPhotoSelection
from backend.services.image_listing import list_images_page
from backend.services.import_queue import ImportQueue
from backend.services import import_sources
from backend.services.import_sources import ImportSources
from backend.services.photo_identity import file_identity
from backend.services.pipeline import ImagePreparer, ImportProcessor, ImportResources
from backend.services.shared_sync_worker import run_request
from backend.services.source_availability import (
    SOURCE_WITNESS_LIMIT,
    VerifiedSourcePhoto,
    load_photo_source_expectation,
    probe_photo_source,
)
from backend.services.source_reconciliation import ObservedFile
from backend.services.storage import get_image_detail_rows


class ImportSourcesTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.root = self.directory / "Photos"
        self.root.mkdir()
        db = patch.object(schema, "DB_PATH", str(self.directory / "test.sqlite"))
        db.start()
        self.addCleanup(db.stop)
        schema.init_db(scan_sources=False)
        self.generation = 1
        self.queue = ImportQueue(Mock(), auto_start=False)
        self.enqueue = Mock()
        self.publish = Mock()
        self.changed = Mock()
        self.sources = ImportSources(
            library_lock=RLock(),
            generation=self.get_generation,
            is_idle=lambda: True,
            enqueue=self.enqueue,
            relocate=self.queue.relocate_source,
            suffixes={".jpg", ".jpeg", ".png"},
            publish=self.publish,
            changed=self.changed,
        )
        self.source_id = self.sources.register(str(self.root))["id"]

    def get_generation(self, expected=None):
        if expected is not None and expected != self.generation:
            raise HTTPException(status_code=409)
        return self.generation

    def add_photo(self, path, content=b"photo bytes"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        digest = hashlib.sha256(content).hexdigest()
        with closing(schema.get_conn()) as conn, conn:
            image_id = conn.execute(
                """INSERT INTO image(path, directory, filename, content_hash, processed_at)
                   VALUES (?, ?, ?, ?, 'processed')""",
                (str(path), str(path.parent), path.name, digest),
            ).lastrowid
            conn.execute(
                """INSERT INTO image_location(image_id, path, directory, filename,
                   file_device, file_inode, file_size, modified_at_ns, file_changed_at_ns)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (image_id, str(path), str(path.parent), path.name, *file_identity(path.stat())),
            )
        return image_id

    def run_next(self):
        job = self.sources._next()
        self.assertIsNotNone(job)
        self.sources._scan(*job)
        return self.sources.list()[0]

    def test_catalog_visibility_hides_branch_without_losing_metadata_or_other_locations(self):
        private_file = self.root / "Trip" / "Nested" / "private.jpg"
        private = self.add_photo(private_file, b"private")
        shared = self.add_photo(self.root / "Trip" / "shared.jpg", b"shared")
        sibling = self.add_photo(self.root / "Trips" / "neighbor.jpg", b"sibling")
        other_file = self.root / "Elsewhere" / "shared-copy.jpg"
        other_file.parent.mkdir()
        other_file.write_bytes(b"shared")
        with closing(schema.get_conn()) as conn, conn:
            conn.execute(
                "INSERT INTO image_location(image_id, path, directory, filename) VALUES (?, ?, ?, ?)",
                (shared, str(other_file), str(other_file.parent), other_file.name),
            )
        album_id = create_album("Urlaub", image_ids=[private, shared])["id"]
        picked = GeoPhotoSelection(image_ids=(private, shared, sibling))
        preview = self.sources.catalog_visibility(self.source_id, "Trip", hidden=True)
        self.assertEqual((preview["locations"], preview["photos"], preview["photos_with_other_locations"]), (2, 1, 1))
        self.assertEqual(list_images_page(all_photos=True, selection=picked)[1], 3)

        updated = self.sources.catalog_visibility(self.source_id, "Trip", hidden=True, expected=preview)
        self.assertEqual(updated["catalog_hidden_folders"], ["Trip"])
        self.assertEqual(updated["excluded_folders"], [])
        rows, total = list_images_page(all_photos=True, selection=picked)
        self.assertEqual(total, 2)
        self.assertEqual(
            {row["image_id"]: row["image_path"] for row in rows},
            {shared: str(other_file), sibling: str(self.root / "Trips" / "neighbor.jpg")},
        )
        self.assertEqual(get_image_detail_rows(private), [])
        self.assertEqual(get_image_detail_rows(shared)[0]["image_path"], str(other_file))
        self.assertEqual(get_album(album_id)["photo_count"], 1)
        self.assertEqual(get_album(album_id)["cover_image_id"], shared)
        self.assertEqual(list_selected_map_images(picked)["total"], 2)
        self.assertEqual(private_file.read_bytes(), b"private")

        restore = self.sources.catalog_visibility(self.source_id, "Trip", hidden=False)
        self.assertEqual((restore["locations"], restore["photos"], restore["photos_with_other_locations"]), (2, 1, 1))
        self.sources.catalog_visibility(self.source_id, "Trip", hidden=False, expected=restore)
        self.assertEqual(list_images_page(all_photos=True, selection=picked)[1], 3)
        self.assertEqual(get_album(album_id)["photo_count"], 2)
        self.assertEqual(get_album(album_id)["cover_image_id"], private)
        self.assertEqual(self.changed.call_count, 2)

    def test_catalog_confirmation_rejects_stale_preview_and_handles_offline_descendants(self):
        preview = self.sources.catalog_visibility(self.source_id, "Unavailable/Nested", hidden=True)
        photo = self.root / "Unavailable" / "Nested" / "new.jpg"
        image_id = self.add_photo(photo)
        photo.unlink()
        with self.assertRaisesRegex(ValueError, "Auswirkungen haben sich geändert"):
            self.sources.catalog_visibility(self.source_id, "Unavailable/Nested", hidden=True, expected=preview)
        self.assertEqual(self.sources.list(include_folders=True)[0]["catalog_hidden_folders"], [])

        for path in ("Unavailable/Nested", "Unavailable"):
            draft = self.sources.catalog_visibility(self.source_id, path, hidden=True)
            self.sources.catalog_visibility(self.source_id, path, hidden=True, expected=draft)
        restore = self.sources.catalog_visibility(self.source_id, "Unavailable", hidden=False)
        self.assertEqual((restore["locations"], restore["photos"]), (0, 0))
        self.sources.catalog_visibility(self.source_id, "Unavailable", hidden=False, expected=restore)
        self.assertEqual(self.sources.list(include_folders=True)[0]["catalog_hidden_folders"], ["Unavailable/Nested"])
        self.sources.remove(self.source_id)
        self.assertEqual(list_images_page(all_photos=True, selection=GeoPhotoSelection(image_ids=(image_id,)))[1], 1)

    def test_new_empty_root_can_complete_a_managed_scan(self):
        self.sources.schedule(self.source_id)
        result = self.run_next()
        self.assertEqual((result["status"], result["scanned_files"]), ("completed", 0))
        self.enqueue.assert_not_called()

    def test_missing_nested_branch_stays_excluded_after_restart(self):
        original = self.root / "Year" / "Trip" / "nested" / "retained.jpg"
        image_id = self.add_photo(original)
        original.unlink()
        self.root.rename(self.directory / "Offline")
        result = self.sources.set_exclusion(self.source_id, "Year/Trip", excluded=True)
        self.assertIn("Year/Trip/nested", result["known_folders"])
        self.assertEqual(result["excluded_folders"], ["Year/Trip"])

        schema.init_db(scan_sources=False)
        (self.directory / "Offline").rename(self.root)
        original.write_bytes(b"photo bytes")
        excluded_photo = original.parent / "other.jpg"
        included_photo = self.root / "Year" / "Trip-previous" / "included.jpg"
        included_photo.parent.mkdir()
        excluded_photo.write_bytes(b"not imported")
        included_photo.write_bytes(b"next import candidate")
        self.sources.schedule(self.source_id, import_new=True)
        result = self.run_next()
        self.assertEqual((result["scanned_files"], result["unavailable_files"]), (1, 0))
        self.assertEqual(
            self.enqueue.call_args.kwargs["retry_paths"],
            [
                {"path": str(included_photo), "kind": "image_unavailable"},
            ],
        )
        with closing(schema.get_conn()) as conn:
            self.assertEqual(conn.execute("SELECT id FROM image").fetchone()[0], image_id)
            self.assertEqual(conn.execute("SELECT path FROM image_location").fetchone()[0], str(original))

        self.sources.set_exclusion(self.source_id, "Year/Trip", excluded=False)
        self.sources.schedule(self.source_id)
        self.assertEqual(self.run_next()["scanned_files"], 3)

    def test_existing_version_eight_library_gains_exclusions_without_losing_sources(self):
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("ALTER TABLE import_source DROP COLUMN excluded_folders")
            conn.execute("PRAGMA user_version = 8")
        schema.init_db(scan_sources=False)
        self.assertEqual(self.sources.list()[0]["id"], self.source_id)
        self.assertEqual(self.sources.list()[0]["excluded_folders"], [])
        self.assertEqual(
            self.sources.set_exclusion(self.source_id, "missing/folder", excluded=True)["excluded_folders"],
            ["missing/folder"],
        )

    def test_excluded_branch_is_not_scanned_or_retried_through_a_nested_source(self):
        nested_root = self.root / "Year"
        excluded_photo = nested_root / "Trip" / "blocked.jpg"
        included_photo = nested_root / "Trip-previous" / "included.jpg"
        for photo in (excluded_photo, included_photo):
            photo.parent.mkdir(parents=True)
            photo.write_bytes(b"photo")
        self.sources.register(str(nested_root))
        self.sources.set_exclusion(self.source_id, "Year/Trip", excluded=True)
        with closing(schema.get_conn()) as conn:
            excluded = FolderExclusions.load(conn).at_root(str(nested_root))
        self.assertEqual(ImportProcessor._find_images(nested_root, excluded=excluded), [included_photo])
        self.assertEqual(
            ImportProcessor._retry_images(
                nested_root,
                [
                    {"path": str(excluded_photo), "kind": "image_unavailable"},
                    {"path": str(nested_root), "kind": "directory_unavailable"},
                ],
                Mock(),
                Event(),
                excluded=excluded,
            ),
            [included_photo],
        )

    def test_import_through_symlink_applies_real_sources_exclusion(self):
        excluded_photo = self.root / "Trip" / "blocked.jpg"
        excluded_photo.parent.mkdir()
        excluded_photo.write_bytes(b"photo")
        alias = self.directory / "Alias"
        try:
            alias.symlink_to(self.root, target_is_directory=True)
        except OSError as error:
            self.skipTest(f"Cannot create a directory link on this system: {error}")
        self.sources.set_exclusion(self.source_id, "Trip", excluded=True)
        with closing(schema.get_conn()) as conn:
            excluded = FolderExclusions.load(conn).at_root(str(alias))
        self.assertTrue(excluded(str(alias / "Trip")))
        self.assertEqual(ImportProcessor._find_images(alias, excluded=excluded), [])

    def test_exclusion_validates_relative_path_and_preserves_a_running_scan(self):
        for invalid in ("", "/", "Year/../Trip", "C:/Trip", "\\server\\share"):
            with self.subTest(path=invalid), self.assertRaises(ValueError):
                self.sources.set_exclusion(self.source_id, invalid, excluded=True)
        self.sources.schedule(self.source_id)
        job = self.sources._next()
        with self.assertRaisesRegex(ValueError, "laufende"):
            self.sources.set_exclusion(self.source_id, "Trip", excluded=True)
        self.sources._scan(*job)
        self.assertEqual(self.sources.list()[0]["excluded_folders"], [])

    def test_scan_dispatch_retries_busy_writer_without_logging_a_failure(self):
        retry = Event()
        resume = Event()

        def wait_to_retry(_timeout):
            retry.set()
            resume.wait(5)

        def stop_after_scan(_source_id, status, *_counts):
            if status == "completed":
                self.sources._stop.set()

        self.sources.schedule(self.source_id)
        self.publish.reset_mock(side_effect=True)
        self.publish.side_effect = stop_after_scan
        worker = Thread(target=self.sources._run, daemon=True)
        with (
            closing(schema.get_conn()) as writer,
            patch.object(self.sources, "_scan", wraps=self.sources._scan) as scan,
            patch.object(self.sources._wake, "wait", side_effect=wait_to_retry),
            patch.object(import_sources.logger, "exception") as dispatch_error,
        ):
            writer.execute("BEGIN IMMEDIATE")
            worker.start()
            try:
                self.assertTrue(retry.wait(2), "Dispatch waited too long for the SQLite writer")
                acquired = self.sources._library_lock.acquire(timeout=0.15)
                self.assertTrue(acquired)
                if acquired:
                    self.sources._library_lock.release()
                row = writer.execute(
                    "SELECT status, last_scan_at FROM import_source WHERE id = ?", (self.source_id,)
                ).fetchone()
                self.assertEqual(tuple(row), ("queued", None))
            finally:
                writer.rollback()
                resume.set()
                worker.join(3)
                self.sources._stop.set()
            self.assertFalse(worker.is_alive())
            dispatch_error.assert_not_called()
            scan.assert_called_once()
        self.assertEqual(self.sources.list()[0]["status"], "completed")

    def test_scan_dispatch_logs_unexpected_database_errors(self):
        with (
            patch.object(self.sources, "_next", side_effect=sqlite3.OperationalError("no such table")),
            patch.object(self.sources._wake, "wait", side_effect=lambda _: self.sources._stop.set()),
            self.assertLogs(import_sources.logger, level="ERROR") as errors,
        ):
            self.sources._run()
        self.assertIn("Could not dispatch a source scan", errors.output[0])
        self.assertIn("no such table", errors.output[0])

    def test_remount_requires_original_and_refreshes_location_without_reimport(self):
        image_id = self.add_photo(self.root / "known.jpg")
        mountpoint = str(self.root)
        mounts = {mountpoint}
        with patch("backend.services.source_availability._linux_mountpoints", side_effect=lambda: mounts):
            self.sources.schedule(self.source_id)
            self.assertEqual(self.run_next()["status"], "completed")
            with closing(schema.get_conn()) as conn, conn:
                # When a block device is reattached Linux can assign a new st_dev.
                conn.execute(
                    "UPDATE import_source SET device = ? WHERE id = ?",
                    (str(self.root.stat().st_dev + 1), self.source_id),
                )
                conn.execute(
                    "UPDATE image_location SET file_device = ? WHERE image_id = ?",
                    (self.root.stat().st_dev + 1, image_id),
                )
                expected = load_photo_source_expectation(conn, str(self.root))
            self.assertEqual(expected.mountpoint, mountpoint)
            original = self.root.rename(self.directory / "detached")
            self.root.mkdir()
            mounts.clear()
            offline = probe_photo_source(self.root, expected=expected)
            self.assertFalse(offline.available)
            self.assertEqual(offline.mountpoint, mountpoint)
            self.sources.schedule(self.source_id, import_new=True)
            self.assertEqual(self.run_next()["status"], "offline")
            self.enqueue.assert_not_called()

            mounts.add(mountpoint)
            (self.root / "known.jpg").write_bytes(b"shadow data")
            self.assertFalse(probe_photo_source(self.root, expected=expected).available)
            (self.root / "known.jpg").write_bytes((original / "known.jpg").read_bytes())
            remounted = probe_photo_source(self.root, expected=expected)
            self.assertTrue(remounted.available)
            self.assertFalse(remounted.verified_original)
            self.sources.retry_offline_sources(mountpoint)
            self.assertEqual(self.run_next()["status"], "completed")
            self.enqueue.assert_not_called()
            with closing(schema.get_conn()) as conn:
                self.assertEqual(
                    tuple(conn.execute("SELECT id, path FROM image").fetchone()),
                    (image_id, str(self.root / "known.jpg")),
                )
                row = conn.execute(
                    "SELECT file_device, file_inode FROM image_location WHERE image_id = ?", (image_id,)
                ).fetchone()
                self.assertEqual(tuple(row), file_identity((self.root / "known.jpg").stat())[:2])

    def test_lost_nested_bind_mount_blocks_import_after_reopening_database(self):
        nested = self.root / "archive"
        original = nested / "original.jpg"
        image_id = self.add_photo(original)
        mountpoint = str(nested)
        mounts = {mountpoint}
        with patch("backend.services.source_availability._linux_mountpoints", side_effect=lambda: mounts):
            self.sources.schedule(self.source_id)
            self.assertEqual(self.run_next()["status"], "completed")
            root_identity = (self.root.stat().st_dev, self.root.stat().st_ino)
            original.unlink()
            placeholder = nested / "fallback.jpg"
            placeholder.write_bytes(b"not part of the archive")
            mounts.clear()
            schema.init_db(scan_sources=False)
            with closing(schema.get_conn()) as conn:
                expectation = load_photo_source_expectation(conn, self.root)
                folder = load_photo_source_expectation(conn, nested)
                self.assertEqual(expectation.known_mounts, (mountpoint,))
                self.assertEqual(folder.known_mounts, (mountpoint,))
            with patch("backend.services.source_availability._linux_mountpoints", return_value=None):
                self.assertFalse(probe_photo_source(self.root, expected=expectation).available)
            self.assertEqual((self.root.stat().st_dev, self.root.stat().st_ino), root_identity)
            self.assertEqual(nested.stat().st_dev, self.root.stat().st_dev)
            self.sources.schedule(self.source_id, import_new=True)
            self.assertEqual(self.run_next()["status"], "offline")
            self.enqueue.assert_not_called()
            with closing(schema.get_conn()) as conn:
                self.assertIsNotNone(conn.execute("SELECT id FROM image WHERE id = ?", (image_id,)).fetchone())
            placeholder.unlink()
            original.write_bytes(b"photo bytes")
            mounts.add(mountpoint)
            self.sources.retry_offline_sources(str(self.root))
            self.assertEqual(self.run_next()["status"], "completed")
            self.enqueue.assert_not_called()

    def test_remount_can_verify_a_later_original_when_earlier_files_are_missing(self):
        for index in range(12):
            missing = self.root / f"{index:02}.jpg"
            self.add_photo(missing, f"original {index}".encode())
            missing.unlink()
        self.add_photo(self.root / "remaining.jpg")
        stat = self.root.stat()
        mountpoint = str(self.root)
        with closing(schema.get_conn()) as conn, conn:
            conn.execute(
                "UPDATE import_source SET device = ?, inode = ?, mountpoint = ? WHERE id = ?",
                (str(stat.st_dev + 1), str(stat.st_ino), mountpoint, self.source_id),
            )
            expected = load_photo_source_expectation(conn, self.root)

        with patch("backend.services.source_availability._linux_mountpoints", return_value={mountpoint}):
            self.assertTrue(probe_photo_source(self.root, expected=expected).available)
            (self.root / "remaining.jpg").write_bytes(b"not the original")
            self.assertFalse(probe_photo_source(self.root, expected=expected).available)

    def test_monitor_ignores_only_historic_child_mounts_without_registered_paths(self):
        self.add_photo(self.root / "current.jpg")
        stale = str(self.root / ".failed_files")
        archive = self.root / "archive"
        original = archive / "original.jpg"
        with patch("backend.services.source_availability._linux_mountpoints", return_value=set()):
            with closing(schema.get_conn()) as conn, conn:
                conn.execute("INSERT INTO photo_source_mount(path) VALUES (?)", (stale,))
                strict = load_photo_source_expectation(conn, self.root)
                monitored = load_photo_source_expectation(conn, self.root, for_monitor=True)
            self.assertFalse(probe_photo_source(self.root, expected=strict).available)
            self.assertTrue(probe_photo_source(self.root, expected=monitored).available)

            self.add_photo(original, b"archived photo")
            original.unlink()
            with closing(schema.get_conn()) as conn, conn:
                conn.execute("INSERT INTO photo_source_mount(path) VALUES (?)", (str(archive),))
                monitored = load_photo_source_expectation(conn, self.root, for_monitor=True)
            result = probe_photo_source(self.root, expected=monitored)
            self.assertFalse(result.available)
            self.assertEqual(result.mountpoint, str(archive))

            managed = self.root / "managed"
            managed.mkdir()
            self.sources.register(str(managed))
            with closing(schema.get_conn()) as conn, conn:
                conn.execute("INSERT INTO photo_source_mount(path) VALUES (?)", (str(managed),))
                monitored = load_photo_source_expectation(conn, self.root, for_monitor=True)
            self.assertIn(str(managed), monitored.known_mounts)

    def test_monitor_checks_registered_photo_past_witness_sample_after_remount(self):
        from backend import app

        for index in range(SOURCE_WITNESS_LIMIT):
            missing = self.root / f"{index:02}.jpg"
            self.add_photo(missing, f"missing original {index}".encode())
            missing.unlink()
        original = self.root / "remaining.jpg"
        self.add_photo(original)
        unregistered = self.root / "unregistered.jpg"
        unregistered.write_bytes(original.read_bytes())
        root_info = self.root.stat()
        verified = VerifiedSourcePhoto(str(original), file_identity(original.stat()))
        mountpoint = str(self.root)
        with closing(schema.get_conn()) as conn, conn:
            conn.execute(
                "UPDATE import_source SET device = ?, inode = ?, mountpoint = ? WHERE id = ?",
                (str(root_info.st_dev + 1), str(root_info.st_ino), mountpoint, self.source_id),
            )
            without_evidence = load_photo_source_expectation(conn, self.root, for_monitor=True)
            monitored = load_photo_source_expectation(conn, self.root, for_monitor=True, verified_photo=verified)
            unregistered_evidence = load_photo_source_expectation(
                conn,
                self.root,
                for_monitor=True,
                verified_photo=VerifiedSourcePhoto(str(unregistered), file_identity(unregistered.stat())),
            )
        self.assertIsNone(unregistered_evidence.verified_photo)
        with patch("backend.services.source_availability._linux_mountpoints", return_value={mountpoint}):
            self.assertFalse(probe_photo_source(self.root, expected=without_evidence).available)
            request = json.loads(
                json.dumps(
                    {
                        "action": "photo_source_probe",
                        "path": str(self.root),
                        "expected": asdict(monitored),
                    }
                )
            )
            result = run_request(request)
            self.assertTrue(result["available"])
            self.assertTrue(result["verified_original"])

            def probe_during_concurrent_update(path, *, expected, stop):
                result = probe_photo_source(path, expected=expected, stop=stop)
                with closing(schema.get_conn()) as conn, conn:
                    conn.execute(
                        "UPDATE import_source SET device = ? WHERE id = ?",
                        (str(root_info.st_dev + 2), self.source_id),
                    )
                return result

            generation = app.library.get_generation()
            with (
                patch.object(app.photo_source_monitor, "verified_photo", return_value=verified),
                patch.object(app, "probe_photo_source_isolated", side_effect=probe_during_concurrent_update),
            ):
                self.assertTrue(app._probe_library_source(generation, mountpoint, Event()).verified_original)
            with closing(schema.get_conn()) as conn:
                concurrent = load_photo_source_expectation(conn, self.root, for_monitor=True)
            self.assertEqual(concurrent.root_identity, (root_info.st_dev + 2, root_info.st_ino))

            with (
                patch.object(app.photo_source_monitor, "verified_photo", return_value=verified),
                patch.object(app, "probe_photo_source_isolated", side_effect=probe_photo_source),
            ):
                self.assertTrue(app._probe_library_source(generation, mountpoint, Event()).verified_original)
            with closing(schema.get_conn()) as conn:
                after_restart = load_photo_source_expectation(conn, self.root, for_monitor=True)
            self.assertIsNone(after_restart.verified_photo)
            self.assertEqual(after_restart.root_identity, (root_info.st_dev, root_info.st_ino))
            self.assertTrue(probe_photo_source(self.root, expected=after_restart).available)

            original.write_bytes(b"new contents")
            result = run_request(request)
            self.assertFalse(result["available"])
            self.assertFalse(result["verified_original"])

    def test_child_mount_cannot_prove_changed_parent_returned(self):
        child = self.root / "archive"
        original = child / "original.jpg"
        self.add_photo(original)
        root_info = self.root.stat()
        verified = VerifiedSourcePhoto(str(original), file_identity(original.stat()))
        with closing(schema.get_conn()) as conn, conn:
            conn.execute(
                "UPDATE import_source SET device = ?, inode = ?, mountpoint = ? WHERE id = ?",
                (str(root_info.st_dev + 1), str(root_info.st_ino), str(self.root), self.source_id),
            )
            expected = load_photo_source_expectation(conn, self.root, for_monitor=True, verified_photo=verified)
        with patch(
            "backend.services.source_availability._linux_mountpoints", return_value={str(self.root), str(child)}
        ):
            probe = probe_photo_source(self.root, expected=expected)
        self.assertFalse(probe.available)
        self.assertFalse(probe.verified_original)

    def test_discoveries_report_new_files_and_reuse_digests(self):
        self.add_photo(self.root / "known.jpg")
        new = self.root / "New folder" / "new.jpg"
        new.parent.mkdir()
        new.write_bytes(b"new")
        (new.parent / "notes.txt").write_text("Not a photo")
        (new.parent / "copy.jpg").write_bytes(b"photo bytes")
        self.sources.schedule(self.source_id)
        result = self.run_next()
        self.assertEqual((result["scanned_files"], result["new_files"], result["new_folders"]), (3, 1, 1))
        self.enqueue.assert_not_called()
        self.sources.schedule(self.source_id, import_new=True)
        with patch(
            "backend.services.source_reconciliation._read_digest",
            side_effect=AssertionError("unchanged file was rehashed"),
        ):
            result = self.run_next()
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["new_folders"], 0)
        self.enqueue.assert_called_once_with(
            str(self.root), retry_paths=[{"path": str(new), "kind": "image_unavailable"}]
        )

    def test_detect_move_between_subdirectories_with_face_and_album_retained(self):
        original = self.root / "A" / "photo.jpg"
        image_id = self.add_photo(original)
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("INSERT INTO face(image_id,bbox_x,bbox_y,bbox_w,bbox_h) VALUES (?,0,0,1,1)", (image_id,))
            conn.execute("INSERT INTO album(id,name,created_at,updated_at) VALUES ('album','Trip','now','now')")
            conn.execute("INSERT INTO album_photo(album_id,image_id,position) VALUES ('album',?,0)", (image_id,))
        moved = self.root / "B" / "renamed.jpg"
        moved.parent.mkdir()
        original.rename(moved)
        original.parent.rmdir()
        self.sources.schedule(self.source_id)
        result = self.run_next()
        self.assertEqual((result["status"], result["relinked_files"], result["unavailable_files"]), ("completed", 1, 0))
        self.changed.assert_called_once()
        with closing(schema.get_conn()) as conn:
            self.assertEqual(
                tuple(conn.execute("SELECT image_id,path FROM image_location").fetchone()), (image_id, str(moved))
            )
            self.assertEqual(conn.execute("SELECT path FROM image WHERE id = ?", (image_id,)).fetchone()[0], str(moved))
            self.assertEqual(conn.execute("SELECT image_id FROM face").fetchone()[0], image_id)
            self.assertEqual(conn.execute("SELECT image_id FROM album_photo").fetchone()[0], image_id)

    def test_move_with_wide_file_ids_keeps_the_verified_location(self):
        original = self.root / "known.jpg"
        image_id = self.add_photo(original)
        moved = self.root / "moved.jpg"
        original.rename(moved)
        _, _, size, modified, changed = file_identity(moved.stat())
        with closing(schema.get_conn()) as conn, conn:
            (old,) = import_sources._locations(conn, str(self.root))
            observed = ObservedFile(str(moved), (2**127, 2**63, size, modified, changed), old.digest)
            self.assertTrue(import_sources._move_location(conn, old, observed))
            location = conn.execute(
                "SELECT image_id, path, file_device, file_inode, file_size, modified_at_ns, file_changed_at_ns "
                "FROM image_location",
            ).fetchone()
            self.assertEqual(tuple(location), (image_id, str(moved), None, None, size, modified, changed))

    def test_ambiguous_locations_are_never_relinked_or_imported(self):
        original = self.root / "old.jpg"
        self.add_photo(original)
        original.unlink()
        for name in ("one.jpg", "two.jpg"):
            (self.root / name).write_bytes(b"photo bytes")
        self.sources.update(self.source_id, auto_scan=True, auto_import=True)
        self.sources.schedule(self.source_id)
        result = self.run_next()
        self.assertEqual((result["conflicts"], result["relinked_files"], result["unavailable_files"]), (2, 0, 1))
        self.enqueue.assert_not_called()
        selected = self.root / "two.jpg"
        self.assertIn(str(selected), result["conflict_candidates"][0]["candidate_paths"])
        self.sources.resolve(self.source_id, str(original), str(selected))
        result = self.run_next()
        self.assertEqual(result["relinked_files"], 1)
        self.assertFalse(result["conflict_candidates"])
        with closing(schema.get_conn()) as conn:
            self.assertEqual(conn.execute("SELECT path FROM image_location").fetchone()[0], str(selected))

    def test_preview_requirements_and_atomic_folder_relocation(self):
        original = self.root / "A" / "photo.jpg"
        self.add_photo(original)
        job = self.queue.enqueue(str(self.root))
        destination = self.directory / "New place"
        self.root.rename(destination)
        self.sources.relink(self.source_id, str(destination), confirm=False)
        preview = self.run_next()
        self.assertEqual(
            (preview["status"], preview["folder_path"], preview["relinked_files"]), ("preview_ready", str(self.root), 1)
        )
        for import_new in (False, True):
            with self.assertRaisesRegex(ValueError, "Vorschau des neuen Speicherorts"):
                self.sources.schedule(self.source_id, import_new=import_new)
            self.assertEqual(self.sources.list()[0], preview)
        with self.assertRaises(ValueError):
            self.sources.relink(self.source_id, str(self.directory / "wrong"), confirm=True)
        self.sources.relink(self.source_id, str(destination), confirm=True)
        result = self.run_next()
        self.assertEqual(
            (result["status"], result["folder_path"], result["pending_path"]), ("completed", str(destination), None)
        )
        self.assertEqual(self.queue.snapshot()["jobs"][0]["id"], job["id"])
        self.assertEqual(self.queue.snapshot()["jobs"][0]["folder_path"], str(destination))
        with closing(schema.get_conn()) as conn:
            self.assertEqual(
                conn.execute("SELECT path FROM image_location").fetchone()[0], str(destination / "A" / "photo.jpg")
            )

    def _wait_for_import_status(self, job_id, status):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            job = next(item for item in self.queue.snapshot()["jobs"] if item["id"] == job_id)
            if job["status"] == status:
                return job
            time.sleep(0.025)
        self.fail(f"Expected {status!r}, got {job['status']!r}: {job['last_error']}")

    def _import_with_missing_model(self):
        original = self.root / "photo.png"
        Image.new("RGB", (43, 37), "red").save(original)
        resources = ImportResources()
        self.queue = ImportQueue(ImportProcessor(resources), auto_start=False)
        self.addCleanup(self.queue.stop)
        self.sources._relocate = self.queue.relocate_source
        with patch.object(resources, "get_model", side_effect=FaceModelUnavailable()):
            self.queue.start()
            job_id = self.queue.enqueue(str(self.root))["id"]
            parked = self._wait_for_import_status(job_id, "paused")
        self.assertEqual(parked["pending_face_analysis"], 1)
        with closing(schema.get_conn()) as conn:
            image_id = conn.execute("SELECT id FROM image").fetchone()[0]
        return original, image_id, job_id, resources

    def _check_relink_of_pending_import(self, original_job_status):
        original, image_id, job_id, resources = self._import_with_missing_model()
        if original_job_status == "cancelled":
            self.assertEqual(self.queue.cancel(job_id)["status"], "cancelled")
        elif original_job_status == "failed":
            with patch.object(resources, "get_model", side_effect=RuntimeError("test model failure")):
                self.assertEqual(self.queue.resume(job_id)["status"], "queued")
                self._wait_for_import_status(job_id, "failed")

        # A legacy half-image without an explicit pending record must not move.
        legacy = self.root / "legacy.jpg"
        legacy_id = self.add_photo(legacy, b"legacy half-image")
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("UPDATE image SET processed_at = NULL WHERE id = ?", (legacy_id,))

        destination = self.directory / "Moved photos"
        self.root.rename(destination)
        self.sources.relink(self.source_id, str(destination), confirm=False)
        preview = self.run_next()
        self.assertEqual((preview["status"], preview["relinked_files"], preview["new_files"]), ("preview_ready", 1, 1))
        self.sources.relink(self.source_id, str(destination), confirm=True)
        confirmed = self.run_next()
        self.assertEqual((confirmed["status"], confirmed["relinked_files"]), ("completed", 1))
        owner = self._wait_for_import_status(job_id, original_job_status)
        self.assertEqual(owner["folder_path"], str(destination))
        self.assertEqual(owner["pending_face_analysis"], 1)
        with closing(schema.get_conn()) as conn:
            self.assertEqual(
                dict(conn.execute("SELECT image_id,path FROM image_location")),
                {
                    image_id: str(destination / original.name),
                    legacy_id: str(legacy),
                },
            )

        model = Mock()
        model.detect_and_embed.return_value = []
        with patch.object(resources, "get_model", return_value=model):
            self.assertEqual(self.queue.resume(job_id)["status"], "queued")
            completed = self._wait_for_import_status(job_id, "completed")
        model.detect_and_embed.assert_called_once()
        self.assertEqual(completed["pending_face_analysis"], 0)
        with closing(schema.get_conn()) as conn:
            self.assertEqual(
                [row[0] for row in conn.execute("SELECT id FROM image WHERE processed_at IS NOT NULL")],
                [image_id],
            )

    def test_relink_moves_deferred_photo_and_explicit_resume_analyzes_it(self):
        self._check_relink_of_pending_import("paused")

    def test_relink_moves_cancelled_owner_with_deferred_photos(self):
        self._check_relink_of_pending_import("cancelled")

    def test_relink_moves_failed_owner_with_deferred_photos(self):
        self._check_relink_of_pending_import("failed")

    def test_deferred_analysis_does_not_use_registered_copy_outside_import_root(self):
        original, image_id, job_id, resources = self._import_with_missing_model()
        alternate = self.directory / "Elsewhere" / "copy.png"
        alternate.parent.mkdir()
        alternate.write_bytes(original.read_bytes())
        with closing(schema.get_conn()) as conn, conn:
            ImportProcessor._attach_location(conn.cursor(), image_id, ImagePreparer.hash_image(alternate))
            conn.execute("DELETE FROM image_location WHERE path = ?", (str(original),))
        original.unlink()

        with patch.object(resources, "get_model") as model:
            self.assertEqual(self.queue.resume(job_id)["status"], "queued")
            parked = self._wait_for_import_status(job_id, "paused")
        model.assert_not_called()
        self.assertEqual(parked["pending_face_analysis"], 1)
        self.assertIn("im verknüpften Bilderordner", parked["last_error"])
        with closing(schema.get_conn()) as conn:
            row = conn.execute("SELECT processed_at FROM image WHERE id = ?", (image_id,)).fetchone()
            self.assertIsNone(row[0])

    def test_relinked_source_keeps_exclusion_and_reconciles_old_locations_when_reincluded(self):
        included_file = self.root / "keep.jpg"
        excluded_file = self.root / "Trip" / "old.jpg"
        self.add_photo(included_file, b"preserved")
        excluded_id = self.add_photo(excluded_file, b"excluded")
        self.sources.set_exclusion(self.source_id, "Trip", excluded=True)
        hide = self.sources.catalog_visibility(self.source_id, "Trip", hidden=True)
        self.sources.catalog_visibility(self.source_id, "Trip", hidden=True, expected=hide)
        destination = self.directory / "New place"
        self.root.rename(destination)
        self.sources.relink(self.source_id, str(destination), confirm=False)
        preview = self.run_next()
        self.assertEqual(preview["relinked_files"], 1)
        self.sources.relink(self.source_id, str(destination), confirm=True)
        result = self.run_next()
        self.assertEqual(result["excluded_folders"], ["Trip"])
        self.assertEqual(result["relinked_files"], 1)
        self.assertEqual(get_image_detail_rows(excluded_id), [])
        self.assertEqual(self.sources.catalog_visibility(self.source_id, "Trip", hidden=False)["photos"], 1)
        self.sources.set_exclusion(self.source_id, "Trip", excluded=False)
        self.sources.schedule(self.source_id)
        self.assertEqual(self.run_next()["relinked_files"], 1)
        with closing(schema.get_conn()) as conn:
            row = conn.execute("SELECT path FROM image_location WHERE image_id = ?", (excluded_id,)).fetchone()
            self.assertEqual(row[0], str(destination / "Trip" / "old.jpg"))
        self.assertEqual(get_image_detail_rows(excluded_id), [])
        restore = self.sources.catalog_visibility(self.source_id, "Trip", hidden=False)
        self.sources.catalog_visibility(self.source_id, "Trip", hidden=False, expected=restore)
        self.assertEqual(get_image_detail_rows(excluded_id)[0]["image_path"], str(destination / "Trip" / "old.jpg"))

    def test_offline_and_cancelled_previews_keep_the_source(self):
        self.add_photo(self.root / "known.jpg")
        self.sources.schedule(self.source_id)
        self.assertIsNotNone(self.run_next()["last_success_at"])
        elsewhere = self.directory / "Offline"
        self.root.rename(elsewhere)
        self.sources.schedule(self.source_id)
        offline = self.run_next()
        self.assertEqual(offline["status"], "offline")
        self.assertEqual(offline["folder_path"], str(self.root))
        self.assertIsNotNone(offline["last_success_at"])
        self.sources.relink(self.source_id, str(elsewhere), confirm=False)
        self.assertEqual(self.run_next()["status"], "preview_ready")
        result = self.sources.cancel_preview(self.source_id)
        self.assertEqual((result["pending_path"], result["folder_path"]), (None, str(self.root)))

    def test_failed_confirmed_relink_can_be_discarded_after_worker_stops(self):
        original = self.root / "known.jpg"
        self.add_photo(original)
        destination = self.directory / "Copy"
        destination.mkdir()
        (destination / original.name).write_bytes(original.read_bytes())
        self.sources.relink(self.source_id, str(destination), confirm=False)
        self.assertEqual(self.run_next()["status"], "preview_ready")
        self.sources.relink(self.source_id, str(destination), confirm=True)

        for expected in ("queued", "running"):
            if expected == "running":
                job = self.sources._next()
            with self.subTest(status=expected):
                with self.assertRaisesRegex(ValueError, "bestätigte Speicherort"):
                    self.sources.cancel_preview(self.source_id)
                self.assertEqual(self.sources.list()[0]["status"], expected)

        destination.rename(self.directory / "Disconnected")
        self.sources._scan(*job)
        self.assertEqual(self.sources.list()[0]["status"], "offline")
        result = self.sources.cancel_preview(self.source_id)
        self.assertEqual(
            (result["status"], result["folder_path"], result["pending_path"], result["error"]),
            ("idle", str(self.root), None, None),
        )
        self.sources.schedule(self.source_id)
        self.assertEqual(self.run_next()["status"], "completed")
        self.assertTrue(original.is_file())

    def test_windows_inventory_uses_canonical_prefix_for_existing_locations(self):
        paths = (
            r"D:\Fotos\Übung\direct.jpg",
            "d:/Fotos/old/../übung/subdir/photo.jpg",
            r"D:\Fotos\Übungsarchiv\outside.jpg",
            r"D:\Fotos\Kunst\folded.jpg",
        )
        with closing(schema.get_conn()) as conn, conn:
            for path in paths:
                directory, filename = ntpath.split(path)
                image_id = conn.execute(
                    "INSERT INTO image(path,directory,filename,processed_at) VALUES (?,?,?,'processed')",
                    (path, directory, filename),
                ).lastrowid
                conn.execute(
                    "INSERT INTO image_location(image_id,path,directory,filename) VALUES (?,?,?,?)",
                    (image_id, path, directory, filename),
                )
            with (
                patch.object(import_sources, "os", SimpleNamespace(name="nt", sep="\\")),
                patch.object(import_sources, "path_key", lambda path: ntpath.normcase(ntpath.normpath(path))),
            ):
                matches = import_sources._locations(conn, r"D:\fotos\übung")
                self.assertEqual({item.path for item in matches}, set(paths[:2]))
                matches = import_sources._locations(conn, r"D:\Fotos\kunst")
                self.assertEqual([item.path for item in matches], [paths[3]])

    def test_cancelled_import_remains_blocked_when_history_is_cleared(self):
        new = self.root / "new.jpg"
        new.write_bytes(b"new")
        self.sources.update(self.source_id, auto_scan=True, auto_import=True)
        job = self.queue.enqueue(str(self.root))
        self.queue.cancel(job["id"])
        self.sources.block_automatic_import(job["id"])
        self.queue.clear_history()
        self.sources.schedule(self.source_id)
        self.assertTrue(self.run_next()["auto_import_blocked"])
        self.enqueue.assert_not_called()
        self.sources.update(self.source_id, auto_scan=None, auto_import=True)
        self.sources.schedule(self.source_id)
        self.run_next()
        self.enqueue.assert_called_once()

    def test_replacement_during_scan_discards_stale_results(self):
        self.add_photo(self.root / "known.jpg")
        (self.root / "known.jpg").rename(self.root / "moved.jpg")
        self.sources.schedule(self.source_id)
        job = self.sources._next()
        self.generation += 1
        self.sources._scan(*job)
        self.changed.assert_not_called()
        with closing(schema.get_conn()) as conn:
            self.assertEqual(conn.execute("SELECT filename FROM image_location").fetchone()[0], "known.jpg")
        self.sources.recover_interrupted_scans()
        self.assertEqual(self.sources.list()[0]["status"], "queued")
        self.assertEqual(self.run_next()["relinked_files"], 1)

    def test_changed_destination_does_not_overwrite_the_only_location(self):
        original = self.root / "known.jpg"
        self.add_photo(original)
        original.rename(self.root / "moved.jpg")
        self.sources.schedule(self.source_id)
        with patch("backend.services.import_sources.matches_file_identity", return_value=False):
            result = self.run_next()
        self.assertEqual((result["relinked_files"], result["unavailable_files"], result["conflicts"]), (0, 1, 1))
        with closing(schema.get_conn()) as conn:
            self.assertEqual(conn.execute("SELECT path FROM image_location").fetchone()[0], str(original))

    def test_existing_import_roots_are_loaded_once_without_recreating_removed_entries(self):
        self.queue.enqueue(str(self.directory / "Older folder"))
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("DROP TABLE import_source_file")
            conn.execute("DROP TABLE import_source")
        schema.init_db(scan_sources=False)
        old = self.sources.list()[0]
        self.assertEqual(old["folder_path"], str(self.directory / "Older folder"))
        self.assertFalse(old["auto_scan"])
        self.sources.remove(old["id"])
        schema.init_db(scan_sources=False)
        self.assertEqual(self.sources.list(), [])

    def test_library_token_rejects_stale_dialog(self):
        with patch("backend.api.import_sources.get_library_epoch", return_value="current"):
            with self.assertRaises(HTTPException) as stale:
                with _edit("previous"):
                    self.fail("A stale dialog could mutate the source registry")
            self.assertEqual(stale.exception.status_code, 409)
