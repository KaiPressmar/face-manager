"""Low-priority validation and cleanup of unavailable image locations."""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
from secrets import token_urlsafe
from typing import Callable

from ..db.errors import sqlite_is_busy
from ..db.schema import get_conn
from .cache import app_cache
from .face_thumbnails import delete_face_thumbnail
from .filesystem_paths import filesystem_path, is_confirmed_missing
from .location_alias_merge import merge_alias_locations
from .scoped_image_path_cleanup import FolderCleanupEvidence, FolderCleanupScope
from .source_availability import load_photo_source_expectation, probe_photo_source
from .storage import invalidate_image_query_cache

logger = logging.getLogger("face_manager.image_path_cleanup")
_LOCATION_FIELDS = (
    "id, image_id, path, directory, filename, content_hash, file_size, "
    "modified_at_ns, file_device, file_inode, file_changed_at_ns"
)
# Automatic runs also fold symlink-alias duplicate locations (#297). Manual
# checks and reviews only report; they never change locations.
_ALIAS_MERGE_REASONS = frozenset({"startup", "import_completed", "database_restore"})
_STALE_REVIEW = "Die Vorschau hat sich geändert. Prüfe die Auswirkungen erneut."


class CleanupReviewChanged(ValueError):
    def __init__(self) -> None:
        super().__init__(_STALE_REVIEW)


class CleanupBusy(ValueError):
    def __init__(self) -> None:
        super().__init__("Es läuft bereits eine andere Speicherortprüfung. Versuche es danach erneut.")


@dataclass(frozen=True)
class _CleanupImpact:
    photo_ids: tuple[int, ...]
    faces: tuple[tuple, ...]
    memberships: tuple[tuple, ...]
    album_covers: tuple[tuple, ...]
    favorites: tuple[int, ...]


@dataclass(frozen=True)
class _CleanupReview:
    token: str
    generation: int
    locations: tuple[sqlite3.Row, ...]
    impact: _CleanupImpact
    scope: FolderCleanupScope | None = None
    source_evidence: FolderCleanupEvidence | None = None

    def summary(self) -> dict:
        return {
            "token": self.token,
            "paths": len(self.locations),
            "photos": len(self.impact.photo_ids),
            "faces": len(self.impact.faces),
            "assignments": sum(face[3] is not None and face[4] == "active" for face in self.impact.faces),
            "album_memberships": len(self.impact.memberships),
            "album_covers": len(self.impact.album_covers),
            "favorites": len(self.impact.favorites),
        }


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ImagePathCleanup:
    """Validate paths off the request thread and prune missing locations in batches."""

    def __init__(
        self,
        is_idle: Callable[[], bool],
        on_change: Callable[[dict], None] | None = None,
        *,
        before_scan: Callable[[], None] | None = None,
        work_slot: Callable[[], AbstractContextManager[bool]] = lambda: nullcontext(True),
        batch_size: int = 50,
        check_delay_seconds: float = 0.01,
        retry_seconds: float = 15.0,
    ) -> None:
        self._is_idle = is_idle
        self._on_change = on_change
        self._before_scan = before_scan
        self._work_slot = work_slot
        self._batch_size = max(1, int(batch_size))
        self._check_delay_seconds = max(0.0, check_delay_seconds)
        self._retry_seconds = max(0.1, retry_seconds)
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._resume_pending = False
        self._worker: threading.Thread | None = None
        self._active_scope: FolderCleanupScope | None = None
        self._timer: threading.Timer | None = None
        self._pending_reason: str | None = None
        self._state = self._empty_state()
        self._review: _CleanupReview | None = None

    @staticmethod
    def _empty_state() -> dict:
        return {
            "status": "idle",
            "reason": None,
            "scanned_paths": 0,
            "unavailable_paths": 0,
            "removed_paths": 0,
            "removed_images": 0,
            "merged_alias_paths": 0,
            "started_at": None,
            "completed_at": None,
            "error": None,
            "review": None,
            "last_check": None,
            "scope": None,
        }

    def start(
        self,
        reason: str = "manual_check",
        *,
        generation: int | None = None,
        review_token: str | None = None,
        scope: FolderCleanupScope | None = None,
    ) -> dict:
        """Check paths or queue a preview-bound removal."""
        with self._lock:
            review = self._review if reason == "manual" else None
            if reason == "manual" and (
                review is None
                or review.token != review_token
                or review.generation != generation
                or review.scope != scope
                or not review.locations
                or self._state["status"] != "completed"
            ):
                raise CleanupReviewChanged()
            if self._worker is not None and self._worker.is_alive():
                if reason == "manual":
                    raise CleanupReviewChanged()
                if reason in {"manual_check", "manual_review"} and (
                    self._active_scope != scope or (scope is not None and self._state["reason"] != reason)
                ):
                    raise CleanupBusy()
                return dict(self._state)
            if self._stop_event.is_set():
                if reason == "manual":
                    raise CleanupReviewChanged()
                return dict(self._state)
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            self._pending_reason = None
            self._review = None
            self._state = {
                **self._empty_state(),
                "last_check": self._state["last_check"],
                "status": "queued" if not self._is_idle() else "running",
                "reason": reason,
                "scope": scope.public() if scope else None,
                "started_at": _utc_now(),
            }
            worker = threading.Thread(
                target=self._run,
                args=(generation if reason == "manual_review" else None, review, scope),
                name="image-path-cleanup",
                daemon=True,
            )
            self._worker = worker
            self._active_scope = scope
            worker.start()
            snapshot = dict(self._state)
        self._notify(snapshot)
        return snapshot

    def schedule(self, reason: str, delay_seconds: float = 30.0) -> None:
        """Coalesce an automatic cleanup request and defer it until idle."""
        with self._lock:
            if self._stop_event.is_set():
                return
            self._pending_reason = reason
            if self._worker is not None and self._worker.is_alive():
                return
            if self._timer is not None:
                self._timer.cancel()
            timer = threading.Timer(max(0.0, delay_seconds), self._start_scheduled)
            timer.name = "image-path-cleanup-scheduler"
            timer.daemon = True
            self._timer = timer
            timer.start()

    def resume(self) -> None:
        """Allow new scans once an earlier worker has finished stopping."""
        with self._lock:
            if self._stop_event.is_set() and self._worker is not None:
                self._resume_pending = True
            else:
                self._stop_event.clear()

    def snapshot(self) -> dict:
        with self._lock:
            return dict(self._state)

    def request_stop(self) -> None:
        with self._lock:
            self._resume_pending = False
            self._stop_event.set()
            self._review = None
            self._state["review"] = None
            self._state["last_check"] = None
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None

    def stop(self, timeout: float = 5.0) -> bool:
        """Request a stop and report whether the current worker has exited."""
        self.request_stop()
        with self._lock:
            worker = self._worker
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=timeout)
        stopped = worker is None or not worker.is_alive()
        if stopped:
            with self._lock:
                if self._stop_event.is_set():
                    self._state = self._empty_state()
        return stopped

    def _start_scheduled(self) -> None:
        with self._lock:
            self._timer = None
            reason = self._pending_reason
            if not reason or self._stop_event.is_set():
                return
            if not self._is_idle():
                timer = threading.Timer(self._retry_seconds, self._start_scheduled)
                timer.name = "image-path-cleanup-scheduler"
                timer.daemon = True
                self._timer = timer
                timer.start()
                return
        self.start(reason)

    def _wait_until_idle(self) -> bool:
        while not self._is_idle():
            with self._lock:
                if self._state["status"] != "queued":
                    self._state["status"] = "queued"
                    snapshot = dict(self._state)
                else:
                    snapshot = None
            if snapshot:
                self._notify(snapshot)
            if self._stop_event.wait(0.25):
                return False
        with self._lock:
            if self._stop_event.is_set():
                return False
            snapshot = None
            if self._state["status"] != "running":
                self._state["status"] = "running"
                snapshot = dict(self._state)
        if snapshot:
            self._notify(snapshot)
        return True

    def _run(self, generation: int | None, review: _CleanupReview | None, scope: FolderCleanupScope | None) -> None:
        try:
            if not self._wait_until_idle():
                return
            next_review = None
            if review is not None:
                self._apply_review(review)
            else:
                if scope is None and self._before_scan is not None:
                    self._before_scan()
                next_review = self._scan(generation, scope)
                if self._state["reason"] in _ALIAS_MERGE_REASONS:
                    self._merge_aliases()
            with self._lock:
                if self._stop_event.is_set() and not (
                    self._state["removed_paths"] or self._state["merged_alias_paths"]
                ):
                    return
                self._review = next_review
                self._state["review"] = next_review.summary() if next_review else None
                self._state["status"] = "completed"
                self._state["completed_at"] = _utc_now()
                if review is None and scope is None:
                    self._state["last_check"] = {
                        "completed_at": self._state["completed_at"],
                        "scanned_paths": self._state["scanned_paths"],
                        "unavailable_paths": self._state["unavailable_paths"],
                    }
                snapshot = dict(self._state)
            if snapshot["removed_paths"] or snapshot["merged_alias_paths"]:
                invalidate_image_query_cache()
                app_cache.clear()
            self._notify(snapshot)
        except Exception as exc:
            if not isinstance(exc, CleanupReviewChanged):
                logger.exception("Image path cleanup failed")
            with self._lock:
                self._state["status"] = "failed"
                self._state["error"] = _STALE_REVIEW if isinstance(exc, CleanupReviewChanged) else str(exc)
                self._state["completed_at"] = _utc_now()
                snapshot = dict(self._state)
            self._notify(snapshot)
        finally:
            with self._lock:
                interrupted = None
                if self._stop_event.is_set() and self._state["status"] in {"queued", "running"}:
                    self._state["status"] = "idle"
                    interrupted = dict(self._state)
            if interrupted is not None:
                self._notify(interrupted)
            with self._lock:
                self._worker = None
                self._active_scope = None
                if self._resume_pending:
                    self._resume_pending = False
                    self._stop_event.clear()

    def _scan(self, generation: int | None, scope: FolderCleanupScope | None) -> _CleanupReview | None:
        observed: list[sqlite3.Row] = []
        last_id = 0
        source_evidence = None
        while not self._stop_event.is_set():
            if not self._wait_until_idle():
                return None
            with self._work_slot() as admitted:
                if not admitted:
                    self._stop_event.wait(0.25)
                    continue
                conn = get_conn()
                try:
                    if scope is not None:
                        if not scope.is_current(conn):
                            raise CleanupReviewChanged()
                        if source_evidence is None:
                            source_evidence = scope.probe(conn, self._stop_event)
                        rows = scope.scan_rows(conn, last_id, self._batch_size)
                    else:
                        rows = conn.execute(
                            "SELECT id, path FROM image_location WHERE id > ? ORDER BY id LIMIT ?",
                            (last_id, self._batch_size),
                        ).fetchall()
                finally:
                    conn.close()
                if not rows:
                    break
                last_id = int(rows[-1]["id"])
                missing_paths = []
                for row in rows:
                    if self._stop_event.is_set():
                        return None
                    unavailable = not os.path.isfile(filesystem_path(row["path"]))
                    if generation is not None and unavailable:
                        missing_paths.append(row["path"])
                    with self._lock:
                        self._state["scanned_paths"] += 1
                        self._state["unavailable_paths"] += int(unavailable)
                    if self._check_delay_seconds:
                        self._stop_event.wait(self._check_delay_seconds)
                if missing_paths:
                    conn = get_conn()
                    try:
                        observed.extend(
                            self._observe_paths(conn, missing_paths, self._stop_event, scope, source_evidence)
                        )
                    finally:
                        conn.close()
            self._notify(self.snapshot())
        if generation is None or self._stop_event.is_set():
            return None
        conn = get_conn()
        try:
            if scope is not None:
                self._validate_scope(conn, scope, source_evidence, self._stop_event)
            conn.execute("BEGIN")
            staged = self._stage_candidates(conn, observed)
            impact = self._impact(conn)
            return _CleanupReview(token_urlsafe(24), generation, staged, impact, scope, source_evidence)
        finally:
            conn.close()

    def _merge_aliases(self) -> None:
        """Remove alias duplicate locations; a failure must not fail the path check."""
        merged = 0
        try:
            while not self._stop_event.is_set():
                if not self._wait_until_idle():
                    return
                with self._work_slot() as admitted:
                    if not admitted:
                        self._stop_event.wait(0.25)
                        continue
                    conn = get_conn()
                    try:
                        merged = merge_alias_locations(conn, should_stop=self._stop_event.is_set)
                    finally:
                        conn.close()
                break
        except Exception:
            logger.exception("Could not merge symlink alias image locations")
        with self._lock:
            self._state["merged_alias_paths"] = merged

    def _apply_review(self, review: _CleanupReview) -> None:
        removed_paths, removed_images, face_ids = self._remove_missing(review, self._stop_event)
        for face_id in face_ids:
            delete_face_thumbnail(face_id)
        with self._lock:
            self._state["scanned_paths"] = len(review.locations)
            self._state["unavailable_paths"] = removed_paths
            self._state["removed_paths"] = removed_paths
            self._state["removed_images"] = removed_images

    @staticmethod
    def _observe_paths(
        conn: sqlite3.Connection,
        paths: list[str],
        stop_event: threading.Event | None,
        scope: FolderCleanupScope | None = None,
        source_evidence: FolderCleanupEvidence | None = None,
    ) -> list[sqlite3.Row]:
        observed = []
        folder_online: dict[str, bool] = {}
        for path in paths:
            if stop_event is not None and stop_event.is_set():
                break
            row = conn.execute(
                f"""SELECT {_LOCATION_FIELDS} FROM image_location WHERE path = ?
                    AND id NOT IN (SELECT location_id FROM image_rename_intent)""",
                (path,),
            ).fetchone()
            if row is None:
                continue
            if scope is not None:
                if source_evidence is not None and scope.may_remove_path(path, row["file_device"], source_evidence):
                    observed.append(row)
                continue
            if not is_confirmed_missing(path, row["file_device"]):
                continue
            folder = os.path.dirname(path) or "."
            if folder not in folder_online:
                expectation = load_photo_source_expectation(conn, folder)
                folder_online[folder] = probe_photo_source(folder, expected=expectation, stop=stop_event).available
            if folder_online[folder]:
                observed.append(row)
        return observed

    @staticmethod
    def _stage_candidates(
        conn: sqlite3.Connection,
        observed: list[sqlite3.Row],
    ) -> tuple[sqlite3.Row, ...]:
        """Ignore locations changed while checking the filesystem."""
        conn.execute(f"CREATE TEMP TABLE cleanup_candidate ({_LOCATION_FIELDS})")
        conn.executemany("INSERT INTO cleanup_candidate VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", observed)
        conn.execute(
            """DELETE FROM cleanup_candidate AS candidate
               WHERE NOT EXISTS (
                   SELECT 1 FROM image_location AS current
                   WHERE current.id = candidate.id AND current.image_id = candidate.image_id
                     AND current.path = candidate.path AND current.directory = candidate.directory
                     AND current.filename = candidate.filename AND current.content_hash IS candidate.content_hash
                     AND current.file_size IS candidate.file_size
                     AND current.modified_at_ns IS candidate.modified_at_ns
                     AND current.file_device IS candidate.file_device
                     AND current.file_inode IS candidate.file_inode
                     AND current.file_changed_at_ns IS candidate.file_changed_at_ns
                     AND NOT EXISTS (
                         SELECT 1 FROM image_rename_intent WHERE location_id = current.id
                     )
               )"""
        )
        conn.execute("CREATE UNIQUE INDEX cleanup_candidate_ids ON cleanup_candidate(id)")
        conn.execute("CREATE TEMP TABLE cleanup_photo(id INTEGER PRIMARY KEY)")
        conn.execute(
            """INSERT INTO cleanup_photo
               SELECT DISTINCT candidate.image_id
               FROM cleanup_candidate AS candidate
               WHERE NOT EXISTS (
                   SELECT 1 FROM image_location AS location
                   WHERE location.image_id = candidate.image_id
                     AND NOT EXISTS (SELECT 1 FROM cleanup_candidate WHERE id = location.id)
               )"""
        )
        return tuple(conn.execute(f"SELECT {_LOCATION_FIELDS} FROM cleanup_candidate ORDER BY id"))

    @staticmethod
    def _impact(conn: sqlite3.Connection) -> _CleanupImpact:
        return _CleanupImpact(
            photo_ids=tuple(row[0] for row in conn.execute("SELECT id FROM cleanup_photo ORDER BY id")),
            faces=tuple(
                tuple(row)
                for row in conn.execute(
                    """SELECT face.id, face.image_id, face.cluster_id, cluster.person_id, face.review_status
                   FROM cleanup_photo JOIN face ON face.image_id = cleanup_photo.id
                   LEFT JOIN cluster ON cluster.id = face.cluster_id
                   ORDER BY face.id"""
                )
            ),
            memberships=tuple(
                tuple(row)
                for row in conn.execute(
                    """SELECT album_photo.album_id, album_photo.image_id
                   FROM cleanup_photo JOIN album_photo ON album_photo.image_id = cleanup_photo.id
                   ORDER BY album_photo.album_id, album_photo.image_id"""
                )
            ),
            album_covers=tuple(
                tuple(row)
                for row in conn.execute(
                    """SELECT album.id, album.cover_image_id FROM cleanup_photo
                   JOIN album ON album.cover_image_id = cleanup_photo.id
                   ORDER BY album.id"""
                )
            ),
            favorites=tuple(
                row[0]
                for row in conn.execute(
                    """SELECT image_favorite.image_id
                   FROM cleanup_photo JOIN image_favorite ON image_favorite.image_id = cleanup_photo.id
                   ORDER BY image_favorite.image_id"""
                )
            ),
        )

    @classmethod
    def _remove_missing(
        cls,
        review: _CleanupReview,
        stop_event: threading.Event,
    ) -> tuple[int, int, list[int]]:
        """Remove exactly the still-missing locations and their reviewed effects."""
        conn = get_conn()
        try:
            # Filesystem checks can block. Hold SQLite's writer slot only
            # for comparison against the live database and the mutation itself.
            scope = review.scope
            if scope is not None:
                cls._validate_scope(conn, scope, review.source_evidence, stop_event)
            observed = cls._observe_paths(
                conn,
                [row["path"] for row in review.locations],
                stop_event,
                scope,
                review.source_evidence,
            )
            if stop_event.is_set():
                return 0, 0, []
            if not observed:
                raise CleanupReviewChanged()
            if scope is not None:
                cls._validate_scope(conn, scope, review.source_evidence, stop_event)
                # Never turn fresh filesystem evidence into stale evidence
                # by waiting behind an unrelated writer before deleting.
                conn.execute("PRAGMA busy_timeout = 0")
            try:
                conn.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as exc:
                if scope is not None and sqlite_is_busy(exc):
                    raise CleanupReviewChanged() from exc
                raise
            if scope is not None and not scope.is_current(conn):
                raise CleanupReviewChanged()
            staged = cls._stage_candidates(conn, observed)
            impact = cls._impact(conn)
            if staged != review.locations or impact != review.impact:
                raise CleanupReviewChanged()
            if stop_event.is_set():
                return 0, 0, []
            conn.execute("DELETE FROM image_location WHERE id IN (SELECT id FROM cleanup_candidate)")
            conn.execute("DELETE FROM image WHERE id IN (SELECT id FROM cleanup_photo)")
            # Keep surviving primary locations that the scoped review did not
            # include, even if they sort after another remaining location.
            scope_filter = "AND path IN (SELECT path FROM cleanup_candidate WHERE image_id = image.id)" if scope else ""
            conn.execute(
                f"""UPDATE image
                   SET (path, directory, filename) = (
                       SELECT path, directory, filename FROM image_location
                       WHERE image_id = image.id ORDER BY path COLLATE NOCASE LIMIT 1
                   )
                   WHERE id IN (SELECT image_id FROM cleanup_candidate) {scope_filter}"""
            )
            if scope is not None:
                conn.executemany(
                    """DELETE FROM cluster WHERE id = ?
                       AND NOT EXISTS (SELECT 1 FROM face WHERE face.cluster_id = cluster.id)""",
                    {(face[2],) for face in impact.faces if face[2] is not None},
                )
            elif impact.photo_ids:
                conn.execute(
                    """DELETE FROM cluster
                       WHERE NOT EXISTS (SELECT 1 FROM face WHERE face.cluster_id = cluster.id)"""
                )
            conn.commit()
            return len(staged), len(impact.photo_ids), [face[0] for face in impact.faces]
        finally:
            conn.close()

    @staticmethod
    def _validate_scope(conn, scope, source_evidence, stop_event) -> None:
        if not scope.is_current(conn) or scope.probe(conn, stop_event) != source_evidence:
            raise CleanupReviewChanged()

    def _notify(self, snapshot: dict) -> None:
        if self._on_change is not None:
            try:
                self._on_change(snapshot)
            except Exception:
                logger.exception("Could not publish image path cleanup state")
