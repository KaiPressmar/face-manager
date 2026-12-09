import asyncio
import hashlib
import hmac
import logging
import os
import re
import sqlite3
import subprocess
import tempfile
import threading
from collections import OrderedDict
from concurrent.futures import Future
from functools import partial, wraps
from contextlib import asynccontextmanager, closing, contextmanager
from datetime import date, datetime, timezone
from io import BytesIO
from pathlib import Path
from queue import Full, Queue
from time import monotonic, sleep
from uuid import uuid4
from typing import Annotated, List, Literal

from fastapi import Body, FastAPI, Header, HTTPException, Query, Request
from fastapi import Path as ApiPath
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from .api import library
from .api.albums import router as albums_router
from .api.favorites import router as favorites_router
from .api.import_sources import create_import_sources_router, normalized_source_path
from .api.map import router as map_router
from .api.photo_selection import _GeoSelectionBody, optional_map_bounds, validated_photo_selection
from .api.semantic_search import create_semantic_search_router
from .api.visual_search import create_visual_search_router
from .changelog import ChangelogError, find_release, load_changelog, released_versions
from .config import (
    APP_VERSION,
    DB_PATH,
    get_build_variant,
    get_changelog_path,
    get_data_root,
    get_error_log_path,
    get_frontend_dist_dir,
)
from .db.errors import sqlite_is_busy
from .db.migrations import SCHEMA_VERSION, LibraryNewerThanAppError
from .db.schema import count_embedding_space_mismatches, get_conn, init_db, sqlite_busy_timeout
from .error_logging import (
    DEFAULT_FILE_LOG_LEVEL,
    configure_error_logging,
    install_global_exception_hooks,
)
from .models.embedding_space import CANONICAL_EMBEDDING_SPACE
from .models.face_model import get_active_embedding_space, get_compute_mode, get_runtime_provider_details
from .models.semantic_model import SEMANTIC_ENCODER_VERSION, load_semantic_encoder
from .models.visual_model import VISUAL_ENCODER_VERSION, load_visual_encoder
from .services.archive_repair import (
    apply_archive_repair,
    dismiss_archive_repair,
    preview_archive_repair,
    register_archive_repair_snapshot,
    undo_archive_repair,
)
from .services.assignment_review import (
    confirm_weak_pair,
    get_assignment_review_face,
    list_assignment_review,
    list_assignment_review_references,
    list_profile_comparisons,
    list_weak_pair_review,
    require_named_review_selection,
    split_weak_pair,
)
from .services.assignment_review_metadata import dismiss_evidence
from .services.assignment_review_worker import (
    assignment_review_page_generation, assignment_review_status, cached_assignment_review,
    refresh_assignment_review, reset_assignment_review_cache,
)
from .services.face_calibration import refresh_face_calibration
from .services.desktop import (
    is_windows_host,
    is_wsl_host,
    normalize_import_folder_path,
    open_file_location,
    pick_folder,
    to_display_path,
)
from .services.face_box_suggestions import (
    FaceBoxSuggestionBusy,
    FaceBoxSuggestionPhotoUnavailable,
    FaceBoxSuggestionUnavailable,
    suggest_face_boxes,
)
from .services.face_thumbnails import ensure_face_thumbnail, get_cached_face_thumbnail, write_oriented_face_thumbnail
from .services.image_thumbnails import (
    ensure_image_thumbnail, get_cached_image_thumbnail, read_legacy_preview_geometry, write_image_thumbnail,
)
from .services.manual_face_preview import (
    PREVIEW_ORIGINAL_HEADER,
    PREVIEW_PROOF_HEADER,
    FacePreview,
    find_preview_source,
    issue_preview_proof,
    read_preview_proof,
    render_face_preview,
)
from .services.preview_cache import (
    correct_bbox_for_orientation,
    decode_verified_preview,
    orient_image,
    read_verified_preview_geometry,
)
from .services.preview_requests import PreviewBatch, PreviewQueueFull, PreviewRequest, PreviewRequests
from .services.preview_cache_budget import (
    DEFAULT_PREVIEW_CACHE_LIMIT_MIB,
    get_preview_cache_policy,
    read_preview_bytes,
    schedule_preview_cache_cleanup,
    set_preview_cache_limit_mib,
    validate_preview_cache_limit_mib,
)
from .services.filename_format import (
    DEFAULT_FILENAME_PERSON_BLOCK_SEPARATOR,
    DEFAULT_FILENAME_PERSON_JOINER,
    DEFAULT_FILENAME_PERSON_NAME_FORM,
    FILENAME_PERSON_NAME_FORMS,
    build_filename_person_format_summary,
)
from .services.filesystem_paths import filesystem_path
from .services.person_names import clean_person_name_part
from .services.photo_data_backfill import PhotoDataBackfill
from .services.photo_identity import RegisteredPhotoChanged, file_identity
from .services.photo_source_monitor import PhotoSourceMonitor
from .services.source_availability import (VerifiedSourcePhoto, library_uses_photo_source,
                                           load_photo_source_expectation, remember_source_mounts)
from .services.photo_source_probe import probe_photo_source_isolated
from .services.photo_work import PhotoWork, WorkCost
from .services.library_recovery import (
    LibraryRecoveryError, RestoreOutcome, RollbackSnapshotUnavailable,
    arm_external_restore, arm_restore, commit_restore, has_pending_restore,
    recover_interrupted_restore, replace_restore_database,
)
from .services.face_thumbnail_warmup import FaceThumbnailWarmupQueue
from .services.face_action_history import FaceActionConflict, face_action_history, replay_face_action
from .services.cache import AppCache, app_cache
from .services.autocluster_queue import (
    AutoClusterQueue,
    PRIORITY_IDLE_RECLUSTER,
    PRIORITY_MANUAL_RECLUSTER,
    PRIORITY_STARTUP_REPAIR,
    PRIORITY_VERSION_UPGRADE,
)
from .services.events import TrailingThrottle, event_hub
from .services.import_queue import ImportQueue
from .services.import_review import get_import_review, get_import_review_summaries
from .services.import_sources import ImportSources
from .services.idle_recluster import IdleReclusterScheduler
from .services.shared_libraries import shared_library_preview
from .services.shared_sync_import import SharedImportAnalysis
from .services.pipeline import ImportCancelled, ImportProcessor
from .services.image_path_cleanup import CleanupReviewChanged, ImagePathCleanup
from .services.library_backup_status import last_library_export, record_library_export
from .services.person_suggestion_worker import PersonSuggestionWorker
from .services.background_activities import BackgroundActivity, background_activities
from .services.geo import PHOTO_METADATA_ACTIVITY, geo_backfill
from .services.geo_query import GeoPhotoSelection
from .services.ui_preferences import (
    SavedFilterConflict, change_saved_filter, list_saved_filters, load_ui_preferences,
    update_ui_preferences, validate_ui_preferences,
)
from .services.visual_search import RegisteredPhotoPixels, VisualSearchService
from .services.update_manager import (
    UpdateError,
    parse_semver,
    schedule_process_exit,
    update_manager,
)
from .services.storage import (
    DEFAULT_AUTOMATIC_UPDATE_CHECKS,
    DEFAULT_CLUSTER_DISTANCE_THRESHOLD,
    DEFAULT_CLUSTER_STRICTNESS,
    DEFAULT_UI_THEME,
    ManualFaceConflictError,
    StaleFaceAssignmentError,
    PersonSuggestionBusyError,
    PersonSuggestionPhotoConflict,
    StalePersonSuggestionError,
    _safe_float,
    assign_cluster_to_person,
    accept_person_suggestion_assignments,
    build_folder_tree,
    count_filename_rename_candidates,
    delete_image,
    create_cluster_from_faces,
    create_manual_face,
    assign_faces_to_person,
    auto_tune_cluster_distance_threshold,
    get_faces_for_review_group,
    get_face_preview_source,
    get_image_detail_rows,
    get_image_preview_source,
    get_recorded_face_boxes,
    get_available_image_path,
    open_available_image_file,
    invalidate_image_query_cache,
    invalidate_person_suggestion_epoch,
    get_person_suggestion_epoch,
    is_person_suggestion_epoch_current,
    get_cluster_faces,
    get_cluster_overview,
    get_cluster_summary,
    get_cluster_distance_threshold,
    get_clustering_profile,
    CLUSTERING_RECIPE_VERSION,
    complete_clustering_recipe,
    get_clustering_recipe_state,
    prepare_clustering_recipe,
    get_automatic_update_checks,
    get_last_seen_changelog_version,
    get_skipped_update_version,
    list_face_review_groups,
    get_file_log_level,
    get_ui_appearance,
    get_filename_person_block_separator,
    get_filename_person_name_form,
    get_filename_person_joiner,
    get_filename_person_suffix_format,
    list_image_locations,
    list_available_image_persons,
    list_filename_rename_candidates,
    MAX_PERSON_DIRECTORY_PAGE_SIZE,
    PendingImageRenameError,
    StalePersonRenameTargetError,
    PersonChangedError,
    PERSON_NAME_PART_FIELDS,
    get_person_directory_entry,
    get_person_faces,
    list_person_directory,
    list_images_page,
    list_cluster_summaries,
    list_persons,
    get_person_suggestion_snapshot,
    list_review_suggestions,
    mark_faces_with_review_status,
    move_faces_to_unnamed,
    dismiss_person_suggestion,
    dismiss_review_suggestion,
    accept_review_suggestions,
    normalize_face_review_group,
    normalize_face_status_filters,
    preview_image_location_renames,
    list_interrupted_image_renames,
    quarantine_restored_rename_intents,
    recover_interrupted_image_renames,
    rename_cluster,
    rename_person,
    update_person_names,
    preview_person_names,
    delete_person,
    rename_image_locations_to_match_people,
    restore_faces_to_manual_review,
    save_missing_image_geometry,
    remove_faces_from_cluster,
    count_reclusterable_faces,
    count_scoped_reclusterable_faces,
    recluster_all_active_faces,
    repair_active_inbox_faces,
    refresh_pending_person_suggestions,
    set_cluster_distance_threshold,
    set_trusted_assignment_examples,
    set_clustering_strictness,
    set_automatic_update_checks,
    set_last_seen_changelog_version,
    set_skipped_update_version,
    set_file_log_level,
    set_ui_accent,
    set_ui_theme,
    set_filename_person_block_separator,
    set_filename_person_name_form,
    set_filename_person_joiner,
    set_filename_person_suffix_format,
)

configure_error_logging()
install_global_exception_hooks()
logger = logging.getLogger("face_manager.api")

def validate_database_file(path: Path) -> dict[str, int]:
    """Verify a SQLite snapshot without modifying it and return its summary."""
    required = {
        "image": {"id", "path", "directory", "filename"},
        "face": {"id", "image_id", "cluster_id", "bbox_x", "bbox_y", "bbox_w", "bbox_h"},
        "cluster": {"id", "label", "person_id"},
        "person": {"id", "name"},
    }
    conn = None
    try:
        conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        conn.execute("PRAGMA trusted_schema = OFF")
        if conn.execute("PRAGMA user_version").fetchone()[0] > SCHEMA_VERSION:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Diese Sicherung wurde mit einer neueren Version von Face Manager erstellt. "
                    "Installiere die aktuelle Version, um sie wiederherzustellen."
                ),
            )
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
        if conn.execute("PRAGMA quick_check(1)").fetchone() != ("ok",):
            raise sqlite3.DatabaseError("Database integrity check failed")
        table_names = {row[0] for row in rows}
        if any(table not in table_names or not columns.issubset({
            row[1] for row in conn.execute(f"PRAGMA table_info({table})")
        }) for table, columns in required.items()):
            raise HTTPException(
                status_code=400,
                detail="In der ausgewählten Datei fehlen benötigte Face-Manager-Daten.",
            )
        return {
            "photos": conn.execute("SELECT COUNT(*) FROM image").fetchone()[0],
            "people": conn.execute("SELECT COUNT(*) FROM person").fetchone()[0],
            "albums": conn.execute("SELECT COUNT(*) FROM album").fetchone()[0] if "album" in table_names else 0,
        }
    except sqlite3.DatabaseError as exc:
        raise HTTPException(
            status_code=400,
            detail="Die ausgewählte Datei ist keine gültige Face-Manager-Sicherung.",
        ) from exc
    finally:
        if conn is not None:
            conn.close()


def _refuse_newer_library(error: LibraryNewerThanAppError) -> None:
    """Keep a library from a newer app closed and unchanged."""
    logger.error(
        "Library schema version %s at %s is newer than supported version %s; it stays closed",
        error.library_version, DB_PATH, error.supported_version,
    )
    library.set_recovery_required(True, reason=error.reason)


_embedding_space_lock = threading.Lock()
_embedding_space_status: tuple[str, int] | None = None


def _refresh_embedding_space_status(space: str | None = None) -> tuple[str, int] | None:
    """Count stored embeddings from another model setup and log them once."""
    global _embedding_space_status
    space = space or get_active_embedding_space() or CANONICAL_EMBEDDING_SPACE
    try:
        with closing(get_conn()) as conn:
            mismatches = count_embedding_space_mismatches(conn, space)
    except sqlite3.Error:
        logger.warning("Could not check the embedding space of stored faces", exc_info=True)
        return None
    if mismatches:
        logger.warning(
            "%s stored faces were analyzed with a different face model setup than %s", mismatches, space,
        )
    with _embedding_space_lock:
        _embedding_space_status = (space, mismatches)
    return _embedding_space_status


def _embedding_space_details() -> dict:
    space = get_active_embedding_space() or CANONICAL_EMBEDDING_SPACE
    with _embedding_space_lock:
        status = _embedding_space_status
    if status is None or status[0] != space:
        status = _refresh_embedding_space_status(space)
    return {
        "embedding_space": space,
        "embedding_space_mismatch_count": status[1] if status is not None else None,
    }


_startup_database = Path(DB_PATH)
_recovered_at_startup = None
try:
    _recovered_at_startup = recover_interrupted_restore(_startup_database, validate_database_file)
    if _recovered_at_startup is RestoreOutcome.ROLLBACK:
        init_db(recover=False, scan_sources=False)
        commit_restore(_startup_database)
except LibraryNewerThanAppError as error:
    _refuse_newer_library(error)
except (LibraryRecoveryError, OSError, HTTPException, sqlite3.Error):
    logger.exception("The interrupted library restore requires attention")
    library.set_recovery_required(True)
if not library.recovery_required and _recovered_at_startup is None:
    try:
        init_db(scan_sources=False)
    except LibraryNewerThanAppError as error:
        _refuse_newer_library(error)
if not library.recovery_required:
    _refresh_embedding_space_status()

_import_activity_lock = threading.Lock()
_import_progress_review_cache = AppCache(default_ttl_seconds=1.0, max_entries=4, max_bytes=128 * 1024)
_import_was_busy = False
_last_import_progress: dict[str, tuple[int, int]] = {}
_version_clustering_lock = threading.Lock()
_version_clustering_pending = False
_imports_finalizing = 0
_pending_image_geometry: OrderedDict[tuple[int, str], tuple[int, int, int]] = OrderedDict()
_image_geometry_timer: threading.Timer | None = None
_IMAGE_GEOMETRY_RETRY_SECONDS = 1.0
_IMAGE_GEOMETRY_RETRY_BATCH = 32
_MAX_PENDING_IMAGE_GEOMETRY = 1024
PERSON_SUGGESTIONS_PENDING_HEADER = "X-Person-Suggestions-Pending"
PERSON_SUGGESTIONS_REVIEWABLE_HEADER = "X-Person-Suggestions-Reviewable"
ASSIGNMENT_LIBRARY_ID_HEADER = "X-Assignment-Library-Id"


def _describe_background_activity() -> str | None:
    """Describe background work for the UI. No longer gates any write."""
    if _imports_finalizing > 0:
        return (
            "Der Bildimport wird gerade sicher abgeschlossen und die Ansichten "
            "werden aktualisiert. Bitte warten Sie einen kurzen Moment."
        )
    if import_queue.has_work():
        return (
            "Ein Bildimport läuft oder wartet. Diese Änderung ist vorübergehend "
            "gesperrt, damit keine Zuordnungen verloren gehen. Bitte warten Sie, "
            "bis der Import abgeschlossen ist."
        )
    auto_cluster_snapshot = auto_cluster_queue.snapshot()
    task = (
        auto_cluster_snapshot.get("task")
        if isinstance(auto_cluster_snapshot, dict)
        else None
    )
    if task and task.get("status") in {"queued", "running", "paused", "cancelling"}:
        return (
            "Die Gesichtscluster werden gerade im Hintergrund aktualisiert. "
            "Diese Änderung ist vorübergehend gesperrt. Die Ansicht wird nach "
            "Abschluss automatisch neu geladen."
        )
    return None


# How long an interactive write waits for a background pass to step aside.
CLUSTER_YIELD_TIMEOUT_SECONDS = 2.0
INTERACTIVE_LIBRARY_LOCK_TIMEOUT_SECONDS = .15
INTERACTIVE_SQLITE_BUSY_TIMEOUT_MS = 250


def _library_write_busy() -> HTTPException:
    return HTTPException(
        status_code=503,
        detail="Die Bibliothek speichert gerade andere Änderungen. Versuche es gleich erneut.",
        headers={"Retry-After": "2"},
    )


def _raise_if_sqlite_write_busy(error: sqlite3.OperationalError) -> None:
    if sqlite_is_busy(error):
        raise _library_write_busy() from error


@contextmanager
def _handle_sqlite_write_contention():
    """Report a busy write after its transaction has rolled back."""
    try:
        yield
    except PersonSuggestionBusyError as error:
        raise _library_write_busy() from error
    except sqlite3.OperationalError as error:
        _raise_if_sqlite_write_busy(error)
        raise


@contextmanager
def _interactive_library_write():
    if not library.write_lock.acquire(timeout=INTERACTIVE_LIBRARY_LOCK_TIMEOUT_SECONDS):
        raise _library_write_busy()
    try:
        with sqlite_busy_timeout(INTERACTIVE_SQLITE_BUSY_TIMEOUT_MS):
            yield
    finally:
        library.write_lock.release()


def safe_cluster_mutation(function=None, *, interactive=False, cancel_reclustering=True):
    """Give interactive writes priority over background clustering.

    Reclustering is a low-priority optimisation, so it must never block the
    user. Operations that need exclusive clustering access ask the pass to
    stop. Review writes can run alongside snapshot-validated clustering.
    """
    if function is None:
        return partial(safe_cluster_mutation, interactive=interactive, cancel_reclustering=cancel_reclustering)

    @wraps(function)
    def guarded(*args, **kwargs):
        generation = library.get_generation()
        if cancel_reclustering:
            auto_cluster_queue.request_cancel(timeout=0 if interactive else CLUSTER_YIELD_TIMEOUT_SECONDS)
        with (_interactive_library_write() if interactive else library.write_lock):
            library.get_generation(generation)
            return function(*args, **kwargs)

    return guarded


def guard_import_library_change(function):
    """Keep import controls out of the database replacement transaction."""
    @wraps(function)
    def guarded(*args, **kwargs):
        generation = library.get_generation()
        with library.write_lock:
            library.get_generation(generation)
            return function(*args, **kwargs)

    return guarded


def _publish_imports(*, library_replaced: bool = False) -> None:
    """Push the current import-queue snapshot to subscribed clients."""
    global _import_was_busy, _last_import_progress
    snapshot = import_queue.snapshot()
    _add_import_review_summaries(
        snapshot, progress=not library_replaced and bool(snapshot.get("running_count")),
    )
    event_hub.publish("imports", snapshot)
    busy = bool(
        snapshot.get("running_count")
        or snapshot.get("queued_count")
        or snapshot.get("paused_count")
    )
    current_progress = {
        str(job.get("id")): (
            int(job.get("processed_images") or 0),
            int(job.get("processed_faces") or 0),
        )
        for job in snapshot.get("jobs", [])
        if isinstance(job, dict) and job.get("id") is not None
    }
    with _import_activity_lock:
        became_idle = not library_replaced and _import_was_busy and not busy
        library_grew = not library_replaced and any(
            progress > _last_import_progress.get(job_id, (0, 0))
            for job_id, progress in current_progress.items()
        )
        _import_was_busy = busy
        _last_import_progress = current_progress
    if library_grew:
        _publish_background_cluster_progress_throttled()
    if became_idle:
        app_cache.clear()
        notify_clusters_changed("import_completed")
        if not schedule_version_clustering_upgrade():
            mark_cluster_assignments_dirty("import_completed")
        # Release any clustering task that was queued while the import ran and
        # let the thumbnail warmer start immediately instead of on its next poll.
        auto_cluster_queue.notify_ready()
        face_thumbnail_warmup_queue.wake()
        image_path_cleanup.schedule("import_completed", delay_seconds=15.0)


def _publish_autocluster() -> None:
    """Push the current autocluster snapshot to subscribed clients."""
    event_hub.publish("autocluster", auto_cluster_queue.snapshot())


def _publish_thumbnail_warmup() -> None:
    """Push the current thumbnail-warmup snapshot to subscribed clients."""
    event_hub.publish("thumbnail-warmup", face_thumbnail_warmup_queue.snapshot())


def _begin_import_finalization() -> None:
    """Block interactive writes before an import stops reporting as active."""
    global _imports_finalizing
    with library.write_lock:
        _imports_finalizing += 1


def _end_import_finalization() -> None:
    """Release writes only after import and cluster events were published."""
    global _imports_finalizing
    with library.write_lock:
        _imports_finalizing = max(0, _imports_finalizing - 1)
    # Finalization no longer blocks the writer; start any deferred clustering.
    auto_cluster_queue.notify_ready()
    person_suggestion_worker.wake()
    _wake_photo_indexes()


def notify_clusters_changed(reason: str, *, source: str | None = None) -> None:
    """Broadcast that cluster/person/image data changed so clients refetch.

    Args:
        reason: Short label describing what triggered the change.
    """
    if reason != "background_progress":
        _import_progress_review_cache.clear()
        shared_library_preview.library_changed()
    library.publish_active_cluster_change(reason, source=source)


def _publish_background_cluster_progress(source: str) -> None:
    """Invalidate and broadcast a committed background-work checkpoint."""
    app_cache.clear()
    notify_clusters_changed("background_progress", source=source)


# Background workers emit progress far faster than the UI needs it, and each
# emission rebuilds a full snapshot. Coalesce those bursts to a few per second
# (transitions and the final state are always delivered by the trailing run).
_publish_imports_throttled = TrailingThrottle(_publish_imports, interval=0.2)
_publish_autocluster_throttled = TrailingThrottle(_publish_autocluster, interval=0.2)
_publish_background_cluster_progress_throttled = TrailingThrottle(
    partial(_publish_background_cluster_progress, "import"),
    # A checkpoint invalidates several potentially large query caches. Keep
    # imports live, but batch adjacent images so the UI cannot turn a fast
    # import into a continuous stream of expensive overview rebuilds.
    interval=2.0,
)


_publish_recluster_progress_throttled = TrailingThrottle(
    partial(_publish_background_cluster_progress, "recluster"), interval=2.0,
)


def _notify_recluster_commit(_processed_faces: int, _total_faces: int) -> None:
    """Publish reclustering only after a group transaction is visible."""
    _publish_recluster_progress_throttled()


_shared_analysis = SharedImportAnalysis(
    shared_library_preview.analysis_share, available_shares=shared_library_preview.analysis_shares,
    on_reused=shared_library_preview.note_analysis_peer, dispatch=shared_library_preview.dispatch_analysis,
)
photo_work = PhotoWork()


def _library_work_allowed() -> bool:
    return not library.restoring and not library.recovery_required and not photo_work.installing


def _import_compute_slot():
    return photo_work.slot(
        "import-inference", _library_work_allowed,
        cost=WorkCost(memory_mib=192, gpu=int(get_compute_mode() == "gpu")),
        foreground_job=True, yield_to_foreground=True,
    )


_import_processor = ImportProcessor(
    shared_analysis=_shared_analysis, work_slot=_import_compute_slot,
    input_slot=lambda: photo_work.slot(
        "import-source", _library_work_allowed,
        cost=WorkCost(cpu=0, memory_mib=96, io=1), foreground_job=True, yield_to_foreground=True,
    ),
    write_slot=lambda: photo_work.import_writer_slot(_library_work_allowed),
    slot_waiter=photo_work,
    observe=partial(photo_work.observe, "import-image"),
)


import_queue = ImportQueue(
    auto_start=False,
    processor=_import_processor,
    on_change=_publish_imports_throttled,
    on_before_terminal=_begin_import_finalization,
    on_after_terminal=_end_import_finalization,
    source_resume_lock=library.write_lock,
    may_dispatch=_library_work_allowed,
    load_existing=not library.recovery_required and _recovered_at_startup is not RestoreOutcome.EXTERNAL,
)


def _source_scan_idle() -> bool:
    if not _library_work_allowed() or _imports_finalizing:
        return False
    return not import_queue.has_work(include_paused=False)


def _source_scan_generation(expected=None):
    if photo_work.installing:
        raise HTTPException(409, "Face Manager wird für das Update geschlossen.")
    return library.get_generation(expected)


def _publish_import_source_scan(source_id, status, processed, unavailable=0) -> None:
    event_hub.publish("import_sources", {"id": source_id})
    background_activities.update(BackgroundActivity(
        id=source_id, kind="import_source_scan", status=status, processed=processed,
        total=0, unavailable=unavailable,
        finished_at=datetime.now(timezone.utc).isoformat() if status != "running" else None,
    ))


def _source_locations_changed() -> None:
    invalidate_image_query_cache()
    app_cache.clear()
    notify_clusters_changed("image_path_cleanup")


import_sources = ImportSources(
    library_lock=library.write_lock, generation=_source_scan_generation, is_idle=_source_scan_idle,
    enqueue=lambda path, **options: import_queue.enqueue(path, **options),
    relocate=lambda old, new, **options: import_queue.relocate_source(old, new, **options),
    suffixes=ImportProcessor.IMAGE_SUFFIXES, publish=_publish_import_source_scan, changed=_source_locations_changed,
    work_slot=lambda: photo_work.slot(
        "source-inventory", _source_scan_idle, cost=WorkCost(memory_mib=32, io=1),
    ),
)


def _handle_autocluster_success(_repaired_faces: int) -> None:
    """Refresh resources and continue a version migration waiting for idleness."""
    reset_import_resources()
    app_cache.clear()
    notify_clusters_changed("autocluster")
    # Newly rebuilt clusters mean new faces to preview; warm them right away.
    face_thumbnail_warmup_queue.wake()
    if _version_clustering_pending:
        schedule_version_clustering_upgrade()


def _reclustering_writer_available() -> bool:
    """Return whether the single SQLite writer is free for a clustering pass.

    Active imports and their finalization take priority. Parked jobs do
    not occupy a worker or hold a database connection.
    """
    return _source_scan_idle()


def _recluster_work_slot(*, manual: bool = False):
    return photo_work.slot(
        "recluster", lambda: _reclustering_writer_available() and _review_changes_settled(),
        cost=WorkCost(memory_mib=256),
        foreground_job=manual,
    )


auto_cluster_queue = AutoClusterQueue(
    repair_callable=partial(
        repair_active_inbox_faces, work_slot=_recluster_work_slot,
        observe=partial(photo_work.observe, "inbox-repair"),
    ),
    on_success=_handle_autocluster_success,
    on_change=_publish_autocluster_throttled,
    ready_gate=_reclustering_writer_available,
)


def is_backend_idle_for_thumbnail_warmup() -> bool:
    """Return whether low-priority thumbnail warming may run."""
    if not _source_scan_idle():
        return False

    auto_cluster_snapshot = auto_cluster_queue.snapshot()
    task = auto_cluster_snapshot.get("task")
    if task and task.get("status") in {"queued", "running", "paused", "cancelling"}:
        return False
    return True


face_thumbnail_warmup_queue = FaceThumbnailWarmupQueue(
    is_idle=lambda: is_backend_idle_for_thumbnail_warmup() and not photo_work.boosted(),
    on_change=_publish_thumbnail_warmup,
    source_available=lambda path: not photo_source_monitor.is_unavailable(path),
    work_slot=lambda: photo_work.slot(
        "thumbnail-warmup", _source_scan_idle, cost=WorkCost(memory_mib=96, io=1),
    ),
)


def is_backend_idle_for_path_cleanup() -> bool:
    """Keep filesystem validation behind all user-facing background work."""
    if not is_backend_idle_for_thumbnail_warmup():
        return False
    thumbnail_task = face_thumbnail_warmup_queue.snapshot().get("task") or {}
    return (
        thumbnail_task.get("status") not in {"queued", "running"}
        and not face_thumbnail_warmup_queue.has_active_batch()
    )


def _publish_image_path_cleanup(snapshot: dict) -> None:
    """Publish maintenance progress and refresh views after actual removals."""
    event_hub.publish("image-path-cleanup", snapshot)
    if snapshot.get("status") == "completed" and snapshot.get("removed_paths"):
        reset_import_resources()
        notify_clusters_changed("image_path_cleanup")

def _recover_renames_before_path_cleanup() -> None:
    try:
        result = recover_interrupted_image_renames()
    except (OSError, sqlite3.DatabaseError):
        logger.warning("Could not recover interrupted file renames", exc_info=True)
        return
    if result["resolved_count"]:
        notify_clusters_changed("image_rename_recovery")


image_path_cleanup = ImagePathCleanup(
    is_idle=is_backend_idle_for_path_cleanup,
    on_change=_publish_image_path_cleanup,
    before_scan=_recover_renames_before_path_cleanup,
    work_slot=lambda: photo_work.slot(
        "path-check", _source_scan_idle, cost=WorkCost(cpu=0, memory_mib=32, io=1),
    ),
)


def run_startup_repairs(reason: str = "startup") -> dict | None:
    """Schedule legacy inbox repair work without blocking app startup.

    The request is accepted even when an import is still resuming; the queue's
    readiness gate holds it until the writer is free.
    """
    task = auto_cluster_queue.start(reason, priority=PRIORITY_STARTUP_REPAIR)
    if task is not None:
        logger.info(
            "Scheduled auto-clustering repair task %s for %s stale inbox faces",
            task["id"],
            task["total_faces"],
        )
    return task


def schedule_full_recluster(
    reason: str = "cluster_assignment_change",
    scoped: bool = False,
) -> dict | None:
    """Schedule a rebuild of unassigned and per-person subclusters.

    The request is always accepted. When an import currently holds the writer
    the task is queued and starts automatically once the import finishes, so a
    user-triggered reclustering is never silently dropped.

    Args:
        scoped: Rebuild only the groups recorded as dirty instead of the whole
            library. Used for idle-triggered runs after assignment changes.
    """
    priority = PRIORITY_IDLE_RECLUSTER if scoped else PRIORITY_MANUAL_RECLUSTER
    task = auto_cluster_queue.start(
        reason,
        kind="full_recluster",
        count_callable=(
            count_scoped_reclusterable_faces if scoped else count_reclusterable_faces
        ),
        repair_callable=partial(
            recluster_all_active_faces, scoped=scoped,
            commit_callback=_notify_recluster_commit,
            work_slot=partial(_recluster_work_slot, manual=not scoped),
            observe=partial(photo_work.observe, "recluster"),
        ),
        priority=priority,
    )
    if task is not None:
        logger.info(
            "Scheduled full reclustering task %s (%s) for %s faces",
            task["id"],
            task["status"],
            task["total_faces"],
        )
    return task


def _apply_version_clustering_upgrade(progress_callback=None, cancel_token=None, stage_callback=None) -> int:
    """Apply the current clustering recipe, retaining committed work across restarts."""
    state = get_clustering_recipe_state()
    if state == "current":
        return 0
    if state == "needed":
        while cancel_token is None or not cancel_token.wait_if_paused():
            with _recluster_work_slot() as admitted:
                if admitted:
                    try:
                        auto_tune_cluster_distance_threshold()
                    except ValueError as exc:
                        logger.info("Skipped clustering upgrade auto-tune: %s", exc)
                    except Exception:
                        logger.exception("Clustering upgrade auto-tune failed; continuing with current profile")
                    if cancel_token is None or not cancel_token.is_set():
                        prepare_clustering_recipe()
                    break
            sleep(0.1)
    if cancel_token is not None and cancel_token.is_set():
        return 0
    rebuilt_faces = recluster_all_active_faces(
        progress_callback=progress_callback,
        cancel_token=cancel_token,
        scoped=True,
        stage_callback=stage_callback,
        finalize_pending=True,
        commit_callback=_notify_recluster_commit,
        work_slot=_recluster_work_slot,
        observe=partial(photo_work.observe, "recluster"),
    )
    if cancel_token is None or not cancel_token.is_set():
        if not complete_clustering_recipe():
            raise RuntimeError("Die Bibliothek hat sich während der Gruppierung geändert. Die Aktualisierung bleibt vorgemerkt.")
        logger.info("Applied clustering recipe %s to %s remaining faces", CLUSTERING_RECIPE_VERSION, rebuilt_faces)
    return rebuilt_faces


def schedule_version_clustering_upgrade() -> bool:
    """Schedule migration only when the clustering recipe needs to be applied.

    Returns ``True`` when a migration is needed (scheduled, deferred, or
    completed for an empty installation), and ``False`` when already applied.
    """
    global _version_clustering_pending
    with library.write_lock, _version_clustering_lock:
        state = get_clustering_recipe_state()
        if state == "current":
            _version_clustering_pending = False
            return False

        if import_queue.has_work(include_paused=False):
            _version_clustering_pending = True
            logger.info(
                "Deferred clustering recipe %s until imports are idle",
                CLUSTERING_RECIPE_VERSION,
            )
            return True

        count_faces = count_scoped_reclusterable_faces if state == "pending" else count_reclusterable_faces
        if state == "needed" and count_faces() <= 0:
            prepare_clustering_recipe()
            complete_clustering_recipe()
            _version_clustering_pending = False
            return True

        reason = f"clustering_recipe:{CLUSTERING_RECIPE_VERSION}"
        active = auto_cluster_queue.snapshot().get("task")
        if active and active.get("reason") == reason and active.get("status") in {"queued", "running", "paused"}:
            _version_clustering_pending = False
            return True
        task = auto_cluster_queue.start(
            reason,
            kind="full_recluster",
            count_callable=count_faces,
            repair_callable=_apply_version_clustering_upgrade,
            priority=PRIORITY_VERSION_UPGRADE,
            run_when_empty=state == "pending",
        )
        if task and task.get("reason") == reason:
            _version_clustering_pending = False
            logger.info(
                "Scheduled clustering recipe %s",
                CLUSTERING_RECIPE_VERSION,
            )
        else:
            _version_clustering_pending = True
        return True


def is_backend_idle_for_reclustering() -> bool:
    """Return whether low-priority assignment-triggered clustering may start."""
    if not _source_scan_idle():
        return False
    task = auto_cluster_queue.snapshot().get("task")
    return not (
        task
        and task.get("status") in {"queued", "running", "paused", "cancelling"}
    )


# A review session is full of short pauses, so the quiet period must be long
# enough that thinking time never triggers a rebuild.
IDLE_RECLUSTER_DEBOUNCE_SECONDS = 90.0
# A short quiet period lets an existing pass and derived reviews share a
# snapshot of several decisions. The longer idle delay still governs new passes.
REVIEW_QUIET_SECONDS = 4.0


def _schedule_idle_reclustering(reason: str) -> dict | bool | None:
    if get_clustering_recipe_state() == "pending" and schedule_version_clustering_upgrade():
        return True
    return schedule_full_recluster(reason, scoped=True)


idle_recluster_scheduler = IdleReclusterScheduler(
    is_backend_idle_for_reclustering,
    _schedule_idle_reclustering,
    debounce_seconds=IDLE_RECLUSTER_DEBOUNCE_SECONDS,
    has_work=lambda: get_clustering_recipe_state() == "pending" or bool(count_scoped_reclusterable_faces()),
)


def _review_changes_settled() -> bool:
    return idle_recluster_scheduler.changes_settled(REVIEW_QUIET_SECONDS)


def _person_suggestion_work_ready() -> bool:
    return (
        _review_changes_settled() and photo_work.may_start() and is_backend_idle_for_reclustering()
    )


def _refresh_person_suggestions_in_background() -> bool:
    with sqlite_busy_timeout(100):
        try:
            return refresh_pending_person_suggestions(can_publish=_person_suggestion_work_ready)
        except sqlite3.OperationalError as error:
            if not sqlite_is_busy(error):
                raise
            return False


person_suggestion_worker = PersonSuggestionWorker(
    _person_suggestion_work_ready,
    _refresh_person_suggestions_in_background,
    lambda: event_hub.publish("person-suggestions", {}),
    work_slot=lambda: photo_work.slot("person-suggestions", _person_suggestion_work_ready),
)
_next_face_calibration_check = 0.0


def _refresh_assignment_background() -> bool:
    global _next_face_calibration_check
    if refresh_assignment_review(_person_suggestion_work_ready):
        return True
    now = monotonic()
    if now >= _next_face_calibration_check:
        _next_face_calibration_check = now + 30.0
        refresh_face_calibration(_person_suggestion_work_ready)
    return refresh_assignment_review(_person_suggestion_work_ready, profile_comparisons=True)


assignment_review_worker = PersonSuggestionWorker(
    _person_suggestion_work_ready,
    _refresh_assignment_background,
    lambda: event_hub.publish("assignment-review", {}),
    interval_seconds=1.0,
    name="assignment-review",
    work_slot=lambda: photo_work.slot(
        "assignment-review", _person_suggestion_work_ready, cost=WorkCost(memory_mib=128),
    ),
)

geo_backfill.work_slot = lambda: photo_work.slot(
    "photo-metadata", lambda: _source_scan_idle() and not photo_work.boosted(),
    cost=WorkCost(memory_mib=64, io=1),
)

_VISUAL_FOREGROUND_PREFIXES = (
    "/api/images", "/api/map", "/api/albums", "/api/clusters", "/api/faces",
    "/api/person-directory", "/api/face-review-groups", "/api/person-suggestions",
    "/api/review-suggestions", "/api/image-renames", "/api/assignment-review",
    "/api/maintenance", "/api/database", "/api/visual-search/query", "/api/visual-search/example",
    "/api/semantic-search/query",
)
_VISUAL_BACKGROUND_POLLING = {
    "/api/assignment-review/status", "/api/maintenance/image-paths", "/api/database/export-status",
}


def _index_library_blocker() -> str | None:
    if library.restoring:
        return "library_restore"
    if library.recovery_required:
        return "library_recovery"
    if _imports_finalizing:
        return "import_finalizing"
    return None


def _index_shares_import() -> bool:
    return import_queue.has_work(include_paused=False)


def _visual_analysis_may_run() -> bool:
    return _index_library_blocker() is None and photo_work.may_start_index(sharing_import=_index_shares_import())


def _visual_scan_may_run() -> bool:
    return _source_scan_idle() and photo_work.may_start()


def _visual_index_slot(name: str):
    return photo_work.background_slot(
        lambda: _index_library_blocker() is None, name, sharing_import=_index_shares_import,
    )


def _visual_index_parallelism() -> int:
    return photo_work.parallelism(sharing_import=_index_shares_import())


_index_pixels = RegisteredPhotoPixels()


visual_search = VisualSearchService(
    get_data_root(),
    is_idle=_visual_analysis_may_run,
    can_scan=_visual_scan_may_run,
    decoded_pixels=_index_pixels,
    generation=library.get_generation,
    model_loader=lambda: load_visual_encoder(get_data_root()),
    encoder_version=VISUAL_ENCODER_VERSION, vector_dimensions=1280,
    on_unavailable=lambda path: photo_source_monitor.observe_failure(path),
    source_available=lambda path: not photo_source_monitor.is_unavailable(path),
    parallelism=_visual_index_parallelism,
    work_slot=partial(_visual_index_slot, "similarity-index"),
    preparation_slot=lambda: photo_work.index_preparation_slot(_visual_scan_may_run, "similarity-index"),
)
semantic_search = VisualSearchService(
    get_data_root(), index_name="semantic-search", fingerprints=False,
    is_idle=_visual_analysis_may_run,
    can_scan=_visual_scan_may_run,
    decoded_pixels=_index_pixels,
    generation=library.get_generation,
    model_loader=lambda: load_semantic_encoder(get_data_root(), reserve_memory=photo_work.reserve_model_memory),
    encoder_version=SEMANTIC_ENCODER_VERSION, vector_dimensions=768,
    on_unavailable=lambda path: photo_source_monitor.observe_failure(path),
    source_available=lambda path: not photo_source_monitor.is_unavailable(path),
    parallelism=_visual_index_parallelism,
    work_slot=partial(_visual_index_slot, "semantic-index"),
    preparation_slot=lambda: photo_work.index_preparation_slot(_visual_scan_may_run, "semantic-index"),
)


def _photo_indexes():
    return visual_search, semantic_search


def _wake_photo_indexes() -> None:
    for service in _photo_indexes():
        service.wake()


def _photo_source_roots() -> tuple[int, list[str]]:
    library.start_read()
    try:
        generation = library.get_generation()
        with closing(get_conn()) as conn:
            return generation, [row[0] for row in conn.execute("SELECT folder_path FROM import_source")]
    finally:
        library.finish_read()


def _probe_library_source(generation: int, path: str, stop: threading.Event):
    library.start_read()
    try:
        library.get_generation(generation)
        with closing(get_conn()) as conn:
            if not library_uses_photo_source(conn, path):
                return None
            expected = load_photo_source_expectation(
                conn, path, for_monitor=True, verified_photo=photo_source_monitor.verified_photo(generation, path),
            )
    finally:
        library.finish_read()
    result = probe_photo_source_isolated(path, expected=expected, stop=stop)
    library.get_generation(generation)
    new_mounts = tuple(mount for mount in result.observed_mounts if mount not in expected.known_mounts)
    if result.available and new_mounts:
        # A mount omitted from the warning check may still be in the history.
        with closing(get_conn()) as conn:
            recorded_mounts = {row[0] for row in conn.execute("SELECT path FROM photo_source_mount")}
        new_mounts = tuple(mount for mount in new_mounts if mount not in recorded_mounts)
    update_identity = (
        result.verified_original and expected.root_identity is not None and result.root_identity is not None
        and result.root_identity != expected.root_identity and result.mountpoint == expected.mountpoint
    )
    if result.available and (new_mounts or update_identity) and not stop.is_set():
        # A read-only filesystem probe must finish before taking the writer.
        with library.write_lock:
            library.get_generation(generation)
            with closing(get_conn()) as conn, conn:
                remember_source_mounts(conn, new_mounts)
                if update_identity:
                    # Remember an already registered root after verified recovery.
                    # Do not overwrite changes made by a concurrent source scan.
                    conn.execute(
                        """UPDATE import_source SET device = ?, inode = ?
                           WHERE folder_path = ? AND device = ? AND inode = ? AND mountpoint IS ?""",
                        (*map(str, result.root_identity), path, *map(str, expected.root_identity), expected.mountpoint),
                    )
    return result


def _photo_source_returned(generation: int, root: str) -> None:
    with library.write_lock:
        library.get_generation(generation)
        if not photo_source_monitor.running:
            return
        import_queue.retry_waiting_sources(root)
        import_sources.retry_offline_sources(root)
        photo_data_backfill.wake()
        geo_backfill.retry_unavailable(root)
        face_thumbnail_warmup_queue.retry_gallery_source(root)
        for service in _photo_indexes():
            service.retry_source(generation, root)


# SSE coalesces snapshots, so retain recent returns from distinct sources.
_photo_media_source_generation: int | None = None
_photo_media_sources: dict[str, str] = {}


def _photo_media_source_returned(generation: int, root: str) -> None:
    global _photo_media_source_generation
    with library.write_lock:
        library.get_generation(generation)
        if generation != _photo_media_source_generation:
            _photo_media_sources.clear()
            _photo_media_source_generation = generation
        _photo_media_sources.pop(root, None)
        _photo_media_sources[root] = uuid4().hex
        if len(_photo_media_sources) > 128:
            del _photo_media_sources[next(iter(_photo_media_sources))]
        event_hub.publish("photo-source-recovered", {
            "roots": dict(_photo_media_sources), "library_id": get_person_suggestion_epoch(),
        })

photo_source_monitor = PhotoSourceMonitor(
    roots=_photo_source_roots, probe=_probe_library_source,
    publish=lambda payload: event_hub.publish("photo-sources", payload),
    recovered=_photo_source_returned,
    media_recovered=_photo_media_source_returned,
)

def _photo_data_ready_for_derivatives(image_id: int) -> None:
    face_thumbnail_warmup_queue.retry_gallery((image_id,))
    _wake_photo_indexes()


photo_data_backfill = PhotoDataBackfill(
    generation=library.get_generation,
    write_lock=library.write_lock,
    work_slot=lambda: photo_work.slot(
        "photo-data-backfill", lambda: _source_scan_idle() and not photo_work.boosted(),
        cost=WorkCost(memory_mib=384, io=1),
    ),
    on_change=_photo_data_ready_for_derivatives,
    on_unavailable=photo_source_monitor.observe_failure,
)
geo_backfill.on_unavailable = photo_source_monitor.observe_failure


async def _watch_photo_work() -> None:
    while True:
        await asyncio.sleep(2)
        boost = photo_work.active_boost()
        if boost is None:
            continue
        try:
            if not await run_in_threadpool(_photo_work_pending) and photo_work.reset_boost(expected=boost):
                face_thumbnail_warmup_queue.wake()
        except (HTTPException, sqlite3.Error):
            # A temporary library transition is also observed by each worker.
            continue


def mark_cluster_assignments_dirty(reason: str) -> None:
    """Request one debounced reclustering run after assignment mutations."""
    idle_recluster_scheduler.mark_dirty(reason)
    person_suggestion_worker.wake()
    assignment_review_worker.wake()


def _assist_shared_imports(stop: threading.Event) -> None:
    next_folder = 0
    delay = 2
    while not stop.wait(delay):
        delay = 2
        bindings = tuple(binding for binding in shared_library_preview.analysis_shares() if not binding.assist_paused)
        if not bindings or not _reclustering_writer_available():
            continue
        binding = bindings[next_folder % len(bindings)]
        next_folder += 1
        try:
            _import_processor._acquire_processing_slot(stop)
            try:
                with photo_work.slot(
                    "shared-analysis", _reclustering_writer_available,
                    cost=WorkCost(memory_mib=192, gpu=int(get_compute_mode() == "gpu"), io=1),
                ) as admitted:
                    if admitted:
                        progress = _shared_analysis.assist(binding, _import_processor.resources.get_model, limit=1)
                        if progress["more"]:
                            delay = 0.25
            finally:
                _import_processor._release_processing_slot()
        except ImportCancelled:
            return
        except Exception:
            logger.warning("Could not assist a shared import", exc_info=True)
            stop.wait(5)


def _stop_background_workers(assist_thread: threading.Thread | None, timeout: float = 7.0) -> None:
    deadline = monotonic() + timeout
    workers = (
        import_queue, import_sources, auto_cluster_queue, *_photo_indexes(),
        person_suggestion_worker, assignment_review_worker, geo_backfill,
        image_path_cleanup, face_thumbnail_warmup_queue, shared_library_preview,
        photo_data_backfill, photo_source_monitor,
    )
    idle_recluster_scheduler.stop()
    for worker in workers:
        worker.request_stop()
    photo_work.wake_waiters()
    with library.state_lock:
        global _image_geometry_timer
        if _image_geometry_timer is not None:
            _image_geometry_timer.cancel()
            _image_geometry_timer = None
        _pending_image_geometry.clear()
    for worker in workers:
        try:
            stopped = worker.stop(timeout=max(0.0, deadline - monotonic()))
            if stopped is False and getattr(worker, "running", True):
                logger.warning("Shutdown deadline reached for %s", type(worker).__name__)
        except Exception:
            logger.exception("Could not stop %s cleanly during shutdown", type(worker).__name__)
    if assist_thread is not None:
        assist_thread.join(timeout=max(0.0, deadline - monotonic()))
        if assist_thread.is_alive():
            logger.warning("Shared photo analysis did not finish before shutdown")
    for publish in (
        _publish_imports_throttled, _publish_autocluster_throttled,
        _publish_background_cluster_progress_throttled, _publish_recluster_progress_throttled,
    ):
        publish.flush()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Run the durable import worker for the application lifetime.

    Args:
        _app: FastAPI application managed by this lifespan.

    Yields:
        Control while the application is accepting requests.
    """
    assist_stop = threading.Event()
    assist_thread = None
    photo_work_watch = None
    recovery_watch = None
    lan_access = getattr(_app.state, "lan_access", None)

    def start_library_workers() -> None:
        nonlocal assist_thread, photo_work_watch
        auto_cluster_queue.resume_after_shutdown()
        idle_recluster_scheduler.start()
        _publish_imports(library_replaced=True)
        import_queue.start()
        import_sources.start()
        photo_source_monitor.start()
        photo_data_backfill.start()
        if not schedule_version_clustering_upgrade():
            run_startup_repairs()
            idle_recluster_scheduler.resume_pending()
        face_thumbnail_warmup_queue.start()
        person_suggestion_worker.start()
        assignment_review_worker.start()
        shared_library_preview.start()
        if shared_library_preview.analysis_available():
            assist_thread = threading.Thread(
                target=_assist_shared_imports, args=(assist_stop,), name="shared-photo-analysis", daemon=True,
            )
            assist_thread.start()
        geo_backfill.start()
        image_path_cleanup.resume()
        pending_renames = list_interrupted_image_renames()["pending_count"]
        image_path_cleanup.schedule("startup", delay_seconds=0.0 if pending_renames else 60.0)
        _wake_photo_indexes()
        photo_work_watch = asyncio.create_task(_watch_photo_work())

    async def start_after_recovery() -> None:
        while True:
            if not library.recovery_required and library.write_lock.acquire(blocking=False):
                try:
                    if not library.restoring and not library.recovery_required:
                        start_library_workers()
                        notify_clusters_changed("database_import")
                        return
                finally:
                    library.write_lock.release()
            await asyncio.sleep(0.25)

    photo_work.reopen()
    try:
        photo_work.set_idle_acceleration(load_ui_preferences().get("photo_work_idle_acceleration") is True)
    except (OSError, sqlite3.Error, ValueError):
        photo_work.set_idle_acceleration(False)
        logger.warning("Could not read the idle photo work preference", exc_info=True)
    try:
        try:
            event_hub.bind_loop(asyncio.get_running_loop())
            schedule_preview_cache_cleanup()
            update_manager.cleanup_cache(get_data_root() / "updates", APP_VERSION)
            if library.recovery_required:
                recovery_watch = asyncio.create_task(start_after_recovery())
            else:
                start_library_workers()
            if lan_access is not None:
                await lan_access.attach()
        except Exception:
            logger.exception("Could not start import queue during application startup")
            raise
        yield
    finally:
        try:
            if lan_access is not None:
                await lan_access.close()
        finally:
            photo_work.close()
            assist_stop.set()
            if recovery_watch is not None:
                recovery_watch.cancel()
                await asyncio.gather(recovery_watch, return_exceptions=True)
            if photo_work_watch is not None:
                photo_work_watch.cancel()
                await asyncio.gather(photo_work_watch, return_exceptions=True)
            await run_in_threadpool(_stop_background_workers, assist_thread)


def configure_cors(application: FastAPI) -> None:
    """Allow browser access from the app's origin and explicitly configured origins."""
    configured = os.environ.get("FACE_MANAGER_ALLOWED_ORIGINS", "")
    allowed_origins = [
        origin for origin in (value.strip() for value in configured.split(","))
        if origin.startswith(("http://", "https://")) and "*" not in origin
    ]
    application.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[
            PREVIEW_PROOF_HEADER, PREVIEW_ORIGINAL_HEADER,
            PERSON_SUGGESTIONS_PENDING_HEADER, PERSON_SUGGESTIONS_REVIEWABLE_HEADER, ASSIGNMENT_LIBRARY_ID_HEADER,
        ],
    )


app = FastAPI(title="Face Manager API", version=APP_VERSION, lifespan=lifespan)
configure_cors(app)
app.include_router(create_visual_search_router(visual_search))
app.include_router(create_semantic_search_router(semantic_search, get_data_root()))


def _photo_work_pending() -> bool:
    return any(service.background_pending() for service in _photo_indexes())


@app.get("/api/photo-sources/availability")
def photo_source_status(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return photo_source_monitor.snapshot()


@app.post("/api/photo-sources/recheck", status_code=202)
def recheck_photo_sources():
    photo_source_monitor.retry()
    return {"scheduled": True}


@app.get("/api/photo-work/status")
def photo_work_status():
    boost = photo_work.active_boost()
    if boost is not None and not library.restoring and not _photo_work_pending():
        if photo_work.reset_boost(expected=boost):
            face_thumbnail_warmup_queue.wake()
    return _photo_work_status()


def _photo_work_status():
    return photo_work.status(sharing_import=_index_shares_import(), index_blocked_reason=_index_library_blocker())


@app.post("/api/photo-work/interaction", status_code=204)
async def note_photo_work_interaction():
    photo_work.note_interaction()
    return Response(status_code=204)


@app.post("/api/photo-work/boost")
def boost_photo_work(until_complete: bool = False):
    library.get_generation()
    if not _photo_work_pending():
        raise HTTPException(409, "Aktiviere oder setze zuerst eine Fotosuche fort, die noch vorbereitet wird.")
    photo_work.boost(until_complete=until_complete)
    _wake_photo_indexes()
    return _photo_work_status()


@app.delete("/api/photo-work/boost")
def stop_photo_work_boost():
    photo_work.reset_boost()
    face_thumbnail_warmup_queue.wake()
    return _photo_work_status()


@app.get("/api/photo-work/metrics")
def photo_work_metrics(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return photo_work.measurements()


_RECOVERY_ENDPOINTS = {
    "/api/version", "/api/photo-work/status", "/api/photo-work/metrics", "/api/database/import",
    "/api/database/restore-preview", "/api/database/restore-backup", "/api/database/restore-backup/file",
}


def _request_metric(path: str, method: str) -> str:
    if path.startswith("/api/map"):
        return "map"
    if method == "POST" and path in _INTERACTIVE_SEARCH_POSTS:
        return "photo-search"
    if method in {"GET", "HEAD"} and (
        "thumbnail" in path or "preview" in path or path.endswith(("/content", "/file", "/original"))
    ):
        return "preview"
    return "library-read" if method in {"GET", "HEAD"} or method == "POST" and path in _READ_ONLY_POSTS else "library-action"


_INTERACTIVE_SEARCH_POSTS = frozenset({
    "/api/visual-search/query",
    "/api/visual-search/example",
    "/api/semantic-search/query",
})

_READ_ONLY_POSTS = _INTERACTIVE_SEARCH_POSTS | {
    "/api/images/search",
    "/api/map/images/selection",
    "/api/map/points/selection",
}

_PHOTO_WORK_CONTROLS = {
    "/api/updates/install",
    "/api/photo-work/interaction",
    "/api/photo-work/boost",
}


@app.middleware("http")
async def log_unhandled_request_errors(request: Request, call_next):
    """Log unexpected request failures and return a stable JSON response."""
    path = request.scope["path"]
    read_request = request.method in {"GET", "HEAD"}
    purpose = request.headers.get("sec-purpose", request.headers.get("purpose", ""))
    prefetch = read_request and purpose.partition(";")[0].strip().lower() == "prefetch"
    track_foreground = path.startswith(_VISUAL_FOREGROUND_PREFIXES) and (
        not read_request or path not in _VISUAL_BACKGROUND_POLLING
    ) and not prefetch
    interactive_search = request.method == "POST" and path in _INTERACTIVE_SEARCH_POSTS
    original_read = read_request and bool(re.fullmatch(r"/api/images/[^/]+/(file|original)", path))
    interactive_read = interactive_search or (track_foreground and original_read)
    read_only_post = request.method == "POST" and path in _READ_ONLY_POSTS
    mutation = (path.startswith("/api/") and request.method in {"POST", "PUT", "PATCH", "DELETE"}
                and not read_only_post and path not in _PHOTO_WORK_CONTROLS)
    if not photo_work.begin_request(foreground=track_foreground, mutation=mutation, interactive_read=interactive_read):
        return JSONResponse(status_code=409, content={"detail": "Face Manager wird geschlossen."})
    started = monotonic()
    read_admitted = False
    try:
        if path.startswith("/api/") and path not in _RECOVERY_ENDPOINTS:
            try:
                # The example route reads a streamed upload before opening any
                # library snapshot. Let its service hold the generation fence.
                if read_request or (read_only_post and path != "/api/visual-search/example"):
                    library.start_read()
                    read_admitted = True
                else:
                    library.get_generation()
            except HTTPException as error:
                content = {"detail": error.detail}
                if error.status_code == 503 and library.recovery_required:
                    content["code"] = "library_recovery_required"
                    content["reason"] = library.recovery_reason
                return JSONResponse(status_code=error.status_code, content=content)
        response = await call_next(request)
        if (response.status_code >= 400 and request.method in {"GET", "HEAD"}
                and re.fullmatch(r"/api/images/[^/]+/(file|thumbnail)", path)):
            # An absent source or queue saturation can clear at any time.
            response.headers["Cache-Control"] = "no-store"
        return response
    except HTTPException:
        raise
    except Exception:
        logger.exception(
            "Unhandled API error for %s %s",
            request.method,
            request.url.path,
        )
        return JSONResponse(
            {
                "detail": (
                    "Internal server error. Face Manager attempted to recover "
                    "automatically. See the error log for details."
                )
            },
            status_code=500,
        )
    finally:
        if read_admitted:
            library.finish_read()
        if track_foreground:
            photo_work.observe(_request_metric(path, request.method), "response", monotonic() - started)
        photo_work.end_request(foreground=track_foreground, mutation=mutation, interactive_read=interactive_read)

# -----------------------------
# PROCESSING
# -----------------------------


@app.get("/api/version")
def api_version():
    """Return the application version.

    Returns:
        Version metadata for frontend diagnostics.
    """
    return {"version": APP_VERSION}


@app.get("/api/changelog/current")
def api_current_changelog():
    """Return unseen release notes up to the running version.

    After an update that skipped several releases the user must see every
    intermediate version's notes, not only the newest. On a fresh install
    (no recorded last-seen version) only the running version is offered so the
    first launch does not dump the entire history. An empty first library is
    marked separately so the UI can give the import and help entry priority.
    """
    last_seen = get_last_seen_changelog_version()
    fresh_install = False
    if last_seen is None:
        with closing(get_conn()) as connection:
            fresh_install = connection.execute("SELECT 1 FROM image LIMIT 1").fetchone() is None
    try:
        document = load_changelog(get_changelog_path())
    except (ChangelogError, OSError):
        logger.exception("Could not load release notes for version %s", APP_VERSION)
        document = None

    versions: list[dict] = []
    if document is not None:
        try:
            current_version = parse_semver(APP_VERSION)
        except ValueError:
            current_version = None
        try:
            seen_version = parse_semver(last_seen) if last_seen else None
        except ValueError:
            seen_version = None

        for release in released_versions(document):
            try:
                release_version = parse_semver(release["version"])
            except ValueError:
                continue
            if current_version is not None and release_version > current_version:
                continue
            if seen_version is None:
                # Without a recorded history only surface the running version.
                if current_version is not None and release_version != current_version:
                    continue
            elif release_version <= seen_version:
                continue
            versions.append(release)

    if not versions:
        # Preserve a stable shape so the UI can distinguish "nothing new" from
        # a changelog that failed to load.
        current = find_release(document, APP_VERSION) if document is not None else None
        versions = [current] if current else []

    return {
        "versions": versions,
        "seen": last_seen == APP_VERSION,
        "fresh_install": fresh_install,
    }


@app.get("/api/changelog")
def api_full_changelog():
    """Return the complete released changelog history, newest first."""
    try:
        document = load_changelog(get_changelog_path())
    except (ChangelogError, OSError) as exc:
        logger.exception("Could not load full changelog")
        raise HTTPException(status_code=503, detail="Das Änderungsprotokoll konnte nicht geladen werden.") from exc
    return {"versions": released_versions(document)}


@app.post("/api/changelog/current/acknowledge")
def api_acknowledge_current_changelog():
    """Remember that the running version's notes were dismissed."""
    generation = library.get_generation()
    with _handle_sqlite_write_contention(), _interactive_library_write():
        library.get_generation(generation)
        set_last_seen_changelog_version(APP_VERSION)
    return {"version": APP_VERSION, "seen": True}


@app.get("/api/updates/check")
def api_check_updates(force: bool = Query(False)):
    """Check the latest public GitHub release, cached for one hour."""
    enabled = get_automatic_update_checks()
    if not enabled and not force:
        return {
            "enabled": False,
            "current_version": APP_VERSION,
            "update_available": False,
            "check_interval_seconds": 60 * 60,
        }
    try:
        result = update_manager.check(
            APP_VERSION,
            get_build_variant(),
            force=force,
        )
    except UpdateError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    result["enabled"] = enabled
    result["skipped"] = get_skipped_update_version() == result["latest_version"]
    result["can_install"] = update_manager.can_install()
    result["check_interval_seconds"] = 60 * 60
    return result


@app.post("/api/updates/skip")
def api_skip_update(data: dict = Body(...)):
    """Suppress one offered release while allowing later releases through."""
    version = str(data.get("version") or "").strip()
    try:
        if parse_semver(version) <= parse_semver(APP_VERSION):
            raise UpdateError("Es kann nur eine neuere Version übersprungen werden.")
        update_manager.get_cached_release(version)
    except UpdateError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    with library.write_lock:
        set_skipped_update_version(version)
    return {"version": version, "skipped": True}


@app.post("/api/updates/download")
def api_download_update(data: dict = Body(...)):
    """Start a verified installer download without blocking the UI."""
    version = str(data.get("version") or "").strip()
    try:
        return update_manager.start_download(version, get_data_root() / "updates")
    except (OSError, UpdateError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/api/updates/download")
def api_update_download_state():
    """Return progress for the current installer download."""
    result = update_manager.download_state()
    if get_build_variant() == "linux":
        from .services.ubuntu_update import read_ubuntu_install_result

        result["ubuntu_installation"] = read_ubuntu_install_result(get_data_root() / "updates")
    return result


@app.post("/api/updates/open-release")
def api_open_update_release(data: dict = Body(...)):
    """Open the validated GitHub page for the offered release."""
    try:
        update_manager.open_release_page(str(data.get("version") or ""))
    except UpdateError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"opened": True}


@app.post("/api/updates/install")
def api_install_update(data: dict = Body(...)):
    """Hand off a verified installer and close the desktop app when required."""
    version = str(data.get("version") or "").strip()
    with library.write_lock:
        library.get_generation()
        if not photo_work.reserve_installer():
            raise HTTPException(409, "Face Manager beendet gerade noch einen Arbeitsschritt. Versuche es gleich erneut.")
    try:
        activity = _describe_background_activity()
        if activity is not None:
            raise HTTPException(409, f"Das Update wartet auf laufende Hintergrundarbeit. {activity}")
        if not photo_work.drain_background():
            raise HTTPException(409, "Die Fotosuche schließt noch einen Arbeitsschritt ab. Versuche es gleich erneut.")
        update_manager.launch_downloaded_installer(version)
        schedule_process_exit()
    except (OSError, UpdateError) as exc:
        photo_work.release_installer()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception:
        photo_work.release_installer()
        raise
    return {"installing": True, "version": version}


@app.get("/api/runtime")
def api_runtime():
    """Return the active inference provider and compute mode.

    Returns:
        Runtime provider details used by the UI badge.
    """
    platform = "windows" if is_windows_host() else "linux"
    hardware = None
    if platform == "linux":
        from .services.linux_hardware import linux_hardware_inventory

        hardware = linux_hardware_inventory()
    return {
        **get_runtime_provider_details(),
        **_embedding_space_details(),
        "host_platform": platform,
        "display_platform": platform,
        "hardware": hardware,
    }


@app.post("/api/runtime/gpu-diagnostic")
def api_gpu_diagnostic():
    from .services.gpu_diagnostics import run_gpu_diagnostic

    if import_queue.snapshot()["running_count"]:
        raise HTTPException(status_code=409, detail="Führe die GPU-Diagnose nach dem laufenden Import aus.")
    return run_gpu_diagnostic()


def get_display_platform(request: Request) -> str:
    """Resolve the preferred UI path format for one request."""
    preferred = request.headers.get("x-face-manager-display-platform", "").strip()
    if preferred == "windows":
        if is_windows_host() or is_wsl_host():
            return "windows"
    if is_windows_host():
        return "windows"
    return "linux"


def serialize_folder_tree(node, display_platform: str):
    """Convert folder tree paths into display paths for the UI."""
    display_path = (
        to_display_path(node["path"])
        if display_platform == "windows"
        else node["path"]
    )
    display_name = (
        display_path.replace("\\", "/").rstrip("/").split("/").pop() or display_path
    )
    return {
        **node,
        "path": display_path,
        "name": display_name,
        "children": [
            serialize_folder_tree(child, display_platform)
            for child in node["children"]
        ],
    }


def serialize_image_locations(locations, display_platform: str):
    """Convert canonical image locations into UI display paths."""
    payload = []
    for location in locations:
        display_path = (
            to_display_path(location["path"])
            if display_platform == "windows"
            else location["path"]
        )
        payload.append(
            {
                **location,
                "path": display_path,
                "directory": (
                    to_display_path(location["directory"])
                    if display_platform == "windows"
                    else location["directory"]
                ),
            }
        )
    return payload


def serialize_import_snapshot(snapshot, display_platform: str):
    """Convert queued job paths into UI display paths."""
    for job in snapshot["jobs"]:
        if display_platform == "windows":
            job["folder_path"] = to_display_path(job["folder_path"])
        if job.get("current_file"):
            if display_platform == "windows":
                job["current_file"] = to_display_path(job["current_file"])
        if display_platform == "windows":
            for issue in job.get("issues", []):
                issue["path"] = to_display_path(issue["path"])
        for station in job.get("stations", []):
            if station.get("current_file"):
                if display_platform == "windows":
                    station["current_file"] = to_display_path(station["current_file"])
    return snapshot


def _add_import_review_summaries(snapshot, *, progress: bool = False):
    jobs = snapshot.get("jobs", ())
    job_ids = tuple(job["id"] for job in jobs)
    if progress:
        # Keep the existing event payload during import, but do not recount
        # all photos and reviewable faces for every progress tick. A job
        # transition or library replacement gets a fresh authoritative view.
        key = library.generation, tuple((job["id"], job.get("status")) for job in jobs)
        summaries = _import_progress_review_cache.get_or_set(key, lambda: get_import_review_summaries(job_ids))
    else:
        summaries = get_import_review_summaries(job_ids)
    for job in jobs:
        job.update(summaries.get(job["id"], {}))
    return snapshot


def ensure_database_is_idle() -> None:
    """Reject database mutation while imports are active, queued, or paused."""
    if import_queue.has_work():
        raise HTTPException(
            status_code=409,
            detail="Eine Datensicherung ist erst möglich, wenn alle Bilder hinzugefügt wurden.",
        )


def reset_import_resources() -> None:
    """Refresh cached import resources that depend on database contents."""
    processor = getattr(import_queue, "_processor", None)
    resources = getattr(processor, "resources", None)
    if resources is not None and hasattr(resources, "reset_clusterer"):
        resources.reset_clusterer()


def validate_cluster_distance_threshold(value: float) -> float:
    """Validate and normalize a clustering threshold supplied by the client."""
    try:
        threshold = float(value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Die Empfindlichkeit muss eine Zahl sein.") from exc
    if not 0 <= threshold <= 1:
        raise HTTPException(
            status_code=400,
            detail="Die Empfindlichkeit muss zwischen 0,0 und 1,0 liegen.",
        )
    return threshold


def snapshot_database_backup(target_path: Path) -> None:
    """Save the live SQLite state, including WAL, without copying OS metadata."""
    source = get_conn()
    target = None
    try:
        target = sqlite3.connect(target_path)
        source.backup(target)
        target.execute("PRAGMA journal_mode = DELETE")
        target.commit()
    finally:
        if target is not None:
            target.close()
        source.close()


@app.post("/api/system/select-folder")
def api_select_folder(request: Request):
    """Open a native folder picker on the backend host."""
    display_platform = get_display_platform(request)
    try:
        folder_path = pick_folder(prefer_windows_dialog=display_platform == "windows")
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="Die Ordnerauswahl konnte auf diesem Gerät nicht geöffnet werden.",
        ) from exc
    if not folder_path:
        return {"folder_path": None}
    return {
        "folder_path": (
            to_display_path(normalize_import_folder_path(folder_path))
            if display_platform == "windows"
            else normalize_import_folder_path(folder_path)
        )
    }


def _preview_cache_settings() -> dict:
    limit, unreadable = get_preview_cache_policy()
    return _preview_cache_fields(limit, unreadable)


def _preview_cache_fields(limit: int | None, unreadable: bool) -> dict:
    return {
        "preview_cache_limit_mib": limit,
        "preview_cache_limit_mib_default": DEFAULT_PREVIEW_CACHE_LIMIT_MIB,
        "preview_cache_limit_error": unreadable,
    }


@app.get("/api/ui-preferences")
def api_get_ui_preferences(response: Response) -> dict:
    """Return the UI preferences saved for this installation."""
    response.headers["Cache-Control"] = "no-store"
    try:
        return load_ui_preferences()
    except (OSError, sqlite3.Error, ValueError) as exc:
        logger.warning("Could not read UI preferences", exc_info=True)
        raise HTTPException(
            status_code=503, detail="Die Anzeigeeinstellungen konnten nicht geladen werden.",
        ) from exc


@app.patch("/api/ui-preferences")
def api_update_ui_preferences(payload: object = Body(...)) -> dict:
    """Merge validated UI preferences without changing the photo library."""
    if not isinstance(payload, dict) or "values" not in payload or payload.keys() - {"values", "only_if_absent"}:
        raise HTTPException(status_code=422, detail="Die Anfrage für die Anzeigeeinstellungen ist ungültig.")
    only_if_absent = payload.get("only_if_absent", False)
    if not isinstance(only_if_absent, bool):
        raise HTTPException(status_code=422, detail="Die Anfrage für die Anzeigeeinstellungen ist ungültig.")
    try:
        values = validate_ui_preferences(payload["values"])
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        preferences = update_ui_preferences(values, only_if_absent=only_if_absent)
        if "photo_work_idle_acceleration" in values:
            photo_work.set_idle_acceleration(preferences.get("photo_work_idle_acceleration") is True)
        return preferences
    except (OSError, sqlite3.Error, ValueError) as exc:
        logger.warning("Could not save UI preferences", exc_info=True)
        raise HTTPException(
            status_code=503, detail="Die Anzeigeeinstellungen konnten nicht gespeichert werden.",
        ) from exc


@app.get("/api/ui-preferences/saved-filters/{kind}")
def api_list_saved_filters(
    kind: Literal["photos", "review"],
    library_id: Annotated[str, Query(min_length=1, max_length=200)],
    response: Response,
) -> list[dict]:
    response.headers["Cache-Control"] = "no-store"
    try:
        return list_saved_filters(kind, library_id)
    except (OSError, sqlite3.Error, ValueError) as exc:
        logger.warning("Could not read saved filters", exc_info=True)
        raise HTTPException(status_code=503, detail="Die gespeicherten Filter konnten nicht geladen werden.") from exc


@app.patch("/api/ui-preferences/saved-filters/{kind}")
def api_change_saved_filter(
    kind: Literal["photos", "review"],
    library_id: Annotated[str, Query(min_length=1, max_length=200)],
    payload: object = Body(...),
) -> list[dict]:
    try:
        return change_saved_filter(kind, library_id, payload)
    except SavedFilterConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (OSError, sqlite3.Error) as exc:
        logger.warning("Could not modify saved filters", exc_info=True)
        raise HTTPException(status_code=503, detail="Der Filter konnte nicht gespeichert werden.") from exc


@app.get("/api/settings")
def api_get_settings():
    """Return persisted application settings used by the frontend."""
    generation = library.get_generation()
    identity = get_person_suggestion_epoch()

    def load_settings():
        block_separator = get_filename_person_block_separator()
        joiner = get_filename_person_joiner()
        clustering_profile = get_clustering_profile()
        ui_theme, ui_accent = get_ui_appearance()
        return {
            "cluster_distance_threshold": get_cluster_distance_threshold(),
            "cluster_distance_threshold_default": DEFAULT_CLUSTER_DISTANCE_THRESHOLD,
            "clustering_strictness": clustering_profile["strictness"],
            "clustering_strictness_default": DEFAULT_CLUSTER_STRICTNESS,
            "clustering_profile": clustering_profile,
            "filename_person_suffix_format": build_filename_person_format_summary(
                block_separator=block_separator,
                joiner=joiner,
            ),
            "filename_person_suffix_format_default": build_filename_person_format_summary(
                block_separator=DEFAULT_FILENAME_PERSON_BLOCK_SEPARATOR,
                joiner=DEFAULT_FILENAME_PERSON_JOINER,
            ),
            "filename_person_block_separator": block_separator,
            "filename_person_block_separator_default": DEFAULT_FILENAME_PERSON_BLOCK_SEPARATOR,
            "filename_person_joiner": joiner,
            "filename_person_joiner_default": DEFAULT_FILENAME_PERSON_JOINER,
            "filename_person_name_form": get_filename_person_name_form(),
            "filename_person_name_form_default": DEFAULT_FILENAME_PERSON_NAME_FORM,
            "filename_person_name_forms": list(FILENAME_PERSON_NAME_FORMS),
            "file_log_level": get_file_log_level(),
            "file_log_level_default": DEFAULT_FILE_LOG_LEVEL,
            "ui_theme": ui_theme,
            "ui_accent_color": ui_accent,
            "ui_theme_default": DEFAULT_UI_THEME,
            "automatic_update_checks": get_automatic_update_checks(),
            "automatic_update_checks_default": DEFAULT_AUTOMATIC_UPDATE_CHECKS,
            "database_path": DB_PATH,
            "error_log_path": str(get_error_log_path()),
        }

    settings = app_cache.get_or_set(
        ("api_settings",),
        load_settings,
        ttl_seconds=5.0,
        tags={"settings"},
    )
    result = {**settings, **_preview_cache_settings(), "library_id": identity}
    library.get_generation(generation)
    return result


@app.put("/api/settings")
def api_update_settings(
    data: dict = Body(...),
    expected_library_id: Annotated[str | None, Header(alias="X-Library-ID")] = None,
):
    """Persist mutable application settings."""
    if "preview_cache_limit_mib" in data:
        if len(data) != 1:
            raise HTTPException(
                status_code=400, detail="Das Vorschau-Limit muss separat gespeichert werden."
            )
        try:
            limit = validate_preview_cache_limit_mib(data["preview_cache_limit_mib"])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        settings = api_get_settings()
        limit = _save_preview_cache_limit(limit)
        return {**settings, **_preview_cache_fields(limit, False)}
    return _update_library_settings(data, expected_library_id)


def _save_preview_cache_limit(value: object) -> int | None:
    try:
        limit = set_preview_cache_limit_mib(value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (OSError, ImportError) as exc:
        logger.warning("Could not save the preview cache policy", exc_info=True)
        raise HTTPException(
            status_code=500, detail="Das Vorschau-Limit konnte nicht gespeichert werden."
        ) from exc
    face_thumbnail_warmup_queue.wake()
    return limit


@safe_cluster_mutation(interactive=True)
def _update_library_settings(data: dict, expected_library_id: str | None = None):
    from .error_logging import set_runtime_file_log_level
    from .services.storage import library_settings_transaction

    identity = get_person_suggestion_epoch()
    if expected_library_id is not None and expected_library_id != identity:
        raise HTTPException(status_code=409, detail="Die Bibliothek wurde gewechselt. Lade die Einstellungen neu.")

    rename_keys = {
        "filename_person_block_separator", "filename_person_joiner", "filename_person_suffix_format",
        "filename_person_name_form",
    }
    if not data.keys() & (rename_keys | {
        "cluster_distance_threshold", "clustering_strictness", "file_log_level", "ui_theme", "ui_accent_color", "automatic_update_checks",
    }):
        raise HTTPException(
            status_code=400,
            detail="Es wurde keine Einstellung zum Speichern übermittelt.",
        )

    requested_threshold = (
        validate_cluster_distance_threshold(data["cluster_distance_threshold"])
        if "cluster_distance_threshold" in data else None
    )
    requested_strictness = (
        validate_cluster_distance_threshold(data["clustering_strictness"])
        if "clustering_strictness" in data else None
    )
    with _handle_sqlite_write_contention():
        threshold = get_cluster_distance_threshold()
        clustering_profile = get_clustering_profile()
        block_separator = get_filename_person_block_separator()
        joiner = get_filename_person_joiner()
        name_form = get_filename_person_name_form()
        file_log_level = get_file_log_level()
        automatic_update_checks = get_automatic_update_checks()

        try:
            with library_settings_transaction(renames_changed=bool(data.keys() & rename_keys)) as conn:
                ui_theme, ui_accent = get_ui_appearance(conn=conn)
                if requested_strictness is not None:
                    clustering_profile = set_clustering_strictness(requested_strictness, conn=conn)
                    threshold = clustering_profile["neighbor_threshold"]
                elif requested_threshold is not None:
                    threshold = set_cluster_distance_threshold(requested_threshold, conn=conn)
                    clustering_profile = get_clustering_profile(conn)
                if "filename_person_block_separator" in data:
                    block_separator = set_filename_person_block_separator(str(data["filename_person_block_separator"]), conn=conn)
                if "filename_person_joiner" in data:
                    joiner = set_filename_person_joiner(str(data["filename_person_joiner"]), conn=conn)
                if "filename_person_name_form" in data:
                    name_form = set_filename_person_name_form(data["filename_person_name_form"], conn=conn)
                if "filename_person_suffix_format" in data:
                    set_filename_person_suffix_format(str(data["filename_person_suffix_format"]), conn=conn)
                if "file_log_level" in data:
                    file_log_level = set_file_log_level(str(data["file_log_level"]), conn=conn)
                if "ui_theme" in data:
                    ui_theme = set_ui_theme(str(data["ui_theme"]), conn=conn)
                if "ui_accent_color" in data:
                    ui_accent = set_ui_accent(data["ui_accent_color"], conn=conn)
                if "automatic_update_checks" in data:
                    automatic_update_checks = set_automatic_update_checks(data["automatic_update_checks"], conn=conn)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    if "file_log_level" in data:
        set_runtime_file_log_level(file_log_level)

    return {
        "library_id": identity,
        "cluster_distance_threshold": threshold,
        "cluster_distance_threshold_default": DEFAULT_CLUSTER_DISTANCE_THRESHOLD,
        "clustering_strictness": clustering_profile["strictness"],
        "clustering_strictness_default": DEFAULT_CLUSTER_STRICTNESS,
        "clustering_profile": clustering_profile,
        "filename_person_suffix_format": build_filename_person_format_summary(
            block_separator=block_separator,
            joiner=joiner,
        ),
        "filename_person_suffix_format_default": build_filename_person_format_summary(
            block_separator=DEFAULT_FILENAME_PERSON_BLOCK_SEPARATOR,
            joiner=DEFAULT_FILENAME_PERSON_JOINER,
        ),
        "filename_person_block_separator": block_separator,
        "filename_person_block_separator_default": DEFAULT_FILENAME_PERSON_BLOCK_SEPARATOR,
        "filename_person_joiner": joiner,
        "filename_person_joiner_default": DEFAULT_FILENAME_PERSON_JOINER,
        "filename_person_name_form": name_form,
        "filename_person_name_form_default": DEFAULT_FILENAME_PERSON_NAME_FORM,
        "filename_person_name_forms": list(FILENAME_PERSON_NAME_FORMS),
        "file_log_level": file_log_level,
        "file_log_level_default": DEFAULT_FILE_LOG_LEVEL,
        "ui_theme": ui_theme,
        "ui_accent_color": ui_accent,
        "ui_theme_default": DEFAULT_UI_THEME,
        "automatic_update_checks": automatic_update_checks,
        "automatic_update_checks_default": DEFAULT_AUTOMATIC_UPDATE_CHECKS,
        **_preview_cache_settings(),
        "database_path": DB_PATH,
        "error_log_path": str(get_error_log_path()),
    }


@app.post("/api/settings/cluster-threshold/auto-tune")
@safe_cluster_mutation
def api_auto_tune_cluster_threshold(
    expected_library_id: Annotated[str | None, Header(alias="X-Library-ID")] = None,
):
    """Calibrate and persist the threshold without starting reclustering."""
    if expected_library_id is not None and expected_library_id != get_person_suggestion_epoch():
        raise HTTPException(status_code=409, detail="Die Bibliothek wurde gewechselt. Lade die Einstellungen neu.")
    try:
        result = auto_tune_cluster_distance_threshold()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    validate_cluster_distance_threshold(result["threshold"])
    return result


class _DatabaseExportResponse(StreamingResponse):
    def __init__(self, path: Path):
        self._path = path
        super().__init__(
            iter(self._read_chunk, b""),
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": 'attachment; filename="face-manager-database.sqlite"',
                "Content-Length": str(path.stat().st_size),
            },
        )

    def _read_chunk(self) -> bytes:
        return self._source.read(256 * 1024)

    async def __call__(self, scope, receive, send):
        try:
            with self._path.open("rb") as self._source:
                await super().__call__(scope, receive, send)
        finally:
            self._path.unlink(missing_ok=True)


@app.get("/api/database/export")
def api_export_database():
    """Export a consistent SQLite snapshot of the current database."""
    ensure_database_is_idle()
    fd, name = tempfile.mkstemp(suffix=".sqlite", prefix="face-manager-export-")
    path = Path(name)
    try:
        os.close(fd)
        snapshot_database_backup(path)
        response = _DatabaseExportResponse(path)
        record_library_export(Path(DB_PATH).parent)
        return response
    except Exception:
        logger.exception("Database export failed")
        path.unlink(missing_ok=True)
        raise


@app.get("/api/database/export-status")
def api_database_export_status(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {"generated_at": last_library_export(Path(DB_PATH).parent)}


def _restore_work_file(db_path: Path, purpose: str) -> Path:
    fd, name = tempfile.mkstemp(
        suffix=".sqlite", prefix=f"{db_path.stem}.{purpose}-", dir=db_path.parent
    )
    os.close(fd)
    return Path(name)


_RESTORE_BACKUP_NAME = re.compile(r"database-before-restore-\d{8}-\d{6}-\d{6}-[a-z0-9_]+\.sqlite")


def _latest_restore_backup() -> Path | None:
    folder = Path(DB_PATH).parent / "restore-backups"
    if not folder.is_dir() or folder.is_symlink():
        return None
    return max((
        path for path in folder.iterdir()
        if _RESTORE_BACKUP_NAME.fullmatch(path.name) and not path.is_symlink() and path.is_file()
    ), default=None)


@app.post("/api/database/restore-preview")
def api_preview_database_restore(payload: bytes | None = Body(None, media_type="application/octet-stream")):
    if not payload:
        raise HTTPException(status_code=400, detail="Die ausgewählte Sicherungsdatei ist leer.")
    path = _restore_work_file(Path(DB_PATH), "restore-preview")
    try:
        path.write_bytes(payload)
        return {**validate_database_file(path), "checksum": hashlib.sha256(payload).hexdigest()}
    finally:
        path.unlink(missing_ok=True)


@app.get("/api/database/restore-backup")
def api_get_restore_backup():
    return {"available": _latest_restore_backup() is not None}


@app.get("/api/database/restore-backup/file")
def api_download_restore_backup():
    backup = _latest_restore_backup()
    if backup is None:
        raise HTTPException(status_code=404, detail="Es ist keine Sicherung des vorherigen Stands vorhanden.")
    return FileResponse(backup, filename=backup.name, media_type="application/octet-stream")


class _ArchiveRepairSelection(BaseModel):
    tokens: list[str] = Field(min_length=1, max_length=500)


class _ArchiveRepairUndo(BaseModel):
    batch_id: str = Field(min_length=1, max_length=64)


@app.get("/api/database/archive-repair")
def api_preview_archive_repair():
    generation = library.get_generation()
    result = preview_archive_repair()
    library.get_generation(generation)
    return result


@app.post("/api/database/archive-repair/snapshots")
@safe_cluster_mutation
def api_register_archive_repair_snapshot(payload: bytes = Body(..., media_type="application/octet-stream")):
    library.get_generation()
    try:
        return register_archive_repair_snapshot(payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (OSError, sqlite3.Error) as exc:
        logger.exception("Could not store archive repair comparison snapshot")
        raise HTTPException(
            status_code=503, detail="Die Sicherung konnte nicht zum Vergleich gespeichert werden."
        ) from exc


def _finish_archive_repair(operation, argument):
    library.get_generation()
    try:
        result = operation(argument)
    except LookupError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (OSError, sqlite3.Error) as exc:
        logger.exception("Could not complete archive repair")
        raise HTTPException(
            status_code=503,
            detail="Die Zuordnungen konnten nicht geändert werden. Bitte versuche es erneut.",
        ) from exc
    reset_import_resources()
    invalidate_image_query_cache()
    mark_cluster_assignments_dirty("archive_repair")
    notify_clusters_changed("archive_repair")
    return result


@app.post("/api/database/archive-repair/apply")
@safe_cluster_mutation
def api_apply_archive_repair(selection: _ArchiveRepairSelection):
    return _finish_archive_repair(apply_archive_repair, selection.tokens)


@app.post("/api/database/archive-repair/undo")
@safe_cluster_mutation
def api_undo_archive_repair(selection: _ArchiveRepairUndo):
    return _finish_archive_repair(undo_archive_repair, selection.batch_id)


def _initialize_restored_library(*, from_backup: bool = True) -> int:
    init_db(recover=False, scan_sources=False)
    _refresh_embedding_space_status()
    rename_quarantined_count = 0
    if from_backup:
        # A backup can contain the same journal epoch and sequence as a local
        # index checkpoint while describing a different revision of the library.
        with closing(get_conn()) as conn, conn:
            conn.execute("UPDATE photo_index_change_state SET epoch = lower(hex(randomblob(16))) WHERE id = 1")
        quarantine_restored_rename_intents()
        rename_quarantined_count = list_interrupted_image_renames()["quarantined_count"]
    reset_assignment_review_cache()
    import_queue.reload_from_library()
    if from_backup:
        import_sources.reset_restored_work()
    background_activities.discard("import_source_scan")
    reset_import_resources()
    invalidate_image_query_cache()
    app_cache.clear()
    return rename_quarantined_count


def _initialize_interrupted_restore(outcome: RestoreOutcome) -> None:
    if outcome is RestoreOutcome.EXTERNAL:
        shared_library_preview.retire_external_library()
    _initialize_restored_library(from_backup=outcome is RestoreOutcome.EXTERNAL)


if _recovered_at_startup is RestoreOutcome.EXTERNAL:
    try:
        _initialize_interrupted_restore(_recovered_at_startup)
        commit_restore(_startup_database)
    except LibraryNewerThanAppError as error:
        _refuse_newer_library(error)
    except (LibraryRecoveryError, OSError, HTTPException, sqlite3.Error):
        logger.exception("The interrupted external restore could not be completed")
        library.set_recovery_required(True)


def guard_database_restore(function):
    @wraps(function)
    def guarded(*args, **kwargs):
        with library.reserve_restore():
            auto_cluster_queue.request_cancel(timeout=CLUSTER_YIELD_TIMEOUT_SECONDS)
            with library.write_lock:
                return function(*args, **kwargs)
    return guarded


@app.post("/api/database/import")
@guard_database_restore
def api_import_database(
    payload: bytes = Body(..., media_type="application/octet-stream"),
    preview_checksum: Annotated[str | None, Header(alias="X-Restore-SHA256")] = None,
):
    """Replace the library only with a durable recovery snapshot in place."""
    recovering = library.recovery_required
    resume_application_workers = recovering and photo_source_monitor.running
    if not recovering:
        ensure_database_is_idle()
    if not payload:
        raise HTTPException(status_code=400, detail="Es wurde keine Sicherungsdatei ausgewählt.")
    if preview_checksum is not None and (
        not re.fullmatch(r"[a-f0-9]{64}", preview_checksum)
        or not hmac.compare_digest(hashlib.sha256(payload).hexdigest(), preview_checksum)
    ):
        raise HTTPException(status_code=409, detail="Die Sicherungsdatei wurde geändert. Wähle sie erneut aus.")

    current = Path(DB_PATH)
    upload = backup = None
    changed = committing = recovering_from_external = False
    restore_gate = drain_started = geo_stopped = suggestion_worker_stopped = review_worker_stopped = False
    photo_data_was_running = False
    rename_quarantined_count = 0

    try:
        current.parent.mkdir(parents=True, exist_ok=True)
        upload = _restore_work_file(current, "import")
        upload.write_bytes(payload)
        validate_database_file(upload)

        lan_access = getattr(app.state, "lan_access", None)
        if lan_access is not None:
            lan_access.invalidate_library()
        with library.state_lock:
            library.restoring = restore_gate = True
            library.generation += 1
            _pending_image_geometry.clear()
        photo_source_monitor.invalidate()
        photo_work.reset_boost()
        photo_work.wake_waiters()
        if not all(service.drain_library_reads() for service in _photo_indexes()):
            raise HTTPException(409, "Die Bildsuche schließt noch eine Anfrage. Bitte versuche es erneut.")
        if not shared_library_preview.begin_restore(resume=recovering):
            raise HTTPException(
                status_code=409, detail="Eine Freigabeänderung wird noch bestätigt. Bitte versuche es erneut.",
            )
        face_thumbnail_warmup_queue.invalidate_library()
        clustering_task = auto_cluster_queue.snapshot().get("task")
        if _imports_finalizing or (
            clustering_task and clustering_task["status"] in {"running", "paused", "cancelling"}
        ):
            raise HTTPException(
                status_code=409, detail="Hintergrundarbeiten werden noch beendet. Bitte versuche es erneut."
            )
        restart_suggestions = person_suggestion_worker.running
        restart_review = assignment_review_worker.running
        suggestions_drained = person_suggestion_worker.stop()
        review_drained = assignment_review_worker.stop()
        suggestion_worker_stopped = restart_suggestions or suggestions_drained
        review_worker_stopped = restart_review or review_drained
        if (not suggestions_drained and person_suggestion_worker.running) or (
            not review_drained and assignment_review_worker.running
        ):
            raise HTTPException(409, "Die Vorschlagsberechnung wird noch beendet. Bitte versuche es erneut.")
        drain_started = True
        if not image_path_cleanup.stop():
            raise HTTPException(409, "Die Pfadprüfung läuft noch. Bitte versuche es erneut.")
        geo_stopped = True
        photo_data_was_running = photo_data_backfill.indexing
        if not geo_backfill.stop() or not photo_data_backfill.stop() or not photo_work.drain_background():
            raise HTTPException(409, "Hintergrundarbeiten werden noch beendet. Bitte versuche es erneut.")

        if recovering:
            try:
                outcome = recover_interrupted_restore(current, validate_database_file)
                if outcome is None:
                    raise RollbackSnapshotUnavailable("The recovery record is unavailable.")
            except RollbackSnapshotUnavailable:
                if preview_checksum is None:
                    raise
                backup = arm_external_restore(current, upload, validate_database_file)
                recovering_from_external = True
            else:
                _initialize_interrupted_restore(outcome)
                commit_restore(current)
                changed = True
                library.set_recovery_required(False)
                ensure_database_is_idle()

        invalidate_person_suggestion_epoch()
        if recovering_from_external:
            shared_library_preview.retire_external_library()
        else:
            shared_library_preview.prepare_replacement()
            if current.exists():
                backup = _restore_work_file(current, "pre-import-backup")
                snapshot_database_backup(backup)
            arm_restore(current, backup, validate_database_file)
        replace_restore_database(current, upload)
        rename_quarantined_count = _initialize_restored_library()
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
        raise HTTPException(
            409, "Die bisherige Rückrollkopie ist nicht verfügbar. Wähle eine intakte Sicherung und bestätige ihre Vorschau.",
        ) from exc
    except Exception as exc:
        try:
            pending = restore_gate and has_pending_restore(current)
        except OSError:
            # When the marker cannot be read, keep the backup and deny library access.
            pending = restore_gate
        if not pending and isinstance(exc, HTTPException):
            raise
        logger.exception("Database import failed")
        if committing and not pending:
            # The live library reopened, but the removal of its marker failed
            # durability confirmation. Retain the original snapshot at its
            # recorded path even if the marker reappears after a power loss.
            logger.warning("Restore durability unconfirmed; original snapshot retained at %s", backup)
            backup = None
            changed = True
            raise HTTPException(500, "Die Bibliothek wurde geöffnet, konnte aber nicht abschließend gespeichert werden.") from exc
        if pending:
            try:
                outcome = recover_interrupted_restore(current, validate_database_file)
                if outcome is None:
                    raise RollbackSnapshotUnavailable("The recovery record is unavailable.")
                _initialize_interrupted_restore(outcome)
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
        raise HTTPException(status_code=500, detail=detail) from exc
    finally:
        if restore_gate:
            if changed or library.recovery_required:
                invalidate_person_suggestion_epoch()
                background_activities.discard(PHOTO_METADATA_ACTIVITY)
            face_thumbnail_warmup_queue.invalidate_library()
            with library.state_lock:
                library.restoring = False
                library.generation += 1
            if not library.recovery_required:
                shared_library_preview.library_changed(restoring=False)
                face_thumbnail_warmup_queue.wake()
                _wake_photo_indexes()
                photo_source_monitor.retry()
                if photo_data_was_running or resume_application_workers:
                    photo_data_backfill.start()
        for path in (upload, None if library.recovery_required else backup):
            if path is not None:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    logger.warning("Could not remove database restore work file %s", path, exc_info=True)
        if not library.recovery_required and (not recovering or resume_application_workers):
            if suggestion_worker_stopped or resume_application_workers:
                person_suggestion_worker.start()
            if review_worker_stopped or resume_application_workers:
                assignment_review_worker.start()
            if drain_started:
                image_path_cleanup.resume()
                if changed and list_interrupted_image_renames()["pending_count"]:
                    image_path_cleanup.schedule("database_restore", delay_seconds=0.0)
            if geo_stopped:
                try:
                    geo_backfill.start()
                except Exception:
                    logger.exception("Could not restart photo metadata indexing after database import")
            if restore_gate:
                try:
                    import_sources.recover_interrupted_scans()
                except sqlite3.Error:
                    logger.exception("Could not resume source checks after database import")
                auto_cluster_queue.notify_ready()
        if changed and not library.recovery_required and (not recovering or resume_application_workers):
            _publish_imports(library_replaced=True)
            notify_clusters_changed("database_import")
            person_suggestion_worker.wake()
            assignment_review_worker.wake()
            idle_recluster_scheduler.clear()
            try:
                if not schedule_version_clustering_upgrade():
                    run_startup_repairs("database_import")
                    idle_recluster_scheduler.resume_pending()
            except Exception:
                logger.exception("Could not schedule post-restore clustering")

    result = {"status": "imported"}
    if rename_quarantined_count:
        result["rename_quarantined_count"] = rename_quarantined_count
    return result


@app.post("/api/process-folder")
def api_process_folder(request: Request, data: dict = Body(...)):
    """Queue a folder import through the legacy endpoint.

    Args:
        data: Request body containing ``folder_path``.

    Returns:
        Newly queued import job.
    """
    return api_create_import(request, data)


@app.get("/api/process-status")
def api_process_status(request: Request):
    """Return queue state through the legacy status endpoint.

    Returns:
        Current import queue snapshot.
    """
    return serialize_import_snapshot(
        _add_import_review_summaries(import_queue.snapshot()),
        get_display_platform(request),
    )


@app.post("/api/imports", status_code=202)
def api_create_import(request: Request, data: dict = Body(...)):
    """Queue a folder for serialized background import.

    Args:
        data: Request body containing ``folder_path``.

    Returns:
        Newly queued import job.

    Raises:
        HTTPException: If the folder path is missing or invalid.
    """
    if not isinstance(data.get("folder_path"), str) or not data["folder_path"].strip() or "\0" in data["folder_path"]:
        raise HTTPException(status_code=400, detail="Wähle einen Bilderordner aus.")

    folder_path = normalize_import_folder_path(data["folder_path"])

    with closing(get_conn()) as conn:
        registered_source = conn.execute(
            "SELECT 1 FROM import_source WHERE folder_path = ?", (folder_path,),
        ).fetchone() is not None
    defer_check = registered_source or folder_path.startswith(("\\\\", "//")) or shared_library_preview.contains_source(folder_path)
    if not defer_check and not os.path.isdir(folder_path):
        raise HTTPException(
            status_code=400,
            detail=f"Der ausgewählte Ordner ist nicht verfügbar: {folder_path}",
        )

    payload = _enqueue_import(folder_path)
    if get_display_platform(request) == "windows":
        payload["folder_path"] = to_display_path(payload["folder_path"])
    return payload


@safe_cluster_mutation
def _enqueue_import(folder_path: str):
    path = normalized_source_path(folder_path)
    try:
        import_sources.register(path)
        return import_queue.enqueue(path)
    except sqlite3.OperationalError as exc:
        if not sqlite_is_busy(exc):
            raise
        raise HTTPException(
            status_code=503,
            detail="Die Bibliothek speichert gerade andere Änderungen. Versuche den Import gleich erneut.",
            headers={"Retry-After": "2"},
        ) from exc


@app.get("/api/imports")
def api_imports(request: Request):
    """Return all visible import jobs.

    Returns:
        Queue summary with active, queued, and recent terminal jobs.
    """
    generation = library.get_generation()
    snapshot = _add_import_review_summaries(import_queue.snapshot())
    library.get_generation(generation)
    return serialize_import_snapshot(snapshot, get_display_platform(request))


@app.get("/api/imports/{job_id}/review")
def api_import_review(job_id: str):
    generation = library.get_generation()
    review = get_import_review(job_id)
    library.get_generation(generation)
    if review is None:
        raise HTTPException(status_code=404, detail="Für diesen Import ist keine Gesichtsauswahl verfügbar.")
    return review


@app.get("/api/shared-library")
def api_shared_library():
    return shared_library_preview.snapshot()


@app.put("/api/shared-library")
def api_configure_shared_library(data: dict = Body(...)):
    if not shared_library_preview.available():
        raise HTTPException(status_code=404, detail="Die Vorschau für gemeinsame Ordner ist deaktiviert.")
    try:
        return shared_library_preview.configure(data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/shared-library/resolve", status_code=202)
def api_resolve_shared_library(data: dict = Body(...)):
    if not shared_library_preview.write_available():
        raise HTTPException(status_code=404, detail="Der schreibende Abgleich ist nicht verfügbar.")
    try:
        return shared_library_preview.select_conflict(data.get("id"), data.get("revision"), data.get("choice"))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/api/shared-library/conflicts/{case_id}/evidence")
def api_shared_conflict_evidence(case_id: str, revision: str):
    evidence = shared_library_preview.conflict_evidence(case_id, revision)
    if evidence is None:
        raise HTTPException(status_code=404, detail="Das geprüfte Foto ist gerade nicht verfügbar.")
    return JSONResponse(evidence, headers={"Cache-Control": "no-store"})


@app.get("/api/autocluster-tasks")
def api_autocluster_tasks():
    """Return the current background auto-clustering repair task, if any."""
    return auto_cluster_queue.snapshot()


@app.get("/api/thumbnail-warmup")
def api_thumbnail_warmup():
    """Return the current low-priority thumbnail warmup state."""
    return face_thumbnail_warmup_queue.snapshot()


@app.post("/api/thumbnail-warmup/pause")
def api_pause_thumbnail_warmup():
    return {"task": face_thumbnail_warmup_queue.pause()}


@app.post("/api/thumbnail-warmup/resume")
def api_resume_thumbnail_warmup():
    return {"task": face_thumbnail_warmup_queue.resume()}


@app.post("/api/thumbnail-warmup/cancel")
def api_cancel_thumbnail_warmup():
    return {"task": face_thumbnail_warmup_queue.cancel()}


@app.delete("/api/thumbnail-warmup/history")
def api_delete_thumbnail_warmup_history():
    if not face_thumbnail_warmup_queue.dismiss_history():
        raise HTTPException(status_code=409, detail="Die Aufgabe ist noch nicht beendet.")
    return {"status": "removed"}


@app.post("/api/autocluster-tasks/{task_id}/pause")
def api_pause_autocluster_task(task_id: str):
    task = auto_cluster_queue.pause(task_id)
    if task is None:
        raise HTTPException(status_code=409, detail="Die Aufgabe kann nicht pausiert werden.")
    return {"task": task}


@app.post("/api/autocluster-tasks/{task_id}/resume")
def api_resume_autocluster_task(task_id: str):
    task = auto_cluster_queue.resume(task_id)
    if task is None:
        raise HTTPException(status_code=409, detail="Die Aufgabe kann nicht fortgesetzt werden.")
    return {"task": task}


@app.post("/api/autocluster-tasks/{task_id}/cancel")
def api_cancel_autocluster_task(task_id: str):
    task = auto_cluster_queue.cancel(task_id)
    if task is None:
        raise HTTPException(status_code=409, detail="Die Aufgabe kann nicht abgebrochen werden.")
    return {"task": task}


@app.delete("/api/autocluster-tasks/{task_id}")
def api_delete_autocluster_task(task_id: str):
    if not auto_cluster_queue.dismiss(task_id):
        raise HTTPException(status_code=409, detail="Die Aufgabe ist noch nicht beendet.")
    return {"status": "removed"}


@app.get("/api/events")
async def api_events():
    """Stream live backend state to subscribed clients via Server-Sent Events.

    On connect the client receives the latest snapshot for every topic
    (``imports``, ``autocluster``, ``thumbnail-warmup``, ``clusters``,
    ``favorites``), then
    incremental updates as they happen. This replaces the previous polling.
    """
    return StreamingResponse(
        event_hub.stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            # Disable proxy buffering so events are flushed immediately.
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/library-identity")
def api_library_identity(response: Response):
    """Return the current library epoch even when the latest event was coalesced."""
    generation = library.get_generation()
    identity = get_person_suggestion_epoch()
    library.get_generation(generation)
    response.headers["Cache-Control"] = "no-store"
    return {"library_id": identity}


@app.delete("/api/imports/history")
@guard_import_library_change
def api_delete_import_history():
    return {"removed_count": import_queue.clear_history()}


@app.post("/api/imports/{job_id}/pause")
@guard_import_library_change
def api_pause_import(job_id: str):
    result = import_queue.pause(job_id)
    if result is None:
        raise HTTPException(status_code=409, detail="Die Aufgabe kann nicht pausiert werden.")
    photo_work.wake_waiters()
    return result


@app.post("/api/imports/{job_id}/resume")
@guard_import_library_change
def api_resume_import(job_id: str):
    result = import_queue.resume(job_id)
    if result is None:
        raise HTTPException(status_code=409, detail="Die Aufgabe kann nicht fortgesetzt werden.")
    photo_work.wake_waiters()
    return result


@app.post("/api/imports/{job_id}/retry", status_code=202)
@safe_cluster_mutation
def api_retry_import_issues(request: Request, job_id: str):
    """Queue the recorded skipped paths from a finished import."""
    try:
        job = import_queue.retry_issues(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return serialize_import_snapshot({"jobs": [job]}, get_display_platform(request))["jobs"][0]


@app.post("/api/imports/{job_id}/cancel")
@guard_import_library_change
def api_cancel_import(job_id: str):
    result = import_queue.cancel(job_id)
    if result is None:
        raise HTTPException(status_code=409, detail="Die Aufgabe kann nicht abgebrochen werden.")
    photo_work.wake_waiters()
    import_sources.block_automatic_import(job_id)
    return result


@app.delete("/api/imports/{job_id}/history")
@guard_import_library_change
def api_delete_import_history_entry(job_id: str):
    result = import_queue.delete_terminal(job_id)
    if result is None:
        raise HTTPException(status_code=409, detail="Die Aufgabe ist noch nicht beendet.")
    return result


@app.delete("/api/imports/{job_id}")
@guard_import_library_change
def api_cancel_or_remove_import(job_id: str):
    """Cancel a running import or remove another queue entry.

    Args:
        job_id: Import job identifier.

    Returns:
        Cancellation or removal result.

    Raises:
        HTTPException: If the job does not exist.
    """
    result = import_queue.cancel_or_remove(job_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Die Aufgabe wurde nicht gefunden.")
    if result.get("status") in {"cancelling", "cancelled"}:
        photo_work.wake_waiters()
        import_sources.block_automatic_import(job_id)
    return result


# -----------------------------
# CLUSTERS
# -----------------------------


@app.get("/api/clusters")
def api_clusters():
    """List compact cluster summaries for the sidebar."""
    return list_cluster_summaries()


@app.get("/api/clusters-overview")
def api_clusters_overview():
    """Return the cluster-page bootstrap payload in a single round trip."""
    return _assignment_snapshot(get_cluster_overview)


def _assignment_snapshot(read):
    generation = library.get_generation()
    library_id = get_person_suggestion_epoch()
    result = read()
    library.get_generation(generation)
    return {**result, "assignment_library_id": library_id}


@app.get("/api/person-suggestions")
def api_person_suggestions(response: Response):
    """List conservative, reviewable matches for existing people."""
    generation = library.get_generation()
    with library.write_lock:
        suggestions, pending, library_id, reviewable = get_person_suggestion_snapshot()
    library.get_generation(generation)
    response.headers[PERSON_SUGGESTIONS_PENDING_HEADER] = "1" if pending else "0"
    response.headers[PERSON_SUGGESTIONS_REVIEWABLE_HEADER] = "1" if reviewable else "0"
    response.headers[ASSIGNMENT_LIBRARY_ID_HEADER] = library_id
    response.headers["Cache-Control"] = "no-store"
    return suggestions


@app.post("/api/person-suggestions/accept")
@safe_cluster_mutation(interactive=True, cancel_reclustering=False)
def api_accept_person_suggestions(data: dict = Body(...)):
    """Confirm one or several proposals in a single user action."""
    assignments = data.get("assignments")
    if not isinstance(assignments, list) or any(
        not isinstance(item, dict) or not isinstance(item.get("proposal_token"), str)
        for item in assignments
    ):
        raise HTTPException(
            status_code=409,
            detail="Lade die Vorschläge neu und wähle die Gesichter erneut aus.",
        )
    try:
        history_action = None
        with _handle_sqlite_write_contention(), shared_library_preview.local_face_history_allowed() as history_available:
            if data.get("record_history") is True and history_available:
                updated, history_action = accept_person_suggestion_assignments(assignments, record_history=True)
            else:
                updated = accept_person_suggestion_assignments(assignments)
    except PersonSuggestionPhotoConflict as exc:
        return JSONResponse(status_code=409, content={
            "code": "person_suggestion_photo_conflict",
            "detail": str(exc),
            "conflicts": exc.conflicts,
        })
    except StalePersonSuggestionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    reset_import_resources()
    mark_cluster_assignments_dirty("accept_person_suggestions")
    notify_clusters_changed("accept_person_suggestions")
    return {"status": "ok", "accepted_count": updated, "history_action": history_action}


@app.post("/api/person-suggestions/{cluster_id}/dismiss")
@safe_cluster_mutation(interactive=True, cancel_reclustering=False)
def api_dismiss_person_suggestion(cluster_id: int, data: dict | None = Body(default=None)):
    """Dismiss a proposal while leaving its cluster unassigned."""
    token = (data or {}).get("proposal_token")
    if not isinstance(token, str) or not token:
        raise HTTPException(status_code=409, detail="Lade die Vorschläge neu und versuche es erneut.")
    try:
        with _handle_sqlite_write_contention():
            dismiss_person_suggestion(cluster_id, token)
    except StalePersonSuggestionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    notify_clusters_changed("dismiss_person_suggestion")
    return {"status": "ok"}


@app.get("/api/review-suggestions")
def api_review_suggestions():
    """List conservative proposals learned from explicit review decisions."""
    with library.write_lock:
        library_id = get_person_suggestion_epoch()
        return [dict(item, library_id=library_id) for item in list_review_suggestions()]


@app.post("/api/review-suggestions/accept")
@safe_cluster_mutation(interactive=True, cancel_reclustering=False)
def api_accept_review_suggestions(data: dict = Body(...)):
    cluster_ids = data.get("cluster_ids") or data.get("clusterIds") or []
    expected_statuses = data.get("expected_review_statuses")
    expected_face_ids = data.get("expected_face_ids")
    if (
        data.get("library_id") != get_person_suggestion_epoch()
        or not isinstance(expected_statuses, dict)
        or not isinstance(expected_face_ids, dict)
    ):
        raise HTTPException(status_code=409, detail="Lade die Vorschläge neu und prüfe die Gesichter erneut.")
    try:
        history_action = None
        with _handle_sqlite_write_contention(), shared_library_preview.local_face_history_allowed() as history_available:
            if data.get("record_history") is True and history_available:
                updated, history_action = accept_review_suggestions(
                    cluster_ids, expected_statuses, expected_face_ids, record_history=True,
                )
            else:
                updated = accept_review_suggestions(cluster_ids, expected_statuses, expected_face_ids)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    reset_import_resources()
    mark_cluster_assignments_dirty("accept_review_suggestions")
    notify_clusters_changed("accept_review_suggestions")
    return {"status": "ok", "accepted_count": updated, "history_action": history_action}


@app.post("/api/review-suggestions/{cluster_id}/dismiss")
@safe_cluster_mutation
def api_dismiss_review_suggestion(cluster_id: int, data: dict | None = Body(default=None)):
    payload = data or {}
    category = payload.get("review_status")
    if payload.get("library_id") != get_person_suggestion_epoch() or category not in ("unknown_person", "not_face"):
        raise HTTPException(status_code=409, detail="Lade die Aussortiervorschläge neu und versuche es erneut.")
    try:
        dismiss_review_suggestion(cluster_id, category)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    notify_clusters_changed("dismiss_review_suggestion")
    return {"status": "ok"}


@app.post("/api/clusters/recluster")
@safe_cluster_mutation
def api_recluster_clusters():
    """Schedule a full rebuild including each person's internal subclusters.

    The request is always accepted: if an import currently holds the writer the
    task is queued and starts on its own once the import finishes.
    """
    idle_recluster_scheduler.clear()
    task = schedule_full_recluster("manual_recluster")
    status = task.get("status") if task else "noop"
    return {"scheduled": task is not None, "status": status, "task": task}


@app.get("/api/face-review-groups")
def api_face_review_groups():
    """List non-cluster review queues and their counts."""
    return list_face_review_groups()


@app.get("/api/clusters/{cluster_id}")
def api_cluster_detail(cluster_id: int):
    """Return compact metadata for one cluster."""
    cluster = get_cluster_summary(cluster_id)
    if cluster is None:
        raise HTTPException(status_code=404, detail="Die Gesichtsgruppe wurde nicht gefunden.")
    return cluster


@app.get("/api/clusters/{cluster_id}/faces")
def api_cluster_faces(cluster_id: int):
    """Return faces for one cluster only."""
    def read():
        cluster = get_cluster_summary(cluster_id)
        if cluster is None:
            raise HTTPException(status_code=404, detail="Die Gesichtsgruppe wurde nicht gefunden.")
        return {**cluster, "faces": get_cluster_faces(cluster_id)}
    return _assignment_snapshot(read)


@app.get("/api/face-review-groups/{group_key}/faces")
def api_face_review_group_faces(group_key: str):
    """Return faces for one non-cluster review queue."""
    try:
        normalize_face_review_group(group_key)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _assignment_snapshot(partial(get_faces_for_review_group, group_key))


@app.post("/api/clusters/{cluster_id}/assign-person")
@safe_cluster_mutation
def api_assign_person_to_cluster(cluster_id: int, data: dict = Body(...)):
    """Assign a cluster to a person.

    Args:
        cluster_id: Cluster identifier to update.
        data: Request body containing the person name.

    Returns:
        Success status.

    Raises:
        HTTPException: If no person name is supplied.
    """
    person_name = data.get("person_name") or data.get("personName")
    if not person_name or not str(person_name).strip():
        raise HTTPException(status_code=400, detail="Gib einen Namen ein.")
    try:
        assign_cluster_to_person(cluster_id, str(person_name))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    reset_import_resources()
    mark_cluster_assignments_dirty("assign_person")
    notify_clusters_changed("assign_person")
    return {"status": "ok"}


@app.patch("/api/clusters/{cluster_id}")
@safe_cluster_mutation
def api_rename_cluster(cluster_id: int, data: dict = Body(...)):
    """Rename one cluster."""
    label = data.get("label") or data.get("cluster_label") or data.get("clusterLabel")
    if not label or not str(label).strip():
        raise HTTPException(status_code=400, detail="Gib einen Namen für die Gesichtsgruppe ein.")
    try:
        rename_cluster(cluster_id, str(label))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    notify_clusters_changed("rename_cluster")
    return {"status": "ok"}


@app.post("/api/clusters/{cluster_id}/remove-face/{face_id}")
@safe_cluster_mutation
def api_remove_face_from_cluster(cluster_id: int, face_id: int):
    """Remove a face from a specific cluster.

    Args:
        cluster_id: Expected cluster identifier.
        face_id: Face identifier to remove.

    Returns:
        Success status.

    Raises:
        HTTPException: If the face is not assigned to the cluster.
    """
    try:
        updated = remove_faces_from_cluster(cluster_id, [face_id])
    except LookupError as exc:
        raise HTTPException(
            status_code=404,
            detail="Das Gesicht gehört nicht mehr zu dieser Gesichtsgruppe.",
        )
    reset_import_resources()
    mark_cluster_assignments_dirty("remove_face")
    notify_clusters_changed("remove_face")
    return {"status": "ok", "updated_count": updated}


def _expected_face_assignments(rows):
    if rows is None:
        return None
    detail = "Die Angaben zur Gesichtsauswahl sind ungültig."
    if not isinstance(rows, list):
        raise HTTPException(status_code=400, detail=detail)
    expected = {}
    for row in rows:
        if not isinstance(row, dict):
            raise HTTPException(status_code=400, detail=detail)
        face_id, cluster_id, status = row.get("id"), row.get("cluster_id"), row.get("review_status")
        person_name = row.get("person_name")
        if (
            type(face_id) is not int or face_id <= 0 or face_id in expected
            or (cluster_id is not None and (type(cluster_id) is not int or cluster_id <= 0))
            or status not in ("active", "unknown_person", "not_face")
            or "person_name" not in row or (person_name is not None and not isinstance(person_name, str))
        ):
            raise HTTPException(status_code=400, detail=detail)
        expected[face_id] = (cluster_id, status, person_name)
    return expected


_SHARED_FACE_HISTORY_BLOCK = "Rückgängig und Wiederholen sind bei schreibend abgeglichenen Fotoordnern deaktiviert."


@app.get("/api/faces/action-history")
def api_face_action_history():
    generation = library.get_generation()
    library_id = get_person_suggestion_epoch()
    with shared_library_preview.local_face_history_allowed() as allowed:
        result = face_action_history(library_id, blocked_reason=None if allowed else _SHARED_FACE_HISTORY_BLOCK)
    library.get_generation(generation)
    return result


class _FaceActionReplay(BaseModel):
    action_id: str = Field(min_length=1, max_length=64)
    library_id: str = Field(min_length=1, max_length=64)
    revision: int = Field(ge=0)


def _replay_face_action(selection: _FaceActionReplay, *, redo: bool):
    library.get_generation()
    if selection.library_id != get_person_suggestion_epoch():
        raise HTTPException(status_code=409, detail="Die Bibliothek wurde gewechselt. Lade den Änderungsverlauf neu.")
    with shared_library_preview.local_face_history_allowed() as allowed:
        if not allowed:
            raise HTTPException(status_code=409, detail=_SHARED_FACE_HISTORY_BLOCK)
        try:
            result = replay_face_action(selection.action_id, selection.revision, selection.library_id, redo=redo)
        except FaceActionConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    reset_import_resources()
    if result["action"]["action"] in ("rename_person", "merge_persons"):
        person_suggestion_worker.wake()
    reason = "redo_face_action" if redo else "undo_face_action"
    mark_cluster_assignments_dirty(reason)
    notify_clusters_changed(reason)
    return result


@app.post("/api/faces/action-history/undo")
@safe_cluster_mutation
def api_undo_face_action(selection: _FaceActionReplay):
    return _replay_face_action(selection, redo=False)


@app.post("/api/faces/action-history/redo")
@safe_cluster_mutation
def api_redo_face_action(selection: _FaceActionReplay):
    return _replay_face_action(selection, redo=True)


def _review_person_id(value: object) -> int:
    if type(value) is not int or not 0 < value <= 2**63 - 1:
        raise HTTPException(status_code=400, detail="Wähle eine gültige Person aus.")
    return value


def _expected_review_face_metadata(rows: list[dict]) -> dict[int, tuple[str, bool]]:
    expected = {}
    for row in rows:
        origin = row.get("assignment_origin")
        trusted = row.get("is_trusted")
        if origin not in ("unknown", "manual", "confirmed", "automatic") or type(trusted) is not bool:
            raise HTTPException(status_code=400, detail="Lade die Zuordnung und den Referenzstatus erneut.")
        expected[row["id"]] = (origin, trusted)
    return expected


@app.post("/api/faces/batch")
@safe_cluster_mutation(interactive=True, cancel_reclustering=False)
def api_batch_update_faces(data: dict = Body(...)):
    """Apply one batch review action to selected faces."""
    action = str(data.get("action") or "").strip()
    face_ids = data.get("face_ids") or data.get("faceIds") or []
    try:
        library.get_generation()
        expected_library_id = data.get("expected_library_id")
        if expected_library_id is not None and expected_library_id != get_person_suggestion_epoch():
            raise HTTPException(status_code=409, detail="Die Bibliothek wurde gewechselt. Lade die Gesichtsauswahl neu.")
        expected_faces = _expected_face_assignments(data.get("expected_faces"))
        review_person = None
        review_metadata = None
        if "review_source_person_id" in data or action == "move_to_unnamed":
            review_person = _review_person_id(data.get("review_source_person_id"))
            if not expected_library_id or not expected_faces or len(expected_faces) > 200:
                raise HTTPException(status_code=400, detail="Lade und markiere die zu prüfenden Gesichter erneut.")
            if action not in {"assign_person", "mark_unknown_person", "move_to_unnamed"}:
                raise HTTPException(status_code=400, detail="Diese Aktion ist in der Zuordnungsprüfung nicht verfügbar.")
            review_metadata = _expected_review_face_metadata(data["expected_faces"])
        if action == "remove_from_cluster":
            cluster_id = int(data.get("cluster_id") or data.get("clusterId"))
            updated = remove_faces_from_cluster(cluster_id, face_ids, expected_faces=expected_faces)
            response = {"status": "ok", "updated_count": updated}
        elif action == "create_cluster":
            cluster_id = create_cluster_from_faces(face_ids, expected_faces=expected_faces)
            response = {"status": "ok", "cluster_id": cluster_id}
        elif action == "move_to_unnamed":
            with shared_library_preview.local_face_history_allowed() as record_history:
                updated_count, history_action = move_faces_to_unnamed(
                    face_ids, review_person, expected_faces=expected_faces, reject_previous=True,
                    record_history=record_history, expected_review_metadata=review_metadata,
                )
            response = {"status": "ok", "updated_count": updated_count, "history_action": history_action}
        elif action in {"assign_person", "mark_unknown_person", "mark_not_face"}:
            review_options = {
                "expected_source_person_id": review_person, "reject_source": True,
                "expected_review_metadata": review_metadata,
            } if review_person else {}
            with shared_library_preview.local_face_history_allowed() as record_history:
                if action == "assign_person":
                    person_name = data.get("person_name") or data.get("personName")
                    if not person_name or not str(person_name).strip():
                        raise HTTPException(status_code=400, detail="Gib einen Namen ein.")
                    if review_person:
                        if "expected_target_person_id" not in data:
                            raise HTTPException(status_code=400, detail="Wähle die Zielperson erneut aus.")
                        target = data["expected_target_person_id"]
                        if target is not None:
                            target = _review_person_id(target)
                            if target == review_person:
                                raise HTTPException(status_code=400, detail="Wähle eine andere Person aus.")
                        review_options["expected_target_person_id"] = target
                    result = assign_faces_to_person(
                        face_ids, str(person_name), expected_faces=expected_faces, record_history=record_history,
                        **review_options,
                    )
                    response_field = "cluster_id"
                else:
                    status = "unknown_person" if action == "mark_unknown_person" else "not_face"
                    result = mark_faces_with_review_status(
                        face_ids, status, expected_faces=expected_faces, record_history=record_history,
                        **review_options,
                    )
                    response_field = "updated_count"
            if record_history:
                value, history_action = result
                response = {"status": "ok", response_field: value, "history_action": history_action}
            else:
                response = {"status": "ok", response_field: result}
        elif action == "restore_to_manual_review":
            updated = restore_faces_to_manual_review(face_ids, expected_faces=expected_faces)
            response = {"status": "ok", "updated_count": updated}
        else:
            raise HTTPException(status_code=400, detail="Diese Aktion ist nicht verfügbar.")
    except (StaleFaceAssignmentError, StalePersonRenameTargetError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except sqlite3.OperationalError as error:
        _raise_if_sqlite_write_busy(error)
        raise
    reset_import_resources()
    mark_cluster_assignments_dirty(f"faces_batch:{action}")
    notify_clusters_changed(f"faces_batch:{action}")
    return response


_ASSIGNMENT_REVIEW_PAGE = 24
_AssignmentReviewId = Annotated[int, Field(gt=0, le=2**63 - 1)]
_AssignmentReviewFingerprint = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


@app.get("/api/assignment-review/status")
def api_assignment_review_status():
    generation = library.get_generation()
    status = assignment_review_status()
    library.get_generation(generation)
    return status


class _AssignmentReviewScope(BaseModel):
    library_id: str = Field(min_length=1, max_length=64)
    person_id: _AssignmentReviewId | None = None
    face_id: _AssignmentReviewId | None = None


class _AssignmentReviewArchive(_AssignmentReviewScope):
    tokens: list[_AssignmentReviewFingerprint] = Field(min_length=1, max_length=200)


class _AssignmentReviewArchiveUndo(BaseModel):
    library_id: str = Field(min_length=1, max_length=64)
    batch_id: str = Field(min_length=1, max_length=64)


class _AssignmentReviewDismiss(_AssignmentReviewScope):
    case_id: _AssignmentReviewFingerprint
    archive_token: _AssignmentReviewFingerprint | None = None


class _WeakPairSplit(_AssignmentReviewScope):
    case_id: _AssignmentReviewFingerprint
    face_ids: list[_AssignmentReviewId] = Field(min_length=2, max_length=2)


class _AssignmentReviewResolve(_AssignmentReviewScope):
    case_id: _AssignmentReviewFingerprint
    case_anchor_id: _AssignmentReviewId | None = None
    kind: Literal["recurrence", "same_photo", "similar_name", "outlier", "profile_comparison", "weak_pair"]
    action: Literal["confirm_references", "move_to_unnamed", "mark_unknown_person", "assign_person", "confirm_group"]
    face_ids: list[_AssignmentReviewId] = Field(min_length=1, max_length=32)
    expected_faces: list[dict] = Field(default_factory=list, max_length=32)
    target_person_id: _AssignmentReviewId | None = None
    target_person_name: str | None = Field(default=None, max_length=256)


class _AssignmentReviewReferences(BaseModel):
    library_id: str = Field(min_length=1, max_length=64)
    person_id: _AssignmentReviewId
    face_ids: list[_AssignmentReviewId] = Field(min_length=1, max_length=32)
    expected_faces: list[dict] = Field(min_length=1, max_length=32)
    trusted: bool = True


def _require_assignment_review_library(library_id: str) -> None:
    if library_id != get_person_suggestion_epoch():
        raise HTTPException(status_code=409, detail="Die Bibliothek wurde gewechselt. Lade die Zuordnungsprüfung neu.")


def _archive_assignment_review_item(candidate: dict) -> dict:
    person_id = candidate["person_id"]
    person_name = candidate["person_name"]
    token = candidate.get("token")
    item = {
        "id": token or candidate["id"], "kind": "archive", "person_id": person_id, "person_name": person_name,
        "reference_face_ids": [],
        "faces": [{
            "face_id": candidate["face_id"], "image_id": candidate["image_id"],
            "person_id": person_id, "person_name": person_name, "cluster_id": candidate["cluster_id"],
            "review_status": "active", "assignment_origin": candidate.get("assignment_origin", "unknown"),
            "filename": candidate["photo_filename"], "is_trusted": candidate.get("is_trusted", False),
        }],
    }
    if token:
        item.update(archive_token=token, restore_status=candidate["restore_status"],
                    source_name=candidate["source_name"], source_date=candidate["source_date"])
    else:
        item["reason_code"] = candidate["reason"]
    return item


def _assignment_review_page(person_id, face_id, offset, scan_after, include_weak_pairs, include_profile_comparisons,
                            page_source, page_generation):
    with closing(get_conn()) as conn:
        conn.execute("BEGIN")
        generation = assignment_review_page_generation(conn)
        if page_generation is not None and page_generation != generation:
            raise HTTPException(status_code=409, detail="Die Prüfung hat sich geändert. Lade die Hinweise ab Seite eins.")
        can_use_cache = scan_after is None and face_id is None and not include_weak_pairs
        hints, status = None, None
        if page_source != "window" and can_use_cache:
            hints, status = cached_assignment_review(
                person_id=person_id, offset=offset, limit=_ASSIGNMENT_REVIEW_PAGE,
                profile_comparisons=include_profile_comparisons, connection=conn,
            )
        if page_source == "cache" and hints is None:
            raise HTTPException(status_code=409, detail="Die Prüfung hat sich geändert. Lade die Hinweise ab Seite eins.")
        source = "cache" if hints is not None else "window"
        if hints is None:
            parameters = dict(offset=offset, limit=_ASSIGNMENT_REVIEW_PAGE, scan_after=scan_after, connection=conn)
            if include_weak_pairs:
                hints = list_weak_pair_review(**parameters)
            elif include_profile_comparisons:
                hints = list_profile_comparisons(person_id=person_id, face_id=face_id, **parameters)
            else:
                hints = list_assignment_review(person_id=person_id, face_id=face_id, **parameters)
                if status is None:
                    status = assignment_review_status(connection=conn)
        if include_weak_pairs or include_profile_comparisons:
            status = None
        return {**hints, "page_source": source, "page_generation": generation}, status


@app.get("/api/assignment-review")
def api_assignment_review(
    person_id: Annotated[int | None, Query(gt=0, le=2**63 - 1)] = None,
    face_id: Annotated[int | None, Query(gt=0, le=2**63 - 1)] = None,
    offset: Annotated[int, Query(ge=0, le=2**31 - 1)] = 0,
    archive_offset: Annotated[int, Query(ge=0, le=2**31 - 1)] = 0,
    scan_after: Annotated[int | None, Query(gt=0, le=2**63 - 1)] = None,
    include_weak_pairs: bool = False,
    include_profile_comparisons: bool = False,
    page_source: Literal["window", "cache"] | None = None,
    page_generation: Annotated[int | None, Query(gt=0, le=2**63 - 1)] = None,
):
    generation = library.get_generation()
    library_id = get_person_suggestion_epoch()
    if include_weak_pairs and (person_id is not None or face_id is not None):
        raise HTTPException(status_code=422, detail="Zweiergruppen können in der allgemeinen Prüfung geöffnet werden.")
    if include_weak_pairs and include_profile_comparisons:
        raise HTTPException(status_code=422, detail="Wähle nur eine Vergleichsansicht aus.")
    face = get_assignment_review_face(face_id) if face_id is not None else None
    if face is not None and person_id is not None and face["person_id"] != person_id:
        library.get_generation(generation)
        raise HTTPException(status_code=404, detail="Das Gesicht hat keine aktuelle Personenzuordnung.")
    if face is not None:
        person_id = face["person_id"]
    person = get_person_directory_entry(person_id) if person_id is not None else None
    if person_id is not None and person is None:
        library.get_generation(generation)
        raise HTTPException(status_code=404, detail="Diese Person wurde nicht gefunden.")
    hints, review_status = _assignment_review_page(
        person_id, face_id, offset, scan_after, include_weak_pairs, include_profile_comparisons, page_source, page_generation,
    )
    backups = {
        "candidates": [], "conflicts": [], "review_count": 0, "has_more": False,
        "checked_backups": 0, "skipped_conflicts": 0, "dismissed_count": 0, "latest_batch": None,
    } if include_weak_pairs or include_profile_comparisons else preview_archive_repair(
        person_id=person_id, face_id=face_id, offset=archive_offset, limit=_ASSIGNMENT_REVIEW_PAGE, include_conflicts=True,
    )
    with shared_library_preview.local_face_history_allowed() as history_available:
        result = {
            **hints, "library_id": library_id, "face": face,
            "person": {"id": person["id"], "name": person["name"]} if person else None,
            "history_available": history_available,
            "history_blocked_reason": None if history_available else _SHARED_FACE_HISTORY_BLOCK,
            "archive": {
                "items": [_archive_assignment_review_item(item) for item in backups["candidates"] + backups["conflicts"]],
                "total": backups["review_count"], "has_more": backups["has_more"],
                "checked_backups": backups["checked_backups"], "skipped_conflicts": backups["skipped_conflicts"],
                "dismissed_count": backups["dismissed_count"], "latest_batch": backups["latest_batch"],
                "diagnostics": {
                    "available_backups": backups.get("available_backups", 0),
                    "skipped_backups": backups.get("skipped_backups", 0),
                    "scan_limited": backups.get("scan_limited", False),
                    "backup_sources": backups.get("backup_sources", []),
                },
            },
        }
        if review_status is not None:
            result["background_status"] = review_status
    library.get_generation(generation)
    return result


@app.get("/api/assignment-review/references/{person_id}")
def api_assignment_review_references(
    person_id: Annotated[int, ApiPath(gt=0, le=2**63 - 1)],
    offset: Annotated[int, Query(ge=0, le=2**31 - 1)] = 0,
):
    generation = library.get_generation()
    result = list_assignment_review_references(person_id=person_id, offset=offset, limit=_ASSIGNMENT_REVIEW_PAGE)
    library.get_generation(generation)
    return result


@app.post("/api/assignment-review/references")
@safe_cluster_mutation(interactive=True)
def api_confirm_assignment_review_references(selection: _AssignmentReviewReferences):
    _require_assignment_review_library(selection.library_id)
    expected = _expected_face_assignments(selection.expected_faces)
    review_metadata = _expected_review_face_metadata(selection.expected_faces)
    try:
        with shared_library_preview.local_face_history_allowed() as record_history, _handle_sqlite_write_contention():
            count, history_action = set_trusted_assignment_examples(
                selection.face_ids, selection.person_id, trusted=selection.trusted, expected_faces=expected,
                record_history=record_history, expected_review_metadata=review_metadata,
            )
    except (LookupError, StaleFaceAssignmentError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    person_suggestion_worker.wake()
    assignment_review_worker.wake()
    notify_clusters_changed("assignment_review_references")
    return {"updated_count": count, "history_action": history_action}


@app.post("/api/assignment-review/dismiss")
@safe_cluster_mutation
def api_dismiss_assignment_review(selection: _AssignmentReviewDismiss):
    _require_assignment_review_library(selection.library_id)
    if selection.archive_token:
        try:
            return dismiss_archive_repair([selection.archive_token], person_id=selection.person_id, face_id=selection.face_id)
        except (LookupError, ValueError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    dismiss_evidence(selection.case_id)
    event_hub.publish("assignment-review", {})
    return {"count": 1}


@app.post("/api/assignment-review/archive/apply")
@safe_cluster_mutation
def api_apply_assignment_review_archive(selection: _AssignmentReviewArchive):
    _require_assignment_review_library(selection.library_id)
    with shared_library_preview.local_face_history_allowed() as history_available:
        if not history_available:
            raise HTTPException(status_code=409, detail=_SHARED_FACE_HISTORY_BLOCK)
        operation = partial(apply_archive_repair, person_id=selection.person_id, face_id=selection.face_id)
        return _finish_archive_repair(operation, selection.tokens)


@app.post("/api/assignment-review/weak-pair/split")
@safe_cluster_mutation
def api_split_weak_pair(selection: _WeakPairSplit):
    _require_assignment_review_library(selection.library_id)
    with shared_library_preview.local_face_history_allowed() as history_available:
        if not history_available:
            raise HTTPException(status_code=409, detail=_SHARED_FACE_HISTORY_BLOCK)
        try:
            count, history_action = split_weak_pair(selection.case_id, selection.face_ids)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    reset_import_resources()
    person_suggestion_worker.wake()
    assignment_review_worker.wake()
    notify_clusters_changed("split_weak_pair")
    return {"updated_count": count, "history_action": history_action}


@app.post("/api/assignment-review/resolve")
@safe_cluster_mutation
def api_resolve_assignment_review(selection: _AssignmentReviewResolve):
    _require_assignment_review_library(selection.library_id)
    action = selection.action
    face_ids = selection.face_ids
    try:
        with shared_library_preview.local_face_history_allowed() as history_available:
            if not history_available:
                raise HTTPException(status_code=409, detail=_SHARED_FACE_HISTORY_BLOCK)
            if action == "confirm_group":
                if selection.kind != "weak_pair" or selection.person_id is not None or selection.face_id is not None:
                    raise HTTPException(status_code=422, detail="Wähle eine unbenannte Zweiergruppe.")
                count, history = confirm_weak_pair(selection.case_id, face_ids)
            else:
                if selection.kind == "weak_pair" or selection.person_id is None:
                    raise HTTPException(status_code=422, detail="Wähle Gesichter in einem benannten Profil.")
                count, history = _resolve_named_review(selection)
    except (LookupError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    if action in ("move_to_unnamed", "mark_unknown_person", "assign_person"):
        reset_import_resources()
        mark_cluster_assignments_dirty("resolve_assignment_review")
    else:
        person_suggestion_worker.wake()
        assignment_review_worker.wake()
    notify_clusters_changed("resolve_assignment_review")
    return {"updated_count": count, "history_action": history}


def _resolve_named_review(selection):
    face_ids, person_id = selection.face_ids, selection.person_id
    expected_faces = _expected_face_assignments(selection.expected_faces)
    if expected_faces is None or set(expected_faces) != set(face_ids):
        raise HTTPException(status_code=422, detail="Lade die ausgewählten Gesichter erneut.")
    validate = partial(
        require_named_review_selection, case_id=selection.case_id, kind=selection.kind, person_id=person_id,
        face_id=selection.face_id, case_anchor_id=selection.case_anchor_id, face_ids=face_ids, action=selection.action,
        expected_faces=expected_faces, target_person_id=selection.target_person_id,
    )
    options = dict(record_history=True,
                   expected_review_metadata=_expected_review_face_metadata(selection.expected_faces), validate=validate)
    if selection.action == "confirm_references":
        return set_trusted_assignment_examples(face_ids, person_id, **options)
    if selection.action == "move_to_unnamed":
        return move_faces_to_unnamed(face_ids, person_id, reject_previous=True, **options)
    if selection.action == "mark_unknown_person":
        return mark_faces_with_review_status(
            face_ids, "unknown_person", expected_source_person_id=person_id, reject_source=True, **options,
        )
    target = selection.target_person_name
    if not target or not target.strip() or selection.target_person_id == person_id:
        raise HTTPException(status_code=422, detail="Wähle eine andere Person als Ziel.")
    result = assign_faces_to_person(
        face_ids, target, expected_source_person_id=person_id, reject_source=True,
        expected_target_person_id=selection.target_person_id, **options,
    )
    return len(face_ids), result[1]


@app.post("/api/assignment-review/archive/undo")
@safe_cluster_mutation
def api_undo_assignment_review_archive(selection: _AssignmentReviewArchiveUndo):
    _require_assignment_review_library(selection.library_id)
    with shared_library_preview.local_face_history_allowed() as history_available:
        if not history_available:
            raise HTTPException(status_code=409, detail=_SHARED_FACE_HISTORY_BLOCK)
        return _finish_archive_repair(undo_archive_repair, selection.batch_id)


# -----------------------------
# PERSONS
# -----------------------------


@app.get("/api/persons")
def api_persons():
    """List known people.

    Returns:
        Person identifier and name dictionaries.
    """
    return list_persons()


@app.get("/api/person-directory")
def api_person_directory(
    search: Annotated[str, Query(max_length=200)] = "",
    limit: Annotated[int, Query(ge=1, le=MAX_PERSON_DIRECTORY_PAGE_SIZE)] = 24,
    offset: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0,
    needs_review: bool = False,
):
    generation = library.get_generation()
    result = list_person_directory(search, limit, offset, needs_review=needs_review)
    library.get_generation(generation)
    return result


@app.get("/api/person-directory/{person_id}")
def api_person_profile(person_id: Annotated[int, ApiPath(ge=1, le=2**63 - 1)]):
    generation = library.get_generation()
    library_id = get_person_suggestion_epoch()
    profile = get_person_directory_entry(person_id)
    library.get_generation(generation)
    if profile is None:
        raise HTTPException(status_code=404, detail="Diese Person wurde nicht gefunden.")
    return {**profile, "assignment_library_id": library_id}


@app.get("/api/person-directory/{person_id}/photos")
def api_person_photos(
    request: Request,
    person_id: Annotated[int, ApiPath(ge=1, le=2**63 - 1)],
    limit: Annotated[int, Query(ge=1, le=MAX_PERSON_DIRECTORY_PAGE_SIZE)] = 24,
    offset: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0,
    favorites_only: bool = False,
):
    generation = library.get_generation()
    if get_person_directory_entry(person_id) is None:
        library.get_generation(generation)
        raise HTTPException(status_code=404, detail="Diese Person wurde nicht gefunden.")
    rows, total = list_images_page(
        limit=limit, offset=offset, person_id=person_id,
        **({"selection": GeoPhotoSelection(favorites_only=True)} if favorites_only else {}),
    )
    items = _group_image_rows(rows, get_display_platform(request))
    library.get_generation(generation)
    return {
        "items": items, "total": total, "offset": offset, "limit": limit,
        "has_more": offset + len(items) < total, "available_persons": [],
    }


@app.get("/api/persons/{person_id}/faces")
def api_person_faces(person_id: int):
    """List faces assigned to a person.

    Args:
        person_id: Person identifier.

    Returns:
        Face dictionaries assigned through clusters.
    """
    return get_person_faces(person_id)


_PERSON_NAME_CONFLICT_MESSAGE = (
    "Eine andere Person hat bereits diesen vollständigen Namen. "
    "Führe die Personen zusammen oder ergänze den vollständigen Namen."
)
MAX_PERSON_NAME_LENGTH = 255


def _person_name_parts_from_body(data: dict) -> dict:
    """Validate and clean optional first, last and nickname fields."""
    parts = {}
    for field in PERSON_NAME_PART_FIELDS:
        if field not in data:
            continue
        value = data[field]
        if value is not None and not isinstance(value, str):
            raise HTTPException(status_code=400, detail="Gib die Namen als Text ein.")
        cleaned = clean_person_name_part(value)
        if cleaned is not None and len(cleaned) > MAX_PERSON_NAME_LENGTH:
            raise HTTPException(
                status_code=400, detail=f"Ein Name darf höchstens {MAX_PERSON_NAME_LENGTH} Zeichen lang sein.",
            )
        parts[field] = cleaned
    return parts


def _rename_person_options(data: dict) -> dict:
    options = {}
    if "expected_target_person_id" in data:
        target_id = data["expected_target_person_id"]
        if target_id is not None and (type(target_id) is not int or not 0 < target_id <= 2**63 - 1):
            raise HTTPException(status_code=400, detail="Wähle eine gültige Zielperson aus.")
        options["expected_target_person_id"] = target_id
    if "expected_source_name" in data:
        if not isinstance(data["expected_source_name"], str) or not data["expected_source_name"].strip():
            raise HTTPException(status_code=400, detail="Lade die Person erneut.")
        options["expected_source_name"] = data["expected_source_name"]
    return options


@app.patch("/api/persons/{person_id}")
@safe_cluster_mutation
def api_rename_person(person_id: int, data: dict = Body(...)):
    """Rename one person or edit their first name, last name and nickname."""
    if "expected_library_id" in data:
        _require_person_management_library(data["expected_library_id"])
    if data.keys() & {*PERSON_NAME_PART_FIELDS, "name_needs_review", "expected_name"}:
        return _update_person_names(person_id, data)
    name = data.get("name") or data.get("person_name") or data.get("personName")
    if not name or not str(name).strip():
        raise HTTPException(status_code=400, detail="Gib einen Namen ein.")
    options = _rename_person_options(data)
    try:
        with shared_library_preview.local_face_history_allowed() as record_history:
            result = rename_person(person_id, str(name), record_history=record_history, **options)
        next_person_id, history_action = result if record_history else (result, None)
    except StalePersonRenameTargetError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    reset_import_resources()
    person_suggestion_worker.wake()
    notify_clusters_changed("rename_person")
    return _person_change_response(next_person_id, history_action)


def _person_change_response(person_id: int, history_action: dict | None) -> dict:
    response = {"status": "ok", "person_id": person_id}
    if history_action is not None:
        response["history_action"] = history_action
    return response


def _update_person_names(person_id: int, data: dict):
    parts = _person_name_parts_from_body(data)
    if "name_needs_review" in data and data["name_needs_review"] is not False:
        raise HTTPException(status_code=400, detail="Die Prüfmarkierung kann nur entfernt werden.")
    expected_name = data.get("expected_name")
    if (parts or "expected_name" in data) and not isinstance(expected_name, str):
        raise HTTPException(status_code=400, detail="Lade die Person erneut.")
    name = data.get("name")
    if name is not None:
        if not isinstance(name, str) or not name.strip():
            raise HTTPException(status_code=400, detail="Gib einen vollständigen Namen ein.")
        if len(name.strip()) > MAX_PERSON_NAME_LENGTH:
            raise HTTPException(
                status_code=400,
                detail=f"Der vollständige Name darf höchstens {MAX_PERSON_NAME_LENGTH} Zeichen lang sein.",
            )
    options = _rename_person_options(data)
    # New clients rename in place; a merge needs an explicit target.
    options.setdefault("expected_target_person_id", None)
    try:
        with shared_library_preview.local_face_history_allowed() as record_history:
            next_person_id, renamed, *recorded = update_person_names(
                person_id, expected_name=expected_name, name_parts=parts, name=name,
                record_history=record_history, **options,
            )
    except PersonChangedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except StalePersonRenameTargetError as exc:
        if exc.conflict is not None and options["expected_target_person_id"] is None:
            raise HTTPException(
                status_code=409, detail={"message": _PERSON_NAME_CONFLICT_MESSAGE, "conflict": exc.conflict},
            ) from exc
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if renamed:
        reset_import_resources()
        person_suggestion_worker.wake()
        notify_clusters_changed("rename_person")
    else:
        notify_clusters_changed("person_names")
    return _person_change_response(next_person_id, recorded[0] if recorded else None)


@app.post("/api/persons/name-preview")
def api_preview_person_name(data: dict = Body(...)):
    """Preview the label of an edited or new person and who else changes. Read-only."""
    person_id = data.get("person_id")
    if person_id is not None and (type(person_id) is not int or not 0 < person_id <= 2**63 - 1):
        raise HTTPException(status_code=400, detail="Wähle eine gültige Person aus.")
    parts = _person_name_parts_from_body(data)
    name = data.get("name")
    if name is not None and not isinstance(name, str):
        raise HTTPException(status_code=400, detail="Gib einen vollständigen Namen ein.")
    generation = library.get_generation()
    try:
        result = preview_person_names(person_id, parts, name)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Diese Person wurde nicht gefunden.") from exc
    library.get_generation(generation)
    return result


@app.delete("/api/persons/{person_id}")
@safe_cluster_mutation
def api_delete_person(
    person_id: int,
    reassignment_group: str = Query(...),
    expected_library_id: Annotated[str | None, Query(max_length=128)] = None,
):
    """Delete one person and reclassify all assigned faces."""
    if expected_library_id is not None:
        _require_person_management_library(expected_library_id)
    try:
        normalize_face_review_group(reassignment_group)
        delete_person(person_id, reassignment_group)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    reset_import_resources()
    mark_cluster_assignments_dirty("delete_person")
    notify_clusters_changed("delete_person")
    return {"status": "ok"}


def _require_person_management_library(expected_library_id: str) -> None:
    if expected_library_id != get_person_suggestion_epoch():
        raise HTTPException(
            status_code=409,
            detail="Die Bibliothek hat sich geändert. Öffne das Personenprofil erneut.",
        )


# -----------------------------
# IMAGES
# -----------------------------


_SOURCE_WORKER_COUNT = 3
_SOURCE_TIMEOUT_SECONDS = 8
_source_work_lock = threading.Lock()
_source_work_queue: Queue = Queue(maxsize=8)
_source_workers_started = False
_preview_requests = PreviewRequests(_SOURCE_WORKER_COUNT + _source_work_queue.maxsize)


def _source_worker() -> None:
    """Keep potentially blocked source I/O out of the shared HTTP worker pool."""
    while True:
        future, operation, enqueued_at = _source_work_queue.get()
        if not future.set_running_or_notify_cancel():
            continue
        started = monotonic()
        photo_work.observe("photo-source", "queue_wait", started - enqueued_at)
        try:
            future.set_result(operation())
        except Exception as exc:
            future.set_exception(exc)
        finally:
            photo_work.observe("photo-source", "execution", monotonic() - started)


async def _run_source_work(operation, *, discard=None):
    global _source_workers_started
    with _source_work_lock:
        if not _source_workers_started:
            for worker in range(_SOURCE_WORKER_COUNT):
                threading.Thread(
                    target=_source_worker, name=f"image-source-{worker}", daemon=True,
                ).start()
            _source_workers_started = True
        future: Future = Future()
        try:
            _source_work_queue.put_nowait((future, operation, monotonic()))
        except Full as exc:
            raise HTTPException(
                status_code=503,
                detail="Die Fotoquellen sind gerade ausgelastet. Bitte versuche es erneut.",
                headers={"Retry-After": "2"},
            ) from exc
    pending = asyncio.wrap_future(future)
    try:
        return await asyncio.wait_for(asyncio.shield(pending), timeout=_SOURCE_TIMEOUT_SECONDS)
    except (asyncio.TimeoutError, TimeoutError, asyncio.CancelledError) as exc:
        # Python 3.10 uses a distinct asyncio timeout exception.
        # A cancelled await cannot interrupt an OS file operation. Running reads
        # retain their worker; queued requests are skipped when dequeued.
        future.cancel()
        pending.add_done_callback(lambda result: None if result.cancelled() else result.exception())
        if discard is not None:
            def discard_abandoned(result):
                if not result.cancelled() and result.exception() is None:
                    discard(result.result())
            future.add_done_callback(discard_abandoned)
        if isinstance(exc, asyncio.CancelledError):
            raise
        raise HTTPException(
            status_code=503,
            detail="Die Fotoquelle antwortet nicht. Bitte versuche es erneut.",
            headers={"Retry-After": "2"},
        ) from exc


def _original_photo_range(value: str, size: int) -> tuple[int, int] | None:
    # A single range covers progressive image reads and resumed downloads.
    # For multiple ranges, the HTTP server can send the complete resource.
    if "," in value:
        return None
    match = re.fullmatch(r"bytes\s*=\s*([0-9]*)\s*-\s*([0-9]*)", value.strip())
    if match is None or not any(match.groups()):
        raise HTTPException(status_code=400, detail="Der angeforderte Dateibereich ist ungültig.")
    first, last = match.groups()
    try:
        start = int(first) if first else max(0, size - int(last))
        stop = min(size, int(last) + 1) if first and last else size
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Der angeforderte Dateibereich ist ungültig.") from exc
    if start >= size:
        raise HTTPException(
            status_code=416,
            detail="Der angeforderte Dateibereich liegt außerhalb des Fotos.",
            headers={"Content-Range": f"bytes */{size}"},
        )
    if stop <= start:
        raise HTTPException(status_code=400, detail="Der angeforderte Dateibereich ist ungültig.")
    return start, stop


class _OriginalPhotoResponse(StreamingResponse):
    def __init__(self, path, source, info, request):
        self._source = source
        self._identity = file_identity(info)
        headers = dict(FileResponse(path, stat_result=info).headers)
        headers["cache-control"] = "private, no-store"
        headers["accept-ranges"] = "bytes"
        start, stop = 0, info.st_size
        status_code = 200
        if request is not None and (range_header := request.headers.get("range")):
            if_range = request.headers.get("if-range")
            if if_range is None or if_range in (headers["etag"], headers["last-modified"]):
                requested = _original_photo_range(range_header, info.st_size)
                if requested is not None:
                    start, stop = requested
                    status_code = 206
                    headers["content-range"] = f"bytes {start}-{stop - 1}/{info.st_size}"
                    headers["content-length"] = str(stop - start)
        super().__init__(
            self._chunks(start, stop), status_code=status_code, headers=headers,
        )

    def _chunks(self, start: int, stop: int):
        if start:
            self._source.seek(start)
        while start < stop:
            chunk = self._source.read(min(256 * 1024, stop - start))
            if not chunk or not self._unchanged():
                raise OSError("Die Originaldatei wurde während der Übertragung geändert.")
            start += len(chunk)
            yield chunk

    def _unchanged(self) -> bool:
        return file_identity(os.fstat(self._source.fileno())) == self._identity

    async def __call__(self, scope, receive, send):
        try:
            if await run_in_threadpool(self._unchanged):
                await super().__call__(scope, receive, send)
            else:
                await JSONResponse(
                    {"detail": "Die Originaldatei wurde während der Prüfung geändert."}, status_code=409,
                )(scope, receive, send)
        finally:
            self._source.close()


def _close_open_photo(available):
    if available is not None:
        available[1].close()


def _note_photo_source_failure(path: str, error: OSError) -> bool:
    if isinstance(error, RegisteredPhotoChanged):
        return False
    if isinstance(error, (FileNotFoundError, NotADirectoryError)):
        unavailable = photo_source_monitor.is_unavailable(path) or not os.path.isdir(
            filesystem_path(os.path.dirname(path) or ".")
        )
        photo_source_monitor.observe_failure(path, retry_on_reachable=unavailable)
        return unavailable
    if error.errno is not None or getattr(error, "winerror", None) is not None:
        photo_source_monitor.observe_failure(path, retry_on_reachable=True)
        return True
    return False


def _photo_source_unavailable() -> HTTPException:
    return HTTPException(
        503, "Der Speicherort des Fotos ist gerade nicht erreichbar. Binde den Datenträger ein und versuche es erneut.",
        headers={"Retry-After": "3"},
    )


def _open_photo_for_download(image_id: int):
    unavailable = False

    def note_failure(path: str, error: OSError) -> None:
        nonlocal unavailable
        unavailable = _note_photo_source_failure(path, error) or unavailable

    available = open_available_image_file(image_id, on_unavailable=note_failure)
    if available is None and unavailable:
        raise _photo_source_unavailable()
    return available


@app.get("/api/images/{image_id}/file")
async def get_image(image_id: int, request: Request = None):
    """Stream the same open file that was verified against the library."""
    generation = library.get_generation()
    try:
        available = await _run_source_work(partial(_open_photo_for_download, image_id), discard=_close_open_photo)
    except RegisteredPhotoChanged as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if available is None:
        library.get_generation(generation)
        raise HTTPException(status_code=404, detail="Das Originalfoto ist nicht erreichbar.")
    try:
        library.get_generation(generation)
        path, _, info = available
        photo_source_monitor.observe_verified_photo(generation, VerifiedSourcePhoto(path, file_identity(info)))
        return _OriginalPhotoResponse(*available, request)
    except BaseException:
        _close_open_photo(available)
        raise


def _thumbnail_response(thumbnail_path: str | Path, request: Request) -> Response:
    # The cached filename includes the source version and, for crops, the box.
    digest = hashlib.sha256(Path(thumbnail_path).name.encode("utf-8")).hexdigest()
    etag = f'"{digest}"'
    headers = {"Cache-Control": "private, no-cache", "ETag": etag}
    validators = request.headers.get("if-none-match", "").split(",")
    if any(value.strip().removeprefix("W/") in {etag, "*"} for value in validators):
        return Response(status_code=304, headers=headers)
    # Read the small JPEG before ASGI starts sending headers. Cache eviction
    # cannot remove bytes already loaded for this response.
    body = read_preview_bytes(Path(thumbnail_path), 2 * 1024 * 1024 + 1)
    if not body or len(body) > 2 * 1024 * 1024:
        raise HTTPException(status_code=422, detail="Das Vorschaubild konnte nicht gelesen werden.")
    return Response(body, media_type="image/jpeg", headers=headers)


def _cached_registered_preview(preview_id: int, content_hash: str, bbox):
    if bbox is not None:
        return get_cached_face_thumbnail(preview_id, content_hash, bbox)
    return get_cached_image_thumbnail(preview_id, content_hash)


def _preview_source(preview_id: int, face: bool):
    row = get_face_preview_source(preview_id) if face else get_image_preview_source(preview_id)
    if row is None:
        return None
    bbox = (
        tuple(int(_safe_float(row[key])) for key in ("bbox_x", "bbox_y", "bbox_w", "bbox_h"))
        if face else None
    )
    return int(row["image_id"]), row["content_hash"], bbox, _stored_image_geometry(row) is None


def _registered_preview(preview_id: int, face: bool):
    source = _preview_source(preview_id, face)
    if source is None:
        raise HTTPException(status_code=404, detail="Das Bild wurde nicht gefunden.")
    image_id, content_hash, bbox, needs_geometry = source
    cached = _cached_registered_preview(preview_id, content_hash, bbox) if content_hash else None
    return image_id, content_hash, bbox, cached, needs_geometry


def _try_save_image_geometry(key: tuple[int, str], geometry: tuple[int, int, int]) -> bool:
    try:
        save_missing_image_geometry(*key, geometry)
    except sqlite3.Error as exc:
        message = str(exc).lower()
        if isinstance(exc, sqlite3.OperationalError) and ("locked" in message or "busy" in message):
            return False
        logger.warning("Could not store photo dimensions for image %s", key[0], exc_info=True)
    return True


def _schedule_image_geometry_retry() -> None:
    global _image_geometry_timer
    if _image_geometry_timer is None:
        _image_geometry_timer = threading.Timer(_IMAGE_GEOMETRY_RETRY_SECONDS, _retry_image_geometry)
        _image_geometry_timer.daemon = True
        _image_geometry_timer.start()


def _retry_image_geometry() -> None:
    global _image_geometry_timer
    with library.state_lock:
        _image_geometry_timer = None
        if library.restoring or library.recovery_required:
            return
        for key in list(_pending_image_geometry)[:_IMAGE_GEOMETRY_RETRY_BATCH]:
            if not _try_save_image_geometry(key, _pending_image_geometry[key]):
                break
            del _pending_image_geometry[key]
        if _pending_image_geometry:
            _schedule_image_geometry_retry()


def _remember_image_geometry(
    image_id: int, content_hash: str, geometry: tuple[int, int, int], generation: int,
) -> None:
    key = (image_id, content_hash)
    with library.state_lock:
        if library.restoring or library.recovery_required or generation != library.generation:
            return
        if not _pending_image_geometry and _try_save_image_geometry(key, geometry):
            return
        _pending_image_geometry[key] = geometry
        if len(_pending_image_geometry) > _MAX_PENDING_IMAGE_GEOMETRY:
            _pending_image_geometry.popitem(last=False)
        _schedule_image_geometry_retry()


def _load_registered_preview(image_id: int, content_hash: str, generation: int):
    library.get_generation(generation)
    locations = list_image_locations([image_id], include_source_hash=True).get(image_id, ())
    failed = unavailable = False
    for location in locations:
        library.get_generation(generation)
        source = location["path"]
        try:
            return decode_verified_preview(source, location.get("source_hash", content_hash))
        except OSError as error:
            unavailable = _note_photo_source_failure(source, error) or unavailable
            failed = failed or not isinstance(error, FileNotFoundError)
        except (ValueError, Image.DecompressionBombError):
            failed = True

    if unavailable:
        raise _photo_source_unavailable()
    if failed:
        raise HTTPException(status_code=422, detail="Das Vorschaubild konnte nicht erstellt werden.")
    raise HTTPException(status_code=404, detail="Das Bild wurde nicht gefunden.")


def _render_legacy_preview(request: PreviewRequest, image_id: int, generation: int) -> Path:
    library.get_generation(generation)
    failed = unavailable = False
    for location in list_image_locations([image_id]).get(image_id, ()):
        library.get_generation(generation)
        try:
            if request.box is not None:
                return ensure_face_thumbnail(request.preview_id, location["path"], request.box)
            return Path(ensure_image_thumbnail(request.preview_id, location["path"]))
        except OSError as error:
            unavailable = _note_photo_source_failure(location["path"], error) or unavailable
            failed = failed or not isinstance(error, FileNotFoundError)
        except (ValueError, Image.DecompressionBombError):
            failed = True
    if unavailable:
        raise _photo_source_unavailable()
    if failed:
        raise HTTPException(status_code=422, detail="Das Vorschaubild konnte nicht erstellt werden.")
    raise HTTPException(status_code=404, detail="Das Bild wurde nicht gefunden.")


def _check_preview_publication(
    batch: PreviewBatch, request: PreviewRequest, image_id: int, content_hash: str, generation: int,
) -> None:
    batch.check_active()
    library.get_generation(generation)
    current = _preview_source(request.preview_id, request.box is not None)
    if current is None or current[:3] != (image_id, content_hash, request.box):
        raise HTTPException(status_code=409, detail="Das Bild wurde geändert. Bitte lade es erneut.")
    library.get_generation(generation)
    batch.check_active()


def _render_registered_previews(batch: PreviewBatch, image_id: int, content_hash: str, generation: int) -> None:
    image = upright = None
    geometry = None
    saved_geometry = False
    source_error = None
    try:
        while (request := batch.take()) is not None:
            validated = False

            def guard() -> None:
                nonlocal validated
                _check_preview_publication(batch, request, image_id, content_hash, generation)
                validated = True

            try:
                library.get_generation(generation)
                path = _cached_registered_preview(request.preview_id, content_hash, request.box)
                if path is not None:
                    guard()
                    batch.finish(request, path)
                    continue
                if source_error is not None:
                    raise source_error
                if image is None:
                    try:
                        image, geometry = _load_registered_preview(image_id, content_hash, generation)
                    except HTTPException as error:
                        source_error = error
                        raise
                assert geometry is not None
                library.get_generation(generation)
                batch.check_active()
                if request.box is None:
                    path = write_image_thumbnail(
                        request.preview_id, content_hash, image, geometry[0], before_publish=guard,
                    )
                else:
                    if upright is None:
                        upright = orient_image(image, geometry[0])
                    path = write_oriented_face_thumbnail(
                        request.preview_id, content_hash, request.box, upright, geometry[0], before_publish=guard,
                    )
                # A writer can return an already-rendered entry without publishing.
                if not validated:
                    guard()
                if request.needs_geometry and not saved_geometry:
                    _remember_image_geometry(image_id, content_hash, geometry, generation)
                    saved_geometry = True
                batch.finish(request, path)
            except (OSError, ValueError) as error:
                failure = HTTPException(status_code=422, detail="Das Vorschaubild konnte nicht erstellt werden.")
                failure.__cause__ = error
                batch.finish(request, failure)
            except Exception as error:
                batch.finish(request, error)
    finally:
        if upright is not None and upright is not image:
            upright.close()
        if image is not None:
            image.close()


async def _serve_thumbnail(preview_id: int, request: Request, *, face: bool = False) -> Response:
    generation = library.get_generation()
    image_id, content_hash, bbox, thumbnail, needs_geometry = await run_in_threadpool(
        _registered_preview, preview_id, face,
    )
    library.get_generation(generation)
    if thumbnail is not None:
        try:
            response = await run_in_threadpool(_thumbnail_response, thumbnail, request)
        except OSError:
            # It may have been evicted between the cached lookup and read.
            pass
        else:
            library.get_generation(generation)
            return response
    derivative = PreviewRequest(preview_id, bbox, needs_geometry)
    if content_hash:
        async def render(batch: PreviewBatch) -> None:
            await _run_source_work(partial(_render_registered_previews, batch, image_id, content_hash, generation))

        try:
            thumbnail = await _preview_requests.request(generation, image_id, content_hash, derivative, render)
        except PreviewQueueFull as error:
            raise HTTPException(
                status_code=503, detail="Die Fotoquellen sind gerade ausgelastet. Bitte versuche es erneut.",
                headers={"Retry-After": "2"},
            ) from error
    else:
        thumbnail = await _run_source_work(partial(_render_legacy_preview, derivative, image_id, generation))
    library.get_generation(generation)
    try:
        response = await run_in_threadpool(_thumbnail_response, thumbnail, request)
    except OSError as exc:
        raise HTTPException(
            status_code=503,
            detail="Das Vorschaubild ist nicht verfügbar. Bitte versuche es erneut.",
            headers={"Retry-After": "2"},
        ) from exc
    else:
        library.get_generation(generation)
        return response


@app.get("/api/images/{image_id}/thumbnail")
async def get_image_thumbnail(image_id: int, request: Request):
    """Serve a cached, upright, size-limited image thumbnail."""
    return await _serve_thumbnail(image_id, request)


@app.delete("/api/images/{image_id}")
@safe_cluster_mutation
def remove_image(image_id: int):
    """Delete an image and its dependent records.

    Args:
        image_id: Canonical image identifier.

    Returns:
        Deletion status.

    Raises:
        HTTPException: If the image does not exist.
    """
    try:
        deleted = delete_image(image_id)
    except PendingImageRenameError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Das Bild wurde nicht gefunden.")
    reset_import_resources()
    mark_cluster_assignments_dirty("delete_image")
    notify_clusters_changed("delete_image")
    return {"status": "deleted"}


@app.post("/api/images/{image_id}/open-location")
def open_image_location(image_id: int, data: dict = Body(default=None)):
    """Reveal an image in the system file manager.

    Args:
        image_id: Canonical image identifier.
        data: Optional body containing a preferred image path.

    Returns:
        Open status.

    Raises:
        HTTPException: If the image is missing or the file manager fails.
    """
    preferred_path = data.get("image_path") if data else None
    if preferred_path:
        preferred_path = normalize_import_folder_path(preferred_path)
    try:
        path = get_available_image_path(
            image_id,
            preferred_path,
            require_preferred=bool(preferred_path),
        )
    except RegisteredPhotoChanged as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not path:
        raise HTTPException(
            status_code=404,
            detail="Der ausgewählte Dateispeicherort ist nicht mehr verfügbar.",
        )
    try:
        open_file_location(path)
    except (OSError, subprocess.SubprocessError) as exc:
        logger.exception("Could not open image location for %s", path)
        raise HTTPException(
            status_code=500,
            detail="Der Explorer oder Dateimanager konnte nicht geöffnet werden.",
        ) from exc
    return {"status": "opened"}


@app.get("/api/folders")
def get_folders(request: Request):
    """Return the imported folder hierarchy.

    Returns:
        Folder tree and aggregate counts.
    """
    display_platform = get_display_platform(request)
    tree = build_folder_tree()
    tree["roots"] = [
        serialize_folder_tree(root, display_platform) for root in tree["roots"]
    ]
    return tree


@app.get("/api/maintenance/image-paths")
def api_get_image_path_cleanup():
    """Return the current or most recent image path validation state."""
    return image_path_cleanup.snapshot()


@app.post("/api/maintenance/image-paths")
def api_start_image_path_cleanup(remove_missing: bool = False):
    """Queue a low-priority validation of every stored image location."""
    if remove_missing:
        raise HTTPException(status_code=409, detail="Prüfe zuerst die Auswirkungen der Bereinigung.")
    with library.write_lock:
        library.get_generation()
        return image_path_cleanup.start("manual_check")


@app.post("/api/maintenance/image-paths/review")
def api_review_image_path_cleanup():
    with library.write_lock:
        return image_path_cleanup.start("manual_review", generation=library.get_generation())


class _CleanupConfirmation(BaseModel):
    token: str = Field(min_length=1, max_length=64)


@app.post("/api/maintenance/image-paths/removal")
def api_confirm_image_path_cleanup(confirmation: _CleanupConfirmation):
    with library.write_lock:
        try:
            return image_path_cleanup.start("manual", generation=library.get_generation(), review_token=confirmation.token)
        except CleanupReviewChanged as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc


def _stored_image_geometry(row) -> tuple[int, int, int] | None:
    if {"exif_orientation", "raw_width", "raw_height"}.issubset(row.keys()):
        geometry = row["exif_orientation"], row["raw_width"], row["raw_height"]
        if all(type(value) is int for value in geometry) and geometry[0] in range(1, 9) and min(geometry[1:]) > 0:
            return geometry
    return None


def _group_image_rows(
    rows, display_platform: str, *, geometry_override: tuple[int, int, int] | None = None,
) -> list[dict]:
    """Turn image/face rows into the payload the picture views expect.

    Shared by the paged library listing and the single-image lookup so both
    always describe an image the same way.
    """
    images = {}
    geometry_by_id = {}

    for r in rows:
        image_id = r["image_id"]
        path = r["image_path"]

        if image_id not in images:
            geometry = geometry_override or _stored_image_geometry(r) or (1, 0, 0)
            geometry_by_id[image_id] = geometry
            orientation, width, height = geometry
            if orientation in {5, 6, 7, 8}:
                width, height = height, width
            images[image_id] = {
                "image_width": width or None,
                "image_height": height or None,
                "id": image_id,
                "image_path": (
                    to_display_path(path) if display_platform == "windows" else path
                ),
                "directory": (
                    to_display_path(r["directory"])
                    if display_platform == "windows"
                    else r["directory"]
                ),
                "filename": r["filename"],
                "created_at": r["created_at"],
                "content_hash": r["content_hash"],
                "location_count": r["location_count"],
                "is_favorite": bool("is_favorite" in r.keys() and r["is_favorite"]),
                "faces": [],
            }

        # A photo without visible faces still belongs to the library.
        if r["face_id"] is None:
            continue
        raw_bbox = (r["bbox_x"], r["bbox_y"], r["bbox_w"], r["bbox_h"])
        if None in raw_bbox:
            continue

        bbox_x, bbox_y, bbox_w, bbox_h = correct_bbox_for_orientation(
            geometry_by_id[image_id],
            *(_safe_float(value) for value in raw_bbox),
        )

        review_status = (
            r["review_status"] if "review_status" in r.keys() else "active"
        )
        face = {
            "id": r["face_id"],
            "bbox_x": bbox_x,
            "bbox_y": bbox_y,
            "bbox_w": bbox_w,
            "bbox_h": bbox_h,
            "cluster_id": r["cluster_id"],
            "person_name": r["person_name"],
            "review_status": review_status,
        }
        if "is_manual" in r.keys() and r["is_manual"]:
            face["is_manual"] = True
        images[image_id]["faces"].append(face)

    locations_by_image = list_image_locations(list(images.keys()))
    for image_id, image in images.items():
        locations = locations_by_image.get(image_id, [])
        image["locations"] = serialize_image_locations(locations, display_platform)
        image["location_count"] = len(locations)
    return list(images.values())


def _image_detail_rows(image_id: int, *, include_archived: bool = False):
    rows = get_image_detail_rows(image_id, include_archived=include_archived)
    if not rows:
        raise HTTPException(status_code=404, detail="Das Bild wurde nicht gefunden.")
    return rows


def api_image_detail(request: Request, image_id: int):
    """Return one image with its active faces without consulting the original."""
    generation = library.get_generation()
    image = _group_image_rows(_image_detail_rows(image_id), get_display_platform(request))[0]
    library.get_generation(generation)
    return image


def _resolve_image_geometry(image_id: int, content_hash: str | None, generation: int):
    library.get_generation(generation)
    for location in list_image_locations([image_id], include_source_hash=True).get(image_id, ()):
        library.get_generation(generation)
        path = location["path"]
        try:
            if not content_hash:
                # With no hash, use the same source and version checks as the
                # thumbnail. Keep the result ephemeral for this response.
                return read_legacy_preview_geometry(image_id, path), path
            geometry = read_verified_preview_geometry(path, location.get("source_hash", content_hash))
        except (OSError, ValueError, Image.DecompressionBombError):
            continue
        _remember_image_geometry(image_id, content_hash, geometry, generation)
        return geometry, path
    return None, None


@app.get("/api/images/{image_id}/detail")
async def get_image_detail(request: Request, image_id: int, resolve_geometry: bool = False):
    if not resolve_geometry:
        return await run_in_threadpool(api_image_detail, request, image_id)

    generation = library.get_generation()
    load_rows = partial(_image_detail_rows, image_id, include_archived=True)
    rows = await run_in_threadpool(load_rows)
    geometry = _stored_image_geometry(rows[0])
    content_hash = rows[0]["content_hash"]
    if geometry is None:
        with library.state_lock:
            geometry = _pending_image_geometry.get((image_id, content_hash))
    if geometry is None and any(row["face_id"] is not None for row in rows):
        geometry, path = await _run_source_work(
            partial(_resolve_image_geometry, image_id, content_hash, generation),
        )
        rows = await run_in_threadpool(load_rows)
        if rows[0]["content_hash"] != content_hash:
            raise HTTPException(status_code=409, detail="Das Bild wurde geändert. Bitte lade es erneut.")
        if geometry and not content_hash:
            locations = await run_in_threadpool(list_image_locations, [image_id])
            if not any(location["path"] == path for location in locations.get(image_id, ())):
                geometry = None

    images = await run_in_threadpool(
        partial(_group_image_rows, rows, get_display_platform(request), geometry_override=geometry),
    )
    library.get_generation(generation)
    return images[0]


def _registered_face_preview(image_id: int, source) -> FacePreview | None:
    content_hash = source["content_hash"]
    if not content_hash:
        return None
    geometry = _stored_image_geometry(source)
    if geometry is None:
        with library.state_lock:
            geometry = _pending_image_geometry.get((image_id, content_hash))
    if geometry is None:
        return None
    cached = get_cached_image_thumbnail(image_id, content_hash)
    if cached is None:
        return None
    try:
        body = read_preview_bytes(cached, 2 * 1024 * 1024 + 1)
        if not body or len(body) > 2 * 1024 * 1024:
            return None
        with Image.open(BytesIO(body), formats=("JPEG",)) as thumbnail:
            width, height = thumbnail.size
    except (OSError, Image.DecompressionBombError):
        return None
    orientation, raw_width, raw_height = geometry
    expected_width, expected_height = (raw_height, raw_width) if orientation >= 5 else (raw_width, raw_height)
    if abs(width * expected_height - height * expected_width) > max(expected_width, expected_height):
        return None
    return FacePreview(body, geometry, content_hash)


async def _face_preview_paths(image_id: int, *, include_source_hash: bool = False):
    locations = await run_in_threadpool(list_image_locations, [image_id], include_source_hash=include_source_hash)
    return [
        (location["path"], location["source_hash"]) if "source_hash" in location else location["path"]
        for location in locations.get(image_id, ())
    ]


@app.get("/api/images/{image_id}/manual-face-preview")
async def api_manual_face_preview(image_id: int):
    generation = library.get_generation()
    source = await run_in_threadpool(get_image_preview_source, image_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Das Bild wurde nicht gefunden.")
    content_hash = source["content_hash"]
    paths = await _face_preview_paths(image_id, include_source_hash=True)

    try:
        preview = await _run_source_work(partial(render_face_preview, paths, content_hash))
    except HTTPException as error:
        if error.status_code != 503:
            raise
        preview = await run_in_threadpool(_registered_face_preview, image_id, source)
        if preview is None:
            raise
        original = False
    else:
        original = preview is not None
        if preview is None:
            preview = await run_in_threadpool(_registered_face_preview, image_id, source)
    if preview is None:
        raise HTTPException(status_code=422, detail="Für dieses Foto ist keine passende Vorschau verfügbar. Prüfe das verknüpfte Original.")

    current = await run_in_threadpool(get_image_preview_source, image_id)
    library.get_generation(generation)
    if current is None or current["content_hash"] != content_hash:
        raise HTTPException(status_code=409, detail="Das Bild wurde geändert. Bitte lade es erneut.")
    registered_geometry = _stored_image_geometry(current)
    if registered_geometry is not None and registered_geometry != preview.geometry:
        raise HTTPException(status_code=409, detail="Die Bildausrichtung stimmt nicht mit dem registrierten Foto überein.")
    return Response(preview.body, media_type="image/jpeg", headers={
        "Cache-Control": "private, no-store",
        PREVIEW_PROOF_HEADER: issue_preview_proof(image_id, generation, content_hash, preview),
        PREVIEW_ORIGINAL_HEADER: "yes" if original else "no",
    })


def _require_face_preview_proof(token, image_id: int, generation: int, content_hash: str | None):
    proof = read_preview_proof(token, image_id, generation, content_hash)
    if proof is None:
        raise HTTPException(status_code=409, detail="Die Vorschau ist nicht mehr gültig. Öffne die Markierung erneut.")
    return proof


def _raw_manual_face_box(geometry, normalized_box):
    orientation, width, height = geometry
    upright_width, upright_height = (height, width) if orientation in {5, 6, 7, 8} else (width, height)
    x, y, w, h = normalized_box
    left, top = round(x * upright_width), round(y * upright_height)
    right = round(min(1, x + w) * upright_width)
    bottom = round(min(1, y + h) * upright_height)
    if right <= left or bottom <= top:
        raise HTTPException(status_code=422, detail="Die Gesichtsmarkierung ist zu klein.")
    inverse_orientation = {6: 8, 8: 6}.get(orientation, orientation)
    return correct_bbox_for_orientation(
        (inverse_orientation, upright_width, upright_height), left, top, right - left, bottom - top,
    )


@safe_cluster_mutation
def _commit_manual_face(image_id, content_hash, geometry, box, person_name, generation, source_path):
    library.get_generation(generation)
    try:
        face_id, cluster_id = create_manual_face(
            image_id, content_hash, geometry, box, person_name, source_path=source_path,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ManualFaceConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except sqlite3.OperationalError as exc:
        if "locked" not in str(exc).lower() and "busy" not in str(exc).lower():
            raise
        raise HTTPException(
            status_code=503, detail="Die Bibliothek wird gerade aktualisiert. Bitte versuche es erneut.",
            headers={"Retry-After": "2"},
        ) from exc
    notify_clusters_changed("manual_face_created")
    return {"face_id": face_id, "cluster_id": cluster_id}


@app.post("/api/images/{image_id}/manual-faces", status_code=201)
async def api_create_manual_face(image_id: int, data: dict = Body(...)):
    normalized_box = tuple(data.get(key) for key in ("x", "y", "width", "height"))
    if not all(type(value) in (int, float) and 0 <= value <= 1 for value in normalized_box):
        raise HTTPException(status_code=422, detail="Die Gesichtsmarkierung muss innerhalb des Bildes liegen.")
    x, y, w, h = normalized_box
    if w <= 0 or h <= 0 or x + w > 1 + 1e-9 or y + h > 1 + 1e-9:
        raise HTTPException(status_code=422, detail="Die Gesichtsmarkierung muss innerhalb des Bildes liegen und eine Fläche haben.")
    person_name = data.get("person_name")
    person_name = person_name.strip() if isinstance(person_name, str) else ""
    if not person_name or len(person_name) > 255 or any(
        character == "\x00" or "\ud800" <= character <= "\udfff" for character in person_name
    ):
        raise HTTPException(status_code=422, detail="Gib einen gültigen Personennamen mit höchstens 255 Zeichen ein.")

    generation = library.get_generation()
    source = await run_in_threadpool(get_image_preview_source, image_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Das Bild wurde nicht gefunden.")
    content_hash = source["content_hash"]
    if "expected_content_hash" in data and content_hash != data["expected_content_hash"]:
        raise HTTPException(status_code=409, detail="Das Bild wurde geändert. Bitte lade es erneut.")

    geometry, source_hash = _require_face_preview_proof(data.get("preview_token"), image_id, generation, content_hash)
    source_path = None
    if not content_hash:
        paths = await _face_preview_paths(image_id)
        source_path = await _run_source_work(
            partial(find_preview_source, paths, source_hash),
        )
        if source_path is None:
            raise HTTPException(status_code=409, detail="Das Originalfoto ist nicht mehr verfügbar oder wurde geändert. Öffne die Markierung erneut.")
    box = _raw_manual_face_box(geometry, normalized_box)
    return await run_in_threadpool(
        _commit_manual_face, image_id, content_hash, geometry, box, person_name, generation, source_path,
    )


@app.get("/api/images/{image_id}/face-box-suggestions")
async def api_face_box_suggestions(
    image_id: int, preview_token: Annotated[str | None, Header(alias=PREVIEW_PROOF_HEADER)] = None,
):
    generation = library.get_generation()
    source = await run_in_threadpool(get_image_preview_source, image_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Das Bild wurde nicht gefunden.")
    paths = await _face_preview_paths(image_id, include_source_hash=True)
    content_hash = source["content_hash"]
    source_hash = content_hash
    if preview_token is not None:
        _, source_hash = _require_face_preview_proof(preview_token, image_id, generation, content_hash)
    boxes = await run_in_threadpool(get_recorded_face_boxes, image_id)
    try:
        items = await _run_source_work(
            partial(suggest_face_boxes, paths, source_hash, boxes, _import_processor.resources.get_model),
        )
    except FaceBoxSuggestionBusy as exc:
        raise HTTPException(status_code=503, detail=str(exc), headers={"Retry-After": "2"}) from exc
    except FaceBoxSuggestionUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except FaceBoxSuggestionPhotoUnavailable as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    current_source = await run_in_threadpool(get_image_preview_source, image_id)
    current_boxes = await run_in_threadpool(get_recorded_face_boxes, image_id)
    if not content_hash:
        current_paths = await _face_preview_paths(image_id)
    else:
        current_paths = paths
    library.get_generation(generation)
    if current_source is None or current_source["content_hash"] != content_hash or boxes != current_boxes or paths != current_paths:
        raise HTTPException(status_code=409, detail="Das Bild oder seine Markierungen wurden geändert. Bitte lade es erneut.")
    return {"items": items}


@app.get("/api/faces/{face_id}/image")
def api_face_image(request: Request, face_id: int, proposal_token: str | None = None):
    """Resolve a face used in a proposal to its original photo context."""
    with library.write_lock:
        if proposal_token is not None and not is_person_suggestion_epoch_current(proposal_token):
            raise HTTPException(status_code=409, detail="Die Bibliothek hat sich geändert. Lade den Vorschlag neu.")
        conn = get_conn()
        try:
            row = conn.execute("SELECT image_id FROM face WHERE id = ?", (face_id,)).fetchone()
        finally:
            conn.close()
        if row is None:
            raise HTTPException(status_code=404, detail="Das Gesicht wurde nicht gefunden.")
        image = api_image_detail(request, int(row["image_id"]))
        if not any(face["id"] == face_id for face in image["faces"]):
            raise HTTPException(status_code=404, detail="Das Gesicht wurde nicht gefunden.")
        return image


app.include_router(albums_router)
app.include_router(favorites_router)
app.include_router(map_router)
app.include_router(create_import_sources_router(import_sources, get_display_platform))


@app.get("/api/images")
def get_images(
    request: Request,
    folders: List[str] = Query(default=[]),
    persons: List[str] = Query(default=[]),
    sort_by: str = Query(default="date"),
    sort_direction: str = Query(default="desc"),
    limit: int = Query(default=40, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    face_statuses: List[str] = Query(default=[]),
    all_photos: bool = False,
    west: Annotated[float | None, Query(ge=-180, le=180)] = None,
    east: Annotated[float | None, Query(ge=-180, le=180)] = None,
    south: Annotated[float | None, Query(ge=-90, le=90)] = None,
    north: Annotated[float | None, Query(ge=-90, le=90)] = None,
    from_date: date | None = None,
    to_date: date | None = None,
    album_id: str | None = None,
    favorites_only: bool = False,
    import_job_id: str | None = None,
    search: Annotated[str | None, Query(max_length=1024)] = None,
):
    """List images and oriented face boxes.

    Args:
        folders: Optional folder roots used to filter images.
        persons: Optional person names used to require matching faces.
        sort_by: Primary gallery sort key.
        sort_direction: Primary gallery sort direction.
        limit: Maximum number of images returned in one page.
        offset: Starting image offset for pagination.
        search: Optional literal substring of a stored filename or path.
        favorites_only: Restrict the page to photos marked as favorites.

    Returns:
        Paginated image dictionaries containing nested face data.
    """
    bounds = optional_map_bounds(west, east, south, north)
    selection = None
    if bounds or from_date or to_date or album_id is not None or favorites_only:
        selection = validated_photo_selection(GeoPhotoSelection(
            bounds, from_date, to_date, album_id=album_id, favorites_only=favorites_only,
        ))
    return _get_images_page(request, folders, persons, sort_by, sort_direction, limit, offset,
                            face_statuses, all_photos, selection, import_job_id, search)


@app.post("/api/images/search")
def search_selected_images(
    request: Request,
    selection: Annotated[_GeoSelectionBody, Body(embed=True)],
    folders: List[str] = Query(default=[]),
    persons: List[str] = Query(default=[]),
    sort_by: str = Query(default="date"),
    sort_direction: str = Query(default="desc"),
    limit: Annotated[int, Query(ge=1, le=200)] = 40,
    offset: Annotated[int, Query(ge=0)] = 0,
    face_statuses: List[str] = Query(default=[]),
    all_photos: bool = False,
    import_job_id: str | None = None,
    search: Annotated[str | None, Query(max_length=1024)] = None,
):
    """Apply regular library filters to an explicit photo selection."""
    return _get_images_page(request, folders, persons, sort_by, sort_direction, limit, offset,
                            face_statuses, all_photos, selection.to_selection(), import_job_id, search)


def _get_images_page(request, folders, persons, sort_by, sort_direction, limit, offset,
                     face_statuses, all_photos, selection, import_job_id=None, search=None):
    generation = library.get_generation()
    display_platform = get_display_platform(request)
    normalized_folders = [normalize_import_folder_path(folder) for folder in folders]
    import_filter = {"import_job_id": import_job_id} if import_job_id is not None else {}
    rows, total = list_images_page(
        folders=normalized_folders,
        persons=persons,
        face_statuses=normalize_face_status_filters(face_statuses),
        sort_by=sort_by,
        sort_direction=sort_direction,
        limit=limit,
        offset=offset,
        all_photos=all_photos,
        **import_filter,
        **({"selection": selection} if selection is not None else {}),
        **({"search": search} if search is not None else {}),
    )
    items = _group_image_rows(rows, display_platform)
    available_persons = list_available_image_persons(normalized_folders, **import_filter)
    library.get_generation(generation)
    return {
        "items": items,
        "total": total,
        "offset": offset,
        "limit": limit,
        "has_more": offset + len(items) < total,
        "available_persons": available_persons,
    }


@app.get("/api/image-renames")
def api_get_image_rename_candidates(
    request: Request,
    folders: List[str] = Query(default=[]),
    persons: List[str] = Query(default=[]),
    sort_by: str = Query(default="date"),
    sort_direction: str = Query(default="desc"),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    include_total: bool = Query(default=True),
):
    """List image paths whose filenames should be updated with person names."""
    display_platform = get_display_platform(request)
    normalized_folders = [normalize_import_folder_path(folder) for folder in folders]
    candidates, total = list_filename_rename_candidates(
        folders=normalized_folders,
        persons=persons,
        sort_by=sort_by,
        sort_direction=sort_direction,
        limit=limit,
        offset=offset,
    )
    if include_total:
        total = count_filename_rename_candidates(
            folders=normalized_folders,
            persons=persons,
            sort_by=sort_by,
            sort_direction=sort_direction,
        )
    else:
        total = None

    items = []
    for candidate in candidates:
        display_directory = (
            to_display_path(candidate["directory"])
            if display_platform == "windows"
            else candidate["directory"]
        )
        display_path = (
            to_display_path(candidate["path"])
            if display_platform == "windows"
            else candidate["path"]
        )
        items.append(
            {
                **candidate,
                "directory": display_directory,
                "path": display_path,
                "proposed_path": os.path.join(
                    display_directory, candidate["proposed_filename"]
                ),
            }
        )

    return {
        "items": items,
        "total": total,
        "offset": offset,
        "limit": limit,
        "has_more": len(items) == limit if total is None else offset + len(items) < total,
        "available_persons": list_available_image_persons(normalized_folders),
    }


@app.get("/api/image-renames/count")
def api_count_image_rename_candidates(
    folders: List[str] = Query(default=[]),
    persons: List[str] = Query(default=[]),
    sort_by: str = Query(default="date"),
    sort_direction: str = Query(default="desc"),
):
    """Count image paths whose filenames should be updated with person names."""
    normalized_folders = [normalize_import_folder_path(folder) for folder in folders]
    total = count_filename_rename_candidates(
        folders=normalized_folders,
        persons=persons,
        sort_by=sort_by,
        sort_direction=sort_direction,
    )
    return {"total": total}


def _image_rename_selection(data):
    def filter_values(key):
        values = data.get(key, [])
        if not isinstance(values, list):
            raise HTTPException(status_code=422, detail="Die Dateiauswahl ist ungültig.")
        return (value for value in values if isinstance(value, str) and value.strip())

    return {
        "folders": [normalize_import_folder_path(path) for path in filter_values("folders")],
        "persons": [person.strip() for person in filter_values("persons")],
        "selected_paths": [normalize_import_folder_path(path) for path in filter_values("selected_paths")],
        "excluded_paths": [normalize_import_folder_path(path) for path in filter_values("excluded_paths")],
        "rename_all": bool(data.get("rename_all")),
        "sort_by": data.get("sort_by", "date"),
        "sort_direction": data.get("sort_direction", "desc"),
    }


@app.post("/api/image-renames/preview")
def api_preview_image_rename_candidates(request: Request, data: dict = Body(...)):
    generation = library.get_generation()
    library_id = get_person_suggestion_epoch()
    preview = preview_image_location_renames(**_image_rename_selection(data))
    library.get_generation(generation)
    if get_display_platform(request) == "windows":
        for item in preview["items"]:
            item["path"] = to_display_path(item["path"])
            if item["target_path"]:
                item["target_path"] = to_display_path(item["target_path"])
    return {**preview, "library_id": library_id}


def _display_rename_recovery(request: Request, result: dict) -> dict:
    if get_display_platform(request) == "windows":
        for group in ("pending", "quarantined"):
            if group in result:
                result[group] = [
                    {key: to_display_path(value) for key, value in item.items()}
                    for item in result[group]
                ]
    return result


@app.get("/api/image-renames/recovery")
def api_list_interrupted_image_renames(request: Request):
    generation = library.get_generation()
    report = list_interrupted_image_renames()
    library.get_generation(generation)
    return _display_rename_recovery(request, report)


@app.post("/api/image-renames/recovery")
@safe_cluster_mutation
def api_recover_interrupted_image_renames(request: Request):
    library.get_generation()
    try:
        report = recover_interrupted_image_renames()
    except OSError as exc:
        raise HTTPException(status_code=409, detail="Umbenennungen werden bereits geprüft. Versuche es erneut.") from exc
    if report["resolved_count"]:
        notify_clusters_changed("image_rename_recovery")
    return _display_rename_recovery(request, report)


@app.post("/api/image-renames/apply")
@safe_cluster_mutation
def api_apply_image_rename_candidates(data: dict = Body(...)):
    """Rename selected image paths and update the database."""
    library.get_generation()
    if "expected_library_id" in data and data["expected_library_id"] != get_person_suggestion_epoch():
        raise HTTPException(status_code=409, detail="Die Bibliothek wurde gewechselt. Prüfe die Dateinamenvorschläge erneut.")
    selection = _image_rename_selection(data)
    targets = data.get("confirmed_targets")
    if targets is not None:
        if not isinstance(targets, dict) or not all(
            isinstance(path, str) and path.strip() and isinstance(confirmation, dict)
            and isinstance(confirmation.get("target_path"), str) and confirmation["target_path"].strip()
            and isinstance(confirmation.get("source_token"), str)
            and re.fullmatch(r"[a-f0-9]{64}", confirmation["source_token"])
            for path, confirmation in targets.items()
        ):
            raise HTTPException(status_code=422, detail="Die bestätigten Dateinamen sind ungültig.")
        selection["confirmed_targets"] = {
            normalize_import_folder_path(path): normalize_import_folder_path(confirmation["target_path"])
            for path, confirmation in targets.items()
        }
        selection["confirmed_source_tokens"] = {
            normalize_import_folder_path(path): confirmation["source_token"]
            for path, confirmation in targets.items()
        }
    result = rename_image_locations_to_match_people(**selection)
    notify_clusters_changed("image_rename")
    return result


# -----------------------------
# FACE CROP
# -----------------------------


@app.get("/api/faces/{face_id}/crop")
async def api_face_crop(face_id: int, request: Request):
    """Return a JPEG crop for one detected face.

    Args:
        face_id: Face identifier to crop.

    Returns:
        JPEG response containing the oriented face region.

    Raises:
        HTTPException: If the face image cannot be found.
    """
    return await _serve_thumbnail(face_id, request, face=True)


frontend_dist_dir = get_frontend_dist_dir()
if frontend_dist_dir.is_dir():
    app.mount("/", StaticFiles(directory=frontend_dist_dir, html=True), name="frontend")
