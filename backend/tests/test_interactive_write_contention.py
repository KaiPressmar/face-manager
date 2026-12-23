import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing, nullcontext
from pathlib import Path
from time import monotonic
from unittest.mock import patch

import numpy as np
from fastapi.testclient import TestClient

from backend import app
from backend.db import schema
from backend.services import library_epoch, person_directory, person_suggestions, storage
from backend.services.assignment_review import list_assignment_review_references


class InteractiveWriteContentionTest(unittest.TestCase):
    def setUp(self):
        # The real routers capture mark_cluster_assignments_dirty at registration.
        # Keep its background writes from following DB_PATH into the next test.
        for target, name in ((app.idle_recluster_scheduler, "mark_dirty"), (app, "schedule_inbox_placement")):
            worker = patch.object(target, name)
            worker.start()
            self.addCleanup(worker.stop)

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
                conn.execute(
                    "INSERT INTO image (id, path, directory, filename) VALUES (?, ?, '/photos', ?)",
                    (face_id, path, Path(path).name),
                )
                conn.execute(
                    "INSERT INTO face (id, image_id, cluster_id, embedding) VALUES (?, ?, ?, ?)",
                    (face_id, face_id, cluster_id, embedding.tobytes() if cluster_id != 3 else None),
                )
        storage.set_trusted_assignment_examples([2], 1, record_history=False)
        self.assertTrue(person_suggestions.refresh_pending_person_suggestions())
        [proposal] = person_suggestions.list_person_suggestions()
        selection = {
            "assignments": [
                dict(
                    cluster_id=proposal["cluster_id"],
                    person_id=proposal["person_id"],
                    proposal_token=proposal["proposal_token"],
                    face_ids=proposal["face_ids"],
                    scope="detail",
                )
            ],
            "record_history": True,
        }
        manual = {"action": "assign_person", "face_ids": [6], "person_name": "Ben"}
        settings = {"file_log_level": "warning", "ui_theme": "dark"}
        requests = [
            ("POST", "/api/person-suggestions/accept", selection),
            ("POST", "/api/faces/batch", manual),
            ("PUT", "/api/settings", settings),
            ("POST", "/api/changelog/current/acknowledge", None),
        ]
        across_batch = ("POST", "/api/faces/batch", {"action": "remove_from_cluster", "cluster_id": 3, "face_ids": [6]})
        review_faces = {
            face["face_id"]: face
            for face in list_assignment_review_references(
                person_id=1,
                offset=0,
                limit=2,
            )["items"]
        }
        reference_path = "/api/assignment-review/references"
        references = []
        for face_id, trusted in ((1, True), (2, False)):
            face = review_faces[face_id]
            expected = {
                key: face[key]
                for key in (
                    "cluster_id",
                    "review_status",
                    "person_name",
                    "assignment_origin",
                    "is_trusted",
                )
            }
            references.append(
                (
                    "POST",
                    reference_path,
                    {
                        "library_id": app.get_library_epoch(),
                        "person_id": 1,
                        "face_ids": [face_id],
                        "expected_faces": [{"id": face_id, **expected}],
                        "trusted": trusted,
                    },
                )
            )

        def short_wait():
            conn = schema.get_conn()
            conn.execute("PRAGMA busy_timeout = 10")
            return conn

        def submit(client, method, path, data):
            return client.request(method, path, json=data) if data is not None else client.request(method, path)

        def trusted_faces(conn):
            return [
                row[0]
                for row in conn.execute(
                    "SELECT face_id FROM face_assignment_metadata WHERE trusted_person_id = 1 ORDER BY face_id"
                )
            ]

        with (
            closing(TestClient(app.app)) as client,
            closing(schema.get_conn()) as writer,
            patch.object(storage, "get_conn", side_effect=short_wait),
            patch.object(person_suggestions, "get_conn", side_effect=short_wait),
            patch("backend.error_logging.set_runtime_file_log_level") as set_runtime_level,
            patch.object(app.shared_library_preview, "local_face_history_allowed", return_value=nullcontext(True)),
        ):
            with library_epoch._epoch_lock:
                blocked = submit(client, "POST", "/api/person-suggestions/accept", selection)
                self.assertEqual(blocked.status_code, 503, blocked.text)
            writer.execute("BEGIN IMMEDIATE")
            try:
                for method, path, data in [*requests, across_batch, *references]:
                    with self.subTest(path=path, trusted=(data or {}).get("trusted")):
                        response = submit(client, method, path, data)
                        self.assertEqual(response.status_code, 503, response.text)
                        self.assertEqual(response.headers["Retry-After"], "2")
                        self.assertIn("Versuche es gleich erneut", response.json()["detail"])
                self.assertEqual(writer.execute("SELECT COUNT(*) FROM face_action_history").fetchone()[0], 0)
                self.assertEqual(trusted_faces(writer), [2])
                self.assertEqual(
                    writer.execute(
                        "SELECT COUNT(*) FROM app_settings WHERE key IN "
                        "('last_seen_changelog_version', 'file_log_level', 'ui_theme')"
                    ).fetchone()[0],
                    0,
                )
                self.assertEqual(
                    writer.execute("SELECT COUNT(*) FROM face WHERE cluster_id IN (2, 3)").fetchone()[0], 4
                )
                set_runtime_level.assert_not_called()
            finally:
                writer.rollback()

            for method, path, data in requests:
                response = submit(client, method, path, data)
                self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(writer.execute("SELECT COUNT(*) FROM face_action_history").fetchone()[0], 2)
            stale_library = client.post(reference_path, json={**references[0][2], "library_id": "replaced-library"})
            self.assertEqual(stale_library.status_code, 409, stale_library.text)
            for entry, action in zip(references, ("trust_example", "untrust_example")):
                response = submit(client, *entry)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["history_action"]["action"], action)
                stale = submit(client, *entry)
                self.assertEqual(stale.status_code, 409, stale.text)
            self.assertEqual(trusted_faces(writer), [1])
            self.assertEqual(
                dict(
                    writer.execute(
                        "SELECT action, COUNT(*) FROM face_action_history "
                        "WHERE action IN ('trust_example', 'untrust_example') GROUP BY action"
                    )
                ),
                {"trust_example": 1, "untrust_example": 1},
            )
            people = dict(
                writer.execute("""
                SELECT f.id, p.name FROM face f JOIN cluster c ON c.id = f.cluster_id
                JOIN person p ON p.id = c.person_id WHERE f.id BETWEEN 3 AND 6
            """)
            )
            self.assertEqual(people, {3: "Anna", 4: "Anna", 5: "Anna", 6: "Ben"})
            preferences = dict(writer.execute("SELECT key, value FROM app_settings"))
            self.assertEqual(preferences["file_log_level"], "WARNING")
            set_runtime_level.assert_called_once_with("WARNING")
            self.assertEqual(preferences["ui_theme"], "dark")
            self.assertEqual(preferences["last_seen_changelog_version"], app.APP_VERSION)

    def test_person_management_reports_a_busy_library_and_can_be_retried(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(schema, "DB_PATH", str(Path(directory) / "library.sqlite")):
                schema.init_db(scan_sources=False)
                with closing(schema.get_conn()) as conn, conn:
                    conn.executemany("INSERT INTO person (id, name) VALUES (?, ?)", [(1, "Anna"), (2, "Ben")])
                    conn.executemany("INSERT INTO cluster (id, person_id) VALUES (?, ?)", [(1, 1), (2, 2)])
                    for face_id, cluster_id in ((1, 1), (2, 2)):
                        conn.execute(
                            "INSERT INTO image (id, path, directory, filename) VALUES (?, ?, '/p', ?)",
                            (face_id, f"/p/{face_id}.jpg", f"{face_id}.jpg"),
                        )
                        conn.execute(
                            "INSERT INTO face (id, image_id, cluster_id) VALUES (?, ?, ?)",
                            (face_id, face_id, cluster_id),
                        )

                def short_wait():
                    conn = schema.get_conn()
                    conn.execute("PRAGMA busy_timeout = 10")
                    return conn

                rename = (
                    "PATCH",
                    "/api/persons/1",
                    {
                        "first_name": "Anne",
                        "last_name": None,
                        "nickname": None,
                        "name": "Anne",
                        "expected_name": "Anna",
                    },
                )
                remove = ("DELETE", "/api/persons/2?reassignment_group=unassigned", None)
                rename_group = ("PATCH", "/api/clusters/1", {"label": "Familie"})
                with (
                    closing(TestClient(app.app)) as client,
                    closing(schema.get_conn()) as writer,
                    patch.object(storage, "get_conn", side_effect=short_wait),
                    patch.object(person_directory, "get_conn", side_effect=short_wait),
                    patch.object(
                        app.shared_library_preview, "local_face_history_allowed", return_value=nullcontext(False)
                    ),
                ):

                    def submit(method, path, data):
                        return (
                            client.request(method, path, json=data)
                            if data is not None
                            else client.request(method, path)
                        )

                    writer.execute("BEGIN IMMEDIATE")
                    try:
                        for request in (rename, remove, rename_group):
                            with self.subTest(path=request[1]):
                                response = submit(*request)
                                self.assertEqual(response.status_code, 503, response.text)
                                self.assertEqual(response.headers["Retry-After"], "2")
                                self.assertIn("Versuche es gleich erneut", response.json()["detail"])
                    finally:
                        writer.rollback()
                    self.assertEqual(dict(writer.execute("SELECT id, name FROM person")), {1: "Anna", 2: "Ben"})

                    for request in (rename, remove, rename_group):
                        response = submit(*request)
                        self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(dict(writer.execute("SELECT id, name FROM person")), {1: "Anne"})
                    self.assertEqual(writer.execute("SELECT label FROM cluster WHERE id = 1").fetchone()[0], "Familie")

                    # A group rename must not queue behind a long library write (#271).
                    held, release = threading.Event(), threading.Event()

                    def hold_library():
                        with app.library.write_lock:
                            held.set()
                            release.wait(5)

                    holder = threading.Thread(target=hold_library)
                    holder.start()
                    try:
                        held.wait(5)
                        started = monotonic()
                        response = submit("PATCH", "/api/clusters/1", {"label": "Urlaub"})
                        self.assertEqual(response.status_code, 503, response.text)
                        self.assertEqual(response.headers["Retry-After"], "2")
                        self.assertLess(monotonic() - started, 2)
                    finally:
                        release.set()
                        holder.join()
                    self.assertEqual(
                        writer.execute("SELECT cluster_id, review_status FROM face WHERE id = 2").fetchone()[1],
                        "active",
                    )

    def test_other_sqlite_errors_are_not_reported_as_contention(self):
        with self.assertRaisesRegex(sqlite3.OperationalError, "no such table"):
            with app._handle_sqlite_write_contention():
                raise sqlite3.OperationalError("no such table")

    def test_interactive_write_budget_is_local_to_the_operation(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(schema, "DB_PATH", str(Path(directory) / "library.sqlite")):
                schema.init_db(scan_sources=False)
                with app._interactive_library_write(), closing(schema.get_conn()) as conn:
                    self.assertEqual(
                        conn.execute("PRAGMA busy_timeout").fetchone()[0], app.INTERACTIVE_SQLITE_BUSY_TIMEOUT_MS
                    )
                with closing(schema.get_conn()) as conn:
                    self.assertEqual(conn.execute("PRAGMA busy_timeout").fetchone()[0], 5000)
                with closing(TestClient(app.app)) as client:
                    with app.library.write_lock:
                        blocked = client.post("/api/changelog/current/acknowledge")
                        self.assertEqual(blocked.status_code, 503, blocked.text)
                    self.assertEqual(client.post("/api/changelog/current/acknowledge").status_code, 200)
