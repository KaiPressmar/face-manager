import base64
import json
import logging
import ntpath
import os
import re
import subprocess
import sys
from pathlib import Path
from threading import Lock

from backend.services.filesystem_paths import filesystem_path


WINDOWS_DRIVE_PATH = re.compile(r"^[A-Za-z]:[\\/]")
WINDOWS_UNC_PATH = re.compile(r"^\\\\[^\\]+\\[^\\]+")
WSL_DRIVE_PATH = re.compile(r"^/mnt/([a-zA-Z])(?:/(.*))?$")
LINUX_PICKER_TIMEOUT_SECONDS = 180
logger = logging.getLogger("face_manager.desktop")
_linux_picker_lock = Lock()
_linux_picker_process: subprocess.Popen[str] | None = None
_linux_picker_stopped = False


POWERSHELL_REVEAL_TYPE = r"""
using System;
using System.Runtime.InteropServices;

public static class FaceManagerExplorerReveal
{
    [DllImport("ole32.dll")]
    private static extern int CoInitializeEx(IntPtr reserved, uint mode);

    [DllImport("ole32.dll")]
    private static extern void CoUninitialize();

    [DllImport("ole32.dll")]
    private static extern void CoTaskMemFree(IntPtr pointer);

    [DllImport("shell32.dll", CharSet = CharSet.Unicode, PreserveSig = true)]
    private static extern int SHParseDisplayName(
        string name, IntPtr bindContext, out IntPtr itemId, uint attributesIn,
        out uint attributesOut);

    [DllImport("shell32.dll", PreserveSig = true)]
    private static extern int SHOpenFolderAndSelectItems(
        IntPtr itemId, uint childCount, IntPtr children, uint flags);

    public static void Open(string path)
    {
        const int RpcChangedMode = unchecked((int)0x80010106);
        int initialized = CoInitializeEx(IntPtr.Zero, 2);
        bool uninitialize = initialized == 0 || initialized == 1;
        if (initialized < 0 && initialized != RpcChangedMode)
            Marshal.ThrowExceptionForHR(initialized);

        IntPtr itemId = IntPtr.Zero;
        try
        {
            uint attributes;
            int parsed = SHParseDisplayName(path, IntPtr.Zero, out itemId, 0, out attributes);
            if (parsed < 0) Marshal.ThrowExceptionForHR(parsed);
            int opened = SHOpenFolderAndSelectItems(itemId, 0, IntPtr.Zero, 0);
            if (opened < 0) Marshal.ThrowExceptionForHR(opened);
        }
        finally
        {
            if (itemId != IntPtr.Zero) CoTaskMemFree(itemId);
            if (uninitialize) CoUninitialize();
        }
    }
}
"""


def _is_wsl():
    """Detect whether the backend runs inside Windows Subsystem for Linux.

    Returns:
        ``True`` when WSL environment markers are present.
    """
    if os.environ.get("WSL_DISTRO_NAME"):
        return True
    try:
        with open("/proc/version", encoding="utf-8") as version_file:
            return "microsoft" in version_file.read().lower()
    except OSError:
        return False


def is_windows_host():
    """Return whether the backend runs directly on Windows."""
    return sys.platform == "win32"


def is_wsl_host():
    """Return whether the backend runs inside Windows Subsystem for Linux."""
    return _is_wsl()


def is_windows_path(path: str) -> bool:
    """Return whether a path string uses a Windows drive or UNC form."""
    return bool(WINDOWS_DRIVE_PATH.match(path) or WINDOWS_UNC_PATH.match(path))


def translate_windows_path(path: str) -> str:
    """Translate a Windows path for the current host when needed."""
    if not path.strip():
        return ""
    if is_windows_host() or not is_windows_path(path):
        return os.path.normpath(path)

    forward_slashes = path.replace("\\", "/")
    if forward_slashes.startswith("//"):
        return os.path.normpath(forward_slashes)

    drive = forward_slashes[0].lower()
    suffix = forward_slashes[2:].lstrip("/")
    translated = Path("/mnt") / drive / suffix
    return os.path.normpath(str(translated))


def normalize_import_folder_path(path: str) -> str:
    """Normalize user input for folder imports across Windows and Linux/WSL."""
    return translate_windows_path(path)


def to_display_path(path: str) -> str:
    """Convert an internal path to the UI display format for the current host."""
    if not path or not is_wsl_host():
        return path

    match = WSL_DRIVE_PATH.fullmatch(path.replace("\\", "/"))
    if not match:
        return path

    drive_letter = match.group(1).upper()
    suffix = match.group(2) or ""
    windows_suffix = suffix.replace("/", "\\")
    return f"{drive_letter}:\\{windows_suffix}" if windows_suffix else f"{drive_letter}:\\"


def pick_folder(prefer_windows_dialog: bool = False) -> str | None:
    """Open a native folder chooser and return the selected folder path."""
    if is_wsl_host() and prefer_windows_dialog:
        result = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-Command",
                (
                    "Add-Type -AssemblyName System.Windows.Forms; "
                    "$dialog = New-Object System.Windows.Forms.FolderBrowserDialog; "
                    '$dialog.Description = "Select a folder to import into Face Manager"; '
                    "$dialog.UseDescriptionForTitle = $true; "
                    "if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) "
                    "{ Write-Output $dialog.SelectedPath }"
                ),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        terminator = "\r\n" if result.stdout.endswith("\r\n") else "\n"
        selected = result.stdout.removesuffix(terminator)
        return selected or None

    if sys.platform == "linux":
        return _pick_linux_folder()

    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        selected = filedialog.askdirectory(parent=root, mustexist=True)
        return selected or None
    finally:
        root.destroy()


def start_native_folder_picker() -> None:
    """Allow chooser requests for a new desktop session."""
    global _linux_picker_stopped
    with _linux_picker_lock:
        _linux_picker_stopped = False


def stop_native_folder_picker() -> None:
    """Stop accepting chooser requests and close an open Linux dialog."""
    global _linux_picker_stopped
    with _linux_picker_lock:
        _linux_picker_stopped = True
        process = _linux_picker_process
        if process is not None and process.poll() is None:
            process.kill()


def _pick_linux_folder() -> str | None:
    """Run Tk's native loop without loading its libraries into the web server."""
    global _linux_picker_process
    helper = Path(__file__).with_name("linux_folder_picker.py").resolve()
    command = [sys.executable, "-I", str(helper)]
    with _linux_picker_lock:
        if _linux_picker_stopped or _linux_picker_process is not None:
            raise OSError("Linux folder picker is already open or shutting down")
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            errors="replace",
        )
        _linux_picker_process = process

    try:
        try:
            stdout, stderr = process.communicate(timeout=LINUX_PICKER_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            logger.warning("Linux folder picker timed out")
            raise
        if process.returncode:
            if not _linux_picker_stopped:
                logger.warning("Linux folder picker exited with status %s: %s", process.returncode, stderr.strip())
            raise subprocess.CalledProcessError(process.returncode, command, stdout, stderr)
        selected = json.loads(stdout)
        if selected is not None and not isinstance(selected, str):
            raise ValueError("Invalid Linux folder picker response")
        return selected or None
    finally:
        with _linux_picker_lock:
            _linux_picker_process = None


def _reveal_with_windows_shell(path: str) -> None:
    """Select a filesystem item through the Unicode-aware Windows Shell API."""
    import ctypes
    from ctypes import wintypes

    ole32 = ctypes.WinDLL("ole32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    co_initialize = ole32.CoInitializeEx
    co_initialize.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    co_initialize.restype = ctypes.c_long
    co_uninitialize = ole32.CoUninitialize
    co_uninitialize.argtypes = []
    co_uninitialize.restype = None
    free_item_id = ole32.CoTaskMemFree
    free_item_id.argtypes = [ctypes.c_void_p]
    free_item_id.restype = None
    parse_name = shell32.SHParseDisplayName
    parse_name.argtypes = [
        wintypes.LPCWSTR,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    parse_name.restype = ctypes.c_long
    open_and_select = shell32.SHOpenFolderAndSelectItems
    open_and_select.argtypes = [
        ctypes.c_void_p,
        wintypes.UINT,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    open_and_select.restype = ctypes.c_long

    rpc_changed_mode = -2147417850  # 0x80010106: COM was initialized differently.
    initialized = co_initialize(None, 2)  # COINIT_APARTMENTTHREADED
    should_uninitialize = initialized in (0, 1)
    if initialized < 0 and initialized != rpc_changed_mode:
        raise OSError(
            "Could not initialize the Windows Shell "
            f"(0x{initialized & 0xFFFFFFFF:08X})"
        )

    item_id = ctypes.c_void_p()
    try:
        attributes = wintypes.DWORD()
        result = parse_name(
            path,
            None,
            ctypes.byref(item_id),
            0,
            ctypes.byref(attributes),
        )
        if result < 0:
            raise OSError(
                "Windows could not resolve the image path "
                f"(0x{result & 0xFFFFFFFF:08X})"
            )
        result = open_and_select(item_id, 0, None, 0)
        if result < 0:
            raise OSError(
                "Windows Explorer could not select the image "
                f"(0x{result & 0xFFFFFFFF:08X})"
            )
    finally:
        if item_id.value:
            free_item_id(item_id)
        if should_uninitialize:
            co_uninitialize()


def _build_powershell_reveal_command(path: str, *, is_directory: bool = False) -> list[str]:
    """Build an injection-safe WSL bridge to Windows Explorer."""
    path_payload = base64.b64encode(path.encode("utf-8")).decode("ascii")
    script = f'$path = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String("{path_payload}")); '
    if is_directory:
        script += "Start-Process -FilePath $path -Verb Explore -ErrorAction Stop"
    else:
        type_payload = base64.b64encode(POWERSHELL_REVEAL_TYPE.encode("utf-8")).decode("ascii")
        script += (
            f'$type = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String("{type_payload}")); '
            "Add-Type -TypeDefinition $type; "
            "[FaceManagerExplorerReveal]::Open($path)"
        )
    encoded_script = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return [
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-EncodedCommand",
        encoded_script,
    ]


def _reveal_via_wsl(path: str, *, is_directory: bool = False) -> None:
    result = subprocess.run(
        ["wslpath", "-w", path],
        check=True,
        capture_output=True,
        text=True,
    )
    windows_path = result.stdout.rstrip("\r\n")
    if not windows_path:
        raise OSError("Could not translate the file path for Windows Explorer")
    subprocess.run(
        _build_powershell_reveal_command(windows_path, is_directory=is_directory),
        check=True,
        capture_output=True,
        text=True,
    )


def open_file_location(path: str):
    """Open the system file manager and reveal a file.

    Args:
        path: Existing file path to reveal.

    Raises:
        OSError: If the platform file manager cannot be launched.
        subprocess.SubprocessError: If path conversion fails.
    """
    normalized_path = str(path or "").strip()
    if not normalized_path:
        raise OSError("Missing file path")

    if _is_wsl():
        _reveal_via_wsl(normalized_path)
        return

    if sys.platform == "win32":
        windows_path = ntpath.normpath(normalized_path.replace("/", "\\"))
        _reveal_with_windows_shell(windows_path)
        return

    if sys.platform == "darwin":
        subprocess.Popen(["open", "-R", normalized_path])
        return

    containing_directory = os.path.dirname(os.path.abspath(normalized_path))
    subprocess.Popen(["xdg-open", containing_directory])


def open_path_folder(path: str, *, is_file: bool = False) -> None:
    """Open a directory or the containing directory of a file in the file manager."""
    if not path or "\0" in path:
        raise ValueError("Gib einen vollständigen Pfad zum Speicherort an.")
    location = Path(normalize_import_folder_path(path))
    if not location.is_absolute():
        raise ValueError("Gib einen vollständigen Pfad zum Speicherort an.")
    directory = location.parent if is_file else location
    if not os.path.isdir(filesystem_path(directory)):
        raise ValueError("Der Ordner ist nicht erreichbar. Prüfe den Pfad und die Verbindung zum Laufwerk.")

    if _is_wsl():
        _reveal_via_wsl(str(directory), is_directory=True)
        return
    if sys.platform == "win32":
        os.startfile(str(directory), "explore")
        return

    command = "open" if sys.platform == "darwin" else "xdg-open"
    process = subprocess.Popen([command, str(directory)])
    try:
        exit_code = process.wait(timeout=1)
    except subprocess.TimeoutExpired:
        # Some desktop environments keep the launcher alive with the file manager.
        return
    if exit_code:
        raise subprocess.CalledProcessError(exit_code, process.args)
