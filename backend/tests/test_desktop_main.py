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

from backend.app import app as app  # Load shared dependencies before substituting native WebView.
from backend.services import album_export


class Callbacks(list):
    def __iadd__(self, callback):
        self.append(callback)
        return self


def load_desktop():
    source = Path(__file__).resolve().parents[1] / "desktop_main.py"
    spec = importlib.util.spec_from_file_location("face_manager_desktop_test", source)
    module = importlib.util.module_from_spec(spec)
    webview = SimpleNamespace(create_window=Mock(), start=Mock(), SAVE_DIALOG=30)
    webview.create_window.return_value.events = SimpleNamespace(
        before_show=Callbacks(),
        closing=Callbacks(),
        loaded=Callbacks(),
    )
    menu = SimpleNamespace(
        Menu=lambda label, actions: SimpleNamespace(title=label, items=actions),
        MenuAction=lambda label, action: SimpleNamespace(title=label, function=action),
    )
    dom = SimpleNamespace(DOMEventHandler=lambda callback, **_kwargs: callback)
    with patch.dict(sys.modules, {"webview": webview, "webview.menu": menu, "webview.dom": dom}):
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

    def test_native_window_and_zoom_use_device_settings(self):
        state = self.desktop.WindowPreferences(1550, 1150, True)
        window = self.desktop.webview.create_window.return_value
        server = SimpleNamespace(should_exit=False)
        self.desktop.webview.screens = [
            SimpleNamespace(x=-1920, y=0, width=1920, height=1080),
            SimpleNamespace(x=0, y=0, width=1920, height=1200),
        ]
        with (
            patch.object(self.desktop.sys, "platform", "win32"),
            patch.object(self.desktop, "_windows_system_dpi", return_value=144),
            patch.object(self.desktop, "_start_server", return_value=(server, Mock(), 12345)),
            patch.object(self.desktop, "load_window_preferences", return_value=state),
            patch.object(self.desktop, "load_desktop_zoom", return_value=1.25) as load_zoom,
            patch.object(self.desktop, "save_desktop_zoom", return_value=True) as save_zoom,
        ):
            self.desktop.main()
            size = self.desktop.webview.create_window.call_args.kwargs
            self.assertEqual((size["width"], size["height"], size["maximized"]), (1280, 736, True))
            get_zoom, set_zoom = window.expose.call_args.args[-2:]
            window.get_current_url.return_value = "https://external.invalid/"
            self.assertIsNone(get_zoom())
            self.assertFalse(set_zoom(1.1))
            load_zoom.assert_not_called()
            save_zoom.assert_not_called()
            window.get_current_url.return_value = "http://127.0.0.1:12345/#/bilder"
            self.assertEqual(get_zoom(), 1.25)
            self.assertTrue(set_zoom(1.1))
            save_zoom.assert_called_once_with(1.1)
            self.desktop.webview.start.call_args.kwargs["menu"][0].items[0].function()
            window.evaluate_js.assert_called_once_with(
                'window.location.origin === "http://127.0.0.1:12345" && '
                'window.dispatchEvent(new CustomEvent("face-manager:command", {detail: "import"}))'
            )

    def test_minimized_windows_reopens_maximized_with_normal_bounds(self):
        state = self.desktop.WindowPreferences(1100, 700)
        window = self.desktop.webview.create_window.return_value
        window.native = SimpleNamespace(
            WindowState="Normal",
            Resize=Callbacks(),
            DeviceDpi=144,
            RestoreBounds=SimpleNamespace(Width=1851, Height=1224),
        )
        with (
            patch.object(self.desktop.sys, "platform", "win32"),
            patch.object(self.desktop, "save_window_preferences") as save,
        ):
            self.desktop._track_native_window(window, state)
            window.events.before_show[0]()
            window.native.WindowState = "Maximized"
            window.native.Resize[0](None, None)
            window.native.WindowState = "Minimized"
            window.native.Resize[0](None, None)
            window.events.closing[0]()
            save.assert_called_once_with(self.desktop.WindowPreferences(1234, 816, True))

    def test_gtk_menu_uses_valid_action_ids_for_localized_labels(self):
        window = self.desktop.webview.create_window.return_value
        window.native = Mock()
        gtk_app = window.native.get_application.return_value
        menubar, submenu = Mock(), Mock()
        gio = SimpleNamespace(Menu=Mock(side_effect=[menubar, submenu]), SimpleAction=Mock())
        menu_item = SimpleNamespace(title="Bilder hinzufügen …", function=Mock())
        with (
            patch.object(self.desktop.sys, "platform", "linux"),
            patch.dict(sys.modules, {"gi.repository": SimpleNamespace(Gio=gio)}),
        ):
            self.desktop._start_desktop_window(window, [SimpleNamespace(title="Datei", items=[menu_item])])
            self.desktop.webview.start.assert_called_once_with(debug=False)
            window.events.before_show[0]()
        gio.SimpleAction.new.assert_called_once_with("face-manager-0-0", None)
        submenu.append.assert_called_once_with(menu_item.title, "app.face-manager-0-0")
        menubar.append_submenu.assert_called_once_with("Datei", submenu)
        gtk_app.set_menubar.assert_called_once_with(menubar)

    def test_gtk_side_button_press_and_release_dispatch_one_guarded_history_command(self):
        class GtkWebView:
            pass

        widget = GtkWebView()
        widget.add_events = Mock()
        callbacks = {}
        widget.connect = callbacks.__setitem__
        window = self.desktop.webview.create_window.return_value
        window.native = SimpleNamespace(
            get_application=Mock(),
            get_children=lambda: [SimpleNamespace(get_children=lambda: [widget])],
        )
        gdk = SimpleNamespace(EventMask=SimpleNamespace(BUTTON_PRESS_MASK=1, BUTTON_RELEASE_MASK=2))
        webkit = SimpleNamespace(WebView=GtkWebView)
        allowed = Mock(return_value=True)
        origin = "http://127.0.0.1:12345"

        def fake_thread(*, target, args, daemon):
            self.assertTrue(daemon)
            return SimpleNamespace(start=lambda: target(*args))

        with (
            patch.object(self.desktop.sys, "platform", "linux"),
            patch.object(self.desktop.threading, "Thread", side_effect=fake_thread),
            patch.dict(sys.modules, {"gi.repository": SimpleNamespace(Gdk=gdk, WebKit2=webkit)}),
        ):
            self.desktop._desktop_actions(window, allowed, origin)
            window.events.before_show[0]()
            press = callbacks["button-press-event"]
            release = callbacks["button-release-event"]

            main_click = SimpleNamespace(button=1)
            back = SimpleNamespace(button=8)
            forward = SimpleNamespace(button=9)
            self.assertFalse(press(widget, main_click))
            self.assertFalse(release(widget, main_click))
            self.assertTrue(release(widget, back))
            window.evaluate_js.assert_not_called()

            self.assertTrue(press(widget, back))
            self.assertTrue(press(widget, back))
            self.assertTrue(release(widget, back))
            self.assertTrue(release(widget, back))
            self.assertEqual(window.evaluate_js.call_count, 1)
            self.assertIn('detail: "back"', window.evaluate_js.call_args.args[0])

            self.assertTrue(press(widget, forward))
            self.assertTrue(release(widget, forward))
            self.assertEqual(window.evaluate_js.call_count, 2)
            self.assertIn('detail: "forward"', window.evaluate_js.call_args.args[0])

            allowed.return_value = False
            self.assertTrue(press(widget, back))
            self.assertTrue(release(widget, back))
            self.assertEqual(window.evaluate_js.call_count, 2)

        widget.add_events.assert_called_once_with(3)

    def test_native_drop_only_stages_local_folders(self):
        with tempfile.TemporaryDirectory() as root:
            folder, photo = Path(root) / "Urlaub", Path(root) / "Foto.jpg"
            folder.mkdir()
            photo.write_bytes(b"example")
            files = [{"pywebviewFullPath": str(path)} for path in (folder, folder, photo)]
            files += [{"name": "unknown"}, {"pywebviewFullPath": "relative"}]
            self.assertEqual(
                self.desktop._dropped_folders({"dataTransfer": {"files": files}}),
                {"paths": [str(folder)], "ignored": 3},
            )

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

        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(album_export, "_decode_album_png", return_value=b"png bytes"),
        ):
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
                    self.desktop.webview.SAVE_DIALOG,
                    save_filename="Album.png",
                    file_types=("PNG (*.png)",),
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
                self.desktop.webview.SAVE_DIALOG,
                save_filename="Reise.zip",
                file_types=("ZIP (*.zip)",),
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
            self.assertEqual(
                window.create_file_dialog.call_args.kwargs,
                {
                    "save_filename": "face-manager-database.sqlite",
                    "file_types": ("SQLite (*.sqlite)",),
                },
            )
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
