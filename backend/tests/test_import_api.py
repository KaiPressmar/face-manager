import os
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from time import monotonic, sleep
from types import SimpleNamespace
from unittest.mock import call, patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend import app
from backend.db import schema
from backend.services import import_sources
from backend.services.cache import app_cache
from backend.services.import_queue import ImportJobRepository, ImportQueue
from backend.tests.router_endpoints import image_endpoints


_real_isdir = os.path.isdir


def _isdir_for(path, result):
    """Fake the folder check for one path only; library folders stay real."""
    def check(candidate):
        if os.fspath(candidate) != path:
            return _real_isdir(candidate)
        if isinstance(result, BaseException):
            raise result
        return result
    return check


class ImportApiTest(unittest.TestCase):
    def setUp(self):
        app_cache.clear()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        database = patch.object(schema, "DB_PATH", str(Path(folder.name) / "library.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        schema.init_db(scan_sources=False)

    @staticmethod
    def make_request(display_platform: str = "linux"):
        return SimpleNamespace(
            headers={"x-face-manager-display-platform": display_platform}
        )

    @patch.object(app, "import_queue")
    @patch("backend.app.os.path.isdir", side_effect=_isdir_for("/photos", True))
    @patch("backend.app.normalize_import_folder_path", return_value="/photos")
    @patch("backend.app.to_display_path", return_value=r"D:\Photos")
    @patch("backend.app.is_wsl_host", return_value=True)
    def test_create_import_queues_normalized_folder(
        self, _, to_display_path, normalize_import_folder_path, __, import_queue
    ):
        import_queue.enqueue.return_value = {
            "id": "job-1",
            "status": "queued",
            "folder_path": "/photos",
        }

        result = app.api_create_import(
            self.make_request("windows"),
            {"folder_path": "/photos/../photos"},
        )

        normalize_import_folder_path.assert_called_once_with("/photos/../photos")
        import_queue.enqueue.assert_called_once_with("/photos")
        to_display_path.assert_called_once_with("/photos")
        self.assertEqual(result["id"], "job-1")
        self.assertEqual(result["folder_path"], r"D:\Photos")

    @patch("backend.app.os.path.isdir", side_effect=_isdir_for("/missing", False))
    def test_create_import_rejects_missing_folder(self, _):
        with self.assertRaises(HTTPException) as raised:
            app.api_create_import(
                self.make_request(),
                {"folder_path": "/missing"},
            )

        self.assertEqual(raised.exception.status_code, 400)

    @unittest.skipUnless(sys.platform == "linux", "Linux directory identity")
    def test_selected_folder_with_trailing_space_is_persisted_and_scanned(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            chosen, nearby = root / "Urlaub ", root / "Urlaub"
            for folder, filename in ((chosen, "gewaehlt.heic"), (nearby, "nachbar.webp")):
                folder.mkdir()
                (folder / filename).touch()
            with patch.object(schema, "DB_PATH", str(root / "library.sqlite")):
                schema.init_db(scan_sources=False)
                queue = ImportQueue(repository=ImportJobRepository(schema.get_conn), auto_start=False)
                with patch.object(app, "import_queue", queue), closing(TestClient(app.app)) as client:
                    with patch.object(app, "pick_folder", return_value=str(chosen)):
                        picked = client.post("/api/system/select-folder")
                    self.assertEqual(picked.json(), {"folder_path": str(chosen)})
                    missing = root / "Fehlt "
                    rejected = client.post("/api/imports", json={"folder_path": str(missing)})
                    self.assertEqual(rejected.status_code, 400)
                    self.assertTrue(rejected.json()["detail"].endswith(str(missing)))
                    for folder in (chosen, nearby):
                        response = client.post("/api/imports", json={"folder_path": str(folder)})
                        self.assertEqual(response.status_code, 202, response.text)
                        self.assertEqual(response.json()["folder_path"], str(folder))
                    queue.start()
                    try:
                        deadline = monotonic() + 10
                        jobs = queue.snapshot()["jobs"]
                        while any(job["status"] != "completed" for job in jobs) and monotonic() < deadline:
                            sleep(0.02)
                            jobs = queue.snapshot()["jobs"]
                        by_path = {job["folder_path"]: job for job in jobs}
                        for folder, format_name in ((chosen, "heic"), (nearby, "webp")):
                            job = by_path[str(folder)]
                            self.assertEqual(job["status"], "completed", job)
                            self.assertEqual(job["unsupported_format_scan"]["counts"], {format_name: 1})
                    finally:
                        queue.stop()
                    with closing(schema.get_conn()) as conn:
                        for table in ("import_source", "import_job"):
                            recorded_paths = {row[0] for row in conn.execute(f"SELECT folder_path FROM {table}")}
                            self.assertEqual(recorded_paths, {str(chosen), str(nearby)})

    def test_locked_import_registration_and_queue_retry_create_one_job(self):
        def nonblocking_connection():
            conn = schema.get_conn()
            conn.execute("PRAGMA busy_timeout = 0")
            return conn

        for already_registered in (False, True):
            with (
                self.subTest(already_registered=already_registered),
                tempfile.TemporaryDirectory() as directory,
                patch.object(schema, "DB_PATH", str(Path(directory) / "library.sqlite")),
                patch.object(import_sources, "get_conn", side_effect=nonblocking_connection),
            ):
                schema.init_db(scan_sources=False)
                queue = ImportQueue(repository=ImportJobRepository(nonblocking_connection), auto_start=False)
                with patch.object(app, "import_queue", queue):
                    known = app.import_sources.register(directory) if already_registered else None
                    with closing(schema.get_conn()) as writer, writer:
                        writer.execute("BEGIN IMMEDIATE")
                        with self.assertRaises(HTTPException) as busy:
                            app.api_create_import(self.make_request(), {"folder_path": directory})
                        self.assertEqual(busy.exception.status_code, 503)
                        self.assertEqual(busy.exception.headers, {"Retry-After": "2"})
                        self.assertEqual(queue.snapshot()["jobs"], [])
                        self.assertEqual(writer.execute("SELECT COUNT(*) FROM import_job").fetchone()[0], 0)
                    retried = app.api_create_import(self.make_request(), {"folder_path": directory})
                    self.assertEqual(queue.snapshot()["queued_count"], 1)
                    self.assertEqual([job["id"] for job in queue.snapshot()["jobs"]], [retried["id"]])
                    sources = app.import_sources.list()
                    self.assertEqual(len(sources), 1)
                    if known is not None:
                        self.assertEqual(sources[0]["id"], known["id"])

    @patch.object(app, "import_queue")
    @patch("backend.app.os.path.isdir", side_effect=_isdir_for(
        "/mnt/family/event", AssertionError("Shared folders are checked by the worker")))
    @patch.object(app.shared_library_preview, "contains_source", return_value=True)
    def test_import_from_a_configured_share_does_not_wait_for_filesystem(self, _, directory_check, queue):
        queue.enqueue.return_value = {"folder_path": "/mnt/family/event", "status": "queued"}
        result = app.api_create_import(self.make_request(), {"folder_path": "/mnt/family/event"})
        self.assertEqual(result["status"], "queued")
        self.assertNotIn(call("/mnt/family/event"), directory_check.call_args_list)
        queue.enqueue.assert_called_once_with("/mnt/family/event")

    @patch.object(app, "import_queue")
    @patch("backend.app.os.path.isdir", side_effect=_isdir_for("/photos", True))
    @patch("backend.app.normalize_import_folder_path", return_value="/photos")
    @patch("backend.app.to_display_path")
    def test_linux_client_keeps_unix_paths(
        self, to_display_path, normalize_import_folder_path, _, import_queue
    ):
        import_queue.enqueue.return_value = {
            "id": "job-1",
            "status": "queued",
            "folder_path": "/photos",
        }

        result = app.api_create_import(
            self.make_request("linux"),
            {"folder_path": "/photos/../photos"},
        )

        normalize_import_folder_path.assert_called_once_with("/photos/../photos")
        import_queue.enqueue.assert_called_once_with("/photos")
        to_display_path.assert_not_called()
        self.assertEqual(result["folder_path"], "/photos")

    @patch("backend.app.pick_folder", return_value="/photos/library")
    @patch("backend.app.to_display_path", return_value=r"D:\Photos\Library")
    @patch("backend.app.is_wsl_host", return_value=True)
    def test_select_folder_returns_normalized_folder(
        self, _, to_display_path, pick_folder
    ):
        with patch("backend.app.normalize_import_folder_path", return_value="/photos/library"):
            result = app.api_select_folder(self.make_request("windows"))

        pick_folder.assert_called_once_with(prefer_windows_dialog=True)
        to_display_path.assert_called_once_with("/photos/library")
        self.assertEqual(result, {"folder_path": r"D:\Photos\Library"})

    @patch("backend.app.pick_folder", return_value=None)
    def test_select_folder_handles_cancel(self, pick_folder):
        result = app.api_select_folder(self.make_request())

        pick_folder.assert_called_once_with(prefer_windows_dialog=False)
        self.assertEqual(result, {"folder_path": None})

    @patch.object(app, "import_queue")
    def test_delete_unknown_import_returns_not_found(self, import_queue):
        import_queue.cancel_or_remove.return_value = None

        with self.assertRaises(HTTPException) as raised:
            app.api_cancel_or_remove_import("missing")

        self.assertEqual(raised.exception.status_code, 404)

    @patch.object(app, "import_queue")
    def test_import_control_endpoints_delegate_to_queue(self, import_queue):
        import_queue.pause.return_value = {"id": "job-1", "status": "paused"}
        import_queue.resume.return_value = {"id": "job-1", "status": "running"}
        import_queue.cancel.return_value = {"id": "job-1", "status": "cancelling"}
        import_queue.delete_terminal.return_value = {"id": "job-1", "status": "removed"}
        import_queue.clear_history.return_value = 3

        self.assertEqual(app.api_pause_import("job-1")["status"], "paused")
        self.assertEqual(app.api_resume_import("job-1")["status"], "running")
        self.assertEqual(app.api_cancel_import("job-1")["status"], "cancelling")
        self.assertEqual(app.api_delete_import_history_entry("job-1")["status"], "removed")
        self.assertEqual(app.api_delete_import_history(), {"removed_count": 3})

    @patch.object(app, "import_queue")
    def test_retry_only_uses_recorded_job_id(self, import_queue):
        import_queue.retry_issues.return_value = {
            "id": "new-job", "status": "queued", "folder_path": "/photos",
        }

        result = app.api_retry_import_issues(self.make_request(), "old-job")

        import_queue.retry_issues.assert_called_once_with("old-job")
        self.assertEqual(result["id"], "new-job")

    @patch.object(app, "import_queue")
    def test_retry_rejects_ineligible_job(self, import_queue):
        import_queue.retry_issues.side_effect = ValueError("Vollständiger Ordnerimport nötig")

        with self.assertRaises(HTTPException) as raised:
            app.api_retry_import_issues(self.make_request(), "old-job")

        self.assertEqual(raised.exception.status_code, 409)

    @patch.object(app, "event_hub")
    @patch.object(app, "_publish_background_cluster_progress_throttled")
    @patch.object(app, "import_queue")
    def test_committed_import_progress_publishes_library_update(
        self,
        import_queue,
        publish_library_progress,
        _event_hub,
    ):
        previous_progress = app._last_import_progress
        previous_busy = app._import_was_busy
        try:
            app._last_import_progress = {"job-1": (1, 0)}
            app._import_was_busy = True
            import_queue.snapshot.return_value = {
                "jobs": [
                    {
                        "id": "job-1",
                        "processed_images": 2,
                        "processed_faces": 3,
                    }
                ],
                "running_count": 1,
                "queued_count": 0,
            }

            app._publish_imports()

            publish_library_progress.assert_called_once_with()
        finally:
            app._last_import_progress = previous_progress
            app._import_was_busy = previous_busy

    @patch.object(app, "event_hub")
    @patch.object(app, "_publish_background_cluster_progress_throttled")
    @patch.object(app, "import_queue")
    def test_unchanged_import_progress_does_not_refresh_library(
        self,
        import_queue,
        publish_library_progress,
        _event_hub,
    ):
        previous_progress = app._last_import_progress
        previous_busy = app._import_was_busy
        try:
            app._last_import_progress = {"job-1": (2, 3)}
            app._import_was_busy = True
            import_queue.snapshot.return_value = {
                "jobs": [
                    {
                        "id": "job-1",
                        "processed_images": 2,
                        "processed_faces": 3,
                    }
                ],
                "running_count": 1,
                "queued_count": 0,
            }

            app._publish_imports()

            publish_library_progress.assert_not_called()
        finally:
            app._last_import_progress = previous_progress
            app._import_was_busy = previous_busy

    @patch("backend.api.images.list_available_image_persons", return_value=["Alice", "Unbekannt"])
    @patch("backend.app.list_image_locations", return_value={1: []})
    @patch("backend.api.images.list_images_page")
    @patch("backend.api.images.normalize_import_folder_path", return_value="/photos")
    def test_get_images_returns_paginated_payload(
        self,
        normalize_import_folder_path,
        list_images_page,
        list_image_locations,
        list_available_image_persons,
    ):
        list_images_page.return_value = (
            [
                {
                    "image_id": 1,
                    "image_path": "/photos/a.jpg",
                    "directory": "/photos",
                    "filename": "a.jpg",
                    "created_at": "2026-06-01T00:00:00+00:00",
                    "content_hash": "hash-1",
                    "raw_width": 100,
                    "raw_height": 100,
                    "exif_orientation": 1,
                    "location_count": 1,
                    "face_id": 5,
                    "bbox_x": 1,
                    "bbox_y": 2,
                    "bbox_w": 3,
                    "bbox_h": 4,
                    "cluster_id": 9,
                    "person_name": "Alice",
                }
            ],
            10,
        )

        result = image_endpoints()["get_images"](
            self.make_request(),
            folders=["/photos"],
            persons=["Alice"],
            sort_by="date",
            sort_direction="desc",
            limit=40,
            offset=0,
        )

        normalize_import_folder_path.assert_called_once_with("/photos")
        list_images_page.assert_called_once_with(
            folders=["/photos"],
            persons=["Alice"],
            face_statuses=[],
            sort_by="date",
            sort_direction="desc",
            limit=40,
            offset=0,
            all_photos=False,
        )
        list_image_locations.assert_called_once_with([1])
        list_available_image_persons.assert_called_once_with(["/photos"])
        self.assertEqual(result["total"], 10)
        self.assertTrue(result["has_more"])
        self.assertEqual(result["available_persons"], ["Alice", "Unbekannt"])
        self.assertEqual(result["items"][0]["created_at"], "2026-06-01T00:00:00+00:00")
