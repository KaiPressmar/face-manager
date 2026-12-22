import hashlib
import tempfile
import threading
import time
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

from backend.db import schema
from backend.services import assignment_review, embedding_refresh, reclustering, storage
from backend.services.embedding_refresh import EMBEDDING_REFRESH_ACTIVITY, EmbeddingRefresh, match_faces

OLD_SPACE = "det-old+rec-old+v1"
NEW_SPACE = "det-new+rec-new+test"
COLORS = ((255, 0, 0), (0, 255, 0), (0, 0, 255))
DECISION_TABLES = (
    "person",
    "cluster",
    "face_person_rejection",
    "face_pair_separation",
    "face_pair_confirmation",
    "face_assignment_metadata",
    "assignment_review_dismissal",
    "cluster_person_suggestion",
)


def vector(index: int) -> np.ndarray:
    value = np.random.default_rng(index).standard_normal(512).astype(np.float32)
    return value / np.linalg.norm(value)


class ColorFaceModel:
    """Find pure-color squares; small ones only when they fill enough of the input."""

    embedding_space = NEW_SPACE

    def __init__(self):
        self.calls = 0

    def detect_and_embed(self, pixels):
        self.calls += 1
        faces = []
        minimum = 0.08 * max(pixels.shape[:2])
        for index, color in enumerate(COLORS):
            ys, xs = np.nonzero(np.all(pixels == color, axis=2))
            if not len(xs):
                continue
            width, height = int(xs.max() + 1 - xs.min()), int(ys.max() + 1 - ys.min())
            if min(width, height) >= minimum:
                faces.append({"bbox": (int(xs.min()), int(ys.min()), width, height), "embedding": vector(index)})
        return faces


class Activities:
    def __init__(self):
        self.updates = []
        self.discarded = []

    def update(self, activity):
        self.updates.append(activity)

    def discard(self, kind, activity_id=None):
        self.discarded.append((kind, activity_id))


class EmbeddingRefreshTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        database = patch.object(schema, "DB_PATH", str(self.root / "library.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        schema.init_db(scan_sources=False)
        self.model = ColorFaceModel()
        self.activities = Activities()
        self.batches = []
        self.importing = False

    @contextmanager
    def _slot(self):
        yield not self.importing

    def _worker(self, **options):
        worker = EmbeddingRefresh(
            get_model=lambda: self.model,
            generation=lambda expected=None: 1,
            write_lock=threading.RLock(),
            work_slot=self._slot,
            activities=self.activities,
            on_batch=self.batches.append,
            **options,
        )
        self.addCleanup(worker.stop)
        return worker

    def _photo(self, name="photo.png"):
        pixels = np.full((300, 400, 3), 255, dtype=np.uint8)
        pixels[40:120, 40:120] = COLORS[0]
        pixels[200:220, 300:320] = COLORS[1]
        pixels[150:210, 150:210] = COLORS[2]
        path = self.root / name
        Image.fromarray(pixels).save(path)
        return path, hashlib.sha256(path.read_bytes()).hexdigest()

    def _seed(self, path, digest, *, image_id=1):
        old = lambda index: vector(100 + index).tobytes()
        with closing(schema.get_conn()) as conn, conn:
            conn.execute(
                """INSERT INTO image(id, path, directory, filename, content_hash, processed_at,
                                     raw_width, raw_height, exif_orientation)
                   VALUES (?, ?, ?, ?, ?, 'done', 400, 300, 1)""",
                (image_id, str(path), str(self.root), path.name, digest),
            )
            conn.execute(
                "INSERT INTO image_location(image_id, path, directory, filename) VALUES (?, ?, ?, ?)",
                (image_id, str(path), str(self.root), path.name),
            )
            conn.execute("INSERT INTO person(id, name) VALUES (1, 'Anna')")
            conn.execute("INSERT INTO cluster(id, label, person_id) VALUES (1, 'Anna', 1), (2, NULL, NULL)")
            faces = (
                # id, box, cluster, embedding, space, manual
                (11, (42, 38, 78, 82), 1, old(1), OLD_SPACE, 0),
                (12, (300, 200, 20, 20), 2, old(2), OLD_SPACE, 0),
                (13, (200, 50, 60, 60), 2, old(3), OLD_SPACE, 0),
                (14, (150, 150, 60, 60), 1, None, None, 1),
                (15, (10, 250, 30, 30), 2, old(5), NEW_SPACE, 0),
            )
            conn.executemany(
                """INSERT INTO face(id, image_id, bbox_x, bbox_y, bbox_w, bbox_h, cluster_id, embedding,
                                    embedding_space, is_manual, comparison_quality)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'kept')""",
                [
                    (face_id, image_id, *box, cluster, blob, space, manual)
                    for face_id, box, cluster, blob, space, manual in faces
                ],
            )
            conn.execute("INSERT INTO face_person_rejection(face_id, person_id) VALUES (13, 1)")
            conn.execute("INSERT INTO face_pair_separation(first_face_id, second_face_id) VALUES (11, 12)")
            conn.execute(
                "INSERT INTO face_pair_confirmation(fingerprint, first_face_id, second_face_id) VALUES ('pair', 11, 15)",
            )
            conn.execute(
                "INSERT INTO face_assignment_metadata(face_id, provenance, trusted_person_id) VALUES (11, 'manual', 1)"
            )
            conn.execute("INSERT INTO assignment_review_dismissal(fingerprint) VALUES ('dismissed')")
            conn.execute(
                """INSERT INTO cluster_person_suggestion(cluster_id, person_id, confidence, best_distance,
                       runner_up_margin, support_count, face_count, support_ratio, status)
                   VALUES (2, 1, .9, .1, .2, 3, 3, 1, 'dismissed')""",
            )

    def _decisions(self):
        with closing(schema.get_conn()) as conn:
            tables = {table: sorted(map(tuple, conn.execute(f"SELECT * FROM {table}"))) for table in DECISION_TABLES}
            tables["face"] = sorted(
                map(
                    tuple,
                    conn.execute(
                        "SELECT id, image_id, bbox_x, bbox_y, bbox_w, bbox_h, cluster_id, review_status, is_manual FROM face",
                    ),
                )
            )
        return tables

    def _faces(self):
        with closing(schema.get_conn()) as conn:
            return {
                row[0]: tuple(row)[1:]
                for row in conn.execute(
                    "SELECT id, embedding, embedding_space, comparison_quality FROM face ORDER BY id",
                )
            }

    def _pending(self):
        with closing(schema.get_conn()) as conn:
            return embedding_refresh.count_pending_faces(conn, NEW_SPACE)

    def _wait_until(self, condition, timeout=10.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if condition():
                return True
            time.sleep(0.02)
        return condition()

    def test_foreign_vectors_are_replaced_without_touching_decisions(self):
        self._seed(*self._photo())
        before_decisions, before = self._decisions(), self._faces()

        worker = self._worker()
        worker.start()
        self.assertTrue(self._wait_until(lambda: self._pending() == 0))
        self.assertTrue(self._wait_until(lambda: any(a.status == "completed" for a in self.activities.updates)))
        worker.stop()

        after = self._faces()
        self.assertEqual(after[11][:2], (vector(0).tobytes(), NEW_SPACE))
        # The small face is found again in its own surroundings.
        self.assertEqual(after[12][:2], (vector(1).tobytes(), NEW_SPACE))
        # Not found by the active model: kept, but without a comparable vector.
        self.assertEqual(after[13], (None, None, "kept"))
        self.assertEqual(after[14], before[14])
        self.assertEqual(after[15], before[15])
        self.assertIsNone(after[11][2])
        self.assertEqual(self._decisions(), before_decisions)
        self.assertEqual(self.batches, [[1]])
        final = self.activities.updates[-1]
        self.assertEqual(
            (final.kind, final.status, final.processed, final.total), (EMBEDDING_REFRESH_ACTIVITY, "completed", 3, 3)
        )

    def test_unavailable_photo_waits_without_spinning_and_resumes_on_wake(self):
        path, digest = self._photo()
        self._seed(path, digest)
        hidden = path.with_suffix(".hidden")
        path.rename(hidden)
        unavailable = []
        queries = []
        original = embedding_refresh.pending_image_ids

        def counted(*args):
            queries.append(args)
            return original(*args)

        with patch.object(embedding_refresh, "pending_image_ids", counted):
            worker = self._worker(on_unavailable=unavailable.append, retry_seconds=3600)
            worker.start()
            self.assertTrue(self._wait_until(lambda: unavailable))
            time.sleep(0.5)
            self.assertLessEqual(len(queries), 3)
            self.assertEqual(self._pending(), 3)
            self.assertEqual(self.model.calls, 0)
            self.assertEqual(self.activities.updates[-1].unavailable, 1)

            hidden.rename(path)
            worker.wake()
            self.assertTrue(self._wait_until(lambda: self._pending() == 0))

    def test_changed_file_is_not_used(self):
        path, digest = self._photo()
        self._seed(path, "0" * 64)
        worker = self._worker(retry_seconds=3600)
        worker.start()
        time.sleep(0.5)
        self.assertEqual(self.model.calls, 0)
        self.assertEqual(self._pending(), 3)

    def test_refresh_pauses_while_imports_run(self):
        self._seed(*self._photo())
        self.importing = True
        worker = self._worker()
        worker.start()
        time.sleep(0.4)
        self.assertEqual((self.model.calls, self._pending()), (0, 3))
        self.importing = False
        self.assertTrue(self._wait_until(lambda: self._pending() == 0))

    def test_model_is_not_loaded_without_foreign_faces(self):
        loads = []
        worker = EmbeddingRefresh(
            get_model=lambda: loads.append(1),
            generation=lambda expected=None: 1,
            write_lock=threading.RLock(),
        )
        self.addCleanup(worker.stop)
        with patch("backend.models.face_model.get_active_embedding_space", return_value=NEW_SPACE):
            worker.start()
            time.sleep(0.3)
        self.assertEqual(loads, [])
        self.assertTrue(worker.running)

    def test_vectors_without_a_space_do_not_load_the_model(self):
        path, digest = self._photo()
        self._seed(path, digest)
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("UPDATE face SET embedding_space = NULL WHERE embedding IS NOT NULL")
        loads = []
        worker = EmbeddingRefresh(
            get_model=lambda: loads.append(1),
            generation=lambda expected=None: 1,
            write_lock=threading.RLock(),
        )
        self.addCleanup(worker.stop)
        with patch("backend.models.face_model.get_active_embedding_space", return_value=NEW_SPACE):
            worker.start()
            time.sleep(0.3)
        self.assertEqual(loads, [])

    def test_matching_is_one_to_one_and_greedy_by_overlap(self):
        stored = {1: (0, 0, 10, 10), 2: (2, 0, 10, 10), 3: (50, 50, 10, 10)}
        detected = [(1, 0, 10, 10), (60, 60, 5, 5)]
        self.assertEqual(match_faces(stored, detected), {1: 0})

    def test_comparisons_ignore_foreign_vectors_until_refreshed(self):
        self._seed(*self._photo())
        with patch("backend.models.face_model.get_active_embedding_space", return_value=NEW_SPACE):
            _, cluster_ids, _ = storage.load_all_embeddings()
            self.assertEqual(cluster_ids.tolist(), [2])
            with closing(schema.get_conn()) as conn:
                cur = conn.cursor()
                self.assertEqual(reclustering._load_recluster_group_face_ids(cur, None), [15])
                self.assertEqual(reclustering._load_recluster_group_face_ids(cur, 1), [14])
                rows = conn.execute(
                    assignment_review._face_query(assignment_review._table_names(conn)) + " ORDER BY f.id",
                ).fetchall()
            self.assertEqual([row["embedding"] is None for row in rows], [True, True])
            # Display keeps every face; only the vector is withheld.
            self.assertEqual({face["id"] for face in storage._load_cluster_faces(2)}, {12, 13, 15})


if __name__ == "__main__":
    unittest.main()
