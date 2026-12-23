import errno
import hashlib
import os
import stat
import tempfile
import threading
import time
import unittest
from contextlib import closing, contextmanager, nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from backend.db import schema
from backend.services import image_listing
from backend.services import filename_rename, storage
from backend.services.filesystem_paths import filesystem_path
from backend.services.filename_format import filename_validation_error
from backend.services.pipeline import ImportProcessor
from backend.services.rename_candidate_warmup import RenameCandidateWarmup


RENAME_FILE_INFO = SimpleNamespace(
    st_mode=stat.S_IFREG,
    st_dev=1,
    st_ino=2,
    st_size=3,
    st_mtime_ns=4,
    st_ctime_ns=5,
)


class RenamePerformanceTest(unittest.TestCase):
    def _candidate(self):
        return {
            "location_id": 1,
            "image_id": 2,
            "path": "/photos/source.jpg",
            "directory": "/photos",
            "created_at": "2026-06-01T00:00:00+00:00",
            "current_filename": "source.jpg",
            "proposed_filename": "source Kai.jpg",
            "proposed_path": "/photos/source Kai.jpg",
            "detected_person_names": ["Kai"],
            "current_suffix_person_names": [],
        }

    @patch("backend.services.filename_rename.get_conn")
    @patch("backend.services.filename_rename._rename_registered_file")
    @patch("backend.services.filename_rename.os.path.lexists", return_value=False)
    @patch("backend.services.filename_rename.os.lstat", return_value=RENAME_FILE_INFO)
    @patch("backend.services.filename_rename.list_all_filename_rename_candidates")
    @patch("backend.services.filename_rename.list_filename_rename_candidates_for_paths")
    def test_selected_path_rename_skips_full_candidate_scan(
        self,
        list_for_paths,
        list_all_candidates,
        _,
        __,
        rename_file,
        get_conn,
    ):
        candidate = self._candidate()
        list_for_paths.return_value = [candidate]
        conn = MagicMock()
        conn.cursor.return_value = MagicMock()
        get_conn.return_value = conn

        result = filename_rename.rename_image_locations_to_match_people(
            selected_paths=[candidate["path"]],
            folders=["/photos"],
            persons=["Kai"],
            sort_by="date",
            sort_direction="desc",
        )

        list_all_candidates.assert_not_called()
        list_for_paths.assert_called_once_with(
            [candidate["path"]],
            suffix_format=None,
            folders=["/photos"],
            persons=["Kai"],
        )
        rename_file.assert_called_once_with(
            candidate,
            candidate["path"],
            candidate["proposed_path"],
            RENAME_FILE_INFO,
        )
        self.assertEqual(result["renamed_count"], 1)

    @patch("backend.services.filename_rename.get_conn")
    @patch("backend.services.filename_rename._rename_registered_file")
    @patch("backend.services.filename_rename.os.path.lexists", return_value=False)
    @patch("backend.services.filename_rename.os.lstat", return_value=RENAME_FILE_INFO)
    @patch("backend.services.filename_rename.list_all_filename_rename_candidates")
    @patch("backend.services.filename_rename.list_filename_rename_candidates_for_paths")
    def test_rename_all_keeps_full_candidate_scan(
        self,
        list_for_paths,
        list_all_candidates,
        _,
        __,
        rename_file,
        get_conn,
    ):
        candidate = self._candidate()
        list_all_candidates.return_value = [candidate]
        conn = MagicMock()
        conn.cursor.return_value = MagicMock()
        get_conn.return_value = conn

        result = filename_rename.rename_image_locations_to_match_people(
            rename_all=True,
            folders=["/photos"],
            persons=["Kai"],
            sort_by="date",
            sort_direction="desc",
        )

        list_for_paths.assert_not_called()
        list_all_candidates.assert_called_once_with(
            suffix_format=None,
            folders=["/photos"],
            persons=["Kai"],
            sort_by="date",
            sort_direction="desc",
        )
        rename_file.assert_called_once_with(
            candidate,
            candidate["path"],
            candidate["proposed_path"],
            RENAME_FILE_INFO,
        )
        self.assertEqual(result["renamed_count"], 1)


class RenameCandidateQueryTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        database = patch.object(schema, "DB_PATH", str(self.root / "database.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        storage.app_cache.clear()
        self.addCleanup(storage.app_cache.clear)
        schema.init_db()

    def _cluster(self, conn, name):
        person = conn.execute("INSERT INTO person(name) VALUES (?)", (name,)).lastrowid
        return conn.execute("INSERT INTO cluster(person_id) VALUES (?)", (person,)).lastrowid

    def _location(self, conn, image_id, relative, date):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        conn.execute(
            "INSERT INTO image_location(image_id,path,directory,filename,created_at) VALUES (?,?,?,?,?)",
            (image_id, str(path), str(path.parent), path.name, date),
        )
        return str(path)

    def _photo(self, conn, relative, clusters, date="2026-01-01T00:00:00"):
        path = self.root / relative
        image_id = conn.execute(
            "INSERT INTO image(path,directory,filename) VALUES (?,?,?)",
            (str(path), str(path.parent), path.name),
        ).lastrowid
        conn.executemany(
            "INSERT INTO face(image_id,cluster_id) VALUES (?,?)",
            [(image_id, cluster) for cluster in clusters],
        )
        return image_id, self._location(conn, image_id, relative, date)

    def test_folder_filter_scopes_preview_count_selection_and_apply_to_exact_paths(self):
        with closing(schema.get_conn()) as conn:
            cluster = self._cluster(conn, "Kai")
            image_id, selected = self._photo(conn, "Family/photo.jpg", [cluster])
            inside = self._location(conn, image_id, "Family/child/copy.jpg", None)
            outside = self._location(conn, image_id, "Unselected/copy.jpg", None)
            sibling = "family" if os.sep == "/" else "FamilyArchive"
            _, other = self._photo(conn, f"{sibling}/child/other.jpg", [cluster])
            conn.commit()

        filters = {"folders": [str(self.root / "Family")]}
        page, _ = filename_rename.list_filename_rename_candidates(**filters)
        self.assertEqual({item["path"] for item in page}, {selected, inside})
        self.assertEqual(filename_rename.count_filename_rename_candidates(**filters), 2)
        checked = filename_rename.list_filename_rename_candidates_for_paths(
            [outside, other, inside],
            **filters,
        )
        self.assertEqual([item["path"] for item in checked], [inside])

        result = filename_rename.rename_image_locations_to_match_people(rename_all=True, **filters)
        self.assertEqual({item["from_path"] for item in result["renamed"]}, {selected, inside})
        self.assertTrue(Path(outside).is_file())
        self.assertTrue(Path(other).is_file())

    def test_older_named_photos_appear_when_first_raw_batch_has_no_named_faces(self):
        with closing(schema.get_conn()) as conn:
            cluster = self._cluster(conn, "Kai")
            _, named = self._photo(conn, "old.jpg", [cluster], "2024-01-01T00:00:00")
            for index in range(image_listing.MAX_IMAGE_PAGE_SIZE):
                self._photo(conn, f"new-{index}.jpg", [None], "2025-01-01T00:00:00")
            conn.commit()

        page, _ = filename_rename.list_filename_rename_candidates(limit=2)
        self.assertEqual([item["path"] for item in page], [named])
        self.assertEqual(filename_rename.count_filename_rename_candidates(), 1)

    def test_proposed_filename_with_separator_cannot_move_a_photo(self):
        with closing(schema.get_conn()) as conn:
            person = self._cluster(conn, "Kai/Regina")
            _, source = self._photo(conn, "Family/photo.jpg", [person])
            conn.commit()

        candidates, _ = filename_rename.list_filename_rename_candidates()
        proposed_path = Path(candidates[0]["proposed_path"])
        proposed_path.parent.mkdir(parents=True)

        for selection in ({"selected_paths": [source]}, {"rename_all": True}):
            with self.subTest(selection=selection):
                result = filename_rename.rename_image_locations_to_match_people(**selection)
                self.assertEqual(result["renamed_count"], 0)
                self.assertEqual(result["skipped"], [{"path": source, "reason": "invalid_filename"}])
                self.assertTrue(Path(source).is_file())
                self.assertFalse(proposed_path.exists())

    def test_overlong_preview_cannot_be_applied_by_bulk_rename(self):
        with closing(schema.get_conn()) as conn:
            person = self._cluster(conn, "Regina")
            _, source = self._photo(conn, "photo.jpg", [person])
            conn.commit()

        with patch.object(filename_rename, "_rename_filename_limit", return_value=12):
            candidates, _ = filename_rename.list_filename_rename_candidates()
            self.assertEqual(candidates[0]["validation_error"], "filename_too_long")
            result = filename_rename.rename_image_locations_to_match_people(rename_all=True)

        self.assertEqual(result["skipped"], [{"path": source, "reason": "filename_too_long"}])
        self.assertTrue(Path(source).is_file())

        with patch.object(
            filename_rename, "_rename_noreplace", side_effect=OSError(errno.ENAMETOOLONG, "name too long")
        ):
            result = filename_rename.rename_image_locations_to_match_people(selected_paths=[source])

        self.assertEqual(result["skipped"], [{"path": source, "reason": "filename_too_long"}])
        self.assertTrue(Path(source).is_file())

    def test_preview_blocks_existing_and_shared_batch_targets(self):
        with closing(schema.get_conn()) as conn:
            anna = self._cluster(conn, "Anna")
            kai = self._cluster(conn, "Kai")
            _, one = self._photo(conn, "photo.jpg", [anna, kai])
            _, two = self._photo(conn, "photo Kai.jpg", [anna, kai])
            _, occupied_source = self._photo(conn, "occupied.jpg", [anna])
            _, clear_source = self._photo(conn, "clear.jpg", [anna])
            conn.commit()
        occupied = self.root / "occupied Anna.jpg"
        occupied.write_bytes(b"existing photo")
        selection = {"selected_paths": [one, two, occupied_source, clear_source]}
        preview = filename_rename.preview_image_location_renames(**selection)
        rows = {item["path"]: item for item in preview["items"]}
        shared_target = str(self.root / "photo Anna, Kai.jpg")
        self.assertEqual((preview["ready_count"], preview["skipped_count"]), (1, 3))
        for path in (one, two):
            self.assertEqual(
                rows[path],
                {
                    "path": path,
                    "target_path": shared_target,
                    "reason": "batch_target_conflict",
                    "source_token": None,
                },
            )
        self.assertEqual(rows[occupied_source]["reason"], "target_exists")
        self.assertIsNone(rows[clear_source]["reason"])
        self.assertFalse((self.root / "clear Anna.jpg").exists())

        occupied.unlink()
        clear_target = rows[clear_source]["target_path"]
        result = filename_rename.rename_image_locations_to_match_people(
            **selection,
            confirmed_targets={clear_source: clear_target},
            confirmed_source_tokens={clear_source: rows[clear_source]["source_token"]},
        )
        self.assertEqual(result["renamed_count"], 1)
        self.assertTrue(Path(occupied_source).is_file())
        self.assertFalse(occupied.exists())

    def test_new_file_during_exclusive_move_is_never_overwritten(self):
        with closing(schema.get_conn()) as conn:
            anna = self._cluster(conn, "Anna")
            image_id, source = self._photo(conn, "photo.jpg", [anna])
            conn.commit()
        Path(source).write_bytes(b"source photo")
        preview = filename_rename.preview_image_location_renames(selected_paths=[source])
        item = preview["items"][0]
        target = item["target_path"]
        exclusive_rename = filename_rename._rename_noreplace

        def occupy_then_move(source_path, target_path):
            if Path(target_path) == Path(filesystem_path(target)):
                Path(target_path).write_bytes(b"late arrival")
            exclusive_rename(source_path, target_path)

        with patch.object(filename_rename, "_rename_noreplace", side_effect=occupy_then_move):
            result = filename_rename.rename_image_locations_to_match_people(
                selected_paths=[source],
                confirmed_targets={source: target},
                confirmed_source_tokens={source: item["source_token"]},
            )

        self.assertEqual(result["skipped"], [{"path": source, "reason": "target_exists"}])
        self.assertEqual(Path(source).read_bytes(), b"source photo")
        self.assertEqual(Path(target).read_bytes(), b"late arrival")
        with closing(schema.get_conn()) as conn:
            self.assertEqual(
                conn.execute("SELECT path FROM image_location WHERE image_id = ?", (image_id,)).fetchone()["path"],
                source,
            )

    def _interrupt_rename(self, after_move):
        with closing(schema.get_conn()) as conn:
            anna = self._cluster(conn, "Anna")
            image_id, source = self._photo(conn, "interrupted.jpg", [anna])
            conn.commit()
        Path(source).write_bytes(b"original bytes")
        target = filename_rename.preview_image_location_renames(selected_paths=[source])["items"][0]["target_path"]
        exclusive_rename = filename_rename._rename_noreplace
        moves = 0

        def interrupt(from_path, to_path):
            nonlocal moves
            exclusive_rename(from_path, to_path)
            moves += 1
            if moves == after_move:
                raise SystemExit("interrupted")

        with patch.object(filename_rename, "_rename_noreplace", side_effect=interrupt), self.assertRaises(SystemExit):
            filename_rename.rename_image_locations_to_match_people(selected_paths=[source])
        report = filename_rename.list_interrupted_image_renames()
        self.assertEqual(report["pending_count"], 1)
        staging = Path(report["pending"][0]["staging_path"])
        return image_id, Path(source), Path(target), staging

    def test_interrupted_staging_move_restores_original_and_keeps_faces(self):
        from backend.services.image_path_cleanup import ImagePathCleanup

        image_id, source, target, staging = self._interrupt_rename(after_move=1)
        with closing(schema.get_conn()) as conn:
            self.assertEqual(ImagePathCleanup._observe_paths(conn, [str(source)], None), [])
        self.assertFalse(source.exists())
        self.assertEqual(staging.read_bytes(), b"original bytes")

        self.assertEqual(
            filename_rename.recover_interrupted_image_renames(),
            {
                "pending_count": 0,
                "pending": [],
                "quarantined_count": 0,
                "quarantined": [],
                "resolved_count": 1,
            },
        )
        self.assertEqual(source.read_bytes(), b"original bytes")
        self.assertFalse(target.exists())
        self.assertFalse(staging.parent.exists())
        with closing(schema.get_conn()) as conn:
            self.assertEqual(
                conn.execute("SELECT path FROM image_location WHERE image_id = ?", (image_id,)).fetchone()[0],
                str(source),
            )
            self.assertEqual(conn.execute("SELECT count(*) FROM face WHERE image_id = ?", (image_id,)).fetchone()[0], 1)

    def test_interrupted_final_move_registers_verified_target(self):
        image_id, source, target, staging = self._interrupt_rename(after_move=2)
        self.assertFalse(source.exists())
        self.assertFalse(staging.exists())
        self.assertEqual(filename_rename.recover_interrupted_image_renames()["resolved_count"], 1)
        self.assertEqual(target.read_bytes(), b"original bytes")
        with closing(schema.get_conn()) as conn:
            for table in ("image", "image_location"):
                self.assertEqual(
                    conn.execute(f"SELECT path FROM {table} WHERE path = ?", (str(target),)).fetchone()[0], str(target)
                )
            self.assertEqual(conn.execute("SELECT count(*) FROM face WHERE image_id = ?", (image_id,)).fetchone()[0], 1)
            self.assertEqual(
                conn.execute(
                    "SELECT person_name_suffix FROM image_location WHERE path = ?",
                    (str(target),),
                ).fetchone()[0],
                " Anna",
            )
        self.assertEqual(filename_rename.recover_interrupted_image_renames()["resolved_count"], 0)

    def test_registered_rename_with_wide_inode_preserves_hash_verified_access(self):
        content = b"photo bytes"
        content_hash = hashlib.sha256(content).hexdigest()
        with closing(schema.get_conn()) as conn, conn:
            image_id, old_path = self._photo(conn, "source.jpg", [])
            location_id = conn.execute("SELECT id FROM image_location").fetchone()[0]
            conn.execute("UPDATE image SET content_hash = ? WHERE id = ?", (content_hash, image_id))
        source = Path(old_path)
        source.write_bytes(content)
        destination = self.root / "renamed.jpg"
        source.rename(destination)
        info = destination.stat()
        file_info = SimpleNamespace(
            st_dev=info.st_dev,
            st_ino=2**63,
            st_size=info.st_size,
            st_mtime_ns=info.st_mtime_ns,
            st_ctime_ns=info.st_ctime_ns,
        )
        intent = {"location_id": location_id, "image_id": image_id, "source_path": old_path}
        filename_rename._publish_registered_rename(intent, str(destination), file_info)

        with closing(schema.get_conn()) as conn:
            canonical_path, registered_hash = conn.execute(
                "SELECT path, content_hash FROM image WHERE id = ?",
                (image_id,),
            ).fetchone()
            self.assertEqual(canonical_path, str(destination))
            identity = tuple(
                conn.execute(
                    """SELECT file_device, file_inode, file_size, modified_at_ns, file_changed_at_ns
                   FROM image_location WHERE id = ?""",
                    (location_id,),
                ).fetchone()
            )
        self.assertEqual(identity, (info.st_dev, None, info.st_size, info.st_mtime_ns, info.st_ctime_ns))
        stream, _ = storage.open_registered_photo(canonical_path, registered_hash, identity)
        with stream:
            self.assertEqual(stream.read(), content)
        destination.write_bytes(b"other bytes")
        with self.assertRaises(storage.RegisteredPhotoChanged):
            storage.open_registered_photo(canonical_path, registered_hash, identity)

    def test_interrupted_move_cannot_register_edited_bytes_with_the_same_mtime(self):
        image_id, source, target, _ = self._interrupt_rename(after_move=2)
        original_stat = target.stat()
        target.write_bytes(b"changed  bytes")
        os.utime(target, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
        self.assertEqual(
            filename_rename._rename_file_identity(target.stat()), filename_rename._rename_file_identity(original_stat)
        )

        result = filename_rename.recover_interrupted_image_renames()
        self.assertEqual((result["resolved_count"], result["pending_count"]), (0, 1))
        self.assertEqual(target.read_bytes(), b"changed  bytes")
        with closing(schema.get_conn()) as conn:
            self.assertEqual(
                conn.execute("SELECT path FROM image_location WHERE image_id = ?", (image_id,)).fetchone()[0],
                str(source),
            )

    def test_deleting_an_image_cannot_orphan_an_interrupted_rename(self):
        image_id, source, _, staging = self._interrupt_rename(after_move=1)
        with self.assertRaises(storage.PendingImageRenameError):
            storage.delete_image(image_id)
        self.assertEqual(filename_rename.recover_interrupted_image_renames()["resolved_count"], 1)
        self.assertFalse(staging.exists())
        self.assertEqual(source.read_bytes(), b"original bytes")

    def test_restored_foreign_rename_is_archived_without_touching_files_or_locking_paths(self):
        image_id, source, target, staging = self._interrupt_rename(after_move=1)
        source.write_bytes(b"replacement source")
        target.write_bytes(b"independent target")
        with patch.object(
            filename_rename, "_rename_operation_lock", return_value=nullcontext(b"foreign installation key")
        ):
            self.assertEqual(filename_rename.quarantine_restored_rename_intents(), 1)
            self.assertEqual(filename_rename.quarantine_restored_rename_intents(), 0)
            self.assertEqual(filename_rename.recover_interrupted_image_renames()["resolved_count"], 0)

        schema.init_db(scan_sources=False)
        report = filename_rename.list_interrupted_image_renames()
        self.assertEqual(report["pending_count"], 0)
        self.assertEqual(report["quarantined_count"], 1)
        self.assertEqual(
            report["quarantined"],
            [
                {
                    "source_path": str(source),
                    "target_path": str(target),
                    "staging_path": str(staging),
                }
            ],
        )
        with closing(schema.get_conn()) as conn:
            for path in (source, target):
                ImportProcessor._check_rename_intent(conn.cursor(), str(path))
        self.assertTrue(storage.delete_image(image_id))
        self.assertEqual(filename_rename.list_interrupted_image_renames()["quarantined_count"], 1)
        self.assertEqual(source.read_bytes(), b"replacement source")
        self.assertEqual(target.read_bytes(), b"independent target")
        self.assertEqual(staging.read_bytes(), b"original bytes")

    def test_restored_local_and_legacy_signed_renames_stay_guarded_and_recoverable(self):
        image_id, source, _, staging = self._interrupt_rename(after_move=1)
        self.assertEqual(filename_rename.quarantine_restored_rename_intents(), 0)
        with filename_rename._rename_operation_lock() as key, closing(schema.get_conn()) as conn, conn:
            intent = dict(conn.execute("SELECT * FROM image_rename_intent").fetchone())
            conn.execute("UPDATE image SET content_hash = ? WHERE id = ?", (intent["source_hash"], image_id))
            intent["source_hash"] = None
            conn.execute(
                "UPDATE image_rename_intent SET source_hash = NULL, proof = ?",
                (filename_rename._rename_intent_proof(intent, key),),
            )
        self.assertEqual(filename_rename.quarantine_restored_rename_intents(), 0)
        with self.assertRaises(storage.PendingImageRenameError):
            storage.delete_image(image_id)
        self.assertEqual(filename_rename.recover_interrupted_image_renames()["resolved_count"], 1)
        self.assertEqual(source.read_bytes(), b"original bytes")
        self.assertFalse(staging.exists())

    def test_interrupted_move_does_not_clobber_replacement_or_trust_tampered_intent(self):
        _, source, _, staging = self._interrupt_rename(after_move=1)
        source.write_bytes(b"independent replacement")
        self.assertEqual(filename_rename.recover_interrupted_image_renames()["pending_count"], 1)
        self.assertEqual(source.read_bytes(), b"independent replacement")
        self.assertEqual(staging.read_bytes(), b"original bytes")
        source.unlink()
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("UPDATE image_rename_intent SET proof = zeroblob(32)")
        self.assertEqual(filename_rename.recover_interrupted_image_renames()["pending_count"], 1)
        self.assertFalse(source.exists())
        self.assertEqual(staging.read_bytes(), b"original bytes")

    def test_target_changes_after_preview_require_another_confirmation(self):
        with closing(schema.get_conn()) as conn:
            anna = self._cluster(conn, "Anna")
            _, source = self._photo(conn, "photo.jpg", [anna])
            conn.commit()
        preview = filename_rename.preview_image_location_renames(selected_paths=[source])
        target = preview["items"][0]["target_path"]
        storage.set_filename_person_block_separator("-")
        result = filename_rename.rename_image_locations_to_match_people(
            selected_paths=[source], confirmed_targets={source: target}
        )
        self.assertEqual(result["skipped"], [{"path": source, "reason": "preview_changed"}])
        self.assertTrue(Path(source).is_file())
        self.assertFalse((self.root / "photo-Anna.jpg").exists())

    def test_replaced_source_requires_a_fresh_confirmation(self):
        with closing(schema.get_conn()) as conn:
            anna = self._cluster(conn, "Anna")
            _, source = self._photo(conn, "photo.jpg", [anna])
            conn.commit()
        source_path = Path(source)
        source_path.write_bytes(b"first photo")
        item = filename_rename.preview_image_location_renames(selected_paths=[source])["items"][0]
        old_source = source_path.with_name("external-move.jpg")
        source_path.rename(old_source)
        source_path.write_bytes(b"replacement photo")
        result = filename_rename.rename_image_locations_to_match_people(
            selected_paths=[source],
            confirmed_targets={source: item["target_path"]},
            confirmed_source_tokens={source: item["source_token"]},
        )
        self.assertEqual(result["skipped"], [{"path": source, "reason": "source_changed"}])
        self.assertEqual(source_path.read_bytes(), b"replacement photo")
        self.assertEqual(old_source.read_bytes(), b"first photo")
        self.assertFalse(Path(item["target_path"]).exists())

    def test_replaced_source_before_preview_does_not_get_another_photos_name(self):
        with closing(schema.get_conn()) as conn:
            anna = self._cluster(conn, "Anna")
            image_id, source = self._photo(conn, "photo.jpg", [anna])
            conn.execute(
                "UPDATE image SET content_hash = ? WHERE id = ?",
                (hashlib.sha256(b"original photo").hexdigest(), image_id),
            )
            conn.commit()
        Path(source).write_bytes(b"unrelated photo")
        item = filename_rename.preview_image_location_renames(selected_paths=[source])["items"][0]
        outcome = filename_rename.rename_image_locations_to_match_people(
            selected_paths=[source],
            confirmed_targets={source: item["target_path"]},
            confirmed_source_tokens={source: item["source_token"]},
        )
        self.assertEqual(outcome["skipped"], [{"path": source, "reason": "source_changed"}])
        self.assertEqual(Path(source).read_bytes(), b"unrelated photo")
        self.assertFalse(Path(item["target_path"]).exists())

    def test_replacement_at_first_move_preserves_all_bytes_and_database(self):
        with closing(schema.get_conn()) as conn:
            anna = self._cluster(conn, "Anna")
            conn.commit()

        exclusive_rename = filename_rename._rename_noreplace
        for competing_source in (False, True):
            with self.subTest(competing_source=competing_source):
                with closing(schema.get_conn()) as conn:
                    image_id, source = self._photo(conn, f"photo-{competing_source}.jpg", [anna])
                    conn.commit()
                source_path = Path(source)
                source_path.write_bytes(b"approved A")
                item = filename_rename.preview_image_location_renames(selected_paths=[source])["items"][0]
                target = Path(item["target_path"])
                elsewhere = source_path.with_suffix(".replaced")
                retained = []

                def replace_at_move(from_path, to_path):
                    if Path(from_path) != Path(filesystem_path(source)):
                        exclusive_rename(from_path, to_path)
                        return
                    source_path.rename(elsewhere)
                    source_path.write_bytes(b"unapproved B")
                    target.write_bytes(b"unrelated target")
                    exclusive_rename(from_path, to_path)
                    retained.append(Path(to_path))
                    if competing_source:
                        source_path.write_bytes(b"competing C")

                with patch.object(filename_rename, "_rename_noreplace", side_effect=replace_at_move):
                    result = filename_rename.rename_image_locations_to_match_people(
                        selected_paths=[source],
                        confirmed_targets={source: str(target)},
                        confirmed_source_tokens={source: item["source_token"]},
                    )
                self.assertEqual(result["renamed_count"], 0)
                self.assertEqual(elsewhere.read_bytes(), b"approved A")
                self.assertEqual(target.read_bytes(), b"unrelated target")
                if competing_source:
                    self.assertEqual(source_path.read_bytes(), b"competing C")
                    self.assertEqual(retained[0].read_bytes(), b"unapproved B")
                    self.assertEqual(result["errors"][0]["recovery_path"], str(retained[0]))
                    self.assertIn(str(retained[0]), result["errors"][0]["reason"])
                else:
                    self.assertEqual(source_path.read_bytes(), b"unapproved B")
                    self.assertFalse(retained[0].parent.exists())
                    self.assertEqual(result["skipped"], [{"path": source, "reason": "source_changed"}])
                with closing(schema.get_conn()) as conn:
                    row = conn.execute("SELECT path FROM image_location WHERE image_id = ?", (image_id,)).fetchone()
                    self.assertEqual(row["path"], source)

    @unittest.skipIf(os.name == "nt", "Windows has a native exclusive rename")
    def test_unsupported_exclusive_rename_has_no_link_unlink_fallback(self):
        with closing(schema.get_conn()) as conn:
            anna = self._cluster(conn, "Anna")
            _, source = self._photo(conn, "photo.jpg", [anna])
            conn.commit()
        with patch.object(filename_rename, "_exclusive_rename_function", return_value=None):
            result = filename_rename.rename_image_locations_to_match_people(selected_paths=[source])
        self.assertEqual(result["skipped"], [{"path": source, "reason": "exclusive_rename_unavailable"}])
        self.assertTrue(Path(source).is_file())
        self.assertFalse((self.root / "photo Anna.jpg").exists())

    def test_preview_flags_two_routes_to_the_same_directory_entry(self):
        with closing(schema.get_conn()) as conn:
            anna = self._cluster(conn, "Anna")
            image_id, source = self._photo(conn, "real/photo.jpg", [anna])
            try:
                (self.root / "alias").symlink_to(self.root / "real", target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("Directory aliases are unavailable")
            alias = self._location(conn, image_id, "alias/photo.jpg", "2026-01-01T00:00:00")
            conn.commit()
        preview = filename_rename.preview_image_location_renames(selected_paths=[source, alias])
        self.assertEqual(preview["ready_count"], 0)
        self.assertEqual([item["reason"] for item in preview["items"]], ["source_alias", "source_alias"])
        preview = filename_rename.preview_image_location_renames(selected_paths=[source])
        self.assertEqual(preview["items"][0]["reason"], "source_alias")

    def test_case_only_move_and_distinct_hard_link_collision(self):
        with closing(schema.get_conn()) as conn:
            anna = self._cluster(conn, "Anna")
            _, source = self._photo(conn, "photo anna.jpg", [anna])
            conn.commit()
        target = self.root / "photo Anna.jpg"
        if not target.exists():
            try:
                os.link(source, target)
            except (OSError, NotImplementedError):
                self.skipTest("Hard links are unavailable")
            preview = filename_rename.preview_image_location_renames(selected_paths=[source])
            self.assertEqual(preview["items"][0]["reason"], "target_exists")
            target.unlink()
        preview = filename_rename.preview_image_location_renames(selected_paths=[source])
        self.assertEqual(preview["ready_count"], 1)
        result = filename_rename.rename_image_locations_to_match_people(
            selected_paths=[source], confirmed_targets={source: str(target)}
        )
        self.assertEqual(result["renamed_count"], 1)
        self.assertIn(target.name, os.listdir(self.root))
        self.assertNotIn("photo anna.jpg", os.listdir(self.root))

    def test_windows_paths_use_extended_length_and_utf16_units(self):
        with patch.object(filename_rename.os, "name", "nt"):
            self.assertIsNone(filename_validation_error("😀" * 125 + ".jpg", 255))
            self.assertEqual(filename_validation_error("😀" * 126 + ".jpg", 255), "filename_too_long")
            self.assertEqual(filename_validation_error("COM1.jpg", 255), "invalid_filename")
            with (
                patch.object(filename_rename.os, "lstat", return_value=RENAME_FILE_INFO) as lstat_file,
                patch.object(filename_rename.os.path, "lexists", return_value=False),
            ):
                source = "C:/" + ("folder/" * 45) + "photo.jpg"
                _, reason, _ = filename_rename._rename_destination(
                    {"path": source, "proposed_filename": "photo Anna.jpg"}
                )
                self.assertIsNone(reason)
                self.assertTrue(lstat_file.call_args.args[0].startswith("\\\\?\\C:\\"))
                too_long = "C:/" + ("folder/" * 5000) + "photo.jpg"
                _, reason, _ = filename_rename._rename_destination(
                    {"path": too_long, "proposed_filename": "photo Anna.jpg"}
                )
                self.assertEqual(reason, "filename_too_long")

    def test_person_filters_casefold_names_and_preserve_multi_person_and_unknown(self):
        with closing(schema.get_conn()) as conn:
            anne = self._cluster(conn, "Änne")
            street = self._cluster(conn, "Straße")
            both_id, both_path = self._photo(conn, "both.jpg", [anne, street])
            self._photo(conn, "one.jpg", [anne])
            unknown_id, _ = self._photo(conn, "unknown.jpg", [anne, None])
            conn.commit()

        filters = {"persons": ["änNe", "STRASSE", "Änne"]}
        rows, total = image_listing.list_images_page(**filters)
        self.assertEqual({row["image_id"] for row in rows}, {both_id})
        self.assertEqual(total, 1)
        page, _ = filename_rename.list_filename_rename_candidates(**filters)
        self.assertEqual([item["path"] for item in page], [both_path])
        rows, total = image_listing.list_images_page(persons=["ÄNNE", "unbekannt"])
        self.assertEqual({row["image_id"] for row in rows}, {unknown_id})
        self.assertEqual(total, 1)

    def test_cold_first_page_builds_only_the_head_of_a_large_library(self):
        with closing(schema.get_conn()) as conn:
            cluster = self._cluster(conn, "Kai")
            for index in range(600):
                self._photo(conn, f"photo-{index:04d}.jpg", [cluster], f"2026-01-{index % 28 + 1:02d}T00:00:00")
            conn.commit()
        storage.app_cache.clear()
        built = []
        original = filename_rename._build_filename_rename_candidates_from_rows

        def counting(rows, **kwargs):
            built.append(len({row["location_id"] for row in rows}))
            return original(rows, **kwargs)

        with (
            patch.object(filename_rename, "_build_filename_rename_candidates_from_rows", counting),
            patch.object(filename_rename, "_build_full_list_in_background"),
        ):
            page, total = filename_rename.list_filename_rename_candidates(limit=100, offset=0, allow_prefix=True)
        self.assertEqual((len(page), total), (100, None))
        self.assertEqual(len(built), 1)
        self.assertLess(built[0], 200)  # The head plus ties, not all 600 photos.


class RenameCandidateWarmupTest(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        self.cached = False
        self.last_used = float("-inf")
        self.idle = True
        self.admitted = True
        self.built = 0

    def warmup(self, **options):
        def warm():
            self.built += 1
            self.cached = True

        @contextmanager
        def slot():
            yield self.admitted

        return RenameCandidateWarmup(
            lambda: self.idle,
            work_slot=slot,
            startup_reads=None,
            warm=warm,
            is_cached=lambda: self.cached,
            last_used=lambda: self.last_used,
            clock=lambda: self.now,
            **options,
        )

    def test_builds_once_after_start_when_idle_even_if_never_used(self):
        warmup = self.warmup()
        self.assertTrue(warmup.warm_once())
        self.assertFalse(warmup.warm_once())  # Already cached.
        self.assertEqual(self.built, 1)

    def test_waits_for_a_free_work_slot(self):
        warmup = self.warmup()
        self.admitted = False
        self.assertFalse(warmup.warm_once())
        self.assertEqual(self.built, 0)
        self.admitted = True
        self.assertTrue(warmup.warm_once())

    def test_first_build_does_not_wait_for_idle_but_rebuilds_do(self):
        warmup = self.warmup()
        self.idle = False
        self.assertTrue(warmup.warm_once())  # Start-up work is what makes the first read slow.
        self.cached = False
        self.last_used = self.now
        self.assertFalse(warmup.warm_once())
        self.idle = True
        self.assertTrue(warmup.warm_once())
        self.assertEqual(self.built, 2)

    def test_first_build_runs_without_a_slot_when_the_scheduler_stays_closed(self):
        built = threading.Event()

        @contextmanager
        def closed():
            yield False

        warmup = RenameCandidateWarmup(
            lambda: True,
            work_slot=closed,
            warm=built.set,
            is_cached=lambda: built.is_set(),
            startup_reads=None,
            startup_delay_seconds=0,
            first_build_patience_seconds=0.3,
            poll_seconds=30,
        )
        warmup.start()
        self.assertTrue(built.wait(3))
        self.assertTrue(warmup.stop())

    def test_first_build_does_not_wait_for_a_work_slot(self):
        built = threading.Event()
        slot_requests = []

        @contextmanager
        def slot():
            slot_requests.append(1)
            yield True

        warmup = RenameCandidateWarmup(
            lambda: True,
            work_slot=slot,
            warm=built.set,
            is_cached=lambda: built.is_set(),
            startup_reads=None,
            poll_seconds=30,
        )
        warmup.start()
        self.assertTrue(built.wait(3))
        self.assertTrue(warmup.stop())
        self.assertEqual(slot_requests, [])  # Other start-up work may hold the only slot.

    def test_background_work_waits_for_the_start_up_reads_but_never_stalls(self):
        release = threading.Event()
        self.addCleanup(release.set)
        warmup = RenameCandidateWarmup(
            lambda: True,
            warm=lambda: None,
            is_cached=lambda: True,
            startup_reads=release.wait,
            poll_seconds=30,
        )
        self.assertFalse(warmup.wait_for_startup_reads(30))  # Not started: nothing to wait for.
        warmup.start()
        started = time.monotonic()
        self.assertFalse(warmup.wait_for_startup_reads(0.2))  # The hold is bounded.
        self.assertFalse(warmup.wait_for_startup_reads(30, keep_waiting=lambda: False))  # A stopping worker.
        self.assertLess(time.monotonic() - started, 2)
        waited = []
        waiter = threading.Thread(target=lambda: waited.append(warmup.wait_for_startup_reads(30)))
        waiter.start()
        time.sleep(0.05)
        self.assertEqual(waited, [])
        release.set()
        waiter.join(3)
        self.assertEqual(waited, [True])
        self.assertTrue(warmup.wait_for_startup_reads(0))
        self.assertTrue(warmup.stop())

    def test_review_workers_start_after_the_start_up_reads(self):
        from backend import app

        calls = []
        with (
            patch.object(
                app.rename_candidate_warmup,
                "wait_for_startup_reads",
                side_effect=lambda timeout, running: calls.append(("wait", timeout)),
            ),
            patch.object(
                app,
                "remember_published_person_suggestion_inputs",
                side_effect=lambda running: calls.append("remember") or True,
            ),
        ):
            self.assertTrue(app._prepare_person_suggestions(lambda: True))
            self.assertFalse(app._prepare_person_suggestions(lambda: False))  # Stopped while waiting.
            app.assignment_review_worker._prepare(lambda: True)
        hold = ("wait", app.STARTUP_READS_HOLD_SECONDS)
        self.assertEqual(calls, [hold, "remember", hold, hold])
        self.assertIs(app.person_suggestion_worker._prepare, app._prepare_person_suggestions)

    def test_thread_runs_the_other_start_up_reads_after_the_list(self):
        order = []
        warmup = RenameCandidateWarmup(
            lambda: True,
            warm=lambda: order.append("list"),
            is_cached=lambda: bool(order),
            startup_reads=lambda: order.append("reads"),
            startup_delay_seconds=0,
            poll_seconds=0.01,
        )
        warmup.start()
        deadline = time.monotonic() + 2
        while len(order) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(warmup.stop())
        self.assertEqual(order, ["list", "reads"])

    def test_rebuilds_after_an_invalidation_only_while_the_page_was_used_recently(self):
        warmup = self.warmup(recent_use_seconds=600)
        self.assertTrue(warmup.warm_once())
        self.cached = False  # An image, person or setting change cleared the list.
        self.assertFalse(warmup.warm_once())
        self.last_used = self.now - 10
        self.assertTrue(warmup.warm_once())
        self.cached = False
        self.now += 601
        self.assertFalse(warmup.warm_once())
        self.assertEqual(self.built, 2)

    def test_thread_builds_in_the_background_and_survives_failures(self):
        built = threading.Event()
        calls = []

        def warm():
            calls.append(1)
            if len(calls) == 1:
                raise OSError("disk unavailable")
            built.set()

        warmup = RenameCandidateWarmup(
            lambda: True,
            warm=warm,
            is_cached=lambda: built.is_set(),
            startup_reads=None,
            startup_delay_seconds=0,
            poll_seconds=0.01,
        )
        with self.assertLogs("face_manager.rename_candidate_warmup", level="WARNING"):
            warmup.start()
            warmup.start()  # Idempotent.
            self.assertTrue(built.wait(2))
        self.assertTrue(warmup.stop())
        self.assertEqual(len(calls), 2)

    def test_first_build_starts_without_delay_before_the_other_library_workers(self):
        import inspect

        from backend import app

        # The first rename count waits for this build; every later start-up worker competes with it.
        delay = inspect.signature(RenameCandidateWarmup).parameters["startup_delay_seconds"].default
        self.assertEqual(delay, 0)
        source = inspect.getsource(app.lifespan)
        warmup = source.index("rename_candidate_warmup.start()")
        self.assertLess(source.index("_publish_imports(library_replaced=True)"), warmup)
        self.assertLess(source.index("run_startup_repairs()"), warmup)
        for worker in (
            "face_thumbnail_warmup_queue",
            "person_suggestion_worker",
            "assignment_review_worker",
            "shared_library_preview",
            "geo_backfill",
        ):
            with self.subTest(worker=worker):
                self.assertLess(warmup, source.index(f"{worker}.start()"))

    def test_stop_during_the_startup_delay_never_builds(self):
        warm = MagicMock()
        warmup = RenameCandidateWarmup(
            lambda: True,
            warm=warm,
            is_cached=lambda: False,
            startup_reads=None,
            startup_delay_seconds=30,
        )
        warmup.start()
        self.assertTrue(warmup.stop())
        warm.assert_not_called()

    def test_default_list_warm_up_fills_the_cache_that_the_count_reads(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(schema, "DB_PATH", str(Path(directory) / "database.sqlite")):
                storage.app_cache.clear()
                self.addCleanup(storage.app_cache.clear)
                schema.init_db()
                with closing(schema.get_conn()) as conn:
                    person = conn.execute("INSERT INTO person(name) VALUES ('Kai')").lastrowid
                    cluster = conn.execute("INSERT INTO cluster(person_id) VALUES (?)", (person,)).lastrowid
                    photo = Path(directory) / "a.jpg"
                    photo.touch()
                    image_id = conn.execute(
                        "INSERT INTO image(path,directory,filename) VALUES (?,?,?)", (str(photo), directory, "a.jpg")
                    ).lastrowid
                    conn.execute("INSERT INTO face(image_id,cluster_id) VALUES (?,?)", (image_id, cluster))
                    conn.execute(
                        "INSERT INTO image_location(image_id,path,directory,filename) VALUES (?,?,?,?)",
                        (image_id, str(photo), directory, "a.jpg"),
                    )
                    conn.commit()
                used_before = filename_rename.last_candidate_request_at()
                self.assertFalse(filename_rename.default_filename_rename_candidates_cached())
                self.assertEqual(filename_rename.warm_default_filename_rename_candidates(), 1)
                self.assertTrue(filename_rename.default_filename_rename_candidates_cached())
                # Warming is not use of the page: it must not keep itself alive.
                self.assertEqual(filename_rename.last_candidate_request_at(), used_before)
                with patch.object(filename_rename, "_load_all_filename_rename_candidates") as load:
                    self.assertEqual(filename_rename.count_filename_rename_candidates(), 1)
                load.assert_not_called()
                self.assertGreater(filename_rename.last_candidate_request_at(), used_before)
                storage.invalidate_image_query_cache()
                self.assertFalse(filename_rename.default_filename_rename_candidates_cached())


if __name__ == "__main__":
    unittest.main()
