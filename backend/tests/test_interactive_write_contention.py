import sqlite3
import tempfile
import unittest
from contextlib import closing, nullcontext
from pathlib import Path
from unittest.mock import patch

import numpy as np
from fastapi.testclient import TestClient

from backend import app
from backend.db import schema
from backend.services import storage


class InteractiveWriteContentionTest(unittest.TestCase):
    def test_all_reported_writes_can_be_retried_after_a_sqlite_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = str(Path(directory) / "library.sqlite")
            with patch.object(schema, "DB_PATH", db_path):
                self._exercise_library()

    def _exercise_library(self):
        schema.init_db(scan_sources=False)
        embedding = np.zeros(512, dtype=np.float32)
        embedding[0] = 1
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("INSERT INTO person (id, name) VALUES (1, 'Anna')")
            conn.executemany("INSERT INTO cluster (id, person_id) VALUES (?, ?)", [(1, 1), (2, None), (3, None)])
            for face_id, cluster_id in enumerate((1, 1, 2, 2, 2, 3), start=1):
                path = f"/photos/test-{face_id}.jpg"
                conn.execute("INSERT INTO image (id, path, directory, filename) VALUES (?, ?, '/photos', ?)",
                             (face_id, path, Path(path).name))
                conn.execute("INSERT INTO face (id, image_id, cluster_id, embedding) VALUES (?, ?, ?, ?)",
                             (face_id, face_id, cluster_id, embedding.tobytes() if cluster_id != 3 else None))
        self.assertTrue(storage.refresh_pending_person_suggestions())
        [proposal] = storage.list_person_suggestions()
        selection = {"assignments": [dict(
            cluster_id=proposal["cluster_id"], person_id=proposal["person_id"],
            proposal_token=proposal["proposal_token"], face_ids=proposal["face_ids"], scope="detail",
        )], "record_history": True}
        manual = {"action": "assign_person", "face_ids": [6], "person_name": "Ben"}
        settings = {"file_log_level": "warning", "ui_theme": "dark"}
        requests = [
            ("POST", "/api/person-suggestions/accept", selection),
            ("POST", "/api/faces/batch", manual),
            ("PUT", "/api/settings", settings),
            ("POST", "/api/changelog/current/acknowledge", None),
        ]
        across_batch = ("POST", "/api/faces/batch", {"action": "remove_from_cluster", "cluster_id": 3, "face_ids": [6]})

        def short_wait():
            conn = schema.get_conn()
            conn.execute("PRAGMA busy_timeout = 10")
            return conn

        def submit(client, method, path, data):
            return client.request(method, path, json=data) if data is not None else client.request(method, path)

        with (closing(TestClient(app.app)) as client,
              closing(schema.get_conn()) as writer,
              patch.object(storage, "get_conn", side_effect=short_wait),
              patch("backend.error_logging.set_runtime_file_log_level") as set_runtime_level,
              patch.object(app.shared_library_preview, "local_face_history_allowed", return_value=nullcontext(True))):
            with storage._person_suggestion_epoch_lock:
                blocked = submit(client, "POST", "/api/person-suggestions/accept", selection)
                self.assertEqual(blocked.status_code, 503, blocked.text)
            writer.execute("BEGIN IMMEDIATE")
            try:
                for method, path, data in [*requests, across_batch]:
                    with self.subTest(path=path):
                        response = submit(client, method, path, data)
                        self.assertEqual(response.status_code, 503, response.text)
                        self.assertEqual(response.headers["Retry-After"], "2")
                        self.assertIn("Versuche es gleich erneut", response.json()["detail"])
                self.assertEqual(writer.execute("SELECT COUNT(*) FROM face_action_history").fetchone()[0], 0)
                self.assertEqual(writer.execute("SELECT COUNT(*) FROM app_settings WHERE key IN "
                                                "('last_seen_changelog_version', 'file_log_level', 'ui_theme')").fetchone()[0], 0)
                self.assertEqual(writer.execute("SELECT COUNT(*) FROM face WHERE cluster_id IN (2, 3)").fetchone()[0], 4)
                set_runtime_level.assert_not_called()
            finally:
                writer.rollback()

            for method, path, data in requests:
                response = submit(client, method, path, data)
                self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(writer.execute("SELECT COUNT(*) FROM face_action_history").fetchone()[0], 2)
            people = dict(writer.execute("""
                SELECT f.id, p.name FROM face f JOIN cluster c ON c.id = f.cluster_id
                JOIN person p ON p.id = c.person_id WHERE f.id BETWEEN 3 AND 6
            """))
            self.assertEqual(people, {3: "Anna", 4: "Anna", 5: "Anna", 6: "Ben"})
            preferences = dict(writer.execute("SELECT key, value FROM app_settings"))
            self.assertEqual(preferences["file_log_level"], "WARNING")
            set_runtime_level.assert_called_once_with("WARNING")
            self.assertEqual(preferences["ui_theme"], "dark")
            self.assertEqual(preferences["last_seen_changelog_version"], app.APP_VERSION)

    def test_other_sqlite_errors_are_not_reported_as_contention(self):
        with self.assertRaisesRegex(sqlite3.OperationalError, "no such table"):
            with app._handle_sqlite_write_contention():
                raise sqlite3.OperationalError("no such table")

    def test_interactive_write_budget_is_local_to_the_operation(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(schema, "DB_PATH", str(Path(directory) / "library.sqlite")):
                schema.init_db(scan_sources=False)
                with app._interactive_library_write(), closing(schema.get_conn()) as conn:
                    self.assertEqual(conn.execute("PRAGMA busy_timeout").fetchone()[0],
                                     app.INTERACTIVE_SQLITE_BUSY_TIMEOUT_MS)
                with closing(schema.get_conn()) as conn:
                    self.assertEqual(conn.execute("PRAGMA busy_timeout").fetchone()[0], 5000)
                with closing(TestClient(app.app)) as client:
                    with app.library.write_lock:
                        blocked = client.post("/api/changelog/current/acknowledge")
                        self.assertEqual(blocked.status_code, 503, blocked.text)
                    self.assertEqual(client.post("/api/changelog/current/acknowledge").status_code, 200)
