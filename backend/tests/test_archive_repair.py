import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from backend.db import schema
from backend.services.assignment_review_metadata import dismiss_evidence
from backend.services.archive_repair import (
    apply_archive_repair,
    dismiss_archive_repair,
    preview_archive_repair,
    register_archive_repair_snapshot,
    undo_archive_repair,
)


class ArchiveRepairTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)
        self.database = self.directory / "library.sqlite"
        database_override = patch.object(schema, "DB_PATH", str(self.database))
        database_override.start()
        self.addCleanup(database_override.stop)
        schema.init_db(scan_sources=False)
        self.change("""
            INSERT INTO person(id, name) VALUES (1, 'Andrea'), (2, 'Bernhard');
            INSERT INTO cluster(id, label, person_id) VALUES (1, 'Andrea', 1), (2, 'Bernhard', 2);
            INSERT INTO image(id, path, directory, filename, content_hash, processed_at,
                              raw_width, raw_height, exif_orientation)
            VALUES (1, 'photo.jpg', '', 'photo.jpg', printf('%064d', 1), '2025-04-01 14:00:00', 500, 500, 1),
                   (2, 'other.jpg', '', 'other.jpg', printf('%064d', 2), '2025-04-01 14:00:03', 500, 500, 1);
            INSERT INTO face(id, image_id, cluster_id, bbox_x, bbox_y, bbox_w, bbox_h)
            VALUES (1, 1, 1, 15, 30, 80, 80), (2, 1, 1, 200, 30, 80, 80), (3, 2, 2, 50, 30, 80, 80);
        """)

    def change(self, sql):
        with closing(schema.get_conn()) as connection, connection:
            connection.executescript(sql)

    def faces(self, source=None):
        connector = sqlite3.connect(source) if source else schema.get_conn()
        with closing(connector) as connection:
            return [
                tuple(row) for row in connection.execute("SELECT id, cluster_id, review_status FROM face ORDER BY id")
            ]

    def snapshot(self, name, *, folder="update-backups"):
        path = self.directory / folder / name
        path.parent.mkdir(exist_ok=True)
        with closing(schema.get_conn()) as connection, closing(sqlite3.connect(path)) as target:
            connection.backup(target)
            target.execute("PRAGMA journal_mode = DELETE")
        return path

    def test_startup_detaches_only_explicit_archives_and_keeps_recovery_copy(self):
        self.change(
            "UPDATE face SET review_status = 'unknown_person' WHERE id = 1; "
            "UPDATE face SET review_status = 'not_face' WHERE id = 3;"
        )
        # A failed backup must not silently repair anything.
        with patch("backend.services.archive_repair._save_recovery_copy", side_effect=OSError("full")):
            with self.assertLogs("face_manager.archive_repair", "WARNING"):
                schema.init_db(scan_sources=False)
        self.assertEqual(self.faces(), [(1, 1, "unknown_person"), (2, 1, "active"), (3, 2, "not_face")])
        schema.init_db(scan_sources=False)
        schema.init_db(scan_sources=False)
        self.assertEqual(self.faces(), [(1, None, "unknown_person"), (2, 1, "active"), (3, None, "not_face")])
        self.assertEqual(preview_archive_repair()["automatic_repaired"], 2)
        snapshots = list((self.directory / "archive-repair-backups").glob("*.sqlite"))
        self.assertEqual(len(snapshots), 1)
        self.assertEqual(self.faces(snapshots[0]), [(1, 1, "unknown_person"), (2, 1, "active"), (3, 2, "not_face")])

    def test_preview_confirmation_undo_and_stale_selection(self):
        self.change(
            "UPDATE face SET review_status = 'unknown_person', cluster_id = NULL WHERE id = 1; "
            "UPDATE face SET review_status = 'not_face', cluster_id = NULL WHERE id = 3;"
        )
        self.snapshot("database-0.17.0-pre.sqlite")
        self.change("UPDATE face SET review_status = 'active', cluster_id = 1 WHERE id IN (1, 3);")
        preview = preview_archive_repair()
        self.assertEqual(preview["checked_backups"], 1)
        self.assertEqual(preview["skipped_conflicts"], 0)
        self.assertEqual(
            [(row["face_id"], row["restore_status"]) for row in preview["candidates"]],
            [(1, "unknown_person"), (3, "not_face")],
        )
        self.assertEqual(self.faces(), [(1, 1, "active"), (2, 1, "active"), (3, 1, "active")])
        old_token = preview["candidates"][0]["token"]
        self.change("UPDATE face SET bbox_x = 16 WHERE id = 1;")
        with self.assertRaises(LookupError):
            apply_archive_repair([old_token])
        token = preview_archive_repair()["candidates"][0]["token"]
        applied = apply_archive_repair([token])
        self.assertEqual(applied["count"], 1)
        self.assertEqual(preview_archive_repair()["latest_batch"], applied)
        self.assertEqual(self.faces(), [(1, None, "unknown_person"), (2, 1, "active"), (3, 1, "active")])
        self.assertEqual(undo_archive_repair(applied["batch_id"]), applied)
        self.assertEqual(self.faces(), [(1, 1, "active"), (2, 1, "active"), (3, 1, "active")])
        with self.assertRaises(LookupError):
            undo_archive_repair(applied["batch_id"])

    def test_old_lineage_matches_but_ambiguous_and_conflicting_evidence_never_proposes(self):
        self.change("UPDATE face SET review_status = 'unknown_person', cluster_id = NULL WHERE id IN (1, 3);")
        legacy = self.snapshot("old-manual.sqlite", folder="repair-snapshots")
        with closing(sqlite3.connect(legacy)) as backup, backup:
            backup.execute("DELETE FROM app_settings WHERE key = 'archive_repair_library_lineage'")
        self.change(
            "UPDATE face SET review_status = 'active', cluster_id = 1 WHERE id = 1; "
            "UPDATE face SET review_status = 'active', cluster_id = 2 WHERE id = 3;"
        )
        self.assertEqual(len(preview_archive_repair()["candidates"]), 2)

        self.change(
            "INSERT INTO face(id, image_id, cluster_id, bbox_x, bbox_y, bbox_w, bbox_h) "
            "VALUES (4, 1, 1, 16, 30, 80, 80);"
        )
        self.snapshot("database-before-restore-conflicting.sqlite", folder="restore-backups")
        result = preview_archive_repair()
        self.assertEqual(result["checked_backups"], 2)
        self.assertEqual(result["candidates"], [])
        self.assertEqual(result["skipped_conflicts"], 3)

    def test_undo_refuses_to_overwrite_a_later_edit(self):
        self.change("UPDATE face SET review_status = 'unknown_person', cluster_id = NULL WHERE id = 1;")
        self.snapshot("database-0.17.0-pre.sqlite")
        self.change("UPDATE face SET review_status = 'active', cluster_id = 1 WHERE id = 1;")
        token = preview_archive_repair()["candidates"][0]["token"]
        batch = apply_archive_repair([token])
        self.change("UPDATE face SET review_status = 'active', cluster_id = 2 WHERE id = 1;")
        with self.assertRaises(LookupError):
            undo_archive_repair(batch["batch_id"])
        self.assertEqual(self.faces()[0], (1, 2, "active"))
        self.change("UPDATE face SET review_status = 'unknown_person', cluster_id = NULL WHERE id = 1;")
        with self.assertRaises(LookupError):
            undo_archive_repair(batch["batch_id"])
        self.assertEqual(self.faces()[0], (1, None, "unknown_person"))

    def test_other_library_and_inconsistent_raw_geometry_do_not_propose(self):
        self.change("UPDATE face SET review_status = 'not_face', cluster_id = NULL WHERE id = 1;")
        other = self.snapshot("database-0.17.0-other.sqlite")
        with closing(sqlite3.connect(other)) as backup, backup:
            backup.execute(
                "UPDATE app_settings SET value = 'other-lineage' WHERE key = 'archive_repair_library_lineage'"
            )
        self.change("UPDATE image SET exif_orientation = 3 WHERE id = 1;")
        self.snapshot("database-pre-share-before.sqlite", folder="shared-library-backups")
        self.change(
            "UPDATE face SET review_status = 'active', cluster_id = 1 WHERE id = 1; "
            "UPDATE image SET exif_orientation = 1 WHERE id = 1;"
        )
        result = preview_archive_repair()
        self.assertEqual(result["checked_backups"], 1)
        self.assertEqual(result["candidates"], [])
        self.assertEqual(result["skipped_conflicts"], 0)

    def test_registers_an_exported_backup_without_replacing_current_library(self):
        self.change("UPDATE face SET review_status = 'unknown_person', cluster_id = NULL WHERE id = 1;")
        manual = self.snapshot("my-export.sqlite", folder="outside-managed-snapshots")
        self.change(
            "UPDATE face SET review_status = 'active', cluster_id = 1 WHERE id = 1; "
            "UPDATE image SET filename = 'new name.jpg' WHERE id = 1;"
        )
        payload = manual.read_bytes()
        self.assertEqual(preview_archive_repair()["checked_backups"], 0)
        registered = register_archive_repair_snapshot(payload)
        self.assertEqual(register_archive_repair_snapshot(payload), registered)
        files = list((self.directory / "repair-snapshots").iterdir())
        self.assertEqual([file.name for file in files], [registered["snapshot_name"]])
        self.assertEqual(files[0].read_bytes(), payload)
        self.assertEqual(self.faces()[0], (1, 1, "active"))
        self.assertEqual(preview_archive_repair()["candidates"][0]["photo_filename"], "new name.jpg")

    def test_cannot_register_foreign_malformed_or_incomplete_export(self):
        other = self.snapshot("other.sqlite", folder="outside-managed-snapshots")
        with closing(sqlite3.connect(other)) as backup, backup:
            backup.execute(
                "UPDATE app_settings SET value = 'other-lineage' WHERE key = 'archive_repair_library_lineage'"
            )
        with self.assertRaisesRegex(ValueError, "nicht nachweisbar"):
            register_archive_repair_snapshot(other.read_bytes())
        with self.assertRaisesRegex(ValueError, "keine gültige"):
            register_archive_repair_snapshot(b"not SQLite")
        with self.assertRaisesRegex(ValueError, "keine gültige"):
            register_archive_repair_snapshot(other.read_bytes()[:4096])
        with closing(sqlite3.connect(other)) as backup, backup:
            backup.execute("DROP TABLE face")
        with self.assertRaisesRegex(ValueError, "keine gültige"):
            register_archive_repair_snapshot(other.read_bytes())
        self.assertEqual(list((self.directory / "repair-snapshots").iterdir()), [])

    def test_person_and_face_scope_keep_other_faces_in_the_geometry_check(self):
        self.change("UPDATE face SET review_status = 'unknown_person', cluster_id = NULL WHERE id = 1;")
        self.snapshot("database-older.sqlite")
        self.change("UPDATE face SET review_status = 'active', cluster_id = 1 WHERE id = 1;")
        self.assertEqual(preview_archive_repair(person_id=2)["candidates"], [])
        self.assertEqual(preview_archive_repair(person_id=1, face_id=2)["candidates"], [])
        scoped = preview_archive_repair(person_id=1, face_id=1, limit=1)
        self.assertEqual(scoped["scope"], {"person_id": 1, "face_id": 1})
        self.assertEqual(scoped["candidate_count"], 1)
        self.assertEqual(
            scoped["candidates"][0] | {"token": None, "source_date": None},
            {
                "face_id": 1,
                "image_id": 1,
                "person_id": 1,
                "cluster_id": 1,
                "review_status": "active",
                "person_name": "Andrea",
                "photo_filename": "photo.jpg",
                "restore_status": "unknown_person",
                "source_name": "database-older.sqlite",
                "token": None,
                "source_date": None,
                "dismissed": False,
                "assignment_origin": "unknown",
                "is_trusted": False,
            },
        )
        self.change(
            "INSERT INTO face(id, image_id, cluster_id, bbox_x, bbox_y, bbox_w, bbox_h) "
            "VALUES (4, 1, 2, 16, 30, 80, 80);"
        )
        scoped = preview_archive_repair(person_id=1, face_id=1)
        self.assertEqual(scoped["candidates"], [])
        self.assertEqual(scoped["skipped_conflicts"], 1)

    def test_scopes_and_pages_find_evidence_beyond_the_legacy_cap(self):
        self.change("""
            WITH RECURSIVE numbers(id) AS (SELECT 4 UNION ALL SELECT id + 1 FROM numbers WHERE id < 208)
            INSERT INTO image(id, path, directory, filename, content_hash, raw_width, raw_height, exif_orientation)
            SELECT id, printf('%d.jpg', id), '', printf('%d.jpg', id), printf('%064d', id), 500, 500, 1 FROM numbers;
            INSERT INTO face(id, image_id, review_status, bbox_x, bbox_y, bbox_w, bbox_h)
            SELECT id, id, 'unknown_person', 20, 20, 80, 80 FROM image WHERE id >= 4;
        """)
        self.snapshot("database-older.sqlite")
        self.change(
            "UPDATE face SET review_status = 'active', cluster_id = CASE WHEN id = 208 THEN 1 ELSE 2 END WHERE id >= 4;"
        )
        limited = preview_archive_repair()
        self.assertEqual((len(limited["candidates"]), limited["candidate_count"]), (200, 205))
        self.assertTrue(limited["truncated"])
        self.assertTrue(limited["has_more"])
        self.assertFalse(limited["scan_limited"])
        page = preview_archive_repair(offset=200, limit=5)
        self.assertEqual([item["face_id"] for item in page["candidates"]], list(range(204, 209)))
        self.assertFalse(page["has_more"])
        self.assertFalse(page["truncated"])
        profile = preview_archive_repair(person_id=1, limit=5)
        self.assertEqual([item["face_id"] for item in profile["candidates"]], [208])
        token = page["candidates"][-1]["token"]
        self.assertEqual(profile["candidates"][0]["token"], token)
        with self.assertRaises(LookupError):
            apply_archive_repair([token], person_id=2)
        self.assertEqual(apply_archive_repair([token])["count"], 1)
        self.assertEqual(self.faces()[-1], (208, None, "unknown_person"))

    def test_dismissal_is_durable_but_new_face_geometry_is_new_evidence(self):
        self.change("UPDATE face SET review_status = 'not_face', cluster_id = NULL WHERE id = 1;")
        self.snapshot("database-older.sqlite")
        self.change("UPDATE face SET review_status = 'active', cluster_id = 1 WHERE id = 1;")
        scoped = preview_archive_repair(person_id=1, face_id=1)
        token = scoped["candidates"][0]["token"]
        with self.assertRaises(LookupError):
            dismiss_archive_repair([token], person_id=2)
        with self.assertRaises(LookupError):
            dismiss_archive_repair([token], face_id=2)
        self.assertEqual(dismiss_archive_repair([token], person_id=1, face_id=1), {"count": 1})
        self.assertEqual(self.faces()[0], (1, 1, "active"))
        self.assertEqual(list((self.directory / "archive-repair-backups").glob("*.sqlite")), [])
        with self.assertRaises(LookupError):
            apply_archive_repair([token])
        schema.init_db(scan_sources=False)
        self.change(
            "INSERT INTO cluster(id, label, person_id) VALUES (8, 'New grouping', 1); "
            "UPDATE face SET cluster_id = 8 WHERE id = 1;"
        )
        hidden = preview_archive_repair(person_id=1, face_id=1, limit=5)
        self.assertEqual((hidden["candidate_count"], hidden["dismissed_count"]), (0, 1))
        dismissed = preview_archive_repair(person_id=1, face_id=1, limit=5, include_dismissed=True)
        self.assertTrue(dismissed["candidates"][0]["dismissed"])
        self.change("UPDATE face SET bbox_x = 16 WHERE id = 1;")
        changed = preview_archive_repair(person_id=1, face_id=1)
        self.assertEqual((changed["candidate_count"], changed["dismissed_count"]), (1, 0))
        self.assertFalse(changed["candidates"][0]["dismissed"])

    def test_reports_used_foreign_and_unavailable_sources(self):
        self.change("UPDATE face SET review_status = 'unknown_person', cluster_id = NULL WHERE id = 1;")
        self.snapshot("database-older.sqlite")
        other = self.snapshot("database-other.sqlite")
        with closing(sqlite3.connect(other)) as backup, backup:
            backup.execute("UPDATE app_settings SET value = 'other' WHERE key = 'archive_repair_library_lineage'")
        other.with_name("database-unreadable.sqlite").write_bytes(b"not SQLite")
        self.change("UPDATE face SET review_status = 'active', cluster_id = 1 WHERE id = 1;")
        result = preview_archive_repair(person_id=1, limit=5)
        self.assertEqual((result["available_backups"], result["checked_backups"], result["skipped_backups"]), (3, 1, 2))
        self.assertEqual(
            {source["name"]: source["state"] for source in result["backup_sources"]},
            {
                "database-older.sqlite": "checked",
                "database-other.sqlite": "foreign",
                "database-unreadable.sqlite": "unavailable",
            },
        )
        self.assertEqual(result["candidates"][0]["source_name"], "database-older.sqlite")
        self.assertEqual(result["candidates"][0]["restore_status"], "unknown_person")

    def assignment_metadata(self, face_id=1):
        with closing(schema.get_conn()) as connection:
            assignment = connection.execute(
                "SELECT provenance, trusted_person_id FROM face_assignment_metadata WHERE face_id = ?",
                (face_id,),
            ).fetchone()
            rejected = connection.execute(
                "SELECT person_id FROM face_person_rejection WHERE face_id = ? ORDER BY person_id",
                (face_id,),
            )
            return tuple(assignment) if assignment is not None else None, [row[0] for row in rejected]

    def test_confirmed_archive_undo_restores_provenance_trust_and_existing_rejection(self):
        self.change("UPDATE face SET review_status = 'unknown_person', cluster_id = NULL WHERE id = 1;")
        self.snapshot("database-older.sqlite")
        self.change(
            "UPDATE face SET review_status = 'active', cluster_id = 1 WHERE id = 1; "
            "INSERT INTO face_assignment_metadata VALUES (1, 'accepted', 1); "
            "INSERT INTO face_person_rejection VALUES (1, 2);"
        )
        candidate = preview_archive_repair(person_id=1)["candidates"][0]
        self.assertEqual(candidate["assignment_origin"], "confirmed")
        self.assertTrue(candidate["is_trusted"])
        batch = apply_archive_repair([candidate["token"]], person_id=1)
        self.assertEqual(self.assignment_metadata(), (None, [2]))
        self.assertEqual(self.faces()[0], (1, None, "unknown_person"))
        undo_archive_repair(batch["batch_id"])
        self.assertEqual(self.assignment_metadata(), (("accepted", 1), [2]))
        self.assertEqual(self.faces()[0], (1, 1, "active"))

    def test_assignment_review_edits_block_undo_even_after_restoring_metadata(self):
        self.change("UPDATE face SET review_status = 'unknown_person', cluster_id = NULL WHERE id = 1;")
        self.snapshot("database-older.sqlite")
        self.change("UPDATE face SET review_status = 'active', cluster_id = 1 WHERE id = 1;")
        candidate = preview_archive_repair()["candidates"][0]
        batch = apply_archive_repair([candidate["token"]])
        self.change(
            "INSERT INTO face_person_rejection VALUES (1, 2); "
            "DELETE FROM face_person_rejection WHERE face_id = 1 AND person_id = 2;"
        )
        self.assertEqual(self.assignment_metadata(), (None, []))
        with self.assertRaises(LookupError):
            undo_archive_repair(batch["batch_id"])
        self.assertEqual(self.faces()[0], (1, None, "unknown_person"))

    def test_legacy_archive_batch_still_undoes_without_erasing_rejection(self):
        self.change("UPDATE face SET review_status = 'unknown_person', cluster_id = NULL WHERE id = 1;")
        self.snapshot("database-older.sqlite")
        self.change(
            "UPDATE face SET review_status = 'active', cluster_id = 1 WHERE id = 1; "
            "INSERT INTO face_person_rejection VALUES (1, 2);"
        )
        token = preview_archive_repair()["candidates"][0]["token"]
        batch = apply_archive_repair([token])
        with closing(schema.get_conn()) as connection, connection:
            journal = connection.execute(
                "SELECT faces_before FROM archive_repair_batch WHERE id = ?",
                (batch["batch_id"],),
            ).fetchone()[0]
            connection.execute(
                "UPDATE archive_repair_batch SET faces_before = ? WHERE id = ?",
                (json.dumps([entry[:2] for entry in json.loads(journal)]), batch["batch_id"]),
            )
        undo_archive_repair(batch["batch_id"])
        self.assertEqual(self.faces()[0], (1, 1, "active"))
        self.assertEqual(self.assignment_metadata(), (None, [2]))

    def test_history_head_only_appears_in_a_scope_containing_its_whole_batch(self):
        self.change("UPDATE face SET review_status = 'unknown_person', cluster_id = NULL WHERE id IN (1, 3);")
        self.snapshot("database-older.sqlite")
        self.change(
            "UPDATE face SET review_status = 'active', cluster_id = 1 WHERE id = 1; "
            "UPDATE face SET review_status = 'active', cluster_id = 2 WHERE id = 3;"
        )
        candidates = preview_archive_repair()["candidates"]
        first = apply_archive_repair([candidates[0]["token"]])
        self.assertEqual(preview_archive_repair(person_id=1)["latest_batch"], first)
        self.assertEqual(preview_archive_repair(person_id=1, face_id=1)["latest_batch"], first)
        self.assertIsNone(preview_archive_repair(person_id=2)["latest_batch"])
        self.assertIsNone(preview_archive_repair(face_id=2)["latest_batch"])
        undo_archive_repair(first["batch_id"])
        mixed = apply_archive_repair([item["token"] for item in preview_archive_repair()["candidates"]])
        self.assertEqual(preview_archive_repair()["latest_batch"], mixed)
        self.assertIsNone(preview_archive_repair(person_id=1)["latest_batch"])
        self.assertIsNone(preview_archive_repair(person_id=2)["latest_batch"])

    def test_opt_in_conflicts_are_paged_after_usable_cases_and_have_no_repair_token(self):
        self.change("UPDATE face SET review_status = 'unknown_person', cluster_id = NULL WHERE id IN (1, 2, 3);")
        self.snapshot("database-old.sqlite")
        self.change("UPDATE face SET review_status = 'not_face' WHERE id IN (2, 3);")
        self.snapshot("database-disagreeing.sqlite")
        self.change(
            "UPDATE face SET review_status = 'active', cluster_id = CASE WHEN id = 3 THEN 2 ELSE 1 END; "
            "INSERT INTO face_assignment_metadata VALUES (2, 'manual', 1);"
        )
        legacy = preview_archive_repair(person_id=1, limit=1)
        self.assertNotIn("conflicts", legacy)
        self.assertEqual(legacy["skipped_conflicts"], 1)
        self.assertFalse(legacy["has_more"])
        first = preview_archive_repair(person_id=1, limit=1, include_conflicts=True)
        self.assertEqual((first["review_count"], first["candidate_count"]), (2, 1))
        self.assertTrue(first["has_more"])
        self.assertEqual(first["candidates"][0]["face_id"], 1)
        self.assertEqual(first["conflicts"], [])
        second = preview_archive_repair(person_id=1, offset=1, limit=1, include_conflicts=True)
        self.assertEqual(second["candidates"], [])
        self.assertFalse(second["has_more"])
        case = second["conflicts"][0]
        self.assertEqual(case["face_id"], 2)
        self.assertEqual(case["reason"], "conflicting_backup_evidence")
        self.assertEqual((case["assignment_origin"], case["is_trusted"]), ("manual", True))
        self.assertNotIn("token", case)
        self.assertNotIn("archive_token", case)
        self.assertNotIn("restore_status", case)
        with self.assertRaises(LookupError):
            apply_archive_repair([case["id"]], face_id=2)
        exact = preview_archive_repair(face_id=2, include_conflicts=True)
        self.assertEqual(exact["conflicts"], [case])
        self.assertEqual(exact["skipped_conflicts"], 1)
        self.assertTrue(dismiss_evidence(case["id"]))
        after = preview_archive_repair(person_id=1, limit=1, include_conflicts=True)
        self.assertEqual(after["review_count"], 1)
        self.assertFalse(after["has_more"])
        self.assertEqual(after["skipped_conflicts"], 1)
        self.assertEqual(preview_archive_repair(person_id=2, include_conflicts=True)["review_count"], 1)
