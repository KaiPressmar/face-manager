"""Scope validation for the existing image path cleanup worker."""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass, replace

from ..db.schema import get_conn
from .filesystem_paths import filesystem_path, stored_path
from .folder_exclusions import absolute_folder, normalize_relative_folder
from .source_availability import load_photo_source_expectation, probe_photo_source
from .source_reconciliation import path_key, root_contains
from .source_retry_scope import photo_location_scope


@dataclass(frozen=True)
class FolderCleanupEvidence:
    root_identity: tuple[int, int]
    root_mount: str | None
    protected_mounts: tuple[str, ...]


def _is_direct_directory(info: os.stat_result) -> bool:
    reparse = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    return stat.S_ISDIR(info.st_mode) and not reparse


@dataclass(frozen=True)
class FolderCleanupScope:
    source_id: str
    library_id: str
    relative_path: str
    root: str
    revision: int

    @classmethod
    def resolve(cls, source_id: str, library_id: str, relative_path: str) -> FolderCleanupScope:
        relative = normalize_relative_folder(relative_path) if relative_path else ""
        conn = get_conn()
        try:
            row = cls._read_source(conn, source_id)
        finally:
            conn.close()
        if row is None:
            raise LookupError("Der Bilderordner wurde entfernt.")
        if row["pending_path"] is not None:
            raise ValueError("Übernimm oder verwirf zuerst die Vorschau des neuen Speicherorts.")
        return cls(source_id, library_id, relative, row["folder_path"], row["revision"])

    @property
    def path(self) -> str:
        return absolute_folder(self.root, self.relative_path) if self.relative_path else self.root

    @staticmethod
    def _read_source(conn, source_id):
        return conn.execute(
            "SELECT folder_path, revision, pending_path FROM import_source WHERE id = ?",
            (source_id,),
        ).fetchone()

    def is_current(self, conn) -> bool:
        row = self._read_source(conn, self.source_id)
        return row is not None and tuple(row) == (self.root, self.revision, None)

    def public(self) -> dict:
        return {"source_id": self.source_id, "library_id": self.library_id, "relative_path": self.relative_path}

    def scan_rows(self, conn, last_id: int, limit: int):
        predicate, bounds = photo_location_scope(self.path)
        return conn.execute(
            f"""SELECT id, path FROM image_location location WHERE {predicate}
                AND id > ? ORDER BY id LIMIT ?""",
            (*bounds, last_id, limit),
        ).fetchall()

    def probe(self, conn, stop) -> FolderCleanupEvidence:
        expectation = load_photo_source_expectation(conn, self.root)
        root_mounts = tuple(mount for mount in expectation.known_mounts if root_contains(mount, self.root))
        probe = probe_photo_source(
            self.root, expected=replace(expectation, known_mounts=root_mounts), stop=stop, require_mountinfo=True
        )
        if not probe.available or probe.root_identity is None:
            reason = probe.reason or "Der Bilderordner ist nicht erreichbar."
            raise ValueError(f"{reason.rstrip('.')}. Prüfe den Speicherort und versuche es erneut.")
        physical_root = stored_path(os.path.realpath(filesystem_path(self.root)))
        if path_key(self.root) != path_key(physical_root):
            raise ValueError("Dieser Bilderordner führt über eine Verknüpfung. Prüfe den tatsächlichen Speicherort.")
        protected_mounts = tuple(
            sorted(
                {
                    mount
                    for mount in (*expectation.known_mounts, *probe.observed_mounts)
                    if root_contains(self.root, mount)
                    and path_key(mount) != path_key(self.root)
                    and (root_contains(mount, self.path) or root_contains(self.path, mount))
                }
            )
        )
        return FolderCleanupEvidence(probe.root_identity, probe.mountpoint, protected_mounts)

    def may_remove_path(self, path: str, expected_device: int | None, evidence: FolderCleanupEvidence) -> bool:
        """Check each path component without traversing links or independent mounts."""
        if not root_contains(self.path, path):
            return False
        device, _ = evidence.root_identity
        if expected_device is not None and device != expected_device:
            return False
        if any(root_contains(mount, path) for mount in evidence.protected_mounts):
            return False
        if expected_device is None and stored_path(path).replace("\\", "/").startswith(
            ("//", "/mnt/", "/media/", "/run/media/"),
        ):
            return False
        try:
            anchor = os.lstat(filesystem_path(self.root))
        except OSError:
            return False
        if not _is_direct_directory(anchor) or (anchor.st_dev, anchor.st_ino) != evidence.root_identity:
            return False

        parent = self.root
        parts = os.path.relpath(path, self.root).split(os.sep)
        for part in parts[:-1]:
            parent = os.path.join(parent, part)
            try:
                info = os.lstat(filesystem_path(parent))
            except FileNotFoundError:
                # The last reachable directory is on the verified root, and
                # no missing descendant can be behind a protected mount/link.
                return True
            except OSError:
                return False
            if not _is_direct_directory(info) or info.st_dev != device:
                return False
        try:
            os.lstat(filesystem_path(os.path.join(parent, parts[-1])))
        except FileNotFoundError:
            return True
        except OSError:
            return False
        return False
