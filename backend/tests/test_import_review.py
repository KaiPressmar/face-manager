import threading
import unittest
from contextlib import closing, nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from unittest.mock import Mock, patch

import numpy as np
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from backend.api.import_review import create_import_review_router
from backend.db import schema
from backend.services.import_queue import ImportQueue
from backend.services.import_review import (
    get_import_review,
    get_import_review_summaries,
    verify_partial_import_originals,
)
from backend.services.pipeline import ImportProcessor
from backend.services.storage import assign_faces_to_person
from backend.services.image_listing import list_images_page


class ImportReviewTest(unittest.TestCase):
    def partial_client(self):
        callbacks = Mock()
        callbacks.local_face_history_allowed.return_value = nullcontext(True)
        app = FastAPI()
        app.include_router(
            create_import_review_router(
                safe_cluster_mutation=lambda **_: lambda operation: operation,
                handle_sqlite_write_contention=nullcontext,
                shared_library_preview=callbacks,
                reset_import_resources=callbacks.reset_import_resources,
                mark_cluster_assignments_dirty=callbacks.mark_cluster_assignments_dirty,
                notify_clusters_changed=callbacks.notify_clusters_changed,
            )
        )
        return TestClient(app)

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
                else:
                    return [
                        {"embedding": embedding, "bbox": (1, 1, 10, 10)},
                        {"embedding": embedding, "bbox": (12, 12, 10, 10)},
                    ]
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
                with closing(self.partial_client()) as client:
                    url = f"/api/imports/{job_id}/review/partial"
                    page = client.get(url, params={"limit": 1}).json()
                    self.assertFalse(page["review_ready"])
                    face = page["items"][0]
                    self.assertEqual(len(page["items"]), 1)
                    self.assertNotEqual(face["id"], 1)
                    next_page = client.get(url, params={"after": page["next_after"], "limit": 1}).json()
                    (other,) = next_page["items"]
                    self.assertEqual(other["image_id"], face["image_id"])
                    self.assertNotEqual(other["id"], face["id"])
                    self.assertIsNone(next_page["next_after"])
                    decision = {
                        "library_id": page["library_id"],
                        "action": "assign_person",
                        "person_name": "Anna",
                        "faces": [{"id": face["id"], "revision": face["revision"]}],
                    }
                    self.assertEqual(client.post(url, json={**decision, "library_id": "old-library"}).status_code, 409)
                    stale_batch = {
                        **decision,
                        "faces": [*decision["faces"], {"id": other["id"], "revision": "0" * 64}],
                    }
                    self.assertEqual(client.post(url, json=stale_batch).status_code, 409)
                    with closing(schema.get_conn()) as conn:
                        path = Path(
                            conn.execute("SELECT path FROM image WHERE id = ?", (face["image_id"],)).fetchone()[0]
                        )
                    original = path.read_bytes()
                    path.write_bytes(b"not the photo under review")
                    self.assertEqual(client.post(url, json=decision).status_code, 409)
                    path.write_bytes(original)

                    def replace_crop_after_verification(job, expected):
                        verified = verify_partial_import_originals(job, expected)
                        with closing(schema.get_conn()) as conn, conn:
                            conn.execute("UPDATE face SET bbox_x = 2 WHERE id = ?", (face["id"],))
                        return verified

                    with patch(
                        "backend.api.import_review.verify_partial_import_originals", replace_crop_after_verification
                    ):
                        self.assertEqual(client.post(url, json=decision).status_code, 409)
                    with closing(schema.get_conn()) as conn, conn:
                        assigned_person = conn.execute(
                            "SELECT person_id FROM cluster JOIN face ON cluster.id = face.cluster_id WHERE face.id = ?",
                            (face["id"],),
                        ).fetchone()[0]
                        self.assertIsNone(assigned_person)
                    decision["faces"][0]["revision"] = client.get(url).json()["items"][0]["revision"]
                    wrong_target = client.post(url, json={**decision, "expected_target_person_id": 999_999})
                    self.assertEqual(wrong_target.status_code, 409)
                    self.assertIn("Zuordnungsziel", wrong_target.json()["detail"])
                    existing_target = client.post(url, json={**decision, "expected_target_person_id": None})
                    self.assertEqual(existing_target.status_code, 409)
                    with closing(schema.get_conn()) as conn:
                        target = conn.execute(
                            "SELECT id FROM person WHERE name = ?", (decision["person_name"],)
                        ).fetchone()
                    assigned = client.post(url, json={**decision, "expected_target_person_id": target["id"]})
                    self.assertEqual(assigned.status_code, 200, assigned.text)
                    self.assertEqual(assigned.json()["updated_count"], 1)
                    self.assertIsNotNone(assigned.json()["history_action"])
                    self.assertEqual(client.post(url, json=decision).status_code, 409)
                    self.assertEqual(client.get(url, params={"after": page["next_after"]}).json()["items"], [other])
                resume_inference.set()
                self.wait_for_completion(job_id)

                review = get_import_review(job_id)
                self.assertEqual(review["photo_count"], 2)
                self.assertEqual(len(review["face_ids"]), 2)
                self.assertIn(other["id"], review["face_ids"])
                self.assertNotIn(face["id"], review["face_ids"])
                self.assertEqual(sum(review["group_counts"].values()), 2)
                assign_faces_to_person(review["face_ids"], "Anna")
                self.assertEqual(get_import_review(job_id)["face_ids"], [])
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
                # The photo page is later expanded to one row per face for the API.
                self.assertEqual(len({row["image_id"] for row in rows}), 1)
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
