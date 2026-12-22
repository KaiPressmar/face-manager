import json
import tempfile
import unittest
from contextlib import ExitStack, closing
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
from fastapi import HTTPException, Response

from backend import app
from backend.db import schema
from backend.services import background_pass, person_face_scoring as scoring, reclustering, storage
from backend.services import person_face_score_store as score_store
from backend.services import face_action_history as history
from backend.services.capture_evidence import CaptureEvidence
from backend.services.library_epoch import get_library_epoch, invalidate_library_epoch
from backend.tests.router_endpoints import person_batch_endpoints


def _vector(axis, rng, noise=0.02, mix=None):
    vector = np.zeros(512, dtype=np.float32)
    vector[axis] = 1.0
    if mix is not None:
        vector[mix] = 1.0
    vector += noise * rng.standard_normal(512).astype(np.float32)
    return vector / np.linalg.norm(vector)


class FaceSuggestionActivityTest(unittest.TestCase):
    def test_scoring_and_ranking_are_distinct_and_fenced_by_library(self):
        with patch.object(scoring, "_snapshot", None):
            waiting = {"batch": "waiting", "outliers": "idle"}
            self.assertEqual(scoring.read_face_suggestion_work("current", 2), waiting)
            with scoring._face_work_phase("previous", "scoring"):
                self.assertEqual(scoring.read_face_suggestion_work("current", 2), waiting)
            with scoring._face_work_phase("current", "scoring"):
                self.assertEqual(
                    scoring.read_face_suggestion_work("current", 2), {"batch": "running", "outliers": "idle"}
                )
            self.assertEqual(scoring.read_face_suggestion_work("current", 2), waiting)
        snapshot = Mock(epoch="current", generation=2, outliers=None)
        with patch.object(scoring, "_snapshot", snapshot):
            self.assertEqual(scoring.read_face_suggestion_work("current", 2), {"batch": "idle", "outliers": "waiting"})
            with scoring._face_work_phase("current", "ranking"):
                self.assertEqual(
                    scoring.read_face_suggestion_work("current", 2), {"batch": "idle", "outliers": "running"}
                )


class VoteTest(unittest.TestCase):
    def test_copies_and_bursts_form_one_capture(self):
        moment = __import__("datetime").datetime(2024, 5, 1, 12, 0, 0)
        delta = __import__("datetime").timedelta
        evidence = [
            CaptureEvidence(1, "a", None, "/x", moment),
            CaptureEvidence(2, None, None, "/x", moment + delta(seconds=2)),
            CaptureEvidence(3, "a", None, "/y", None),
            CaptureEvidence(4, None, None, "/x", moment + delta(seconds=30)),
            CaptureEvidence(5, None, None, "/z", moment + delta(seconds=1)),
        ]
        groups = scoring.capture_groups(evidence)
        self.assertEqual(groups[0], groups[1])
        self.assertEqual(groups[0], groups[2])
        self.assertEqual(len({groups[0], groups[3], groups[4]}), 3)

    def test_burst_duplicates_vote_once(self):
        rng = np.random.default_rng(1)
        # Ten frames of one burst for person 1 are closest, but count as one vote.
        vectors = np.vstack([_vector(0, rng, 0.01) for _ in range(10)] + [_vector(0, rng, 0.03) for _ in range(8)])
        persons = np.asarray([1] * 10 + [2] * 8)
        groups = np.asarray([0] * 10 + list(range(1, 9)))
        refs = scoring._References.build(vectors, persons, groups, np.full(18, -1))
        result = scoring._vote(_vector(0, rng, 0.01)[None, :], refs)
        best, votes, *_ = scoring._winners(result)
        self.assertEqual(int(refs.persons[best[0]]), 2)
        self.assertEqual(int(result.votes[0, 0]), 1)
        self.assertEqual(int(votes[0]), 8)
        self.assertEqual(int(result.counted[0]), 9)

    def test_vote_rule_requires_majority_and_distance(self):
        rng = np.random.default_rng(2)
        vectors = np.vstack([_vector(0, rng) for _ in range(10)] + [_vector(1, rng) for _ in range(10)])
        refs = scoring._References.build(vectors, np.asarray([1] * 10 + [2] * 10), np.arange(20), np.full(20, -1))
        queries = np.vstack([_vector(0, rng), _vector(0, rng, mix=1), _vector(7, rng)])
        result = scoring._vote(queries, refs, min_similarity=1 - scoring.MAX_DISTANCE)
        best, votes, distance, _, second_distance = scoring._winners(result)
        qualifies = scoring._qualifies(votes, distance, second_distance - distance)
        # The far face cannot reach any named face and is skipped before voting.
        self.assertEqual(result.rows.tolist(), [0, 1])
        self.assertEqual(qualifies.tolist(), [True, False])
        self.assertEqual(int(refs.persons[best[0]]), 1)
        self.assertGreater(second_distance[0] - distance[0], 0.5)


class PersonFaceScoringTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        database = patch.object(schema, "DB_PATH", str(Path(directory.name) / "database.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        schema.init_db()
        scoring.reset_person_face_scores()
        self.addCleanup(scoring.reset_person_face_scores)
        self.rng = np.random.default_rng(7)
        self.image_number = 0
        self.anna, anna_cluster = self._group("Anna")
        self.ben, ben_cluster = self._group("Ben")
        self.anna_faces = self._faces(anna_cluster, [_vector(0, self.rng) for _ in range(12)])
        self.ben_faces = self._faces(ben_cluster, [_vector(1, self.rng) for _ in range(12)])
        _, self.pair_cluster = self._group()
        _, self.single_cluster = self._group()
        _, self.ben_cluster_open = self._group()
        _, self.other_cluster = self._group()
        self.pair = self._faces(self.pair_cluster, [_vector(0, self.rng) for _ in range(2)])
        self.single = self._faces(self.single_cluster, [_vector(0, self.rng)])
        self.open_ben = self._faces(self.ben_cluster_open, [_vector(1, self.rng)])
        self.ambiguous, self.stranger = self._faces(
            self.other_cluster,
            [_vector(0, self.rng, mix=1), _vector(9, self.rng)],
        )

    def _group(self, name=None):
        with closing(schema.get_conn()) as conn, conn:
            person_id = conn.execute("INSERT INTO person(name) VALUES (?)", (name,)).lastrowid if name else None
            return person_id, conn.execute("INSERT INTO cluster(person_id) VALUES (?)", (person_id,)).lastrowid

    def _faces(self, cluster_id, vectors):
        ids = []
        with closing(schema.get_conn()) as conn, conn:
            for vector in vectors:
                self.image_number += 1
                image_id = conn.execute(
                    "INSERT INTO image(path, directory, filename) VALUES (?, '/pictures', ?)",
                    (f"/pictures/{self.image_number}.jpg", f"{self.image_number}.jpg"),
                ).lastrowid
                ids.append(
                    conn.execute(
                        "INSERT INTO face(image_id, cluster_id, embedding, bbox_x, bbox_y, bbox_w, bbox_h)"
                        " VALUES (?, ?, ?, 10, 10, 50, 50)",
                        (image_id, cluster_id, vector.astype(np.float32).tobytes()),
                    ).lastrowid
                )
        return ids

    def _sql(self, statement, parameters=()):
        with closing(schema.get_conn()) as conn, conn:
            return [tuple(row) for row in conn.execute(statement, parameters).fetchall()]

    def _refresh(self):
        self.assertTrue(scoring.refresh_person_face_scores())
        return scoring.get_person_batch_suggestions()

    def _entry(self, result, person_id):
        return next((item for item in result["items"] if item["person_id"] == person_id), None)

    def _owner(self, face_id):
        return self._sql(
            "SELECT c.person_id FROM face f LEFT JOIN cluster c ON c.id = f.cluster_id WHERE f.id = ?",
            (face_id,),
        )[0][0]

    def test_scoring_proposes_singletons_and_pairs_but_not_ambiguous_or_far_faces(self):
        result = self._refresh()
        self.assertTrue(result["reviewable"])
        self.assertFalse(result["pending"])
        anna = self._entry(result, self.anna)
        self.assertEqual(anna["person_name"], "Anna")
        self.assertEqual(anna["face_count"], 3)
        self.assertEqual(anna["group_count"], 2)
        self.assertEqual({group["cluster_id"] for group in anna["groups"]}, {self.pair_cluster, self.single_cluster})
        self.assertEqual(
            sorted(face for group in anna["groups"] for face in group["face_ids"]), sorted(self.pair + self.single)
        )
        confidences = [group["confidence"] for group in anna["groups"]]
        self.assertEqual(confidences, sorted(confidences, reverse=True))
        for group in anna["groups"]:
            self.assertGreaterEqual(group["min_votes"], scoring.MIN_VOTES)
            self.assertLessEqual(group["best_distance"], scoring.MAX_DISTANCE)
            self.assertEqual(group["preview_face_ids"], group["face_ids"][: scoring.PREVIEW_LIMIT])
        self.assertEqual(self._entry(result, self.ben)["face_count"], 1)
        proposed = {face for item in result["items"] for group in item["groups"] for face in group["face_ids"]}
        self.assertNotIn(self.ambiguous, proposed)
        self.assertNotIn(self.stranger, proposed)
        # Paging keeps responses small.
        page = scoring.get_person_batch_suggestions(limit=1, group_limit=1)
        self.assertEqual(page["total"], 2)
        self.assertEqual(len(page["items"]), 1)
        self.assertEqual(len(page["items"][0]["groups"]), 1)

    def test_rejections_separations_and_dismissals_rule_out_the_person(self):
        self._sql("INSERT INTO face_person_rejection(face_id, person_id) VALUES (?, ?)", (self.single[0], self.anna))
        self._sql("INSERT INTO face_pair_separation VALUES (?, ?)", tuple(sorted((self.anna_faces[0], self.pair[0]))))
        result = self._refresh()
        self.assertEqual(
            [face for group in self._entry(result, self.anna)["groups"] for face in group["face_ids"]],
            [self.pair[1]],
        )
        # A dismissal applies immediately, without a new scoring pass.
        self.assertEqual(scoring.dismiss_person_batch(self.ben, self.open_ben), 1)
        self.assertIsNone(self._entry(scoring.get_person_batch_suggestions(), self.ben))
        # Separations recorded after publication also apply immediately.
        self._sql("INSERT INTO face_pair_separation VALUES (?, ?)", tuple(sorted((self.anna_faces[1], self.pair[1]))))
        self.assertEqual(scoring.get_person_batch_suggestions()["items"], [])

    def _endpoints(self, stack):
        self.notify = stack.enter_context(patch.object(app, "notify_clusters_changed"))
        self.dirty = stack.enter_context(patch.object(app, "mark_cluster_assignments_dirty"))
        stack.enter_context(patch.object(app, "reset_import_resources"))
        return person_batch_endpoints()

    def _accept(self, endpoints, entry, face_ids, **extra):
        return endpoints["api_accept_person_batch_suggestions"](
            {
                "person_id": entry["person_id"],
                "token": entry["token"],
                "face_ids": face_ids,
                **extra,
            }
        )

    def test_accept_is_atomic_undoable_and_rejects_stale_tokens(self):
        result = self._refresh()
        anna = self._entry(result, self.anna)
        with ExitStack() as stack:
            endpoints = self._endpoints(stack)
            for faces in ([*self.pair, self.stranger], [*self.pair, *self.open_ben]):
                with self.assertRaises(HTTPException) as error:
                    self._accept(endpoints, anna, faces)
                self.assertEqual(error.exception.status_code, 409)
            with self.assertRaises(HTTPException) as error:
                self._accept(endpoints, dict(anna, token=anna["token"][:-1] + "0"), self.pair)
            self.assertEqual(error.exception.status_code, 409)
            self.assertEqual({self._owner(face) for face in self.pair + self.single}, {None})
            self.notify.assert_not_called()

            accepted = self._accept(endpoints, anna, self.pair + self.single, record_history=True)
            self.assertEqual(accepted["accepted_count"], 3)
            self.assertEqual(len(accepted["cluster_ids"]), 2)
            self.assertEqual(accepted["history_action"]["action"], "accept_person_batch")
            self.assertEqual(accepted["history_action"]["person_name"], "Anna")
            self.notify.assert_called_once_with("accept_person_batch_suggestions")
        self.assertEqual({self._owner(face) for face in self.pair + self.single}, {self.anna})
        self.assertEqual(
            {row[0] for row in self._sql("SELECT person_id FROM recluster_dirty_person")},
            {self.anna},
        )
        self.assertEqual(
            {
                row[0]
                for row in self._sql(
                    "SELECT provenance FROM face_assignment_metadata WHERE face_id IN (?, ?, ?)",
                    (*self.pair, *self.single),
                )
            },
            {"accepted"},
        )

        library = get_library_epoch()
        snapshot = history.face_action_history(library)
        history.replay_face_action(accepted["history_action"]["id"], snapshot["revision"], library)
        self.assertEqual(
            {
                face: self._sql("SELECT cluster_id FROM face WHERE id = ?", (face,))[0][0]
                for face in self.pair + self.single
            },
            {**{face: self.pair_cluster for face in self.pair}, self.single[0]: self.single_cluster},
        )
        self.assertEqual({self._owner(face) for face in self.pair + self.single}, {None})

    def test_a_later_part_of_one_selection_continues_its_history_entry(self):
        anna = self._entry(self._refresh(), self.anna)
        with ExitStack() as stack:
            endpoints = self._endpoints(stack)
            for invalid in (7, "", "x" * 65):
                with self.assertRaises(HTTPException) as error:
                    self._accept(endpoints, anna, self.pair, record_history=True, continue_history=invalid)
                self.assertEqual(error.exception.status_code, 400)
            first = self._accept(endpoints, anna, self.pair[:1], record_history=True)
            self.assertFalse(first["history_continued"])
            second = self._accept(
                endpoints, anna, self.pair[1:], record_history=True, continue_history=first["history_action"]["id"]
            )
        self.assertTrue(second["history_continued"])
        self.assertEqual(second["history_action"]["id"], first["history_action"]["id"])
        self.assertEqual({self._owner(face) for face in self.pair}, {self.anna})

    def test_unrelated_change_keeps_the_batch_reviewable_until_rescored(self):
        anna = self._entry(self._refresh(), self.anna)
        self._sql("UPDATE person SET name = 'Anna B.' WHERE id = ?", (self.anna,))
        stale = scoring.get_person_batch_suggestions()
        self.assertEqual((stale["pending"], stale["reviewable"]), (True, True))
        self.assertEqual(self._entry(stale, self.anna)["person_name"], "Anna B.")
        self.assertEqual(self._entry(stale, self.anna)["token"], anna["token"])
        with ExitStack() as stack:
            endpoints = self._endpoints(stack)
            # Nothing that votes changed: the reviewed selection is still valid.
            self.assertEqual(self._accept(endpoints, anna, self.pair)["accepted_count"], 2)
        self.assertEqual({self._owner(face) for face in self.pair}, {self.anna})
        fresh = self._refresh()
        self.assertEqual((fresh["pending"], fresh["reviewable"]), (False, True))

    def test_a_change_no_score_reads_republishes_without_rescoring(self):
        anna = self._entry(self._refresh(), self.anna)
        self._sql("UPDATE person SET name = 'Anna B.' WHERE id = ?", (self.anna,))
        self._sql("UPDATE image SET capture_time_source = 'unavailable' WHERE id = 1")
        with patch.object(scoring, "_score", side_effect=AssertionError):
            fresh = self._refresh()
        self.assertEqual((fresh["pending"], fresh["reviewable"]), (False, True))
        self.assertEqual(self._entry(fresh, self.anna)["token"], anna["token"])
        self._sql("UPDATE face SET bbox_x = 11 WHERE id = ?", (self.anna_faces[0],))
        with patch.object(scoring, "_score", side_effect=AssertionError), self.assertRaises(AssertionError):
            scoring.refresh_person_face_scores()

    def test_consecutive_batches_continue_on_one_snapshot(self):
        result = self._refresh()
        anna, ben = self._entry(result, self.anna), self._entry(result, self.ben)
        with ExitStack() as stack:
            endpoints = self._endpoints(stack)
            self._accept(endpoints, anna, self.pair)
            following = scoring.get_person_batch_suggestions()
            self.assertEqual((following["pending"], following["reviewable"]), (True, True))
            self.assertEqual(self._entry(following, self.anna)["face_count"], 1)
            self.assertEqual(self._accept(endpoints, ben, self.open_ben)["accepted_count"], 1)
        self.assertEqual(self._owner(self.open_ben[0]), self.ben)

    def test_continuation_stops_when_a_new_face_could_change_the_vote(self):
        _, cluster = self._group()
        near_anna = self._faces(cluster, [_vector(0, self.rng) for _ in range(9)])
        anna = self._entry(self._refresh(), self.anna)
        # Someone names a face right next to Anna's proposals as Ben.
        _, loose = self._group()
        self._faces(loose, [_vector(0, self.rng, 0.0)])
        self._sql("UPDATE cluster SET person_id = ? WHERE id = ?", (self.ben, loose))
        with ExitStack() as stack:
            endpoints = self._endpoints(stack)
            with self.assertRaises(HTTPException) as error:
                self._accept(endpoints, anna, near_anna[:1])
            self.assertEqual((error.exception.status_code, error.exception.detail), (409, scoring.OUTDATED_MESSAGE))
            # Faces named far away from the selection do not matter.
            self._sql("UPDATE cluster SET person_id = NULL WHERE id = ?", (loose,))
            _, far = self._group("Clara")
            self._faces(far, [_vector(5, self.rng)])
            self.assertEqual(self._accept(endpoints, anna, near_anna[:1])["accepted_count"], 1)

    def test_continuation_stops_when_a_voter_of_the_person_is_lost(self):
        _, cluster = self._group()
        near_anna = self._faces(cluster, [_vector(0, self.rng) for _ in range(2)])
        anna = self._entry(self._refresh(), self.anna)
        with ExitStack() as stack:
            endpoints = self._endpoints(stack)
            # A reviewer rules Anna out for one of her own faces: it no longer votes for her.
            self._sql(
                "INSERT INTO face_person_rejection(face_id, person_id) VALUES (?, ?)", (self.anna_faces[0], self.anna)
            )
            with self.assertRaises(HTTPException) as error:
                self._accept(endpoints, anna, near_anna[:1])
            self.assertEqual(error.exception.detail, scoring.OUTDATED_MESSAGE)
            self._sql("DELETE FROM face_person_rejection")
            # A changed crop changes the vector of a proposed face.
            self._sql("UPDATE face SET bbox_x = 11 WHERE id = ?", (near_anna[0],))
            with self.assertRaises(HTTPException):
                self._accept(endpoints, anna, near_anna[:1])
            self.assertEqual(self._accept(endpoints, anna, near_anna[1:])["accepted_count"], 1)

    def test_dismissals_persist_across_a_recluster(self):
        anna = self._entry(self._refresh(), self.anna)
        with ExitStack() as stack:
            endpoints = self._endpoints(stack)
            dismissed = endpoints["api_dismiss_person_batch_suggestions"](
                {"person_id": self.anna, "face_ids": self.single}
            )
            self.assertEqual(dismissed, {"status": "ok", "dismissed_count": 1})
            self.notify.assert_called_once_with("dismiss_person_batch_suggestions")
            with self.assertRaises(HTTPException) as error:
                endpoints["api_dismiss_person_batch_suggestions"]({"person_id": 999, "face_ids": self.single})
            self.assertEqual(error.exception.status_code, 404)
        before = {face: self._sql("SELECT cluster_id FROM face WHERE id = ?", (face,))[0][0] for face in self.single}
        reclustering.recluster_all_active_faces()
        after = {face: self._sql("SELECT cluster_id FROM face WHERE id = ?", (face,))[0][0] for face in self.single}
        self.assertNotEqual(before, after)
        self.assertEqual(
            self._sql("SELECT face_id, person_id FROM person_batch_dismissal"), [(self.single[0], self.anna)]
        )
        refreshed = self._refresh()
        proposed = {face for group in self._entry(refreshed, self.anna)["groups"] for face in group["face_ids"]}
        self.assertNotIn(self.single[0], proposed)
        self.assertTrue(set(self.pair) <= proposed)
        self.assertNotEqual(anna["token"], self._entry(refreshed, self.anna)["token"])

    def test_dismissals_can_be_listed_and_restored_without_touching_other_decisions(self):
        self._refresh()
        self._sql("INSERT INTO face_person_rejection(face_id, person_id) VALUES (?, ?)", (self.pair[0], self.anna))
        scoring.dismiss_person_batch(self.anna, [self.single[0], self.pair[1]])
        scoring.dismiss_person_batch(self.ben, self.open_ben)
        listing = scoring.list_person_batch_dismissals(self.anna)
        self.assertEqual((listing["person_name"], listing["total"]), ("Anna", 2))
        self.assertEqual(sorted(item["face_id"] for item in listing["items"]), sorted([self.single[0], self.pair[1]]))
        self.assertTrue(all(item["dismissed_at"] for item in listing["items"]))
        self.assertEqual(len(scoring.list_person_batch_dismissals(self.anna, limit=1, offset=1)["items"]), 1)
        with self.assertRaises(LookupError):
            scoring.list_person_batch_dismissals(999)
        with self.assertRaises(ValueError):
            scoring.restore_person_batch_dismissals(self.anna, [])
        # Only the dismissal of the asked person and faces goes; the rejection and Ben's dismissal stay.
        self.assertEqual(scoring.restore_person_batch_dismissals(self.anna, [self.single[0], self.open_ben[0]]), 1)
        self.assertEqual(
            self._sql("SELECT face_id, person_id FROM person_batch_dismissal ORDER BY face_id"),
            sorted([(self.pair[1], self.anna), (self.open_ben[0], self.ben)]),
        )
        self.assertEqual(self._sql("SELECT face_id, person_id FROM face_person_rejection"), [(self.pair[0], self.anna)])
        self.assertEqual(scoring.restore_person_batch_dismissals(self.anna, [self.single[0]]), 0)
        # The restored face is proposed again after the next pass.
        proposed = {face for group in self._entry(self._refresh(), self.anna)["groups"] for face in group["face_ids"]}
        self.assertIn(self.single[0], proposed)
        self.assertNotIn(self.pair[1], proposed)

    def test_dismissal_endpoints_list_restore_and_wake_the_worker(self):
        self._refresh()
        scoring.dismiss_person_batch(self.anna, self.single)
        with ExitStack() as stack:
            endpoints = self._endpoints(stack)
            listing = endpoints["api_person_batch_dismissals"](Response(), person_id=self.anna, limit=100, offset=0)
            self.assertEqual([item["face_id"] for item in listing["items"]], self.single)
            with self.assertRaises(HTTPException) as error:
                endpoints["api_person_batch_dismissals"](Response(), person_id=999, limit=100, offset=0)
            self.assertEqual(error.exception.status_code, 404)
            restored = endpoints["api_restore_person_batch_dismissals"](
                {"person_id": self.anna, "face_ids": self.single}
            )
            self.assertEqual(restored, {"status": "ok", "restored_count": 1})
            self.notify.assert_called_with("restore_person_batch_dismissals")
            for body, status in (({"person_id": 999, "face_ids": self.single}, 404), ({"person_id": self.anna}, 400)):
                with self.assertRaises(HTTPException) as error:
                    endpoints["api_restore_person_batch_dismissals"](body)
                self.assertEqual(error.exception.status_code, status)
        self.assertEqual(self._sql("SELECT COUNT(*) FROM person_batch_dismissal"), [(0,)])

    def _clara_with_foreign_block(self):
        """Clara: a core of 21 faces in two groups and a coherent block of 9 strangers."""
        clara, first = self._group("Clara")
        _, second = self._group()
        _, block = self._group()
        self._sql("UPDATE cluster SET person_id = ? WHERE id IN (?, ?)", (clara, second, block))
        core = self._faces(first, [_vector(3, self.rng) for _ in range(11)])
        core += self._faces(second, [_vector(3, self.rng) for _ in range(10)])
        strangers = self._faces(block, [_vector(5, self.rng) for _ in range(9)])
        self._sql(
            "INSERT INTO face_assignment_metadata(face_id, provenance) SELECT value, 'manual' FROM json_each(?)",
            (json.dumps(strangers),),
        )
        return clara, block, core, strangers

    def test_scoped_response_counts_independent_reference_captures(self):
        dora, cluster = self._group("Dora")
        faces = self._faces(cluster, [_vector(4, self.rng) for _ in range(7)])
        images = [
            row[0]
            for row in self._sql(
                "SELECT image_id FROM face WHERE id IN (SELECT value FROM json_each(?)) ORDER BY id",
                (json.dumps(faces),),
            )
        ]
        # Faces 0 and 1 are copies, 2 and 3 a burst (same folder, one second apart), 4 is rejected.
        self._sql("UPDATE image SET visual_hash = 'same' WHERE id IN (?, ?)", (images[0], images[1]))
        self._sql("UPDATE image SET captured_at_utc = '2024-05-01T12:00:00Z' WHERE id = ?", (images[2],))
        self._sql("UPDATE image SET captured_at_utc = '2024-05-01T12:00:01Z' WHERE id = ?", (images[3],))
        self._sql("INSERT INTO face_person_rejection(face_id, person_id) VALUES (?, ?)", (faces[4], dora))
        result = self._refresh()
        self.assertNotIn("references", result)
        scoped = scoring.get_person_batch_suggestions(person_id=dora)
        self.assertEqual(scoped["references"], {"person_id": dora, "captures": 4, "needed": scoring.MIN_VOTES})
        anna = scoring.get_person_batch_suggestions(person_id=self.anna)
        self.assertEqual(anna["references"]["captures"], 12)

    def test_foreign_faces_do_not_count_as_reference_captures(self):
        clara, _block, _core, _strangers = self._clara_with_foreign_block()
        self._refresh()
        scoped = scoring.get_person_batch_suggestions(person_id=clara)
        self.assertEqual(scoped["references"]["captures"], 21)

    def test_references_survive_the_score_store(self):
        self._refresh()
        snapshot = scoring._current_snapshot()
        self.assertEqual(snapshot.reference_captures[self.anna], 12)
        self.assertTrue(score_store.save_snapshot(snapshot))
        stored = score_store.load_snapshot(snapshot.epoch, snapshot.generation, snapshot.inputs)
        self.assertEqual(stored.reference_captures, snapshot.reference_captures)

    def test_coherent_foreign_block_ranks_first_and_cannot_vouch_for_itself(self):
        clara, block, core, strangers = self._clara_with_foreign_block()
        _, open_group = self._group()
        lookalike = self._faces(open_group, [_vector(5, self.rng)])[0]
        self._sql("INSERT INTO face_assignment_metadata(face_id, trusted_person_id) VALUES (?, ?)", (core[0], clara))
        self._sql("UPDATE face_assignment_metadata SET trusted_person_id = ? WHERE face_id = ?", (clara, strangers[0]))
        result = self._refresh()
        proposed = {face for item in result["items"] for group in item["groups"] for face in group["face_ids"]}
        self.assertNotIn(lookalike, proposed)

        endpoints = person_batch_endpoints()
        ranked = endpoints["api_person_outliers"](Response(), clara, limit=50, offset=0)
        self.assertEqual((ranked["foreign_group_count"], ranked["foreign_face_count"]), (1, 9))
        self.assertEqual({item["face_id"] for item in ranked["items"][:9]}, set(strangers))
        for item in ranked["items"][:9]:
            self.assertEqual(item["reason_code"], "foreign_group")
            self.assertEqual(item["reason"], "Gruppe passt nicht zu den übrigen Gesichtern")
            self.assertEqual((item["group_id"], item["group_face_count"]), (block, 9))
            self.assertGreaterEqual(item["score"], 0.8)
        self.assertTrue(all(item["reason_code"] != "foreign_group" for item in ranked["items"][9:]))

        groups = endpoints["api_person_outlier_groups"](Response(), clara)
        [group] = groups["items"]
        self.assertEqual(group["cluster_ids"], [block])
        self.assertEqual(sorted(group["face_ids"]), sorted(strangers))
        self.assertEqual(group["preview_face_ids"], group["face_ids"][: scoring.PREVIEW_LIMIT])
        self.assertGreaterEqual(group["distance_to_core"], scoring.FOREIGN_GROUP_DISTANCE)
        self.assertEqual(group["core_face_count"], 21)
        self.assertEqual((group["contains_confirmed"], group["confirmed_face_count"]), (True, 1))
        self.assertEqual((group["contains_manual"], group["manual_face_count"]), (True, 9))
        # The provenance lets a move compare against the stored assignment.
        self.assertEqual(sum(face["provenance"] == "manual" for face in group["faces"]), 9)
        self.assertIsNone(group["suggested_person_id"])
        self.assertIn(group["nearest_other_person_id"], (self.anna, self.ben))
        # Read-only, and faces that leave the person leave the summary.
        self._sql("UPDATE face SET cluster_id = ? WHERE id = ?", (open_group, strangers[1]))
        self.assertEqual(endpoints["api_person_outlier_groups"](Response(), clara)["items"][0]["face_count"], 8)
        self.assertEqual(self._owner(strangers[2]), clara)
        with self.assertRaises(HTTPException) as error:
            endpoints["api_person_outlier_groups"](Response(), 999)
        self.assertEqual(error.exception.status_code, 404)

    def test_foreign_block_close_to_another_person_is_suggested_for_them(self):
        clara, block, _, strangers = self._clara_with_foreign_block()
        self._sql(
            "UPDATE face SET embedding = ? WHERE id IN (SELECT value FROM json_each(?))",
            (_vector(1, self.rng, 0.0).tobytes(), json.dumps(strangers)),
        )
        self._refresh()
        [group] = scoring.get_person_outlier_groups(clara)["items"]
        self.assertEqual((group["suggested_person_id"], group["suggested_person_name"]), (self.ben, "Ben"))

    def test_two_appearances_of_one_person_are_not_flagged(self):
        clara, first = self._group("Clara")
        _, second = self._group()
        self._sql("UPDATE cluster SET person_id = ? WHERE id = ?", (clara, second))
        # Centres about 0.45 apart: farther than one group, closer than another person.
        other_look = np.zeros(512, dtype=np.float32)
        other_look[3], other_look[4] = 0.55, np.sqrt(1 - 0.55**2)
        self._faces(first, [_vector(3, self.rng) for _ in range(14)])
        looks = []
        for _ in range(10):
            vector = other_look + 0.02 * self.rng.standard_normal(512).astype(np.float32)
            looks.append(vector / np.linalg.norm(vector))
        self._faces(second, looks)
        self._refresh()
        ranked = scoring.get_person_outliers(clara, limit=50)
        self.assertEqual((ranked["foreign_group_count"], ranked["foreign_face_count"]), (0, 0))
        self.assertTrue(all(item["reason_code"] != "foreign_group" for item in ranked["items"]))
        self.assertEqual(scoring.get_person_outlier_groups(clara)["items"], [])

    def test_a_foreign_subset_inside_one_group_is_reported_as_a_group(self):
        clara, cluster = self._group("Clara")
        own = self._faces(cluster, [_vector(3, self.rng) for _ in range(16)])
        strangers = self._faces(cluster, [_vector(5, self.rng) for _ in range(4)])
        self._refresh()
        [group] = scoring.get_person_outlier_groups(clara)["items"]
        self.assertEqual(sorted(group["face_ids"]), strangers)
        self.assertEqual(group["group_id"], -(min(strangers) + 1))
        self.assertEqual(
            (group["cluster_ids"], group["core_face_count"], group["larger_than_core"]), ([cluster], 16, False)
        )
        ranked = scoring.get_person_outliers(clara, limit=50)
        self.assertEqual((ranked["foreign_group_count"], ranked["foreign_face_count"]), (1, 4))
        self.assertEqual({item["face_id"] for item in ranked["items"][:4]}, set(strangers))
        self.assertTrue(
            all(item["group_id"] == group["group_id"] and item["group_face_count"] == 4 for item in ranked["items"][:4])
        )
        self.assertTrue(all(item["reason_code"] != "foreign_group" for item in ranked["items"][4:]))
        # Only shown: every face still belongs to Clara in its group.
        self.assertEqual({self._owner(face) for face in own + strangers}, {clara})

    def test_unconfirmed_core_is_reported_and_confirming_the_other_group_flips_it(self):
        dora, wrong = self._group("Dora")
        _, right = self._group()
        self._sql("UPDATE cluster SET person_id = ? WHERE id = ?", (dora, right))
        wrong_faces = self._faces(wrong, [_vector(6, self.rng) for _ in range(14)])
        right_faces = self._faces(right, [_vector(7, self.rng) for _ in range(8)])
        self._sql("INSERT INTO face_person_rejection(face_id, person_id) VALUES (?, ?)", (right_faces[-1], dora))
        self._refresh()
        result = scoring.get_person_outlier_groups(dora)
        [group] = result["items"]
        self.assertEqual(sorted(group["face_ids"]), right_faces)
        self.assertFalse(group["larger_than_core"])
        core = result["core"]
        self.assertEqual((core["face_count"], core["confirmed"], core["confirmed_face_count"]), (14, False, 0))
        self.assertEqual(len(core["preview_faces"]), scoring.CORE_REFERENCE_FACES)
        self.assertTrue(set(face["face_id"] for face in core["preview_faces"]) <= set(wrong_faces))
        self.assertFalse(scoring.get_person_outliers(dora)["core_confirmed"])
        # A face the person was ruled out for is never offered as a reference.
        can_confirm = {face["face_id"]: face["can_confirm"] for face in group["faces"]}
        self.assertEqual([face for face, allowed in can_confirm.items() if not allowed], [right_faces[-1]])

        # „Das ist Dora“ confirms faces of the right group through the existing endpoint.
        picked = [face["face_id"] for face in group["faces"] if face["can_confirm"]][:3]
        expected = {face: (right, "active", "Dora") for face in picked}
        storage.set_trusted_assignment_examples(picked, dora, expected_faces=expected, record_history=False)
        self._refresh()
        flipped = scoring.get_person_outlier_groups(dora)
        [group] = flipped["items"]
        self.assertEqual(sorted(group["face_ids"]), wrong_faces)
        self.assertTrue(group["larger_than_core"])
        self.assertEqual((flipped["core"]["face_count"], flipped["core"]["confirmed"]), (8, True))
        self.assertEqual(flipped["core"]["confirmed_face_count"], 3)
        self.assertTrue(scoring.get_person_outliers(dora)["core_confirmed"])
        self.assertEqual({self._owner(face) for face in wrong_faces + right_faces}, {dora})

    def test_outliers_rank_an_injected_foreign_face_first(self):
        _, anna_more = self._group()
        self._sql("UPDATE cluster SET person_id = ? WHERE id = ?", (self.anna, anna_more))
        intruder = self._faces(anna_more, [_vector(1, self.rng)])[0]
        self._sql("INSERT INTO face_assignment_metadata(face_id, provenance) VALUES (?, 'manual')", (intruder,))
        self._refresh()
        endpoint = person_batch_endpoints()["api_person_outliers"]
        ranked = endpoint(Response(), self.anna, limit=5, offset=0)
        first = ranked["items"][0]
        self.assertEqual(first["face_id"], intruder)
        self.assertEqual(first["suggested_person_id"], self.ben)
        self.assertEqual(first["reason"], "Ähnelt eher Ben")
        self.assertTrue(first["is_manual"])
        self.assertFalse(first["is_confirmed"])
        self.assertEqual(ranked["total"], 13)
        scores = [item["score"] for item in ranked["items"]]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertTrue(all(item["suggested_person_id"] is None for item in ranked["items"][1:]))
        # Read-only: nothing moved.
        self.assertEqual(self._owner(intruder), self.anna)
        with self.assertRaises(HTTPException) as error:
            endpoint(Response(), 999, limit=5, offset=0)
        self.assertEqual(error.exception.status_code, 404)

    def test_background_pass_pauses_for_foreground_reads_and_stops_for_writes(self):
        calls = []

        def busy_every_third_check():
            calls.append(len(calls) % 3 != 2)
            return calls[-1]

        with patch.object(background_pass, "CHECK_SECONDS", 0), patch.object(background_pass, "sleep") as sleep:
            with patch.object(scoring, "_QUERY_CHUNK", 1):
                self.assertFalse(
                    scoring.refresh_person_face_scores(
                        Mock(side_effect=[True, False]),
                        may_continue=lambda: False,
                    )
                )
                self.assertIsNone(scoring._current_snapshot())
                # Nothing is published yet: the first pass does not wait for reads.
                self.assertTrue(scoring.refresh_person_face_scores(lambda: False, may_continue=lambda: True))
                sleep.assert_not_called()
                self._sql("UPDATE person SET name = 'Ben B.' WHERE id = ?", (self.ben,))
                self.assertTrue(scoring.refresh_person_face_scores(busy_every_third_check, may_continue=lambda: True))
        self.assertIn(False, calls)
        sleep.assert_called()
        self.assertEqual(self._entry(scoring.get_person_batch_suggestions(), self.anna)["face_count"], 3)
        # The same generation is not scored twice.
        self.assertFalse(scoring.refresh_person_face_scores())

    def test_a_pass_overtaken_by_changes_is_published_and_stays_reviewable(self):
        compute = scoring._compute

        def write_meanwhile(*args):
            result = compute(*args)
            self._faces(self.single_cluster, [_vector(0, self.rng)])
            return result

        with patch.object(scoring, "_compute", side_effect=write_meanwhile):
            self.assertTrue(scoring.refresh_person_face_scores())
        older = scoring._current_snapshot()
        result = scoring.get_person_batch_suggestions()
        self.assertEqual((result["pending"], result["reviewable"]), (True, True))
        self.assertEqual(self._entry(result, self.anna)["face_count"], 3)
        self.assertTrue(scoring.refresh_person_face_scores())
        newer = scoring._current_snapshot()
        self.assertGreater(newer.generation, older.generation)
        self.assertFalse(scoring.get_person_batch_suggestions()["pending"])
        # An older result never replaces a newer one.
        self.assertFalse(scoring._publish(older, background_pass.YieldingPass(None), older.epoch))
        self.assertIs(scoring._current_snapshot(), newer)

    def _restart(self):
        """Forget what a new process would not know: the published scores and the epoch."""
        scoring.reset_person_face_scores()
        invalidate_library_epoch()

    def test_a_restart_reuses_the_stored_scores_without_rescoring(self):
        before = self._refresh()
        stored = scoring._current_snapshot()
        self.assertTrue(score_store.store_path().is_file())
        self._restart()
        with patch.object(scoring, "_compute", side_effect=AssertionError):
            after = self._refresh()
        loaded = scoring._current_snapshot()
        self.assertEqual((after["pending"], after["reviewable"]), (False, True))
        self.assertEqual(loaded.epoch, get_library_epoch())
        self.assertEqual(loaded.generation, stored.generation)
        for name in ("proposals", "digests", "outliers", "foreign_groups", "named", "stats", "inputs"):
            self.assertEqual(getattr(loaded, name), getattr(stored, name), name)
        # Tokens carry the new epoch; the listing is otherwise the same.
        anna = self._entry(after, self.anna)
        self.assertNotEqual(anna["token"], self._entry(before, self.anna)["token"])
        self.assertTrue(anna["token"].startswith(get_library_epoch() + "."))
        self.assertEqual(anna["groups"], self._entry(before, self.anna)["groups"])
        with ExitStack() as stack:
            endpoints = self._endpoints(stack)
            self.assertEqual(self._accept(endpoints, anna, self.pair)["accepted_count"], 2)
        self.assertEqual({self._owner(face) for face in self.pair}, {self.anna})

    def test_stored_scores_are_not_reused_after_relevant_changes(self):
        self._refresh()
        changes = [
            lambda: self._sql("UPDATE face SET bbox_x = 11 WHERE id = ?", (self.anna_faces[0],)),
            lambda: self._sql("INSERT INTO app_settings(key, value) VALUES ('cluster_cohesion_threshold', '0.31')"),
            lambda: self._sql(
                "INSERT INTO person_batch_dismissal(face_id, person_id) VALUES (?, ?)", (self.single[0], self.anna)
            ),
        ]
        for change in changes:
            change()
            self._restart()
            with patch.object(scoring, "_compute", wraps=scoring._compute) as compute:
                self._refresh()
            compute.assert_called_once()
        # Another app version or scoring parameter makes the stored scores unusable as well.
        for patched in (
            patch.object(score_store, "APP_VERSION", "0.0.0-other"),
            patch.object(scoring, "MIN_VOTES", scoring.MIN_VOTES - 1),
        ):
            self._restart()
            with patched, patch.object(scoring, "_compute", wraps=scoring._compute) as compute:
                self._refresh()
            compute.assert_called_once()

    def test_stored_scores_still_respect_decisions_made_after_loading(self):
        self._refresh()
        self._restart()
        with patch.object(scoring, "_compute", side_effect=AssertionError):
            anna = self._entry(self._refresh(), self.anna)
        # Decisions after loading apply at once: the stored scores never outrank the library.
        [(anna_cluster,)] = self._sql("SELECT cluster_id FROM face WHERE id = ?", (self.anna_faces[0],))
        self._sql("UPDATE face SET cluster_id = ? WHERE id = ?", (anna_cluster, self.single[0]))
        self._sql("INSERT INTO person_batch_dismissal(face_id, person_id) VALUES (?, ?)", (self.open_ben[0], self.ben))
        listing = scoring.get_person_batch_suggestions()
        proposed = [face for group in self._entry(listing, self.anna)["groups"] for face in group["face_ids"]]
        self.assertEqual(sorted(proposed), sorted(self.pair))
        self.assertIsNone(self._entry(listing, self.ben))
        with ExitStack() as stack:
            endpoints = self._endpoints(stack)
            with self.assertRaises(HTTPException) as error:
                self._accept(endpoints, anna, self.single)
            self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(self._sql("SELECT COUNT(*) FROM face_person_rejection"), [(0,)])

    def test_discarded_stored_scores_are_computed_again(self):
        self._refresh()
        self.assertTrue(score_store.store_path().is_file())
        score_store.discard_snapshot()
        self.assertFalse(score_store.store_path().exists())
        self._restart()
        with patch.object(scoring, "_compute", wraps=scoring._compute) as compute:
            self._refresh()
        compute.assert_called_once()

    def test_proposals_are_published_before_the_outliers_are_ranked(self):
        rank = scoring._rank_outliers
        seen = {}

        def check_meanwhile(*args):
            snapshot = scoring._current_snapshot()
            seen["outliers"] = snapshot.outliers
            seen["anna"] = self._entry(scoring.get_person_batch_suggestions(), self.anna)["face_count"]
            seen["ranked"] = scoring.get_person_outliers(self.anna)
            seen["groups"] = scoring.get_person_outlier_groups(self.anna)
            seen["stored"] = score_store.store_path().exists()
            return rank(*args)

        told = Mock()
        with patch.object(scoring, "_rank_outliers", side_effect=check_meanwhile):
            self.assertTrue(scoring.refresh_person_face_scores(on_proposals=told))
        told.assert_called_once_with()
        self.assertIsNone(seen["outliers"])
        self.assertEqual(seen["anna"], 3)
        self.assertEqual(
            (seen["ranked"]["outliers_pending"], seen["ranked"]["items"], seen["ranked"]["total"]), (True, [], 0)
        )
        self.assertTrue(seen["groups"]["outliers_pending"])
        self.assertFalse(seen["stored"])
        completed = scoring._current_snapshot()
        self.assertIsNotNone(completed.outliers)
        self.assertIsNone(completed.outlier_job)
        self.assertEqual(completed.generation, scoring.get_person_batch_suggestions()["generation"])
        self.assertFalse(scoring.get_person_outliers(self.anna)["outliers_pending"])
        self.assertEqual(scoring.get_person_outliers(self.anna)["total"], 12)
        self.assertTrue(score_store.store_path().is_file())

    def test_stopped_outlier_ranking_stays_pending_and_the_next_call_completes_it(self):
        with patch.object(scoring, "_rank_outliers", return_value=None):
            self.assertTrue(scoring.refresh_person_face_scores())
        pending = scoring._current_snapshot()
        self.assertIsNone(pending.outliers)
        self.assertTrue(scoring.get_person_outliers(self.anna)["outliers_pending"])
        self.assertFalse(score_store.store_path().exists())  # Never a partial snapshot on disk.
        # The same generation: only the outliers are ranked, nothing is scored again.
        with patch.object(scoring, "_score", side_effect=AssertionError):
            self.assertTrue(scoring.refresh_person_face_scores())
        completed = scoring._current_snapshot()
        self.assertEqual(completed.generation, pending.generation)
        self.assertIs(completed.proposals, pending.proposals)
        self.assertEqual(scoring.get_person_outliers(self.anna)["total"], 12)
        self.assertTrue(score_store.store_path().is_file())
        self.assertFalse(scoring.refresh_person_face_scores())
        # A restart loads the complete snapshot.
        stored = completed
        self._restart()
        with patch.object(scoring, "_compute", side_effect=AssertionError):
            self._refresh()
        self.assertEqual(scoring._current_snapshot().outliers, stored.outliers)

    def test_completing_outliers_never_replaces_a_newer_result_or_library(self):
        rank = scoring._rank_outliers

        def newer_meanwhile(*args):
            current = scoring._current_snapshot()
            scoring._snapshot = scoring.replace(
                current, generation=current.generation + 1, outliers={}, outlier_job=None
            )
            return rank(*args)

        with patch.object(scoring, "_rank_outliers", side_effect=newer_meanwhile):
            self.assertTrue(scoring.refresh_person_face_scores())
        self.assertEqual(scoring._current_snapshot().outliers, {})
        self.assertFalse(score_store.store_path().exists())

        scoring.reset_person_face_scores()

        def replace_library(*args):
            invalidate_library_epoch()
            return rank(*args)

        with patch.object(scoring, "_rank_outliers", side_effect=replace_library):
            scoring.refresh_person_face_scores()
        self.assertIsNone(scoring._current_snapshot())
        self.assertFalse(score_store.store_path().exists())

    def test_a_replaced_library_discards_the_pass(self):
        def replace_library(*args):
            invalidate_library_epoch()
            return compute(*args)

        compute = scoring._compute
        with patch.object(scoring, "_compute", side_effect=replace_library):
            self.assertFalse(scoring.refresh_person_face_scores())
        self.assertIsNone(scoring._current_snapshot())
        result = scoring.get_person_batch_suggestions()
        self.assertEqual((result["pending"], result["reviewable"]), (True, False))


if __name__ == "__main__":
    unittest.main()
