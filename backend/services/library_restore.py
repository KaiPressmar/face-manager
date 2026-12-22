"""Replace the active library under the caller's restore reservation and write lock."""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
import sqlite3
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from .geo import PHOTO_METADATA_ACTIVITY
from .library_epoch import invalidate_library_epoch
from .library_recovery import (
    RestoreOutcome,
    RollbackSnapshotUnavailable,
    arm_external_restore,
    arm_restore,
    commit_restore,
    has_pending_restore,
    recover_interrupted_restore,
    replace_restore_database,
)
from .person_face_score_store import discard_snapshot as discard_stored_face_scores

if TYPE_CHECKING:
    from ..lan_access import LanAccess
    from .autocluster_queue import AutoClusterQueue
    from .background_activities import BackgroundActivities
    from .embedding_refresh import EmbeddingRefresh
    from .face_thumbnail_warmup import FaceThumbnailWarmupQueue
    from .geo import GeoBackfill
    from .idle_recluster import IdleReclusterScheduler
    from .image_geometry_pending import PendingImageGeometry
    from .image_path_cleanup import ImagePathCleanup
    from .import_sources import ImportSources
    from .lock_monitor import MonitoredLock
    from .person_suggestion_worker import PersonSuggestionWorker
    from .photo_data_backfill import PhotoDataBackfill
    from .photo_source_monitor import PhotoSourceMonitor
    from .photo_work import PhotoWork
    from .shared_sync_preview import SharedLibraryPreview
    from .visual_search import VisualSearchService

logger = logging.getLogger("face_manager.api")


class RestoreRejected(Exception):
    """An expected restore failure with the existing client status and message."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code


class LibraryRestoreState(Protocol):
    """Library state owned by the application, not by an individual restore."""

    state_lock: MonitoredLock
    recovery_required: bool
    restoring: bool
    generation: int

    def set_recovery_required(self, required: bool) -> None: ...


@dataclass(frozen=True)
class RestoreRuntime:
    """Existing process resources and hooks used by the restore sequence."""

    library: LibraryRestoreState
    ensure_database_is_idle: Callable[[], None]
    new_work_file: Callable[[Path, str], Path]
    validate_database_file: Callable[[Path], dict[str, int]]
    get_lan_access: Callable[[], LanAccess | None]
    image_geometry: PendingImageGeometry
    photo_source_monitor: PhotoSourceMonitor
    photo_work: PhotoWork
    photo_indexes: Callable[[], Iterable[VisualSearchService]]
    shared_library_preview: SharedLibraryPreview
    face_thumbnail_warmup_queue: FaceThumbnailWarmupQueue
    auto_cluster_queue: AutoClusterQueue
    imports_finalizing: Callable[[], int]
    person_suggestion_worker: PersonSuggestionWorker
    assignment_review_worker: PersonSuggestionWorker
    image_path_cleanup: ImagePathCleanup
    geo_backfill: GeoBackfill
    photo_data_backfill: PhotoDataBackfill
    embedding_refresh: EmbeddingRefresh
    initialize_restored_library: Callable[[], int]
    initialize_interrupted_restore: Callable[[RestoreOutcome], None]
    snapshot_database_backup: Callable[[Path], None]
    background_activities: BackgroundActivities
    wake_photo_indexes: Callable[[], None]
    list_interrupted_image_renames: Callable[[], dict]
    import_sources: ImportSources
    publish_replaced_library: Callable[[], None]
    notify_clusters_changed: Callable[[str], None]
    idle_recluster_scheduler: IdleReclusterScheduler
    schedule_version_clustering_upgrade: Callable[[], bool]
    run_startup_repairs: Callable[[str], dict | None]
    # Existing application callbacks may still reject a request at the HTTP boundary.
    request_error_type: type[Exception]


def restore_library(
    payload: bytes,
    preview_checksum: str | None,
    *,
    current: Path,
    runtime: RestoreRuntime,
) -> dict[str, str | int]:
    """Replace the library only with a durable recovery snapshot in place."""
    library = runtime.library
    recovering = library.recovery_required
    resume_application_workers = recovering and runtime.photo_source_monitor.running
    if not recovering:
        runtime.ensure_database_is_idle()
    if not payload:
        raise RestoreRejected(status_code=400, detail="Es wurde keine Sicherungsdatei ausgewählt.")
    if preview_checksum is not None and (
        not re.fullmatch(r"[a-f0-9]{64}", preview_checksum)
        or not hmac.compare_digest(hashlib.sha256(payload).hexdigest(), preview_checksum)
    ):
        raise RestoreRejected(status_code=409, detail="Die Sicherungsdatei wurde geändert. Wähle sie erneut aus.")

    upload = backup = None
    changed = committing = recovering_from_external = False
    restore_gate = drain_started = geo_stopped = suggestion_worker_stopped = review_worker_stopped = False
    photo_data_was_running = False
    rename_quarantined_count = 0

    try:
        current.parent.mkdir(parents=True, exist_ok=True)
        upload = runtime.new_work_file(current, "import")
        upload.write_bytes(payload)
        runtime.validate_database_file(upload)

        lan_access = runtime.get_lan_access()
        if lan_access is not None:
            lan_access.invalidate_library()
        with library.state_lock:
            library.restoring = restore_gate = True
            library.generation += 1
            runtime.image_geometry.clear()
        runtime.image_geometry.wait_for_saves()
        runtime.photo_source_monitor.invalidate()
        runtime.photo_work.reset_boost()
        runtime.photo_work.wake_waiters()
        if not all(service.drain_library_reads() for service in runtime.photo_indexes()):
            raise RestoreRejected(409, "Die Bildsuche schließt noch eine Anfrage. Bitte versuche es erneut.")
        if not runtime.shared_library_preview.begin_restore(resume=recovering):
            raise RestoreRejected(
                status_code=409,
                detail="Eine Freigabeänderung wird noch bestätigt. Bitte versuche es erneut.",
            )
        runtime.face_thumbnail_warmup_queue.invalidate_library()
        clustering_task = runtime.auto_cluster_queue.snapshot().get("task")
        if runtime.imports_finalizing() or (
            clustering_task and clustering_task["status"] in {"running", "paused", "cancelling"}
        ):
            raise RestoreRejected(
                status_code=409, detail="Hintergrundarbeiten werden noch beendet. Bitte versuche es erneut."
            )
        restart_suggestions = runtime.person_suggestion_worker.running
        restart_review = runtime.assignment_review_worker.running
        suggestions_drained = runtime.person_suggestion_worker.stop()
        review_drained = runtime.assignment_review_worker.stop()
        suggestion_worker_stopped = restart_suggestions or suggestions_drained
        review_worker_stopped = restart_review or review_drained
        if (not suggestions_drained and runtime.person_suggestion_worker.running) or (
            not review_drained and runtime.assignment_review_worker.running
        ):
            raise RestoreRejected(409, "Die Vorschlagsberechnung wird noch beendet. Bitte versuche es erneut.")
        drain_started = True
        if not runtime.image_path_cleanup.stop():
            raise RestoreRejected(409, "Die Pfadprüfung läuft noch. Bitte versuche es erneut.")
        geo_stopped = True
        photo_data_was_running = runtime.photo_data_backfill.indexing
        if (
            not runtime.geo_backfill.stop()
            or not runtime.photo_data_backfill.stop()
            or not runtime.embedding_refresh.stop()
            or not runtime.photo_work.drain_background()
        ):
            raise RestoreRejected(409, "Hintergrundarbeiten werden noch beendet. Bitte versuche es erneut.")

        if recovering:
            try:
                outcome = recover_interrupted_restore(current, runtime.validate_database_file)
                if outcome is None:
                    raise RollbackSnapshotUnavailable("The recovery record is unavailable.")
            except RollbackSnapshotUnavailable:
                if preview_checksum is None:
                    raise
                backup = arm_external_restore(current, upload, runtime.validate_database_file)
                recovering_from_external = True
            else:
                runtime.initialize_interrupted_restore(outcome)
                commit_restore(current)
                changed = True
                library.set_recovery_required(False)
                runtime.ensure_database_is_idle()

        invalidate_library_epoch()
        discard_stored_face_scores()
        if recovering_from_external:
            runtime.shared_library_preview.retire_external_library()
        else:
            runtime.shared_library_preview.prepare_replacement()
            if current.exists():
                backup = runtime.new_work_file(current, "pre-import-backup")
                runtime.snapshot_database_backup(backup)
            arm_restore(current, backup, runtime.validate_database_file)
        replace_restore_database(current, upload)
        rename_quarantined_count = runtime.initialize_restored_library()
        committing = True
        commit_restore(current)
        changed = True
        if recovering_from_external:
            library.set_recovery_required(False)

        if backup is not None and not recovering_from_external:
            try:
                recovery_folder = current.parent / "restore-backups"
                recovery_folder.mkdir(exist_ok=True)
                if recovery_folder.is_symlink():
                    raise OSError("The restore backup directory must be local")
                stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
                suffix = backup.stem.rsplit("-", 1)[-1]
                os.replace(backup, recovery_folder / f"database-before-restore-{stamp}-{suffix}.sqlite")
            except OSError:
                logger.warning("Previous library retained at %s", backup, exc_info=True)
            backup = None
    except RollbackSnapshotUnavailable as exc:
        raise RestoreRejected(
            409,
            "Die bisherige Rückrollkopie ist nicht verfügbar. Wähle eine intakte Sicherung und bestätige ihre Vorschau.",
        ) from exc
    except Exception as exc:
        try:
            pending = restore_gate and has_pending_restore(current)
        except OSError:
            # When the marker cannot be read, keep the backup and deny library access.
            pending = restore_gate
        if not pending and isinstance(exc, (RestoreRejected, runtime.request_error_type)):
            raise
        logger.exception("Database import failed")
        if committing and not pending:
            # The live library reopened, but the removal of its marker failed
            # durability confirmation. Retain the original snapshot at its
            # recorded path even if the marker reappears after a power loss.
            logger.warning("Restore durability unconfirmed; original snapshot retained at %s", backup)
            backup = None
            changed = True
            raise RestoreRejected(
                500,
                "Die Bibliothek wurde geöffnet, konnte aber nicht abschließend gespeichert werden.",
            ) from exc
        if pending:
            try:
                outcome = recover_interrupted_restore(current, runtime.validate_database_file)
                if outcome is None:
                    raise RollbackSnapshotUnavailable("The recovery record is unavailable.")
                runtime.initialize_interrupted_restore(outcome)
                commit_restore(current)
                changed = True
                library.set_recovery_required(False)
            except Exception:
                library.set_recovery_required(True)
                logger.exception("Database rollback failed; previous snapshot retained at %s", backup)
        detail = "Die Sicherung konnte nicht wiederhergestellt werden."
        if not library.recovery_required and recovering_from_external and changed:
            detail += " Die gewählte Sicherung ist jetzt wieder verfügbar."
        elif not library.recovery_required:
            detail += " Der vorherige Stand wurde beibehalten."
        elif backup is not None:
            detail += f" Die vorherige Bibliothek ist gesichert unter {backup}."
        raise RestoreRejected(status_code=500, detail=detail) from exc
    finally:
        if restore_gate:
            if changed or library.recovery_required:
                invalidate_library_epoch()
                runtime.background_activities.discard(PHOTO_METADATA_ACTIVITY)
            runtime.face_thumbnail_warmup_queue.invalidate_library()
            with library.state_lock:
                library.restoring = False
                library.generation += 1
            if not library.recovery_required:
                runtime.shared_library_preview.library_changed(restoring=False)
                runtime.face_thumbnail_warmup_queue.wake()
                runtime.wake_photo_indexes()
                runtime.photo_source_monitor.retry()
                if photo_data_was_running or resume_application_workers:
                    runtime.photo_data_backfill.start()
                    runtime.embedding_refresh.start()
        for path in (upload, None if library.recovery_required else backup):
            if path is not None:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    logger.warning("Could not remove database restore work file %s", path, exc_info=True)
        if not library.recovery_required and (not recovering or resume_application_workers):
            if suggestion_worker_stopped or resume_application_workers:
                runtime.person_suggestion_worker.start()
            if review_worker_stopped or resume_application_workers:
                runtime.assignment_review_worker.start()
            if drain_started:
                runtime.image_path_cleanup.resume()
                if changed and runtime.list_interrupted_image_renames()["pending_count"]:
                    runtime.image_path_cleanup.schedule("database_restore", delay_seconds=0.0)
            if geo_stopped:
                try:
                    runtime.geo_backfill.start()
                except Exception:
                    logger.exception("Could not restart photo metadata indexing after database import")
            if restore_gate:
                try:
                    runtime.import_sources.recover_interrupted_scans()
                except sqlite3.Error:
                    logger.exception("Could not resume source checks after database import")
                runtime.auto_cluster_queue.notify_ready()
        if changed and not library.recovery_required and (not recovering or resume_application_workers):
            runtime.publish_replaced_library()
            runtime.notify_clusters_changed("database_import")
            runtime.person_suggestion_worker.wake()
            runtime.assignment_review_worker.wake()
            runtime.idle_recluster_scheduler.clear()
            try:
                if not runtime.schedule_version_clustering_upgrade():
                    runtime.run_startup_repairs("database_import")
                    runtime.idle_recluster_scheduler.resume_pending()
            except Exception:
                logger.exception("Could not schedule post-restore clustering")

    result: dict[str, str | int] = {"status": "imported"}
    if rename_quarantined_count:
        result["rename_quarantined_count"] = rename_quarantined_count
    return result
