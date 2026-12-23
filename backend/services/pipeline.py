"""Reusable face import pipeline components."""

from __future__ import annotations

import hashlib
import logging
import os
import sqlite3
import stat
import threading
import time
from collections import Counter, deque
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import AbstractContextManager, closing, contextmanager, nullcontext
from dataclasses import dataclass, replace
from itertools import islice
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Iterable, Iterator, Literal, Optional, Set, Tuple, TypedDict

import numpy as np
from PIL import Image, ImageFile

from ..db.schema import HASH_CHUNK_SIZE, calculate_file_hash, get_conn, get_file_created_at
from ..error_logging import configure_error_logging
from ..models.face_model import FaceModel, get_compute_mode
from .face_model_setup import FaceModelUnavailable, ModelWeightsInvalid
from .face_geometry import detect_upright_faces, face_boxes_overlap
from .face_image_quality import face_comparison_quality
from .face_thumbnails import delete_face_thumbnail, write_face_thumbnails
from .folder_exclusions import FolderExclusions, without_excluded_expectations
from .image_thumbnails import write_image_thumbnail
from .photo_formats import SUPPORTED_PHOTO_SUFFIXES
from .photo_work import PhotoWork
from .location_aliases import rebase_paths
from .search_keys import location_search_keys
from .comparable_embeddings import comparable_embedding_condition
from .photo_identity import (
    database_file_identity,
    file_identity as _file_identity,
    matches_file_identity as _matches_imported_identity,
    open_registered_photo,
    visual_photo_hash,
)
from .preview_cache import get_image_geometry
from .shared_sync_transport import TransportError
from .source_availability import (
    load_photo_source_expectation,
    missing_source_mount,
    probe_photo_source,
    remember_source_mounts,
)
from .source_reconciliation import SourceUnavailable, root_contains, root_identity
from .photo_source_probe import probe_photo_source_isolated
from .task_control import ImportPaused
from .video_decode import VIDEO_SUFFIXES
from .video_import import open_import_video, sample_video_faces, write_video_face_thumbnails
from .geo import CaptureMetadata, extract_image_metadata, record_image_metadata
from .filesystem_paths import (
    filesystem_path as _filesystem_path,
    is_confirmed_missing,
    stored_path as _stored_filesystem_path,
)
from .assignment_review_metadata import record_assignment_provenance
from . import decode_workers, import_inflight
from .decode_workers import ImageDecodeError, SourceChangedError
from .import_inflight import ANALYSIS_INTERRUPTED, AnalysisInterrupted, InflightMarker
from .capture_evidence import capture_evidence
from .inbox_placement import cluster_is_pending, queue_import_placement
from .storage import (
    FACE_REVIEW_STATUS_ACTIVE,
    get_cluster_distance_threshold,
    invalidate_image_query_cache,
)

configure_error_logging()
logger = logging.getLogger("face_manager.pipeline")

# Cameras and synchronization tools sometimes leave JPEG files without their
# final marker even though all pixel data is available. Recover those files.
ImageFile.LOAD_TRUNCATED_IMAGES = True

if TYPE_CHECKING:
    from ..models.clustering import FaceClustering

ProgressCallback = Callable[[dict], None]

_PROCESSING_SLOT_LOCK = threading.Lock()
_IMPORT_INDEX_LOCK = threading.Lock()
_PROCESSING_SLOT_COUNT = 1
_PROCESSING_SLOT_SEMAPHORE: threading.BoundedSemaphore = threading.BoundedSemaphore(1)
_MAX_DEFERRED_SHARED_IMAGES = 16
_SHARED_RESULT_WAIT_SECONDS = 70
_SHARED_ANNOUNCEMENT_LOOKAHEAD = 8
IMPORT_ISSUE_MESSAGES = {
    "directory_unavailable": "Der Ordner konnte nicht gelesen werden.",
    "image_unavailable": "Auf die Datei konnte nicht zugegriffen werden.",
    "image_unreadable": "Die Datei konnte nicht als Bild gelesen werden.",
    "image_changed": "Der Inhalt der Datei hat sich geändert.",
    "image_failed": "Die Verarbeitung der Datei konnte nicht abgeschlossen werden.",
    ANALYSIS_INTERRUPTED: "Die Analyse der Datei hat Face Manager wiederholt beendet.",
}

# Recognize common image filenames without opening them. Keep this independent
# of the import allowlist so old scan reports survive changes to format support.
RECOGNIZED_PHOTO_SUFFIXES = frozenset(
    {
        ".arw",
        ".avif",
        ".bmp",
        ".cr2",
        ".cr3",
        ".crw",
        ".dng",
        ".gif",
        ".heic",
        ".heif",
        ".hif",
        ".jfif",
        ".jpeg",
        ".jpg",
        ".jxl",
        ".nef",
        ".nrw",
        ".orf",
        ".pef",
        ".png",
        ".raf",
        ".rw2",
        ".srw",
        ".tif",
        ".tiff",
        ".webp",
        ".x3f",
    }
)


class UnsupportedFormatScan(TypedDict):
    counts: dict[str, int]
    scope: Literal["folder", "retry"]
    complete: bool


def _report_import_issue(progress: ProgressCallback, path, kind: str, **counts) -> str:
    path = _stored_filesystem_path(path)
    message = f"{path}: {IMPORT_ISSUE_MESSAGES[kind]}"
    progress({"issue": {"path": path, "kind": kind}, "last_error": message, **counts})
    return message


def _is_private_import_directory(name: str) -> bool:
    name = name.casefold()
    return name == ".fm" or name.startswith(".face-manager-rename-")


class ImportHashingInterrupted(Exception):
    """The executor stopped accepting hash work before the import was complete."""


class ImportCancelled(Exception):
    """Signal that an import job was cancelled by the user."""


class ImportFailed(RuntimeError):
    """Signal that a whole import could not complete."""


class ImportFaceAnalysisPending(RuntimeError):
    """Some registered photos still need explicit face analysis."""


class ImportSourceUnavailable(FileNotFoundError):
    """Signal that the job's root folder cannot be accessed."""

    def __init__(self, folder: str | Path, reason: str | None = None):
        super().__init__(f"{reason.rstrip('.') if reason else 'Der Bilderordner ist nicht erreichbar'}: {folder}")


def check_import_source(
    folder: str | Path,
    *,
    register_mounts: bool = False,
    excluded=lambda _path: False,
) -> tuple[int, int]:
    """Verify a known mount, without scanning or changing its library."""
    with closing(get_conn()) as conn:
        expected = without_excluded_expectations(load_photo_source_expectation(conn, folder), excluded)
    probe = probe_photo_source(folder, expected=expected)
    if not probe.available or probe.root_identity is None:
        raise ImportSourceUnavailable(folder, probe.reason) from probe.error
    if register_mounts and probe.observed_mounts:
        with closing(get_conn()) as conn, conn:
            remember_source_mounts(conn, probe.observed_mounts)
    return probe.root_identity


def check_waiting_import_source(folder: str | Path) -> tuple[int, int]:
    with closing(get_conn()) as conn:
        exclusions = FolderExclusions.load(conn)
        expected = load_photo_source_expectation(conn, folder)
    # Keep waiting-source probes isolated; resolving an unavailable alias
    # here would perform filesystem I/O before the probe's deadline.
    excluded = exclusions.contains
    if excluded(str(folder)):
        # Wake the job so it can finish with the reason, rather than waiting
        # for a disconnected root the user explicitly excluded.
        return 0, 0
    expected = without_excluded_expectations(expected, excluded)
    probe = probe_photo_source_isolated(folder, expected=expected)
    if not probe.available or probe.root_identity is None:
        raise ImportSourceUnavailable(folder, probe.reason)
    return probe.root_identity


class SourceUnavailableError(OSError):
    """Signal an I/O failure while accessing the source file."""


@contextmanager
def _source_access():
    try:
        yield
    except (SourceUnavailableError, ImageDecodeError, SourceChangedError):
        raise
    except OSError as exc:
        raise SourceUnavailableError(str(exc)) from exc


def _control_cancelled(control) -> bool:
    """Honor an optional pause checkpoint before checking cancellation."""
    wait_if_paused = getattr(control, "wait_if_paused", None)
    if callable(wait_if_paused) and wait_if_paused():
        return True
    return bool(control and control.is_set())


def configure_processing_slots(slot_count: int) -> None:
    """Configure the shared concurrent processing slot budget.

    Args:
        slot_count: Maximum number of jobs allowed in processing stage.
    """
    global _PROCESSING_SLOT_COUNT, _PROCESSING_SLOT_SEMAPHORE
    bounded = max(1, int(slot_count))
    with _PROCESSING_SLOT_LOCK:
        if bounded == _PROCESSING_SLOT_COUNT:
            return
        _PROCESSING_SLOT_COUNT = bounded
        _PROCESSING_SLOT_SEMAPHORE = threading.BoundedSemaphore(bounded)


def acquire_face_processing_slot(cancel_event: threading.Event) -> threading.BoundedSemaphore:
    """Wait for a slot and return the exact budget the caller must release."""
    while True:
        if _control_cancelled(cancel_event):
            raise ImportCancelled()
        semaphore = _PROCESSING_SLOT_SEMAPHORE
        if semaphore.acquire(timeout=0.2):
            return semaphore


@contextmanager
def try_face_processing_slot():
    """Share the import budget without waiting for a background worker."""
    semaphore = _PROCESSING_SLOT_SEMAPHORE
    acquired = semaphore.acquire(blocking=False)
    try:
        yield acquired
    finally:
        if acquired:
            semaphore.release()


@dataclass
class HashedImage:
    """Hold identity metadata for one discovered image.

    Args:
        path: Original filesystem path.
        normalized_path: Platform-normalized path used for database lookups.
        content_hash: SHA-256 digest used for duplicate detection.
        created_at: Best available filesystem creation timestamp.
        file_size: Source size used to recognize unchanged paths cheaply.
        modified_at_ns: High-resolution modification time for change detection.
    """

    path: Path
    normalized_path: str
    content_hash: str
    created_at: str | None
    file_size: int
    modified_at_ns: int
    identity: tuple[int, int, int, int, int]
    metadata: CaptureMetadata | tuple[float | None, float | None, str | None]
    geometry: tuple[int, int, int] | None = None
    visual_hash: str | None = None
    media_type: Literal["photo", "video", "animated_gif"] = "photo"
    duration_ms: int | None = None

    def verify_current(self) -> None:
        source = _filesystem_path(self.normalized_path)
        with _source_access():
            current = _matches_imported_identity(source, self.identity)
        if not current:
            raise SourceChangedError("Die Datei wurde während des Imports geändert.")


class ImagePreparer:
    """Hash images concurrently and decode only content requiring inference.

    Args:
        worker_count: Maximum number of images prepared concurrently.
    """

    def __init__(self, worker_count: int, *, hash_input=None):
        """Initialize the bounded image preparation pool configuration.

        Args:
            worker_count: Maximum number of concurrent preparation tasks.
        """
        self.worker_count = max(1, worker_count)
        self._hash_input = hash_input or self.hash_image

    @staticmethod
    def hash_image(path: Path) -> HashedImage:
        """Calculate identity metadata for one image.

        Args:
            path: Image path to read.

        Returns:
            Hashed image metadata used for import planning.
        """
        normalized_path = os.path.normpath(str(path))
        filesystem_path = _filesystem_path(normalized_path)
        digest = hashlib.sha256()
        media_type = "video" if path.suffix.casefold() in VIDEO_SUFFIXES else "photo"
        with open(filesystem_path, "rb") as source:
            stat_result = os.fstat(source.fileno())
            identity = _file_identity(stat_result)
            while chunk := source.read(HASH_CHUNK_SIZE):
                digest.update(chunk)
            source.seek(0)
            if media_type == "video":
                metadata = CaptureMetadata(None, None, None, None, "missing")
            else:
                metadata = extract_image_metadata(source, include_timing=True)
                if path.suffix.casefold() == ".gif":
                    source.seek(0)
                    try:
                        with Image.open(source, formats=("GIF",)) as animation:
                            if animation.is_animated:
                                media_type = "animated_gif"
                    except (OSError, ValueError, Image.DecompressionBombError):
                        # Pixel decoding applies the ordinary unreadable-file policy.
                        pass
            if _file_identity(os.fstat(source.fileno())) != identity:
                raise SourceChangedError("Die Datei wurde während des Imports geändert.")
        result = HashedImage(
            path,
            normalized_path,
            digest.hexdigest(),
            get_file_created_at(filesystem_path, stat_result),
            stat_result.st_size,
            stat_result.st_mtime_ns,
            identity,
            metadata,
            media_type=media_type,
        )
        result.verify_current()
        return result

    @staticmethod
    def decode(path: Path, expected: HashedImage | None = None) -> np.ndarray:
        """Decode one image into RGB pixels.

        Args:
            path: Image path to decode.

        Returns:
            RGB image represented as a NumPy array.
        """
        if expected is not None and expected.media_type == "video":
            with (
                _source_access(),
                open_import_video(expected.normalized_path, expected.content_hash, expected.identity) as (
                    video,
                    _,
                ),
            ):
                frame = video.frame_at(0)
                height, width = frame.pixels.shape[:2]
                expected.geometry = (1, width, height)
                expected.duration_ms = video.metadata.duration_ms
                expected.visual_hash = ""
            expected.verify_current()
            return frame.pixels

        # A native still-image decoder crash ends a helper process instead of the app.
        with _source_access():
            pixels, geometry, visual_hash = decode_workers.decode(
                _filesystem_path(path),
                expected.identity if expected is not None else None,
                describe=expected is not None,
            )
        if expected is not None:
            expected.geometry = geometry
            expected.visual_hash = visual_hash
            expected.verify_current()
        return pixels

    def iter_hashed(
        self,
        paths: Iterable[Path],
        cancel_event: Optional[threading.Event] = None,
    ) -> Iterator[Tuple[Path, Future[HashedImage]]]:
        """Yield hashing futures in input order while keeping workers busy.

        Args:
            paths: Ordered image paths to prepare.
            cancel_event: Optional event that stops scheduling additional work.

        Yields:
            Tuples containing the source path and its hashing future.
        """
        iterator = iter(paths)
        pending = deque()

        with ThreadPoolExecutor(
            max_workers=self.worker_count,
            thread_name_prefix="image-prep",
        ) as executor:
            for _ in range(self.worker_count):
                if cancel_event and _control_cancelled(cancel_event):
                    break
                try:
                    path = next(iterator)
                except StopIteration:
                    break
                pending.append((path, executor.submit(self._hash_input, path)))

            while pending:
                path, future = pending.popleft()
                if not cancel_event or not _control_cancelled(cancel_event):
                    try:
                        next_path = next(iterator)
                    except StopIteration:
                        pass
                    else:
                        pending.append(
                            (
                                next_path,
                                executor.submit(self._hash_input, next_path),
                            )
                        )
                yield path, future

    def _submit_hash(self, executor: ThreadPoolExecutor, path: Path) -> Future[HashedImage]:
        try:
            return executor.submit(self._hash_input, path)
        except RuntimeError as error:
            if str(error) not in {
                "cannot schedule new futures after shutdown",
                "cannot schedule new futures after interpreter shutdown",
            }:
                raise
            raise ImportHashingInterrupted(str(error)) from error

    def iter_hashed_completed(
        self,
        paths: Iterable[Path],
        cancel_event: Optional[threading.Event] = None,
    ) -> Iterator[Tuple[Path, Future[HashedImage]]]:
        """Yield hashing futures as they finish.

        Args:
            paths: Ordered image paths to prepare.
            cancel_event: Optional event that stops scheduling additional work.

        Yields:
            Tuples containing the source path and its hashing future.
        """
        iterator = iter(paths)
        pending: dict[Future[HashedImage], Path] = {}

        with ThreadPoolExecutor(
            max_workers=self.worker_count,
            thread_name_prefix="image-prep",
        ) as executor:
            for _ in range(self.worker_count):
                if cancel_event and _control_cancelled(cancel_event):
                    break
                try:
                    path = next(iterator)
                except StopIteration:
                    break
                future = self._submit_hash(executor, path)
                pending[future] = path

            while pending:
                completed, _ = wait(
                    tuple(pending),
                    return_when=FIRST_COMPLETED,
                )
                for future in completed:
                    path = pending.pop(future)
                    yield path, future

                    if cancel_event and _control_cancelled(cancel_event):
                        continue
                    try:
                        next_path = next(iterator)
                    except StopIteration:
                        continue
                    next_future = self._submit_hash(executor, next_path)
                    pending[next_future] = next_path


class ImportResources:
    """Lazily own the model and clustering index shared by queued imports."""

    def __init__(self):
        """Create an unloaded resource container."""
        self._model: Optional[FaceModel] = None
        self._clusterer: Optional["FaceClustering"] = None
        self._clusterer_loaded = False
        self._clusterer_reset_requested = threading.Event()
        self._lock = threading.Lock()

    def get_model(self) -> FaceModel:
        """Return the shared face model, loading it on first use.

        Returns:
            Initialized face detection and recognition model.
        """
        with self._lock:
            if self._model is None:
                self._model = FaceModel()
            return self._model

    def get_clusterer(self) -> "FaceClustering":
        """Return the clustering index, loading stored embeddings once.

        Returns:
            Initialized incremental face clustering index.
        """
        with self._lock:
            if self._clusterer_reset_requested.is_set():
                self._clusterer_reset_requested.clear()
                self._clusterer = None
                self._clusterer_loaded = False
            if self._clusterer is None:
                from ..models.clustering import FaceClustering

                self._clusterer = FaceClustering()
            if not self._clusterer_loaded:
                with closing(get_conn()) as conn:
                    rows = conn.execute(
                        f"""
                        SELECT f.embedding, f.cluster_id, f.image_id, f.video_time_ms, f.bbox_x, f.bbox_y, f.bbox_w, f.bbox_h,
                               i.content_hash, i.visual_hash, i.directory, i.captured_at, i.captured_at_utc,
                               i.capture_time_source
                        FROM face f JOIN cluster c ON c.id = f.cluster_id JOIN image i ON i.id = f.image_id
                        WHERE c.person_id IS NULL AND f.review_status = ? AND length(f.embedding) = 2048
                          AND {comparable_embedding_condition()}
                        ORDER BY f.id
                    """,
                        (FACE_REVIEW_STATUS_ACTIVE,),
                    ).fetchall()
                if rows:
                    boxes = [tuple(row[key] for key in ("bbox_x", "bbox_y", "bbox_w", "bbox_h")) for row in rows]
                    self._clusterer.load_existing(
                        np.vstack([np.frombuffer(row["embedding"], dtype=np.float32) for row in rows]),
                        np.array([row["cluster_id"] for row in rows]),
                        capture_ids=[capture_evidence(row) for row in rows],
                        photo_ids=[
                            row["image_id"] if face_boxes_overlap(box, box) else None for row, box in zip(rows, boxes)
                        ],
                        boxes=boxes,
                    )
                self._clusterer_loaded = True
            return self._clusterer

    def reset_clusterer(self, expected: FaceClustering | None = None) -> None:
        """Reload from the database on next use, optionally only for one index."""
        if expected is None:
            # A user action can publish an invalidation while an import loads the index.
            self._clusterer_reset_requested.set()
            return
        with self._lock:
            if self._clusterer is expected:
                self._clusterer = None
                self._clusterer_loaded = False


class _BudgetedFaceModel:
    """Reserve shared execution capacity only while running the model."""

    def __init__(self, model: FaceModel, slot: Callable[[], AbstractContextManager[None]]) -> None:
        self._model = model
        self._slot = slot

    def detect_and_embed(self, pixels):
        with self._slot():
            return self._model.detect_and_embed(pixels)

    def shared_pipeline_signature(self):
        return self._model.shared_pipeline_signature()

    @property
    def embedding_space(self):
        return self._model.embedding_space


def _model_embedding_space(model) -> str | None:
    """Return the space of the vectors the active model writes."""
    space = getattr(model, "embedding_space", None)
    # Test doubles without a model identity leave the space unrecorded.
    return space if isinstance(space, str) else None


class ImportProcessor:
    """Process one folder import at a time.

    Args:
        resources: Optional shared model and clustering resource container.
    """

    IMAGE_SUFFIXES = SUPPORTED_PHOTO_SUFFIXES | VIDEO_SUFFIXES

    def __init__(
        self,
        resources: Optional[ImportResources] = None,
        *,
        shared_analysis=None,
        work_slot: Callable[[], AbstractContextManager[bool]] | None = None,
        input_slot: Callable[[], AbstractContextManager[bool]] | None = None,
        write_slot: Callable[[], AbstractContextManager[bool]] | None = None,
        slot_waiter: PhotoWork | None = None,
        observe: Callable[[str, float], None] = lambda _phase, _seconds: None,
    ):
        """Initialize an import processor.

        Args:
            resources: Shared resources to reuse across queued jobs.
            write_slot: Optional admission for per-photo library writes.
        """
        self.resources = resources or ImportResources()
        self.shared_analysis = shared_analysis
        self._work_slot = work_slot
        self._input_slot = input_slot
        self._write_slot = write_slot
        self._slot_waiter = slot_waiter
        self._observe = observe

    def _slot_change_token(self) -> int | None:
        return self._slot_waiter.change_token() if self._slot_waiter is not None else None

    def _wait_for_slot_change(self, token: int | None) -> None:
        # External gates and time-based limits still need a bounded retry.
        if self._slot_waiter is not None and token is not None:
            self._slot_waiter.wait_for_change(token, timeout=0.05)
        else:
            time.sleep(0.05)

    @contextmanager
    def _wait_for_slot(self, slot, cancel_event: threading.Event) -> Iterator[None]:
        if slot is None:
            yield
            return
        while True:
            token = self._slot_change_token()
            self._raise_if_cancelled(cancel_event)
            with slot() as granted:
                if granted:
                    self._raise_if_cancelled(cancel_event)
                    yield
                    return
            self._wait_for_slot_change(token)

    @contextmanager
    def _index_write_slot(self, cancel_event: threading.Event | None, *, prepare=None) -> Iterator[None]:
        """Prepare the index under its lock, then try the short SQLite write permit."""
        coordinated = cancel_event is not None and self._write_slot is not None
        while True:
            token = self._slot_change_token()
            if coordinated:
                self._raise_if_cancelled(cancel_event)
            with _IMPORT_INDEX_LOCK:
                if coordinated:
                    self._raise_if_cancelled(cancel_event)
                if prepare is not None:
                    prepare()
                if not coordinated:
                    yield
                    return
                self._raise_if_cancelled(cancel_event)
                with self._write_slot() as granted:
                    if granted:
                        self._raise_if_cancelled(cancel_event)
                        yield
                        return
            self._wait_for_slot_change(token)

    def _compute_slot(self, cancel_event: threading.Event):
        return self._wait_for_slot(self._work_slot, cancel_event)

    def process(
        self,
        folder_path: str,
        progress_callback: ProgressCallback,
        cancel_event: threading.Event,
        *,
        retry_paths: list[dict[str, str]] | None = None,
        import_job_id: str | None = None,
        pending_analysis_only: bool = False,
    ) -> None:
        """Import all supported images below a folder.

        Args:
            folder_path: Existing folder to scan recursively.
            progress_callback: Callback receiving partial progress updates.
            cancel_event: Event used to request cooperative cancellation.

        Raises:
            ImportCancelled: If cancellation is requested between images.
            ImportSourceUnavailable: If the queued folder cannot be accessed.
        """
        folder = Path(folder_path)
        if pending_analysis_only and import_job_id is None:
            raise ValueError("A deferred analysis pass requires its original job")
        with closing(get_conn()) as source_conn:
            exclusions = FolderExclusions.load(source_conn)
            job_has_deferred_photos = (
                import_job_id is not None
                and source_conn.execute(
                    "SELECT 1 FROM pending_face_analysis WHERE job_id = ? LIMIT 1",
                    (import_job_id,),
                ).fetchone()
                is not None
            )
            pending_targets = (
                {
                    row["path"]: (row["image_id"], row["content_hash"])
                    for row in source_conn.execute(
                        """SELECT p.image_id, p.content_hash, l.path
                           FROM pending_face_analysis p JOIN image i ON i.id = p.image_id
                           JOIN image_location l ON l.image_id = p.image_id
                           WHERE p.job_id = ? AND i.content_hash = p.content_hash
                             AND COALESCE(l.content_hash, i.content_hash) = p.content_hash
                           ORDER BY p.image_id, l.path != p.path, l.path""",
                        (import_job_id,),
                    )
                }
                if pending_analysis_only
                else {}
            )
            if pending_analysis_only and not job_has_deferred_photos:
                return
        excluded = exclusions.at_root(str(folder))
        if excluded(str(folder)):
            raise ImportFailed("Der Bilderordner ist von der Erfassung ausgeschlossen.")
        source_identity = check_import_source(folder, register_mounts=True, excluded=excluded)
        with closing(get_conn()) as source_conn:
            source_mounts = load_photo_source_expectation(source_conn, folder).known_mounts
        source_mounts = tuple(mount for mount in source_mounts if not excluded(mount))

        nested_mounts = tuple(
            mount
            for mount in source_mounts
            if root_contains(str(folder), mount) and not root_contains(mount, str(folder))
        )

        def verify_source_root(candidate: Path | None = None) -> None:
            relevant_mounts = (
                source_mounts
                if candidate is None
                else tuple(mount for mount in nested_mounts if root_contains(mount, str(candidate)))
            )
            try:
                if not missing_source_mount(relevant_mounts) and root_identity(str(folder)) == source_identity:
                    return
            except SourceUnavailable as error:
                raise ImportSourceUnavailable(folder) from error
            raise ImportSourceUnavailable(folder, "Der Datenträger wurde während des Imports getrennt oder ersetzt")

        progress_callback(
            {
                "stage": "scanning",
                "stage_current": 0,
                "stage_total": 0,
                "current_file": str(folder),
            }
        )
        scan_failed = False
        scan_finished = False
        unsupported_formats: Counter[str] = Counter()

        def scan_progress(changes):
            nonlocal scan_failed
            scan_failed = scan_failed or "issue" in changes
            progress_callback(changes)

        def count_unsupported(path: Path) -> None:
            unsupported_formats[path.suffix[1:].lower()] += 1

        try:
            if pending_analysis_only:
                # Never rescan the folder: new files and replacements are not work
                # from this job. Excluded targets remain explicitly pending.
                image_paths = [
                    Path(path) for path in pending_targets if root_contains(str(folder), path) and not excluded(path)
                ]
            elif retry_paths:
                image_paths = self._retry_images(
                    folder,
                    retry_paths,
                    scan_progress,
                    cancel_event,
                    on_unsupported=count_unsupported,
                    excluded=excluded,
                )
            else:
                image_paths = self._find_images(
                    folder,
                    scan_progress,
                    cancel_event,
                    require_root=True,
                    on_unsupported=count_unsupported,
                    excluded=excluded,
                )
            scan_finished = True
            verify_source_root()
        finally:
            if not pending_analysis_only:
                format_scan: UnsupportedFormatScan = {
                    "counts": dict(unsupported_formats),
                    "scope": "retry" if retry_paths else "folder",
                    "complete": scan_finished and not scan_failed,
                }
                progress_callback({"unsupported_format_scan": format_scan})
        # A folder opened through a symlink alias must not register a second
        # location for files that already live under the real folder.
        image_paths = rebase_paths(folder, image_paths)
        if not image_paths and scan_failed:
            check_import_source(folder, excluded=excluded)
            raise ImportFailed("Es konnten keine Bilder aus den nicht erreichbaren Pfaden gelesen werden.")
        progress_callback(
            {
                "stage": "hashing",
                "stage_current": 0,
                "stage_total": len(image_paths),
                "hashed_images": 0,
                "current_file": None,
                "total_images": len(image_paths),
                "processed_images": 0,
                "added_images": 0,
                "known_images": 0,
                "total_faces": 0,
                "processed_faces": 0,
            }
        )

        def try_cleanup_write():
            if self._write_slot is None:
                return nullcontext(True)
            self._raise_if_cancelled(cancel_event)
            return self._write_slot()

        conn = get_conn()
        processing_slot = None
        candidates = None
        marker_conn = None
        uncleared_markers: list[InflightMarker] = []
        decode_pool = None

        def begin_analysis(hashed: HashedImage, *, check_crashes: bool = True) -> InflightMarker | None:
            """Mark the photo before decoding, unless earlier attempts ended the app."""
            nonlocal marker_conn
            if (
                check_crashes
                and import_inflight.crash_count(conn, hashed.normalized_path) >= import_inflight.CRASH_SKIP_THRESHOLD
            ):
                raise AnalysisInterrupted(hashed.normalized_path)
            # A stopping import must not leave a marker after shutdown cleared them.
            self._raise_if_cancelled(cancel_event)
            if marker_conn is None:
                try:
                    marker_conn = import_inflight.open_marker_connection(get_conn)
                except sqlite3.Error:
                    logger.warning("Could not open the connection for analysis markers", exc_info=True)
                    return None
            return import_inflight.mark(marker_conn, hashed.normalized_path, import_job_id)

        def end_analysis(marker: InflightMarker | None) -> None:
            if marker is None or marker.cleared:
                return
            if conn.in_transaction:
                # An unfinished photo write must not hold the lock the marker needs.
                conn.rollback()
            if marker_conn is None or not import_inflight.clear(marker_conn, marker):
                uncleared_markers.append(marker)

        try:
            cursor = conn.cursor()
            worker_count = get_import_worker_count(get_compute_mode())
            decode_pool = decode_workers.retain(worker_count)

            def hash_input(path: Path) -> HashedImage:
                with self._wait_for_slot(self._input_slot, cancel_event):
                    return ImagePreparer.hash_image(path)

            preparer = ImagePreparer(worker_count, hash_input=hash_input)

            def decode_input(hashed):
                with self._wait_for_slot(self._input_slot, cancel_event):
                    return preparer.decode(hashed.path, hashed)

            resources_loaded = False
            model = None
            # A registration pass interrupted after its first deferred photo
            # stays metadata-only. Only the explicit analysis pass may use
            # weights that became available meanwhile.
            defer_faces = job_has_deferred_photos and not pending_analysis_only
            content_groups: dict[str, set[str]] = {}
            paths_to_hash, unchanged_paths = self._partition_unchanged_paths(
                cursor,
                image_paths,
                cancel_event,
            )
            completed_images = len(unchanged_paths)
            hashed_images = len(unchanged_paths)
            processing_started = False
            successful_images = len(unchanged_paths)
            added_images = 0
            known_images = len(unchanged_paths)
            unavailable_images = 0
            unreadable_images = 0
            last_error = None
            if unchanged_paths:
                progress_callback(
                    {
                        "processed_images": completed_images,
                        "known_images": known_images,
                        "hashed_images": hashed_images,
                        "stage_current": hashed_images,
                        "current_file": str(unchanged_paths[-1]),
                    }
                )

            deferred = deque()

            def import_candidates():
                with closing(preparer.iter_hashed_completed(paths_to_hash, cancel_event)) as ready:
                    can_announce = (
                        None
                        if pending_analysis_only or defer_faces
                        else getattr(self.shared_analysis, "can_announce_for_import", None)
                    )
                    if callable(can_announce) and can_announce(str(folder)):
                        while batch := list(islice(ready, _SHARED_ANNOUNCEMENT_LOOKAHEAD)):
                            if not defer_faces:
                                self._announce_ready_images(cursor, batch, cancel_event)
                            for candidate in batch:
                                yield *candidate, None, None
                    else:
                        for candidate in ready:
                            yield *candidate, None, None
                while deferred:
                    yield deferred.popleft()

            candidates = import_candidates()
            for image_path, future, hashed, expiry in candidates:
                self._raise_if_cancelled(cancel_event)
                postponed = False
                marker = None
                try:
                    if future is not None:
                        with _source_access():
                            hashed = future.result()
                    verify_source_root(image_path)
                    added = False
                    target = pending_targets.get(hashed.normalized_path)
                    if pending_analysis_only and (target is None or target[1] != hashed.content_hash):
                        raise SourceChangedError(
                            "Die Originaldatei für die ausstehende Gesichtsanalyse wurde geändert."
                        )
                    if pending_analysis_only or not self._attach_processed_content(
                        cursor,
                        conn,
                        hashed,
                        cancel_event=cancel_event,
                    ):
                        defer_this_photo = defer_faces or (
                            not pending_analysis_only
                            and import_job_id is not None
                            and cursor.execute(
                                """SELECT 1 FROM image i JOIN pending_face_analysis p ON p.image_id = i.id
                                   WHERE i.content_hash = ?""",
                                (hashed.content_hash,),
                            ).fetchone()
                            is not None
                        )
                        # From here until the result commits, a process crash is
                        # attributed to this photo at the next start.
                        marker = begin_analysis(hashed)
                        shared = (
                            not pending_analysis_only
                            and not defer_this_photo
                            and hashed.media_type != "video"
                            and (
                                expiry is not None
                                or (
                                    self.shared_analysis is not None
                                    and self.shared_analysis.available_for(hashed.normalized_path)
                                )
                            )
                        )
                        image_np = None
                        if not shared:
                            image_np = decode_input(hashed)
                        if not defer_this_photo and processing_slot is None:
                            processing_slot = acquire_face_processing_slot(cancel_event)
                        if not processing_started:
                            progress_callback(
                                {
                                    "stage": "processing",
                                    "stage_current": completed_images,
                                    "stage_total": len(image_paths),
                                    "current_file": None,
                                }
                            )
                            processing_started = True

                        if model is None and not defer_this_photo:
                            progress_callback({"stage": "loading_model", "current_file": None})
                            # A failing model or GPU runtime start is not this photo's fault.
                            end_analysis(marker)
                            marker = None
                            with self._compute_slot(cancel_event):
                                try:
                                    model = self.resources.get_model()
                                except ModelWeightsInvalid as exc:
                                    raise ImportFailed(
                                        f"Die Gesichtserkennung konnte nicht vorbereitet werden. {exc}"
                                    ) from exc
                                except FaceModelUnavailable as exc:
                                    if import_job_id is None:
                                        raise ImportFailed(str(exc)) from exc
                                    if pending_analysis_only:
                                        raise ImportFaceAnalysisPending(
                                            "Installiere zuerst das Gesichtsmodell."
                                        ) from exc
                                    defer_this_photo = defer_faces = True
                                    if processing_slot is not None:
                                        processing_slot.release()
                                        processing_slot = None
                                except Exception as exc:
                                    raise ImportFailed(
                                        f"Die Gesichtserkennung konnte nicht vorbereitet werden. {exc}"
                                    ) from exc
                            marker = begin_analysis(hashed, check_crashes=False)
                            if not defer_faces and self._work_slot is not None:
                                model = _BudgetedFaceModel(model, lambda: self._compute_slot(cancel_event))

                        if defer_this_photo:
                            if image_np is None:
                                image_np = decode_input(hashed)
                            added = self._register_pending_photo(
                                cursor,
                                conn,
                                hashed,
                                image_np,
                                import_job_id,
                                cancel_event,
                                marker,
                            )
                            successful_images += 1
                            added_images += int(added)
                            known_images += int(not added)
                            continue

                        def report_index_ready():
                            nonlocal resources_loaded
                            if not resources_loaded:
                                resources_loaded = True
                                progress_callback(
                                    {
                                        "stage": "processing",
                                        "stage_current": completed_images,
                                        "stage_total": len(image_paths),
                                    }
                                )

                        if not resources_loaded:
                            progress_callback({"stage": "loading_index"})
                        # Keep filesystem reads and model inference ahead of SQLite writes.
                        self._raise_if_cancelled(cancel_event)
                        progress_callback({"current_file": str(hashed.path)})
                        shared_faces = None
                        if shared:
                            deadline = expiry or time.monotonic() + _SHARED_RESULT_WAIT_SECONDS
                            while True:
                                try:
                                    outcome = self.shared_analysis.analyze(
                                        model, hashed.normalized_path, hashed.content_hash
                                    )
                                except (OSError, TransportError) as exc:
                                    logger.info("Using local analysis after shared analysis was unavailable: %s", exc)
                                    outcome = None
                                if outcome is None or outcome.state == "exhausted":
                                    image_np = decode_input(hashed)
                                    break
                                if outcome.state == "source_changed":
                                    raise SourceChangedError(
                                        "Die Datei wurde während des gemeinsamen Imports geändert."
                                    )
                                if outcome.state in ("analyzed", "reused"):
                                    try:
                                        # Derive exact pixel identity and comparison quality locally.
                                        # Shared analysis still supplies the expensive model result.
                                        image_np = decode_input(hashed)
                                    except ImageDecodeError:
                                        hashed.geometry = outcome.geometry
                                        shared_faces = outcome.faces
                                    else:
                                        if hashed.geometry == outcome.geometry:
                                            shared_faces = outcome.faces
                                    break
                                if time.monotonic() >= deadline:
                                    # The local result never claims or replaces another device's lease.
                                    logger.info("Using local analysis after the shared result deadline")
                                    image_np = decode_input(hashed)
                                    break
                                if future is not None and len(deferred) < _MAX_DEFERRED_SHARED_IMAGES:
                                    deferred.append((image_path, None, hashed, deadline))
                                    postponed = True
                                    break
                                time.sleep(0.25)
                                self._raise_if_cancelled(cancel_event)
                            if postponed:
                                continue
                            self._raise_if_cancelled(cancel_event)
                        added = self._process_image(
                            cursor,
                            conn,
                            None,
                            image_np,
                            model,
                            None,
                            progress_callback,
                            pending_source=hashed,
                            on_index_ready=report_index_ready,
                            shared_faces=shared_faces,
                            import_job_id=import_job_id,
                            cancel_event=cancel_event,
                            inflight=marker,
                            expected_pending=target if pending_analysis_only else None,
                        )
                    if not pending_analysis_only:
                        content_groups.setdefault(hashed.content_hash, set()).add(hashed.normalized_path)
                    successful_images += 1
                    if added:
                        added_images += 1
                    else:
                        known_images += 1
                except (ImportPaused, ImportCancelled):
                    postponed = True
                    raise
                except ImportSourceUnavailable:
                    postponed = True
                    raise
                except (ImportFailed, ImportFaceAnalysisPending):
                    raise
                except ImageDecodeError as exc:
                    conn.rollback()
                    unreadable_images += 1
                    logger.debug("Skipping undecodable image %s: %s", image_path, exc)
                    last_error = _report_import_issue(
                        progress_callback,
                        image_path,
                        "image_unreadable",
                        unreadable_images=unreadable_images,
                    )
                except AnalysisInterrupted:
                    unreadable_images += 1
                    logger.warning("Skipping %s because analyzing it repeatedly ended Face Manager", image_path)
                    last_error = _report_import_issue(
                        progress_callback,
                        image_path,
                        ANALYSIS_INTERRUPTED,
                        unreadable_images=unreadable_images,
                    )
                except SourceUnavailableError as exc:
                    conn.rollback()
                    unavailable_images += 1
                    logger.warning("Skipping unavailable image %s: %s", image_path, exc)
                    last_error = _report_import_issue(
                        progress_callback,
                        image_path,
                        "image_unavailable",
                        unavailable_images=unavailable_images,
                    )
                except SourceChangedError as exc:
                    conn.rollback()
                    logger.warning("Skipping changed image %s: %s", image_path, exc)
                    _report_import_issue(progress_callback, image_path, "image_changed")
                    last_error = f"{image_path}: {exc}"
                except Exception as exc:
                    conn.rollback()
                    logger.exception("Import processing failed for %s", image_path)
                    _report_import_issue(progress_callback, image_path, "image_failed")
                    last_error = f"{image_path}: {exc}"
                finally:
                    # Pause, cancellation and ordinary failures are not crashes.
                    end_analysis(marker)
                    completed_images += not postponed
                    hashed_images += future is not None
                    progress_callback(
                        {
                            "current_file": str(image_path),
                            "hashed_images": hashed_images,
                            "processed_images": completed_images,
                            "added_images": added_images,
                            "known_images": known_images,
                            "stage_current": completed_images if processing_started else hashed_images,
                        }
                    )

            if unreadable_images:
                logger.warning("Skipped %d files that could not be decoded as images", unreadable_images)
            self._raise_if_cancelled(cancel_event)
            verify_source_root()
            if (
                import_job_id is not None
                and cursor.execute(
                    "SELECT 1 FROM pending_face_analysis WHERE job_id = ? LIMIT 1",
                    (import_job_id,),
                ).fetchone()
            ):
                detail = "Die Gesichtsanalyse ist noch ausstehend."
                if pending_analysis_only:
                    detail = (
                        f"{last_error or 'Nicht alle Originalfotos konnten gefunden werden.'} "
                        "Stelle einen passenden registrierten Speicherort im verknüpften Bilderordner wieder her "
                        "und starte die Gesichtsanalyse erneut."
                    )
                raise ImportFaceAnalysisPending(detail)
            if image_paths and successful_images == 0:
                raise ImportFailed(f"Kein Bild konnte hinzugefügt werden. {last_error or ''}".strip())

            # A selected analysis pass is not a directory scan and cannot
            # decide whether other registered locations should be pruned.
            for content_hash, discovered_paths in content_groups.items():
                self._raise_if_cancelled(cancel_event)
                matching_content = self._find_content(cursor, content_hash)
                if matching_content and matching_content["processed_at"]:
                    self._prune_stale_locations(
                        cursor,
                        conn,
                        matching_content["id"],
                        discovered_paths,
                        try_write=try_cleanup_write,
                    )

            progress_callback(
                {
                    "stage": "finalizing",
                    "stage_current": len(image_paths),
                    "stage_total": len(image_paths),
                    "current_file": None,
                }
            )
        finally:
            try:
                if candidates is not None:
                    candidates.close()
            finally:
                if processing_slot is not None:
                    processing_slot.release()
                decode_workers.release(decode_pool)
                conn.close()
                if marker_conn is not None:
                    for marker in uncleared_markers:
                        import_inflight.clear(marker_conn, marker)
                    marker_conn.close()

    @staticmethod
    def _computed_hash(future):
        try:
            return future.result()
        except Exception:
            # The ordinary import loop reports hashing failures once, with
            # their original path and progress entry.
            return None

    def _announce_ready_images(self, cursor, candidates, cancel_event) -> None:
        """Give other devices ready work while this import analyzes its first image."""
        model = None
        for path, future in candidates:
            self._raise_if_cancelled(cancel_event)
            if path.suffix.casefold() in VIDEO_SUFFIXES:
                continue
            if not self.shared_analysis.available_for(_stored_filesystem_path(str(path))):
                continue
            hashed = self._computed_hash(future)
            if hashed is None:
                continue
            matching = self._find_content(cursor, hashed.content_hash)
            if matching is not None and matching["processed_at"]:
                continue
            try:
                if model is None:
                    with self._compute_slot(cancel_event):
                        model = self.resources.get_model()
                if self.shared_analysis.announce(model, hashed.normalized_path, hashed.content_hash) is False:
                    # Do not repeat a timed-out publication for every ready
                    # photo before any ordinary import progress can be made.
                    return
            except (OSError, RuntimeError, ValueError) as exc:
                # Announcement I/O runs in a bounded helper. The ordinary
                # import path can still continue or retry its own notice.
                logger.info("Could not announce shared analysis lookahead: %s", exc)
                return

    @classmethod
    def _find_images(
        cls,
        folder: Path,
        progress_callback: Optional[ProgressCallback] = None,
        cancel_event: Optional[threading.Event] = None,
        *,
        require_root: bool = False,
        on_unsupported: Optional[Callable[[Path], None]] = None,
        excluded=lambda _path: False,
    ) -> list[Path]:
        """Find supported images below a folder.

        Args:
            folder: Root directory to scan recursively.

        Returns:
            Sorted image paths for deterministic queue processing.
        """
        root_scanned = False

        def on_error(error: OSError) -> None:
            if require_root and not root_scanned:
                raise ImportSourceUnavailable(folder) from error
            path = error.filename or folder
            logger.warning("Skipping inaccessible import directory %s: %s", path, error)
            if progress_callback is not None:
                _report_import_issue(progress_callback, path, "directory_unavailable")

        image_paths = []
        for root, directories, filenames in os.walk(_filesystem_path(folder), onerror=on_error):
            root_scanned = True
            directory = Path(_stored_filesystem_path(root))
            directories[:] = [
                name
                for name in directories
                if not _is_private_import_directory(name) and not excluded(str(directory / name))
            ]
            directories.sort()
            filenames.sort()
            if cancel_event is not None:
                cls._raise_if_cancelled(cancel_event)
            for filename in filenames:
                path = directory / filename
                suffix = path.suffix.lower()
                if suffix in cls.IMAGE_SUFFIXES:
                    image_paths.append(path)
                elif on_unsupported is not None and suffix in RECOGNIZED_PHOTO_SUFFIXES:
                    on_unsupported(path)
            if progress_callback is not None:
                progress_callback(
                    {
                        "stage_current": len(image_paths),
                        "current_file": _stored_filesystem_path(root),
                    }
                )
        return image_paths

    @classmethod
    def _retry_images(
        cls,
        folder: Path,
        retry_paths,
        progress,
        cancel_event,
        *,
        on_unsupported: Optional[Callable[[Path], None]] = None,
        excluded=lambda _path: False,
    ) -> list[Path]:
        """Rescan recorded subdirectories and reconsider recorded files within the source."""
        source_root = os.path.realpath(_filesystem_path(folder))
        image_paths = {}
        seen_unsupported: set[Path] = set()

        def count_once(path: Path) -> None:
            if on_unsupported is not None and path not in seen_unsupported:
                seen_unsupported.add(path)
                on_unsupported(path)

        for entry in retry_paths:
            cls._raise_if_cancelled(cancel_event)
            path = Path(entry["path"])
            if excluded(str(path)):
                continue
            kind = entry["kind"]
            try:
                relative = path.relative_to(folder)
                resolved = os.path.normcase(os.path.realpath(_filesystem_path(path)))
                root = os.path.normcase(source_root)
                if os.path.commonpath((root, resolved)) != root or any(
                    part == ".." or _is_private_import_directory(part) for part in relative.parts
                ):
                    raise ValueError("Pfad liegt außerhalb des Bilderordners.")
            except (OSError, ValueError):
                unavailable = "directory_unavailable" if kind == "directory_unavailable" else "image_unavailable"
                _report_import_issue(progress, path, unavailable)
                continue
            if excluded(_stored_filesystem_path(resolved)):
                continue
            if kind == "directory_unavailable":
                image_paths.update(
                    dict.fromkeys(
                        cls._find_images(
                            path,
                            progress,
                            cancel_event,
                            on_unsupported=count_once,
                            excluded=excluded,
                        )
                    )
                )
            elif path.suffix.lower() in cls.IMAGE_SUFFIXES:
                image_paths[path] = None
        return list(image_paths)

    @staticmethod
    def _raise_if_cancelled(cancel_event: threading.Event) -> None:
        """Raise when cancellation has been requested.

        Args:
            cancel_event: Event carrying the cancellation request.

        Raises:
            ImportCancelled: If the event is set.
        """
        if _control_cancelled(cancel_event):
            raise ImportCancelled()

    @classmethod
    def _partition_unchanged_paths(
        cls,
        cursor,
        image_paths: list[Path],
        cancel_event: threading.Event,
    ) -> tuple[list[Path], list[Path]]:
        """Skip hashing when a processed location still has its imported identity."""
        paths_by_normalized = {os.path.normpath(str(path)): path for path in image_paths}
        known_locations = {}
        normalized_paths = list(paths_by_normalized)
        for start in range(0, len(normalized_paths), 400):
            cls._raise_if_cancelled(cancel_event)
            chunk = normalized_paths[start : start + 400]
            placeholders = ",".join("?" for _ in chunk)
            rows = cursor.execute(
                f"""
                SELECT location.path, location.file_size,
                       location.modified_at_ns, location.file_device, location.file_inode,
                       location.file_changed_at_ns, image.processed_at,
                       COALESCE(location.content_hash, image.content_hash) AS content_hash,
                       image.visual_hash
                FROM image_location location
                JOIN image ON image.id = location.image_id
                WHERE location.path IN ({placeholders})
                """,
                chunk,
            ).fetchall()
            known_locations.update({row["path"]: row for row in rows})

        unchanged = []
        needs_hash = []
        for normalized_path, path in paths_by_normalized.items():
            cls._raise_if_cancelled(cancel_event)
            known = known_locations.get(normalized_path)
            if (
                known is None
                or not known["processed_at"]
                or not known["content_hash"]
                or known["visual_hash"] is None
                or known["file_size"] is None
                or known["modified_at_ns"] is None
                or known["file_device"] is None
                or known["file_inode"] is None
                or known["file_changed_at_ns"] is None
            ):
                needs_hash.append(path)
                continue
            identity = (
                int(known["file_device"]),
                int(known["file_inode"]),
                int(known["file_size"]),
                int(known["modified_at_ns"]),
                int(known["file_changed_at_ns"]),
            )
            try:
                current = _matches_imported_identity(_filesystem_path(normalized_path), identity)
            except OSError:
                current = False
            if current:
                unchanged.append(path)
            else:
                needs_hash.append(path)
        return needs_hash, unchanged

    def _process_image(
        self,
        cursor,
        connection,
        image_id: int | None,
        image_np: np.ndarray | None,
        model: FaceModel,
        clusterer: FaceClustering | None,
        progress_callback: ProgressCallback,
        *,
        pending_source: HashedImage | None = None,
        on_index_ready: Callable[[], None] | None = None,
        shared_faces: list[dict] | None = None,
        import_job_id: str | None = None,
        cancel_event: threading.Event | None = None,
        inflight: InflightMarker | None = None,
        expected_pending: tuple[int, str] | None = None,
    ) -> bool:
        """Persist inference results. Return false when a parallel import already processed the photo."""
        video_source = pending_source if pending_source is not None and pending_source.media_type == "video" else None
        if video_source is not None:
            with (
                _source_access(),
                open_import_video(video_source.normalized_path, video_source.content_hash, video_source.identity) as (
                    video,
                    _,
                ),
            ):
                faces = sample_video_faces(video, model, lambda: self._raise_if_cancelled(cancel_event))
        elif shared_faces is None:
            geometry = pending_source.geometry if pending_source is not None else None
            faces = detect_upright_faces(model, image_np, geometry)
        else:
            faces = shared_faces
        if image_np is not None and video_source is None:
            faces = [{**face, "comparison_quality": face_comparison_quality(image_np, face["bbox"])} for face in faces]
        # Shared results are accepted only for the local pipeline signature,
        # which includes the weights. They belong to the local model's space.
        embedding_space = _model_embedding_space(model) if faces else None
        distance_threshold = get_cluster_distance_threshold(conn=connection)
        prepared_clusterer = clusterer

        def prepare_index():
            nonlocal prepared_clusterer, on_index_ready
            # Reacquire the live index after parking. Another importer can replace it.
            if clusterer is None:
                try:
                    prepared_clusterer = self.resources.get_clusterer()
                except Exception as exc:
                    raise ImportFailed(f"Die Gesichtserkennung konnte nicht vorbereitet werden. {exc}") from exc
            if on_index_ready is not None:
                on_index_ready()
                on_index_ready = None

        face_times: dict[int, int] = {}
        with self._index_write_slot(cancel_event, prepare=prepare_index):
            assert prepared_clusterer is not None
            committed = self._commit_faces(
                cursor,
                connection,
                image_id,
                faces,
                prepared_clusterer,
                distance_threshold,
                pending_source,
                import_job_id=import_job_id,
                embedding_space=embedding_space,
                inflight=inflight,
                expected_pending=expected_pending,
                face_times=face_times,
            )

        invalidate_image_query_cache()
        if committed is None:
            return False
        committed_image_id, existing_face_ids, thumbnail_faces = committed
        for face_id in existing_face_ids:
            delete_face_thumbnail(face_id)
        if image_np is not None and pending_source is not None and pending_source.geometry is not None:
            preview_started = time.monotonic()
            try:
                with Image.fromarray(image_np) as raw:
                    orientation = pending_source.geometry[0]
                    write_image_thumbnail(committed_image_id, pending_source.content_hash, raw, orientation)
                    if thumbnail_faces and video_source is None:
                        write_face_thumbnails(pending_source.content_hash, thumbnail_faces, raw, orientation)
                if face_times:
                    write_video_face_thumbnails(
                        pending_source.normalized_path,
                        pending_source.content_hash,
                        pending_source.identity,
                        thumbnail_faces,
                        face_times,
                    )
            except Exception:
                logger.warning("Could not prepare previews for image %s", committed_image_id, exc_info=True)
            finally:
                self._observe("preview", time.monotonic() - preview_started)
        progress_callback(
            {
                "total_faces_increment": len(thumbnail_faces),
                "processed_faces_increment": len(thumbnail_faces),
            }
        )
        return True

    def _begin_image_write(self, cursor) -> None:
        started = time.monotonic()
        cursor.execute("BEGIN IMMEDIATE")
        self._observe("writer_wait", time.monotonic() - started)

    def _commit_image_write(self, connection) -> None:
        started = time.monotonic()
        connection.commit()
        self._observe("commit", time.monotonic() - started)

    def _register_pending_photo(self, cursor, connection, hashed, image_np, job_id, cancel_event, inflight) -> bool:
        """Register decoded pixels and deferred work together; never write a face result."""
        with self._index_write_slot(cancel_event), connection:
            self._raise_if_cancelled(cancel_event)
            hashed.verify_current()
            self._begin_image_write(cursor)
            matching = self._find_content(cursor, hashed.content_hash)
            image_id = matching["id"] if matching else self._create_image(cursor, hashed)
            self._attach_location(cursor, image_id, hashed)
            if not matching or not matching["processed_at"]:
                if (
                    cursor.execute("SELECT content_hash FROM image WHERE id = ?", (image_id,)).fetchone()[0]
                    != hashed.content_hash
                ):
                    raise SourceChangedError("Die Originaldatei entspricht nicht dem gespeicherten Foto.")
                if cursor.execute(
                    "SELECT 1 FROM face WHERE image_id = ? AND is_manual = 0 LIMIT 1",
                    (image_id,),
                ).fetchone():
                    raise ImportFailed(
                        "Das vorhandene Foto hat bereits Analyseergebnisse und kann nicht zurückgestellt werden."
                    )
                orientation, width, height = hashed.geometry
                cursor.execute(
                    """UPDATE image SET raw_width = ?, raw_height = ?, exif_orientation = ?, visual_hash = ?
                       WHERE id = ?""",
                    (width, height, orientation, hashed.visual_hash, image_id),
                )
                cursor.execute(
                    """INSERT INTO pending_face_analysis(image_id, job_id, content_hash, path)
                       VALUES (?, ?, ?, ?) ON CONFLICT(image_id) DO NOTHING""",
                    (image_id, job_id, hashed.content_hash, hashed.normalized_path),
                )
                cursor.execute(
                    "INSERT INTO import_photo(image_id, job_id) VALUES (?, ?) ON CONFLICT(image_id) DO NOTHING",
                    (image_id, job_id),
                )
            hashed.verify_current()
            import_inflight.clear_in_transaction(cursor, inflight)
            self._commit_image_write(connection)
            if inflight is not None:
                inflight.cleared = True
        invalidate_image_query_cache()
        if not matching:
            try:
                with Image.fromarray(image_np) as raw:
                    write_image_thumbnail(image_id, hashed.content_hash, raw, hashed.geometry[0])
            except Exception:
                logger.warning("Could not prepare preview for deferred photo %s", image_id, exc_info=True)
        return matching is None

    def _commit_faces(
        self,
        cursor,
        connection,
        image_id: int | None,
        faces,
        clusterer: FaceClustering,
        distance_threshold: float,
        pending_source: HashedImage | None,
        *,
        import_job_id: str | None = None,
        embedding_space: str | None = None,
        inflight: InflightMarker | None = None,
        expected_pending: tuple[int, str] | None = None,
        face_times: dict[int, int] | None = None,
    ) -> tuple[int, list[int], list[tuple[int, tuple[int, int, int, int]]]] | None:
        """Persist prepared faces, or only attach the path for a raced duplicate."""
        index_dirty = False
        index_stale = False
        append_from_generation = None
        try:
            if pending_source is not None:
                pending_source.verify_current()
                self._begin_image_write(cursor)
                if expected_pending is not None:
                    image_id, content_hash = expected_pending
                    matching = cursor.execute(
                        """SELECT i.id, i.processed_at FROM pending_face_analysis p JOIN image i ON i.id = p.image_id
                           JOIN image_location l ON l.image_id = i.id
                           WHERE p.image_id = ? AND p.job_id = ? AND p.content_hash = ?
                             AND l.path = ? AND i.content_hash = p.content_hash
                             AND COALESCE(l.content_hash, i.content_hash) = p.content_hash
                             AND i.processed_at IS NULL""",
                        (image_id, import_job_id, content_hash, pending_source.normalized_path),
                    ).fetchone()
                    if matching is None:
                        connection.rollback()
                        return None
                else:
                    matching = self._find_content(cursor, pending_source.content_hash)
                if matching is None and self._registered_location(cursor, pending_source.normalized_path) is None:
                    append_from_generation = cursor.execute(
                        "SELECT generation FROM person_suggestion_state WHERE id = 1"
                    ).fetchone()[0]
                image_id = matching["id"] if matching else self._create_image(cursor, pending_source)
                self._attach_location(cursor, image_id, pending_source)
                if matching and (
                    matching["processed_at"]
                    or (
                        expected_pending is None
                        and cursor.execute(
                            "SELECT 1 FROM pending_face_analysis WHERE image_id = ?",
                            (image_id,),
                        ).fetchone()
                        is not None
                    )
                ):
                    pending_source.verify_current()
                    import_inflight.clear_in_transaction(cursor, inflight)
                    self._commit_image_write(connection)
                    if inflight is not None:
                        inflight.cleared = True
                    return None
            assert image_id is not None
            if not connection.in_transaction:
                self._begin_image_write(cursor)

            existing_face_ids = [
                int(row["id"])
                for row in cursor.execute(
                    "SELECT id FROM face WHERE image_id = ? AND is_manual = 0", (image_id,)
                ).fetchall()
            ]
            manual_boxes = cursor.execute(
                """SELECT bbox_x, bbox_y, bbox_w, bbox_h FROM face
                   WHERE image_id = ? AND is_manual = 1 AND bbox_x IS NOT NULL AND bbox_y IS NOT NULL
                   AND bbox_w > 0 AND bbox_h > 0""",
                (image_id,),
            ).fetchall()
            cursor.execute("DELETE FROM face WHERE image_id = ? AND is_manual = 0", (image_id,))
            photo = dict(
                cursor.execute(
                    """
                SELECT id AS image_id, content_hash, visual_hash, directory, captured_at, captured_at_utc, capture_time_source
                FROM image WHERE id = ?
            """,
                    (image_id,),
                ).fetchone()
            )
            if pending_source is not None and pending_source.visual_hash:
                photo["visual_hash"] = pending_source.visual_hash
            capture = capture_evidence(photo)
            highest = cursor.execute("""
                SELECT MAX(COALESCE((SELECT MAX(id) FROM cluster), 0),
                           COALESCE((SELECT seq FROM sqlite_sequence WHERE name = 'cluster'), 0))
            """).fetchone()[0]
            clusterer.reserve_cluster_ids_through(highest)
            resolved_cluster_ids: dict[int, int] = {}
            temporary_clusters: set[int] = set()
            placement_faces: list[int] = []
            thumbnail_faces = []
            for face in faces:
                timestamp = face.get("video_time_ms")
                if timestamp is None and any(
                    face_boxes_overlap(box, face["bbox"], minimum_iou=0.55) for box in manual_boxes
                ):
                    continue
                embedding = face["embedding"]
                index_dirty = True
                cluster_ids, _ = clusterer.add_and_assign(
                    np.expand_dims(embedding, axis=0),
                    distance_threshold=distance_threshold,
                    # Confirmed person matches are surfaced as suggestions.
                    allow_person_matches=False,
                    capture_ids=(replace(capture, video_time_ms=timestamp) if timestamp is not None else capture,),
                    photo_ids=(image_id,),
                    boxes=(face["bbox"],),
                )
                cluster_id = self._resolve_import_cluster_id(
                    cursor, int(cluster_ids[0]), resolved_cluster_ids, temporary_clusters
                )
                if cluster_id != int(cluster_ids[0]):
                    clusterer.reserve_cluster_ids_through(cluster_id)
                    index_stale = True
                x1, y1, width, height = face["bbox"]
                cursor.execute(
                    """
                    INSERT INTO face(
                        image_id, bbox_x, bbox_y, bbox_w, bbox_h,
                        cluster_id, review_status, embedding, embedding_space, comparison_quality, video_time_ms
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        image_id,
                        float(x1),
                        float(y1),
                        float(width),
                        float(height),
                        cluster_id,
                        FACE_REVIEW_STATUS_ACTIVE,
                        embedding.astype("float32").tobytes(),
                        embedding_space,
                        face.get("comparison_quality"),
                        timestamp,
                    ),
                )
                thumbnail_faces.append((int(cursor.lastrowid), tuple(map(int, face["bbox"]))))
                if face_times is not None and timestamp is not None:
                    face_times[int(cursor.lastrowid)] = timestamp
                if cluster_id in temporary_clusters:
                    placement_faces.append(thumbnail_faces[-1][0])
            if placement_faces:
                # Fragments of a new import group are merged into a matching existing group after the import.
                queue_import_placement(cursor, placement_faces)
            if thumbnail_faces:
                record_assignment_provenance(cursor, [face_id for face_id, _ in thumbnail_faces], "automatic")
            if pending_source is not None and pending_source.geometry is not None:
                orientation, width, height = pending_source.geometry
                cursor.execute(
                    "UPDATE image SET raw_width = ?, raw_height = ?, exif_orientation = ? WHERE id = ?",
                    (width, height, orientation, image_id),
                )
            if pending_source is not None and pending_source.visual_hash is not None:
                cursor.execute(
                    "UPDATE image SET visual_hash = ? WHERE id = ?",
                    (pending_source.visual_hash, image_id),
                )
            cursor.execute("UPDATE image SET processed_at = CURRENT_TIMESTAMP WHERE id = ?", (image_id,))
            cursor.execute("DELETE FROM pending_face_analysis WHERE image_id = ?", (image_id,))
            if import_job_id is not None:
                cursor.execute(
                    "INSERT INTO import_photo(image_id, job_id) VALUES (?, ?) ON CONFLICT(image_id) DO NOTHING",
                    (image_id, import_job_id),
                )
            if pending_source is not None:
                pending_source.verify_current()
            if append_from_generation is not None:
                # Only a new canonical photo and path can extend an uninterrupted
                # run of imports that add evidence to unnamed groups.
                cursor.execute(
                    """UPDATE person_suggestion_append_state
                       SET generation = (SELECT generation FROM person_suggestion_state WHERE id = 1)
                       WHERE id = 1 AND ? IN (
                           generation, (SELECT processed_generation FROM person_suggestion_state WHERE id = 1)
                       )""",
                    (append_from_generation,),
                )
                cursor.execute(
                    """UPDATE person_suggestion_review_state
                       SET generation = (SELECT generation FROM person_suggestion_state WHERE id = 1)
                       WHERE id = 1 AND generation = ? AND processed_generation = (
                           SELECT processed_generation FROM person_suggestion_state WHERE id = 1
                       )""",
                    (append_from_generation,),
                )
            # The finished photo no longer counts as a crash suspect.
            import_inflight.clear_in_transaction(cursor, inflight)
            self._commit_image_write(connection)
            if inflight is not None:
                inflight.cleared = True
        except Exception:
            try:
                connection.rollback()
            finally:
                if index_dirty:
                    self.resources.reset_clusterer(clusterer)
            raise
        if existing_face_ids or index_stale:
            self.resources.reset_clusterer(clusterer)
        return int(image_id), existing_face_ids, thumbnail_faces

    @staticmethod
    def _resolve_import_cluster_id(
        cursor,
        proposed_cluster_id: int,
        resolved_cluster_ids: dict[int, int],
        temporary_clusters: set[int] | None = None,
    ) -> int:
        """Keep stale import proposals out of user-confirmed person groups.

        A person assignment may happen after the import read its in-memory
        clustering index. The insert below starts the short write transaction;
        checking ``person_id`` while that writer slot is held makes the choice
        atomic with the following face insert. Similar faces from the same
        image share one fresh fallback cluster. New groups keep ``label NULL``;
        ``temporary_clusters`` collects groups whose faces wait for placement
        into an existing group (#294): created here or still entirely queued.
        """
        if temporary_clusters is None:
            temporary_clusters = set()
        resolved = resolved_cluster_ids.get(proposed_cluster_id)
        if resolved is not None:
            return resolved
        created = (
            cursor.execute(
                "INSERT OR IGNORE INTO cluster(id, label) VALUES (?, NULL)",
                (proposed_cluster_id,),
            ).rowcount
            == 1
        )
        row = cursor.execute(
            "SELECT person_id FROM cluster WHERE id = ?",
            (proposed_cluster_id,),
        ).fetchone()
        if row is not None and row["person_id"] is None:
            resolved_cluster_ids[proposed_cluster_id] = proposed_cluster_id
            if created or cluster_is_pending(cursor, proposed_cluster_id):
                temporary_clusters.add(proposed_cluster_id)
            return proposed_cluster_id
        cursor.execute("INSERT INTO cluster(label, person_id) VALUES (NULL, NULL)")
        fallback = int(cursor.lastrowid)
        temporary_clusters.add(fallback)
        resolved_cluster_ids[proposed_cluster_id] = fallback
        return fallback

    @classmethod
    def _create_image(
        cls,
        cursor,
        hashed: HashedImage,
    ) -> int:
        """Create a canonical image row for new content.

        Args:
            cursor: SQLite cursor used for image lookups and writes.
            hashed: Hashed image metadata.

        Returns:
            Newly created canonical image identifier.
        """
        if cls._legacy_processed_location(cursor, hashed.normalized_path) is not None:
            raise SourceChangedError("Der Inhalt des älteren Bibliothekseintrags ist nicht sicher überprüfbar.")
        cls._detach_path(cursor, hashed.normalized_path)
        directory = os.path.dirname(hashed.normalized_path)
        filename = os.path.basename(hashed.normalized_path)
        cursor.execute(
            """
            INSERT INTO image(
                path, directory, filename, content_hash, processed_at, media_type, duration_ms
            )
            VALUES (?, ?, ?, ?, NULL, ?, ?)
            """,
            (
                hashed.normalized_path,
                directory,
                filename,
                hashed.content_hash,
                hashed.media_type,
                hashed.duration_ms,
            ),
        )
        image_id = cursor.lastrowid
        return image_id

    @staticmethod
    def _find_content(cursor, content_hash: str):
        canonical = cursor.execute(
            "SELECT id, processed_at, visual_hash FROM image WHERE content_hash = ?", (content_hash,)
        ).fetchone()
        if canonical is not None:
            return canonical
        return cursor.execute(
            """SELECT image.id, image.processed_at, image.visual_hash
               FROM image_location location JOIN image ON image.id = location.image_id
               WHERE location.content_hash = ? LIMIT 1""",
            (content_hash,),
        ).fetchone()

    @staticmethod
    def _registered_location(cursor, path):
        return cursor.execute(
            """SELECT location.id AS location_id, location.file_device, image.id AS image_id, image.processed_at,
                      image.visual_hash, COALESCE(location.content_hash, image.content_hash) AS source_hash
               FROM image_location location JOIN image ON image.id = location.image_id
               WHERE location.path = ?""",
            (path,),
        ).fetchone()

    @staticmethod
    def _check_rename_intent(cursor, path):
        if cursor.execute(
            "SELECT 1 FROM image_rename_intent WHERE source_path = ? OR target_path = ?",
            (path, path),
        ).fetchone():
            raise SourceChangedError("Dieser Speicherort ist für eine laufende Umbenennung vorgemerkt.")

    @staticmethod
    def _previous_photo_copy(cursor, image_id, path, *, read_visual):
        """Find a verified alternate, and recover missing visual evidence when possible."""
        alternates = cursor.execute(
            """SELECT location.path, COALESCE(location.content_hash, image.content_hash) AS source_hash,
                      location.file_device, location.file_inode, location.file_size,
                      location.modified_at_ns, location.file_changed_at_ns
               FROM image_location location JOIN image ON image.id = location.image_id
               WHERE location.image_id = ? AND location.path != ?
                 AND NOT EXISTS (SELECT 1 FROM image_rename_intent WHERE location_id = location.id)
               ORDER BY location.id""",
            (image_id, path),
        ).fetchall()
        found = False
        for alternate in alternates:
            try:
                source, before = open_registered_photo(
                    alternate["path"], alternate["source_hash"], tuple(alternate)[2:]
                )
                with source:
                    if not read_visual:
                        return True, None
                    try:
                        with Image.open(source) as image:
                            digest = visual_photo_hash(image, get_image_geometry(image))
                    except (OSError, ValueError, Image.DecompressionBombError):
                        digest = None
                    if _file_identity(os.fstat(source.fileno())) == _file_identity(before):
                        found = True
                        if digest:
                            return True, digest
            except (OSError, ValueError, Image.DecompressionBombError):
                continue
        return found, None

    def _retain_registered_photo(
        self,
        cursor,
        connection,
        hashed,
        registered,
        matching,
        *,
        cancel_event,
    ) -> bool:
        """Attach a proven metadata revision or require a verified copy before replacing a path."""
        path = hashed.normalized_path
        image_id = registered["image_id"]
        old_visual_hash = registered["visual_hash"]
        has_alternate = None
        if old_visual_hash is None and matching is None:
            has_alternate, old_visual_hash = self._previous_photo_copy(cursor, image_id, path, read_visual=True)
        if old_visual_hash and matching is None:
            ImagePreparer.decode(hashed.path, hashed)
            if old_visual_hash == hashed.visual_hash:
                with self._index_write_slot(cancel_event), connection:
                    cursor.execute("BEGIN IMMEDIATE")
                    current = self._registered_location(cursor, path)
                    matching = self._find_content(cursor, hashed.content_hash)
                    if (
                        current is None
                        or tuple(current) != tuple(registered)
                        or (matching and matching["id"] != image_id)
                    ):
                        raise SourceChangedError("Der Bibliothekseintrag wurde während des Imports geändert.")
                    if registered["visual_hash"] is None:
                        cursor.execute("UPDATE image SET visual_hash = ? WHERE id = ?", (old_visual_hash, image_id))
                    self._attach_location(cursor, image_id, hashed)
                    hashed.verify_current()
                    connection.commit()
                    if registered["visual_hash"] is None:
                        self.resources.reset_clusterer()
                invalidate_image_query_cache()
                return True
        if has_alternate is None:
            has_alternate, _ = self._previous_photo_copy(cursor, image_id, path, read_visual=False)
        if not has_alternate:
            raise SourceChangedError(
                "Die Datei wurde seit dem Import geändert. Der alte Bibliothekseintrag bleibt erhalten. "
                "Stelle das Original wieder her oder importiere die neue Datei unter einem anderen Namen."
            )
        return False

    def _attach_processed_content(
        self,
        cursor,
        connection,
        hashed: HashedImage,
        *,
        cancel_event: threading.Event | None = None,
    ) -> bool:
        """Attach a duplicate only when its canonical image still exists."""
        self._check_rename_intent(cursor, hashed.normalized_path)
        matching = self._find_content(cursor, hashed.content_hash)
        legacy_location = self._legacy_processed_location(cursor, hashed.normalized_path)
        registered = self._registered_location(cursor, hashed.normalized_path)
        if (
            registered
            and registered["file_device"] is not None
            and registered["file_device"] != hashed.identity[0]
            and registered["source_hash"] != hashed.content_hash
        ):
            raise SourceChangedError("Die Datei auf dem anderen Datenträger entspricht nicht dem importierten Foto.")
        if (
            registered
            and registered["processed_at"]
            and registered["source_hash"]
            and (matching is None or registered["image_id"] != matching["id"])
            and self._retain_registered_photo(
                cursor, connection, hashed, registered, matching, cancel_event=cancel_event
            )
        ):
            return True
        if (not matching or not matching["processed_at"]) and legacy_location is None:
            return False
        if legacy_location or matching["visual_hash"] is None:
            try:
                ImagePreparer.decode(hashed.path, hashed)
            except ImageDecodeError:
                # The byte identity suffices for an already imported photo.
                hashed.visual_hash = ""
        with self._index_write_slot(cancel_event), connection:
            cursor.execute("BEGIN IMMEDIATE")
            matching = self._find_content(cursor, hashed.content_hash)
            legacy_location = self._legacy_processed_location(cursor, hashed.normalized_path)
            if legacy_location is not None:
                saved_identity = tuple(legacy_location)[1:]
                if matching is not None or saved_identity != hashed.identity:
                    raise SourceChangedError("Der Inhalt des älteren Bibliothekseintrags ist nicht sicher überprüfbar.")
                hashed.verify_current()
                cursor.execute(
                    "UPDATE image SET content_hash = ? WHERE id = ?",
                    (hashed.content_hash, legacy_location["image_id"]),
                )
                matching = self._find_content(cursor, hashed.content_hash)
            if not matching or not matching["processed_at"]:
                connection.rollback()
                return False
            hashed.verify_current()
            backfill_visual_hash = hashed.visual_hash is not None and matching["visual_hash"] is None
            if backfill_visual_hash:
                cursor.execute(
                    "UPDATE image SET visual_hash = ? WHERE id = ?",
                    (hashed.visual_hash, matching["id"]),
                )
            self._attach_location(cursor, matching["id"], hashed)
            hashed.verify_current()
            connection.commit()
            if legacy_location is not None or (backfill_visual_hash and hashed.visual_hash):
                self.resources.reset_clusterer()
        invalidate_image_query_cache()
        return True

    @staticmethod
    def _legacy_processed_location(cursor, path: str):
        return cursor.execute(
            """
            SELECT location.image_id, location.file_device, location.file_inode,
                   location.file_size, location.modified_at_ns, location.file_changed_at_ns
            FROM image_location location
            JOIN image ON image.id = location.image_id
            WHERE location.path = ? AND image.content_hash IS NULL AND image.processed_at IS NOT NULL
            """,
            (path,),
        ).fetchone()

    @classmethod
    def _attach_location(
        cls,
        cursor,
        image_id: int,
        hashed: HashedImage,
    ) -> None:
        """Attach a discovered path inside the caller's transaction.

        Args:
            cursor: SQLite cursor used for location writes.
            image_id: Canonical image identifier.
            hashed: Hashed path metadata to attach.
        """
        cls._check_rename_intent(cursor, hashed.normalized_path)
        record_image_metadata(cursor, image_id, hashed.normalized_path, metadata=hashed.metadata)
        canonical_hash = cursor.execute("SELECT content_hash FROM image WHERE id = ?", (image_id,)).fetchone()[0]
        source_hash = hashed.content_hash if hashed.content_hash != canonical_hash else None
        device, inode, _, _, changed_at = database_file_identity(hashed.identity)
        identity_values = (hashed.file_size, hashed.modified_at_ns, device, inode, changed_at)
        existing = cls._registered_location(cursor, hashed.normalized_path)
        if (
            existing
            and existing["file_device"] is not None
            and existing["file_device"] != hashed.identity[0]
            and existing["source_hash"] != hashed.content_hash
        ):
            raise SourceChangedError("Die Datei auf dem anderen Datenträger entspricht nicht dem importierten Foto.")
        if existing and existing["image_id"] == image_id:
            cursor.execute(
                """
                UPDATE image_location
                SET created_at = ?, file_size = ?, modified_at_ns = ?, file_device = ?,
                    file_inode = ?, file_changed_at_ns = ?, content_hash = ?
                WHERE path = ?
                """,
                (
                    hashed.created_at,
                    *identity_values,
                    source_hash,
                    hashed.normalized_path,
                ),
            )
            return
        if existing:
            if cls._legacy_processed_location(cursor, hashed.normalized_path) is not None:
                raise SourceChangedError("Der Inhalt des älteren Bibliothekseintrags ist nicht sicher überprüfbar.")
            cls._detach_path(cursor, hashed.normalized_path)

        filename = os.path.basename(hashed.normalized_path)
        cursor.execute(
            """
            INSERT INTO image_location(
                image_id, path, directory, filename, created_at,
                file_size, modified_at_ns, file_device, file_inode, file_changed_at_ns, content_hash,
                search_filename_key, search_path_key
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                image_id,
                hashed.normalized_path,
                os.path.dirname(hashed.normalized_path),
                filename,
                hashed.created_at,
                *identity_values,
                source_hash,
                *location_search_keys(hashed.normalized_path, filename),
            ),
        )

    @classmethod
    def _detach_path(cls, cursor, normalized_path: str) -> None:
        """Detach a path safely from content it no longer represents.

        Args:
            cursor: SQLite cursor used for canonical path maintenance.
            normalized_path: Existing location path to detach.
        """
        cls._check_rename_intent(cursor, normalized_path)
        existing = cursor.execute(
            """
            SELECT location.image_id, i.path AS canonical_path
            FROM image_location location
            JOIN image i ON i.id = location.image_id
            WHERE location.path = ?
            """,
            (normalized_path,),
        ).fetchone()
        if not existing:
            return

        remaining = cursor.execute(
            """
            SELECT path, directory, filename
            FROM image_location
            WHERE image_id = ? AND path != ?
            ORDER BY path
            LIMIT 1
            """,
            (existing["image_id"], normalized_path),
        ).fetchone()
        if not remaining:
            raise SourceChangedError(
                "Der einzige Speicherort des bisherigen Fotos bleibt für die Wiederherstellung erhalten."
            )
        cursor.execute(
            "DELETE FROM image_location WHERE path = ?",
            (normalized_path,),
        )
        if existing["canonical_path"] == normalized_path:
            cursor.execute(
                """
                UPDATE image
                SET path = ?, directory = ?, filename = ?
                WHERE id = ?
                """,
                (remaining["path"], remaining["directory"], remaining["filename"], existing["image_id"]),
            )

    @classmethod
    def _prune_stale_locations(
        cls,
        cursor,
        connection,
        image_id: int,
        verified_paths: Set[str],
        *,
        try_write: Callable[[], AbstractContextManager[bool]] = lambda: nullcontext(True),
    ) -> None:
        """Remove missing or changed locations for known content.

        This validation runs only when the same content is discovered at a
        genuinely new path. Paths hashed during the current import are trusted;
        older paths are checked for existence and matching content.

        Args:
            cursor: SQLite cursor used for location maintenance.
            connection: SQLite connection controlling the transaction.
            image_id: Canonical image whose locations should be validated.
            verified_paths: Paths already hashed during the current import.
        """
        rows = cursor.execute(
            """
            SELECT location.id, location.path, location.file_size, location.modified_at_ns,
                   location.file_device, location.file_inode, location.file_changed_at_ns,
                   COALESCE(location.content_hash, image.content_hash) AS source_hash
            FROM image_location location JOIN image ON image.id = location.image_id
            WHERE location.image_id = ?
              AND NOT EXISTS (SELECT 1 FROM image_rename_intent WHERE location_id = location.id)
            ORDER BY location.path
            """,
            (image_id,),
        ).fetchall()
        stale_locations = []
        for row in rows:
            path = row["path"]
            if path in verified_paths:
                continue
            expectation = load_photo_source_expectation(connection, os.path.dirname(path) or ".")
            if missing_source_mount(expectation.known_mounts):
                continue
            try:
                source = _filesystem_path(path)
                before = os.stat(source)
                if not stat.S_ISREG(before.st_mode):
                    continue
                # Conflict bytes alone do not prove a legacy source is still mounted.
                if row["file_device"] is None or before.st_dev != row["file_device"]:
                    continue
                changed = row["source_hash"] and calculate_file_hash(source) != row["source_hash"]
                if changed and _file_identity(os.stat(source)) == _file_identity(before):
                    stale_locations.append((row, expectation.known_mounts, _file_identity(before)))
            except FileNotFoundError:
                if is_confirmed_missing(path, row["file_device"]):
                    stale_locations.append((row, expectation.known_mounts, None))
            except OSError:
                continue
        if not stale_locations:
            return
        current_stale_locations = []
        for row, known_mounts, observed_identity in stale_locations:
            if missing_source_mount(known_mounts):
                continue
            try:
                path = row["path"]
                if observed_identity is None:
                    still_stale = is_confirmed_missing(path, row["file_device"])
                else:
                    still_stale = _file_identity(os.stat(_filesystem_path(path))) == observed_identity
            except OSError:
                continue
            if still_stale:
                current_stale_locations.append(row)
        if not current_stale_locations:
            return
        removed = False
        with try_write() as granted, connection:
            if not granted:
                return
            cursor.execute("BEGIN IMMEDIATE")
            for row in current_stale_locations:
                current = cursor.execute(
                    """
                    SELECT location.id, location.path, location.file_size, location.modified_at_ns,
                           location.file_device, location.file_inode, location.file_changed_at_ns,
                           COALESCE(location.content_hash, image.content_hash)
                    FROM image_location location
                    JOIN image ON image.id = location.image_id
                    WHERE location.id = ? AND image.id = ?
                      AND NOT EXISTS (SELECT 1 FROM image_rename_intent WHERE location_id = location.id)
                      AND EXISTS (
                          SELECT 1 FROM image_location alternate
                          WHERE alternate.image_id = image.id AND alternate.id != location.id
                      )
                    """,
                    (row["id"], image_id),
                ).fetchone()
                if current is not None and tuple(current) == tuple(row):
                    cls._detach_path(cursor, row["path"])
                    removed = True
        if removed:
            invalidate_image_query_cache()


def get_import_worker_count(
    compute_mode: str,
    cpu_count: Optional[int] = None,
) -> int:
    """Choose a bounded image preparation worker count.

    Args:
        compute_mode: Active inference mode, either ``gpu`` or ``cpu``.
        cpu_count: Optional CPU count override used by tests.

    Returns:
        Number of image preparation workers.
    """
    configured = os.getenv("FACE_MANAGER_IMPORT_WORKERS")
    if configured is not None:
        try:
            return max(1, int(configured))
        except ValueError:
            pass

    available_cpus = cpu_count if cpu_count is not None else (os.cpu_count() or 1)
    if compute_mode == "gpu":
        return min(8, available_cpus, max(2, available_cpus // 2))
    return min(4, available_cpus, max(1, available_cpus // 2))


_default_processor = ImportProcessor()


def process_folder(
    folder_path: str,
    progress_callback: Optional[ProgressCallback] = None,
    cancel_event: Optional[threading.Event] = None,
) -> None:
    """Process a folder through the shared import processor.

    Args:
        folder_path: Existing folder to import recursively.
        progress_callback: Optional callback receiving progress updates.
        cancel_event: Optional cooperative cancellation event.
    """
    _default_processor.process(
        folder_path,
        progress_callback or (lambda update: None),
        cancel_event or threading.Event(),
    )
