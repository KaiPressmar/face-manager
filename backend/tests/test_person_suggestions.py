import base64
import json
import tempfile
import unittest
from contextlib import closing, nullcontext
from pathlib import Path
from shutil import copyfile
from unittest.mock import Mock, patch

import numpy as np
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from PIL import Image

from backend.api import library
from backend.api.suggestions import create_suggestions_router
from backend.db import schema
from backend.services.capture_evidence import capture_evidence, same_capture
from backend.services import reclustering
from backend.services import face_action_history as history
from backend.services import background_pass, library_epoch, person_suggestions, storage, suggestion_inputs
from backend.services.pipeline import ImagePreparer, ImportProcessor, SourceChangedError


class PersonSuggestionMatchingTest(unittest.TestCase):
    def test_score_blocks_keep_distinct_people_and_first_tie(self):
        prototypes = {
            7: np.array([(1, 0), (1, 0), (0, 1), (0.8, 0.6)], dtype=np.float32),
            3: np.array([(1, 0), (0, -1)], dtype=np.float32),
            4: np.array([(-1, 0)], dtype=np.float32),
            2: np.array([(0, -1)], dtype=np.float32),
        }
        faces = np.array([(1, 0), (0, 1), (-1, 0), (0, -1)], dtype=np.float32)
        with (
            patch.object(person_suggestions, "_PROPOSAL_SCORE_MODE_BATCH", 3),
            patch.object(person_suggestions, "_PROPOSAL_SCORE_FACE_BATCH", 2),
        ):
            blocks = tuple(person_suggestions._proposal_prototype_blocks(prototypes))
            winners, best, second = person_suggestions._best_proposal_matches(faces, blocks, lambda: True)

        np.testing.assert_array_equal(winners, [7, 7, 4, 3])
        np.testing.assert_array_equal(best, [0, 0, 0, 0])
        np.testing.assert_array_equal(second, [0, 1, 1, 0])

    def test_score_blocks_check_cancellation_within_one_large_identity(self):
        modes = np.ones((4, 1), dtype=np.float32)
        can_continue = Mock(side_effect=(True, False))
        with patch.object(person_suggestions, "_PROPOSAL_SCORE_MODE_BATCH", 2):
            blocks = tuple(person_suggestions._proposal_prototype_blocks({7: modes}))
            self.assertIsNone(person_suggestions._best_proposal_matches(modes[:1], blocks, can_continue))
        self.assertEqual(can_continue.call_count, 2)


class PersonSuggestionTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        database = patch.object(schema, "DB_PATH", str(Path(directory.name) / "database.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        schema.init_db()
        self.image_number = 0
        self.photos = Path(directory.name)
        # Importing the app lets listings reuse recent changes; these tests opt in where they mean to.
        reuse = patch.object(person_suggestions, "_review_writes_settled", lambda _seconds: False)
        reuse.start()
        self.addCleanup(reuse.stop)

    def _group(self, name=None):
        with closing(schema.get_conn()) as conn, conn:
            person_id = None
            if name is not None:
                person_id = conn.execute("INSERT INTO person(name) VALUES (?)", (name,)).lastrowid
            cluster_id = conn.execute("INSERT INTO cluster(person_id) VALUES (?)", (person_id,)).lastrowid
        return person_id, cluster_id

    def _faces(self, cluster_id, points, *, single_photo=False):
        ids = []
        image_id = None
        with closing(schema.get_conn()) as conn, conn:
            for point in points:
                if image_id is None or not single_photo:
                    self.image_number += 1
                    filename = f"{self.image_number}.jpg"
                    image_id = conn.execute(
                        "INSERT INTO image(path,directory,filename) VALUES (?, '/pictures', ?)",
                        (f"/pictures/{filename}", filename),
                    ).lastrowid
                embedding = None
                if point is not None:
                    vector = np.zeros(512, dtype=np.float32)
                    vector[:2] = point
                    embedding = (vector / np.linalg.norm(vector)).tobytes()
                ids.append(
                    conn.execute(
                        "INSERT INTO face(image_id,cluster_id,embedding) VALUES (?,?,?)",
                        (image_id, cluster_id, embedding),
                    ).lastrowid
                )
        return ids

    def _refresh(self):
        self.assertTrue(person_suggestions.refresh_pending_person_suggestions())
        return person_suggestions.list_person_suggestions()

    def _membership(self):
        with closing(schema.get_conn()) as conn:
            return {
                row["id"]: (row["cluster_id"], row["person_id"])
                for row in conn.execute(
                    "SELECT f.id, f.cluster_id, c.person_id FROM face f LEFT JOIN cluster c ON c.id=f.cluster_id"
                )
            }

    def _state(self):
        with closing(schema.get_conn()) as conn:
            return tuple(
                conn.execute("SELECT generation, processed_generation FROM person_suggestion_state").fetchone()
            )

    def _image_metadata(self, face_id, **fields):
        values = ", ".join(f"{key} = ?" for key in fields)
        with closing(schema.get_conn()) as conn, conn:
            conn.execute(
                f"UPDATE image SET {values} WHERE id = (SELECT image_id FROM face WHERE id = ?)",
                (*fields.values(), face_id),
            )

    def _import_photo(self, path, cluster_id, color, *, replace_during_import=False):
        Image.new("RGB", (32, 32), color=color).save(path)
        source = ImagePreparer.hash_image(path)
        ImagePreparer.decode(path, source)
        embedding = np.zeros(512, dtype=np.float32)
        embedding[0] = 1
        clusterer = Mock()

        def place_face(*_args, **_kwargs):
            if replace_during_import:
                Image.new("RGB", (64, 64), color="orange").save(path)
            return np.array([cluster_id]), None

        clusterer.add_and_assign.side_effect = place_face
        with closing(schema.get_conn()) as conn:
            return ImportProcessor()._commit_faces(
                conn.cursor(),
                conn,
                None,
                [{"bbox": (1, 2, 10, 12), "embedding": embedding}],
                clusterer,
                0.4,
                source,
            )[0]

    @staticmethod
    def _decision(proposal, face_ids=None, scope="preview"):
        return {
            "cluster_id": proposal["cluster_id"],
            "person_id": proposal["person_id"],
            "proposal_token": proposal["proposal_token"],
            "scope": scope,
            "face_ids": proposal["preview_face_ids"] if face_ids is None else face_ids,
        }

    def test_mixed_group_scores_exact_anchors_without_moving_any_faces(self):
        anna, confirmed = self._group("Anna")
        _, second = self._group("Bob")
        _, open_group = self._group()
        references = self._faces(confirmed, [(1, 0), (0.99, 0.01), (0.98, -0.01)])
        self._faces(second, [(0, 1)] * 3)
        supported = self._faces(open_group, [(1, 0)] * 6)
        residual = self._faces(open_group, [(0, 1)] * 3 + [(-1, 0), None])
        initial = self._membership()

        [proposal] = self._refresh()
        self.assertEqual(self._membership(), initial)
        self.assertEqual(proposal["cluster_id"], open_group)
        self.assertEqual(proposal["person_id"], anna)
        self.assertEqual(proposal["face_count"], 11)
        self.assertEqual(proposal["support_count"], 6)
        self.assertEqual(proposal["face_ids"], supported)
        self.assertEqual(proposal["preview_face_ids"], supported)
        self.assertEqual(len(proposal["reference_face_ids"]), 2)
        self.assertTrue(set(proposal["reference_face_ids"]).issubset(references))
        self.assertFalse(person_suggestions.refresh_pending_person_suggestions())

        self.assertEqual(
            person_suggestions.accept_person_suggestion_assignments(
                [
                    self._decision(proposal, supported[:2]),
                ]
            ),
            1,
        )
        final = self._membership()
        self.assertTrue(all(final[face_id][1] == anna for face_id in supported[:2]))
        self.assertTrue(all(final[face_id] == (open_group, None) for face_id in supported[2:] + residual))
        with closing(schema.get_conn()) as conn:
            dirty = {row["person_id"] for row in conn.execute("SELECT person_id FROM recluster_dirty_person")}
            # The remaining unnamed faces keep their group; only Anna needs a rebuild (#273).
            scope = storage._count_recluster_group_faces(conn.cursor(), scoped=True)
        self.assertEqual(dirty, {anna})
        self.assertEqual(scope, {anna: 5})

    def test_first_confirmed_person_is_useful_after_a_new_import(self):
        anna, confirmed = self._group("Anna")
        _, open_group = self._group()
        self._faces(confirmed, [(1, 0)] * 2)
        self.assertEqual(self._refresh(), [])
        faces = self._faces(open_group, [(1, 0)] * 3)
        [proposal] = self._refresh()
        self.assertEqual(proposal["face_ids"], faces)
        self.assertEqual(proposal["person_id"], anna)
        self.assertTrue(proposal["recommended"])
        self.assertEqual(proposal["runner_up_margin"], 0)

    def test_assignment_snapshot_distinguishes_pending_from_published_empty(self):
        _, confirmed = self._group("Anna")
        _, first = self._group()
        _, second = self._group()
        self._faces(confirmed, [(1, 0)] * 2)
        self._faces(first, [(1, 0)] * 3)
        self._faces(second, [(1, 0)] * 3)
        self.assertTrue(person_suggestions.refresh_pending_person_suggestions())
        proposals, pending, library_id, reviewable = person_suggestions.get_person_suggestion_snapshot()
        self.assertFalse(pending)
        self.assertTrue(reviewable)
        self.assertEqual(len(proposals), 2)

        person_suggestions.accept_person_suggestion_assignments([self._decision(proposals[0])])
        self.assertEqual(person_suggestions.get_person_suggestion_snapshot(), ([proposals[1]], True, library_id, True))

        remaining = self._refresh()
        self.assertEqual(len(remaining), 1)
        self.assertEqual(person_suggestions.get_person_suggestion_snapshot(), (remaining, False, library_id, True))
        person_suggestions.accept_person_suggestion_assignments([self._decision(remaining[0])])
        self.assertEqual(person_suggestions.get_person_suggestion_snapshot(), ([], True, library_id, True))
        self.assertTrue(person_suggestions.refresh_pending_person_suggestions())
        self.assertEqual(person_suggestions.get_person_suggestion_snapshot(), ([], False, library_id, True))

    def test_scoped_snapshot_filters_before_limiting_and_keeps_proposal_tokens(self):
        anna, anna_reference = self._group("Anna")
        bob, bob_reference = self._group("Bob")
        self._faces(anna_reference, [(1, 0)] * 2)
        self._faces(bob_reference, [(0, 1)] * 2)
        for point in [(1, 0), (0, 1), (0, 1)]:
            _, cluster = self._group()
            self._faces(cluster, [point] * 3)

        proposals = self._refresh()
        self.assertEqual([item["person_id"] for item in proposals], [anna, bob, bob])
        library_id = library_epoch.get_library_epoch()
        self.assertEqual(
            person_suggestions.get_person_suggestion_snapshot(person_id=bob), (proposals[1:], False, library_id, True)
        )
        self.assertEqual(
            person_suggestions.get_person_suggestion_snapshot(person_id=bob, limit=1),
            (proposals[1:2], False, library_id, True),
        )

    def test_next_approval_stays_available_before_and_after_a_witnessed_refresh(self):
        anna, anna_reference = self._group("Anna")
        bob, bob_reference = self._group("Bob")
        _, first = self._group()
        _, second = self._group()
        _, third = self._group()
        self._faces(anna_reference, [(1, 0)] * 2)
        self._faces(bob_reference, [(0, 1)] * 2)
        [selected_first, *_] = self._faces(first, [(1, 0)] * 3)
        [selected_second, *_] = self._faces(second, [(0, 1)] * 3)
        [selected_third, *_] = self._faces(third, [(0, 1)] * 3)
        proposals = {proposal["cluster_id"]: proposal for proposal in self._refresh()}
        library_id = library_epoch.get_library_epoch()

        self.assertEqual(
            person_suggestions.accept_person_suggestion_assignments(
                [
                    self._decision(proposals[first], [selected_first]),
                ],
                record_history=True,
            )[0],
            1,
        )
        self.assertEqual(
            person_suggestions.get_person_suggestion_snapshot(),
            ([proposals[second], proposals[third]], True, library_id, True),
        )
        self.assertEqual(
            person_suggestions.accept_person_suggestion_assignments(
                [
                    self._decision(proposals[second], [selected_second]),
                ]
            ),
            1,
        )

        refreshed = next(proposal for proposal in self._refresh() if proposal["cluster_id"] == third)
        self.assertEqual(refreshed, proposals[third])
        self.assertEqual(
            person_suggestions.accept_person_suggestion_assignments(
                [
                    self._decision(proposals[third], [selected_third]),
                ]
            ),
            1,
        )
        decisions = {
            face_id: self._membership()[face_id][1] for face_id in (selected_first, selected_second, selected_third)
        }
        self.assertEqual(decisions, {selected_first: anna, selected_second: bob, selected_third: bob})

    def test_new_competitor_blocks_only_affected_proposals_and_keeps_mixed_batches_atomic(self):
        _, anna_reference = self._group("Anna")
        _, bob_reference = self._group("Bob")
        clara, clara_reference = self._group("Clara")
        _, anna_proposal = self._group()
        _, bob_proposal = self._group()
        _, clara_proposal = self._group()
        self._faces(anna_reference, [(1, 0)] * 2)
        self._faces(bob_reference, [(0.5, 0.866)] * 2)
        self._faces(clara_reference, [(0, -1)] * 2)
        self._faces(anna_proposal, [(0.978, 0.208)] * 3)
        self._faces(bob_proposal, [(0.799, 0.602)] * 3)
        [selected_clara, *_] = self._faces(clara_proposal, [(0, -1)] * 3)
        proposals = {proposal["cluster_id"]: proposal for proposal in self._refresh()}

        self.assertEqual(
            person_suggestions.accept_person_suggestion_assignments(
                [
                    self._decision(proposals[bob_proposal]),
                ]
            ),
            1,
        )
        before = self._membership()
        with self.assertRaisesRegex(
            person_suggestions.StalePersonSuggestionError, "kann zu denselben Gesichtern passen"
        ):
            person_suggestions.dismiss_person_suggestion(anna_proposal, proposals[anna_proposal]["proposal_token"])
        with self.assertRaisesRegex(
            person_suggestions.StalePersonSuggestionError, "kann zu denselben Gesichtern passen"
        ):
            person_suggestions.accept_person_suggestion_assignments(
                [
                    self._decision(proposals[clara_proposal]),
                    self._decision(proposals[anna_proposal]),
                ]
            )
        self.assertEqual(self._membership(), before)
        self.assertEqual(
            person_suggestions.accept_person_suggestion_assignments(
                [
                    self._decision(proposals[clara_proposal], [selected_clara]),
                ]
            ),
            1,
        )
        self.assertEqual(self._membership()[selected_clara][1], clara)

    def test_recomputed_review_replaces_token_when_competitor_changes_the_margin(self):
        _, anna_reference = self._group("Anna")
        _, bob_reference = self._group("Bob")
        _, anna_proposal = self._group()
        _, bob_proposal = self._group()
        self._faces(anna_reference, [(1, 0)] * 2)
        self._faces(bob_reference, [(0.5, 0.866)] * 2)
        self._faces(anna_proposal, [(1, 0)] * 3)
        self._faces(bob_proposal, [(0.766, 0.643)] * 3)
        first, second = self._refresh()
        self.assertEqual((first["cluster_id"], second["cluster_id"]), (anna_proposal, bob_proposal))

        self.assertEqual(person_suggestions.accept_person_suggestion_assignments([self._decision(second)]), 1)
        with self.assertRaises(person_suggestions.StalePersonSuggestionError):
            person_suggestions.accept_person_suggestion_assignments([self._decision(first)])
        [refreshed] = self._refresh()
        self.assertEqual(refreshed["face_ids"], first["face_ids"])
        self.assertLess(refreshed["runner_up_margin"], first["runner_up_margin"])
        self.assertNotEqual(refreshed["proposal_token"], first["proposal_token"])
        with self.assertRaises(person_suggestions.StalePersonSuggestionError):
            person_suggestions.accept_person_suggestion_assignments([self._decision(first)])
        self.assertEqual(person_suggestions.accept_person_suggestion_assignments([self._decision(refreshed)]), 1)

    def test_review_continuation_never_omits_competing_evidence_past_its_limit(self):
        _, reference = self._group("Anna")
        clusters = [self._group()[1] for _ in range(3)]
        self._faces(reference, [(1, 0)] * 2)
        for cluster in clusters:
            self._faces(cluster, [(1, 0)] * 3)
        first, second, third = self._refresh()

        with patch.object(person_suggestions, "_PERSON_SUGGESTION_REVIEW_FACE_LIMIT", 1):
            for proposal in (first, second):
                self.assertEqual(
                    person_suggestions.accept_person_suggestion_assignments(
                        [
                            self._decision(proposal, proposal["preview_face_ids"][:1]),
                        ]
                    ),
                    1,
                )

        # Past the limit the published inputs still tell what changed: only new groups of Anna.
        self.assertTrue(person_suggestions.get_person_suggestion_snapshot()[3])
        with patch.object(person_suggestions, "_published_inputs", None):  # as after a restart
            self.assertFalse(person_suggestions.get_person_suggestion_snapshot()[3])
            with self.assertRaises(person_suggestions.StalePersonSuggestionError):
                person_suggestions.accept_person_suggestion_assignments([self._decision(third)])
        self.assertEqual(person_suggestions.accept_person_suggestion_assignments([self._decision(third)]), 1)

    def test_unrelated_mutation_keeps_review_but_a_new_competitor_blocks_it(self):
        _, reference = self._group("Anna")
        _, first = self._group()
        _, second = self._group()
        self._faces(reference, [(1, 0)] * 2)
        self._faces(first, [(1, 0)] * 3)
        self._faces(second, [(1, 0)] * 3)
        accepted, remaining = self._refresh()
        self.assertEqual(person_suggestions.accept_person_suggestion_assignments([self._decision(accepted)]), 1)
        self.assertTrue(person_suggestions.get_person_suggestion_snapshot()[3])

        _, zoe = self._group("Zoe")
        self.assertEqual(person_suggestions.get_person_suggestion_snapshot()[0], [remaining])

        self._faces(zoe, [(0.8, 0.6)] * 2)
        self.assertEqual(person_suggestions.get_person_suggestion_snapshot()[0], [remaining])
        with self.assertRaisesRegex(
            person_suggestions.StalePersonSuggestionError, "kann zu denselben Gesichtern passen"
        ):
            person_suggestions.accept_person_suggestion_assignments([self._decision(remaining)])
        with patch.object(person_suggestions, "_published_inputs", None):  # as after a restart
            self.assertFalse(person_suggestions.get_person_suggestion_snapshot()[3])
        [refreshed] = self._refresh()
        self.assertNotEqual(refreshed["proposal_token"], remaining["proposal_token"])

    def test_a_change_that_no_proposal_reads_only_advances_the_generation(self):
        _, reference = self._group("Anna")
        _, open_group = self._group()
        references = self._faces(reference, [(1, 0)] * 2)
        faces = self._faces(open_group, [(1, 0)] * 3)
        [proposal] = self._refresh()
        # A metadata retry that finds no capture time, and a renamed photo of a named face.
        self._image_metadata(faces[0], capture_time_source="unavailable")
        self._image_metadata(references[0], filename="renamed.jpg")
        self.assertGreater(*self._state())
        self.assertEqual(person_suggestions.get_person_suggestion_snapshot()[:2], ([proposal], True))

        with patch.object(person_suggestions, "_collect_person_proposals", side_effect=AssertionError):
            self.assertEqual(self._refresh(), [proposal])
        generation, processed = self._state()
        self.assertEqual(generation, processed)
        self.assertEqual(person_suggestions.accept_person_suggestion_assignments([self._decision(proposal)]), 1)

    def test_after_a_restart_an_idle_pass_learns_the_published_inputs(self):
        _, reference = self._group("Anna")
        _, open_group = self._group()
        self._faces(reference, [(1, 0)] * 2)
        self._faces(open_group, [(1, 0)] * 3)
        [proposal] = self._refresh()
        with patch.object(person_suggestions, "_published_inputs", None):  # as after a restart
            self.assertFalse(person_suggestions.refresh_pending_person_suggestions())
            _, unrelated = self._group()
            self._faces(unrelated, [(0, 1)])
            self.assertEqual(person_suggestions.get_person_suggestion_snapshot()[:2], ([proposal], True))

    def test_after_a_restart_published_inputs_are_learned_before_any_pass(self):
        anna, anna_group = self._group("Anna")
        bob, bob_group = self._group("Bob")
        _, anna_open = self._group()
        _, bob_open = self._group()
        _, other_open = self._group()
        self._faces(anna_group, [(1, 0)] * 2)
        bob_faces = self._faces(bob_group, [(0, 1)] * 3)
        self._faces(anna_open, [(1, 0)] * 3)
        self._faces(bob_open, [(0, 1)] * 3)
        self._faces(other_open, [(1, 0)] * 3)
        self._refresh()
        restart = (
            patch.object(person_suggestions, "_published_inputs", None),
            patch.object(library_epoch, "_epoch", "restarted"),
            patch.object(suggestion_inputs, "_cache", None),
        )
        for change in restart:
            change.start()
            self.addCleanup(change.stop)
        # Learning the inputs reads them; it never scores or publishes.
        with patch.object(person_suggestions, "_collect_person_proposals", side_effect=AssertionError):
            self.assertTrue(person_suggestions.remember_published_person_suggestion_inputs())
        self.assertEqual(self._state()[0], self._state()[1])
        first, second, third = person_suggestions.list_person_suggestions()
        self.assertEqual([item["cluster_id"] for item in (first, second, third)], [anna_open, other_open, bob_open])
        self.assertTrue(first["proposal_token"].startswith("restarted."))
        self.assertEqual({first["person_id"], second["person_id"]}, {anna})

        # An accept the review continues, then a regroup moves a named face of Bob: no accept tracks it.
        self.assertEqual(person_suggestions.accept_person_suggestion_assignments([self._decision(first)]), 1)
        with closing(schema.get_conn()) as conn, conn:
            regrouped = conn.execute("INSERT INTO cluster(person_id) VALUES (?)", (bob,)).lastrowid
            conn.execute("UPDATE face SET cluster_id = ? WHERE id = ?", (regrouped, bob_faces[0]))
        self.assertGreater(*self._state())

        # Anna's other proposal stays reviewable and acceptable; Bob's waits for the next pass.
        self.assertEqual(person_suggestions.get_person_suggestion_snapshot()[:2], ([second], True))
        with self.assertRaises(person_suggestions.StalePersonSuggestionError):
            person_suggestions.accept_person_suggestion_assignments([self._decision(third)])
        self.assertEqual(person_suggestions.accept_person_suggestion_assignments([self._decision(second)]), 1)
        with patch.object(person_suggestions, "_published_inputs", None):  # Without learning them: nothing.
            self.assertFalse(person_suggestions.get_person_suggestion_snapshot()[3])
        [refreshed] = self._refresh()
        self.assertEqual((refreshed["cluster_id"], refreshed["person_id"]), (bob_open, bob))

    def test_a_regroup_commit_prepares_named_changes_only_while_the_listing_is_read(self):
        anna, anna_group = self._group("Anna")
        bob, bob_group = self._group("Bob")
        _, anna_open = self._group()
        _, bob_open = self._group()
        self._faces(anna_group, [(1, 0)] * 2)
        bob_faces = self._faces(bob_group, [(0, 1)] * 3)
        self._faces(anna_open, [(1, 0)] * 3)
        self._faces(bob_open, [(0, 1)] * 3)
        self._refresh()
        clock = patch.object(person_suggestions, "_listing_read_at", float("-inf"))
        throttle = patch.object(person_suggestions, "_prepared_at", float("-inf"))
        for change in (clock, throttle):
            change.start()
            self.addCleanup(change.stop)

        def regroup_bob():
            with closing(schema.get_conn()) as conn, conn:
                regrouped = conn.execute("INSERT INTO cluster(person_id) VALUES (?)", (bob,)).lastrowid
                conn.execute("UPDATE face SET cluster_id = ? WHERE id = ?", (regrouped, bob_faces[0]))

        # Nobody reads the listing: a commit compares nothing.
        regroup_bob()
        with patch.object(person_suggestions, "current_named_inputs", side_effect=AssertionError):
            person_suggestions.prepare_named_changes_for_listing()

        # While the listing is read, the commit compares, and the next read uses that.
        self.assertEqual([item["person_id"] for item in person_suggestions.list_person_suggestions()], [anna])
        regroup_bob()
        person_suggestions._prepared_at = float("-inf")
        person_suggestions.prepare_named_changes_for_listing()
        with patch.object(person_suggestions, "current_named_inputs", side_effect=AssertionError):
            [listed] = person_suggestions.list_person_suggestions()
            self.assertEqual((listed["cluster_id"], listed["person_id"]), (anna_open, anna))
            # Within the interval a quick next commit waits for the following one.
            regroup_bob()
            person_suggestions.prepare_named_changes_for_listing()

    def test_a_listing_reuses_recent_named_changes_only_without_a_review_write(self):
        anna, anna_group = self._group("Anna")
        bob, bob_group = self._group("Bob")
        _, anna_open = self._group()
        _, bob_open = self._group()
        self._faces(anna_group, [(1, 0)] * 2)
        bob_faces = self._faces(bob_group, [(0, 1)] * 3)
        self._faces(anna_open, [(1, 0)] * 3)
        self._faces(bob_open, [(0, 1)] * 3)
        [anna_proposal, bob_proposal] = sorted(self._refresh(), key=lambda item: item["person_id"] != anna)
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("UPDATE person_suggestion_state SET generation = generation + 1")
        self.assertEqual(len(person_suggestions.list_person_suggestions()), 2)  # computes the changes

        # A regroup of Bob follows; the listing may keep the recent changes while no review write did.
        with closing(schema.get_conn()) as conn, conn:
            regrouped = conn.execute("INSERT INTO cluster(person_id) VALUES (?)", (bob,)).lastrowid
            conn.execute("UPDATE face SET cluster_id = ? WHERE id = ?", (regrouped, bob_faces[0]))
        settled = Mock(return_value=True)
        with (
            patch.object(person_suggestions, "_review_writes_settled", settled),
            patch.object(person_suggestions, "current_named_inputs", side_effect=AssertionError),
        ):
            self.assertEqual(len(person_suggestions.list_person_suggestions()), 2)
        settled.assert_called()
        # An accept always compares the current state.
        with patch.object(person_suggestions, "_review_writes_settled", settled):
            with self.assertRaises(person_suggestions.StalePersonSuggestionError):
                person_suggestions.accept_person_suggestion_assignments([self._decision(bob_proposal)])
        # After a review write, or once the changes are too old, the listing compares again.
        with patch.object(person_suggestions, "_review_writes_settled", Mock(return_value=False)):
            self.assertEqual([item["person_id"] for item in person_suggestions.list_person_suggestions()], [anna])
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("UPDATE person_suggestion_state SET generation = generation + 1")
        with (
            patch.object(person_suggestions, "_review_writes_settled", settled),
            patch.object(person_suggestions, "LISTING_CHANGES_MAX_AGE_SECONDS", -1.0),
        ):
            self.assertEqual([item["person_id"] for item in person_suggestions.list_person_suggestions()], [anna])
        self.assertEqual(person_suggestions.accept_person_suggestion_assignments([self._decision(anna_proposal)]), 1)

    def test_a_generation_that_moved_on_before_startup_is_not_learned(self):
        _, reference = self._group("Anna")
        _, open_group = self._group()
        self._faces(reference, [(1, 0)] * 2)
        self._faces(open_group, [(1, 0)] * 3)
        self._refresh()
        with (
            patch.object(person_suggestions, "_published_inputs", None),
            patch.object(suggestion_inputs, "_cache", None),
        ):
            _, unrelated = self._group()
            self._faces(unrelated, [(0, 1)])
            self.assertFalse(person_suggestions.remember_published_person_suggestion_inputs())
            self.assertFalse(person_suggestions.get_person_suggestion_snapshot()[3])
            self.assertIsNone(person_suggestions._published_inputs)
        self._refresh()
        with (
            patch.object(person_suggestions, "_published_inputs", None),
            patch.object(suggestion_inputs, "_cache", None),
        ):  # A stopping worker reads nothing.
            self.assertFalse(person_suggestions.remember_published_person_suggestion_inputs(lambda: False))
            self.assertIsNone(person_suggestions._published_inputs)

    def _many_suggestions(self, anna_groups=52, zoe_groups=3):
        _, anna_reference = self._group("anna")
        _, zoe_reference = self._group("Zoe")
        self._faces(anna_reference, [(1, 0)] * 2)
        self._faces(zoe_reference, [(0, 1)] * 2)
        for _ in range(anna_groups):
            self._faces(self._group()[1], [(1, 0)] * 3)
        for _ in range(zoe_groups):
            self._faces(self._group()[1], [(0, 1)] * 3)
        return self._refresh()

    def _client(self, **worker_status):
        def unchanged(*args, **_kwargs):
            return args[0] if args and callable(args[0]) else (lambda endpoint: endpoint)

        app = FastAPI()
        app.include_router(
            create_suggestions_router(
                safe_cluster_mutation=unchanged,
                handle_sqlite_write_contention=nullcontext,
                shared_library_preview=Mock(**{"local_face_history_allowed.return_value": nullcontext(False)}),
                notify_clusters_changed=Mock(),
                mark_cluster_assignments_dirty=Mock(),
                reset_import_resources=Mock(),
                **worker_status,
            )
        )
        return TestClient(app)

    def test_work_status_only_reports_real_pending_work_in_the_current_library(self):
        active = Mock(return_value=True)
        import_blocked = Mock(return_value=False)
        import_job_id = Mock(return_value=None)
        endpoint = "/api/person-suggestions/status"
        with self._client(
            suggestion_worker_active=active,
            suggestion_import_blocked=import_blocked,
            suggestion_import_job_id=import_job_id,
        ) as client:
            with closing(schema.get_conn()) as conn, conn:
                conn.execute("UPDATE person_suggestion_state SET generation = 7, processed_generation = 7")
            idle = client.get(endpoint)
            identity = library_epoch.get_library_epoch()
            self.assertEqual(idle.json(), {"library_id": identity, "generation": 7, "state": "idle"})
            self.assertEqual(idle.headers["cache-control"], "no-store")
            active.assert_not_called()
            import_blocked.assert_not_called()

            with closing(schema.get_conn()) as conn, conn:
                conn.execute("UPDATE person_suggestion_state SET generation = 8")
            self.assertEqual(client.get(endpoint).json(), {"library_id": identity, "generation": 8, "state": "running"})
            active.return_value = False
            self.assertEqual(client.get(endpoint).json(), {"library_id": identity, "generation": 8, "state": "waiting"})
            import_job_id.assert_not_called()
            import_blocked.return_value = True
            waiting = {"library_id": identity, "generation": 8, "state": "waiting", "reason": "import"}
            self.assertEqual(client.get(endpoint).json(), waiting)
            import_job_id.return_value = "current-import"
            self.assertEqual(client.get(endpoint).json(), {**waiting, "blocking_import_job_id": "current-import"})
            import_job_id.return_value = None
            self.assertEqual(client.get(endpoint).json(), waiting)
            with patch.object(
                library, "get_generation", side_effect=[11, HTTPException(409, "Bibliothekswechsel")]
            ) as fence:
                self.assertEqual(client.get(endpoint).status_code, 409)
            fence.assert_called_with(11)

    def test_work_status_links_one_import_while_only_face_work_is_waiting(self):
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("UPDATE person_suggestion_state SET processed_generation = generation")
        face_work = {"batch": "waiting", "outliers": "running"}
        with self._client(
            suggestion_import_blocked=lambda: True,
            suggestion_import_job_id=lambda: "active-import",
            face_suggestion_work=lambda *_: face_work,
        ) as client:
            result = client.get("/api/person-suggestions/status").json()
        self.assertEqual(result["state"], "idle")
        self.assertEqual(result["face_work"], face_work)
        self.assertEqual(result["reason"], "import")
        self.assertEqual(result["blocking_import_job_id"], "active-import")

    def test_summary_pages_reach_every_person_in_listing_order(self):
        full = self._many_suggestions()
        self.assertEqual(len(full), 55)
        self.assertEqual({item["person_name"] for item in full[-3:]}, {"Zoe"})
        client = self._client()

        everything = client.get("/api/person-suggestions", params={"fields": "full"})
        self.assertEqual(everything.json(), full)  # Opt-in: everything with every face id.
        self.assertNotIn("x-person-suggestions-next-cursor", everything.headers)
        plain = client.get("/api/person-suggestions")
        summaries = [{key: value for key, value in item.items() if key != "face_ids"} for item in full]
        self.assertEqual(plain.json(), summaries[:50])  # Without parameters: first page of summaries.
        self.assertEqual(plain.headers["content-encoding"], "gzip")
        self.assertEqual(plain.headers["cache-control"], "no-store")
        self.assertEqual(plain.headers["x-person-suggestions-total"], "55")
        self.assertTrue(plain.headers["x-person-suggestions-next-cursor"])
        # Persons late in the alphabet stay reachable through the cursor.
        rest = client.get(
            "/api/person-suggestions", params={"cursor": plain.headers["x-person-suggestions-next-cursor"]}
        )
        self.assertEqual([item["person_name"] for item in rest.json()][-3:], ["Zoe"] * 3)
        self.assertEqual(
            plain.json() + [{key: value for key, value in item.items() if key != "face_ids"} for item in rest.json()],
            summaries,
        )
        generation = plain.headers["x-person-suggestions-generation"]

        pages, cursor = [], None
        while True:
            reply = client.get(
                "/api/person-suggestions",
                params={
                    "fields": "summary",
                    "limit": 20,
                    **({"cursor": cursor} if cursor else {}),
                },
            )
            self.assertEqual(reply.status_code, 200)
            self.assertEqual(reply.headers["x-person-suggestions-total"], "55")
            self.assertEqual(reply.headers["x-person-suggestions-generation"], generation)
            self.assertEqual(reply.headers["x-person-suggestions-reviewable"], "1")
            pages.append(reply.json())
            cursor = reply.headers.get("x-person-suggestions-next-cursor")
            if cursor is None:
                break
        self.assertEqual([len(page) for page in pages], [20, 20, 15])
        listed = [item for page in pages for item in page]
        self.assertEqual(listed, [{key: value for key, value in item.items() if key != "face_ids"} for item in full])
        self.assertTrue(
            all(item["preview_face_ids"] and item["face_count"] and item["proposal_token"] for item in listed)
        )

        zoe = client.get(
            "/api/person-suggestions", params={"person_id": full[-1]["person_id"], "limit": 2, "fields": "summary"}
        )
        self.assertEqual([item["cluster_id"] for item in zoe.json()], [item["cluster_id"] for item in full[-3:-1]])
        self.assertEqual(zoe.headers["x-person-suggestions-total"], "3")
        self.assertEqual(client.get("/api/person-suggestions", params={"limit": 200}).status_code, 200)
        self.assertEqual(client.get("/api/person-suggestions", params={"limit": 201}).status_code, 422)
        self.assertEqual(client.get("/api/person-suggestions", params={"fields": "ids"}).status_code, 422)
        for cursor in ("x", "WzFd", "WyJhIiwxLDIsIjMiXQ"):
            self.assertEqual(client.get("/api/person-suggestions", params={"cursor": cursor}).status_code, 400)

    def test_numeric_cursor_fields_must_be_bindable(self):
        self._many_suggestions(anna_groups=1, zoe_groups=0)
        client = self._client()
        for confidence, count, cluster_id in (
            (0.8, 2**63, 1),
            (0.8, 1, -(2**63) - 1),
            (10**400, 1, 1),
            (float("nan"), 1, 1),
            (float("inf"), 1, 1),
        ):
            with self.subTest(confidence=confidence, count=count, cluster_id=cluster_id):
                fields = json.dumps(["Anna", confidence, count, cluster_id]).encode()
                cursor = base64.urlsafe_b64encode(fields).decode().rstrip("=")
                response = client.get("/api/person-suggestions", params={"cursor": cursor})
                self.assertEqual(response.status_code, 400)

    def test_cursor_keeps_its_place_when_suggestions_go_and_the_generation_tells_a_new_list(self):
        full = self._many_suggestions(anna_groups=4, zoe_groups=2)
        first = person_suggestions.get_person_suggestion_page(limit=3, summary=True)
        self.assertEqual([item["cluster_id"] for item in first["items"]], [item["cluster_id"] for item in full[:3]])
        # Accepting listed suggestions removes them; the cursor still continues after its last row.
        accepted = full[3]
        self.assertEqual(
            person_suggestions.accept_person_suggestion_assignments(
                [self._decision(first["items"][0]), self._decision(accepted)]
            ),
            2,
        )
        after = person_suggestions.decode_person_suggestion_cursor(first["next_cursor"])
        rest = person_suggestions.get_person_suggestion_page(limit=3, after=after, summary=True)
        self.assertEqual([item["cluster_id"] for item in rest["items"]], [item["cluster_id"] for item in full[4:]])
        self.assertEqual((rest["total"], rest["generation"], rest["next_cursor"]), (4, first["generation"], None))

        self._refresh()
        restarted = person_suggestions.get_person_suggestion_page(limit=3, summary=True)
        self.assertGreater(restarted["generation"], first["generation"])
        self.assertEqual(restarted["total"], 4)

    def test_one_suggestion_with_all_faces_for_a_detail_accept(self):
        _, reference = self._group("Anna")
        _, open_group = self._group()
        self._faces(reference, [(1, 0)] * 2)
        faces = self._faces(open_group, [(1, 0)] * 8)
        [proposal] = self._refresh()
        client = self._client()
        [summary] = client.get("/api/person-suggestions", params={"fields": "summary"}).json()
        self.assertNotIn("face_ids", summary)
        self.assertEqual(summary["preview_face_ids"], faces[:6])

        detail = client.get(f"/api/person-suggestions/{open_group}")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json(), proposal)
        self.assertEqual(detail.headers["x-person-suggestions-reviewable"], "1")
        self.assertEqual(client.get(f"/api/person-suggestions/{reference}").status_code, 404)

        selection = detail.json()["face_ids"][-2:]
        reply = client.post(
            "/api/person-suggestions/accept", json={"assignments": [self._decision(summary, selection, scope="detail")]}
        )
        self.assertEqual(reply.status_code, 200, reply.text)
        self.assertEqual(self._membership()[faces[-1]][1], proposal["person_id"])
        self.assertEqual(client.get(f"/api/person-suggestions/{open_group}").status_code, 404)

    def test_a_changed_person_hides_only_its_own_proposals_until_the_next_pass(self):
        _, anna = self._group("Anna")
        _, bob = self._group("Bob")
        _, anna_open = self._group()
        _, bob_open = self._group()
        self._faces(anna, [(1, 0)] * 2)
        bob_faces = self._faces(bob, [(0, 1)] * 3)
        self._faces(anna_open, [(1, 0)] * 3)
        self._faces(bob_open, [(0, 1)] * 3)
        anna_proposal, bob_proposal = self._refresh()
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("DELETE FROM face WHERE id = ?", (bob_faces[0],))

        self.assertEqual(person_suggestions.get_person_suggestion_snapshot()[:2], ([anna_proposal], True))
        with self.assertRaises(person_suggestions.StalePersonSuggestionError):
            person_suggestions.dismiss_person_suggestion(bob_open, bob_proposal["proposal_token"])
        with self.assertRaises(person_suggestions.StalePersonSuggestionError):
            person_suggestions.accept_person_suggestion_assignments([self._decision(bob_proposal)])
        self.assertEqual(person_suggestions.accept_person_suggestion_assignments([self._decision(anna_proposal)]), 1)
        [refreshed] = self._refresh()
        self.assertEqual(refreshed["cluster_id"], bob_open)

    def test_import_appends_leave_only_unchanged_published_suggestions_reviewable(self):
        person_id, confirmed = self._group("Anna")
        _, changed = self._group()
        _, assignable = self._group()
        _, dismissible = self._group()
        _, next_assignment = self._group()
        self._faces(confirmed, [(1, 0)] * 2)
        for cluster in (changed, assignable, dismissible, next_assignment):
            self._faces(cluster, [(1, 0)] * 3)
        proposals = {proposal["cluster_id"]: proposal for proposal in self._refresh()}
        library_id = library_epoch.get_library_epoch()

        self._import_photo(self.photos / "first-photo.jpg", changed, "darkred")
        self._import_photo(self.photos / "second-photo.jpg", changed, "navy")
        self.assertEqual(
            person_suggestions.get_person_suggestion_snapshot(),
            ([proposals[assignable], proposals[dismissible], proposals[next_assignment]], True, library_id, True),
        )
        with self.assertRaises(person_suggestions.StalePersonSuggestionError):
            person_suggestions.dismiss_person_suggestion(changed, proposals[changed]["proposal_token"])
        before = self._membership()
        with self.assertRaises(person_suggestions.StalePersonSuggestionError):
            person_suggestions.accept_person_suggestion_assignments(
                [
                    self._decision(proposals[assignable]),
                    self._decision(proposals[changed]),
                ]
            )
        self.assertEqual(self._membership(), before)

        person_suggestions.dismiss_person_suggestion(dismissible, proposals[dismissible]["proposal_token"])
        self.assertEqual(
            person_suggestions.list_person_suggestions(), [proposals[assignable], proposals[next_assignment]]
        )
        [selected, *_] = proposals[assignable]["preview_face_ids"]
        self.assertEqual(
            person_suggestions.accept_person_suggestion_assignments(
                [
                    self._decision(proposals[assignable], [selected]),
                ]
            ),
            1,
        )
        self.assertEqual(self._membership()[selected][1], person_id)

        self._import_photo(self.photos / "third-photo.jpg", changed, "gold")
        self.assertEqual(
            person_suggestions.get_person_suggestion_snapshot(), ([proposals[next_assignment]], True, library_id, True)
        )
        self.assertEqual(
            person_suggestions.accept_person_suggestion_assignments([self._decision(proposals[next_assignment])]), 1
        )

    def test_rolled_back_import_and_existing_path_do_not_extend_append_horizon(self):
        _, confirmed = self._group("Anna")
        _, open_group = self._group()
        _, unrelated = self._group()
        self._faces(confirmed, [(1, 0)] * 2)
        self._faces(open_group, [(1, 0)] * 3)
        canonical = self.photos / "original.jpg"
        image_id = self._import_photo(canonical, unrelated, "navy")
        alternate = self.photos / "alternate.jpg"
        copyfile(canonical, alternate)
        with closing(schema.get_conn()) as conn, conn:
            ImportProcessor._attach_location(conn.cursor(), image_id, ImagePreparer.hash_image(alternate))
        initial = self._refresh()
        library_id = library_epoch.get_library_epoch()
        generation = self._state()
        membership = self._membership()

        with self.assertRaises(SourceChangedError):
            self._import_photo(self.photos / "interrupted.jpg", unrelated, "darkred", replace_during_import=True)
        self.assertEqual(self._state(), generation)
        self.assertEqual(self._membership(), membership)
        self.assertEqual(person_suggestions.get_person_suggestion_snapshot(), (initial, False, library_id, True))

        self._import_photo(canonical, unrelated, "gold")
        self._import_photo(self.photos / "new.jpg", unrelated, "green")
        # Past the append horizon, but no named face changed: the published proposal stays.
        unchanged = [proposal for proposal in initial if proposal["cluster_id"] != unrelated]
        self.assertEqual(person_suggestions.get_person_suggestion_snapshot(), (unchanged, True, library_id, True))
        with patch.object(person_suggestions, "_published_inputs", None):  # as after a restart
            self.assertEqual(person_suggestions.get_person_suggestion_snapshot(), ([], True, library_id, False))

    def test_existing_pending_snapshot_remains_blocked_after_append_horizon_migration(self):
        _, confirmed = self._group("Anna")
        _, candidate = self._group()
        self._faces(confirmed, [(1, 0)] * 2)
        self._faces(candidate, [(1, 0)] * 3)
        [proposal] = self._refresh()
        self._faces(candidate, [(1, 0)])
        before = self._membership()
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("DROP TABLE person_suggestion_append_state")

        schema.init_db()
        self.assertEqual(person_suggestions.get_person_suggestion_snapshot()[:2], ([], True))
        with self.assertRaises(person_suggestions.StalePersonSuggestionError):
            person_suggestions.dismiss_person_suggestion(candidate, proposal["proposal_token"])
        self.assertEqual(self._membership(), before)

    def test_old_writer_invalidates_an_append_horizon_without_changing_legacy_schema(self):
        _, confirmed = self._group("Anna")
        _, candidate = self._group()
        _, unrelated = self._group()
        self._faces(confirmed, [(1, 0)] * 2)
        self._faces(candidate, [(1, 0)] * 3)
        [proposal] = self._refresh()
        self._import_photo(self.photos / "first-photo.jpg", unrelated, "darkred")
        self.assertEqual(person_suggestions.get_person_suggestion_snapshot()[3], True)

        with closing(schema.get_conn()) as conn, conn:
            conn.execute("INSERT OR IGNORE INTO person_suggestion_state VALUES (1, 1, 0)")
            conn.execute("UPDATE person_suggestion_state SET generation = generation + 1 WHERE id = 1")
        self._import_photo(self.photos / "second-photo.jpg", unrelated, "navy")

        self.assertEqual(person_suggestions.get_person_suggestion_snapshot()[3], True)
        with patch.object(person_suggestions, "_published_inputs", None):  # as after a restart
            self.assertEqual(person_suggestions.get_person_suggestion_snapshot()[3], False)
            with self.assertRaises(person_suggestions.StalePersonSuggestionError):
                person_suggestions.accept_person_suggestion_assignments([self._decision(proposal)])

    def test_proposal_needs_support_from_three_distinct_canonical_photos(self):
        _, confirmed = self._group("Anna")
        _, open_group = self._group()
        self._faces(confirmed, [(1, 0)] * 3, single_photo=True)
        supported = self._faces(open_group, [(1, 0)] * 5, single_photo=True)
        self.assertEqual(self._refresh(), [])
        supported += self._faces(open_group, [(1, 0)])
        self.assertEqual(self._refresh(), [])
        supported += self._faces(open_group, [(1, 0)])
        [proposal] = self._refresh()
        self.assertEqual(proposal["face_ids"], supported)
        self.assertEqual(len(proposal["reference_face_ids"]), 1)

    def test_group_evidence_deduplicates_visual_hashes_and_burst_and_invalidates_old_token(self):
        _, confirmed = self._group("Anna")
        _, inbox = self._group()
        self._faces(confirmed, [(1, 0)] * 2)
        faces = self._faces(inbox, [(1, 0)] * 5)
        [baseline] = self._refresh()
        self.assertEqual(baseline["independent_capture_count"], 5)
        self._image_metadata(faces[0], visual_hash="duplicate", captured_at="2026-11-27T11:15:30")
        self._image_metadata(faces[1], visual_hash="duplicate")
        self._image_metadata(faces[2], captured_at="2026-11-27T11:15:32")
        self._image_metadata(faces[4], visual_hash="other-duplicate")
        self._image_metadata(faces[3], visual_hash="other-duplicate")
        with self.assertRaises(person_suggestions.StalePersonSuggestionError):
            person_suggestions.accept_person_suggestion_assignments([self._decision(baseline)])
        self.assertEqual(self._refresh(), [])
        self._image_metadata(faces[4], visual_hash="independent")
        [proposal] = self._refresh()
        self.assertEqual((proposal["proposal_kind"], proposal["independent_capture_count"]), ("group", 3))
        self.assertEqual(proposal["face_ids"], faces)

    def test_capture_copies_and_time_comparability(self):
        first = capture_evidence(
            {
                "image_id": 1,
                "content_hash": "bytes",
                "directory": "/pics",
                "captured_at_utc": "2026-11-27T11:15:30+00:00",
            }
        )
        self.assertTrue(same_capture(first, capture_evidence({"image_id": 2, "content_hash": "bytes"})))
        self.assertTrue(
            same_capture(
                first,
                capture_evidence({"image_id": 3, "directory": "/pics", "captured_at_utc": "2026-11-27T12:15:33+01:00"}),
            )
        )
        self.assertFalse(
            same_capture(
                first, capture_evidence({"image_id": 4, "directory": "/pics", "captured_at": "2026-11-27T11:15:30"})
            )
        )
        self.assertFalse(
            same_capture(
                first,
                capture_evidence(
                    {"image_id": 5, "directory": "/elsewhere", "captured_at_utc": "2026-11-27T11:15:30+00:00"}
                ),
            )
        )

    def test_hint_needs_independent_matching_references_and_explicit_detail_selection(self):
        person, confirmed = self._group("Anna")
        _, other = self._group("Bob")
        _, inbox = self._group()
        refs = self._faces(confirmed, [(1, 0)] * 2, single_photo=True)
        self._faces(other, [(0, 1)] * 2)
        selected = self._faces(inbox, [(1, 0)])
        self.assertEqual(self._refresh(), [])
        refs += self._faces(confirmed, [(1, 0)])
        [hint] = self._refresh()
        self.assertEqual(
            (hint["proposal_kind"], hint["independent_capture_count"], hint["recommended"]), ("hint", 1, False)
        )
        self.assertEqual((hint["face_ids"], len(hint["reference_face_ids"])), (selected, 2))
        self.assertTrue(set(hint["reference_face_ids"]).issubset(refs))
        with self.assertRaises(person_suggestions.StalePersonSuggestionError):
            person_suggestions.accept_person_suggestion_assignments([self._decision(hint)])
        person_suggestions.accept_person_suggestion_assignments([self._decision(hint, scope="detail")])
        self.assertEqual(self._membership()[selected[0]][1], person)

    def test_trust_in_one_appearance_does_not_remove_other_mode(self):
        person, confirmed = self._group("Anna")
        _, inbox = self._group()
        trusted, _ = self._faces(confirmed, [(1, 0)] * 2)
        other_appearance = self._faces(confirmed, [(0, 1)] * 2)
        storage.set_trusted_assignment_examples([trusted], person)
        match = self._faces(inbox, [(0, 1)] * 3)
        [proposal] = self._refresh()
        self.assertEqual(proposal["face_ids"], match)
        self.assertEqual(set(proposal["reference_face_ids"]), set(other_appearance))

    def test_distinct_crop_already_on_named_photo_is_excluded_from_proposal(self):
        _, confirmed = self._group("Anna")
        _, inbox = self._group()
        references = self._faces(confirmed, [(1, 0)] * 2)
        faces = self._faces(inbox, [(1, 0)] * 4)
        with closing(schema.get_conn()) as conn, conn:
            conn.execute(
                "UPDATE face SET bbox_x = 0, bbox_y = 0, bbox_w = 40, bbox_h = 40 WHERE id = ?", (references[0],)
            )
            conn.execute(
                """UPDATE face SET bbox_x = 100, bbox_y = 0, bbox_w = 40, bbox_h = 40,
                            image_id = (SELECT image_id FROM face WHERE id = ?) WHERE id = ?""",
                (references[0], faces[0]),
            )
        [proposal] = self._refresh()
        self.assertEqual(proposal["face_ids"], faces[1:])
        self.assertEqual(proposal["independent_capture_count"], 3)

    def test_bulk_accept_rejects_distinct_crops_on_exact_photo_copies_atomically(self):
        person, confirmed = self._group("Anna")
        _, first = self._group()
        _, second = self._group()
        self._faces(confirmed, [(1, 0)] * 2)
        first_ids = self._faces(first, [(1, 0)] * 3)
        second_ids = self._faces(second, [(1, 0)] * 3)
        self._image_metadata(first_ids[0], visual_hash="same-pixels")
        self._image_metadata(second_ids[0], visual_hash="same-pixels")
        with closing(schema.get_conn()) as conn, conn:
            conn.executemany(
                "UPDATE face SET bbox_x = ?, bbox_y = 0, bbox_w = 40, bbox_h = 40 WHERE id = ?",
                ((0, first_ids[0]), (100, second_ids[0])),
            )
        initial = self._membership()
        first_proposal, second_proposal = self._refresh()
        first_choice = self._decision(first_proposal, first_ids[:2])
        second_choice = self._decision(second_proposal, second_ids[:2])
        with self.assertRaises(person_suggestions.PersonSuggestionPhotoConflict) as conflict:
            person_suggestions.accept_person_suggestion_assignments([first_choice, second_choice], record_history=True)
        self.assertEqual(conflict.exception.conflicts, [(first_ids[0], second_ids[0])])
        self.assertEqual(self._membership(), initial)
        self.assertIsNone(history.face_action_history(library_epoch.get_library_epoch())["undo"])
        second_choice["face_ids"] = [second_ids[1]]
        count, action = person_suggestions.accept_person_suggestion_assignments(
            [first_choice, second_choice], record_history=True
        )
        self.assertEqual((count, action["face_count"]), (2, 3))
        assigned = self._membership()
        self.assertEqual(
            {face_id for face_id in assigned if assigned[face_id] != initial[face_id]}, {*first_ids[:2], second_ids[1]}
        )
        self.assertEqual(assigned[first_ids[0]][1], person)

    def test_exact_duplicate_inherits_negative_or_conflicting_trusted_crop_for_suggestions(self):
        for evidence in ("negative", "trusted"):
            with self.subTest(evidence=evidence):
                person, confirmed = self._group("Anna " + evidence)
                _, other = self._group("Ben " + evidence)
                _, inbox = self._group()
                point = (1, 0) if evidence == "negative" else (-1, 0)
                self._faces(confirmed, [point] * 2)
                [known] = self._faces(other, [(0, 1)] if evidence == "negative" else [(0, -1)])
                proposed = self._faces(inbox, [point] * 4)
                for face_id in (known, proposed[0]):
                    self._image_metadata(face_id, visual_hash="copy-" + evidence)
                with closing(schema.get_conn()) as conn, conn:
                    conn.execute(
                        "UPDATE face SET bbox_x = 0, bbox_y = 0, bbox_w = 40, bbox_h = 40 WHERE id IN (?, ?)",
                        (known, proposed[0]),
                    )
                if evidence == "negative":
                    storage.reject_face_person_assignments([known], person)
                else:
                    other_person = self._membership()[known][1]
                    storage.set_trusted_assignment_examples([known], other_person)
                suggestion = next(choice for choice in self._refresh() if choice["cluster_id"] == inbox)
                self.assertEqual(suggestion["face_ids"], proposed[1:])

    def test_accept_rechecks_reference_membership_and_independent_proof_inside_batch(self):
        _, confirmed = self._group("Anna")
        _, inbox = self._group()
        self._faces(confirmed, [(1, 0)] * 2)
        self._faces(inbox, [(1, 0)] * 3)
        [suggestion] = self._refresh()
        before = self._membership()
        with closing(schema.get_conn()) as conn, conn:
            conn.execute(
                "UPDATE cluster_person_suggestion SET reference_face_ids = '[99999]' WHERE cluster_id = ?", (inbox,)
            )
        with self.assertRaises(person_suggestions.StalePersonSuggestionError):
            person_suggestions.accept_person_suggestion_assignments([self._decision(suggestion)], record_history=True)
        self.assertEqual(self._membership(), before)

    def test_automatic_grouping_respects_separations_and_manual_override_is_exact(self):
        _, inbox = self._group()
        first, second, third = self._faces(inbox, [(1, 0)] * 3)
        with closing(schema.get_conn()) as conn, conn:
            conn.executemany(
                "INSERT INTO face_pair_separation(first_face_id, second_face_id) VALUES (?, ?)",
                ((first, second), (second, third)),
            )
        self.assertEqual(reclustering.recluster_all_active_faces(), 3)
        groups = self._membership()
        self.assertNotEqual(groups[first], groups[second])
        self.assertNotEqual(groups[second], groups[third])

        manual = storage.create_cluster_from_faces([first, second])
        self.assertEqual(self._membership()[first], (manual, None))
        self.assertEqual(self._membership()[second], (manual, None))
        with closing(schema.get_conn()) as conn:
            self.assertEqual(
                [tuple(row) for row in conn.execute("SELECT first_face_id, second_face_id FROM face_pair_separation")],
                [(second, third)],
            )
        reclustering.recluster_all_active_faces()
        groups = self._membership()
        self.assertEqual(groups[first], groups[second])
        self.assertNotEqual(groups[second], groups[third])

    def test_multi_person_acceptance_is_one_exact_reversible_operation(self):
        anna, anna_group = self._group("Anna")
        bob, bob_group = self._group("Bob")
        _, first = self._group()
        _, second = self._group()
        self._faces(anna_group, [(1, 0)] * 2)
        self._faces(bob_group, [(0, 1)] * 2)
        first_ids = self._faces(first, [(1, 0)] * 3)
        second_ids = self._faces(second, [(0, 1)] * 3)
        initial = self._membership()
        proposals = self._refresh()
        selected = [first_ids[0], second_ids[0]]
        choices = [self._decision(proposal, [face_id]) for proposal, face_id in zip(proposals, selected)]
        count, action = person_suggestions.accept_person_suggestion_assignments(choices, record_history=True)
        self.assertEqual(
            (count, action["action"], action["face_count"], action["person_name"]),
            (2, "accept_person_suggestions", 2, None),
        )
        assigned = self._membership()
        self.assertEqual([assigned[face_id][1] for face_id in selected], [anna, bob])
        self.assertEqual({face_id for face_id in assigned if assigned[face_id] != initial[face_id]}, set(selected))
        library = library_epoch.get_library_epoch()
        snapshot = history.face_action_history(library)
        undo = history.replay_face_action(action["id"], snapshot["revision"], library)
        self.assertEqual(self._membership(), initial)
        history.replay_face_action(action["id"], undo["history"]["revision"], library, redo=True)
        self.assertEqual(self._membership(), assigned)

    def test_preview_cannot_confirm_a_face_only_shown_in_detail(self):
        anna, confirmed = self._group("Anna")
        _, open_group = self._group()
        self._faces(confirmed, [(1, 0)] * 2)
        supported = self._faces(open_group, [(1, 0)] * 8)
        [proposal] = self._refresh()
        self.assertEqual(proposal["preview_face_ids"], supported[:6])
        initial = self._membership()
        with self.assertRaises(person_suggestions.StalePersonSuggestionError):
            person_suggestions.accept_person_suggestion_assignments([self._decision(proposal, supported[6:])])
        self.assertEqual(self._membership(), initial)
        self.assertEqual(
            person_suggestions.accept_person_suggestion_assignments(
                [
                    self._decision(proposal, supported[6:], scope="detail"),
                ]
            ),
            1,
        )
        self.assertEqual(self._membership()[supported[-1]][1], anna)
        self.assertEqual(self._membership()[supported[0]], (open_group, None))

    def test_stale_generation_invalidates_membership_references_and_profile(self):
        _, confirmed = self._group("Anna")
        _, open_group = self._group()
        references = self._faces(confirmed, [(1, 0)] * 2)
        self._faces(open_group, [(1, 0)] * 3)
        [proposal] = self._refresh()
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("UPDATE person SET name = 'Anne' WHERE name = 'Anna'")
        # A rename changes no evidence: the proposal stays as it was, under the new name.
        self.assertEqual(person_suggestions.list_person_suggestions(), [{**proposal, "person_name": "Anne"}])
        for kind in ("profile", "reference", "membership"):
            with self.subTest(kind=kind):
                [proposal] = self._refresh()
                if kind == "profile":
                    storage.set_cluster_distance_threshold(0.51)
                elif kind == "reference":
                    with closing(schema.get_conn()) as conn, conn:
                        conn.execute("DELETE FROM face WHERE id = ?", (references[0],))
                else:
                    self._faces(open_group, [(-1, 0)])
                before = self._membership()
                self.assertEqual(person_suggestions.list_person_suggestions(), [])
                with self.assertRaises(person_suggestions.StalePersonSuggestionError):
                    person_suggestions.accept_person_suggestion_assignments([self._decision(proposal)])
                with self.assertRaises(person_suggestions.StalePersonSuggestionError):
                    person_suggestions.dismiss_person_suggestion(open_group, proposal["proposal_token"])
                self.assertEqual(self._membership(), before)

    def test_bulk_validation_is_atomic_and_legacy_payloads_are_inert(self):
        person, confirmed = self._group("Anna")
        _, first = self._group()
        _, second = self._group()
        self._faces(confirmed, [(1, 0)] * 2)
        self._faces(first, [(1, 0)] * 3)
        self._faces(second, [(1, 0)] * 3)
        initial = self._membership()
        with closing(schema.get_conn()) as conn, conn:
            conn.execute(
                """INSERT INTO cluster_person_suggestion(cluster_id, person_id, confidence, best_distance,
                   runner_up_margin, support_count, face_count, support_ratio) VALUES (?, ?, .8, .2, .1, 3, 3, 1)""",
                (first, person),
            )
        self.assertEqual(person_suggestions.list_person_suggestions(), [])
        with self.assertRaises(person_suggestions.StalePersonSuggestionError):
            person_suggestions.accept_person_suggestions(person, [first])
        with self.assertRaises(ValueError):
            person_suggestions.accept_person_suggestion_assignments([{"person_id": person, "cluster_ids": [first]}])
        self.assertEqual(self._membership(), initial)

        choices = self._refresh()
        self.assertEqual(len(choices), 2)
        valid = self._decision(choices[0])
        invalid = {**self._decision(choices[1]), "proposal_token": "stale"}
        with self.assertRaises(person_suggestions.StalePersonSuggestionError):
            person_suggestions.accept_person_suggestion_assignments([valid, invalid])
        self.assertEqual(self._membership(), initial)
        self.assertEqual(
            person_suggestions.accept_person_suggestion_assignments([valid, self._decision(choices[1])]), 2
        )

    def test_epoch_protects_old_clients_and_in_flight_workers_even_with_same_generation(self):
        _, confirmed = self._group("Anna")
        _, open_group = self._group()
        self._faces(confirmed, [(1, 0)] * 2)
        self._faces(open_group, [(1, 0)] * 3)
        [before] = self._refresh()
        old_state = self._state()
        library_epoch.invalidate_library_epoch()
        [after] = person_suggestions.list_person_suggestions()
        self.assertEqual(self._state(), old_state)
        self.assertNotEqual(before["proposal_token"], after["proposal_token"])
        self.assertFalse(person_suggestions.is_person_suggestion_epoch_current(before["proposal_token"]))
        self.assertTrue(person_suggestions.is_person_suggestion_epoch_current(after["proposal_token"]))
        self.assertFalse(person_suggestions.is_person_suggestion_epoch_current(library_epoch.get_library_epoch()))
        with self.assertRaises(person_suggestions.StalePersonSuggestionError):
            person_suggestions.accept_person_suggestion_assignments([self._decision(before)])

        self._faces(open_group, [(1, 0)])
        collect = person_suggestions._collect_person_proposals

        def rotate_epoch(conn, can_continue):
            proposals = collect(conn, can_continue)
            library_epoch.invalidate_library_epoch()
            return proposals

        with patch.object(person_suggestions, "_collect_person_proposals", side_effect=rotate_epoch):
            self.assertFalse(person_suggestions.refresh_pending_person_suggestions())
        self.assertEqual(person_suggestions.list_person_suggestions(), [])
        self.assertFalse(person_suggestions.refresh_pending_person_suggestions(Mock(side_effect=[True, False])))
        self.assertEqual(person_suggestions.list_person_suggestions(), [])
        self.assertEqual(self._refresh()[0]["support_count"], 4)

    def test_foreground_reads_pause_scoring_until_the_generation_is_published(self):
        # #273: a 5 s UI poll made publication briefly impossible during every
        # long pass; aborting on each one meant suggestions never became current.
        _, confirmed = self._group("Anna")
        self._faces(confirmed, [(1, 0)] * 2)
        for _ in range(8):
            _, open_group = self._group()
            self._faces(open_group, [(1, 0)] * 3)
        calls = []

        def busy_every_third_check():
            calls.append(len(calls) % 3 != 2)
            return calls[-1]

        with patch.object(background_pass, "CHECK_SECONDS", 0), patch.object(background_pass, "sleep"):
            self.assertTrue(
                person_suggestions.refresh_pending_person_suggestions(
                    busy_every_third_check,
                    may_continue=lambda: True,
                )
            )
        self.assertIn(False, calls)
        generation, processed = self._state()
        self.assertEqual(processed, generation)
        self.assertEqual(len(person_suggestions.list_person_suggestions()), 8)

    def test_writes_stop_scoring_but_endless_reads_only_slow_it_down(self):
        _, confirmed = self._group("Anna")
        _, open_group = self._group()
        self._faces(confirmed, [(1, 0)] * 2)
        self._faces(open_group, [(1, 0)] * 3)
        readiness = iter([True, False])
        with patch.object(background_pass, "CHECK_SECONDS", 0), patch.object(background_pass, "sleep"):
            self.assertFalse(
                person_suggestions.refresh_pending_person_suggestions(
                    lambda: next(readiness, False),
                    may_continue=lambda: False,
                )
            )
            self.assertEqual(self._state()[1], 0)
            # A library that is never quiet must not starve the pass (#273).
            with patch.object(background_pass, "MAX_PAUSE_SECONDS", 0):
                self.assertTrue(
                    person_suggestions.refresh_pending_person_suggestions(
                        lambda: False,
                        may_continue=lambda: True,
                    )
                )
        self.assertEqual(len(person_suggestions.list_person_suggestions()), 1)

    def test_worker_only_publishes_the_generation_it_scored(self):
        _, confirmed = self._group("Anna")
        _, open_group = self._group()
        self._faces(confirmed, [(1, 0)] * 2)
        self._faces(open_group, [(1, 0)] * 3)
        collect = person_suggestions._collect_person_proposals

        def append_face(conn, can_continue):
            proposals = collect(conn, can_continue)
            self._faces(open_group, [(1, 0)])
            return proposals

        with patch.object(person_suggestions, "_collect_person_proposals", side_effect=append_face):
            self.assertFalse(person_suggestions.refresh_pending_person_suggestions())
        self.assertEqual(person_suggestions.list_person_suggestions(), [])
        self.assertEqual(self._refresh()[0]["support_count"], 4)

    def test_dismissal_suppresses_same_evidence_and_rejects_an_old_token(self):
        _, confirmed = self._group("Anna")
        _, open_group = self._group()
        self._faces(confirmed, [(1, 0)] * 2)
        self._faces(open_group, [(1, 0)] * 3)
        [proposal] = self._refresh()
        person_suggestions.dismiss_person_suggestion(open_group, proposal["proposal_token"])
        self.assertEqual(person_suggestions.list_person_suggestions(), [])
        storage.set_cluster_distance_threshold(0.51)
        self.assertEqual(self._refresh(), [])
        self._faces(open_group, [(1, 0)])
        [changed] = self._refresh()
        self.assertEqual(changed["support_count"], 4)
        with self.assertRaises(person_suggestions.StalePersonSuggestionError):
            person_suggestions.dismiss_person_suggestion(open_group, proposal["proposal_token"])
        self.assertEqual(person_suggestions.list_person_suggestions(), [changed])


if __name__ == "__main__":
    unittest.main()
