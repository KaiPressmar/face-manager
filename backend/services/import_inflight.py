"""Trace a crash during photo analysis back to the photo that caused it.

Before an import decodes and analyzes a photo, it records an in-flight
marker. The marker disappears once that photo is finished, whether it
succeeded or failed with an ordinary error, and also when the import pauses,
is cancelled or the app shuts down. A marker that is still present at the next
start therefore means the process died while handling that photo. Each such
death raises the photo's crash count. From ``CRASH_SKIP_THRESHOLD`` crashes on,
imports skip the photo until the person explicitly checks it again.
"""

from __future__ import annotations

import logging
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable

from .filesystem_paths import stored_path

logger = logging.getLogger("face_manager.import_inflight")

ANALYSIS_INTERRUPTED = "analysis_interrupted"
CRASH_SKIP_THRESHOLD = 2


class AnalysisInterrupted(Exception):
    """Earlier analyses of this photo ended the application repeatedly."""


@dataclass
class InflightMarker:
    """One photo that an import is currently decoding or analyzing."""

    id: int
    path: str
    cleared: bool = False


def crash_key(path) -> str:
    """Return the stable key under which crashes of a photo path are counted."""
    return os.path.normpath(stored_path(path))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def open_marker_connection(connection_factory) -> sqlite3.Connection:
    """Open a connection whose marker commits survive a process crash cheaply.

    In WAL mode ``synchronous = NORMAL`` keeps every commit across a process
    crash and skips the per-commit fsync. A power loss can lose a marker,
    which only loses one crash count.
    """
    connection = connection_factory()
    try:
        connection.execute("PRAGMA synchronous = NORMAL")
    except BaseException:
        connection.close()
        raise
    return connection


def crash_count(connection, path: str) -> int:
    """Return how often the process died while analyzing this photo."""
    try:
        row = connection.execute("SELECT crash_count FROM import_crash WHERE path = ?", (crash_key(path),)).fetchone()
    except sqlite3.OperationalError:
        # A library without the table has never recorded a crash.
        return 0
    return int(row[0]) if row is not None else 0


def mark(connection, path: str, job_id: str | None) -> InflightMarker | None:
    """Persist an in-flight marker on a dedicated connection.

    Returns ``None`` when the marker cannot be written. The import then
    continues unprotected rather than failing the photo.
    """
    key = crash_key(path)
    try:
        cursor = connection.execute(
            "INSERT INTO import_inflight(path, job_id, started_at) VALUES (?, ?, ?)",
            (key, job_id, _now()),
        )
        connection.commit()
    except sqlite3.Error:
        connection.rollback()
        logger.warning("Could not record the photo under analysis: %s", key, exc_info=True)
        return None
    return InflightMarker(int(cursor.lastrowid), key)


def clear_in_transaction(cursor, marker: InflightMarker | None) -> None:
    """Remove a marker inside the caller's photo transaction.

    A finished analysis also forgets earlier crashes of the photo. The caller
    sets ``marker.cleared`` once that transaction has committed.
    """
    if marker is None:
        return
    cursor.execute("DELETE FROM import_inflight WHERE id = ?", (marker.id,))
    cursor.execute("DELETE FROM import_crash WHERE path = ?", (marker.path,))


def clear(connection, marker: InflightMarker | None) -> bool:
    """Remove a marker whose photo ended without a committed result."""
    if marker is None or marker.cleared:
        return True
    try:
        connection.execute("DELETE FROM import_inflight WHERE id = ?", (marker.id,))
        connection.commit()
    except sqlite3.Error:
        connection.rollback()
        logger.warning("Could not clear the marker of %s", marker.path, exc_info=True)
        return False
    marker.cleared = True
    return True


def _has_tables(connection) -> bool:
    return (
        connection.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name IN ('import_inflight', 'import_crash')"
        ).fetchone()[0]
        == 2
    )


def recover_interrupted_analysis(connection) -> list[str]:
    """Count each leftover marker as one crash of its photo, then remove it.

    Call this at startup before any import runs. The caller commits.
    """
    if not _has_tables(connection):
        return []
    paths = [row[0] for row in connection.execute("SELECT DISTINCT path FROM import_inflight ORDER BY path")]
    stamp = _now()
    for path in paths:
        connection.execute(
            """
            INSERT INTO import_crash(path, crash_count, last_crash_at) VALUES (?, 1, ?)
            ON CONFLICT(path) DO UPDATE SET
                crash_count = crash_count + 1, last_crash_at = excluded.last_crash_at
            """,
            (path, stamp),
        )
    connection.execute("DELETE FROM import_inflight")
    for path in paths:
        logger.warning("Face Manager stopped unexpectedly while analyzing %s", path)
    return paths


def discard_markers(connection) -> None:
    """Drop markers that do not describe a crash, such as those in a restored backup.

    The caller commits.
    """
    if _has_tables(connection):
        connection.execute("DELETE FROM import_inflight")


def reset_crash_counts(connection, paths: Iterable[str]) -> None:
    """Forget earlier crashes of photos the person asked to check again.

    The caller commits.
    """
    keys = sorted({crash_key(path) for path in paths})
    if keys and _has_tables(connection):
        connection.executemany("DELETE FROM import_crash WHERE path = ?", [(key,) for key in keys])
