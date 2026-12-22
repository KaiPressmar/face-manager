"""Merge image locations that only repeat another location through a symlink.

A folder imported once as ``/run/media/x`` and once as ``/var/run/media/x``
leaves two ``image_location`` rows for every photo. Readers already hide the
alias row (``location_aliases``); this module removes it for good. The row
under the real path wins, so faces, clusters, albums and favorites (all keyed
by ``image_id``) stay untouched.

Photos are skipped, never forced, when removing a row could harm other data:

* a rename is in flight (rename intent or quarantine row exists), or
* shared sync recorded provenance for one of its faces. Its invalidation
  triggers fire on ``image_location`` deletes and ``image.path`` updates and
  would wipe that provenance for every face of the photo.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from .location_aliases import alias_location_winners, load_alias_location_ids

logger = logging.getLogger("face_manager.location_alias_merge")

_BATCH_IMAGES = 100
_SHARED_SYNC_FACE_TABLES = (
    "shared_sync_auto_observation",
    "shared_sync_face_receipt",
    "shared_sync_confirmed_head",
    "shared_sync_face_resolution",
)
_EXAMPLE_LIMIT = 5


@dataclass(frozen=True)
class _Merge:
    image_id: int
    alias_id: int
    alias_path: str
    winner_path: str
    winner_directory: str
    winner_filename: str


def _existing_tables(conn: sqlite3.Connection, names: Iterable[str]) -> list[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    present = {row[0] for row in rows}
    return [name for name in names if name in present]


def _protected_images(conn: sqlite3.Connection, image_ids: list[int]) -> set[int]:
    """Return photos that must keep their locations (rename or shared sync)."""
    if not image_ids:
        return set()
    marks = ",".join("?" * len(image_ids))
    protected: set[int] = set()
    for table in _existing_tables(conn, ("image_rename_intent", "image_rename_quarantine")):
        protected.update(
            row[0]
            for row in conn.execute(
                f"SELECT DISTINCT image_id FROM {table} WHERE image_id IN ({marks})",
                image_ids,
            )
        )
    for table in _existing_tables(conn, _SHARED_SYNC_FACE_TABLES):
        protected.update(
            row[0]
            for row in conn.execute(
                f"""SELECT DISTINCT face.image_id FROM face
                    JOIN {table} AS provenance ON provenance.face_id = face.id
                    WHERE face.image_id IN ({marks})""",
                image_ids,
            )
        )
    return protected


def _merges_for_images(conn: sqlite3.Connection, image_ids: list[int]) -> list[_Merge]:
    """Plan the alias removals of the given photos from the current rows."""
    marks = ",".join("?" * len(image_ids))
    rows = conn.execute(
        f"""SELECT id, image_id, path, directory, filename FROM image_location
            WHERE image_id IN ({marks}) ORDER BY id""",
        image_ids,
    ).fetchall()
    winners = alias_location_winners((row[0], row[1], row[2]) for row in rows)
    by_id = {row[0]: row for row in rows}
    return [
        _Merge(row[1], row[0], row[2], by_id[winners[row[0]]][2], by_id[winners[row[0]]][3], by_id[winners[row[0]]][4])
        for row in rows
        if row[0] in winners
    ]


def _candidate_image_ids(conn: sqlite3.Connection) -> list[int]:
    """Photos whose locations contain at least one alias duplicate."""
    ids = load_alias_location_ids(conn)
    if not ids:
        return []
    owners: set[int] = set()
    ordered = sorted(ids)
    for start in range(0, len(ordered), 500):
        chunk = ordered[start : start + 500]
        owners.update(
            row[0]
            for row in conn.execute(
                f"SELECT DISTINCT image_id FROM image_location WHERE id IN ({','.join('?' * len(chunk))})",
                chunk,
            )
        )
    return sorted(owners)


def preview_alias_merge(conn: sqlite3.Connection, *, example_limit: int = _EXAMPLE_LIMIT) -> dict:
    """Describe what ``merge_alias_locations`` would remove, without writing."""
    locations = 0
    photos = 0
    skipped = 0
    examples: list[dict] = []
    image_ids = _candidate_image_ids(conn)
    for start in range(0, len(image_ids), _BATCH_IMAGES):
        chunk = image_ids[start : start + _BATCH_IMAGES]
        protected = _protected_images(conn, chunk)
        merges = [merge for merge in _merges_for_images(conn, chunk) if merge.image_id not in protected]
        skipped += len(protected)
        locations += len(merges)
        photos += len({merge.image_id for merge in merges})
        for merge in merges:
            if len(examples) < example_limit:
                examples.append({"alias": merge.alias_path, "path": merge.winner_path})
    return {"locations": locations, "photos": photos, "skipped_photos": skipped, "examples": examples}


def merge_alias_locations(
    conn: sqlite3.Connection,
    *,
    should_stop: Callable[[], bool] | None = None,
) -> int:
    """Delete alias duplicate locations. Return how many rows were removed.

    Idempotent. Photos whose only locations are aliases of each other keep
    the lowest id; photos with distinct real copies keep all of them. If the
    photo's own ``image.path`` pointed at a removed alias it moves to the
    surviving real location.
    """
    removed = 0
    skipped = 0
    image_ids = _candidate_image_ids(conn)
    for start in range(0, len(image_ids), _BATCH_IMAGES):
        if should_stop is not None and should_stop():
            break
        chunk = image_ids[start : start + _BATCH_IMAGES]
        conn.execute("BEGIN IMMEDIATE")
        try:
            # Re-read inside the writer slot: imports or renames may have run.
            protected = _protected_images(conn, chunk)
            skipped += len(protected)
            merges = [merge for merge in _merges_for_images(conn, chunk) if merge.image_id not in protected]
            for merge in merges:
                conn.execute("DELETE FROM image_location WHERE id = ?", (merge.alias_id,))
                conn.execute(
                    """UPDATE image SET path = ?, directory = ?, filename = ?
                       WHERE id = ? AND path = ?
                         AND NOT EXISTS (SELECT 1 FROM image WHERE path = ?)""",
                    (
                        merge.winner_path,
                        merge.winner_directory,
                        merge.winner_filename,
                        merge.image_id,
                        merge.alias_path,
                        merge.winner_path,
                    ),
                )
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        removed += len(merges)
    if removed or skipped:
        logger.info(
            "Merged %d symlink alias image locations; skipped %d photos with rename or shared-sync state",
            removed,
            skipped,
        )
    return removed
