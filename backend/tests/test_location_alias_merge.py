import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.db import schema
from backend.services import location_alias_merge
from backend.services.image_path_cleanup import ImagePathCleanup
from backend.services.location_alias_merge import merge_alias_locations, preview_alias_merge


@unittest.skipIf(os.name == "nt", "Symlink aliases need POSIX symlinks")
class LocationAliasMergeTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.real = self.root / "run" / "media"
        self.real.mkdir(parents=True)
        (self.root / "var").mkdir()
        self.alias = self.root / "var" / "run"
        self.alias.symlink_to(self.root / "run", target_is_directory=True)
        database = patch.object(schema, "DB_PATH", str(self.root / "database.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        schema.init_db(scan_sources=False)
        self.conn = schema.get_conn()
        self.addCleanup(self.conn.close)

    def alias_of(self, path):
        return self.alias / Path(path).relative_to(self.root / "run")

    def add_location(self, image_id, path):
        path = Path(path)
        return self.conn.execute(
            "INSERT INTO image_location(image_id, path, directory, filename) VALUES (?, ?, ?, ?)",
            (image_id, str(path), str(path.parent), path.name),
        ).lastrowid

    def add_image(self, name, *paths, stored=None):
        photo = self.real / name
        photo.write_bytes(b"x")
        stored = Path(stored or paths[0] if paths else photo)
        image_id = self.conn.execute(
            "INSERT INTO image(path, directory, filename) VALUES (?, ?, ?)",
            (str(stored), str(stored.parent), stored.name),
        ).lastrowid
        for path in paths:
            self.add_location(image_id, path)
        self.conn.commit()
        return image_id

    def paths(self, image_id):
        return [
            row[0]
            for row in self.conn.execute("SELECT path FROM image_location WHERE image_id = ? ORDER BY id", (image_id,))
        ]

    def test_alias_row_is_removed_and_image_path_follows_the_real_location(self):
        photo = self.real / "a.jpg"
        image_id = self.add_image("a.jpg", photo, self.alias_of(photo), stored=self.alias_of(photo))
        person = self.conn.execute("INSERT INTO person(name) VALUES ('Ada')").lastrowid
        cluster = self.conn.execute("INSERT INTO cluster(person_id) VALUES (?)", (person,)).lastrowid
        face = self.conn.execute("INSERT INTO face(image_id, cluster_id) VALUES (?, ?)", (image_id, cluster)).lastrowid
        self.conn.execute("INSERT INTO album(id, name, created_at, updated_at) VALUES ('a', 'One', 'now', 'now')")
        self.conn.execute("INSERT INTO album_photo(album_id, image_id, position) VALUES ('a', ?, 1)", (image_id,))
        self.conn.execute("INSERT INTO image_favorite(image_id, favorited_at) VALUES (?, 'now')", (image_id,))
        self.conn.commit()

        preview = preview_alias_merge(self.conn)
        self.assertEqual((preview["locations"], preview["photos"]), (1, 1))
        self.assertEqual(preview["examples"], [{"alias": str(self.alias_of(photo)), "path": str(photo)}])
        self.assertEqual(self.paths(image_id), [str(photo), str(self.alias_of(photo))])

        self.assertEqual(merge_alias_locations(self.conn), 1)

        self.assertEqual(self.paths(image_id), [str(photo)])
        row = self.conn.execute("SELECT path, directory, filename FROM image WHERE id = ?", (image_id,)).fetchone()
        self.assertEqual(tuple(row), (str(photo), str(photo.parent), "a.jpg"))
        self.assertEqual(self.conn.execute("SELECT cluster_id FROM face WHERE id = ?", (face,)).fetchone()[0], cluster)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM album_photo").fetchone()[0], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM image_favorite").fetchone()[0], 1)
        self.assertEqual(merge_alias_locations(self.conn), 0)
        self.assertEqual(preview_alias_merge(self.conn)["locations"], 0)

    def test_alias_listed_first_loses_and_distinct_real_copies_stay(self):
        photo = self.real / "b.jpg"
        copy = self.real / "copy" / "b.jpg"
        copy.parent.mkdir()
        image_id = self.add_image("b.jpg", self.alias_of(photo), photo, copy)
        merge_alias_locations(self.conn)
        self.assertEqual(self.paths(image_id), [str(photo), str(copy)])
        self.assertEqual(
            self.conn.execute("SELECT path FROM image WHERE id = ?", (image_id,)).fetchone()[0], str(photo)
        )

    def test_alias_only_photo_and_single_location_photos_are_untouched(self):
        photo = self.real / "c.jpg"
        alias_only = self.add_image("c.jpg", self.alias_of(photo))
        other = self.add_image("d.jpg", self.real / "d.jpg")
        self.assertEqual(merge_alias_locations(self.conn), 0)
        self.assertEqual(self.paths(alias_only), [str(self.alias_of(photo))])
        self.assertEqual(self.paths(other), [str(self.real / "d.jpg")])

    def test_photos_with_rename_state_are_skipped(self):
        intent_photo, quarantine_photo = self.real / "e.jpg", self.real / "f.jpg"
        intent_image = self.add_image("e.jpg", intent_photo, self.alias_of(intent_photo))
        quarantine_image = self.add_image("f.jpg", quarantine_photo, self.alias_of(quarantine_photo))
        location = self.conn.execute(
            "SELECT id FROM image_location WHERE image_id = ? LIMIT 1", (intent_image,)
        ).fetchone()[0]
        self.conn.execute(
            """INSERT INTO image_rename_intent(location_id, image_id, source_path, target_path, staging_path,
               file_identity, proof) VALUES (?, ?, 's', 't', 'u', 'i', x'00')""",
            (location, intent_image),
        )
        self.conn.execute(
            """INSERT INTO image_rename_quarantine(location_id, image_id, source_path, target_path, staging_path,
               file_identity, proof, quarantined_at) VALUES (1, ?, 's', 't', 'u', 'i', x'00', 'now')""",
            (quarantine_image,),
        )
        self.conn.commit()
        self.assertEqual(preview_alias_merge(self.conn)["skipped_photos"], 2)
        self.assertEqual(merge_alias_locations(self.conn), 0)
        self.assertEqual(len(self.paths(intent_image)), 2)
        self.assertEqual(len(self.paths(quarantine_image)), 2)

    def test_shared_sync_provenance_photos_are_skipped(self):
        photo = self.real / "g.jpg"
        other = self.real / "h.jpg"
        synced = self.add_image("g.jpg", photo, self.alias_of(photo))
        plain = self.add_image("h.jpg", other, self.alias_of(other))
        face = self.conn.execute("INSERT INTO face(image_id) VALUES (?)", (synced,)).lastrowid
        self.conn.execute(
            "CREATE TABLE shared_sync_face_receipt (face_id INTEGER PRIMARY KEY REFERENCES face(id) ON DELETE CASCADE,"
            " scope TEXT NOT NULL, shared_face_key TEXT NOT NULL)"
        )
        self.conn.execute("INSERT INTO shared_sync_face_receipt VALUES (?, 's', 'k')", (face,))
        self.conn.commit()
        self.assertEqual(merge_alias_locations(self.conn), 1)
        self.assertEqual(len(self.paths(synced)), 2)
        self.assertEqual(self.paths(plain), [str(other)])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM shared_sync_face_receipt").fetchone()[0], 1)

    def test_stop_request_leaves_remaining_photos_for_the_next_run(self):
        paths = []
        for index in range(3):
            photo = self.real / f"s{index}.jpg"
            paths.append(self.add_image(f"s{index}.jpg", photo, self.alias_of(photo)))
        with patch.object(location_alias_merge, "_BATCH_IMAGES", 1):
            calls = iter([False, True, True])
            self.assertEqual(merge_alias_locations(self.conn, should_stop=lambda: next(calls)), 1)
            self.assertEqual(merge_alias_locations(self.conn), 2)

    def test_automatic_path_cleanup_merges_but_manual_check_does_not(self):
        photo = self.real / "i.jpg"
        image_id = self.add_image("i.jpg", photo, self.alias_of(photo))
        cleanup = ImagePathCleanup(is_idle=lambda: True, check_delay_seconds=0)

        def run(reason):
            cleanup.start(reason)
            cleanup._worker.join(3)
            return cleanup.snapshot()

        self.assertEqual(run("manual_check")["merged_alias_paths"], 0)
        self.assertEqual(len(self.paths(image_id)), 2)
        with patch("backend.services.image_path_cleanup.invalidate_image_query_cache") as invalidate:
            state = run("startup")
        self.assertEqual((state["status"], state["merged_alias_paths"]), ("completed", 1))
        invalidate.assert_called_once()
        self.assertEqual(self.paths(image_id), [str(photo)])
        self.assertEqual(run("startup")["merged_alias_paths"], 0)


if __name__ == "__main__":
    unittest.main()
