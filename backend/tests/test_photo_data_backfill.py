import hashlib
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from backend.db import schema
from backend.services import photo_data_backfill as repair
from backend.services.photo_identity import file_identity


class PhotoDataBackfillTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        database = patch.object(schema, "DB_PATH", str(self.root / "library.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        schema.init_db(scan_sources=False)
        self.generation = 1
        self.notifications = []
        self.worker = repair.PhotoDataBackfill(
            generation=self._generation,
            write_lock=threading.RLock(),
            on_change=self.notifications.append,
        )

    def _generation(self, expected=None):
        if expected is not None and expected != self.generation:
            raise RuntimeError("Library changed")
        return self.generation

    def _photo(self, name, color="red", orientation=1):
        path = self.root / name
        image = Image.new("RGB", (95, 50), color)
        exif = image.getexif()
        exif[274] = orientation
        image.save(path, exif=exif)
        return path

    def _seed(self, image_id, path, *, anchor=False, digest=None, ready=True):
        identity = file_identity(path.stat()) if anchor else (None,) * 5
        with closing(schema.get_conn()) as conn, conn:
            conn.execute(
                """
                INSERT INTO image(id, path, directory, filename, content_hash, processed_at, captured_at, latitude)
                VALUES (?, ?, ?, ?, ?, ?, '2019-03-16T00:00:00', 42.0)
            """,
                (image_id, str(path), str(self.root), path.name, digest, "imported" if ready else None),
            )
            return self._location(conn, image_id, path, identity=identity)

    def _location(self, conn, image_id, path, *, identity=(None,) * 5, digest=None):
        device, inode, size, modified, ctime = identity
        return conn.execute(
            """
            INSERT INTO image_location(image_id, path, directory, filename, content_hash,
                                       file_device, file_inode, file_size, modified_at_ns, file_changed_at_ns)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (image_id, str(path), str(self.root), path.name, digest, device, inode, size, modified, ctime),
        ).lastrowid

    def _process(self, row):
        data, outcome = repair._photo_data(row, threading.Event())
        self.assertTrue(self.worker._commit(row, data, outcome, self.generation))
        return outcome

    def _row(self, location_id):
        return next(row for row in self.worker._pending(0) if row["location_id"] == location_id)

    def test_hashless_ready_photo_with_saved_identity_is_repaired_without_changing_assignments(self):
        source = self._photo("legacy.jpg", orientation=6)
        loc_id = self._seed(8, source, anchor=True)
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("INSERT INTO person(id, name) VALUES (10, 'Anna')")
            conn.execute("INSERT INTO cluster(id, person_id) VALUES (4, 10)")
            conn.execute("INSERT INTO face(id, image_id, cluster_id, is_manual) VALUES (12, 8, 4, 1)")
            conn.execute("""
                INSERT INTO album(id, name, cover_image_id, created_at, updated_at)
                VALUES ('a', 'Album', 8, 'start', 'start')
            """)
            conn.execute("INSERT INTO album_photo(album_id, image_id, position) VALUES ('a', 8, 1)")
        self.assertEqual(self._process(self._row(loc_id)), "verified")
        self.assertEqual(self.worker._pending(0), [])
        with closing(schema.get_conn()) as conn:
            self.assertEqual(
                tuple(
                    conn.execute("""
                SELECT content_hash, raw_width, raw_height, exif_orientation,
                       latitude, captured_at, processed_at FROM image WHERE id = 8
            """).fetchone()
                ),
                (hashlib.sha256(source.read_bytes()).hexdigest(), 95, 50, 6, 42, "2019-03-16T00:00:00", "imported"),
            )
            self.assertEqual(
                tuple(conn.execute("SELECT id, image_id, cluster_id, is_manual FROM face").fetchone()), (12, 8, 4, 1)
            )
            self.assertEqual(conn.execute("SELECT image_id FROM album_photo").fetchone()[0], 8)
            self.assertTrue(conn.execute("SELECT created_at FROM image_location").fetchone()[0])
            self.assertTrue(conn.execute("SELECT visual_hash FROM image").fetchone()[0])
        self.assertEqual(self.notifications, [8])

    def test_independent_alias_hash_is_verified_without_changing_primary_photo_geometry(self):
        original = self._photo("primary.jpg", orientation=6)
        alias = self._photo("alias.jpg", color="blue")
        original_digest = hashlib.sha256(original.read_bytes()).hexdigest()
        alias_digest = hashlib.sha256(alias.read_bytes()).hexdigest()
        primary_id = self._seed(1, original, digest=original_digest)
        with closing(schema.get_conn()) as conn, conn:
            alias_id = self._location(conn, 1, alias, digest=alias_digest)
        self.assertEqual(self._process(self._row(alias_id)), "verified")
        with closing(schema.get_conn()) as conn:
            self.assertEqual(
                tuple(conn.execute("SELECT content_hash, raw_width, visual_hash FROM image").fetchone()),
                (original_digest, None, None),
            )
            self.assertEqual(
                conn.execute("SELECT content_hash FROM image_location WHERE id = ?", (alias_id,)).fetchone()[0],
                alias_digest,
            )
        self.assertEqual(self._process(self._row(primary_id)), "verified")
        with closing(schema.get_conn()) as conn:
            self.assertEqual(conn.execute("SELECT exif_orientation FROM image").fetchone()[0], 6)

    def test_duplicate_unverified_replaced_and_unprocessed_sources_are_not_adopted(self):
        known = self._photo("known.jpg")
        duplicate = self.root / "duplicate.jpg"
        duplicate.write_bytes(known.read_bytes())
        self._seed(1, known, digest=hashlib.sha256(known.read_bytes()).hexdigest())
        duplicate_id = self._seed(2, duplicate, anchor=True)
        uncertain_id = self._seed(3, self._photo("uncertain.jpg"))
        replaced = self._photo("replaced.jpg")
        replaced_id = self._seed(4, replaced, anchor=True)
        new_file = self._photo("replacement.jpg", color="blue")
        new_file.replace(replaced)
        self._seed(5, self._photo("unprocessed.jpg"), anchor=True, ready=False)
        self.assertEqual(self._process(self._row(duplicate_id)), "verified")
        self.assertEqual(self._process(self._row(uncertain_id)), "unverified")
        self.assertEqual(self._process(self._row(replaced_id)), "changed")
        self.assertEqual([row["image_id"] for row in self.worker._pending(0)], [1])
        with closing(schema.get_conn()) as conn:
            self.assertEqual(
                [tuple(row) for row in conn.execute("SELECT id, content_hash FROM image WHERE id>1")],
                [(2, None), (3, None), (4, None), (5, None)],
            )

    def test_unavailable_retry_and_generation_or_row_change_reject_stale_publication(self):
        source = self._photo("offline.jpg")
        loc_id = self._seed(1, source, digest=hashlib.sha256(source.read_bytes()).hexdigest())
        moved = self.root / "away.jpg"
        source.rename(moved)
        self.assertEqual(self._process(self._row(loc_id)), "unavailable")
        self.assertEqual(self.worker._pending(0), [])
        moved.rename(source)
        row = self.worker._pending(0, retry_unavailable=True)[0]
        data, outcome = repair._photo_data(row, threading.Event())
        self.assertEqual(outcome, "verified")
        self.generation += 1
        with self.assertRaisesRegex(RuntimeError, "Library changed"):
            self.worker._commit(row, data, outcome, 1)
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("UPDATE image SET raw_width = 77 WHERE id = 1")
        self.assertTrue(self.worker._commit(row, data, outcome, self.generation))
        with closing(schema.get_conn()) as conn:
            self.assertEqual(tuple(conn.execute("SELECT raw_width, visual_hash FROM image").fetchone()), (77, None))
        self.assertEqual(self.notifications, [])

    def test_wake_retries_disabled_rows_without_stalling_keys_on_a_missing_path(self):
        missing = self._photo("missing.jpg")
        self._seed(1, missing, digest=hashlib.sha256(missing.read_bytes()).hexdigest())
        missing.unlink()
        offline_paths = []
        self.worker._on_unavailable = offline_paths.append
        original_wait = self.worker._wait

        def stop_after_sweep(wait):
            if wait == 60:
                self.worker.request_stop()
            else:
                original_wait(wait)

        with patch.object(self.worker, "_wait", stop_after_sweep), patch.object(repair, "_BATCH_SIZE", 1):
            self.worker.wake()
            self.worker._run()
        self.assertEqual(offline_paths, [str(missing)])
