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

from backend.config import APP_VERSION, DB_PATH, get_error_log_path
from backend.error_logging import configure_error_logging, install_global_exception_hooks
from backend.services.album_export import AlbumPngExport
from backend.services.desktop import open_path_folder, start_native_folder_picker, stop_native_folder_picker
from backend.services.export_file import destination_identity, write_export_file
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
            raise RuntimeError(
                "Face Manager backend failed to start:\n\n" + startup_error[0]
            )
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
        server = uvicorn.Server(uvicorn.Config(
            application, host=host, port=port, workers=1, log_level="warning",
        ))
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
            raise BackendShutdownTimeout(
                f"{exc}. The local backend is still shutting down."
            ) from exc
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
    host: str, port: int,
    choose_destination: Callable[[str, str], str | None],
    confirm_overwrite: Callable[[str], bool],
) -> Callable[..., dict[str, str]]:
    pending = threading.Lock()

    def save_library_backup(previous: bool = False) -> dict[str, str]:
        if not pending.acquire(blocking=False):
            return {"status": "error", "message": "Eine Sicherung wird bereits gespeichert."}
        try:
            name, endpoint = (
                ("face-manager-vorherige-bibliothek.sqlite", "/api/database/restore-backup/file") if previous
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
                raise ValueError("Wähle einen Speicherort außerhalb der aktiven Bibliothek und ihrer Wiederherstellungskopien.")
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
            str(last_error)
            if last_error is not None
            else "The desktop backend failed to start for an unknown reason."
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

    try:
        origin = f"http://{host}:{port}"
        window = webview.create_window(
            title=f"Face Manager {APP_VERSION}",
            url=origin,
            width=1100,
            height=700,
            min_size=(320, 400),
        )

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
        window.expose(album_export.save_album_png, album_export.save_album_zip, save_library_backup, _folder_bridge(is_app_page))
        register_shutdown_callback(window.destroy)
        webview.start(debug=False)
    except Exception:
        logger.exception("Desktop webview failed during startup or runtime")
        raise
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
