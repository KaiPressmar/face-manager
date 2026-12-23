"""Canonical photo locations and read-time handling of symlink aliases.

A folder reachable through a symlink (``/var/run`` -> ``/run``) must not
become a second location for the same files. New locations are written under
the real folder. Locations stored earlier under an alias stay in the database,
but readers ignore them while the real location of the same photo exists.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from collections import defaultdict
from collections.abc import Iterable

from .filesystem_paths import filesystem_path, stored_path


def canonical_directory(directory: str) -> str:
    """Resolve symlinks of a directory path without requiring it to exist."""
    return stored_path(os.path.realpath(filesystem_path(directory)))


# Readers resolve the same few thousand folders again and again (folder tree,
# rename candidates). Resolving a folder costs one lstat per path component,
# so read-time alias detection shares one short-lived memo. A symlink that
# changes is picked up after the TTL; writers always resolve afresh.
CANONICAL_MEMO_TTL_SECONDS = 120.0
_CANONICAL_MEMO_MAX = 50_000
_canonical_memo: dict[str, tuple[float, str]] = {}
_canonical_memo_lock = threading.Lock()


def clear_canonical_directory_memo() -> None:
    with _canonical_memo_lock:
        _canonical_memo.clear()


def memoized_canonical_directory(directory: str) -> str:
    """Like ``canonical_directory`` for read paths: answers repeat within the TTL."""
    now = time.monotonic()
    with _canonical_memo_lock:
        hit = _canonical_memo.get(directory)
    if hit is not None and hit[0] > now:
        return hit[1]
    resolved = _resolve_below_memoized_parent(directory)
    with _canonical_memo_lock:
        if len(_canonical_memo) >= _CANONICAL_MEMO_MAX:
            _canonical_memo.clear()
        _canonical_memo[directory] = (now + CANONICAL_MEMO_TTL_SECONDS, resolved)
    return resolved


def _resolve_below_memoized_parent(directory: str) -> str:
    """Resolve a folder from its already resolved parent: one lstat instead of one per component.

    Siblings share their parents, so thousands of folders cost little more than
    their count. A folder that is itself a link, a path that is not absolute
    and every non-POSIX path take the full resolution.
    """
    parent, name = os.path.split(directory)
    if os.name == "nt" or not os.path.isabs(directory) or not parent or parent == directory or name in ("", ".", ".."):
        return canonical_directory(directory)
    candidate = os.path.join(memoized_canonical_directory(parent), name)
    if os.path.islink(filesystem_path(candidate)):
        return canonical_directory(directory)
    return candidate


def canonical_location_path(path: str, *, memoized: bool = False) -> str:
    """Return the path with symlinked folders resolved.

    The file name itself is kept. A symlinked file is a different directory
    entry the user chose, not a folder alias.
    """
    directory, name = os.path.split(os.fspath(path))
    if not directory:
        return path
    resolve = memoized_canonical_directory if memoized else canonical_directory
    return os.path.join(resolve(directory), name)


def canonical_source_path(path: str) -> str:
    """Resolve symlinks of a whole import folder, as typed by the user."""
    return stored_path(os.path.realpath(filesystem_path(os.path.abspath(path))))


def rebase_paths(folder, paths: Iterable) -> list:
    """Move scanned paths from an aliased import folder below its real folder.

    The scan walks ``folder`` without following directory symlinks, so every
    path is ``folder`` plus a relative part that contains no alias.
    """
    paths = list(paths)
    folder_text = os.path.normpath(os.fspath(folder))
    real_folder = canonical_directory(folder_text)
    if os.path.normcase(real_folder) == os.path.normcase(folder_text):
        return paths
    rebased = []
    for path in paths:
        try:
            relative = os.path.relpath(os.fspath(path), folder_text)
        except ValueError:
            rebased.append(path)
            continue
        if relative == os.pardir or relative.startswith(os.pardir + os.sep):
            rebased.append(path)
            continue
        rebased.append(type(path)(os.path.join(real_folder, relative)))
    return rebased


def _key(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def alias_location_winners(
    locations: Iterable[tuple[int, int, str]],
    *,
    memoized: bool = False,
) -> dict[int, int]:
    """Map each alias location id to the id of the location it repeats.

    ``locations`` holds ``(location_id, image_id, path)``. Only photos with
    several locations need path resolution. Locations that resolve to the same
    real path count as one; the one stored under the real path wins, then the
    lowest id. Distinct real locations (copies of a photo) are all kept.
    ``memoized`` lets read paths reuse recently resolved folders; anything
    that removes rows must resolve afresh.
    """
    by_image = defaultdict(list)
    for location_id, image_id, path in locations:
        by_image[image_id].append((location_id, path))
    winners: dict[int, int] = {}
    for entries in by_image.values():
        if len(entries) < 2:
            continue
        groups = defaultdict(list)
        for location_id, path in entries:
            groups[_key(canonical_location_path(path, memoized=memoized))].append((location_id, path))
        for key, group in groups.items():
            if len(group) < 2:
                continue
            winner = min(
                group,
                key=lambda entry: (_key(entry[1]) != key, entry[0]),
            )[0]
            winners.update((location_id, winner) for location_id, _ in group if location_id != winner)
    return winners


def alias_location_ids(locations: Iterable[tuple[int, int, str]], *, memoized: bool = True) -> set[int]:
    """Return ids of locations that merely repeat another location of the photo (read paths)."""
    return set(alias_location_winners(locations, memoized=memoized))


def load_alias_location_ids(conn: sqlite3.Connection, *, memoized: bool = True) -> set[int]:
    """Find alias duplicate locations in the library (read paths)."""
    return set(load_alias_location_winners(conn, memoized=memoized))


def load_alias_location_winners(conn: sqlite3.Connection, *, memoized: bool = False) -> dict[int, int]:
    """Find alias duplicate locations in the library with the location they repeat."""
    rows = conn.execute(
        """
        SELECT id, image_id, path
        FROM image_location
        WHERE image_id IN (
            SELECT image_id FROM image_location GROUP BY image_id HAVING COUNT(*) > 1
        )
        """
    )
    return alias_location_winners(((row[0], row[1], row[2]) for row in rows), memoized=memoized)
