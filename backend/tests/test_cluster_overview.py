"""The cluster overview keeps its content while it is encoded once and revalidated."""

from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
import gzip
import json
import unittest
from unittest.mock import patch

from fastapi.encoders import jsonable_encoder
from fastapi.testclient import TestClient

from backend import app
from backend.db import schema
from backend.services import cluster_overview, storage
from backend.services.cache import app_cache
from backend.services.library_epoch import get_library_epoch


class ClusterOverviewTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        database = patch.object(schema, "DB_PATH", str(Path(folder.name) / "library.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        app_cache.clear()
        self.addCleanup(app_cache.clear)
        schema.init_db(scan_sources=False)
        names = ["Zoë", "anna", "Ärger", "", "Ben", None]
        with closing(schema.get_conn()) as conn, conn:
            for person, name in enumerate(names[:-1], start=1):
                conn.execute("INSERT INTO person(id, name) VALUES (?, ?)", (person, name))
            face = 0
            for cluster in range(1, 601):
                person = cluster % len(names) or None
                person = person if person and names[person - 1] is not None else None
                conn.execute(
                    "INSERT INTO cluster(id, label, person_id) VALUES (?, ?, ?)",
                    (cluster, f"Gruppe {cluster % 7}" if cluster % 3 else None, person),
                )
                for index in range(cluster % 9 + 1):
                    face += 1
                    conn.execute(
                        "INSERT INTO image(id, path, directory, filename) VALUES (?, ?, '', ?)",
                        (face, f"{face}.jpg", f"{face}.jpg"),
                    )
                    status = ("not_face", "unknown_person")[face % 2] if face % 13 == 0 else "active"
                    conn.execute(
                        """
                        INSERT INTO face(id, image_id, cluster_id, review_status, bbox_x, bbox_y, bbox_w, bbox_h)
                        VALUES (?, ?, ?, ?, 1.5, 2, 30, 40)
                    """,
                        (face, face, None if face % 17 == 0 else cluster, status),
                    )
        self.client = TestClient(app.app)
        self.addCleanup(self.client.close)

    def legacy_overview(self):
        app_cache.clear()
        result = {**storage.get_cluster_overview(), "assignment_library_id": get_library_epoch()}
        app_cache.clear()
        return jsonable_encoder(result)

    def test_content_matches_the_previous_implementation(self):
        expected = self.legacy_overview()
        full = self.client.get("/api/clusters-overview?first_cluster=true")
        self.assertEqual(full.status_code, 200)
        self.assertEqual(full.json(), expected)
        default = self.client.get("/api/clusters-overview").json()
        self.assertEqual(default, {**expected, "first_cluster": None})
        clusters = self.client.get("/api/clusters").json()
        self.assertEqual(clusters, expected["clusters"])
        self.assertGreater(len(clusters), 500)

    def test_unchanged_overview_answers_not_modified_until_a_write(self):
        first = self.client.get("/api/clusters-overview")
        etag = first.headers["etag"]
        started = perf_counter()
        again = self.client.get("/api/clusters-overview", headers={"If-None-Match": etag})
        self.assertLess(perf_counter() - started, 0.05)
        self.assertEqual((again.status_code, again.content), (304, b""))
        # A background checkpoint without content changes keeps the same body.
        app._publish_background_cluster_progress("import")
        app._publish_background_cluster_progress_throttled.flush()
        self.assertEqual(self.client.get("/api/clusters-overview", headers={"If-None-Match": etag}).status_code, 304)

        # Moving a face changes the counts, even without a cache invalidation.
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("UPDATE face SET cluster_id = 1 WHERE id = 10")
        changed = self.client.get("/api/clusters-overview", headers={"If-None-Match": etag})
        self.assertEqual(changed.status_code, 200)
        self.assertNotEqual(changed.headers["etag"], etag)
        self.assertEqual(changed.json(), {**self.legacy_overview(), "first_cluster": None})

        # A label change is invisible to the generation but invalidates the cache tags.
        etag = changed.headers["etag"]
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("UPDATE cluster SET label = 'Neu' WHERE id = 1")
        storage.invalidate_image_query_cache()
        relabeled = self.client.get("/api/clusters", headers={"If-None-Match": etag})
        self.assertEqual(relabeled.status_code, 200)
        self.assertIn("Neu", [cluster["cluster_label"] for cluster in relabeled.json()])

    def test_groups_waiting_for_placement_are_marked(self):
        with patch.object(cluster_overview, "placement_pending_cluster_ids", return_value=frozenset({8})):
            clusters = self.client.get("/api/clusters-overview").json()["clusters"]
        flagged = [cluster["cluster_id"] for cluster in clusters if cluster.get("placement_pending")]
        self.assertEqual(flagged, [8])
        self.assertNotIn("placement_pending", self.client.get("/api/clusters").json()[0])

    def test_gzip_is_negotiated_per_request_and_matches_identity_body(self):
        from backend.services.http_compress import gzip_etag

        for path in ("/api/clusters", "/api/clusters-overview"):
            with self.subTest(path=path):
                plain = self.client.get(path, headers={"Accept-Encoding": "identity"})
                packed = self.client.get(path, headers={"Accept-Encoding": "gzip"})
                self.assertNotIn("content-encoding", plain.headers)
                self.assertEqual(packed.headers["content-encoding"], "gzip")
                self.assertIn("Accept-Encoding", plain.headers["vary"])
                self.assertIn("Accept-Encoding", packed.headers["vary"])
                self.assertEqual(packed.headers["etag"], gzip_etag(plain.headers["etag"]))
                # httpx decodes transparently: the decoded body is the identity body.
                self.assertEqual(packed.content, plain.content)
                refused = self.client.get(path, headers={"Accept-Encoding": "gzip;q=0"})
                self.assertNotIn("content-encoding", refused.headers)
                for tag in (plain.headers["etag"], packed.headers["etag"]):
                    for encoding, expected in (("identity", plain), ("gzip", packed)):
                        again = self.client.get(path, headers={"If-None-Match": tag, "Accept-Encoding": encoding})
                        self.assertEqual((again.status_code, again.content), (304, b""))
                        self.assertEqual(again.headers["etag"], expected.headers["etag"])
                        self.assertIn("Accept-Encoding", again.headers["vary"])

    def test_gzip_form_is_cached_with_the_body(self):
        first = cluster_overview.cluster_summaries_json()
        self.assertIs(cluster_overview.cluster_summaries_json(), first)
        self.assertEqual(gzip.decompress(first.gzipped), first.body)
        self.assertEqual(gzip.compress(first.body, 4, mtime=0), first.gzipped)

    def test_encoded_body_is_plain_json(self):
        body = cluster_overview.cluster_overview_json("library", include_first_cluster=True)
        self.assertEqual(json.loads(body.body)["assignment_library_id"], "library")


if __name__ == "__main__":
    unittest.main()
