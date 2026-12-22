import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from backend.db import schema
from backend.services import photo_index_changes as changes


class PhotoIndexChangesTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        database = patch.object(schema, "DB_PATH", str(Path(directory.name) / "library.sqlite"))
        database.start()
        self.addCleanup(database.stop)

    @staticmethod
    def image(conn, image_id):
        return conn.execute(
            """
            INSERT INTO image (id, path, directory, filename, content_hash, processed_at)
            VALUES (?, ?, '/photos', 'photo.jpg', ?, NULL)
        """,
            (image_id, f"/photos/{image_id}.jpg", f"hash-{image_id}"),
        )

    def test_existing_library_starts_a_durable_new_epoch_without_enqueuing_old_photos(self):
        with patch.object(schema, "initialize_photo_index_changes"):
            schema.init_db(scan_sources=False)
            with closing(schema.get_conn()) as conn, conn:
                self.image(conn, 1)
                self.assertIsNone(changes.read_state(conn))

        schema.init_db(scan_sources=False)
        with closing(schema.get_conn()) as conn, conn:
            epoch, floor, last = changes.read_state(conn)
            self.assertEqual(len(epoch), 32)
            self.assertEqual((floor, last), (0, 0))
            self.assertEqual(changes.read_changes(conn, 0, last, 16), ())
            self.assertEqual(conn.execute("SELECT id FROM image").fetchone()[0], 1)
            conn.execute("UPDATE image SET processed_at = 'done' WHERE id = 1")
        schema.init_db(scan_sources=False)
        with closing(schema.get_conn()) as conn:
            self.assertEqual(changes.read_state(conn), (epoch, 0, 1))
            self.assertEqual(changes.read_changes(conn, 0, 1, 16), ((1, 1),))

    def test_relevant_mutations_record_both_sides_of_location_move_and_deletion(self):
        schema.init_db(scan_sources=False)
        with closing(schema.get_conn()) as conn, conn:
            self.image(conn, 1)
            self.image(conn, 2)
            conn.execute("""
                INSERT INTO image_location (id, image_id, path, directory, filename)
                VALUES (1, 1, '/photos/1.jpg', '/photos', 'photo.jpg')
            """)
            _, _, before = changes.read_state(conn)
            conn.execute("UPDATE image SET filename = 'renamed.jpg', content_hash = content_hash WHERE id = 1")
            conn.execute("UPDATE image_location SET modified_at_ns = 42, path = path WHERE id = 1")
            self.assertEqual(changes.read_state(conn)[2], before)

            conn.execute("UPDATE image SET content_hash = 'new-hash', processed_at = 'done' WHERE id = 1")
            conn.execute("UPDATE image_location SET image_id = 2, path = '/photos/moved.jpg' WHERE id = 1")
            conn.execute("UPDATE image_location SET content_hash = 'verified' WHERE id = 1")
            conn.execute("DELETE FROM image_location WHERE id = 1")
            conn.execute("DELETE FROM image WHERE id = 2")
            _, floor, last = changes.read_state(conn)
            self.assertEqual(floor, 0)
            self.assertEqual(
                changes.read_changes(conn, before, last, 16), tuple(enumerate((1, 1, 2, 2, 2, 2), start=before + 1))
            )

    def test_rolled_back_photo_and_location_changes_are_invisible_to_other_readers(self):
        schema.init_db(scan_sources=False)
        with closing(schema.get_conn()) as writer, closing(schema.get_conn()) as reader:
            original = changes.read_state(reader)
            writer.execute("BEGIN")
            self.image(writer, 4)
            writer.execute("""
                INSERT INTO image_location (image_id, path, directory, filename)
                VALUES (4, '/photos/4.jpg', '/photos', 'photo.jpg')
            """)
            self.assertEqual(changes.read_state(writer)[2], original[2] + 2)
            self.assertEqual(changes.read_state(reader), original)
            writer.rollback()
            self.assertEqual(changes.read_state(reader), original)
            with writer:
                self.image(writer, 5)
            _, _, last = changes.read_state(reader)
            self.assertEqual(changes.read_changes(reader, original[2], last, 16), ((1, 5),))

    def test_retention_reports_a_gap_and_read_transaction_preserves_its_snapshot(self):
        with patch.multiple(changes, _RETAINED_CHANGES=8, _PRUNE_INTERVAL=4):
            schema.init_db(scan_sources=False)
        with closing(schema.get_conn()) as writer, closing(schema.get_conn()) as reader:
            with writer:
                for image_id in range(1, 7):
                    self.image(writer, image_id)
            reader.execute("BEGIN")
            epoch, floor, last = changes.read_state(reader)
            self.assertEqual((floor, last), (0, 6))
            with writer:
                for image_id in range(7, 18):
                    self.image(writer, image_id)
                    state = changes.read_state(writer)
                    self.assertLessEqual(state[2] - state[1], 8)
            self.assertEqual(changes.read_state(reader), (epoch, 0, 6))
            self.assertEqual(changes.read_changes(reader, 2, 6, 2), ((3, 3), (4, 4)))
            reader.commit()
            self.assertEqual(changes.read_state(reader), (epoch, 11, 17))
            self.assertEqual(changes.read_changes(reader, 11, 15, 2), ((12, 12), (13, 13)))
            self.assertEqual(changes.read_changes(reader, 13, 15, 16), ((14, 14), (15, 15)))

    def test_recreating_a_missing_trigger_retires_the_incomplete_epoch(self):
        schema.init_db(scan_sources=False)
        with closing(schema.get_conn()) as conn, conn:
            self.image(conn, 1)
            old_epoch, _, last = changes.read_state(conn)
            conn.execute("DROP TRIGGER photo_index_change_image_insert")
            self.image(conn, 2)
            self.assertEqual(changes.read_state(conn)[2], last)

        schema.init_db(scan_sources=False)
        with closing(schema.get_conn()) as conn, conn:
            epoch, floor, now = changes.read_state(conn)
            self.assertNotEqual(epoch, old_epoch)
            self.assertEqual(now, floor)
            self.assertGreaterEqual(now, last)
            self.image(conn, 3)
            self.assertEqual(changes.read_changes(conn, now, now + 1, 16), ((now + 1, 3),))

    def test_minimal_library_has_no_journal_and_invalid_pages_are_rejected(self):
        with closing(sqlite3.connect(":memory:")) as conn:
            self.assertIsNone(changes.read_state(conn))
            for args in ((0, 1, 0), (0, 1, 1025), (2, 1, 2), (False, 1, 2)):
                with self.subTest(args=args), self.assertRaises(ValueError):
                    changes.read_changes(conn, *args)
