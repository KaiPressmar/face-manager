"""A durable rollback record for replacement of the local SQLite library."""

from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
from enum import IntEnum
from typing import Callable


class LibraryRecoveryError(RuntimeError):
    """The recovery record cannot be safely completed."""


class RollbackSnapshotUnavailable(LibraryRecoveryError):
    """The recorded rollback cannot be used even after readers are drained."""


class RestoreOutcome(IntEnum):
    ROLLBACK = 1
    EXTERNAL = 2


SnapshotValidator = Callable[[Path], object]
logger = logging.getLogger(__name__)
_SIDECARS = ("-wal", "-shm", "-journal")
_MARKER_LIMIT = 1024
_COPY_CHUNK_BYTES = 1024 * 1024


def _marker(current: Path) -> Path:
    return current.with_name(current.name + ".restore-recovery.json")


def has_pending_restore(current: Path) -> bool:
    """Identify a pending record even if it is damaged or cannot be parsed."""
    try:
        _marker(current).lstat()
    except FileNotFoundError:
        return False
    return True


def _regular_file(path: Path, *, missing_ok: bool = False) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        if missing_ok:
            return False
        raise
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise LibraryRecoveryError(f"Recovery requires an independent regular file: {path.name}")
    return True


def _sidecars(path: Path) -> list[Path]:
    return [path.with_name(path.name + suffix) for suffix in _SIDECARS]


def _snapshot(path: Path) -> None:
    _regular_file(path)
    if any(_regular_file(sidecar, missing_ok=True) for sidecar in _sidecars(path)):
        raise LibraryRecoveryError("A recovery snapshot must be independent of SQLite sidecars.")


def _backup_name(current: Path, name: str) -> bool:
    return re.fullmatch(rf"{re.escape(current.stem)}\.pre-import-backup-[a-z0-9_]{{1,32}}\.sqlite", name) is not None


def _digest(path: Path) -> str:
    sha256 = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(_COPY_CHUNK_BYTES):
            sha256.update(chunk)
    return sha256.hexdigest()


def _sync_file(path: Path) -> None:
    with path.open("rb+") as stream:
        os.fsync(stream.fileno())


def _sync_directory(path: Path) -> None:
    if os.name == "nt":
        # MoveFileExW with WRITE_THROUGH handles directory-entry durability.
        return
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _replace_and_sync(source: Path, target: Path) -> None:
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        move = ctypes.WinDLL("kernel32", use_last_error=True).MoveFileExW
        move.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD)
        move.restype = wintypes.BOOL
        if not move(str(source), str(target), 0x1 | 0x8):  # REPLACE_EXISTING | WRITE_THROUGH
            raise ctypes.WinError(ctypes.get_last_error())
    else:
        os.replace(source, target)
        _sync_directory(target.parent)


def _temporary(current: Path, purpose: str) -> Path:
    descriptor, filename = tempfile.mkstemp(prefix=f".{current.name}.{purpose}-", dir=current.parent)
    os.close(descriptor)
    return Path(filename)


def _read_marker(current: Path) -> dict | None:
    marker = _marker(current)
    if not _regular_file(marker, missing_ok=True):
        return None
    try:
        with marker.open("rb") as stream:
            raw = stream.read(_MARKER_LIMIT + 1)
        if len(raw) > _MARKER_LIMIT:
            raise ValueError("Recovery record exceeds the allowed size")
        record = json.loads(raw)
        if not isinstance(record, dict) or set(record) != {"version", "database", "backup", "sha256"}:
            raise ValueError("Invalid recovery record")
        version = record["version"]
        if type(version) is not int or version not in (1, 2) or record["database"] != current.name:
            raise ValueError("Recovery record belongs to a different database")
        name, digest = record["backup"], record["sha256"]
        if version == 1 and name is None and digest is None:
            return record
        if not isinstance(name, str) or not _backup_name(current, name):
            raise ValueError("Invalid recovery snapshot filename")
        if not isinstance(digest, str) or re.fullmatch(r"[a-f0-9]{64}", digest) is None:
            raise ValueError("Invalid recovery snapshot hash")
        return record
    except (UnicodeError, ValueError) as error:
        raise LibraryRecoveryError("Invalid library recovery record.") from error


def _backup_digest(current: Path, backup: Path, validate: SnapshotValidator) -> str:
    if backup.parent.resolve() != current.parent.resolve() or not _backup_name(current, backup.name):
        raise LibraryRecoveryError("The recovery snapshot must be a sibling created for this database.")
    _snapshot(backup)
    validate(backup)
    _sync_file(backup)
    return _digest(backup)


def _write_marker(current: Path, backup: Path | None, digest: str | None, outcome: RestoreOutcome) -> None:
    temporary = _temporary(current, "recovery-marker")
    try:
        with temporary.open("w", encoding="utf-8") as stream:
            json.dump(
                {
                    "version": outcome.value,
                    "database": current.name,
                    "backup": backup.name if backup else None,
                    "sha256": digest,
                },
                stream,
            )
            stream.flush()
            os.fsync(stream.fileno())
        _replace_and_sync(temporary, _marker(current))
    finally:
        temporary.unlink(missing_ok=True)


def arm_restore(current: Path, backup: Path | None, validate: SnapshotValidator) -> None:
    """Persist the rollback instruction before replacing the live database."""
    if _regular_file(_marker(current), missing_ok=True):
        raise LibraryRecoveryError("A previous library replacement requires recovery.")
    current_exists = _regular_file(current, missing_ok=True)
    if (backup is not None) != current_exists:
        raise LibraryRecoveryError("A live database requires an independent recovery snapshot.")
    if backup is None and any(_regular_file(sidecar, missing_ok=True) for sidecar in _sidecars(current)):
        raise LibraryRecoveryError("A missing database has unassociated SQLite sidecars.")
    digest = _backup_digest(current, backup, validate) if backup is not None else None
    _write_marker(current, backup, digest, RestoreOutcome.ROLLBACK)


def arm_external_restore(current: Path, selected: Path, validate: SnapshotValidator) -> Path:
    """Use a confirmed external backup to resume when the old rollback is unavailable."""
    _snapshot(selected)
    fd, filename = tempfile.mkstemp(
        prefix=f"{current.stem}.pre-import-backup-",
        suffix=".sqlite",
        dir=current.parent,
    )
    os.close(fd)
    redo_snapshot = Path(filename)
    try:
        shutil.copyfile(selected, redo_snapshot)
        digest = _backup_digest(current, redo_snapshot, validate)
        evidence = Path(tempfile.mkdtemp(prefix="restore-unresolved-", dir=current.parent))
        for path in (current, *_sidecars(current), _marker(current)):
            if _regular_file(path, missing_ok=True):
                saved = evidence / path.name
                shutil.copyfile(path, saved)
                _sync_file(saved)
        _sync_directory(evidence)
        _sync_directory(current.parent)
    except Exception:
        redo_snapshot.unlink(missing_ok=True)
        raise

    # Keep the original marker available in the evidence directory. The active
    # record now points to a verified independent copy of the selected backup.
    # Once publication begins, retain the copy even if marker fsync fails.
    _write_marker(current, redo_snapshot, digest, RestoreOutcome.EXTERNAL)
    return redo_snapshot


def replace_restore_database(current: Path, candidate: Path) -> None:
    """Install a staged snapshot with no SQLite connections to the old library."""
    if _read_marker(current) is None:
        raise LibraryRecoveryError("Library replacement requires an armed recovery record.")
    if (
        candidate.parent.resolve() != current.parent.resolve()
        or candidate.resolve() == current.resolve()
        or candidate.name == _marker(current).name
        or _backup_name(current, candidate.name)
    ):
        raise LibraryRecoveryError("The candidate must be an independent sibling file.")
    _snapshot(candidate)
    _regular_file(current, missing_ok=True)
    active_sidecars = [sidecar for sidecar in _sidecars(current) if _regular_file(sidecar, missing_ok=True)]
    _sync_file(candidate)
    for sidecar in active_sidecars:
        if os.name == "nt":
            # Persist the removal from the live name before installing a new main database.
            discarded = _temporary(current, "discarded-sidecar")
            try:
                _replace_and_sync(sidecar, discarded)
            finally:
                discarded.unlink(missing_ok=True)
        else:
            sidecar.unlink()
    _sync_directory(current.parent)
    _replace_and_sync(candidate, current)


def recover_interrupted_restore(current: Path, validate: SnapshotValidator) -> RestoreOutcome | None:
    """Restore a fresh copy while keeping the marker and original snapshot."""
    try:
        record = _read_marker(current)
    except LibraryRecoveryError as error:
        raise RollbackSnapshotUnavailable(str(error)) from error
    if record is None:
        return None
    outcome = RestoreOutcome(record["version"])
    if record["backup"] is None:
        if _regular_file(current, missing_ok=True) or any(
            _regular_file(sidecar, missing_ok=True) for sidecar in _sidecars(current)
        ):
            raise RollbackSnapshotUnavailable("The interrupted restore has no previous snapshot.")
        return outcome

    backup = current.with_name(record["backup"])
    temporary = _temporary(current, "recovery-copy")
    try:
        try:
            _snapshot(backup)
            source = backup.open("rb")
        except (OSError, LibraryRecoveryError) as error:
            raise RollbackSnapshotUnavailable("The recorded recovery snapshot is unavailable.") from error
        with source, temporary.open("wb") as destination:
            while True:
                try:
                    chunk = source.read(_COPY_CHUNK_BYTES)
                except OSError as error:
                    raise RollbackSnapshotUnavailable("The recorded recovery snapshot could not be read.") from error
                if not chunk:
                    break
                destination.write(chunk)
        if _digest(temporary) != record["sha256"]:
            raise RollbackSnapshotUnavailable("The recovery snapshot changed after it was recorded.")
        validate(temporary)
        replace_restore_database(current, temporary)
    finally:
        temporary.unlink(missing_ok=True)
    return outcome


def commit_restore(current: Path) -> None:
    """Finish recovery only after the installed database was reopened successfully."""
    record = _read_marker(current)
    if record is None:
        return
    _regular_file(current)
    _sync_file(current)
    wal = _sidecars(current)[0]
    if _regular_file(wal, missing_ok=True):
        _sync_file(wal)
    _sync_directory(current.parent)

    marker = _marker(current)
    if os.name == "nt":
        completed = _temporary(current, "recovery-completed")
        try:
            _replace_and_sync(marker, completed)
        finally:
            completed.unlink(missing_ok=True)
    else:
        marker.unlink()
        _sync_directory(current.parent)
    if record["version"] == RestoreOutcome.EXTERNAL:
        try:
            current.with_name(record["backup"]).unlink(missing_ok=True)
        except OSError:
            logger.warning("Could not remove the completed external restore snapshot", exc_info=True)
