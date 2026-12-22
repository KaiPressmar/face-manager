"""Repair missing photo metadata from verified registered originals."""

from __future__ import annotations

import hashlib
import logging
import os
import sqlite3
import stat
import threading
import time
from contextlib import closing, nullcontext
from dataclasses import dataclass

from PIL import Image

from ..db.schema import HASH_CHUNK_SIZE, get_conn, get_file_created_at
from .filesystem_paths import filesystem_path
from .photo_identity import database_file_identity, file_identity, visual_photo_hash
from .preview_cache import get_image_geometry


logger = logging.getLogger(__name__)
_BATCH_SIZE = 24
_MAX_SOURCE_BYTES = 256 * 1024 * 1024
_MAX_PIXELS = 40_000_000
_RETRY_UNAVAILABLE = 15 * 60
_RETRY_UNVERIFIED = 24 * 60 * 60
_FIELDS = """
    SELECT l.id AS location_id, l.image_id, l.path, l.content_hash AS location_hash, l.created_at,
           l.file_size, l.modified_at_ns, l.file_device, l.file_inode, l.file_changed_at_ns,
           i.path AS primary_path, i.content_hash AS photo_hash, i.processed_at,
           i.raw_width, i.raw_height, i.exif_orientation, i.visual_hash
    FROM image_location l JOIN image i ON i.id = l.image_id
"""
_NOT_RENAMING = """NOT EXISTS (SELECT 1 FROM image_rename_intent WHERE location_id = l.id)"""
_CAN_BACKFILL_IMAGE = """
    ((l.path = i.path AND i.content_hash IS NULL)
     OR (i.content_hash IS NOT NULL AND COALESCE(l.content_hash, i.content_hash) = i.content_hash
         AND (i.raw_width IS NULL OR i.raw_height IS NULL OR i.exif_orientation IS NULL OR i.visual_hash IS NULL)))
"""
_PENDING = f"""
    i.processed_at IS NOT NULL AND {_NOT_RENAMING}
    AND (l.created_at IS NULL OR l.file_size IS NULL OR l.modified_at_ns IS NULL
         OR l.file_device IS NULL OR l.file_inode IS NULL OR l.file_changed_at_ns IS NULL
         OR {_CAN_BACKFILL_IMAGE})
"""


@dataclass(frozen=True)
class VerifiedPhotoData:
    digest: str
    identity: tuple[int, int, int, int, int]
    created_at: str | None
    geometry: tuple[int, int, int] | None = None
    visual_hash: str | None = None


def _open_regular(path: str):
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    return os.fdopen(os.open(path, flags), "rb")


def _photo_data(row, stop_event: threading.Event) -> tuple[VerifiedPhotoData | None, str]:
    location_hash, photo_hash = row["location_hash"], row["photo_hash"]
    expected_hash = location_hash or photo_hash
    if expected_hash is not None and not isinstance(expected_hash, str):
        return None, "unverified"
    known_identity = tuple(
        row[name]
        for name in (
            "file_device",
            "file_inode",
            "file_size",
            "modified_at_ns",
            "file_changed_at_ns",
        )
    )
    if not expected_hash and None in known_identity:
        # A returning path without any registered identity cannot distinguish an
        # original from a different file mounted at the same path.
        return None, "unverified"
    path = filesystem_path(row["path"])
    try:
        with _open_regular(path) as source:
            before = os.fstat(source.fileno())
            if not stat.S_ISREG(before.st_mode):
                return None, "unverified"
            identity = file_identity(before)
            if not expected_hash and identity != known_identity:
                return None, "changed"
            if before.st_size > _MAX_SOURCE_BYTES:
                return None, "unsupported"
            digest = hashlib.sha256()
            bytes_read = 0
            while chunk := source.read(HASH_CHUNK_SIZE):
                if stop_event.is_set():
                    return None, "cancelled"
                bytes_read += len(chunk)
                if bytes_read > _MAX_SOURCE_BYTES:
                    return None, "unsupported"
                digest.update(chunk)
            content_hash = digest.hexdigest()
            if expected_hash and content_hash != expected_hash.lower():
                return None, "changed"
            geometry = None
            visual_hash = None
            is_canonical = (isinstance(photo_hash, str) and content_hash == photo_hash.lower()) or (
                photo_hash is None and row["path"] == row["primary_path"]
            )
            if is_canonical and (
                row["visual_hash"] is None
                or any(row[name] is None for name in ("raw_width", "raw_height", "exif_orientation"))
            ):
                source.seek(0)
                try:
                    with Image.open(source) as image:
                        if 0 < image.width * image.height <= _MAX_PIXELS:
                            geometry = get_image_geometry(image)
                            if row["visual_hash"] is None:
                                visual_hash = visual_photo_hash(image, geometry) or ""
                except (OSError, ValueError, Image.DecompressionBombError):
                    # Identity verification still permits location metadata.
                    pass
            if file_identity(os.fstat(source.fileno())) != identity or file_identity(os.stat(path)) != identity:
                return None, "changed"
            return VerifiedPhotoData(
                content_hash,
                identity,
                get_file_created_at(path, before),
                geometry,
                visual_hash,
            ), "verified"
    except OSError:
        return None, "unavailable"


class PhotoDataBackfill:
    """A low-priority, resumable scan; never updates photo ownership or face data."""

    def __init__(
        self,
        *,
        generation,
        write_lock,
        work_slot=lambda: nullcontext(True),
        on_change=None,
        on_unavailable=None,
    ):
        self._generation = generation
        self._write_lock = write_lock
        self._work_slot = work_slot
        self._on_change = on_change
        self._on_unavailable = on_unavailable
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._retry_unavailable = threading.Event()
        self._lifecycle = threading.Lock()
        self._thread = None
        self._restart_on_exit = False

    @property
    def indexing(self) -> bool:
        with self._lifecycle:
            return self._thread is not None

    def start(self) -> None:
        with self._lifecycle:
            if self._thread is not None:
                self._restart_on_exit = self._stop.is_set()
                return
            self._start_locked()

    def _start_locked(self) -> None:
        self._restart_on_exit = False
        self._stop.clear()
        self._thread = threading.Thread(target=self._run_worker, name="photo-data-backfill", daemon=True)
        self._thread.start()

    def request_stop(self) -> None:
        with self._lifecycle:
            self._restart_on_exit = False
            self._stop.set()
            self._wake.set()

    def stop(self, timeout: float = 2.0) -> bool:
        self.request_stop()
        with self._lifecycle:
            thread = self._thread
        if thread is not None:
            thread.join(timeout)
        return thread is None or not thread.is_alive()

    def wake(self) -> None:
        """Prioritize retrying paths previously unavailable after a volume returns."""
        self._retry_unavailable.set()
        self._wake.set()

    def _run_worker(self) -> None:
        try:
            self._run()
        finally:
            with self._lifecycle:
                self._thread = None
                if self._restart_on_exit:
                    self._start_locked()

    def _run(self) -> None:
        last_id = 0
        previous_generation = None
        retry_unavailable = False
        while not self._stop.is_set():
            if self._retry_unavailable.is_set():
                self._retry_unavailable.clear()
                last_id = 0
                retry_unavailable = True
            try:
                generation = self._generation()
                if generation != previous_generation:
                    last_id = 0
                    previous_generation = generation
                with self._work_slot() as admitted:
                    if not admitted:
                        self._wait(0.25)
                        continue
                    rows = self._pending(last_id, retry_unavailable=retry_unavailable)
                if not rows:
                    last_id = 0
                    retry_unavailable = False
                    self._wait(60)
                    continue
                for row in rows:
                    if self._stop.is_set():
                        return
                    with self._work_slot() as admitted:
                        if not admitted:
                            break
                        data, outcome = _photo_data(row, self._stop)
                    if self._stop.is_set():
                        return
                    if outcome == "unavailable" and self._on_unavailable is not None:
                        self._on_unavailable(row["path"])
                    if not self._commit(row, data, outcome, generation):
                        # Read the row again later without holding a stale snapshot.
                        break
                    last_id = row["location_id"]
                self._wait(0.1)
            except Exception:
                # Restore gates or transient writer contention can temporarily
                # invalidate a pass. Never publish against the old generation.
                logger.debug("Photo metadata repair deferred", exc_info=True)
                self._wait(1)

    def _wait(self, seconds: float) -> None:
        self._wake.wait(seconds)
        self._wake.clear()

    def _pending(self, after_id: int, *, retry_unavailable: bool = False) -> list[sqlite3.Row]:
        with closing(get_conn()) as conn:
            return conn.execute(
                f"""{_FIELDS}
                LEFT JOIN photo_data_backfill_retry retry ON retry.location_id = l.id
                WHERE l.id > ? AND {_PENDING}
                  AND (retry.location_id IS NULL OR retry.retry_after <= ? OR (? AND retry.reason = 'unavailable'))
                ORDER BY l.id LIMIT ?""",
                (after_id, int(time.time()), retry_unavailable, _BATCH_SIZE),
            ).fetchall()

    def _commit(self, row, data: VerifiedPhotoData | None, outcome: str, generation: int) -> bool:
        if not self._write_lock.acquire(blocking=False):
            return False
        changed = False
        try:
            self._generation(generation)
            with closing(get_conn()) as conn, conn:
                conn.execute("PRAGMA busy_timeout = 100")
                conn.execute("BEGIN IMMEDIATE")
                current = conn.execute(
                    f"""{_FIELDS} WHERE l.id = ? AND {_NOT_RENAMING}""",
                    (row["location_id"],),
                ).fetchone()
                if current is None or dict(current) != dict(row):
                    return True
                self._generation(generation)
                if data is not None:
                    changed, outcome = self._write_values(conn, row, data)
                if outcome == "complete":
                    conn.execute(
                        "DELETE FROM photo_data_backfill_retry WHERE location_id = ?",
                        (row["location_id"],),
                    )
                else:
                    delay = _RETRY_UNAVAILABLE if outcome == "unavailable" else _RETRY_UNVERIFIED
                    conn.execute(
                        """INSERT INTO photo_data_backfill_retry(location_id, reason, retry_after) VALUES (?, ?, ?)
                           ON CONFLICT(location_id) DO UPDATE SET reason=excluded.reason, retry_after=excluded.retry_after""",
                        (row["location_id"], outcome, int(time.time()) + delay),
                    )
        finally:
            self._write_lock.release()
        if changed and self._on_change is not None:
            self._on_change(row["image_id"])
        return True

    @staticmethod
    def _write_values(conn, row, data: VerifiedPhotoData) -> tuple[bool, str]:
        new_hash = None
        if row["photo_hash"] is None and row["path"] == row["primary_path"]:
            # Both canonical and alias byte identities have to stay unique.
            occupied = conn.execute(
                """SELECT 1 FROM image WHERE content_hash = ? AND id != ?
                   UNION ALL
                   SELECT 1 FROM image_location WHERE content_hash = ? AND image_id != ?""",
                (data.digest, row["image_id"], data.digest, row["image_id"]),
            ).fetchone()
            if occupied is None:
                new_hash = data.digest

        geometry = data.geometry
        if geometry is not None and any(
            row[name] is not None and row[name] != value
            for name, value in zip(("exif_orientation", "raw_width", "raw_height"), geometry)
        ):
            geometry = None
        orientation, width, height = geometry or (None, None, None)
        old_hash = row["photo_hash"]
        can_fill_image = (isinstance(old_hash, str) and data.digest == old_hash.lower()) or new_hash is not None
        image_values = (
            new_hash,
            width if can_fill_image else None,
            height if can_fill_image else None,
            orientation if can_fill_image else None,
            data.visual_hash if can_fill_image else None,
        )
        image_names = ("photo_hash", "raw_width", "raw_height", "exif_orientation", "visual_hash")
        changed = False
        if any(row[name] is None and value is not None for name, value in zip(image_names, image_values)):
            conn.execute(
                """UPDATE image SET content_hash = COALESCE(content_hash, ?), raw_width = COALESCE(raw_width, ?),
                          raw_height = COALESCE(raw_height, ?), exif_orientation = COALESCE(exif_orientation, ?),
                          visual_hash = COALESCE(visual_hash, ?) WHERE id = ?""",
                (*image_values, row["image_id"]),
            )
            changed = True

        device, inode, size, modified, ctime = database_file_identity(data.identity)
        location_names = ("file_size", "modified_at_ns", "file_device", "file_inode", "file_changed_at_ns")
        location_values = (size, modified, device, inode, ctime)
        needs_identity = any(
            row[name] is None and value is not None for name, value in zip(location_names, location_values)
        )
        if needs_identity or (row["created_at"] is None and data.created_at is not None):
            # Identity is one observation. Never mix old stat fields with a
            # newly verified file at the same path.
            if not needs_identity:
                location_values = tuple(row[name] for name in location_names)
            conn.execute(
                """UPDATE image_location SET created_at = COALESCE(created_at, ?), file_size = ?, modified_at_ns = ?,
                          file_device = ?, file_inode = ?, file_changed_at_ns = ? WHERE id = ?""",
                (data.created_at, *location_values, row["location_id"]),
            )
            changed = True
        pending = conn.execute(
            f"{_FIELDS} WHERE l.id = ? AND {_PENDING}",
            (row["location_id"],),
        ).fetchone()
        return changed, "unverified" if pending else "complete"
