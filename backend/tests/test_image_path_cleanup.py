import os
import sqlite3
import stat
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from backend.db import schema
from backend.services.filesystem_paths import stored_path
from backend.services.image_path_cleanup import CleanupBusy, CleanupReviewChanged, ImagePathCleanup
from backend.services.image_listing import _descendant_filter
from backend.services.scoped_image_path_cleanup import FolderCleanupScope


class FolderDescendantFilterTest(unittest.TestCase):
    def test_windows_parent_matches_descendants_with_special_characters(self):
        folder = r"C:\Family Photos\100%_Best"
        conditions, params = _descendant_filter([folder])
        self.assertEqual(len(conditions), 1)

        conn = sqlite3.connect(":memory:")
        try:
            matches = conn.execute(
                f"SELECT {conditions[0]} FROM (SELECT ? AS directory) location",
                (*params, r"C:\Family Photos\100%_Best\2026\photo.jpg"),
            ).fetchone()[0]
            sibling_matches = conn.execute(
                f"SELECT {conditions[0]} FROM (SELECT ? AS directory) location",
                (*params, r"C:\Family Photos\1000_Best\photo.jpg"),
            ).fetchone()[0]
        finally:
            conn.close()

        self.assertEqual(matches, 1)
        self.assertEqual(sibling_matches, 0)


class ImagePathCleanupTest(unittest.TestCase):
    def finish_task(self, cleanup, reason, **options):
        cleanup.start(reason, **options)
        worker = cleanup._worker
        if worker is not None:
            worker.join(3)
            self.assertFalse(worker.is_alive())
        state = cleanup.snapshot()
        self.assertIn(state["status"], ("completed", "failed"))
        return state

    def scoped_library(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name) / "Photos"
        root.mkdir()
        db = patch.object(schema, "DB_PATH", str(root.parent / "test.sqlite"))
        db.start()
        self.addCleanup(db.stop)
        schema.init_db(scan_sources=False)
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("INSERT INTO import_source(id, folder_path) VALUES ('source', ?)", (str(root),))
        cleanup = ImagePathCleanup(is_idle=lambda: True, check_delay_seconds=0)
        self.addCleanup(cleanup.stop)
        return root, cleanup

    @staticmethod
    def seed_scoped_photo(conn, path, device, image_id=None):
        if image_id is None:
            image_id = conn.execute(
                "INSERT INTO image(path, directory, filename) VALUES (?, ?, ?)",
                (str(path), str(path.parent), path.name),
            ).lastrowid
        conn.execute(
            "INSERT INTO image_location(image_id, path, directory, filename, file_device) VALUES (?, ?, ?, ?, ?)",
            (image_id, str(path), str(path.parent), path.name, device),
        )
        return image_id

    def test_scoped_cleanup_of_deleted_branch_keeps_sibling_and_other_location(self):
        root, cleanup = self.scoped_library()
        duplicate = root / "2024" / "Trip" / "deep" / "with-copy.jpg"
        deleted = root / "2024" / "Trip" / "missing.jpg"
        sibling = root / "2024" / "Trip-previous" / "missing.jpg"
        copy = root / "copy.jpg"
        copy.write_bytes(b"not removed")
        with closing(schema.get_conn()) as conn, conn:
            device = root.stat().st_dev
            retained_id = self.seed_scoped_photo(conn, duplicate, device)
            self.seed_scoped_photo(conn, copy, device, retained_id)
            self.seed_scoped_photo(conn, deleted, device)
            self.seed_scoped_photo(conn, sibling, device)
            retained_cluster = conn.execute("INSERT INTO cluster DEFAULT VALUES").lastrowid
            conn.execute("INSERT INTO face(image_id, cluster_id) VALUES (?, ?)", (retained_id, retained_cluster))
            unrelated_empty_cluster = conn.execute("INSERT INTO cluster DEFAULT VALUES").lastrowid
        scope = FolderCleanupScope.resolve("source", "library", "2024/Trip")
        result = self.finish_task(cleanup, "manual_review", generation=1, scope=scope)
        review = result["review"]
        self.assertEqual((result["scanned_paths"], review["paths"], review["photos"], review["faces"]), (2, 2, 1, 0))
        self.assertIsNone(result["last_check"], "a scoped review must not replace the global check")

        with self.assertRaises(CleanupReviewChanged):
            cleanup.start("manual", generation=1, review_token=review["token"])
        other = FolderCleanupScope.resolve("source", "library", "2024")
        with self.assertRaises(CleanupReviewChanged):
            cleanup.start("manual", generation=1, review_token=review["token"], scope=other)

        result = self.finish_task(cleanup, "manual", generation=1, review_token=review["token"], scope=scope)
        self.assertEqual((result["removed_paths"], result["removed_images"]), (2, 1))
        with closing(schema.get_conn()) as conn:
            self.assertEqual(
                {row[0] for row in conn.execute("SELECT path FROM image_location")}, {str(copy), str(sibling)}
            )
            self.assertEqual(
                conn.execute("SELECT path FROM image WHERE id = ?", (retained_id,)).fetchone()[0], str(copy)
            )
            self.assertEqual(
                conn.execute("SELECT cluster_id FROM face WHERE image_id = ?", (retained_id,)).fetchone()[0],
                retained_cluster,
            )
            self.assertIsNotNone(
                conn.execute("SELECT 1 FROM cluster WHERE id = ?", (unrelated_empty_cluster,)).fetchone()
            )
        self.assertTrue(copy.is_file())

    def test_scoped_cleanup_rejects_moved_registry_source_and_offline_root(self):
        root, cleanup = self.scoped_library()
        missing = root / "gone" / "photo.jpg"
        with closing(schema.get_conn()) as conn, conn:
            self.seed_scoped_photo(conn, missing, root.stat().st_dev)
        scope = FolderCleanupScope.resolve("source", "library", "")
        review = self.finish_task(cleanup, "manual_review", generation=1, scope=scope)["review"]
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("UPDATE import_source SET revision = revision + 1 WHERE id = 'source'")
        new_scope = FolderCleanupScope.resolve("source", "library", "")
        with self.assertRaises(CleanupReviewChanged):
            cleanup.start("manual", generation=1, review_token=review["token"], scope=new_scope)

        review = self.finish_task(cleanup, "manual_review", generation=1, scope=new_scope)["review"]
        root.rename(root.with_name("Offline"))
        result = self.finish_task(cleanup, "manual", generation=1, review_token=review["token"], scope=new_scope)
        self.assertEqual(result["status"], "failed")
        self.assertIn("nicht erreichbar", result["error"])
        with closing(schema.get_conn()) as conn:
            self.assertEqual(conn.execute("SELECT path FROM image_location").fetchone()[0], str(missing))

    def test_scoped_cleanup_skips_a_missing_nested_mount_but_keeps_checks_in_sibling_branches(self):
        root, cleanup = self.scoped_library()
        mounted = root / "Trip" / "USB"
        with closing(schema.get_conn()) as conn, conn:
            self.seed_scoped_photo(conn, mounted / "offline.jpg", root.stat().st_dev)
            self.seed_scoped_photo(conn, root / "Trip" / "missing.jpg", root.stat().st_dev)
            conn.execute("INSERT INTO photo_source_mount(path) VALUES (?)", (str(mounted),))
        scope = FolderCleanupScope.resolve("source", "library", "Trip")
        with patch("backend.services.source_availability._linux_mountpoints", return_value=set()):
            result = self.finish_task(cleanup, "manual_review", generation=1, scope=scope)
            self.assertEqual(result["review"]["paths"], 1)
            self.finish_task(cleanup, "manual", generation=1, scope=scope, review_token=result["review"]["token"])
        with closing(schema.get_conn()) as conn:
            self.assertEqual(
                [row[0] for row in conn.execute("SELECT path FROM image_location")], [str(mounted / "offline.jpg")]
            )

    def test_scoped_cleanup_does_not_trust_a_present_same_device_nested_mount(self):
        root, cleanup = self.scoped_library()
        mounted = root / "Trip" / "USB"
        mounted.mkdir(parents=True)
        with closing(schema.get_conn()) as conn, conn:
            self.seed_scoped_photo(conn, mounted / "possibly-on-another-bind.jpg", root.stat().st_dev)
            conn.execute("INSERT INTO photo_source_mount(path) VALUES (?)", (str(mounted),))
        scope = FolderCleanupScope.resolve("source", "library", "Trip")
        with patch("backend.services.source_availability._linux_mountpoints", return_value={str(mounted)}):
            result = self.finish_task(cleanup, "manual_review", generation=1, scope=scope)
        self.assertEqual((result["scanned_paths"], result["review"]["paths"]), (1, 0))

    def test_scoped_cleanup_does_not_follow_dangling_links_or_reparse_directories(self):
        root, cleanup = self.scoped_library()
        dangling = root / "Dangling"
        try:
            dangling.symlink_to(root / "not-mounted", target_is_directory=True)
        except OSError as error:
            self.skipTest(f"Cannot create a directory link on this system: {error}")
        junction = root / "Junction"
        junction.mkdir()
        device = root.stat().st_dev
        with closing(schema.get_conn()) as conn, conn:
            for path in (dangling / "a.jpg", junction / "b.jpg", root / "Ordinary missing" / "c.jpg"):
                self.seed_scoped_photo(conn, path, device)
        scope = FolderCleanupScope.resolve("source", "library", "")
        real_lstat = os.lstat

        def reparse_lstat(path, *args, **kwargs):
            info = real_lstat(path, *args, **kwargs)
            if Path(stored_path(path)) == junction:
                return SimpleNamespace(
                    st_mode=info.st_mode, st_dev=info.st_dev, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT
                )
            return info

        with patch("backend.services.scoped_image_path_cleanup.os.lstat", side_effect=reparse_lstat):
            review = self.finish_task(cleanup, "manual_review", generation=1, scope=scope)["review"]
            self.assertEqual(review["paths"], 1)
            self.finish_task(cleanup, "manual", generation=1, scope=scope, review_token=review["token"])
        with closing(schema.get_conn()) as conn:
            remaining = {row[0] for row in conn.execute("SELECT path FROM image_location")}
        self.assertEqual(remaining, {str(dangling / "a.jpg"), str(junction / "b.jpg")})

    def test_scoped_removal_expires_the_review_without_waiting_for_a_busy_writer(self):
        root, cleanup = self.scoped_library()
        path = root / "temporarily-absent.jpg"
        with closing(schema.get_conn()) as conn, conn:
            self.seed_scoped_photo(conn, path, root.stat().st_dev)
        scope = FolderCleanupScope.resolve("source", "library", "")
        review = self.finish_task(cleanup, "manual_review", generation=1, scope=scope)["review"]
        with closing(schema.get_conn()) as writer:
            writer.execute("BEGIN IMMEDIATE")
            result = self.finish_task(cleanup, "manual", generation=1, scope=scope, review_token=review["token"])
            self.assertEqual(result["status"], "failed")
            self.assertIn("erneut", result["error"])
            path.touch()
        with closing(schema.get_conn()) as conn:
            self.assertEqual(conn.execute("SELECT path FROM image_location").fetchone()[0], str(path))

    def test_scoped_and_global_reviews_do_not_reuse_each_others_active_work(self):
        root, cleanup = self.scoped_library()
        ready = threading.Event()
        cleanup._is_idle = ready.is_set
        scope = FolderCleanupScope.resolve("source", "library", "")
        first = cleanup.start("manual_review", generation=1, scope=scope)
        self.assertEqual(cleanup.start("manual_review", generation=1, scope=scope), first)
        with self.assertRaises(CleanupBusy):
            cleanup.start("manual_review", generation=1)
        worker = cleanup._worker
        ready.set()
        worker.join(3)
        self.assertFalse(worker.is_alive())
        ready.clear()
        cleanup.start("manual_review", generation=1)
        with self.assertRaises(CleanupBusy):
            cleanup.start("manual_review", generation=1, scope=scope)

    def test_startup_only_counts_unavailable_paths_and_manual_keeps_offline_volumes(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            offline = root / "external-drive" / "photo.jpg"
            deleted = root / "deleted.jpg"
            with patch.object(schema, "DB_PATH", str(root / "database.sqlite")):
                schema.init_db()
                conn = schema.get_conn()
                person = conn.execute("INSERT INTO person(name) VALUES ('Known person')").lastrowid
                cluster = conn.execute("INSERT INTO cluster(person_id) VALUES (?)", (person,)).lastrowid
                for path in (offline, deleted):
                    image_id = conn.execute(
                        "INSERT INTO image(path, directory, filename) VALUES (?, ?, ?)",
                        (str(path), str(path.parent), path.name),
                    ).lastrowid
                    conn.execute(
                        "INSERT INTO image_location(image_id, path, directory, filename) VALUES (?, ?, ?, ?)",
                        (image_id, str(path), str(path.parent), path.name),
                    )
                    conn.execute("INSERT INTO face(image_id, cluster_id) VALUES (?, ?)", (image_id, cluster))
                conn.commit()
                conn.close()

                cleanup = ImagePathCleanup(is_idle=lambda: True, check_delay_seconds=0)
                self.assertEqual(
                    self.finish_task(cleanup, "startup")["last_check"]["unavailable_paths"],
                    2,
                )
                with self.assertRaises(CleanupReviewChanged):
                    cleanup.start("manual", generation=1)
                checked = self.finish_task(cleanup, "manual_review", generation=1)
                review = checked["review"]
                self.assertEqual(checked["removed_paths"], 0)
                self.assertEqual(review["paths"], 1)
                self.assertEqual(review["photos"], 1)
                self.assertEqual(review["faces"], 1)
                self.assertEqual(review["assignments"], 1)

                with self.assertRaises(CleanupReviewChanged):
                    cleanup.start("manual", generation=2, review_token=review["token"])
                applied = self.finish_task(cleanup, "manual", generation=1, review_token=review["token"])
                self.assertEqual(applied["removed_paths"], 1)
                with self.assertRaises(CleanupReviewChanged):
                    cleanup.start("manual", generation=1, review_token=review["token"])
                conn = schema.get_conn()
                rows = conn.execute(
                    "SELECT image.path, face.cluster_id FROM image JOIN face ON face.image_id = image.id"
                ).fetchall()
                conn.close()
                self.assertEqual(dict(rows), {str(offline): cluster})
                self.assertTrue(cleanup.stop())

    def test_resume_after_stop_timeout_waits_for_existing_worker(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            photo = root / "photo.jpg"
            with patch.object(schema, "DB_PATH", str(root / "database.sqlite")):
                schema.init_db()
                conn = schema.get_conn()
                image_id = conn.execute(
                    "INSERT INTO image(path, directory, filename) VALUES (?, ?, ?)",
                    (str(photo), str(root), photo.name),
                ).lastrowid
                conn.execute(
                    "INSERT INTO image_location(image_id, path, directory, filename) VALUES (?, ?, ?, ?)",
                    (image_id, str(photo), str(root), photo.name),
                )
                conn.commit()
                conn.close()

                entered, release = threading.Event(), threading.Event()

                def slow_path_check(_path):
                    entered.set()
                    release.wait(2)
                    return False

                noticed_idle = threading.Event()
                cleanup = ImagePathCleanup(
                    is_idle=lambda: True,
                    on_change=lambda state: noticed_idle.set() if state["status"] == "idle" else None,
                    check_delay_seconds=0,
                )
                with patch("backend.services.image_path_cleanup.os.path.isfile", side_effect=slow_path_check):
                    cleanup.start("manual_check")
                    worker = cleanup._worker
                    try:
                        self.assertTrue(entered.wait(1))
                        self.assertFalse(cleanup.stop(timeout=0))
                        cleanup.resume()
                        self.assertTrue(cleanup._stop_event.is_set())
                    finally:
                        release.set()
                        worker.join(2)
                self.assertFalse(worker.is_alive())
                self.assertFalse(cleanup._stop_event.is_set())
                self.assertTrue(noticed_idle.is_set())
                self.assertEqual(cleanup.snapshot()["status"], "idle")
                self.assertEqual(cleanup.snapshot()["removed_paths"], 0)

    def test_preview_rejects_changed_album_membership_and_newly_missing_path_is_not_removed(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            missing = root / "missing.jpg"
            newly_missing = root / "other.jpg"
            newly_missing.write_bytes(b"still available")
            with patch.object(schema, "DB_PATH", str(root / "database.sqlite")):
                schema.init_db()
                conn = schema.get_conn()
                try:
                    image_ids = []
                    for path in (missing, newly_missing):
                        image = conn.execute(
                            "INSERT INTO image(path, directory, filename) VALUES (?, ?, ?)",
                            (str(path), str(root), path.name),
                        ).lastrowid
                        image_ids.append(image)
                        conn.execute(
                            "INSERT INTO image_location(image_id, path, directory, filename) VALUES (?, ?, ?, ?)",
                            (image, str(path), str(root), path.name),
                        )
                    conn.executemany(
                        """INSERT INTO album(id, name, created_at, updated_at) VALUES (?, ?, 'now', 'now')""",
                        [("a", "One"), ("b", "Two")],
                    )
                    conn.execute(
                        "INSERT INTO album_photo(album_id, image_id, position) VALUES ('a', ?, 1)",
                        (image_ids[0],),
                    )
                    conn.commit()
                    cleanup = ImagePathCleanup(is_idle=lambda: True, check_delay_seconds=0)
                    initial = self.finish_task(cleanup, "manual_review", generation=1)
                    self.assertEqual(initial["review"]["album_memberships"], 1)
                    conn.execute("UPDATE album_photo SET album_id = 'b'")
                    conn.commit()
                    stale = self.finish_task(cleanup, "manual", generation=1, review_token=initial["review"]["token"])
                    self.assertEqual(stale["status"], "failed")
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM image_location").fetchone()[0], 2)
                    latest = self.finish_task(cleanup, "manual_review", generation=1)
                    newly_missing.unlink()
                    result = self.finish_task(cleanup, "manual", generation=1, review_token=latest["review"]["token"])
                    self.assertEqual(result["removed_images"], 1)
                    self.assertEqual(conn.execute("SELECT image_id FROM image_location").fetchone()[0], image_ids[1])
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM album_photo").fetchone()[0], 0)
                finally:
                    conn.close()

    def test_available_path_since_preview_prevents_any_removal(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            candidates = [root / "restored.jpg", root / "still-missing.jpg"]
            with patch.object(schema, "DB_PATH", str(root / "database.sqlite")):
                schema.init_db()
                conn = schema.get_conn()
                try:
                    for path in candidates:
                        image = conn.execute(
                            "INSERT INTO image(path, directory, filename) VALUES (?, ?, ?)",
                            (str(path), str(root), path.name),
                        ).lastrowid
                        conn.execute(
                            "INSERT INTO image_location(image_id, path, directory, filename) VALUES (?, ?, ?, ?)",
                            (image, str(path), str(root), path.name),
                        )
                    conn.commit()
                    cleanup = ImagePathCleanup(is_idle=lambda: True, check_delay_seconds=0)
                    review = self.finish_task(cleanup, "manual_review", generation=1)["review"]
                    self.assertEqual(review["photos"], 2)
                    candidates[0].write_bytes(b"restored")
                    result = self.finish_task(cleanup, "manual", generation=1, review_token=review["token"])
                    self.assertEqual(result["status"], "failed")
                    self.assertEqual(result["removed_images"], 0)
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM image_location").fetchone()[0], 2)
                finally:
                    conn.close()

    def test_removes_missing_locations_and_images_without_locations(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            db_path = root / "database.sqlite"
            available = root / "available.jpg"
            available.write_bytes(b"image")
            missing_duplicate = root / "missing duplicate.jpg"
            missing_only = root / "missing-only.jpg"

            with (
                patch.object(schema, "DB_PATH", str(db_path)),
                patch("backend.services.image_path_cleanup.get_conn", schema.get_conn),
            ):
                schema.init_db()
                conn = schema.get_conn()
                first_id = conn.execute(
                    """
                    INSERT INTO image(path, directory, filename, processed_at)
                    VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                    """,
                    (str(missing_duplicate), str(root), missing_duplicate.name),
                ).lastrowid
                second_id = conn.execute(
                    """
                    INSERT INTO image(path, directory, filename, processed_at)
                    VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                    """,
                    (str(missing_only), str(root), missing_only.name),
                ).lastrowid
                conn.executemany(
                    """
                    INSERT INTO image_location(image_id, path, directory, filename)
                    VALUES (?, ?, ?, ?)
                    """,
                    [
                        (first_id, str(missing_duplicate), str(root), missing_duplicate.name),
                        (first_id, str(available), str(root), available.name),
                        (second_id, str(missing_only), str(root), missing_only.name),
                    ],
                )
                conn.commit()
                conn.close()

                cleanup = ImagePathCleanup(is_idle=lambda: True, check_delay_seconds=0)
                review = self.finish_task(cleanup, "manual_review", generation=1)["review"]
                self.assertEqual((review["paths"], review["photos"]), (2, 1))
                result = self.finish_task(cleanup, "manual", generation=1, review_token=review["token"])
                self.assertEqual((result["removed_paths"], result["removed_images"]), (2, 1))
                conn = schema.get_conn()
                remaining = conn.execute("SELECT path FROM image_location ORDER BY path").fetchall()
                canonical = conn.execute("SELECT path FROM image WHERE id = ?", (first_id,)).fetchone()["path"]
                removed = conn.execute("SELECT 1 FROM image WHERE id = ?", (second_id,)).fetchone()
                conn.close()

                self.assertEqual([row["path"] for row in remaining], [str(available)])
                self.assertEqual(canonical, str(available))
                self.assertIsNone(removed)

    def test_rechecks_a_path_before_deleting_it(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            db_path = root / "database.sqlite"
            restored = root / "restored.jpg"
            restored.write_bytes(b"back")

            with (
                patch.object(schema, "DB_PATH", str(db_path)),
                patch("backend.services.image_path_cleanup.get_conn", schema.get_conn),
            ):
                schema.init_db()
                conn = schema.get_conn()
                image_id = conn.execute(
                    """
                    INSERT INTO image(path, directory, filename, processed_at)
                    VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                    """,
                    (str(restored), str(root), restored.name),
                ).lastrowid
                conn.execute(
                    """
                    INSERT INTO image_location(image_id, path, directory, filename)
                    VALUES (?, ?, ?, ?)
                    """,
                    (image_id, str(restored), str(root), restored.name),
                )
                conn.commit()
                conn.close()

                cleanup = ImagePathCleanup(is_idle=lambda: True, check_delay_seconds=0)
                review = self.finish_task(cleanup, "manual_review", generation=1)["review"]
                self.assertEqual(review["paths"], 0)

    def test_empty_directory_on_replaced_device_does_not_remove_location(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            path = root / "empty-mount" / "photo.jpg"
            path.parent.mkdir()
            with patch.object(schema, "DB_PATH", str(root / "database.sqlite")):
                schema.init_db()
                conn = schema.get_conn()
                image_id = conn.execute(
                    "INSERT INTO image(path, directory, filename) VALUES (?, ?, ?)",
                    (str(path), str(path.parent), path.name),
                ).lastrowid
                conn.execute(
                    """INSERT INTO image_location(image_id, path, directory, filename, file_device)
                       VALUES (?, ?, ?, ?, ?)""",
                    (image_id, str(path), str(path.parent), path.name, path.parent.stat().st_dev + 1),
                )
                conn.commit()
                conn.close()

                cleanup = ImagePathCleanup(is_idle=lambda: True, check_delay_seconds=0)
                review = self.finish_task(cleanup, "manual_review", generation=1)["review"]
                self.assertEqual(review["paths"], 0)

    def test_cleanup_protects_lost_nested_mount_on_the_same_device(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            bind = root / "archive"
            bind.mkdir()
            path = bind / "original.jpg"
            with (
                patch.object(schema, "DB_PATH", str(root / "database.sqlite")),
                patch("backend.services.source_availability._linux_mountpoints", return_value=set()),
            ):
                schema.init_db(scan_sources=False)
                with schema.get_conn() as conn:
                    image_id = conn.execute(
                        "INSERT INTO image(path, directory, filename) VALUES (?, ?, ?)",
                        (str(path), str(bind), path.name),
                    ).lastrowid
                    conn.execute(
                        "INSERT INTO image_location(image_id, path, directory, filename, file_device) VALUES (?, ?, ?, ?, ?)",
                        (image_id, str(path), str(bind), path.name, bind.stat().st_dev),
                    )
                    conn.execute("INSERT INTO photo_source_mount(path) VALUES (?)", (str(bind),))
                conn.close()
                cleanup = ImagePathCleanup(is_idle=lambda: True, check_delay_seconds=0)
                review = self.finish_task(cleanup, "manual_review", generation=1)["review"]
                self.assertEqual(review["paths"], 0)

    def test_no_writer_during_checks_and_changed_location_is_preserved(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            first = root / "moved.jpg"
            second = root / "deleted.jpg"
            with patch.object(schema, "DB_PATH", str(root / "database.sqlite")):
                schema.init_db()
                conn = schema.get_conn()
                for path in (first, second):
                    image_id = conn.execute(
                        "INSERT INTO image(path, directory, filename) VALUES (?, ?, ?)",
                        (str(path), str(root), path.name),
                    ).lastrowid
                    conn.execute(
                        """INSERT INTO image_location(image_id, path, directory, filename, modified_at_ns)
                           VALUES (?, ?, ?, ?, 1)""",
                        (image_id, str(path), str(root), path.name),
                    )
                conn.commit()
                conn.close()

                def check_path(value, _device):
                    if value == str(second):
                        writer = schema.get_conn()
                        try:
                            writer.execute("PRAGMA busy_timeout = 0")
                            writer.execute(
                                "UPDATE image_location SET modified_at_ns = 2 WHERE path = ?",
                                (str(first),),
                            )
                            writer.commit()
                        finally:
                            writer.close()
                    return True

                cleanup = ImagePathCleanup(is_idle=lambda: True, check_delay_seconds=0)
                review = self.finish_task(cleanup, "manual_review", generation=1)["review"]
                self.assertEqual(review["paths"], 2)
                with patch("backend.services.image_path_cleanup.is_confirmed_missing", side_effect=check_path):
                    result = self.finish_task(cleanup, "manual", generation=1, review_token=review["token"])
                self.assertEqual(result["status"], "failed")
                self.assertEqual(result["removed_paths"], 0)


if __name__ == "__main__":
    unittest.main()
