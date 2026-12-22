from contextlib import closing
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np

from backend.db import schema
from backend.services import reclustering
from backend.services import person_directory
from backend.services import assignment_review_metadata as metadata
from backend.services import face_action_history as history
from backend.services import library_epoch, person_suggestions, review_suggestions, storage
from backend.services.pipeline import ImportProcessor


class AssignmentReviewActionsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        database = patch.object(schema, "DB_PATH", str(Path(temporary.name) / "faces.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        schema.init_db(scan_sources=False)
        with closing(schema.get_conn()) as conn, conn:
            conn.executescript("""
                INSERT INTO person(id, name) VALUES (1, 'Anna'), (2, 'Ben');
                INSERT INTO cluster(id, person_id) VALUES (10, 1), (11, 1), (12, 2), (13, NULL);
                INSERT INTO image(id, path, directory, filename)
                VALUES (1, 'a.jpg', '', 'a.jpg'), (2, 'b.jpg', '', 'b.jpg'),
                       (3, 'c.jpg', '', 'c.jpg'), (4, 'd.jpg', '', 'd.jpg');
                INSERT INTO face(id, image_id, cluster_id, is_manual)
                VALUES (1, 1, 10, 1), (2, 2, 11, 0), (3, 3, 11, 0), (4, 4, 12, 0);
            """)

    def _state(self):
        with closing(schema.get_conn()) as conn:
            return {
                row[0]: tuple(row[1:])
                for row in conn.execute("""
                SELECT f.id, f.cluster_id, c.person_id, f.review_status, m.provenance, m.trusted_person_id
                FROM face f LEFT JOIN cluster c ON c.id = f.cluster_id
                LEFT JOIN face_assignment_metadata m ON m.face_id = f.id ORDER BY f.id
            """)
            }

    def _rejections(self):
        with closing(schema.get_conn()) as conn:
            return {tuple(row) for row in conn.execute("SELECT face_id, person_id FROM face_person_rejection")}

    def _replay(self, *, redo=False):
        library = library_epoch.get_library_epoch()
        current = history.face_action_history(library)
        action = current["redo" if redo else "undo"]
        return history.replay_face_action(action["id"], current["revision"], library, redo=redo)

    def test_move_cross_group_selection_checks_scope_and_replays_evidence(self):
        self.assertIsNone(self._state()[1][3])  # Legacy manual rectangles supply no assignment origin.
        storage.set_trusted_assignment_examples([1, 2], 1)
        before = self._state()

        with self.assertRaises(storage.StaleFaceAssignmentError):
            storage.move_faces_to_unnamed([1, 4], 1, reject_previous=True)
        self.assertEqual(self._state(), before)
        self.assertEqual(self._rejections(), set())

        moved, action = storage.move_faces_to_unnamed([1, 2], 1, reject_previous=True)
        after = self._state()
        self.assertEqual((moved, action["action"], action["face_count"]), (2, "move_to_unnamed", 2))
        self.assertTrue(all(after[face_id][1:] == (None, "active", None, None) for face_id in (1, 2)))
        self.assertEqual(
            {face_id: after[face_id] for face_id in (3, 4)}, {face_id: before[face_id] for face_id in (3, 4)}
        )
        self.assertEqual(self._rejections(), {(1, 1), (2, 1)})

        self._replay()
        self.assertEqual(self._state(), before)
        self.assertEqual(self._rejections(), set())
        self._replay(redo=True)
        self.assertEqual(self._state(), after)
        self.assertEqual(self._rejections(), {(1, 1), (2, 1)})

    def test_named_correction_guards_target_and_archiving_journals_rejection(self):
        before = self._state()
        for requested_id in (None, 3):
            with self.assertRaises(storage.StaleFaceAssignmentError):
                storage.assign_faces_to_person(
                    [2], "Ben", expected_source_person_id=1, expected_target_person_id=requested_id, reject_source=True
                )
        self.assertEqual(self._state(), before)

        _, assigned = storage.assign_faces_to_person(
            [2],
            "Ben",
            expected_source_person_id=1,
            expected_target_person_id=2,
            reject_source=True,
            record_history=True,
        )
        self.assertEqual(assigned["person_name"], "Ben")
        self.assertEqual(self._state()[2][1:], (2, "active", "manual", None))
        self.assertEqual(self._rejections(), {(2, 1)})
        storage.mark_faces_with_review_status(
            [2], "not_face", expected_source_person_id=2, reject_source=True, record_history=True
        )
        self.assertEqual(self._state()[2][1:], (None, "not_face", None, None))
        self.assertEqual(self._rejections(), {(2, 1), (2, 2)})
        self._replay()
        self.assertEqual(self._state()[2][1:], (2, "active", "manual", None))
        self.assertEqual(self._rejections(), {(2, 1)})
        self._replay()
        self.assertEqual(self._state(), before)
        self.assertEqual(self._rejections(), set())

    def test_new_trust_makes_stale_review_batch_atomic(self):
        selected = [1, 2]
        guard = {
            "expected_faces": {1: (10, "active", "Anna"), 2: (11, "active", "Anna")},
            "expected_review_metadata": {1: ("unknown", False), 2: ("unknown", False)},
        }
        storage.set_trusted_assignment_examples([1], 1)
        before = self._state()
        library = library_epoch.get_library_epoch()
        before_history = history.face_action_history(library)
        self.assertEqual(before[1][-1], 1)
        actions = {
            "move": lambda: storage.move_faces_to_unnamed(selected, 1, reject_previous=True, **guard),
            "assign": lambda: storage.assign_faces_to_person(
                selected,
                "Ben",
                expected_source_person_id=1,
                expected_target_person_id=2,
                reject_source=True,
                record_history=True,
                **guard,
            ),
            "archive": lambda: storage.mark_faces_with_review_status(
                selected,
                "not_face",
                expected_source_person_id=1,
                reject_source=True,
                record_history=True,
                **guard,
            ),
            "untrust": lambda: storage.set_trusted_assignment_examples(selected, 1, trusted=False, **guard),
            "reject": lambda: storage.reject_face_person_assignments(selected, 1, **guard),
        }
        for name, action in actions.items():
            with self.subTest(action=name):
                with self.assertRaises(storage.StaleFaceAssignmentError):
                    action()
                self.assertEqual(self._state(), before)
                self.assertEqual(self._rejections(), set())
                self.assertEqual(history.face_action_history(library), before_history)

        guard["expected_review_metadata"][1] = ("unknown", True)
        moved, _ = actions["move"]()
        self.assertEqual(moved, 2)
        self.assertEqual(self._rejections(), {(1, 1), (2, 1)})

    def test_review_guard_uses_confirmed_origin_for_accepted_suggestions(self):
        with closing(schema.get_conn()) as conn, conn:
            metadata.record_assignment_provenance(conn, [1], "accepted")
        with self.assertRaises(storage.StaleFaceAssignmentError):
            storage.set_trusted_assignment_examples([1], 1, expected_review_metadata={1: ("unknown", False)})
        storage.set_trusted_assignment_examples([1], 1, expected_review_metadata={1: ("confirmed", False)})
        self.assertEqual(self._state()[1][-2:], ("accepted", 1))

    def test_cached_assignment_review_is_invalidated_by_provenance_and_filename(self):
        def generation():
            with closing(schema.get_conn()) as conn:
                return conn.execute("SELECT generation FROM person_suggestion_state").fetchone()[0]

        initial = generation()
        previous_assignment = self._state()[1][:3]
        storage.assign_faces_to_person([1], "Anna")
        after_provenance = generation()
        self.assertEqual(self._state()[1][:3], previous_assignment)
        self.assertGreater(after_provenance, initial)
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("UPDATE image SET filename = 'renamed.jpg' WHERE id = 1")
        self.assertGreater(generation(), after_provenance)

    def test_trusted_example_supersedes_negative_and_undo_restores_it(self):
        storage.reject_face_person_assignments([1], 1)
        self.assertEqual(self._rejections(), {(1, 1)})
        _, action = storage.set_trusted_assignment_examples([1], 1)
        self.assertEqual(action["action"], "trust_example")
        self.assertEqual(self._state()[1][-1], 1)
        self.assertEqual(self._rejections(), set())
        self._replay()
        self.assertIsNone(self._state()[1][-1])
        self.assertEqual(self._rejections(), {(1, 1)})
        self._replay(redo=True)
        self.assertEqual(self._state()[1][-1], 1)
        self.assertEqual(self._rejections(), set())

    def test_same_person_regroup_keeps_trust_and_manual_provenance(self):
        storage.assign_faces_to_person([1], "Anna", record_history=True)
        storage.set_trusted_assignment_examples([1], 1)
        reclustering.recluster_all_active_faces()
        self.assertEqual(self._state()[1][1:], (1, "active", "manual", 1))
        self._replay()
        self.assertEqual(self._state()[1][1:], (1, "active", "manual", None))

    def test_import_marks_newly_detected_faces_automatic_without_claiming_legacy_origins(self):
        vector = np.zeros(512, dtype=np.float32)
        vector[0] = 1
        clusterer = Mock()
        clusterer.add_and_assign.return_value = ([13], None)
        with closing(schema.get_conn()) as conn, conn:
            cur = conn.cursor()
            cur.execute("INSERT INTO image(id, path, directory, filename) VALUES (5, 'e.jpg', '', 'e.jpg')")
            conn.commit()
            _, _, new_thumbnails = ImportProcessor(Mock())._commit_faces(
                cur,
                conn,
                5,
                [{"embedding": vector, "bbox": (1, 2, 3, 4)}],
                clusterer,
                0.5,
                None,
            )
        face_id = new_thumbnails[0][0]
        self.assertEqual(self._state()[face_id][1:], (None, "active", "automatic", None))
        self.assertTrue(all(self._state()[existing][3] is None for existing in (1, 2, 3, 4)))

    def test_rejection_invalidates_proposal_and_leaves_other_faces_eligible(self):
        vector = np.zeros(512, dtype=np.float32)
        vector[0] = 1
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("UPDATE face SET embedding = ? WHERE id = 1", (vector.tobytes(),))
            conn.executemany(
                "INSERT INTO face(id, image_id, cluster_id, embedding) VALUES (?, ?, 13, ?)",
                ((face_id, index, vector.tobytes()) for index, face_id in enumerate(range(5, 9), 1)),
            )
        storage.set_trusted_assignment_examples([1], 1)
        person_suggestions.refresh_pending_person_suggestions()
        [proposal] = person_suggestions.list_person_suggestions()
        self.assertEqual(proposal["face_ids"], [5, 6, 7, 8])
        self.assertEqual(proposal["reference_face_ids"], [1])

        storage.reject_face_person_assignments([5], 1)
        self.assertEqual(person_suggestions.get_person_suggestion_snapshot()[:2], ([], True))
        old = {
            "person_id": 1,
            "cluster_id": 13,
            "face_ids": [5],
            "scope": "detail",
            "proposal_token": proposal["proposal_token"],
        }
        with self.assertRaises(person_suggestions.StalePersonSuggestionError):
            person_suggestions.accept_person_suggestion_assignments([old])
        person_suggestions.refresh_pending_person_suggestions()
        [proposal] = person_suggestions.list_person_suggestions()
        self.assertEqual(proposal["face_ids"], [6, 7, 8])
        person_suggestions.accept_person_suggestion_assignments(
            [{**old, "face_ids": [6], "proposal_token": proposal["proposal_token"]}]
        )
        self.assertEqual(self._state()[6][1:], (1, "active", "accepted", None))
        self.assertEqual(self._rejections(), {(5, 1)})

    def test_rename_scope_and_evidence_fingerprint_survive_schema_reopen(self):
        person_directory.rename_person(1, "Ann", expected_source_name="Anna", expected_target_person_id=None)
        with self.assertRaises(person_directory.StalePersonRenameTargetError):
            person_directory.rename_person(1, "Ben", expected_source_name="Anna", expected_target_person_id=2)
        self.assertEqual(self._state()[1][1], 1)
        self.assertTrue(metadata.dismiss_evidence("same-photo:first-evidence"))
        schema.init_db(scan_sources=False)
        self.assertFalse(metadata.dismiss_evidence("same-photo:first-evidence"))
        self.assertTrue(metadata.dismiss_evidence("same-photo:changed-evidence"))

    def test_legacy_archive_journal_without_metadata_can_be_replayed(self):
        storage.mark_faces_with_review_status([1], "not_face", record_history=True)
        with closing(schema.get_conn()) as conn, conn:
            entry = conn.execute("SELECT before_state, after_state FROM face_action_history").fetchone()
            states = []
            for payload in entry:
                rows = json.loads(payload)
                for row in rows:
                    for field in ("provenance", "trusted_person_id", "rejected_person_ids"):
                        del row[field]
                states.append(json.dumps(rows))
            conn.execute("UPDATE face_action_history SET before_state = ?, after_state = ?", states)
        self._replay()
        self.assertEqual(self._state()[1][1:], (1, "active", None, None))
        self._replay(redo=True)
        self.assertEqual(self._state()[1][1:], (None, "not_face", None, None))

    def test_archive_proposals_undo_distinct_categories_without_moving_other_faces(self):
        with closing(schema.get_conn()) as conn, conn:
            conn.executescript("""
                INSERT INTO cluster(id, person_id) VALUES (14, NULL);
                UPDATE face SET cluster_id = 13 WHERE id = 1;
                UPDATE face SET cluster_id = 14 WHERE id = 2;
                INSERT INTO cluster_review_suggestion(
                    cluster_id, review_status, confidence, best_distance, support_count, face_count, support_ratio
                ) VALUES (13, 'not_face', .9, .1, 1, 1, 1), (14, 'unknown_person', .9, .1, 1, 1, 1);
            """)
        before = self._state()
        statuses = {"13": "not_face", "14": "unknown_person"}
        with self.assertRaises(ValueError):
            review_suggestions.accept_review_suggestions(
                [13, 14], statuses, {"13": [1], "14": [3]}, record_history=True
            )
        self.assertEqual(self._state(), before)
        count, action = review_suggestions.accept_review_suggestions(
            [13, 14],
            statuses,
            {"13": [1], "14": [2]},
            record_history=True,
        )
        self.assertEqual((count, action["action"], action["face_count"]), (2, "accept_review_suggestions", 2))
        after = self._state()
        self.assertEqual((after[1][2], after[2][2]), ("not_face", "unknown_person"))
        self.assertEqual((after[3], after[4]), (before[3], before[4]))
        self._replay()
        self.assertEqual(self._state(), before)
        self._replay(redo=True)
        self.assertEqual(self._state(), after)
