"""Publish a complete export to a destination approved in a native picker."""

import ntpath
import os
import re
import stat
import tempfile
from pathlib import Path
from shutil import copyfileobj
from typing import BinaryIO

_DESTINATION_CHANGED = "Die Zieldatei wurde inzwischen geändert. Wähle den Speicherort erneut."
_WINDOWS_DEVICE_NAME = re.compile(r"(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)", re.IGNORECASE)


def export_filename(filename: str, extension: str, default_stem: str) -> str:
    stem = ntpath.splitext(ntpath.basename(filename[-2048:]))[0] if isinstance(filename, str) else ""
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", stem).strip(" .")
    stem = stem.encode("utf-8", "ignore")[:140].decode("utf-8", "ignore").rstrip(" .")
    if _WINDOWS_DEVICE_NAME.match(stem):
        stem = "_" + stem
    return (stem or default_stem) + extension


def destination_identity(path: Path) -> tuple[int, ...] | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Wähle eine reguläre Datei als Ziel für den Export.")
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _publish_new_file(temporary: Path, path: Path) -> None:
    if os.name == "nt":
        # Windows rename fails if the destination exists.
        os.rename(temporary, path)
    else:
        # Linking the complete temporary file publishes it exclusively.
        os.link(temporary, path)


def write_export_file(
    path: Path,
    source: BinaryIO,
    approved: tuple[int, ...] | None,
    *,
    expected_size: int | None = None,
) -> None:
    fd, name = tempfile.mkstemp(prefix=".face-manager-export-", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "wb") as output:
            copyfileobj(source, output)
            if expected_size is not None and output.tell() != expected_size:
                raise ValueError("Der Export wurde unvollständig übertragen. Versuche es erneut.")
            output.flush()
            os.fsync(output.fileno())
        if approved is None:
            try:
                _publish_new_file(temporary, path)
            except FileExistsError as exc:
                raise ValueError(_DESTINATION_CHANGED) from exc
        else:
            try:
                unchanged = destination_identity(path) == approved
            except ValueError as exc:
                raise ValueError(_DESTINATION_CHANGED) from exc
            if not unchanged:
                raise ValueError(_DESTINATION_CHANGED)
            os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
