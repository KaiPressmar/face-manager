import importlib.util
import io
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from backend.app import app  # Load shared dependencies before substituting native WebView.
from backend.services import album_export


def load_desktop():
    source = Path(__file__).resolve().parents[1] / "desktop_main.py"
    spec = importlib.util.spec_from_file_location("face_manager_desktop_test", source)
    module = importlib.util.module_from_spec(spec)
    webview = SimpleNamespace(create_window=Mock(), start=Mock(), SAVE_DIALOG=30)
    with patch.dict(sys.modules, {"webview": webview}):
        spec.loader.exec_module(module)
    return module


class DesktopStartupTests(unittest.TestCase):
    def setUp(self):
        self.desktop = load_desktop()

    def test_wait_requires_uvicorn_readiness(self):
        server = SimpleNamespace(started=False)
        thread = Mock()
        with (
            patch.object(self.desktop.time, "monotonic", side_effect=[0, 0, 30]),
            patch.object(self.desktop.time, "sleep"),
        ):
            with self.assertRaises(TimeoutError):
                self.desktop._wait_for_server(server, thread, [])

    def test_failed_attempt_requests_shutdown_before_returning(self):
        wait_error = TimeoutError("Startup took too long")
        with (
            patch.object(self.desktop.socket, "socket") as socket_factory,
            patch.object(self.desktop.uvicorn, "Server") as server_factory,
            patch.object(self.desktop.threading, "Thread") as thread_factory,
            patch.object(self.desktop, "_wait_for_server", side_effect=wait_error),
        ):
            socket_factory.return_value.getsockname.return_value = ("127.0.0.1", 12345)
            thread_factory.return_value.is_alive.return_value = False
            with self.assertRaisesRegex(TimeoutError, "Startup took too long"):
                self.desktop._start_server("127.0.0.1")

        self.assertTrue(server_factory.return_value.should_exit)
        thread_factory.return_value.join.assert_called_once_with(timeout=5)

    def test_main_skips_retry_if_previous_server_is_still_stopping(self):
        error = self.desktop.BackendShutdownTimeout("Backend is still stopping")
        with patch.object(self.desktop, "_start_server", side_effect=error) as start:
            self.desktop.main()

        start.assert_called_once_with("127.0.0.1")
        self.assertIn("Backend is still stopping", self.desktop.webview.create_window.call_args.kwargs["html"])

    def test_backend_import_failure_shows_recovery_window(self):
        with (
            patch.object(self.desktop, "_load_backend_app", side_effect=ImportError("Backend import failed")) as load,
            patch.object(self.desktop.time, "sleep"),
        ):
            self.desktop.main()

        self.assertEqual(load.call_count, 2)
        self.assertIn("Backend import failed", self.desktop.webview.create_window.call_args.kwargs["html"])

    def test_log_setup_failure_shows_recovery_window(self):
        with (
            patch.object(self.desktop, "configure_error_logging", side_effect=PermissionError("Log path unavailable")),
            patch.object(self.desktop, "_start_server") as start,
            patch.object(self.desktop.time, "sleep"),
        ):
            self.desktop.main()

        start.assert_not_called()
        self.assertIn("Log path unavailable", self.desktop.webview.create_window.call_args.kwargs["html"])

    def test_window_creation_failure_stops_the_started_backend(self):
        server = SimpleNamespace(should_exit=False)
        thread = Mock()
        self.desktop.webview.create_window.side_effect = RuntimeError("WebView unavailable")
        with patch.object(self.desktop, "_start_server", return_value=(server, thread, 12345)):
            with self.assertRaisesRegex(RuntimeError, "WebView unavailable"):
                self.desktop.main()

        self.assertTrue(server.should_exit)
        thread.join.assert_called_once_with(timeout=10)

    def test_native_window_can_reach_narrow_layout_and_stops_picker_before_server(self):
        server = SimpleNamespace(should_exit=False)
        thread = Mock()

        def stop_picker():
            self.assertFalse(server.should_exit)

        with (
            patch.object(self.desktop, "_start_server", return_value=(server, thread, 12345)),
            patch.object(self.desktop, "stop_native_folder_picker", side_effect=stop_picker) as stop,
        ):
            self.desktop.main()

        self.assertEqual(self.desktop.webview.create_window.call_args.kwargs["min_size"], (320, 400))
        stop.assert_called_once_with()
        self.assertTrue(server.should_exit)
        thread.join.assert_called_once_with(timeout=10)

    def test_export_bridge_only_saves_from_the_app_and_handles_native_picker_results(self):
        server = SimpleNamespace(should_exit=False)
        window = self.desktop.webview.create_window.return_value
        with patch.object(self.desktop, "_start_server", return_value=(server, Mock(), 12345)):
            self.desktop.main()
        save_album_png = window.expose.call_args.args[0]
        save_album_zip = window.expose.call_args.args[1]
        self.assertEqual(save_album_png.__name__, "save_album_png")
        self.assertEqual(save_album_zip.__name__, "save_album_zip")

        with (tempfile.TemporaryDirectory() as folder,
              patch.object(album_export, "_decode_album_png", return_value=b"png bytes")):
            for wrap in (lambda path: path, lambda path: (path,)):
                destination = Path(folder) / "target.png"
                window.create_file_dialog.return_value = wrap(str(destination))
                window.get_current_url.return_value = "http://external.invalid/"
                self.assertEqual(save_album_png("Album.png", "payload")["status"], "error")
                self.assertFalse(destination.exists())
                window.create_file_dialog.assert_not_called()

                window.get_current_url.return_value = "http://127.0.0.1:12345/#/weltkarte"
                self.assertEqual(save_album_png("Album.png", "payload"), {"status": "saved"})
                window.create_file_dialog.assert_called_once_with(
                    self.desktop.webview.SAVE_DIALOG, save_filename="Album.png", file_types=("PNG (*.png)",),
                )
                self.assertEqual(destination.read_bytes(), b"png bytes")
                destination.unlink()
                window.create_file_dialog.reset_mock()

            archive_path = Path(folder) / "target.zip"
            window.create_file_dialog.return_value = str(archive_path)
            window.get_current_url.return_value = "http://external.invalid/"
            self.assertEqual(save_album_zip("Reise.zip", ["first", "second"])["status"], "error")
            window.create_file_dialog.assert_not_called()
            window.get_current_url.return_value = "http://127.0.0.1:12345/#/weltkarte"
            self.assertEqual(save_album_zip("Reise.zip", ["first", "second"]), {"status": "saved"})
            window.create_file_dialog.assert_called_once_with(
                self.desktop.webview.SAVE_DIALOG, save_filename="Reise.zip", file_types=("ZIP (*.zip)",),
            )
            self.assertTrue(archive_path.is_file())

    def test_open_folder_bridge_requires_the_app_origin(self):
        server = SimpleNamespace(should_exit=False)
        window = self.desktop.webview.create_window.return_value
        with patch.object(self.desktop, "_start_server", return_value=(server, Mock(), 12345)):
            self.desktop.main()
        open_folder = window.expose.call_args.args[3]

        with patch.object(self.desktop, "open_path_folder") as open_path:
            window.get_current_url.return_value = "http://external.invalid/"
            self.assertEqual(open_folder("/test/error.log", True)["status"], "error")
            open_path.assert_not_called()

            window.get_current_url.return_value = "http://127.0.0.1:12345/#/einstellungen/daten"
            self.assertEqual(open_folder("/test/error.log", True), {"status": "opened"})
            open_path.assert_called_once_with("/test/error.log", is_file=True)

    def test_native_backup_saves_a_restorable_file_and_preserves_a_file_on_incomplete_transfer(self):
        server = SimpleNamespace(should_exit=False)
        window = self.desktop.webview.create_window.return_value
        with patch.object(self.desktop, "_start_server", return_value=(server, Mock(), 12345)):
            self.desktop.main()
        save_library_backup = window.expose.call_args.args[2]

        with tempfile.TemporaryDirectory() as folder, patch.object(self.desktop, "HTTPConnection") as connect:
            source = Path(folder) / "library.sqlite"
            with closing(sqlite3.connect(source)) as db, db:
                db.execute("CREATE TABLE photo (name TEXT)")
                db.execute("INSERT INTO photo VALUES ('Sommer.jpg')")
            target = Path(folder) / "Meine Sicherung.sqlite"
            window.get_current_url.return_value = "http://external.invalid/"
            self.assertEqual(save_library_backup()["status"], "error")
            window.create_file_dialog.assert_not_called()
            window.get_current_url.return_value = "http://127.0.0.1:12345/#/einstellungen/daten"
            window.create_file_dialog.return_value = None
            self.assertEqual(save_library_backup(), {"status": "cancelled"})
            connect.assert_not_called()

            window.create_file_dialog.return_value = (str(target),)
            payload = source.read_bytes()
            connection = connect.return_value
            response = io.BytesIO(payload)
            response.status = 200
            response.getheader = Mock(return_value=str(len(payload)))
            connection.getresponse.return_value = response
            self.assertEqual(save_library_backup(), {"status": "saved", "path": str(target)})
            connection.request.assert_called_once_with("GET", "/api/database/export")
            self.assertEqual(window.create_file_dialog.call_args.kwargs, {
                "save_filename": "face-manager-database.sqlite", "file_types": ("SQLite (*.sqlite)",),
            })
            with closing(sqlite3.connect(target)) as db:
                self.assertEqual(db.execute("SELECT name FROM photo").fetchall(), [("Sommer.jpg",)])

            partial = io.BytesIO(payload[:512])
            partial.status = 200
            partial.getheader = Mock(return_value=str(len(payload)))
            connection.getresponse.return_value = partial
            window.create_confirmation_dialog.return_value = True
            self.assertEqual(save_library_backup(True)["status"], "error")
            connection.request.assert_called_with("GET", "/api/database/restore-backup/file")
            self.assertEqual(target.read_bytes(), payload)
            self.assertEqual(set(Path(folder).iterdir()), {source, target})
