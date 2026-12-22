from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from fastapi import HTTPException
from pydantic import ValidationError

from backend import app
from backend.tests.router_endpoints import api_assignment_review
from backend.db import schema
from backend.services import assignment_review as review
from backend.services.assignment_review_metadata import dismiss_evidence
from backend.services.face_action_history import FaceActionConflict, face_action_history, replay_face_action
from backend.services.library_epoch import get_library_epoch
from backend.services.reclustering import recluster_all_active_faces


class WeakPairReviewTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        db = patch.object(schema, "DB_PATH", str(Path(folder.name) / "library.sqlite"))
        db.start()
        self.addCleanup(db.stop)
        for name in ("reset_import_resources", "notify_clusters_changed"):
            replacement = patch.object(app, name)
            replacement.start()
            self.addCleanup(replacement.stop)
        schema.init_db(scan_sources=False)
        self.conn = schema.get_conn()
        self.addCleanup(self.conn.close)
        self.epoch = get_library_epoch()

    def face(self, cluster_id, number, similarity, *, visual=None):
        filename = f"image-{number}.jpg"
        image_id = self.conn.execute(
            """
            INSERT INTO image(path, directory, filename, visual_hash) VALUES (?, '.', ?, ?)
        """,
            (filename, filename, visual),
        ).lastrowid
        vector = np.zeros(512, dtype=np.float32)
        vector[0] = similarity
        vector[1] = np.sqrt(1 - similarity**2)
        return self.conn.execute(
            """
            INSERT INTO face(cluster_id, image_id, embedding, bbox_x, bbox_y, bbox_w, bbox_h)
            VALUES (?, ?, ?, 0, 0, 40, 40)
        """,
            (cluster_id, image_id, vector.tobytes()),
        ).lastrowid

    def pair(self, number, similarity=0.58, *, duplicate=False):
        cluster_id = self.conn.execute("INSERT INTO cluster DEFAULT VALUES").lastrowid
        visual = f"copy-{number}" if duplicate else None
        ids = [
            self.face(cluster_id, number, 1, visual=visual),
            self.face(cluster_id, number + 1, similarity, visual=visual),
        ]
        self.conn.commit()
        return cluster_id, ids

    def state(self, face_ids):
        with closing(schema.get_conn()) as conn:
            return [
                conn.execute("SELECT cluster_id FROM face WHERE id = ?", (face_id,)).fetchone()[0]
                for face_id in face_ids
            ]

    def split(self, case_id, ids):
        return app.api_split_weak_pair(
            app._WeakPairSplit(
                library_id=self.epoch,
                case_id=case_id,
                face_ids=ids,
            )
        )

    def replay(self, action_id, *, redo=False):
        version = face_action_history(self.epoch)["revision"]
        return replay_face_action(action_id, version, self.epoch, redo=redo)

    def test_only_requested_weak_independent_pairs_are_listed_and_dismissal_persists(self):
        cluster_id, ids = self.pair(1)
        self.conn.execute("UPDATE cluster SET label = 'Cluster 1' WHERE id = ?", (cluster_id,))
        self.conn.commit()
        self.pair(3, 0.9)
        self.pair(5, 0.4)
        self.pair(7, duplicate=True)
        second_cluster, second_ids = self.pair(9)
        self.assertEqual(api_assignment_review()["items"], [])
        result = api_assignment_review(include_weak_pairs=True)
        self.assertNotIn("background_status", result)
        self.assertEqual([[face["face_id"] for face in item["faces"]] for item in result["items"]], [ids, second_ids])
        self.assertIsNone(result["items"][0]["person_id"])
        with patch.object(review, "_WEAK_PAIR_SCAN", 1):
            first_page = review.list_weak_pair_review()
            self.assertEqual(first_page["next_scan_after"], cluster_id)
            last_page = review.list_weak_pair_review(scan_after=second_cluster)
            self.assertTrue(last_page["complete"])
        self.assertTrue(dismiss_evidence(result["items"][0]["id"]))
        regrouped = self.conn.execute("INSERT INTO cluster DEFAULT VALUES").lastrowid
        self.conn.execute("UPDATE face SET cluster_id = ? WHERE cluster_id = ?", (regrouped, cluster_id))
        self.conn.commit()
        [remaining] = review.list_weak_pair_review()["items"]
        self.assertEqual([face["face_id"] for face in remaining["faces"]], second_ids)

    def test_existing_unnamed_copy_conflict_is_read_only_and_deduplicated(self):
        group, ids = self.pair(1, duplicate=True)
        self.conn.execute("UPDATE face SET bbox_x = 100 WHERE id = ?", (ids[1],))
        self.face(group, 3, 1)
        self.conn.commit()
        self.assertEqual(api_assignment_review()["items"], [])
        [hint] = api_assignment_review(include_weak_pairs=True)["items"]
        self.assertEqual(hint["kind"], "unnamed_copy_conflict")
        self.assertEqual(hint["reason_code"], "distinct_faces_unnamed_exact_copies")
        self.assertEqual([face["face_id"] for face in hint["faces"]], ids)
        with self.assertRaises(HTTPException) as forbidden:
            self.split(hint["id"], ids)
        self.assertEqual(forbidden.exception.status_code, 409)
        self.assertEqual(self.state(ids), [group, group])

    def test_split_and_replay_change_only_the_pair_and_persist_through_reclustering(self):
        original, ids = self.pair(1)
        [hint] = review.list_weak_pair_review()["items"]
        with self.assertRaises(ValidationError):
            self.split(hint["id"], ids[:1])
        result = self.split(hint["id"], ids)
        action = result["history_action"]
        groups = self.state(ids)
        self.assertEqual(result["updated_count"], 2)
        self.assertEqual(action["action"], "split_weak_pair")
        self.assertNotEqual(*groups)
        self.replay(action["id"])
        self.assertEqual(self.state(ids), [original, original])
        self.replay(action["id"], redo=True)
        self.assertEqual(self.state(ids), groups)
        self.assertEqual(recluster_all_active_faces(), 2)
        self.assertNotEqual(*self.state(ids))
        self.replay(action["id"])
        self.assertEqual(self.state(ids), [original, original])

    def test_affirming_exact_pair_is_distinct_from_dismissal_and_can_be_replayed(self):
        group, ids = self.pair(1)
        [hint] = review.list_weak_pair_review()["items"]
        saved = app.api_resolve_assignment_review(
            app._AssignmentReviewResolve(
                library_id=self.epoch,
                case_id=hint["id"],
                kind="weak_pair",
                action="confirm_group",
                face_ids=ids,
            )
        )
        self.assertEqual(saved["history_action"]["action"], "confirm_weak_pair")
        self.assertEqual(self.state(ids), [group, group])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM assignment_review_dismissal").fetchone()[0], 0)
        self.assertEqual(review.list_weak_pair_review()["items"], [])
        self.assertEqual(recluster_all_active_faces(), 2)
        self.assertEqual(review.list_weak_pair_review()["items"], [])
        action_id = saved["history_action"]["id"]
        self.replay(action_id)
        [after_undo] = review.list_weak_pair_review()["items"]
        self.assertEqual(after_undo["id"], hint["id"])
        self.replay(action_id, redo=True)
        self.assertEqual(review.list_weak_pair_review()["items"], [])

    def test_stale_hint_and_new_group_member_are_protected(self):
        cluster_id, ids = self.pair(1)
        [hint] = review.list_weak_pair_review()["items"]
        self.conn.execute("UPDATE face SET bbox_x = 2 WHERE id = ?", (ids[0],))
        self.conn.commit()
        with self.assertRaises(HTTPException) as reframed:
            self.split(hint["id"], ids)
        self.assertEqual(reframed.exception.status_code, 409)
        [hint] = review.list_weak_pair_review()["items"]
        third = self.face(cluster_id, 3, 0)
        self.conn.commit()
        with self.assertRaises(HTTPException) as stale:
            self.split(hint["id"], ids)
        self.assertEqual(stale.exception.status_code, 409)
        self.assertEqual(self.state([*ids, third]), [cluster_id] * 3)
        self.conn.execute("DELETE FROM face WHERE id = ?", (third,))
        self.conn.commit()
        action = self.split(hint["id"], ids)["history_action"]
        first_group, second_group = self.state(ids)
        outsider = self.face(first_group, 4, 0)
        self.conn.commit()
        with self.assertRaises(FaceActionConflict):
            self.replay(action["id"])
        self.assertEqual(self.state([*ids, outsider]), [first_group, second_group, first_group])

    def test_missing_embeddings_report_incomplete_comparison(self):
        _, ids = self.pair(1)
        self.conn.execute("UPDATE face SET embedding = NULL WHERE id = ?", (ids[1],))
        self.conn.commit()
        result = review.list_weak_pair_review()
        self.assertEqual(result["items"], [])
        self.assertFalse(result["complete"])
        self.assertTrue(result["comparison_limited"])
