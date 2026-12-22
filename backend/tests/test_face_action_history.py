import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier
from unittest.mock import Mock, patch

from fastapi import HTTPException

from backend import app
from backend.db import schema
from backend.services import reclustering
from backend.services import face_action_history, storage
from backend.services.shared_libraries import SharedLibraries
from backend.tests.background_support import stop_background_tasks
from backend.tests.router_endpoints import person_endpoints


class FaceActionHistoryTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        db_path = Path(temporary.name) / "test.sqlite"
        database_override = patch.object(schema, "DB_PATH", str(db_path))
        database_override.start()
        self.addCleanup(database_override.stop)
        # Runs first: undo can queue placement work that writes into the folder.
        self.addCleanup(stop_background_tasks)
        schema.init_db(scan_sources=False)
        self.execute("""
            INSERT INTO image(id, path, directory, filename)
            VALUES (1, 'photo-a.jpg', '', 'photo-a.jpg'), (2, 'photo-b.jpg', '', 'photo-b.jpg');
            INSERT INTO person(id, name) VALUES (1, 'Anna'), (2, 'Ben');
            INSERT INTO cluster(id, label, person_id) VALUES (7, 'Ausgangsgruppe', 1), (8, 'Archiv', NULL);
            INSERT INTO face(id, image_id, cluster_id, review_status, bbox_x, bbox_y, bbox_w, bbox_h)
            VALUES (1, 1, 7, 'active', 10, 10, 10, 10), (2, 2, 7, 'active', 10, 10, 10, 10),
                   (3, 1, 8, 'unknown_person', 20, 20, 10, 10), (4, 1, NULL, 'active', 50, 50, 10, 10);
        """)

    def execute(self, sql):
        with closing(schema.get_conn()) as connection, connection:
            connection.executescript(sql)

    def faces(self):
        with closing(schema.get_conn()) as connection:
            return [
                tuple(row)
                for row in connection.execute("""
                SELECT f.id, f.cluster_id, f.review_status, p.name
                FROM face f LEFT JOIN cluster c ON c.id = f.cluster_id
                LEFT JOIN person p ON p.id = c.person_id ORDER BY f.id
            """)
            ]

    def replay(self, *, redo=False, history=None):
        history = history or app.api_face_action_history()
        action = history["redo"] if redo else history["undo"]
        payload = app._FaceActionReplay(
            action_id=action["id"],
            revision=history["revision"],
            library_id=history["library_id"],
        )
        return (app.api_redo_face_action if redo else app.api_undo_face_action)(payload)

    def test_real_entry_points_save_single_group_and_archive_actions(self):
        original = self.faces()
        assigned = app.api_batch_update_faces({"action": "assign_person", "face_ids": [1], "person_name": "Ben"})
        self.assertEqual(assigned["history_action"]["person_name"], "Ben")
        self.assertEqual(assigned["history_action"]["face_count"], 1)
        assigned_faces = self.faces()
        self.assertEqual(assigned_faces[0][3], "Ben")
        self.assertEqual(assigned_faces[1:], original[1:])
        history = app.api_face_action_history()
        self.assertEqual(history["undo"], assigned["history_action"])
        self.assertEqual(self.replay(history=history)["action"]["undone"], True)
        self.assertEqual(self.faces(), original)
        with self.assertRaises(HTTPException) as duplicate:
            self.replay(history=history)
        self.assertEqual(duplicate.exception.status_code, 409)
        self.replay(redo=True)
        self.assertEqual(self.faces(), assigned_faces)

        group = app.api_batch_update_faces({"action": "assign_person", "face_ids": [1, 2], "person_name": "Clara"})
        self.assertEqual(group["history_action"]["face_count"], 2)
        group_faces = self.faces()
        self.replay()
        self.assertEqual(self.faces(), assigned_faces)
        self.replay(redo=True)
        self.assertEqual(self.faces(), group_faces)

        for action, status in (("mark_unknown_person", "unknown_person"), ("mark_not_face", "not_face")):
            with self.subTest(action=action):
                before = self.faces()
                archive = app.api_batch_update_faces({"action": action, "face_ids": [1, 2]})
                self.assertEqual(archive["history_action"]["face_count"], 2)
                after = self.faces()
                self.assertEqual([row[2:] for row in after[:2]], [(status, None)] * 2)
                self.replay()
                self.assertEqual(self.faces(), before)
                self.replay(redo=True)
                self.assertEqual(self.faces(), after)

    def test_restoring_archived_faces_to_review_is_undoable(self):
        app.api_batch_update_faces({"action": "mark_not_face", "face_ids": [1, 2]})
        archived = self.faces()
        self.assertEqual([row[2:] for row in archived[:2]], [("not_face", None)] * 2)
        restored = app.api_batch_update_faces({"action": "restore_to_manual_review", "face_ids": [1, 2]})
        self.assertEqual(restored["history_action"]["action"], "restore_to_review")
        self.assertEqual(restored["history_action"]["face_count"], 2)
        reviewed = self.faces()
        self.assertEqual([row[2] for row in reviewed[:2]], ["active"] * 2)
        history = app.api_face_action_history()
        self.assertEqual(history["undo"], restored["history_action"])
        self.replay(history=history)
        self.assertEqual(self.faces(), archived)
        self.replay(redo=True)
        self.assertEqual(self.faces(), reviewed)
        self.replay()
        self.replay()
        self.assertEqual(self.faces()[:2], [(1, 7, "active", "Anna"), (2, 7, "active", "Anna")])

    def test_stack_is_persisted_and_a_new_action_invalidates_redo(self):
        app.api_batch_update_faces({"action": "assign_person", "face_ids": [1], "person_name": "Ben"})
        app.api_batch_update_faces({"action": "mark_not_face", "face_ids": [1]})
        after_two = self.faces()
        schema.init_db(scan_sources=False)
        first_undo = self.replay()
        self.assertEqual(self.faces()[0][2:], ("active", "Ben"))
        self.replay(history=first_undo["history"])
        self.assertEqual(self.faces()[0][2:], ("active", "Anna"))
        self.replay(redo=True)
        self.replay(redo=True)
        self.assertEqual(self.faces(), after_two)

        self.replay()
        obsolete = app.api_face_action_history()
        self.assertIsNotNone(obsolete["redo"])
        app.api_batch_update_faces({"action": "mark_not_face", "face_ids": [3]})
        self.assertIsNone(app.api_face_action_history()["redo"])
        with self.assertRaises(HTTPException) as rejected:
            self.replay(redo=True, history=obsolete)
        self.assertEqual(rejected.exception.status_code, 409)

    def test_parallel_replays_consume_an_action_revision_once(self):
        app.api_batch_update_faces({"action": "mark_not_face", "face_ids": [3]})
        history = app.api_face_action_history()
        start = Barrier(2)

        def attempt():
            start.wait(timeout=3)
            try:
                return self.replay(history=history)["status"]
            except HTTPException as conflict:
                return conflict.status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = sorted((result.result(timeout=5) for result in [pool.submit(attempt) for _ in range(2)]), key=str)
        # The loser either sees the consumed revision (409) or, on a slow machine, gives up
        # waiting for the winner's write (503 with Retry-After). A retry, as the UI does,
        # must then see the consumed revision.
        self.assertEqual(results[1], "ok")
        self.assertIn(results[0], (409, 503))
        if results[0] == 503:
            with self.assertRaises(HTTPException) as retried:
                self.replay(history=history)
            self.assertEqual(retried.exception.status_code, 409)
        self.assertEqual(self.faces()[2][2], "unknown_person")

    def test_background_regrouping_keeps_assignments_reversible(self):
        app.api_batch_update_faces({"action": "assign_person", "face_ids": [1], "person_name": "Ben"})
        prior_cluster = self.faces()[0][1]
        # A split or merge still gives the group a new ID; force that case.
        with patch.object(reclustering, "reuse_cluster_ids", side_effect=lambda partition, *_: (partition, [])):
            reclustering.recluster_all_active_faces()
        self.assertNotEqual(self.faces()[0][1], prior_cluster)
        self.assertEqual(self.faces()[0][3], "Ben")
        self.replay()
        self.assertEqual(self.faces()[0][3], "Anna")
        self.assertEqual(self.faces()[1][3], "Anna")
        self.replay(redo=True)
        self.assertEqual(self.faces()[0][1:], (prior_cluster, "active", "Ben"))

    def test_regrouping_that_keeps_cluster_ids_keeps_assignments_reversible(self):
        app.api_batch_update_faces({"action": "assign_person", "face_ids": [1], "person_name": "Ben"})
        before = self.faces()[:3]  # Face 4 has no group yet and receives one.
        reclustering.recluster_all_active_faces()
        self.assertEqual(self.faces()[:3], before)
        self.replay()
        self.assertEqual(self.faces()[0][3], "Anna")
        self.replay(redo=True)
        self.assertEqual(self.faces()[:3], before)

    def test_stale_expected_state_and_prior_library_id_are_rejected(self):
        history = app.api_face_action_history()
        with self.assertRaises(HTTPException) as rejected:
            app.api_batch_update_faces(
                {
                    "action": "mark_not_face",
                    "face_ids": [1],
                    "expected_faces": [{"id": 1, "cluster_id": 7, "review_status": "active", "person_name": "Ben"}],
                    "expected_library_id": history["library_id"],
                }
            )
        self.assertEqual(rejected.exception.status_code, 409)
        self.assertEqual(self.faces()[0][3], "Anna")
        batch = app.api_batch_update_faces({"action": "mark_not_face", "face_ids": [1]})
        with patch("backend.app.get_library_epoch", return_value="a-new-library"):
            with self.assertRaises(HTTPException) as moved:
                app.api_undo_face_action(
                    app._FaceActionReplay(
                        action_id=batch["history_action"]["id"],
                        library_id=history["library_id"],
                        revision=history["revision"] + 1,
                    )
                )
        self.assertEqual(moved.exception.status_code, 409)
        self.assertEqual(self.faces()[0][2], "not_face")

    def test_manual_changes_cannot_be_overwritten_even_if_a_value_is_restored(self):
        app.api_batch_update_faces({"action": "assign_person", "face_ids": [1], "person_name": "Ben"})
        before = self.faces()
        self.execute("UPDATE face SET bbox_x = 20 WHERE id = 1; UPDATE face SET bbox_x = 10 WHERE id = 1;")
        with self.assertRaises(HTTPException) as changed:
            self.replay()
        self.assertEqual(changed.exception.status_code, 409)
        self.assertEqual(self.faces(), before)

    def test_replay_never_changes_outside_members_of_a_reused_group(self):
        app.api_batch_update_faces({"action": "mark_unknown_person", "face_ids": [1, 2]})
        self.execute("UPDATE face SET cluster_id = 7 WHERE id = 4;")
        separate_member = self.faces()
        with self.assertRaises(HTTPException) as rejected:
            self.replay()
        self.assertEqual(rejected.exception.status_code, 409)
        self.assertEqual(self.faces(), separate_member)

    def test_assignment_and_replay_roll_back_if_history_write_or_restore_fails(self):
        original = self.faces()
        self.execute("""
            CREATE TRIGGER fail_action_journal BEFORE INSERT ON face_action_history
            BEGIN SELECT RAISE(ABORT, 'journal failure'); END;
        """)
        with self.assertRaises(sqlite3.IntegrityError):
            storage.assign_faces_to_person([1], "Ben", record_history=True)
        self.assertEqual(self.faces(), original)
        self.assertEqual(app.api_face_action_history()["entries"], [])
        self.execute("DROP TRIGGER fail_action_journal;")
        app.api_batch_update_faces({"action": "assign_person", "face_ids": [1], "person_name": "Ben"})
        action = app.api_face_action_history()
        changed = self.faces()

        real_restore = face_action_history._restore_states

        def fail_restore(*args):
            real_restore(*args)
            raise sqlite3.OperationalError("after writing")

        with patch.object(face_action_history, "_restore_states", side_effect=fail_restore):
            with self.assertRaises(sqlite3.OperationalError):
                self.replay(history=action)
        self.assertEqual(self.faces(), changed)
        self.assertEqual(app.api_face_action_history(), action)

    def test_entries_show_a_few_faces_and_the_people_they_came_from(self):
        app.api_batch_update_faces({"action": "assign_person", "face_ids": [1, 2], "person_name": "Ben"})
        app.api_batch_update_faces({"action": "mark_unknown_person", "face_ids": [2]})
        app.api_batch_update_faces({"action": "mark_not_face", "face_ids": [4]})
        entries = app.api_face_action_history()["entries"]
        self.assertEqual(
            [(entry["action"], entry["face_ids"], entry["source_person_names"]) for entry in entries],
            [
                ("mark_not_face", [4], []),
                ("mark_unknown_person", [2], ["Ben"]),
                ("assign_person", [1, 2], ["Anna"]),
            ],
        )
        # The target person is never listed as a source.
        app.api_batch_update_faces({"action": "assign_person", "face_ids": [1], "person_name": "Ben"})
        self.assertEqual(app.api_face_action_history()["entries"][0]["source_person_names"], [])

    def test_entries_keep_at_most_six_faces_and_five_source_names(self):
        faces = ", ".join(f"({10 + index}, 1, {20 + index}, 'active', 10, 10, 10, 10)" for index in range(8))
        clusters = ", ".join(f"({20 + index}, NULL, {30 + index})" for index in range(8))
        people = ", ".join(f"({30 + index}, 'Quelle {index}')" for index in range(8))
        self.execute(
            f"INSERT INTO person(id, name) VALUES {people}; INSERT INTO cluster(id, label, person_id) VALUES {clusters};"
            f"INSERT INTO face(id, image_id, cluster_id, review_status, bbox_x, bbox_y, bbox_w, bbox_h) VALUES {faces};"
        )
        app.api_batch_update_faces({"action": "assign_person", "face_ids": list(range(10, 18)), "person_name": "Ben"})
        entry = app.api_face_action_history()["entries"][0]
        self.assertEqual(entry["face_count"], 8)
        self.assertEqual(entry["face_ids"], list(range(10, 16)))
        self.assertEqual(entry["source_person_names"], [f"Quelle {index}" for index in range(5)])

    def test_history_limit_defaults_to_ten_and_is_capped_at_fifty(self):
        for index in range(12):
            app.api_batch_update_faces(
                {"action": "assign_person", "face_ids": [1], "person_name": "Ben" if index % 2 == 0 else "Anna"}
            )
        self.assertEqual(len(app.api_face_action_history()["entries"]), 10)
        self.assertEqual(len(app.api_face_action_history(limit=11)["entries"]), 11)
        self.assertEqual(len(app.api_face_action_history(limit=1)["entries"]), 1)
        self.assertEqual(len(app.api_face_action_history(limit=50)["entries"]), 12)
        self.assertEqual(
            app.api_face_action_history(limit=50)["entries"][0]["id"], app.api_face_action_history()["entries"][0]["id"]
        )
        # The endpoint bounds the parameter; the service clamps it for any other caller.
        self.assertEqual(len(face_action_history.face_action_history("library", limit=500)["entries"]), 12)
        self.assertEqual(len(face_action_history.face_action_history("library", limit=0)["entries"]), 1)
        limit = next(
            parameter for parameter in __import__("inspect").signature(app.api_face_action_history).parameters.values()
        )
        metadata = limit.annotation.__metadata__[0]
        self.assertEqual((metadata.metadata[0].ge, metadata.metadata[1].le), (1, 50))

    def test_person_entries_list_moved_faces_for_merges_only(self):
        for name in ("notify_clusters_changed", "mark_cluster_assignments_dirty", "reset_import_resources"):
            patcher = patch.object(app, name)
            patcher.start()
            self.addCleanup(patcher.stop)
        endpoints = person_endpoints()
        endpoints["api_rename_person"](
            2, {"name": "Benno", "expected_target_person_id": None, "expected_source_name": "Ben"}
        )
        renamed = app.api_face_action_history()["entries"][0]
        self.assertEqual(renamed["action"], "rename_person")
        self.assertNotIn("face_ids", renamed)
        endpoints["api_rename_person"](
            1, {"name": "Benno", "expected_target_person_id": 2, "expected_source_name": "Anna"}
        )
        merged = app.api_face_action_history()["entries"][0]
        self.assertEqual(
            (merged["action"], merged["face_ids"], merged["source_person_names"]), ("merge_persons", [1, 2], ["Anna"])
        )

    def test_blocked_shared_history_lists_no_entries_for_any_limit(self):
        app.api_batch_update_faces({"action": "assign_person", "face_ids": [1], "person_name": "Ben"})
        coordinator = SharedLibraries()
        profile = Mock()
        profile.snapshot.return_value = {"source_path": "shared", "write_enabled": True, "paused": True}
        coordinator._profiles["library"] = profile
        with (
            patch("backend.app.shared_library_preview", coordinator),
            patch.object(coordinator, "write_available", return_value=True),
        ):
            blocked = app.api_face_action_history(limit=50)
        self.assertTrue(blocked["blocked_reason"])
        self.assertEqual(blocked["entries"], [])

    def test_writable_share_blocks_history_but_allows_regular_assignment(self):
        initial = app.api_batch_update_faces({"action": "assign_person", "face_ids": [1], "person_name": "Ben"})
        history = app.api_face_action_history()
        coordinator = SharedLibraries()
        profile = Mock()
        profile.snapshot.return_value = {"source_path": "shared", "write_enabled": True, "paused": True}
        coordinator._profiles["library"] = profile
        with (
            patch("backend.app.shared_library_preview", coordinator),
            patch.object(coordinator, "write_available", return_value=True),
        ):
            self.assertTrue(app.api_face_action_history()["blocked_reason"])
            with self.assertRaises(HTTPException) as guarded:
                self.replay(history=history)
            self.assertEqual(guarded.exception.status_code, 409)
            result = app.api_batch_update_faces({"action": "assign_person", "face_ids": [4], "person_name": "Ben"})
            self.assertNotIn("history_action", result)
        self.assertEqual(app.api_face_action_history()["undo"], initial["history_action"])
        self.assertEqual(self.faces()[3][3], "Ben")

    # Undo removes a person that the action created, and redo brings it back unchanged.
    def people(self):
        with closing(schema.get_conn()) as connection:
            return [tuple(row) for row in connection.execute("SELECT id, name FROM person ORDER BY id")]

    def assign_new(self, face_ids=(1,), name="Neu"):
        return app.api_batch_update_faces({"action": "assign_person", "face_ids": list(face_ids), "person_name": name})

    def created_id(self, name="Neu"):
        return next(person_id for person_id, known in self.people() if known == name)

    def test_undo_removes_the_new_person_and_redo_restores_the_same_id(self):
        known = self.people()
        original = self.faces()
        self.assign_new([1, 2])
        person_id = self.created_id()
        self.assertGreater(person_id, 2)
        undone = self.replay()
        self.assertEqual(undone["removed_people"], ["Neu"])
        self.assertEqual(self.people(), known)
        self.assertEqual(self.faces(), original)
        self.assertNotIn("removed_people", self.replay(redo=True))
        self.assertIn((person_id, "Neu"), self.people())
        self.assertEqual(self.faces()[0][3], "Neu")
        self.replay()
        self.assertEqual(self.people(), known)
        self.assertEqual(self.faces(), original)

    def test_redo_restores_the_review_mark_the_person_was_created_with(self):
        def review_marks():
            with closing(schema.get_conn()) as connection:
                return {row[0]: row[1] for row in connection.execute("SELECT name, name_needs_review FROM person")}

        self.assign_new([1], "Tante Berta")
        self.assign_new([2], "Anna Maria Müller")
        created = {name: review_marks()[name] for name in ("Tante Berta", "Anna Maria Müller")}
        self.assertEqual(created, {"Tante Berta": 0, "Anna Maria Müller": 1})
        for _ in range(2):
            self.replay()
        for _ in range(2):
            self.replay(redo=True)
        self.assertEqual({name: review_marks()[name] for name in created}, created)

    def test_existing_people_are_never_removed(self):
        self.assign_new([1], "Ben")
        self.replay()
        self.assertEqual(self.people(), [(1, "Anna"), (2, "Ben")])

    def test_leftover_groups_do_not_block_the_removal(self):
        self.assign_new([1])
        person_id = self.created_id()
        self.execute(f"INSERT INTO cluster(id, label, person_id) VALUES (40, 'leer', {person_id})")
        self.replay()
        self.assertNotIn("Neu", [name for _, name in self.people()])
        with closing(schema.get_conn()) as connection:
            self.assertIsNone(connection.execute("SELECT 1 FROM cluster WHERE id = 40").fetchone())

    def test_person_stays_when_it_got_other_faces_meanwhile(self):
        self.assign_new([1])
        person_id = self.created_id()
        self.execute(f"""
            INSERT INTO cluster(id, label, person_id) VALUES (41, NULL, {person_id});
            UPDATE face SET cluster_id = 41 WHERE id = 4;
        """)
        self.replay()
        self.assertIn((person_id, "Neu"), self.people())
        self.assertEqual(self.faces()[3][3], "Neu")
        self.assertEqual(self.faces()[0][3], "Anna")

    def test_person_stays_when_other_decisions_reference_it(self):
        for index, reference in enumerate(
            (
                "INSERT INTO person_batch_dismissal(face_id, person_id) VALUES (4, {id})",
                "INSERT INTO face_person_rejection(face_id, person_id) VALUES (4, {id})",
                "INSERT INTO face_assignment_metadata(face_id, provenance, trusted_person_id) VALUES (4, 'manual', {id})",
            )
        ):
            with self.subTest(reference=reference):
                name = f"Neu {index}"
                self.assign_new([1], name)
                person_id = self.created_id(name)
                self.execute(reference.format(id=person_id))
                self.replay()
                self.assertIn((person_id, name), self.people())

    def test_renamed_person_is_kept(self):
        self.assign_new([1])
        person_id = self.created_id()
        history = app.api_face_action_history()
        self.execute(f"UPDATE person SET name = 'Neu umbenannt' WHERE id = {person_id}")
        with self.assertRaises(HTTPException) as renamed:
            self.replay(history=history)
        self.assertEqual(renamed.exception.status_code, 409)
        self.assertIn((person_id, "Neu umbenannt"), self.people())
        with closing(schema.get_conn()) as connection, connection:
            cur = connection.cursor()
            cur.execute("BEGIN IMMEDIATE")
            self.assertEqual(face_action_history._remove_created_people(cur, history["undo"]["id"]), {})

    def test_redo_conflicts_if_the_name_was_taken_meanwhile(self):
        self.assign_new([1])
        self.replay()
        self.execute("INSERT INTO person(id, name) VALUES (50, 'Neu')")
        with self.assertRaises(HTTPException) as taken:
            self.replay(redo=True)
        self.assertEqual(taken.exception.status_code, 409)
        self.assertEqual(self.faces()[0][3], "Anna")

    def test_history_rows_without_created_people_still_work(self):
        self.assign_new([1])
        self.execute("DELETE FROM face_action_created_person")
        self.replay()
        self.assertIn("Neu", [name for _, name in self.people()])


class MergedPartsHistoryTest(FaceActionHistoryTest):
    """Parts of one large accept journal as one undo step (#294 item 10)."""

    def setUp(self):
        super().setUp()
        self.execute("""
            INSERT INTO image(id, path, directory, filename) VALUES (3, 'c.jpg', '', 'c.jpg');
            INSERT INTO face(id, image_id, cluster_id, review_status, bbox_x, bbox_y, bbox_w, bbox_h)
            VALUES (5, 3, NULL, 'active', 1, 1, 5, 5), (6, 3, NULL, 'active', 2, 2, 5, 5),
                   (7, 3, NULL, 'active', 3, 3, 5, 5);
        """)

    def part(self, face_ids, continue_entry=None, action="accept_person_batch", cluster=7):
        with closing(schema.get_conn()) as connection, connection:
            cur = connection.cursor()
            cur.execute("BEGIN IMMEDIATE")
            return face_action_history.record_face_action(
                cur,
                face_ids,
                action,
                lambda: cur.execute(
                    f"UPDATE face SET cluster_id = {cluster} WHERE id IN ({','.join(map(str, face_ids))})"
                ),
                continue_entry=continue_entry,
            )[1]

    def test_parts_merge_into_one_entry_that_undoes_and_redoes_in_one_step(self):
        original = self.faces()
        first = self.part([4, 5])
        self.assertNotIn("continued", first)
        second = self.part([7, 6], first["id"])
        self.assertTrue(second["continued"])
        self.assertEqual((second["id"], second["face_count"]), (first["id"], 4))
        self.assertEqual(
            [(row["id"], row["face_count"]) for row in app.api_face_action_history()["entries"]], [(first["id"], 4)]
        )
        merged = self.faces()
        self.replay()
        self.assertEqual(self.faces(), original)
        self.replay(redo=True)
        self.assertEqual(self.faces(), merged)

    def test_continuation_needs_the_untouched_head_of_the_same_action_and_person(self):
        first = self.part([4])
        self.part([3], action="assign_person", cluster=7)
        self.assertFalse(self.part([5], first["id"])["continued"])
        head = self.part([6])
        with patch.object(face_action_history, "GROUP_WINDOW", face_action_history.timedelta(seconds=-1)):
            self.assertFalse(self.part([7], head["id"])["continued"])
        self.replay()
        self.assertFalse(self.part([5], head["id"], cluster=8)["continued"])
        self.execute(
            "UPDATE face_action_history SET person_name = 'Ben' "
            "WHERE position = (SELECT MAX(position) FROM face_action_history)"
        )
        newest = app.api_face_action_history()["entries"][0]
        self.assertFalse(self.part([3], newest["id"], cluster=8)["continued"])

    def test_cap_and_overlapping_faces_start_a_new_entry(self):
        first = self.part([4])
        with patch.object(face_action_history, "MAX_GROUPED_FACES", 1):
            self.assertFalse(self.part([5], first["id"])["continued"])
        head = self.part([6])
        self.assertFalse(self.part([6, 7], head["id"], cluster=8)["continued"])

    def test_a_face_changed_between_parts_blocks_the_whole_undo_and_nothing_is_overwritten(self):
        first = self.part([4, 5])
        self.part([6, 7], first["id"])
        self.execute("UPDATE face SET cluster_id = NULL, review_status = 'not_face' WHERE id = 6")
        changed = self.faces()
        with patch.object(face_action_history, "MAX_PART_FACES", 2), self.assertRaises(HTTPException) as conflict:
            self.replay()
        self.assertEqual(conflict.exception.status_code, 409)
        self.assertIn("Sammelschritts", str(conflict.exception.detail))
        self.assertEqual(self.faces(), changed)
