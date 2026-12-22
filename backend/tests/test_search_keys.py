import re
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from backend.db import migrations, schema
from backend.services import image_listing
from backend.services import filename_rename, import_sources, storage
from backend.services.photo_identity import file_identity
from backend.services.pipeline import ImagePreparer, ImportProcessor
from backend.services.search_keys import (
    location_search_keys,
    path_search_key,
    photo_search_key,
    register_search_key_functions,
)
from backend.services.source_reconciliation import ObservedFile

# NFC "ü", decomposed "u" + U+0308, sharp s (casefolds to "ss"), uppercase, Windows paths.
MIXED_LOCATIONS = (
    "/photos/Müller/IMG_1.jpg",
    "/photos/Mu\u0308ller/IMG_2.jpg",
    "/photos/MÜLLER Familie/Straße.jpg",
    "/photos/STRASSE/photo.jpg",
    "/photos/plain/vacation.jpg",
    "C:\\Users\\Anna\\Pictures\\Müller\\Urlaub.jpg",
    "C:\\Users\\Anna\\Pictures\\Mu\u0308ller\\Straße 2.JPG",
    "D:\\Fotos\\2020\\Kind.jpg",
    "/photos/100%_sure/under_score.jpg",
)
SEARCHES = (
    "müller",
    "MÜLLER",
    "Mu\u0308ller",
    "strasse",
    "Straße",
    "urlaub",
    "pictures\\müller",
    "Pictures/Mu\u0308ller",
    "C:\\Users\\Anna",
    "/photos/plain",
    "2020/kind",
    "100%",
    "_",
    "nothing-matches",
    "jpg",
)


def split_windows_or_posix(path):
    normalized = path.replace("\\", "/")
    directory, _, filename = normalized.rpartition("/")
    return directory, filename


class SearchKeyFunctionTest(unittest.TestCase):
    def test_keys_normalize_unicode_case_and_separators(self):
        self.assertEqual(photo_search_key("Mu\u0308ller"), photo_search_key("MÜLLER"))
        self.assertEqual(photo_search_key("Straße"), "strasse")
        self.assertEqual(path_search_key("C:\\Users\\Müller\\a.JPG"), "c:/users/müller/a.jpg")
        self.assertEqual(location_search_keys("a\\B.jpg", "B.jpg"), ("b.jpg", "a/b.jpg"))
        self.assertIsNone(photo_search_key(None))
        self.assertIsNone(path_search_key(None))
        # storage keeps its historical private name for the same function
        self.assertIs(image_listing._photo_search_key, photo_search_key)


class MigrationTest(unittest.TestCase):
    def _legacy_connection(self):
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        conn.execute(
            "CREATE TABLE image_location (id INTEGER PRIMARY KEY, image_id INTEGER, path TEXT, directory TEXT, filename TEXT)"
        )
        for number, path in enumerate(MIXED_LOCATIONS, start=1):
            directory, filename = split_windows_or_posix(path)
            conn.execute(
                "INSERT INTO image_location VALUES (?, ?, ?, ?, ?)", (number, number, path, directory, filename)
            )
        conn.commit()
        return conn

    def test_step_four_follows_steps_two_and_three_unchanged(self):
        self.assertEqual([m.version for m in migrations.MIGRATIONS][:3], [2, 3, 4])
        self.assertGreaterEqual(migrations.SCHEMA_VERSION, 4)

    def test_backfill_uses_search_normalization_in_batches(self):
        conn = self._legacy_connection()
        with patch.object(migrations, "SEARCH_KEY_BACKFILL_BATCH", 2):
            migrations._add_photo_search_keys(conn)
        rows = conn.execute(
            "SELECT path, filename, search_filename_key, search_path_key FROM image_location"
        ).fetchall()
        self.assertEqual(len(rows), len(MIXED_LOCATIONS))
        for path, filename, filename_key, path_key in rows:
            self.assertEqual(filename_key, photo_search_key(filename))
            self.assertEqual(path_key, photo_search_key(path.replace("\\", "/")))
        by_path = {row[0]: row for row in rows}
        self.assertEqual(
            by_path["C:\\Users\\Anna\\Pictures\\Müller\\Urlaub.jpg"][3], "c:/users/anna/pictures/müller/urlaub.jpg"
        )
        self.assertEqual(by_path["/photos/Mu\u0308ller/IMG_2.jpg"][3], "/photos/müller/img_2.jpg")
        self.assertEqual(by_path["/photos/MÜLLER Familie/Straße.jpg"][2], "strasse.jpg")

    def test_step_is_repeatable_and_only_fills_missing_keys(self):
        conn = self._legacy_connection()
        migrations._add_photo_search_keys(conn)
        conn.execute("UPDATE image_location SET search_path_key = 'kept' WHERE id = 1")
        conn.execute("UPDATE image_location SET search_filename_key = NULL WHERE id = 2")
        migrations._add_photo_search_keys(conn)
        self.assertEqual(conn.execute("SELECT search_path_key FROM image_location WHERE id = 1").fetchone()[0], "kept")
        self.assertEqual(
            conn.execute("SELECT search_filename_key FROM image_location WHERE id = 2").fetchone()[0],
            "img_2.jpg",
        )

    def test_library_at_version_three_is_upgraded_with_keys(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        with patch.object(schema, "DB_PATH", str(Path(directory.name) / "database.sqlite")):
            schema.init_db(scan_sources=False)
            with closing(schema.get_conn()) as conn, conn:
                conn.execute("ALTER TABLE image_location DROP COLUMN search_filename_key")
                conn.execute("ALTER TABLE image_location DROP COLUMN search_path_key")
                for number, path in enumerate(MIXED_LOCATIONS, start=1):
                    folder, name = split_windows_or_posix(path)
                    conn.execute("INSERT INTO image(path, directory, filename) VALUES (?, ?, ?)", (path, folder, name))
                    conn.execute(
                        "INSERT INTO image_location(image_id, path, directory, filename) VALUES (?, ?, ?, ?)",
                        (number, path, folder, name),
                    )
                conn.execute("PRAGMA user_version = 3")
            schema.init_db(scan_sources=False)
            with closing(schema.get_conn()) as conn:
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], migrations.SCHEMA_VERSION)
                rows = conn.execute(
                    "SELECT path, filename, search_filename_key, search_path_key FROM image_location"
                ).fetchall()
                self.assertEqual(len(rows), len(MIXED_LOCATIONS))
                for row in rows:
                    self.assertEqual(row["search_filename_key"], photo_search_key(row["filename"]))
                    self.assertEqual(row["search_path_key"], path_search_key(row["path"]))


class LibraryTestCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        database = patch.object(schema, "DB_PATH", str(self.directory / "database.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        storage.app_cache.clear()
        self.addCleanup(storage.app_cache.clear)
        schema.init_db(scan_sources=False)

    def keys(self, conn, where="1 = 1", params=()):
        return {
            row["path"]: (row["search_filename_key"], row["search_path_key"])
            for row in conn.execute(
                f"SELECT path, search_filename_key, search_path_key FROM image_location WHERE {where}",
                params,
            )
        }

    def assert_keys_current(self, conn):
        rows = conn.execute(
            "SELECT path, filename, search_filename_key, search_path_key FROM image_location"
        ).fetchall()
        self.assertTrue(rows)
        for row in rows:
            self.assertEqual(
                (row["search_filename_key"], row["search_path_key"]),
                location_search_keys(row["path"], row["filename"]),
                row["path"],
            )

    def add_photo(self, conn, path, *, with_keys, active_face=True):
        folder, name = split_windows_or_posix(path)
        image_id = conn.execute(
            "INSERT INTO image(path, directory, filename) VALUES (?, ?, ?)", (path, folder, name)
        ).lastrowid
        if active_face:
            conn.execute("INSERT INTO face(image_id) VALUES (?)", (image_id,))
        keys = location_search_keys(path, name) if with_keys else (None, None)
        conn.execute(
            """INSERT INTO image_location(image_id, path, directory, filename, search_filename_key, search_path_key)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (image_id, path, folder, name, *keys),
        )
        return image_id


class WritePathKeyTest(LibraryTestCase):
    def _real_photo(self, relative):
        path = self.directory / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (8, 8), (200, 10, 10)).save(path)
        return path

    def test_import_attaching_a_location_sets_both_keys(self):
        original = self._real_photo("Müller/original.jpg")
        hashed = ImagePreparer.hash_image(original)
        with closing(schema.get_conn()) as conn, conn:
            image_id = conn.execute(
                "INSERT INTO image(path, directory, filename, content_hash, processed_at) VALUES (?, ?, ?, ?, 'x')",
                (str(original), str(original.parent), original.name, hashed.content_hash),
            ).lastrowid
            alternate = self.directory / "Mu\u0308ller Kopie" / "Straße.JPG"
            alternate.parent.mkdir()
            alternate.write_bytes(original.read_bytes())
            ImportProcessor._attach_location(conn.cursor(), image_id, ImagePreparer.hash_image(alternate))
        with closing(schema.get_conn()) as conn:
            keys = self.keys(conn)
            self.assertEqual(
                keys[str(alternate)],
                ("strasse.jpg", path_search_key(str(alternate))),
            )
            self.assertIn("mu\u0308ller".replace("u\u0308", "ü"), keys[str(alternate)][1])
            self.assert_keys_current(conn)

    def test_relink_of_a_moved_file_replaces_both_keys(self):
        old_path = self._real_photo("old/Foto.jpg")
        with closing(schema.get_conn()) as conn, conn:
            image_id = self.add_photo(conn, str(old_path), with_keys=True)
            conn.execute("UPDATE image SET processed_at = 'x', content_hash = 'abc'")
            conn.execute("UPDATE image_location SET content_hash = NULL")
        moved = self.directory / "Müller" / "Straße.jpg"
        moved.parent.mkdir()
        old_path.rename(moved)
        identity = file_identity(moved.stat())
        with closing(schema.get_conn()) as conn, conn:
            conn.execute(
                "UPDATE image_location SET file_device = ?, file_inode = ?, file_size = ?, modified_at_ns = ?, "
                "file_changed_at_ns = ?",
                tuple(import_sources.database_file_identity(identity)),
            )
            (location,) = import_sources._locations(conn, str(self.directory))
            self.assertEqual(location.image_id, image_id)
            observed = ObservedFile(str(moved), identity, "abc")
            self.assertTrue(import_sources._move_location(conn, location, observed))
        with closing(schema.get_conn()) as conn:
            self.assertEqual(self.keys(conn), {str(moved): ("strasse.jpg", path_search_key(str(moved)))})

    def test_registered_rename_replaces_both_keys(self):
        source = self._real_photo("Müller/source.jpg")
        with closing(schema.get_conn()) as conn, conn:
            image_id = self.add_photo(conn, str(source), with_keys=True)
            location_id = conn.execute("SELECT id FROM image_location").fetchone()[0]
        destination = source.with_name("source Äpfel Straße.jpg")
        source.rename(destination)
        info = destination.stat()
        file_info = SimpleNamespace(
            st_dev=info.st_dev,
            st_ino=info.st_ino,
            st_size=info.st_size,
            st_mtime_ns=info.st_mtime_ns,
            st_ctime_ns=info.st_ctime_ns,
        )
        intent = {"location_id": location_id, "image_id": image_id, "source_path": str(source)}
        filename_rename._publish_registered_rename(intent, str(destination), file_info)
        with closing(schema.get_conn()) as conn:
            self.assertEqual(
                self.keys(conn),
                {str(destination): ("source äpfel strasse.jpg", path_search_key(str(destination)))},
            )

    def test_baseline_copy_of_canonical_images_sets_keys(self):
        with closing(schema.get_conn()) as conn, conn:
            conn.execute(
                "INSERT INTO image(path, directory, filename) VALUES (?, ?, ?)",
                ("C:\\Fotos\\Müller\\Bild.JPG", "C:\\Fotos\\Müller", "Bild.JPG"),
            )
        schema.init_db(scan_sources=False)
        with closing(schema.get_conn()) as conn:
            self.assertEqual(self.keys(conn), {"C:\\Fotos\\Müller\\Bild.JPG": ("bild.jpg", "c:/fotos/müller/bild.jpg")})

    def test_startup_repairs_rows_written_without_keys(self):
        with closing(schema.get_conn()) as conn, conn:
            self.add_photo(conn, "/photos/Müller/raw.jpg", with_keys=False)
        schema.init_db(scan_sources=False)
        with closing(schema.get_conn()) as conn:
            self.assert_keys_current(conn)

    def test_every_image_location_writer_in_the_backend_sets_the_keys(self):
        """Guard against a new writer that forgets the keys: each statement must name them."""
        backend = Path(__file__).resolve().parents[1]
        write = re.compile(
            r"(?:INSERT(?:\s+OR\s+\w+)?\s+INTO|UPDATE|REPLACE\s+INTO)\s+image_location\b(?P<body>.*?)(?:\"\"\"|\"\s*[,)]|$)",
            re.IGNORECASE | re.DOTALL,
        )
        offenders = []
        for path in sorted(backend.rglob("*.py")):
            relative = path.relative_to(backend).as_posix()
            if relative.startswith("tests/") or "/.venv/" in f"/{relative}":
                continue
            for match in write.finditer(path.read_text(encoding="utf-8")):
                statement = match.group(0)
                # UPDATE: only the SET clause counts; INSERT: the column list.
                assigned = re.split(r"\bWHERE\b", statement, flags=re.IGNORECASE)[0]
                if re.search(r"\b(path|filename)\b", assigned, re.IGNORECASE) and "search_path_key" not in statement:
                    offenders.append((relative, " ".join(statement.split())[:60]))
        # The baseline copy keeps one key-less branch for libraries below version 4,
        # whose columns migration 4 adds and backfills afterwards.
        self.assertEqual([relative for relative, _ in offenders], ["db/schema.py"], offenders)


class SearchEquivalenceTest(LibraryTestCase):
    def _search(self, **kwargs):
        storage.app_cache.clear()
        rows, total = image_listing.list_images_page(limit=100, **kwargs)
        return total, sorted({row["image_path"] for row in rows})

    def _legacy_matches(self, conn, search):
        """The expression every row was evaluated with before precomputed keys."""
        register_search_key_functions(conn)
        path_keys = image_listing._photo_search_path_keys(search)
        path_sql = " OR ".join(
            "instr(photo_search_key(replace(location.path, char(92), '/')), ?) > 0" for _ in path_keys
        )
        rows = conn.execute(
            f"""SELECT DISTINCT location.path FROM image_location location
                WHERE instr(photo_search_key(location.filename), ?) > 0 OR {path_sql}""",
            (image_listing._photo_search_key(search), *path_keys),
        )
        return sorted(row[0] for row in rows)

    def test_results_equal_the_udf_expression_on_a_mixed_dataset(self):
        with closing(schema.get_conn()) as conn, conn:
            for path in MIXED_LOCATIONS:
                self.add_photo(conn, path, with_keys=True)
        checked_non_empty = 0
        for search in SEARCHES:
            with closing(schema.get_conn()) as conn:
                expected = self._legacy_matches(conn, search)
            total, paths = self._search(search=search)
            self.assertEqual((total, paths), (len(expected), expected), search)
            checked_non_empty += bool(expected)
        self.assertGreaterEqual(checked_non_empty, 10)

    def test_rows_with_null_keys_still_match_through_the_fallback(self):
        with closing(schema.get_conn()) as conn, conn:
            for index, path in enumerate(MIXED_LOCATIONS):
                self.add_photo(conn, path, with_keys=index % 2 == 0)
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM image_location WHERE search_path_key IS NULL").fetchone()[0],
                len(MIXED_LOCATIONS) // 2,
            )
        for search in SEARCHES:
            with closing(schema.get_conn()) as conn:
                expected = self._legacy_matches(conn, search)
            total, paths = self._search(search=search)
            self.assertEqual((total, paths), (len(expected), expected), search)
        self.assertEqual(self._search(search="urlaub")[1], ["C:\\Users\\Anna\\Pictures\\Müller\\Urlaub.jpg"])

    def test_combined_folder_and_search_filters(self):
        with closing(schema.get_conn()) as conn, conn:
            for path in MIXED_LOCATIONS[:5]:
                self.add_photo(conn, path, with_keys=True)
        total, paths = self._search(search="müller", folders=["/photos/Müller"])
        self.assertEqual((total, paths), (1, ["/photos/Müller/IMG_1.jpg"]))

    def test_every_search_term_is_a_bound_parameter(self):
        cte, params = image_listing._matching_images_cte(search="'; DROP TABLE image; --")
        self.assertNotIn("DROP", cte)
        self.assertIn("'; drop table image; --", params)


if __name__ == "__main__":
    unittest.main()
