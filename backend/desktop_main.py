import html
import json
import logging
import socket
import subprocess
import sys

if __name__ == "__main__" and getattr(sys, "frozen", False) and sys.argv[1:2] == ["--shared-sync-worker"]:
    from backend.services.shared_sync_worker import main as shared_sync_worker_main

    sys.exit(shared_sync_worker_main(sys.argv[2:]))

if __name__ == "__main__" and getattr(sys, "frozen", False) and sys.argv[1:2] == ["--gpu-diagnostic-worker"]:
    from backend.services.gpu_diagnostics import diagnostic_worker_main

    sys.exit(diagnostic_worker_main(sys.argv[2:]))

if __name__ == "__main__" and getattr(sys, "frozen", False) and sys.argv[1:2] == ["--decode-worker"]:
    from backend.services.decode_workers import worker_main as decode_worker_main

    sys.exit(decode_worker_main(sys.argv[2:]))

import threading
import time
import traceback
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

import uvicorn
import webview
from webview.dom import DOMEventHandler
from webview.menu import Menu, MenuAction

from backend.config import APP_VERSION, DB_PATH, get_error_log_path
from backend.error_logging import configure_error_logging, install_global_exception_hooks
from backend.services.album_export import AlbumPngExport
from backend.services.desktop import open_path_folder, start_native_folder_picker, stop_native_folder_picker
from backend.services.desktop_preferences import (
    MIN_WINDOW_SIZE,
    WindowPreferences,
    load_desktop_zoom,
    load_window_preferences,
    save_desktop_zoom,
    save_window_preferences,
)
from backend.services.export_file import destination_identity, write_export_file
from backend.services.motion_export import create_motion_export
from backend.services.filesystem_paths import filesystem_path
from backend.services.update_manager import register_shutdown_callback

logger = logging.getLogger("face_manager.desktop")


class BackendShutdownTimeout(RuntimeError):
    """The previous startup attempt is still draining."""


def _wait_for_server(
    server: uvicorn.Server,
    server_thread: threading.Thread,
    startup_error: list[str],
    timeout_seconds: float = 30.0,
) -> None:
    """Block until the local HTTP server starts accepting connections."""
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if startup_error:
            raise RuntimeError("Face Manager backend failed to start:\n\n" + startup_error[0])
        if not server_thread.is_alive():
            raise RuntimeError("Face Manager backend stopped before it could listen")
        if server.started:
            return
        time.sleep(0.1)
    raise TimeoutError("Face Manager backend did not start within 30 seconds")


def _load_backend_app():
    # Import initializes the database and native dependencies. Let failures
    # reach the same recovery window as errors raised during server startup.
    from backend.app import app

    return app


def _start_server(host: str) -> tuple[uvicorn.Server, threading.Thread, int]:
    """Start the backend and retain the bound port through handoff to Uvicorn."""
    application = _load_backend_app()
    from backend.api.lan_library import create_lan_library_router
    from backend.lan_access import LanAccess

    application.state.lan_access = LanAccess(create_lan_library_router())
    startup_error: list[str] = []
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)

    def run_server() -> None:
        try:
            server.run(sockets=[listener])
        except (Exception, SystemExit):
            startup_error.append(traceback.format_exc())
            logger.exception("Desktop backend terminated unexpectedly")
        finally:
            listener.close()

    try:
        listener.bind((host, 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(
                application,
                host=host,
                port=port,
                workers=1,
                log_level="warning",
            )
        )
        server_thread = threading.Thread(target=run_server, daemon=True)
        server_thread.start()
    except (Exception, SystemExit):
        listener.close()
        raise

    try:
        _wait_for_server(server, server_thread, startup_error)
    except Exception as exc:
        server.should_exit = True
        server_thread.join(timeout=5)
        if server_thread.is_alive():
            raise BackendShutdownTimeout(f"{exc}. The local backend is still shutting down.") from exc
        raise
    return server, server_thread, port


def _build_error_page(message: str) -> str:
    """Render a small fallback HTML page with the log file location."""
    escaped_message = html.escape(message)
    escaped_log_path = html.escape(str(get_error_log_path()))
    return f"""
    <!doctype html>
    <html lang="de">
      <head>
        <meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <title>Face Manager konnte nicht starten</title>
      </head>
      <body style="font: 1rem/1.5 system-ui, sans-serif; background: #111827; color: #f3f4f6; padding: clamp(12px, 4vw, 32px);">
        <main>
          <h1 style="margin-top: 0; font-size: 1.5rem;">Face Manager konnte nicht starten</h1>
          <p>Schließe dieses Fenster und öffne Face Manager erneut. Falls der Fehler wieder auftritt, findest du die Ursache im Fehlerprotokoll.</p>
          <p><strong>Fehlerprotokoll</strong></p>
          <pre style="padding: 12px; background: #1f2937; border-radius: 8px; white-space: pre-wrap; overflow-wrap: anywhere;">{escaped_log_path}</pre>
          <details>
            <summary>Technische Meldung anzeigen</summary>
            <p style="white-space: pre-wrap; overflow-wrap: anywhere;">{escaped_message}</p>
          </details>
        </main>
      </body>
    </html>
    """


def _library_backup_bridge(
    host: str,
    port: int,
    choose_destination: Callable[[str, str], str | None],
    confirm_overwrite: Callable[[str], bool],
) -> Callable[..., dict[str, str]]:
    pending = threading.Lock()

    def save_library_backup(previous: bool = False) -> dict[str, str]:
        if not pending.acquire(blocking=False):
            return {"status": "error", "message": "Eine Sicherung wird bereits gespeichert."}
        try:
            name, endpoint = (
                ("face-manager-vorherige-bibliothek.sqlite", "/api/database/restore-backup/file")
                if previous
                else ("face-manager-database.sqlite", "/api/database/export")
            )
            destination = choose_destination(name, "SQLite (*.sqlite)")
            if destination is None:
                return {"status": "cancelled"}
            path = Path(filesystem_path(destination))
            if not Path(destination).is_absolute() or path.suffix.lower() != ".sqlite":
                raise ValueError("Wähle einen Speicherort mit einem Dateinamen, der auf .sqlite endet.")
            database = Path(filesystem_path(DB_PATH)).resolve()
            resolved = path.resolve()
            if resolved == database or resolved.is_relative_to(database.parent / "restore-backups"):
                raise ValueError(
                    "Wähle einen Speicherort außerhalb der aktiven Bibliothek und ihrer Wiederherstellungskopien."
                )
            approved = destination_identity(path)
            if approved is not None and not confirm_overwrite(path.name):
                return {"status": "cancelled"}
            # Use the same guarded export as the browser and keep the database bytes off the JS bridge.
            with closing(HTTPConnection(host, port, timeout=120)) as connection:
                connection.request("GET", endpoint)
                with connection.getresponse() as response:
                    if response.status != 200:
                        detail = None
                        if response.getheader("Content-Type", "").startswith("application/json"):
                            detail = json.load(response).get("detail")
                        if isinstance(detail, str):
                            raise ValueError(detail)
                        raise OSError(f"Backup request failed with HTTP {response.status}")
                    size = int(response.getheader("Content-Length", "0"))
                    if size <= 0:
                        raise ValueError("Die Sicherung war leer. Versuche es erneut.")
                    write_export_file(path, response, approved, expected_size=size)
            return {"status": "saved", "path": destination}
        except ValueError as exc:
            return {"status": "error", "message": str(exc)}
        except Exception:
            logger.exception("Could not save library backup")
            return {"status": "error", "message": "Die Sicherung konnte nicht gespeichert werden."}
        finally:
            pending.release()

    return save_library_backup


def _folder_bridge(is_app_page: Callable[[], bool]) -> Callable[..., dict[str, str]]:
    def open_folder(path: str, is_file: bool = False) -> dict[str, str]:
        if not is_app_page():
            return {"status": "error", "message": "Ordner können nur aus Face Manager geöffnet werden."}
        if not isinstance(path, str) or not isinstance(is_file, bool):
            return {"status": "error", "message": "Der Speicherort ist ungültig."}
        try:
            open_path_folder(path, is_file=is_file)
        except ValueError as exc:
            return {"status": "error", "message": str(exc)}
        except (OSError, subprocess.SubprocessError):
            logger.exception("Could not open folder for %s", path)
            return {"status": "error", "message": "Der Dateimanager konnte nicht geöffnet werden."}
        return {"status": "opened"}

    return open_folder


def _windows_system_dpi() -> int:
    from ctypes import windll

    # PyWebView sets the same awareness when it creates the WinForms window.
    # Set it before reading screen bounds so they and the DPI are both physical.
    windll.user32.SetProcessDPIAware()
    return windll.user32.GetDpiForSystem() or 96


def _fit_native_screen(state: WindowPreferences) -> None:
    try:
        windows = sys.platform == "win32"
        dpi = _windows_system_dpi() if windows else 96
        screens = getattr(webview, "screens", ())
        if not screens:
            return
        if windows:
            screen = next((item for item in screens if item.x == item.y == 0), screens[0])
            state.fit_screen(screen.width * 96 // dpi, screen.height * 96 // dpi)
        else:
            state.fit_screen(screens[0].width, screens[0].height)
    except Exception:
        logger.debug("Could not detect the desktop screen size", exc_info=True)


def _track_native_window(window, state: WindowPreferences) -> None:
    """Track normal bounds on the native UI thread and save on close."""
    if sys.platform == "win32":

        def save() -> None:
            form = window.native
            mode = str(form.WindowState)
            bounds = form.Size if mode == "Normal" else form.RestoreBounds
            # PyWebView constructs WinForms with 96-DPI AutoScaleDimensions.
            # Persist logical sizes so WinForms can scale them on next launch.
            dpi = form.DeviceDpi or 96
            width, height = round(bounds.Width * 96 / dpi), round(bounds.Height * 96 / dpi)
            if width >= MIN_WINDOW_SIZE[0] and height >= MIN_WINDOW_SIZE[1]:
                state.width, state.height = width, height
            if mode != "Minimized":
                state.maximized = mode == "Maximized"
            save_window_preferences(state)

        def attach() -> None:
            form = window.native

            def remember_maximized(_sender, _args) -> None:
                mode = str(form.WindowState)
                if mode != "Minimized":
                    state.maximized = mode == "Maximized"

            form.Resize += remember_maximized
    elif sys.platform.startswith("linux"):

        def save() -> None:
            native = window.native
            if not hasattr(native, "is_maximized"):
                return
            if not iconified(native):
                state.maximized = native.is_maximized()
            save_window_preferences(state)

        def iconified(native) -> bool:
            from gi.repository import Gdk

            surface = native.get_window()
            return surface is not None and bool(surface.get_state() & Gdk.WindowState.ICONIFIED)

        def attach() -> None:
            native = window.native
            if not hasattr(native, "is_maximized"):
                return

            def remember_size(_native, event) -> bool:
                if not native.is_maximized() and not iconified(native):
                    if event.width >= MIN_WINDOW_SIZE[0] and event.height >= MIN_WINDOW_SIZE[1]:
                        state.width, state.height = event.width, event.height
                return False

            def remember_maximized(_native, event) -> bool:
                from gi.repository import Gdk

                if event.changed_mask & Gdk.WindowState.MAXIMIZED:
                    state.maximized = bool(event.new_window_state & Gdk.WindowState.MAXIMIZED)
                return False

            native.connect("configure-event", remember_size)
            native.connect("window-state-event", remember_maximized)
    else:
        return

    window.events.before_show += attach
    window.events.closing += save


def _start_desktop_window(window, menus: list[Menu]) -> None:
    if sys.platform.startswith("linux"):

        def install_gtk_menu() -> None:
            native = window.native
            if not hasattr(native, "get_application"):
                return
            from gi.repository import Gio

            app = native.get_application()
            menubar = Gio.Menu()
            for group_index, group in enumerate(menus):
                submenu = Gio.Menu()
                for action_index, item in enumerate(group.items):
                    # GAction identifiers permit ASCII letters, digits, periods,
                    # and hyphens. Menu labels may contain spaces and Unicode.
                    name = f"face-manager-{group_index}-{action_index}"
                    action = Gio.SimpleAction.new(name, None)
                    action.connect(
                        "activate",
                        lambda _action, _value, callback=item.function: threading.Thread(
                            target=callback, daemon=True
                        ).start(),
                    )
                    app.add_action(action)
                    submenu.append(item.title, f"app.{name}")
                menubar.append_submenu(group.title, submenu)
            app.set_menubar(menubar)
            native.set_show_menubar(True)

        # PyWebView 5.4 derives GTK action IDs from translated labels.
        window.events.before_show += install_gtk_menu
        webview.start(debug=False)
    else:
        webview.start(debug=False, menu=menus)


def _connect_gtk_history_buttons(window, dispatch_command: Callable[[str], None]) -> None:
    """Capture native history buttons before WebKitGTK translates them for the DOM."""
    native = window.native
    if not hasattr(native, "get_application"):
        return
    from gi.repository import Gdk, WebKit2

    def find_webview(widget):
        if isinstance(widget, WebKit2.WebView):
            return widget
        if hasattr(widget, "get_children"):
            for child in widget.get_children():
                webkit_view = find_webview(child)
                if webkit_view is not None:
                    return webkit_view
        return None

    widget = find_webview(native)
    if widget is None:
        return

    directions = {8: "back", 9: "forward"}
    pressed: set[int] = set()

    def press(_widget, event) -> bool:
        if event.button not in directions:
            return False
        pressed.add(event.button)
        return True

    def release(_widget, event) -> bool:
        direction = directions.get(event.button)
        if direction is None:
            return False
        if event.button in pressed:
            pressed.remove(event.button)
            # evaluate_js waits on the GTK loop. Dispatch after the native event returns.
            threading.Thread(target=dispatch_command, args=(direction,), daemon=True).start()
        return True

    widget.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK)
    widget.connect("button-press-event", press)
    widget.connect("button-release-event", release)


def _dropped_folders(event: dict) -> dict | None:
    files = event.get("dataTransfer", {}).get("files", [])
    if not files:
        return None
    paths: list[str] = []
    ignored = 0
    for file in files:
        path = file.get("pywebviewFullPath") if isinstance(file, dict) else None
        try:
            if isinstance(path, str) and Path(path).is_absolute() and Path(filesystem_path(path)).is_dir():
                if path not in paths:
                    paths.append(path)
                continue
        except (OSError, ValueError):
            pass
        ignored += 1
    return {"paths": paths, "ignored": ignored}


def _desktop_actions(window, is_app_page: Callable[[], bool], origin: str) -> list[Menu]:
    def dispatch(event: str, detail: object) -> None:
        if not is_app_page():
            return
        try:
            window.evaluate_js(
                f"window.location.origin === {json.dumps(origin)} && "
                f"window.dispatchEvent(new CustomEvent({json.dumps(event)}, {{detail: {json.dumps(detail)}}}))"
            )
        except Exception:
            logger.debug("Could not dispatch desktop event %s", event, exc_info=True)

    def command(name: str):
        return lambda: dispatch("face-manager:command", name)

    def drop(event: dict) -> None:
        if is_app_page():
            folders = _dropped_folders(event)
            if folders is not None:
                dispatch("face-manager:folder-drop", folders)

    drop_handler = DOMEventHandler(drop, prevent_default=True, stop_propagation=True)
    dragover_handler = DOMEventHandler(lambda _event: None, prevent_default=True, debounce=300)

    def install_drop_handler() -> None:
        if is_app_page():
            document = window.dom.document
            document.events.dragover += dragover_handler
            document.events.drop += drop_handler

    window.events.loaded += install_drop_handler
    if sys.platform.startswith("linux"):

        def install_history_buttons() -> None:
            _connect_gtk_history_buttons(window, lambda name: dispatch("face-manager:command", name))

        window.events.before_show += install_history_buttons
    return [
        Menu("Datei", [MenuAction("Bilder hinzufügen … (Strg+O)", command("import"))]),
        Menu("Bearbeiten", [MenuAction("Suchen (Strg+F)", command("search"))]),
        Menu(
            "Ansicht",
            [
                MenuAction("Zurück (Alt+Links)", command("back")),
                MenuAction("Vorwärts (Alt+Rechts)", command("forward")),
            ],
        ),
    ]


def _lan_access_bridge(access, is_app_page: Callable[[], bool]):
    def lan_access(command: str, payload: dict | None = None):
        if access is None or not is_app_page():
            return {"available": False, "active": False}
        arguments = payload if isinstance(payload, dict) else {}
        target = arguments.get("target")
        device_id = arguments.get("id")
        name = arguments.get("name")
        if command == "status":
            return access.status()
        if command == "stop":
            return access.stop()
        if command == "start":
            return access.start(target if isinstance(target, str) else None)
        if command == "invite":
            return access.invite(target if isinstance(target, str) else None)
        if isinstance(device_id, str):
            if command == "approve":
                return access.approve(device_id)
            if command == "reject":
                return access.reject(device_id)
            if command == "revoke":
                return access.revoke(device_id)
            if command == "rename" and isinstance(name, str):
                return access.rename(device_id, name)
        return {**access.status(), "error": "Diese Freigabeaktion ist nicht verfügbar."}

    return lan_access


def main() -> None:
    """Launch the packaged desktop application."""
    logger.info("Launching Face Manager desktop %s", APP_VERSION)
    start_native_folder_picker()
    host = "127.0.0.1"
    server = None
    server_thread = None
    port = None
    last_error: Exception | None = None

    for attempt in range(2):
        try:
            configure_error_logging()
            install_global_exception_hooks()
            server, server_thread, port = _start_server(host)
            break
        except Exception as exc:
            last_error = exc
            logger.exception(
                "Desktop backend startup attempt %s failed",
                attempt + 1,
            )
            if isinstance(exc, BackendShutdownTimeout):
                break
            if attempt == 0:
                time.sleep(0.5)

    if server is None or server_thread is None or port is None:
        message = (
            str(last_error) if last_error is not None else "The desktop backend failed to start for an unknown reason."
        )
        logger.error("Desktop backend could not be recovered automatically")
        try:
            error_window = webview.create_window(
                title=f"Face Manager {APP_VERSION}",
                html=_build_error_page(message),
                width=720,
                height=480,
                min_size=(320, 400),
            )
            webview.start(debug=False)
            if error_window is not None:
                return
        except Exception:
            logger.exception("Could not display the desktop recovery error window")
        raise RuntimeError(message)

    server_app = getattr(getattr(server, "config", None), "app", None)
    lan = getattr(getattr(server_app, "state", None), "lan_access", None)
    try:
        origin = f"http://{host}:{port}"
        state = load_window_preferences()
        _fit_native_screen(state)
        window = webview.create_window(
            title=f"Face Manager {APP_VERSION}",
            url=origin,
            width=state.width,
            height=state.height,
            min_size=MIN_WINDOW_SIZE,
            maximized=state.maximized,
        )
        _track_native_window(window, state)

        def is_app_page() -> bool:
            page = urlsplit(window.get_current_url() or "")
            return f"{page.scheme}://{page.netloc}" == origin

        def choose_destination(filename: str, file_type: str) -> str | None:
            if not is_app_page():
                raise ValueError("Dateien können nur aus Face Manager gespeichert werden.")
            selection = window.create_file_dialog(webview.SAVE_DIALOG, save_filename=filename, file_types=(file_type,))
            # PyWebView 5.4's Windows picker returns a path, GTK a sequence.
            if isinstance(selection, str):
                return selection or None
            return selection[0] if selection else None

        def choose_album_destination(filename: str) -> str | None:
            file_type = "ZIP (*.zip)" if filename.endswith(".zip") else "PNG (*.png)"
            return choose_destination(filename, file_type)

        def confirm_overwrite(filename: str) -> bool:
            return window.create_confirmation_dialog("Datei ersetzen", f"„{filename}“ ersetzen?")

        # The picker only returns a path. Confirm the file the exporter actually found there.
        album_export = AlbumPngExport(choose_album_destination, confirm_overwrite)
        save_library_backup = _library_backup_bridge(host, port, choose_destination, confirm_overwrite)

        def get_workspace_zoom() -> float | None:
            return load_desktop_zoom() if is_app_page() else None

        def set_workspace_zoom(zoom: object) -> bool:
            return is_app_page() and save_desktop_zoom(zoom)

        window.expose(
            album_export.save_album_png,
            album_export.save_album_zip,
            save_library_backup,
            _folder_bridge(is_app_page),
            _lan_access_bridge(lan, is_app_page),
            create_motion_export(choose_destination, confirm_overwrite),
            get_workspace_zoom,
            set_workspace_zoom,
        )
        register_shutdown_callback(window.destroy)
        _start_desktop_window(window, _desktop_actions(window, is_app_page, origin))
    except Exception:
        logger.exception("Desktop webview failed during startup or runtime")
        raise
    finally:
        try:
            if lan is not None:
                lan.stop()
        finally:
            try:
                stop_native_folder_picker()
            finally:
                server.should_exit = True
                server_thread.join(timeout=10)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--check-runtime" and getattr(sys, "frozen", False):
        report = Path(sys.argv[2])
        try:
            from backend.desktop_runtime import check_inference_runtime, check_photo_source_runtime

            check_photo_source_runtime()
            ort_version = check_inference_runtime(Path(sys._MEIPASS))
        except Exception:
            report.write_text(traceback.format_exc(), encoding="utf-8")
            sys.exit(1)
        report.write_text(
            f"Face Manager {APP_VERSION}, ONNX Runtime {ort_version} and CPU inference passed. "
            "Photo source recovery passed.\n",
            encoding="utf-8",
        )
    else:
        main()
