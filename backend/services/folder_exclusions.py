"""Source-relative import exclusions shared by inventory and the import worker."""

import json
import ntpath
import os
from dataclasses import replace

from .location_aliases import canonical_source_path


def normalize_relative_folder(path: str) -> str:
    """Validate a relative directory without requiring it to exist."""
    relative = path.replace(os.sep, "/")
    parts = relative.split("/")
    if (
        not path.strip()
        or "\0" in path
        or ntpath.splitdrive(path)[0]
        or path.startswith("\\")
        or any(part in {"", ".", ".."} for part in parts)
    ):
        raise ValueError("Gib einen Unterordner innerhalb des Bilderordners an, etwa Jahr/Urlaub.")
    if os.name == "nt" and any(part.rstrip(" .") != part or ":" in part for part in parts):
        raise ValueError("Der Unterordner enthält einen ungültigen Windows-Pfad.")
    return relative


def _key(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def absolute_folder(root: str, relative: str) -> str:
    return os.path.join(root, *relative.split("/"))


class FolderExclusions:
    def __init__(self, paths=()):
        self._paths = frozenset(_key(path) for path in paths)

    @classmethod
    def load(cls, conn, *, projection: tuple[str, str] | None = None):
        # Source availability also probes paths before a library is opened.
        if not any(row[1] == "excluded_folders" for row in conn.execute("PRAGMA table_info(import_source)")):
            return cls()
        paths = []
        for source_id, root, excluded in conn.execute(
            "SELECT id, folder_path, excluded_folders FROM import_source WHERE excluded_folders != '[]'"
        ):
            for relative in json.loads(excluded):
                paths.append(absolute_folder(root, relative))
                if projection is not None and projection[0] == source_id:
                    paths.append(absolute_folder(projection[1], relative))
        return cls(paths)

    def __bool__(self) -> bool:
        return bool(self._paths)

    def contains(self, path: str) -> bool:
        if not self._paths:
            return False
        path = _key(path)
        while True:
            if path in self._paths:
                return True
            parent = os.path.dirname(path)
            if parent == path:
                return False
            path = parent

    def at_root(self, root: str):
        """Check both spellings when a direct import opens a folder through an alias."""
        if not self:
            return self.contains
        actual = canonical_source_path(root)
        if _key(root) == _key(actual):
            return self.contains

        def contains(path: str) -> bool:
            if self.contains(path):
                return True
            try:
                relative = os.path.relpath(path, root)
            except ValueError:  # Paths on separate Windows volumes.
                return False
            if relative == os.pardir or relative.startswith(os.pardir + os.sep):
                return False
            return self.contains(os.path.join(actual, relative))

        return contains


def without_excluded_expectations(expectation, excluded):
    """A missing excluded mount or witness must not block included siblings."""
    return replace(
        expectation,
        known_mounts=tuple(path for path in expectation.known_mounts if not excluded(path)),
        witnesses=tuple(witness for witness in expectation.witnesses if not excluded(witness.path)),
    )
