"""Time budgets for per-person batch suggestions on a seeded library of a few thousand faces."""

import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import numpy as np

from backend.db import schema
from backend.services import face_action_history as history
from backend.services import person_face_scoring as scoring
from backend.services.person_suggestions import get_person_suggestion_epoch
from backend.services.photo_work import PhotoWork

PROPOSED_FACES = 3000
# Measured locally at about 0.2 s (accept) and 0.1 s (undo); leave room for slow CI hosts.
ACCEPT_BUDGET_SECONDS = 2.0
UNDO_BUDGET_SECONDS = 2.0


def _vectors(axis, count, rng, noise=0.02):
    vectors = np.zeros((count, 512), dtype=np.float32)
    vectors[:, axis] = 1.0
    vectors += noise * rng.standard_normal((count, 512)).astype(np.float32)
    return vectors / np.linalg.norm(vectors, axis=1, keepdims=True)


class PersonBatchScaleTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        database = patch.object(schema, "DB_PATH", str(Path(directory.name) / "database.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        schema.init_db()
        scoring.reset_person_face_scores()
        self.addCleanup(scoring.reset_person_face_scores)
        rng = np.random.default_rng(11)
        with closing(schema.get_conn()) as conn, conn:
            self.anna = self._person(conn, "Anna", _vectors(0, 40, rng))
            self._person(conn, "Ben", _vectors(1, 40, rng))
            for start in range(0, PROPOSED_FACES, 10):
                cluster = conn.execute("INSERT INTO cluster(person_id) VALUES (NULL)").lastrowid
                self._faces(conn, cluster, _vectors(0, 10, rng))

    def _person(self, conn, name, vectors):
        person = conn.execute("INSERT INTO person(name) VALUES (?)", (name,)).lastrowid
        cluster = conn.execute("INSERT INTO cluster(person_id) VALUES (?)", (person,)).lastrowid
        self._faces(conn, cluster, vectors)
        return person

    def _faces(self, conn, cluster, vectors):
        for vector in vectors:
            image = conn.execute(
                "INSERT INTO image(path, directory, filename) VALUES (?, '/pictures', 'x.jpg')",
                (f"/pictures/{conn.execute('SELECT COUNT(*) FROM image').fetchone()[0]}.jpg",),
            ).lastrowid
            conn.execute(
                "INSERT INTO face(image_id, cluster_id, embedding, bbox_x, bbox_y, bbox_w, bbox_h)"
                " VALUES (?, ?, ?, 10, 10, 50, 50)", (image, cluster, vector.tobytes()),
            )

    def _anna_entry(self):
        listing = scoring.get_person_batch_suggestions(person_id=self.anna, group_limit=200)
        return listing["items"][0]

    def test_accepting_and_undoing_thousands_of_faces_stays_fast(self):
        self.assertTrue(scoring.refresh_person_face_scores())
        entry = self._anna_entry()
        self.assertEqual(entry["face_count"], PROPOSED_FACES)
        face_ids = [item.face_id for item in scoring._current_snapshot().proposals[self.anna]]
        started = time.perf_counter()
        accepted, _, action = scoring.accept_person_batch(self.anna, entry["token"], face_ids, record_history=True)
        accept_seconds = time.perf_counter() - started
        self.assertEqual(accepted, PROPOSED_FACES)
        self.assertLess(accept_seconds, ACCEPT_BUDGET_SECONDS)

        library = get_person_suggestion_epoch()
        revision = history.face_action_history(library)["revision"]
        started = time.perf_counter()
        history.replay_face_action(action["id"], revision, library)
        self.assertLess(time.perf_counter() - started, UNDO_BUDGET_SECONDS)
        # The undone faces show up again at once, on the older but still valid snapshot.
        listing = scoring.get_person_batch_suggestions(person_id=self.anna)
        self.assertEqual((listing["pending"], listing["reviewable"]), (True, True))
        self.assertEqual(listing["items"][0]["face_count"], PROPOSED_FACES)

    def test_scores_publish_while_the_interface_keeps_reading(self):
        work = PhotoWork(boost_workers=1, memory_headroom=lambda: 2048)
        stop = threading.Event()

        def interface():
            # Like an open review page: requests back to back, never a quiet second.
            while not stop.is_set():
                work.begin_request(foreground=True, mutation=False)
                time.sleep(0.03)
                work.end_request(foreground=True, mutation=False)
                time.sleep(0.01)

        reader = threading.Thread(target=interface, daemon=True)
        reader.start()
        self.addCleanup(reader.join)
        self.addCleanup(stop.set)
        time.sleep(0.1)
        self.assertFalse(work.may_start())
        deadline = time.monotonic() + 5
        while not work.may_start_background("person-suggestions", 0.3):
            self.assertLess(time.monotonic(), deadline, "patient work was never admitted")
            time.sleep(0.02)
        started = time.monotonic()
        with patch.object(scoring, "_QUERY_CHUNK", 64):
            self.assertTrue(scoring.refresh_person_face_scores(
                work.may_start, may_continue=lambda: True, may_progress=work.writes_idle,
            ))
        self.assertLess(time.monotonic() - started, 30)
        self.assertFalse(scoring.get_person_batch_suggestions()["pending"])


if __name__ == "__main__":
    unittest.main()
