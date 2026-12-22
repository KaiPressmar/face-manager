"""Classify known photo roots without assuming a readable mountpoint is online."""

from __future__ import annotations

import os
import re
import sqlite3
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event

from .filesystem_paths import filesystem_path
from .photo_identity import matches_file_identity, open_registered_photo
from .source_retry_scope import photo_location_scope

SOURCE_WITNESS_LIMIT = 48
_WITNESS_HASH_LIMIT = 12
_WITNESS_BYTES = 64 * 1024 * 1024
_REMOVABLE_PREFIXES = ("/media/", "/run/media/", "/mnt/")


@dataclass(frozen=True)
class SourceWitness:
    path: str
    digest: str | None
    device: int | None


@dataclass(frozen=True)
class VerifiedSourcePhoto:
    path: str
    identity: tuple[int, int, int, int, int]


@dataclass(frozen=True)
class SourceExpectation:
    root_identity: tuple[int, int] | None = None
    mountpoint: str | None = None
    witnesses: tuple[SourceWitness, ...] = ()
    known_mounts: tuple[str, ...] = ()
    verified_photo: VerifiedSourcePhoto | None = None


@dataclass(frozen=True)
class PhotoSourceProbe:
    available: bool
    root_identity: tuple[int, int] | None = None
    mountpoint: str | None = None
    reason: str | None = None
    error: OSError | None = field(default=None, compare=False, repr=False)
    observed_mounts: tuple[str, ...] = ()
    verified_original: bool = False


def _key(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def _contains(root: str, path: str) -> bool:
    try:
        return os.path.commonpath((_key(root), _key(path))) == _key(root)
    except ValueError:
        return False


def library_uses_photo_source(conn: sqlite3.Connection, root: str) -> bool:
    scope, bounds = photo_location_scope(root)
    registered, has_photos = conn.execute(
        f"""SELECT EXISTS (SELECT 1 FROM import_source WHERE folder_path = ?),
                   EXISTS (SELECT 1 FROM image_location location WHERE {scope})""",
        (root, *bounds),
    ).fetchone()
    return bool(registered or has_photos)


def _mount_has_registered_paths(conn: sqlite3.Connection, mount: str) -> bool:
    scope, bounds = photo_location_scope(mount)
    collation = "NOCASE" if os.name == "nt" else "BINARY"
    return bool(
        conn.execute(
            f"""SELECT EXISTS (SELECT 1 FROM image_location location WHERE {scope})
                OR EXISTS (SELECT 1 FROM import_source WHERE folder_path = ?
                           OR (folder_path COLLATE {collation} >= ? AND folder_path COLLATE {collation} < ?))""",
            (*bounds, mount, *bounds),
        ).fetchone()[0]
    )


def load_photo_source_expectation(
    conn: sqlite3.Connection,
    root: str | Path,
    *,
    for_monitor: bool = False,
    verified_photo: VerifiedSourcePhoto | None = None,
) -> SourceExpectation:
    """Read managed mount evidence and a bounded sample of registered files."""
    root_path = Path(root)
    identity = None
    mountpoint = None
    fields = {row[1] for row in conn.execute("PRAGMA table_info(import_source)")}
    if {"device", "inode"} <= fields:
        mount_field = "mountpoint" if "mountpoint" in fields else "NULL"
        for candidate in (root_path, *root_path.parents):
            source = conn.execute(
                f"SELECT device, inode, {mount_field} FROM import_source WHERE folder_path = ?",
                (str(candidate),),
            ).fetchone()
            if source is not None and (source[0] is not None or source[2] is not None):
                if candidate == root_path and source[0] is not None and source[1] is not None:
                    identity = int(source[0]), int(source[1])
                mountpoint = source[2]
                break
    known_mounts = ()
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'photo_source_mount'").fetchone():
        known_mounts = tuple(
            mount
            for (mount,) in conn.execute("SELECT path FROM photo_source_mount")
            if _contains(mount, root)
            or (_contains(root, mount) and (not for_monitor or _mount_has_registered_paths(conn, mount)))
        )
    if not (
        for_monitor
        and verified_photo is not None
        and _contains(root, verified_photo.path)
        and conn.execute("SELECT 1 FROM image_location WHERE path = ?", (verified_photo.path,)).fetchone()
    ):
        verified_photo = None
    locations = {row[1] for row in conn.execute("PRAGMA table_info(image_location)")}
    if not {"file_device", "content_hash"} <= locations:
        return SourceExpectation(identity, mountpoint, known_mounts=known_mounts, verified_photo=verified_photo)
    prefix = str(root_path).rstrip(os.sep) + os.sep
    end = prefix[:-1] + chr(ord(os.sep) + 1)
    witnesses = tuple(
        SourceWitness(*row)
        for row in conn.execute(
            """SELECT l.path, COALESCE(l.content_hash, i.content_hash), l.file_device
           FROM image_location l JOIN image i ON i.id = l.image_id
           WHERE l.path >= ? AND l.path < ? AND i.processed_at IS NOT NULL
           ORDER BY l.path LIMIT ?""",
            (prefix, end, SOURCE_WITNESS_LIMIT),
        )
    )
    return SourceExpectation(identity, mountpoint, witnesses, known_mounts, verified_photo)


def _linux_mountpoints() -> set[str] | None:
    if not sys.platform.startswith("linux"):
        return None
    try:
        with open("/proc/self/mountinfo", encoding="utf-8", errors="surrogateescape") as source:
            return {
                re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), mount)
                for line in source
                if len(parts := line.split()) >= 6
                if (mount := parts[4]) != "/"
            }
    except OSError:
        return None


def remember_source_mounts(conn: sqlite3.Connection, mounts: tuple[str, ...]) -> None:
    if mounts:
        conn.executemany("INSERT OR IGNORE INTO photo_source_mount(path) VALUES (?)", ((path,) for path in mounts))


def missing_source_mount(known_mounts: tuple[str, ...], current: set[str] | None = None) -> str | None:
    if not known_mounts or (current is None and not sys.platform.startswith("linux")):
        return None
    current = _linux_mountpoints() if current is None else current
    return next((mount for mount in known_mounts if current is None or mount not in current), None)


def _same_source_path(resolved_root: str, resolved_photo: str, mounts: set[str] | None) -> bool:
    # An independently mounted child cannot prove its containing source returned.
    return _contains(resolved_root, resolved_photo) and not any(
        mount != resolved_root and _contains(resolved_root, mount) and _contains(mount, resolved_photo)
        for mount in mounts or ()
    )


def _verified_witness(
    resolved_root: str,
    witnesses: tuple[SourceWitness, ...],
    stop: Event | None,
    mounts: set[str] | None,
) -> bool:
    remaining = _WITNESS_BYTES
    hashes = 0
    for witness in witnesses[:SOURCE_WITNESS_LIMIT]:
        if stop is not None and stop.is_set():
            return False
        if not witness.digest:
            continue
        path = filesystem_path(witness.path)
        resolved_photo = os.path.realpath(path)
        if not _same_source_path(resolved_root, resolved_photo, mounts):
            continue
        try:
            info = os.stat(path)
            if not stat.S_ISREG(info.st_mode) or info.st_size > remaining:
                continue
            if hashes == _WITNESS_HASH_LIMIT:
                break
            hashes += 1
            remaining -= info.st_size
            stream, _ = open_registered_photo(witness.path, witness.digest, None)
            stream.close()
        except OSError:
            continue
        if os.path.realpath(path) == resolved_photo:
            return True
    return False


def _matches_verified_photo(
    root: str,
    resolved_root: str,
    photo: VerifiedSourcePhoto | None,
    mounts: set[str] | None,
) -> bool:
    if photo is None or not _contains(root, photo.path):
        return False
    path = filesystem_path(photo.path)
    resolved_photo = os.path.realpath(path)
    if not _same_source_path(resolved_root, resolved_photo, mounts):
        return False
    try:
        return matches_file_identity(path, photo.identity) and os.path.realpath(path) == resolved_photo
    except OSError:
        return False


def probe_photo_source(
    root: str | Path,
    *,
    expected: SourceExpectation | None = None,
    stop: Event | None = None,
    require_mountinfo: bool = False,
) -> PhotoSourceProbe:
    """A changed mount is accepted only with original-byte evidence."""
    root = os.fspath(root)
    filesystem_root = filesystem_path(root)
    expected = expected or SourceExpectation()
    mounts = _linux_mountpoints()
    protected = next(iter(expected.known_mounts), expected.mountpoint)
    if (protected or require_mountinfo) and mounts is None and sys.platform.startswith("linux"):
        return PhotoSourceProbe(
            False, mountpoint=protected, reason="Eingehängte Datenträger konnten nicht geprüft werden."
        )
    missing = missing_source_mount(expected.known_mounts, mounts)
    if missing:
        return PhotoSourceProbe(
            False, mountpoint=missing, reason="Ein Datenträger des Bilderordners ist nicht eingehängt."
        )
    if expected.mountpoint and mounts is not None and expected.mountpoint not in mounts:
        return PhotoSourceProbe(False, mountpoint=expected.mountpoint, reason="Der Datenträger ist nicht eingehängt.")
    try:
        info = os.stat(filesystem_root)
        if not stat.S_ISDIR(info.st_mode):
            raise NotADirectoryError(root)
        with os.scandir(filesystem_root) as entries:
            next(entries, None)
    except OSError as error:
        return PhotoSourceProbe(
            False, mountpoint=expected.mountpoint, reason="Der Bilderordner ist nicht erreichbar", error=error
        )

    identity = info.st_dev, info.st_ino
    resolved = os.path.realpath(filesystem_root) if mounts is not None else root
    mountpoint = max((mount for mount in mounts or () if _contains(mount, resolved)), key=len, default=None)
    if expected.mountpoint and mounts is not None and not _contains(expected.mountpoint, resolved):
        return PhotoSourceProbe(
            False, identity, expected.mountpoint, "Der Speicherort liegt nicht mehr auf dem Datenträger."
        )

    devices = {witness.device for witness in expected.witnesses if witness.device is not None}
    changed = (
        identity != expected.root_identity
        if expected.root_identity is not None
        else bool(devices and info.st_dev not in devices)
    )
    legacy_removable = (
        mounts is not None
        and mountpoint is None
        and expected.witnesses
        and expected.root_identity is None
        and not devices
        and resolved.startswith(_REMOVABLE_PREFIXES)
    )
    verified_original = False
    if changed or legacy_removable:
        resolved_root = resolved if mounts is not None else os.path.realpath(filesystem_root)
        verified_original = (stop is None or not stop.is_set()) and _matches_verified_photo(
            root,
            resolved_root,
            expected.verified_photo,
            mounts,
        )
        if not verified_original and not _verified_witness(resolved_root, expected.witnesses, stop, mounts):
            return PhotoSourceProbe(
                False,
                identity,
                expected.mountpoint or mountpoint,
                "Der Datenträger oder Bilderordner hat sich geändert.",
            )
        try:
            current = os.stat(filesystem_root)
            if (current.st_dev, current.st_ino) != identity or os.path.realpath(filesystem_root) != resolved_root:
                raise OSError("Source changed during verification")
        except OSError:
            return PhotoSourceProbe(
                False,
                mountpoint=expected.mountpoint or mountpoint,
                reason="Der Datenträger wurde während der Prüfung getrennt oder ersetzt.",
            )
    observed = tuple(sorted(mount for mount in mounts or () if _contains(resolved, mount) or mount == mountpoint))
    return PhotoSourceProbe(True, identity, mountpoint, observed_mounts=observed, verified_original=verified_original)
