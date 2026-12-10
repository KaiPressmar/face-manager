import threading
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

from backend.db import schema
from backend.services.import_queue import ImportQueue
from backend.services.import_review import get_import_review, get_import_review_summaries
from backend.services.pipeline import ImportProcessor
from backend.services.storage import assign_faces_to_person
from backend.services.image_listing import list_images_page


class ImportReviewTest(unittest.TestCase):
    def test_committed_photos_and_stable_face_scope_survive_history_cleanup(self):
        with TemporaryDirectory() as temporary, patch.object(schema, "DB_PATH", f"{temporary}/library.sqlite"):
            root = Path(temporary)
            photos = root / "photos"
            photos.mkdir()
            copies = root / "copies"
            copies.mkdir()
            for name, color in [("first.png", "red"), ("second.png", "blue")]:
                Image.new("RGB", (24, 24), color).save(photos / name)
            (copies / "duplicate.png").write_bytes((photos / "first.png").read_bytes())

            schema.init_db(scan_sources=False)
            with closing(schema.get_conn()) as conn, conn:
                conn.execute("INSERT INTO person(id, name) VALUES (1, 'Anna')")
                conn.execute("INSERT INTO cluster(id) VALUES (1)")
                conn.execute(
                    "INSERT INTO image(id, path, directory, filename) VALUES (1, ?, ?, 'older.png')",
                    (str(root / "older.png"), temporary),
                )
                conn.execute("INSERT INTO face(id, image_id, cluster_id) VALUES (1, 1, 1)")

            embedding = np.eye(1, 512, dtype=np.float32)[0]
            inference_waiting = threading.Event()
            resume_inference = threading.Event()
            resources = Mock()
            model = resources.get_model.return_value
            resources.get_clusterer.return_value.add_and_assign.return_value = ([1], None)

            def detect(_image):
                if model.detect_and_embed.call_count == 2:
                    inference_waiting.set()
                    if not resume_inference.wait(5):
                        raise TimeoutError("Test did not resume inference")
                return [{"embedding": embedding, "bbox": (1, 1, 10, 10)}]

            model.detect_and_embed.side_effect = detect
            queue = ImportQueue(processor=ImportProcessor(resources), auto_start=False, max_concurrent_jobs=1)
            job_id = queue.enqueue(str(photos))["id"]
            queue.start()
            try:
                self.assertTrue(inference_waiting.wait(5))
                summary = get_import_review_summaries([job_id])[job_id]
                self.assertEqual(summary, {"photos_available": 1, "review_ready": False, "review_face_count": 0})
                self.assertEqual(get_import_review(job_id)["face_ids"], [])
                resume_inference.set()
                self.wait_for_completion(job_id)

                review = get_import_review(job_id)
                self.assertEqual(review["photo_count"], 2)
                self.assertEqual(review["group_counts"], {1: 2})
                first, second = review["face_ids"]
                self.assertNotIn(1, (first, second))
                assign_faces_to_person([first], "Anna")
                self.assertEqual(get_import_review(job_id)["face_ids"], [second])
                with closing(schema.get_conn()) as conn:
                    self.assertEqual(conn.execute("SELECT cluster_id FROM face WHERE id = 1").fetchone()[0], 1)

                retry_id = queue.enqueue(str(copies))["id"]
                self.wait_for_completion(retry_id)
                self.assertEqual(get_import_review(retry_id)["photo_count"], 0)
                self.assertEqual(get_import_review(job_id)["photo_count"], 2)

                queue.clear_history()
                self.assertIsNone(get_import_review(job_id))
                rows, total = list_images_page(all_photos=True, import_job_id=job_id, limit=1, offset=1)
                self.assertEqual(total, 2)
                self.assertEqual(len(rows), 1)
                self.assertNotEqual(rows[0]["image_id"], 1)
            finally:
                resume_inference.set()
                queue.stop()

    def wait_for_completion(self, job_id):
        deadline = monotonic() + 5
        while monotonic() < deadline:
            review = get_import_review(job_id)
            if review and review["review_ready"]:
                return
            sleep(0.01)
        self.fail(f"Import {job_id} did not publish its review checkpoint")
