"""Optional local photo similarity with a rebuildable SQLite index."""

from __future__ import annotations

import heapq
import json
import logging
import os
import shutil
import sqlite3
import stat
import struct
import tempfile
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable, Collection, Iterator
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import AbstractContextManager, closing, contextmanager, nullcontext
from dataclasses import dataclass, replace
from itertools import islice
from math import log
from pathlib import Path
from typing import NamedTuple, Protocol

import numpy as np
from PIL import Image, ImageOps

from ..db import schema
from ..db.errors import sqlite_is_busy
from ..models.semantic_model import SemanticModelBusy
from ..models.visual_model import VisualModelUnavailable
from .catalog_visibility import register_catalog_functions, visible_photo_sql
from .video_decode import VIDEO_SUFFIXES, VideoReader
from .geo_query import GeoPhotoSelection, photo_selection_sql
from .image_listing import active_photo_people_sql
from .person_names import normalize_person_name_key
from .photo_identity import RegisteredPhotoChanged, file_identity, matches_file_identity, open_registered_photo
from .photo_index_changes import read_changes, read_state
from .photo_work import MAX_PHOTO_WORKERS
from .source_retry_scope import photo_source_scope
from .visual_vector_cache import VectorMatrix, VisualVectorCache, build_matrix, rank_matrix

logger = logging.getLogger(__name__)
MAX_IMAGE_PIXELS = 40_000_000
_MAX_VECTOR_SIZE = 1280
# Fixed ranking depth. It must not exceed the frontend's MAX_HISTORY_PHOTO_IDS
# (frontend/src/utils/navigation.ts) because opened matches are kept in browser history.
RESULT_DEPTH = 200
_IMAGE_EDGE = 768
_BATCH_SIZE = 12
_COMMIT_INTERVAL_SECONDS = 0.25
_MAX_PRIORITY_PHOTOS = 32
_DEFERRED = object()
_SCAN_INTERVAL_SECONDS = 60
_IDLE_RETRY_SECONDS = 2
_RETRY_SECONDS = 900
_VECTOR_AUDIT_SECONDS = 900
_MAX_SOURCE_RETRIES = 512
_MAX_RETRY_ROOTS = 64
_INDEX_CHECK_BATCH = 512
_MIN_INDEX_DISK_BYTES = 64 * 1024 * 1024
_MAX_RANK_SECONDS = 5
_INDEX_DTYPE = np.dtype("<f2")
_FINGERPRINT_EDGE = 12
_GRADIENT_EDGE = 9
_GRADIENT_BYTES = 18
_FINGERPRINT_ASPECT = struct.Struct("<h")
_FINGERPRINT_DTYPE = np.dtype(
    [
        ("aspect", "<i2"),
        ("gradient", "u1", _GRADIENT_BYTES),
        ("pixels", "u1", _FINGERPRINT_EDGE**2 * 3),
    ]
)
_BIT_COUNTS = np.array([value.bit_count() for value in range(256)], dtype=np.uint8)
_MAX_ASPECT_DELTA = 50  # Difference in log aspect ratio scaled by 1000, about 5%.
_MAX_GRADIENT_DISTANCE = 20
_MAX_VARIANT_RMSE = 8.0  # RGB levels on a scale of 0–255 after area resampling.
_MAX_LOCAL_VARIANT_DELTA = 35  # A changed subject can hide in the whole-frame average.
_MIN_VARIANT_CONTRAST = 12.0
_FINGERPRINT_JOIN = """
    LEFT JOIN visual.photo_fingerprint signature
        ON signature.image_id = image.id AND signature.content_hash = image.content_hash
"""
_CATALOG_PHOTO = visible_photo_sql("image.id")
_CURRENT_PHOTO = """
    image.processed_at IS NOT NULL
    AND image.content_hash IS NOT NULL AND image.content_hash != ''
    AND EXISTS (SELECT 1 FROM image_location WHERE image_id = image.id)
"""
# A zero-length raster means the photo does not contain enough visual detail
# to compare as a variant. It represents completed work, not a missing entry.
_INVALID_FINGERPRINT = """
    NOT EXISTS (
        SELECT 1 FROM {vectors} entry WHERE entry.image_id = signature.image_id
        AND entry.content_hash = signature.content_hash AND entry.vector IS NOT NULL
    ) OR (raster IS NOT NULL AND (typeof(raster) != 'blob' OR length(raster) NOT IN (0, ?)))
"""


class VisualEncoder(Protocol):
    version: str

    def encode(self, image: Image.Image) -> np.ndarray: ...


class _Ranking(NamedTuple):
    items: list[dict]
    truncated: bool
    candidates: int


class VisualSearchError(Exception):
    """An expected condition that can be presented without exposing local paths."""

    def __init__(self, status_code: int, detail: str, *, reference_pending: bool = False):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.reference_pending = reference_pending


class RegisteredPhotoPixels:
    """Share immutable decoded RGB pixels between the two search workers."""

    def __init__(self, max_bytes: int = 24 * 1024 * 1024):
        self._lock = threading.Lock()
        self._max_bytes = max_bytes
        self._size = 0
        self._cache = OrderedDict()
        self._decoding: dict[tuple, threading.Event] = {}

    def _release(self, key: tuple, claim: threading.Event | None) -> None:
        if claim is None:
            return
        with self._lock:
            if self._decoding.get(key) is claim:
                del self._decoding[key]
                claim.set()

    def _forget(self, key: tuple) -> None:
        previous = self._cache.pop(key, None)
        if previous is not None:
            self._size -= len(previous[2])

    @contextmanager
    def open(self, generation: int, path: str, source_hash: str, identity, on_unavailable=None):
        key = generation, path, source_hash, identity
        claim = None
        try:
            while self._max_bytes:
                with self._lock:
                    cached = self._cache.get(key)
                    waiter = self._decoding.get(key)
                    if cached is not None:
                        self._cache.move_to_end(key)
                    elif waiter is None:
                        claim = self._decoding[key] = threading.Event()
                        break
                if cached is not None:
                    verified, size, data = cached
                    if matches_file_identity(path, verified):
                        with Image.frombytes("RGB", size, data) as pixels:
                            yield pixels
                        if not matches_file_identity(path, verified):
                            raise RegisteredPhotoChanged(path)
                        return
                    with self._lock:
                        if self._cache.get(key) is cached:
                            self._forget(key)
                elif not waiter.wait(0.15):
                    # Release this photo's scheduler slot while a slow source
                    # read is already in flight in the other worker.
                    raise VisualSearchError(409, "Die Bildanalyse bereitet dieses Foto bereits vor.")
            try:
                source, before = open_registered_photo(path, source_hash, identity)
            except OSError as error:
                if on_unavailable is not None and not isinstance(error, RegisteredPhotoChanged):
                    try:
                        on_unavailable(path)
                    except Exception:
                        logger.debug("Could not report unavailable photo source", exc_info=True)
                raise
            verified = file_identity(before)
            with (
                source,
                _open_analysis_image(path, source) as image,
                _analysis_pixels(image, require_single_frame=False) as pixels,
            ):
                if file_identity(os.fstat(source.fileno())) != verified:
                    raise RegisteredPhotoChanged(path)
                if pixels.width * pixels.height * 3 <= self._max_bytes:
                    data = pixels.tobytes()
                    with self._lock:
                        self._forget(key)
                        while self._cache and self._size + len(data) > self._max_bytes:
                            self._forget(next(iter(self._cache)))
                        self._cache[key] = verified, pixels.size, data
                        self._size += len(data)
                self._release(key, claim)
                yield pixels
                if file_identity(os.fstat(source.fileno())) != verified:
                    raise RegisteredPhotoChanged(path)
        finally:
            self._release(key, claim)


@contextmanager
def _open_analysis_image(path, source) -> Iterator[Image.Image]:
    if Path(path).suffix.lower() in VIDEO_SUFFIXES:
        with VideoReader(source) as reader:
            frame = reader.frame_at(0)
        with Image.fromarray(frame.pixels) as image:
            yield image
    else:
        with Image.open(source) as image:
            yield image


@contextmanager
def _analysis_pixels(image: Image.Image, *, require_single_frame: bool = True) -> Iterator[Image.Image]:
    if min(image.size) <= 0 or image.width * image.height > MAX_IMAGE_PIXELS:
        raise VisualSearchError(422, "Das Bild hat eine zu hohe Auflösung für die visuelle Suche.")
    if require_single_frame and getattr(image, "n_frames", 1) != 1:
        raise VisualSearchError(422, "Wähle ein Bild mit einer einzelnen Aufnahme.")
    # JPEG decoders can reduce the image before allocating a full-size pixel
    # buffer. Transpose before final resizing to preserve the visible orientation.
    image.draft("RGB", (_IMAGE_EDGE, _IMAGE_EDGE))
    with ImageOps.exif_transpose(image) as oriented:
        oriented.thumbnail((_IMAGE_EDGE, _IMAGE_EDGE), Image.Resampling.BICUBIC)
        with oriented.convert("RGB") as pixels:
            yield pixels


def _normalized_vector(embedding: np.ndarray) -> np.ndarray:
    vector = np.asarray(embedding, dtype=np.float32).reshape(-1)
    if not vector.size or vector.size > _MAX_VECTOR_SIZE:
        raise RuntimeError("Visual encoder returned an unsupported vector dimension")
    norm = np.linalg.norm(vector)
    if not np.isfinite(norm) or norm <= 0:
        raise RuntimeError("Visual encoder returned an invalid embedding")
    return vector / norm


def _photo_fingerprint(pixels: Image.Image) -> bytes:
    """Keep enough full-frame structure to recover strongly compressed copies."""
    if min(pixels.size) < _FINGERPRINT_EDGE:
        return b""
    with pixels.resize((_FINGERPRINT_EDGE,) * 2, Image.Resampling.BOX) as reduced:
        with reduced.convert("L") as luminance:
            if np.asarray(luminance).std() < _MIN_VARIANT_CONTRAST:
                # Large flat fields can agree in color without depicting a photo variant.
                return b""
        with pixels.convert("L") as grayscale, grayscale.resize((_GRADIENT_EDGE,) * 2, Image.Resampling.BOX) as edges:
            grid = np.asarray(edges)
            horizontal = grid[:, 1:] > grid[:, :-1]
            vertical = grid[1:] > grid[:-1]
            gradient = np.packbits(np.concatenate((horizontal.ravel(), vertical.ravel())))
        aspect = round(1000 * log(pixels.width / pixels.height))
        return _FINGERPRINT_ASPECT.pack(aspect) + gradient.tobytes() + reduced.tobytes()


def _photo_variant_scores(fingerprints: list[bytes | None], query: bytes) -> np.ndarray:
    scores = np.zeros(len(fingerprints), dtype=np.float32)
    valid = [
        (position, data)
        for position, data in enumerate(fingerprints)
        if isinstance(data, bytes) and len(data) == _FINGERPRINT_DTYPE.itemsize
    ]
    if not valid:
        return scores
    positions, raw = zip(*valid)
    query_raster = np.frombuffer(query, dtype=_FINGERPRINT_DTYPE)[0]
    rasters = np.frombuffer(b"".join(raw), dtype=_FINGERPRINT_DTYPE)
    aspect_distance = np.abs(rasters["aspect"].astype(np.int32) - query_raster["aspect"])
    gradients = _BIT_COUNTS[np.bitwise_xor(rasters["gradient"], query_raster["gradient"])].sum(axis=1)
    candidates = (aspect_distance <= _MAX_ASPECT_DELTA) & (gradients <= _MAX_GRADIENT_DISTANCE)
    delta = np.subtract(rasters["pixels"][candidates], query_raster["pixels"], dtype=np.float32)
    mse = np.einsum("ij,ij->i", delta, delta) / query_raster["pixels"].size
    similar_rasters = (mse <= _MAX_VARIANT_RMSE**2) & (np.abs(delta).max(axis=1) <= _MAX_LOCAL_VARIANT_DELTA)
    spatial_distance = gradients[candidates][similar_rasters] + np.sqrt(mse[similar_rasters]) / (_MAX_VARIANT_RMSE + 1)
    scores[np.asarray(positions)[candidates][similar_rasters]] = 1 - spatial_distance / (_GRADIENT_BYTES * 8 + 1)
    return scores


@dataclass(frozen=True)
class PhotoSearchScope:
    selection: GeoPhotoSelection
    person_id: int | None = None
    person_names: tuple[str, ...] = ()

    def sql(self) -> tuple[str, list]:
        # The registered library and index queries use the table name as alias.
        where, params = photo_selection_sql(self.selection, alias="image", include_hidden=True)
        filters = [where]
        if self.person_id is not None:
            filters.append("""EXISTS (
                SELECT 1 FROM face f JOIN cluster c ON c.id = f.cluster_id
                WHERE f.image_id = image.id AND c.person_id = ? AND f.review_status = ?
            )""")
            params.extend((self.person_id, schema.FACE_REVIEW_STATUS_ACTIVE))
        if self.person_names:
            people_sql, people_params = active_photo_people_sql("image.id", self.person_names)
            filters.append(people_sql)
            params.extend(people_params)
        return " AND ".join(filters), params

    def sources(self) -> tuple[str, list, PhotoSearchScope]:
        """Start small scopes from their membership index before loading vectors."""
        if self.selection.album_id is not None:
            photos = "album_photo AS scoped CROSS JOIN image ON image.id = scoped.image_id AND scoped.album_id = ?"
            return photos, [self.selection.album_id], replace(self, selection=replace(self.selection, album_id=None))
        if self.selection.favorites_only:
            photos = "image_favorite AS scoped CROSS JOIN image ON image.id = scoped.image_id"
            return photos, [], replace(self, selection=replace(self.selection, favorites_only=False))
        if self.person_id is not None:
            photos = """
                (SELECT DISTINCT face.image_id FROM cluster JOIN face ON face.cluster_id = cluster.id
                 WHERE cluster.person_id = ? AND face.review_status = ?) AS scoped
                CROSS JOIN image ON image.id = scoped.image_id
            """
            return photos, [self.person_id, schema.FACE_REVIEW_STATUS_ACTIVE], replace(self, person_id=None)
        return "image", [], self


class VisualSearchService:
    """Index verified library photos without changing library rows or originals."""

    def __init__(
        self,
        data_root: Path,
        *,
        is_idle: Callable[[], bool],
        generation: Callable[[], int],
        model_loader: Callable[[], VisualEncoder],
        encoder_version: str | None = None,
        vector_dimensions: int | None = None,
        index_name: str = "visual-search",
        fingerprints: bool = True,
        parallelism: Callable[[], int] | None = None,
        work_slot: Callable[[], AbstractContextManager[bool]] | None = None,
        preparation_slot: Callable[[], AbstractContextManager[bool]] | None = None,
        can_scan: Callable[[], bool] | None = None,
        decoded_pixels: RegisteredPhotoPixels | None = None,
        on_unavailable: Callable[[str], None] | None = None,
        source_available: Callable[[str], bool] = lambda _path: True,
        warm_text_encoder: bool | None = None,
    ):
        self._data_root = Path(data_root)
        self._settings_path = self._data_root / f"{index_name}-settings.json"
        self._index_path = self._data_root / f"{index_name}.sqlite"
        self._index_name = index_name
        self._is_idle = is_idle
        self._can_scan = can_scan or is_idle
        self._generation = generation
        self._model_loader = model_loader
        self._known_version = encoder_version
        if vector_dimensions is not None and not 0 < vector_dimensions <= _MAX_VECTOR_SIZE:
            raise ValueError("Invalid visual encoder dimensions")
        self._vector_dimensions = vector_dimensions
        self._next_vector_audit = 0.0
        self._source_retries: tuple[int, frozenset[int]] | None = None
        self._source_roots: dict[str, tuple[int, int]] = {}
        self._storage_limited = False
        self._disk_checked = float("-inf")
        self._disk_ok = True
        self._fingerprints = fingerprints
        self._parallelism = parallelism
        self._work_slot = work_slot or (lambda: nullcontext(True))
        self._preparation_slot = preparation_slot or self._work_slot
        self._decoded_pixels = decoded_pixels or RegisteredPhotoPixels(max_bytes=0)
        self._on_unavailable = on_unavailable
        self._source_available = source_available
        self._lock = threading.RLock()
        self._inference_condition = threading.Condition()
        self._inferences = 0
        self._foreground_waiters = 0
        self._foreground_inference = False
        self._library_read_lock = threading.Lock()
        self._signal = threading.Event()
        self._stop = threading.Event()
        self._worker: threading.Thread | None = None
        self._encoder: VisualEncoder | None = None
        self._image_prepared = False
        self._text_prepared = False
        # Load the text tower ahead of the first search. Only the description
        # search needs it; that is the service that keeps no photo fingerprints.
        self._warm_text = (not fingerprints) if warm_text_encoder is None else warm_text_encoder
        self._vector_cache = VisualVectorCache()
        self._warm_key: tuple | None = None
        self._warming: threading.Thread | None = None
        self._enabled, self._paused = self._load_options()
        self._revision = 0
        self._text_vectors: OrderedDict[tuple[str, str], np.ndarray] = OrderedDict()
        self._text_results: OrderedDict[tuple, tuple[tuple, list[dict], dict]] = OrderedDict()
        self._readers = 0
        self._counts_loaded = False
        self._scan_generation: int | None = None
        self._priority: OrderedDict[int, tuple[int, int, object]] = OrderedDict()
        self._phase = "waiting"
        self._wave_active = False
        self._blocked_reason: str | None = None
        self._waiting_since = 0.0
        self._last_commit_at: int | None = None
        self._state = "paused" if self._paused else "pending"
        self._indexed = self._total = self._unavailable = 0

    def _load_options(self) -> tuple[bool, bool]:
        try:
            if self._settings_path.stat().st_size > 1024:
                return False, False
            options = json.loads(self._settings_path.read_text(encoding="utf-8"))
            if isinstance(options, dict):
                enabled = options.get("enabled") is True
                return enabled, enabled and options.get("paused") is True
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            logger.warning("Could not read visual search settings", exc_info=True)
        return False, False

    def _save_options(self, enabled: bool, paused: bool) -> None:
        self._data_root.mkdir(parents=True, exist_ok=True)
        path = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self._data_root, delete=False) as file:
                path = Path(file.name)
                json.dump({"enabled": enabled, "paused": paused}, file)
            path.replace(self._settings_path)
        finally:
            if path is not None:
                path.unlink(missing_ok=True)

    @property
    def enabled(self) -> bool:
        return self._enabled

    def background_pending(self) -> bool:
        """Check admission state without opening a SQLite status snapshot."""
        with self._lock:
            return self._enabled and not self._paused and (self._wave_active or self._state in {"pending", "indexing"})

    def status(self) -> dict:
        if self._enabled:
            # Refresh exposed status on a library switch even when indexing is paused.
            generation = self._generation()
            with self._lock:
                self._observe_generation(generation)
                self._load_paused_counts(generation)
        with self._lock:
            return {
                "enabled": self._enabled,
                "paused": self._paused,
                "state": "disabled" if not self._enabled else "paused" if self._paused else self._state,
                "indexed": self._indexed if self._enabled else 0,
                "total": self._total if self._enabled else 0,
                "unavailable": self._unavailable if self._enabled else 0,
                "limit": self._total if self._enabled else 0,
                "storage_limited": self._storage_limited if self._enabled else False,
                "encoder_version": (self._encoder.version if self._encoder else self._known_version)
                if self._enabled
                else None,
                "phase": self._phase if self._enabled and not self._paused else None,
                "blocked_reason": self._blocked_reason if self._enabled and not self._paused else None,
                "waiting_seconds": int(time.monotonic() - self._waiting_since)
                if self._enabled and not self._paused and self._blocked_reason
                else None,
                "last_commit_at": self._last_commit_at if self._enabled else None,
            }

    def _progress(self, phase: str, blocked_reason: str | None = None) -> None:
        with self._lock:
            self._phase = phase
            if self._blocked_reason != blocked_reason:
                self._blocked_reason = blocked_reason
                self._waiting_since = time.monotonic()

    def _observe_generation(self, generation: int) -> None:
        if self._scan_generation != generation:
            self._scan_generation = generation
            self._state = "pending"
            self._indexed = self._total = self._unavailable = 0
            self._counts_loaded = False
            self._last_commit_at = None
            self._next_vector_audit = 0.0
            self._priority.clear()
            self._progress("waiting")

    def _load_paused_counts(self, generation: int) -> None:
        if not self._enabled or not self._paused or self._counts_loaded:
            return
        version = self._known_version or (self._encoder.version if self._encoder else None)
        if version and self._index_path.is_file():
            try:
                with self._read_index((generation, self._revision)) as conn:
                    self._total = self._total_photos(conn)
                    self._indexed, self._unavailable = conn.execute(
                        f"""
                        SELECT count(entry.vector), count(entry.retry_after)
                        FROM visual.photo_vector entry JOIN image
                            ON image.id = entry.image_id AND image.content_hash = entry.content_hash
                        WHERE entry.encoder_version = ? AND {_CURRENT_PHOTO}
                        """,
                        (version,),
                    ).fetchone()
            except VisualSearchError:
                if self._index_path.is_file():
                    raise
        if not version or not self._index_path.is_file():
            with self.library_read(generation) as conn:
                self._total = self._total_photos(conn)
        self._counts_loaded = True

    def set_enabled(self, enabled: bool) -> dict:
        with self._lock:
            if self._enabled != enabled:
                self._save_options(enabled, False)
                self._enabled = enabled
                self._paused = False
                self._state = "pending"
                self._revision += 1
                self._priority.clear()
                with self._inference_condition:
                    if not enabled and not self._inferences:
                        self._encoder = None
                        self._image_prepared = self._text_prepared = False
                        self._vector_cache.clear()
                        self._warm_key = None
                    self._inference_condition.notify_all()
        self.wake()
        return self.status()

    def set_paused(self, paused: bool) -> dict:
        with self._lock:
            if self._enabled and self._paused != paused:
                self._save_options(True, paused)
                self._paused = paused
                self._state = "pending"
                self._revision += 1
                self._priority.clear()
        self.wake()
        return self.status()

    def clear_index(self) -> dict:
        # Refuse to remove an index in use. A photo currently being decoded
        # can finish independently, and its generation/revision check rejects it.
        with self._lock:
            if self._readers:
                raise VisualSearchError(409, "Die Suche verwendet den Index gerade. Versuche es erneut.")
            if self._enabled:
                self._save_options(True, True)
                self._paused = True
            self._revision += 1
            self._priority.clear()
            for suffix in ("", "-journal", "-wal", "-shm"):
                self._index_path.with_name(self._index_path.name + suffix).unlink(missing_ok=True)
            self._indexed = self._unavailable = 0
            self._last_commit_at = None
            self._state = "pending"
        self._vector_cache.clear()
        self._warm_key = None
        self._signal.set()
        return self.status()

    def wake(self) -> None:
        with self._lock:
            if self._enabled and not self._paused and (self._worker is None or not self._worker.is_alive()):
                self._stop.clear()
                self._worker = threading.Thread(target=self._run, name=f"{self._index_name}-index", daemon=True)
                self._worker.start()
            self._signal.set()

    def retry_unavailable(self, generation: int, image_ids: Collection[int]) -> None:
        """Queue a bounded retry for affected photos without doing database I/O."""
        wanted = {image_id for image_id in islice(image_ids, _MAX_SOURCE_RETRIES) if image_id > 0}
        if not wanted:
            return
        with self._lock:
            if (
                not self._enabled
                or self._paused
                or (self._scan_generation is not None and generation < self._scan_generation)
            ):
                return
            queued_generation, queued = self._source_retries or (generation, frozenset())
            if generation < queued_generation:
                return
            if generation != queued_generation:
                queued = frozenset()
            added = islice(wanted - queued, _MAX_SOURCE_RETRIES - len(queued))
            self._source_retries = generation, queued.union(added)
            self.wake()

    def retry_source(self, generation: int, root: str) -> None:
        """Queue a source cursor rather than truncating its photo IDs."""
        with self._lock:
            if not self._enabled or (self._scan_generation is not None and generation < self._scan_generation):
                return
            if root not in self._source_roots and len(self._source_roots) >= _MAX_RETRY_ROOTS:
                return
            self._source_roots[root] = (generation, 0)
            self.wake()

    def request_stop(self) -> None:
        with self._lock:
            if not self._stop.is_set():
                self._revision += 1
            self._stop.set()
            self._signal.set()

    def stop(self, timeout: float = 10) -> bool:
        self.request_stop()
        with self._lock:
            worker = self._worker
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=timeout)
        stopped = worker is None or not worker.is_alive()
        if stopped:
            with self._lock:
                if self._stop.is_set():
                    self._state = "pending"
        return stopped

    def _request_state(self) -> tuple[int, int]:
        with self._lock:
            if not self._enabled:
                raise VisualSearchError(409, "Aktiviere zuerst die visuelle Suche.")
            revision = self._revision
        generation = self._generation()
        with self._lock:
            self._observe_generation(generation)
        return generation, revision

    def _check_current(self, generation: int, revision: int) -> None:
        if not self._enabled or revision != self._revision or generation != self._generation():
            raise VisualSearchError(409, "Die visuelle Suche wurde geändert. Versuche es erneut.")

    @contextmanager
    def library_read(self, generation: int, revision: int | None = None) -> Iterator[sqlite3.Connection]:
        """Hold an active library connection only while reading SQLite rows."""
        if not self._library_read_lock.acquire(timeout=0.4):
            raise VisualSearchError(409, "Die Bildsuche ist gerade beschäftigt. Versuche es erneut.")
        try:
            if revision is not None:
                self._check_current(generation, revision)
            elif not self._enabled or generation != self._generation():
                raise VisualSearchError(409, "Die visuelle Suche wurde geändert. Versuche es erneut.")
            database_uri = Path(schema.DB_PATH).resolve().as_uri() + "?mode=ro"
            try:
                with closing(sqlite3.connect(database_uri, uri=True, timeout=0.3)) as conn:
                    conn.row_factory = sqlite3.Row
                    register_catalog_functions(conn)
                    conn.create_function("person_name_key", 1, normalize_person_name_key, deterministic=True)
                    yield conn
            except sqlite3.OperationalError as error:
                if sqlite_is_busy(error):
                    raise VisualSearchError(409, "Die Bildsuche ist gerade beschäftigt. Versuche es erneut.") from error
                raise
        finally:
            self._library_read_lock.release()

    def drain_library_reads(self, timeout: float = 10) -> bool:
        """Drain current reads after the caller has activated its restore gate."""
        if not self._library_read_lock.acquire(timeout=timeout):
            return False
        self._library_read_lock.release()
        return True

    def _worker_limit(self) -> int:
        return max(0, min(MAX_PHOTO_WORKERS, int(self._parallelism()))) if self._parallelism else 1

    @contextmanager
    def _inference(
        self, wait_seconds: float = 0, *, background: bool = False, text: bool = False
    ) -> Iterator[VisualEncoder]:
        limit = max(1, self._worker_limit())
        condition = self._inference_condition

        def available():
            return not self._enabled or (
                (text or self._inferences < limit)
                # Until the first caller has loaded the encoder, serialize initialization.
                and (self._encoder is not None or not self._inferences)
                and not self._foreground_inference
                and (not background or not self._foreground_waiters)
            )

        with condition:
            if not background:
                self._foreground_waiters += 1
            try:
                if not condition.wait_for(available, timeout=wait_seconds):
                    raise VisualSearchError(409, "Die Bildanalyse ist gerade beschäftigt. Versuche es erneut.")
            finally:
                if not background:
                    self._foreground_waiters -= 1
            if not self._enabled:
                raise VisualSearchError(409, "Aktiviere zuerst die visuelle Suche.")
            self._inferences += 1
            if not background:
                self._foreground_inference = True
            encoder = self._encoder
        try:
            if encoder is None:
                try:
                    encoder = self._model_loader()
                    if not isinstance(encoder.version, str) or not 1 <= len(encoder.version) <= 200:
                        raise ValueError("Invalid visual encoder version")
                    if self._known_version is not None and encoder.version != self._known_version:
                        raise ValueError("Visual encoder does not match the configured version")
                    with condition:
                        self._encoder = encoder
                        condition.notify_all()
                except VisualModelUnavailable as error:
                    raise VisualSearchError(503, str(error)) from error
                except Exception as error:
                    logger.debug("The visual encoder is unavailable", exc_info=True)
                    raise VisualSearchError(503, "Das Modell für die visuelle Suche ist nicht verfügbar.") from error
            yield encoder
        finally:
            with condition:
                self._inferences -= 1
                if not background:
                    self._foreground_inference = False
                if not self._enabled and not self._inferences:
                    self._encoder = None
                    self._image_prepared = self._text_prepared = False
                condition.notify_all()

    def _observe_dimensions(self, dimensions: int) -> None:
        with self._lock:
            if self._vector_dimensions is None:
                self._vector_dimensions = dimensions
                if self._indexed:
                    self._next_vector_audit = 0.0
                    self._signal.set()
            elif self._vector_dimensions != dimensions:
                raise RuntimeError("Visual encoder returned inconsistent vector dimensions")

    def _mark_vector_audit(self) -> None:
        with self._lock:
            self._next_vector_audit = 0.0
            self._last_commit_at = None
            self._priority.clear()
            self.wake()

    def _valid_vector_shape(self, vector) -> bool:
        if not isinstance(vector, bytes) or len(vector) % _INDEX_DTYPE.itemsize:
            return False
        dimensions = len(vector) // _INDEX_DTYPE.itemsize
        return 0 < dimensions <= _MAX_VECTOR_SIZE and (
            self._vector_dimensions is None or self._vector_dimensions == dimensions
        )

    @staticmethod
    def _valid_vector_values(vector: bytes) -> bool:
        values = np.frombuffer(vector, dtype=_INDEX_DTYPE).astype(np.float32)
        return 0.9 <= np.dot(values, values) <= 1.1

    @staticmethod
    def _corruption_error(error: sqlite3.DatabaseError) -> bool:
        code = getattr(error, "sqlite_errorcode", None)
        if code is not None:
            return code & 0xFF in (11, 26)  # SQLITE_CORRUPT, SQLITE_NOTADB
        detail = str(error).lower()
        return any(
            text in detail
            for text in ("database disk image is malformed", "file is not a database", "database corruption")
        )

    def _recover_index_if_invalid(self, request: tuple[int, int], error: sqlite3.DatabaseError) -> bool:
        if not self._corruption_error(error):
            return False
        with self._lock:
            self._check_current(*request)
            if self._readers:
                return False
            # An attached query can also report primary-library corruption.
            # Only a self-contained check of the sidecar may authorize moving it.
            index_paths = [
                self._index_path.with_name(self._index_path.name + suffix)
                for suffix in ("-journal", "-wal", "-shm", "")
            ]
            present = []
            for path in index_paths:
                try:
                    info = path.lstat()
                except FileNotFoundError:
                    continue
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_nlink != 1
                    or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                ):
                    return False
                present.append(path)
            if self._index_path not in present:
                return False
            try:
                uri = self._index_path.resolve().as_uri() + "?mode=ro"
                with closing(sqlite3.connect(uri, uri=True, timeout=0.3)) as conn:
                    damaged = conn.execute("PRAGMA quick_check(1)").fetchone() != ("ok",)
            except sqlite3.DatabaseError as diagnosis:
                damaged = self._corruption_error(diagnosis)
            if not damaged:
                return False
            self._check_current(*request)

            # Move only the owned derived index and its old SQLite sidecars.
            # Sidecars leave first so a new index can never pick up an old WAL.
            quarantine = Path(tempfile.mkdtemp(prefix=f"{self._index_name}-damaged-", dir=self._data_root))
            for path in present:
                os.replace(path, quarantine / path.name)
            self._revision += 1
            self._state = "pending"
            self._indexed = self._unavailable = 0
            self._counts_loaded = False
            self._next_vector_audit = 0.0
            self.wake()
            logger.warning("Moved damaged derived index %s to %s", self._index_name, quarantine)
            return True

    def _connect_index(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._index_path, timeout=0.3)
        conn.execute("PRAGMA wal_autocheckpoint = 32")
        return conn

    def _initialize_index(self) -> None:
        with closing(self._connect_index()) as conn, conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS photo_vector (
                    image_id INTEGER PRIMARY KEY,
                    content_hash TEXT NOT NULL,
                    encoder_version TEXT NOT NULL,
                    vector BLOB,
                    retry_after INTEGER
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS photo_vector_retry ON photo_vector(retry_after) WHERE retry_after IS NOT NULL"
            )
            conn.execute("""
                CREATE TABLE IF NOT EXISTS photo_index_checkpoint (
                    id INTEGER PRIMARY KEY CHECK(id = 1),
                    epoch TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    encoder_version TEXT NOT NULL
                )
            """)
            if self._fingerprints:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS photo_fingerprint (
                        image_id INTEGER PRIMARY KEY,
                        content_hash TEXT NOT NULL,
                        raster BLOB,
                        retry_after INTEGER
                    )
                """)

    @staticmethod
    def _has_fingerprints(conn: sqlite3.Connection) -> bool:
        return (
            conn.execute("""
            SELECT 1 FROM visual.sqlite_master WHERE type = 'table' AND name = 'photo_fingerprint'
        """).fetchone()
            is not None
        )

    @contextmanager
    def _read_index(self, request: tuple[int, int]) -> Iterator[sqlite3.Connection]:
        # A concurrent request can invalidate these results, but even on
        # Windows it must not unlink a database with a reader attached.
        with self._lock:
            self._check_current(*request)
            if not self._index_path.is_file():
                raise VisualSearchError(409, "Die Bildanalyse hat noch keinen Suchindex aufgebaut.")
            self._readers += 1
        failure = None
        try:
            with self.library_read(*request) as conn:
                index_uri = self._index_path.resolve().as_uri() + "?mode=ro"
                conn.execute("ATTACH DATABASE ? AS visual", (index_uri,))
                yield conn
        except sqlite3.DatabaseError as error:
            failure = error
        finally:
            with self._lock:
                self._readers -= 1
        if failure is not None:
            if self._recover_index_if_invalid(request, failure):
                raise VisualSearchError(409, "Der Suchindex wird neu aufgebaut.") from failure
            raise failure

    @staticmethod
    def _total_photos(conn: sqlite3.Connection) -> int:
        return conn.execute(f"SELECT count(*) FROM image WHERE {_CURRENT_PHOTO}").fetchone()[0]

    def _has_disk_space(self) -> bool:
        now = time.monotonic()
        if now - self._disk_checked >= 2:
            try:
                self._disk_ok = shutil.disk_usage(self._data_root).free >= _MIN_INDEX_DISK_BYTES
            except OSError:
                self._disk_ok = False
            self._disk_checked = now
        with self._lock:
            self._storage_limited = not self._disk_ok
            if not self._disk_ok:
                self._state = "partial" if self._indexed else "unavailable"
        return self._disk_ok

    def _reset_source_retries(self, affected) -> None:
        with closing(self._connect_index()) as conn, conn:
            conn.executemany(
                """
                UPDATE photo_vector SET retry_after = 0
                WHERE image_id = ? AND content_hash = ? AND vector IS NULL AND retry_after IS NOT NULL
            """,
                affected,
            )
            if self._fingerprints:
                conn.executemany(
                    """
                    UPDATE photo_fingerprint SET retry_after = 0
                    WHERE image_id = ? AND content_hash = ? AND raster IS NULL AND retry_after IS NOT NULL
                """,
                    affected,
                )

    def _drain_source_retries(self, request: tuple[int, int]) -> None:
        while self._wait_until_idle(request, maintenance=True):
            with self._lock:
                self._check_current(*request)
                roots = self._source_roots
                for stale in [root for root, (generation, _) in roots.items() if generation < request[0]]:
                    del roots[stale]
                root = next((root for root, (generation, _) in roots.items() if generation == request[0]), None)
                if root is None:
                    return
                target = roots[root]
            where, params = photo_source_scope(root)
            with self._read_index(request) as conn:
                affected = conn.execute(
                    f"""
                    SELECT image.id, image.content_hash
                    FROM visual.photo_vector entry JOIN image
                        ON image.id = entry.image_id AND image.content_hash = entry.content_hash
                    WHERE entry.image_id > ? AND {_CURRENT_PHOTO} AND {where}
                       AND (entry.retry_after IS NOT NULL
                            {
                        "OR EXISTS (SELECT 1 FROM visual.photo_fingerprint signature WHERE "
                        "signature.image_id = entry.image_id AND signature.content_hash = image.content_hash "
                        "AND signature.retry_after IS NOT NULL)"
                        if self._fingerprints
                        else ""
                    })
                    ORDER BY entry.image_id LIMIT ?
                """,
                    (target[1], *params, _MAX_SOURCE_RETRIES),
                ).fetchall()
            with self._lock:
                self._check_current(*request)
                if roots.get(root) is not target:
                    continue
                if affected:
                    self._reset_source_retries(affected)
                if len(affected) == _MAX_SOURCE_RETRIES:
                    roots[root] = (request[0], affected[-1][0])
                else:
                    del roots[root]

    def _reconcile_index(self, request: tuple[int, int], version: str, audit: bool) -> tuple[int, int]:
        last_id = 0
        indexed = unavailable = 0
        vector_bytes = (self._vector_dimensions or 0) * _INDEX_DTYPE.itemsize
        max_vector_bytes = _MAX_VECTOR_SIZE * _INDEX_DTYPE.itemsize
        while self._wait_until_idle(request, maintenance=True):
            previous_id = last_id
            with self._read_index(request) as conn:
                # Aggregate within the current page. A normal scan never copies
                # good vector rows into Python, even if an import wakes it.
                last, valid, retryable, stale_json = conn.execute(
                    f"""
                    WITH page AS MATERIALIZED (
                        SELECT entry.image_id, CASE
                            WHEN image.id IS NULL OR entry.encoder_version != ? THEN 0
                            WHEN entry.vector IS NULL AND typeof(entry.retry_after) = 'integer' THEN 1
                            WHEN typeof(entry.vector) = 'blob'
                                AND length(entry.vector) BETWEEN 1 AND ?
                                AND length(entry.vector) % ? = 0
                                AND (? = 0 OR length(entry.vector) = ?) THEN 2
                            ELSE 0 END AS state
                        FROM visual.photo_vector entry LEFT JOIN image
                            ON image.id = entry.image_id AND image.content_hash = entry.content_hash AND {_CURRENT_PHOTO}
                        WHERE entry.image_id > ? ORDER BY entry.image_id LIMIT ?
                    )
                    SELECT max(image_id), count(*) FILTER (WHERE state = 2), count(*) FILTER (WHERE state = 1),
                           json_group_array(image_id) FILTER (WHERE state = 0)
                    FROM page
                """,
                    (
                        version,
                        max_vector_bytes,
                        _INDEX_DTYPE.itemsize,
                        vector_bytes,
                        vector_bytes,
                        previous_id,
                        _INDEX_CHECK_BATCH,
                    ),
                ).fetchone()
                if last is None:
                    break
                last_id = last
                stale = set(json.loads(stale_json))
                vectors = (
                    conn.execute(
                        """
                    SELECT image_id, vector FROM visual.photo_vector
                    WHERE image_id > ? AND image_id <= ? AND typeof(vector) = 'blob' AND length(vector) <= ?
                """,
                        (previous_id, last_id, max_vector_bytes),
                    ).fetchall()
                    if audit
                    else ()
                )
                fingerprint_cleanup = self._fingerprints and (
                    bool(stale)
                    or conn.execute(
                        f"""
                    SELECT 1 FROM visual.photo_fingerprint AS signature
                    WHERE image_id > ? AND image_id <= ? AND
                        ({_INVALID_FINGERPRINT.format(vectors="visual.photo_vector")})
                    LIMIT 1
                """,
                        (previous_id, last_id, _FINGERPRINT_DTYPE.itemsize),
                    ).fetchone()
                    is not None
                )
            for image_id, vector in vectors:
                if image_id not in stale and not self._valid_vector_values(vector):
                    stale.add(image_id)
                    valid -= 1
            indexed += valid
            unavailable += retryable
            if stale or fingerprint_cleanup:
                with self._lock:
                    self._check_current(*request)
                    with closing(self._connect_index()) as conn, conn:
                        if stale:
                            conn.execute(
                                "DELETE FROM photo_vector WHERE image_id IN (SELECT value FROM json_each(?))",
                                (json.dumps(list(stale)),),
                            )
                        if self._fingerprints:
                            conn.execute(
                                f"""
                                DELETE FROM photo_fingerprint AS signature
                                WHERE image_id > ? AND image_id <= ? AND
                                    ({_INVALID_FINGERPRINT.format(vectors="photo_vector")})
                            """,
                                (previous_id, last_id, _FINGERPRINT_DTYPE.itemsize),
                            )
        if self._fingerprints:
            self._remove_orphan_fingerprints(request, last_id)
        return indexed, unavailable

    def _remove_orphan_fingerprints(self, request: tuple[int, int], after_id: int) -> None:
        while self._wait_until_idle(request):
            with self._read_index(request) as conn:
                results = conn.execute(
                    """
                    SELECT image_id FROM visual.photo_fingerprint
                    WHERE image_id > ? ORDER BY image_id LIMIT ?
                """,
                    (after_id, _INDEX_CHECK_BATCH),
                ).fetchall()
            if not results:
                return
            last_id = results[-1][0]
            with self._lock:
                self._check_current(*request)
                with closing(self._connect_index()) as conn, conn:
                    conn.execute(
                        """
                        DELETE FROM photo_fingerprint WHERE image_id > ? AND image_id <= ?
                    """,
                        (after_id, last_id),
                    )
            after_id = last_id

    def _initialize_cycle(self, request: tuple[int, int]) -> None:
        with self._lock:
            self._check_current(*request)
            try:
                self._initialize_index()
            except sqlite3.DatabaseError as error:
                if self._recover_index_if_invalid(request, error):
                    raise VisualSearchError(409, "Der Suchindex wird neu aufgebaut.") from error
                raise

    def _start_scan(self, request: tuple[int, int], version: str) -> tuple[int, tuple[str, int, int] | None]:
        audit = time.monotonic() >= self._next_vector_audit
        with self._read_index(request) as conn:
            conn.execute("BEGIN")
            observed = read_state(conn)
            total, max_id = conn.execute(f"""
                SELECT count(*), coalesce(max(id), 0) FROM image WHERE {_CURRENT_PHOTO}
            """).fetchone()
            existing = conn.execute("SELECT 1 FROM visual.photo_vector LIMIT 1").fetchone() is not None
        with self._lock:
            self._check_current(*request)
            self._total = total
        self._progress("reconciling")
        indexed, unavailable = self._reconcile_index(request, version, audit) if existing else (0, 0)
        with self._lock:
            self._check_current(*request)
            if audit:
                self._next_vector_audit = time.monotonic() + _VECTOR_AUDIT_SECONDS
            self._total = total
            self._indexed = indexed
            self._unavailable = unavailable
            self._counts_loaded = True
            self._state = self._coverage_state_locked()
        return max_id, observed

    def _retry_reported_locations(self, request: tuple[int, int]) -> None:
        self._drain_source_retries(request)
        with self._lock:
            retry = self._source_retries
        if retry is None or retry[0] != request[0]:
            return
        with self.library_read(*request) as conn:
            affected = conn.execute(
                f"""
                SELECT id, content_hash FROM image WHERE id IN (SELECT value FROM json_each(?)) AND {_CURRENT_PHOTO}
            """,
                (json.dumps(list(retry[1])),),
            ).fetchall()
        with self._lock:
            self._check_current(*request)
            if affected:
                self._reset_source_retries(affected)
            if self._source_retries is retry:
                self._source_retries = None

    @staticmethod
    def _write_checkpoint(conn: sqlite3.Connection, epoch: str, seq: int, version: str) -> None:
        conn.execute(
            """
            INSERT INTO photo_index_checkpoint VALUES (1, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET epoch=excluded.epoch, seq=excluded.seq,
                encoder_version=excluded.encoder_version
        """,
            (epoch, seq, version),
        )

    def _checkpoint(self, request: tuple[int, int], version: str) -> tuple[str, int, int] | None:
        with self._read_index(request) as conn:
            conn.execute("BEGIN")
            journal = read_state(conn)
            saved = conn.execute(
                "SELECT epoch, seq FROM visual.photo_index_checkpoint WHERE encoder_version = ?", (version,)
            ).fetchone()
        if journal is None or saved is None or saved[0] != journal[0] or not journal[1] <= saved[1] <= journal[2]:
            return None
        return (journal[0], saved[1], journal[2])

    def _changes_page(self, request: tuple[int, int], epoch: str, cursor: int, upper: int, version: str):
        with self._read_index(request) as conn:
            conn.execute("BEGIN")
            state = read_state(conn)
            if state is None or epoch != state[0] or not state[1] <= cursor <= upper <= state[2]:
                return None
            changes = read_changes(conn, cursor, upper, _BATCH_SIZE)
            if not changes or changes[0][0] != cursor + 1 or changes[-1][0] != cursor + len(changes):
                return None
            ids = json.dumps(sorted({image_id for _, image_id in changes}))
            rows = conn.execute(
                f"""
                SELECT affected.value, image.content_hash, entry.content_hash, entry.encoder_version,
                       entry.vector IS NOT NULL, entry.retry_after IS NOT NULL
                FROM json_each(?) affected LEFT JOIN image ON image.id = affected.value AND {_CURRENT_PHOTO}
                LEFT JOIN visual.photo_vector entry ON entry.image_id = affected.value
            """,
                (ids,),
            ).fetchall()
        stale, pending = [], []
        for image_id, content_hash, old_hash, old_version, indexed, unavailable in rows:
            current = content_hash is not None and old_hash == content_hash and old_version == version
            if not current and old_version is not None:
                stale.append(image_id)
            if content_hash is not None and not (current and indexed):
                pending.append((image_id, content_hash, current and unavailable))
        return changes[-1][0], stale, pending

    def _resume_changes(self, request, version, checkpoint, executor):
        epoch, cursor, upper = checkpoint
        if cursor < upper:
            self._refresh_counts(request, version)
        while cursor < upper:
            if not self._wait_until_idle(request):
                return False
            if not self._run_priority(executor, version, request):
                return False
            page = self._changes_page(request, epoch, cursor, upper, version)
            if page is None:
                with self._lock:
                    self._check_current(*request)
                    with closing(self._connect_index()) as conn, conn:
                        conn.execute("DELETE FROM photo_index_checkpoint")
                    self._next_vector_audit = 0.0
                return self._full_scan(executor, version, request)
            next_seq, stale, pending = page
            if stale:
                with self._lock:
                    self._check_current(*request)
                    with closing(self._connect_index()) as conn, conn:
                        ids = json.dumps(stale)
                        conn.execute(
                            "DELETE FROM photo_vector WHERE image_id IN (SELECT value FROM json_each(?))", (ids,)
                        )
                        if self._fingerprints:
                            conn.execute(
                                "DELETE FROM photo_fingerprint WHERE image_id IN (SELECT value FROM json_each(?))",
                                (ids,),
                            )
            if pending and not self._run_pending(executor, pending, version, request):
                return False
            # Every prior write is committed and replay-safe before moving the checkpoint.
            with self._lock:
                self._check_current(*request)
                with closing(self._connect_index()) as conn, conn:
                    self._write_checkpoint(conn, epoch, next_seq, version)
            cursor = next_seq
        if checkpoint[1] != upper:
            self._refresh_counts(request, version)
        return True

    def _refresh_counts(self, request, version):
        with self._read_index(request) as conn:
            total, indexed, unavailable = conn.execute(
                f"""
                SELECT count(*), count(entry.vector), count(entry.retry_after)
                FROM image LEFT JOIN visual.photo_vector entry ON entry.image_id = image.id
                    AND entry.content_hash = image.content_hash AND entry.encoder_version = ?
                WHERE {_CURRENT_PHOTO}
            """,
                (version,),
            ).fetchone()
        with self._lock:
            self._check_current(*request)
            self._total, self._indexed, self._unavailable = total, indexed, unavailable
            self._counts_loaded = True

    def _pending_retries(self, request, version):
        with self._read_index(request) as conn:
            return conn.execute(
                f"""
                SELECT image.id, image.content_hash, 1 FROM visual.photo_vector entry
                JOIN image ON entry.image_id = image.id AND entry.content_hash = image.content_hash
                WHERE entry.retry_after <= ? AND entry.encoder_version = ? AND {_CURRENT_PHOTO}
                ORDER BY entry.retry_after LIMIT ?
            """,
                (int(time.time()), version, _BATCH_SIZE),
            ).fetchall()

    def _coverage_state_locked(self) -> str:
        if self._storage_limited:
            return "partial" if self._indexed else "unavailable"
        return "ready" if self._indexed >= self._total else "indexing"

    def _pending(self, request: tuple[int, int], version: str, after_id: int, max_id: int):
        with self._read_index(request) as conn:
            return conn.execute(
                f"""
                SELECT image.id, image.content_hash, entry.retry_after IS NOT NULL
                FROM image LEFT JOIN visual.photo_vector entry ON entry.image_id = image.id
                    AND entry.content_hash = image.content_hash AND entry.encoder_version = ?
                WHERE image.id > ? AND image.id <= ? AND {_CURRENT_PHOTO}
                    AND (entry.image_id IS NULL OR entry.retry_after <= ?)
                ORDER BY image.id LIMIT ?
                """,
                (version, after_id, max_id, int(time.time()), _BATCH_SIZE),
            ).fetchall()

    def _request_reference(self, image_id: int, request: tuple[int, int]) -> bool:
        with self._lock:
            self._check_current(*request)
            if self._paused or self._stop.is_set():
                return False
            if image_id not in self._priority and len(self._priority) >= _MAX_PRIORITY_PHOTOS:
                self._priority.popitem(last=False)
            self._priority[image_id] = (*request, object())
            self._priority.move_to_end(image_id)
            self.wake()
            return True

    def _run_priority(self, executor, version, request) -> bool:
        with self._lock:
            priority = dict(
                islice(
                    ((key, owner) for key, owner in reversed(self._priority.items()) if owner[:2] == request),
                    _BATCH_SIZE,
                )
            )
        if not priority:
            return True
        with self._read_index(request) as conn:
            pending = conn.execute(
                f"""
                SELECT image.id, image.content_hash, entry.retry_after IS NOT NULL
                FROM json_each(?) request_photo JOIN image ON image.id = request_photo.value
                LEFT JOIN visual.photo_vector entry ON entry.image_id = image.id
                    AND entry.content_hash = image.content_hash AND entry.encoder_version = ?
                WHERE {_CURRENT_PHOTO} AND (entry.image_id IS NULL OR entry.retry_after <= ?)
                ORDER BY request_photo.key
            """,
                (json.dumps(list(priority)), version, int(time.time())),
            ).fetchall()
        if pending and not self._run_pending(executor, pending, version, request):
            return False
        with self._lock:
            self._check_current(*request)
            for image_id, owner in priority.items():
                if self._priority.get(image_id) is owner:
                    del self._priority[image_id]
        return True

    def _registered_features(
        self, image_id: int, content_hash: str, request: tuple[int, int], encoder: VisualEncoder | None = None
    ) -> tuple[bytes | None, bytes | None] | None:
        with self.library_read(*request) as conn:
            locations = conn.execute(
                """
                SELECT location.path, COALESCE(location.content_hash, image.content_hash),
                       location.file_device, location.file_inode, location.file_size,
                       location.modified_at_ns, location.file_changed_at_ns
                FROM image_location location JOIN image ON image.id = location.image_id
                WHERE image.id = ? AND image.content_hash = ?
                ORDER BY location.path
                """,
                (image_id, content_hash),
            ).fetchall()
        for path, source_hash, *identity in locations:
            if not self._source_available(path):
                continue
            try:
                with self._decoded_pixels.open(
                    request[0], path, source_hash, tuple(identity), self._on_unavailable
                ) as pixels:
                    fingerprint = _photo_fingerprint(pixels) if self._fingerprints else None
                    vector = None
                    if encoder is not None:
                        try:
                            embedding = _normalized_vector(encoder.encode(pixels))
                            self._observe_dimensions(embedding.size)
                            vector = embedding.astype(_INDEX_DTYPE).tobytes()
                        except SemanticModelBusy as error:
                            raise VisualSearchError(409, str(error)) from error
                        except Exception as error:
                            logger.debug("The visual image encoder is unavailable", exc_info=True)
                            raise VisualSearchError(
                                503, "Das Modell für die Bildanalyse ist nicht verfügbar."
                            ) from error
                return vector, fingerprint
            except (OSError, ValueError, Image.DecompressionBombError, VisualSearchError) as error:
                if isinstance(error, VisualSearchError) and error.status_code != 422:
                    raise
                logger.debug("Could not index a registered photograph", exc_info=True)
        return None

    def _photo_is_current(self, image_id: int, content_hash: str, request: tuple[int, int]) -> bool:
        with self.library_read(*request) as conn:
            return (
                conn.execute(
                    f"SELECT 1 FROM image WHERE id = ? AND image.content_hash = ? AND {_CURRENT_PHOTO}",
                    (image_id, content_hash),
                ).fetchone()
                is not None
            )

    @staticmethod
    def _write_fingerprint(conn: sqlite3.Connection, image_id: int, content_hash: str, raster: bytes | None) -> None:
        conn.execute(
            """
            INSERT INTO photo_fingerprint(image_id, content_hash, raster, retry_after)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(image_id) DO UPDATE SET content_hash=excluded.content_hash,
                raster=excluded.raster, retry_after=excluded.retry_after
            """,
            (image_id, content_hash, raster, None if raster is not None else int(time.time()) + _RETRY_SECONDS),
        )

    def _save_vector(
        self,
        image_id: int,
        content_hash: str,
        version: str,
        features: tuple[bytes | None, bytes | None] | None,
        was_unavailable: bool,
        request: tuple[int, int],
    ) -> None:
        self._save_vectors(((image_id, content_hash, was_unavailable, features),), version, request)

    def _save_vectors(self, results, version: str, request: tuple[int, int]) -> None:
        if not results:
            return
        identifiers = json.dumps([image_id for image_id, *_ in results])
        with self.library_read(*request) as conn:
            current = dict(
                conn.execute(
                    f"""
                SELECT id, content_hash FROM image
                WHERE id IN (SELECT value FROM json_each(?)) AND {_CURRENT_PHOTO}
            """,
                    (identifiers,),
                )
            )
        saved = 0
        unavailable_delta = 0
        vector_rows, fingerprints = [], []
        retry_after = int(time.time()) + _RETRY_SECONDS
        for image_id, content_hash, was_unavailable, features in results:
            if current.get(image_id) != content_hash:
                continue
            vector, fingerprint = features if features is not None else (None, None)
            vector_rows.append((image_id, content_hash, version, vector, None if vector is not None else retry_after))
            if self._fingerprints and features is not None:
                fingerprints.append((image_id, content_hash, fingerprint))
            saved += vector is not None
            unavailable_delta += int(vector is None) - int(was_unavailable)
        if not vector_rows:
            return
        with self._lock:
            self._check_current(*request)
            with closing(self._connect_index()) as conn, conn:
                conn.executemany(
                    """
                    INSERT INTO photo_vector(image_id, content_hash, encoder_version, vector, retry_after)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(image_id) DO UPDATE SET content_hash=excluded.content_hash,
                        encoder_version=excluded.encoder_version, vector=excluded.vector,
                        retry_after=excluded.retry_after
                    """,
                    vector_rows,
                )
                for image_id, content_hash, fingerprint in fingerprints:
                    self._write_fingerprint(conn, image_id, content_hash, fingerprint)
                self._check_current(*request)
            self._indexed += saved
            self._unavailable = max(0, self._unavailable + unavailable_delta)
            if saved:
                self._last_commit_at = int(time.time())
            self._state = "indexing"

    def _backfill_fingerprints(self, request: tuple[int, int], version: str, max_id: int) -> None:
        """Extend older indexes in the background without rerunning the encoder."""
        last_id = 0
        while self._backfill_can_continue():
            with self._read_index(request) as conn:
                pending = conn.execute(
                    f"""
                    SELECT image.id, image.content_hash
                    FROM visual.photo_vector entry JOIN image
                        ON entry.image_id = image.id AND entry.content_hash = image.content_hash
                    {_FINGERPRINT_JOIN}
                    WHERE image.id > ? AND image.id <= ? AND {_CURRENT_PHOTO}
                        AND entry.encoder_version = ? AND entry.vector IS NOT NULL
                        AND (signature.image_id IS NULL OR signature.retry_after <= ?)
                    ORDER BY image.id LIMIT ?
                    """,
                    (last_id, max_id, version, int(time.time()), _BATCH_SIZE),
                ).fetchall()
            if not pending:
                return
            for image_id, content_hash in pending:
                if not self._backfill_can_continue():
                    return
                with self._work_slot() as granted:
                    if not granted:
                        return
                    features = self._registered_features(image_id, content_hash, request)
                if self._photo_is_current(image_id, content_hash, request):
                    with self._lock:
                        self._check_current(*request)
                        with closing(self._connect_index()) as conn, conn:
                            self._write_fingerprint(conn, image_id, content_hash, features[1] if features else None)
                last_id = image_id
                self._stop.wait(0.015)

    def _backfill_can_continue(self) -> bool:
        return not self._stop.is_set() and not self._signal.is_set() and self._is_idle()

    def _wait_until_idle(self, request: tuple[int, int], *, maintenance: bool = False) -> bool:
        eligible = self._can_scan if maintenance else self._is_idle
        while not self._stop.is_set():
            self._check_current(*request)
            if eligible():
                with self._lock:
                    self._check_current(*request)
                    self._state = "indexing" if self._counts_loaded else "pending"
                return True
            with self._lock:
                self._state = "pending"
                self._progress("waiting", "waiting_for_library")
            self._signal.wait(_IDLE_RETRY_SECONDS)
            self._signal.clear()
        return False

    def _encode_pending(self, request: tuple[int, int], image_id: int, content_hash: str):
        self._check_current(*request)
        with self._work_slot() as granted:
            if not granted or self._stop.is_set() or not self._is_idle():
                return _DEFERRED
            try:
                with self._inference(background=True) as encoder:
                    self._check_current(*request)
                    return self._registered_features(image_id, content_hash, request, encoder)
            except VisualSearchError as error:
                if error.status_code != 409:
                    raise
                self._check_current(*request)
                return _DEFERRED

    def _index_batch(self, executor: ThreadPoolExecutor, pending, version: str, request: tuple[int, int]) -> bool:
        # A scan owns the batch until every photo was either committed or the
        # request expired. Only this coordinator writes the index and its counts.
        waiting = deque(pending)
        in_flight = {}
        deferred = deque()
        buffered = []
        buffered_since = 0.0
        while waiting or in_flight or deferred:
            if self._stop.is_set():
                return False
            if not in_flight:
                if buffered and not self._is_idle():
                    self._save_vectors(buffered, version, request)
                    buffered.clear()
                if not self._wait_until_idle(request):
                    return False
            limit = self._worker_limit()
            while waiting and len(in_flight) < limit and self._is_idle():
                photo = waiting.popleft()
                in_flight[executor.submit(self._encode_pending, request, photo[0], photo[1])] = photo
            if not in_flight:
                # Foreground work or another index can temporarily take every slot.
                self._save_vectors(buffered, version, request)
                buffered.clear()
                self._progress("waiting", "waiting_for_capacity")
                self._stop.wait(0.1)
                waiting.extend(deferred)
                deferred.clear()
                continue
            completed, _ = wait(in_flight, timeout=_COMMIT_INTERVAL_SECONDS, return_when=FIRST_COMPLETED)
            for future in completed:
                photo = in_flight.pop(future)
                features = future.result()
                if features is _DEFERRED:
                    deferred.append(photo)
                    continue
                self._progress("indexing")
                if not buffered:
                    buffered_since = time.monotonic()
                buffered.append((*photo, features))
            if len(buffered) >= _BATCH_SIZE or (
                buffered and time.monotonic() - buffered_since >= _COMMIT_INTERVAL_SECONDS
            ):
                self._save_vectors(buffered, version, request)
                buffered.clear()
        self._save_vectors(buffered, version, request)
        return True

    def _index_cycle(self) -> None:
        request = self._request_state()
        if not self._has_disk_space():
            self._progress("waiting", "storage")
            return
        if self._known_version is None and self._encoder is None:
            if not self._prepare_background_model(request):
                return
        version = self._encoder_version()
        self._initialize_cycle(request)
        checkpoint = self._checkpoint(request, version)
        audit_due = time.monotonic() >= self._next_vector_audit
        full_scan = checkpoint is None or (audit_due and (not self._counts_loaded or self._can_scan()))
        workers = MAX_PHOTO_WORKERS if self._parallelism else 1
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix=f"{self._index_name}-encode") as executor:
            if not self._run_priority(executor, version, request):
                return
            self._retry_reported_locations(request)
            if full_scan:
                if not self._full_scan(executor, version, request):
                    return
            elif checkpoint is not None:
                if not self._resume_changes(request, version, checkpoint, executor):
                    return
                while True:
                    if not self._run_priority(executor, version, request):
                        return
                    pending = self._pending_retries(request, version)
                    if not pending:
                        break
                    if not self._run_pending(executor, pending, version, request):
                        return
            with self._lock:
                self._check_current(*request)
                incomplete = self._indexed < self._total
                self._state = "partial" if incomplete else "ready"
                self._progress(
                    "waiting" if incomplete else "ready", "sources" if incomplete and self._unavailable else None
                )

    def _full_scan(self, executor, version, request) -> bool:
        max_id, observed = self._start_scan(request, version)
        last_id = 0
        while self._wait_until_idle(request):
            if not self._has_disk_space():
                self._progress("waiting", "storage")
                return False
            if not self._run_priority(executor, version, request):
                return False
            pending = self._pending(request, version, last_id, max_id)
            if not pending:
                if observed is not None:
                    with self._lock:
                        self._check_current(*request)
                        with closing(self._connect_index()) as conn, conn:
                            self._write_checkpoint(conn, observed[0], observed[2], version)
                if self._fingerprints and self._backfill_can_continue():
                    self._progress("fingerprints")
                    self._backfill_fingerprints(request, version, max_id)
                return True
            if not self._run_pending(executor, pending, version, request):
                return False
            last_id = pending[-1][0]
        return False

    def _run_pending(self, executor, pending, version, request) -> bool:
        if not self._has_disk_space():
            self._progress("waiting", "storage")
            return False
        # A cold tower needs a separate memory reservation. Warm encoders can
        # continue from photo slots under the scheduler's bounded read overlap.
        if not self._image_prepared and not self._prepare_background_model(request):
            return False
        return self._index_batch(executor, pending, version, request)

    def _prepare_background_model(self, request: tuple[int, int]) -> bool:
        while self._wait_until_idle(request, maintenance=True):
            self._progress("preparing")
            try:
                with self._preparation_slot() as granted:
                    if granted:
                        with self._inference(background=True) as encoder:
                            prepare_image = getattr(encoder, "prepare_image", None)
                            if callable(prepare_image):
                                prepare_image()
                            self._check_current(*request)
                            self._image_prepared = True
                            return True
                    self._progress("waiting", "waiting_for_capacity")
            except SemanticModelBusy:
                self._progress("waiting", "model_memory")
            except VisualSearchError as error:
                if error.status_code != 409:
                    raise
            except Exception as error:
                raise VisualSearchError(503, "Das Modell für die Bildanalyse ist nicht verfügbar.") from error
            self._stop.wait(_IDLE_RETRY_SECONDS)
        return False

    def _warm_text_model(self) -> None:
        """Load the text tower once in the background so the first search does not wait for it.

        Runs in the index worker's idle turn behind the preparation slot and
        never raises: without the warm-up the first search loads it as before.
        """
        if not self._warm_text or self._text_prepared or not self._enabled or self._paused:
            return
        try:
            with self._preparation_slot() as granted:
                if not granted:
                    return
                with self._inference(background=True) as encoder:
                    prepare_text = getattr(encoder, "prepare_text", None)
                    if callable(prepare_text):
                        prepare_text()
            self._text_prepared = True
        except Exception:
            logger.debug("Could not prepare the text encoder in the background", exc_info=True)

    def _run(self) -> None:
        try:
            while not self._stop.is_set():
                with self._lock:
                    self._signal.clear()
                    if self._stop.is_set() or not self._enabled or self._paused:
                        self._worker = None
                        return
                wait = _SCAN_INTERVAL_SECONDS
                try:
                    if self._is_idle():
                        with self._lock:
                            self._wave_active = True
                        self._warm_text_model()
                        self._index_cycle()
                        # A wave changes the index; prime the matrix for its final state.
                        self._warm_vectors()
                    else:
                        wait = _IDLE_RETRY_SECONDS
                except VisualSearchError as error:
                    if error.status_code == 503:
                        with self._lock:
                            self._state = "unavailable"
                            self._progress("waiting", "model")
                    elif error.status_code == 409:
                        wait = 0.35
                except Exception:
                    # Restore gates can temporarily reject generation reads.
                    # The next idle iteration uses the current library again.
                    logger.debug("Visual index work deferred", exc_info=True)
                finally:
                    with self._lock:
                        self._wave_active = False
                with self._lock:
                    if self._source_roots and not self._storage_limited:
                        wait = min(wait, _IDLE_RETRY_SECONDS)
                    if self._priority and not self._storage_limited and self._state != "unavailable":
                        wait = min(wait, 0.35)
                self._signal.wait(wait)
        finally:
            with self._lock:
                if self._worker is threading.current_thread():
                    self._worker = None

    def _encoder_version(self) -> str:
        # Ranking stored vectors does not contend with background encoding once
        # the model is loaded. On startup, validate the stored model version.
        if self._known_version:
            return self._known_version
        if self._encoder is not None:
            return self._encoder.version
        with self._inference() as encoder:
            return encoder.version

    @staticmethod
    @contextmanager
    def _ranking_budget(conn: sqlite3.Connection):
        deadline = time.monotonic() + _MAX_RANK_SECONDS
        conn.set_progress_handler(lambda: int(time.monotonic() >= deadline), 4096)
        try:
            yield deadline
        except sqlite3.OperationalError as error:
            if (
                getattr(error, "sqlite_errorcode", None) == getattr(sqlite3, "SQLITE_INTERRUPT", 9)
                or str(error).lower() == "interrupted"
            ):
                raise VisualSearchError(503, "Die Suche dauert zu lange. Grenze den Suchbereich ein.") from error
            raise
        finally:
            conn.set_progress_handler(None, 0)

    def _rank(
        self,
        conn: sqlite3.Connection,
        query: np.ndarray,
        version: str,
        limit: int,
        eligible_ids: Collection[int] | PhotoSearchScope | None,
        source_id: int | None = None,
        *,
        fingerprint: bytes | None = None,
        request: tuple[int, int] | None = None,
    ) -> _Ranking:
        with self._ranking_budget(conn) as deadline:
            ranking = self._rank_in_memory(
                conn,
                query,
                version,
                limit,
                eligible_ids,
                source_id,
                fingerprint=fingerprint,
                request=request,
                deadline=deadline,
            )
            if ranking is not None:
                return ranking
            return self._rank_batches(
                conn,
                query,
                version,
                limit,
                eligible_ids,
                source_id,
                fingerprint=fingerprint,
                request=request,
                deadline=deadline,
            )

    def _cached_matrix(
        self, conn: sqlite3.Connection, version: str, size: int, check: Callable[[], None] = lambda: None
    ) -> VectorMatrix | None:
        """Return the vector matrix of the current index, loading it once; ``None`` when too large.

        The key holds the index and library file stamps, so any change to
        either one makes the next call load again instead of serving old vectors.
        """

        def load(max_bytes: int):
            row_bytes = size * _INDEX_DTYPE.itemsize
            rows = conn.execute(
                f"""
                SELECT image.id, CASE WHEN typeof(entry.vector) = 'blob' AND length(entry.vector) = {row_bytes}
                                      THEN entry.vector END
                FROM visual.photo_vector entry JOIN image
                    ON image.id = entry.image_id AND image.content_hash = entry.content_hash
                WHERE entry.encoder_version = ? AND entry.vector IS NOT NULL AND {_CURRENT_PHOTO}
                """,
                (version,),
            )
            return build_matrix(
                (row for batch in iter(lambda: rows.fetchmany(2048), []) for row in batch),
                size,
                _INDEX_DTYPE,
                max_bytes=max_bytes,
                check=check,
            )

        key = (self._search_signature(), version, size)
        matrix = self._vector_cache.matrix(key, load)
        self._warm_key = key
        return matrix

    def _warm_vectors(self) -> None:
        """Load the vector matrix of the current index so the first search ranks from memory.

        Skipped without a description-search service, while disabled or paused,
        without a usable index, or when the matrix would exceed the memory
        budget (the cache then keeps answering "too large"). Never raises.
        """
        if not self._warm_text or not self._enabled or self._paused:
            return
        try:
            version = self._known_version or (self._encoder.version if self._encoder else None)
            size = self._vector_dimensions
            if not version or not size or not self._index_path.is_file() or not self._indexed:
                return
            if self._warm_key == (self._search_signature(), version, size):
                return
            with self._preparation_slot() as granted:
                if not granted:
                    return
                request = self._request_state()
                with self._read_index(request) as conn:
                    conn.execute("BEGIN")
                    with self._ranking_budget(conn) as deadline:

                        def check() -> None:
                            self._check_current(*request)
                            if time.monotonic() >= deadline:
                                raise VisualSearchError(503, "Die Suche dauert zu lange.")

                        self._cached_matrix(conn, version, size, check)
        except Exception:
            logger.debug("Could not prepare the vector matrix in the background", exc_info=True)

    def warm(self) -> str:
        """Start the search warm-up in the background; idempotent and never blocking.

        Returns ``"warm"`` when nothing is left to load, ``"warming"`` while a
        warm-up runs (or was just started) and ``"skipped"`` when the search is
        disabled, paused or has no index to warm.
        """
        with self._lock:
            if not self._warm_text or not self._enabled or self._paused:
                return "skipped"
            if self._warming is not None and self._warming.is_alive():
                return "warming"
            if self._text_prepared and self._warm_key is not None and self._warm_key == self._current_matrix_key():
                return "warm"
            self._warming = threading.Thread(target=self._warm_all, name=f"{self._index_name}-warm", daemon=True)
            self._warming.start()
            return "warming"

    def _current_matrix_key(self) -> tuple | None:
        version = self._known_version or (self._encoder.version if self._encoder else None)
        return (
            (self._search_signature(), version, self._vector_dimensions)
            if version and self._vector_dimensions
            else None
        )

    def _warm_all(self) -> None:
        self._warm_text_model()
        self._warm_vectors()

    def _rank_in_memory(
        self,
        conn: sqlite3.Connection,
        query: np.ndarray,
        version: str,
        limit: int,
        eligible_ids: Collection[int] | PhotoSearchScope | None,
        source_id: int | None,
        *,
        fingerprint: bytes | None,
        request: tuple[int, int] | None,
        deadline: float,
    ) -> _Ranking | None:
        """Rank from the in-memory vector matrix; ``None`` means use the SQL ranking.

        The matrix holds every current photo of one encoder version. Scopes
        only narrow the photo ids, so the result equals ``_rank_batches``.
        """
        if (
            isinstance(fingerprint, bytes)
            and len(fingerprint) == _FINGERPRINT_DTYPE.itemsize
            and self._has_fingerprints(conn)
        ):
            return None  # Variant matching needs each photo's fingerprint.
        limit = max(1, min(int(limit), RESULT_DEPTH))
        allowed = None
        if isinstance(eligible_ids, PhotoSearchScope):
            sources, source_params, remaining = eligible_ids.sources()
            clause, scope_params = remaining.sql()
            allowed = [
                row[0]
                for row in conn.execute(
                    f"SELECT image.id FROM {sources} WHERE {_CURRENT_PHOTO} AND {_CATALOG_PHOTO} AND {clause}",
                    [*source_params, *scope_params],
                )
            ]
        elif eligible_ids is not None or conn.execute("SELECT 1 FROM catalog_hidden_branch LIMIT 1").fetchone():
            scope = ""
            params = []
            if eligible_ids is not None:
                scope = "AND image.id IN (SELECT value FROM json_each(?))"
                params.append(json.dumps(sorted({int(image_id) for image_id in eligible_ids})))
            allowed = [
                row[0]
                for row in conn.execute(
                    f"SELECT image.id FROM image WHERE {_CURRENT_PHOTO} AND {_CATALOG_PHOTO} {scope}",
                    params,
                )
            ]
            if not allowed:
                return _Ranking([], False, 0)

        def check() -> None:
            if request is not None:
                self._check_current(*request)
            if time.monotonic() >= deadline:
                raise VisualSearchError(503, "Die Suche dauert zu lange. Grenze den Suchbereich ein.")

        matrix = self._cached_matrix(conn, version, query.size, check)
        if matrix is None:
            return None
        ranked = rank_matrix(matrix, query, limit, allowed_ids=allowed, exclude_id=source_id, check=check)
        if ranked.unusable:
            self._mark_vector_audit()
        items = [{"id": image_id, "score": score} for image_id, score in ranked.top]
        return _Ranking(items, ranked.counted > limit, ranked.counted)

    def _rank_batches(
        self,
        conn: sqlite3.Connection,
        query: np.ndarray,
        version: str,
        limit: int,
        eligible_ids: Collection[int] | PhotoSearchScope | None,
        source_id: int | None = None,
        *,
        fingerprint: bytes | None,
        request: tuple[int, int] | None,
        deadline: float,
    ) -> _Ranking:
        limit = max(1, min(int(limit), RESULT_DEPTH))
        sources = "visual.photo_vector entry JOIN image"
        params = [version]
        scope_filter = ""
        if isinstance(eligible_ids, PhotoSearchScope):
            scoped_sources, source_params, remaining = eligible_ids.sources()
            sources = f"{scoped_sources} CROSS JOIN visual.photo_vector entry"
            clause, scope_params = remaining.sql()
            scope_filter = f"AND {clause}"
            params = [*source_params, version, *scope_params]
        elif eligible_ids is not None:
            ids = sorted({int(image_id) for image_id in eligible_ids})
            if not ids:
                return _Ranking([], False, 0)
            # Start with the eligible IDs so SQLite looks up only their vector rows.
            sources = """
                json_each(?) AS scope
                CROSS JOIN visual.photo_vector entry ON entry.image_id = scope.value
                CROSS JOIN image
            """
            params.insert(0, json.dumps(ids))
        with_fingerprints = (
            isinstance(fingerprint, bytes)
            and len(fingerprint) == _FINGERPRINT_DTYPE.itemsize
            and self._has_fingerprints(conn)
        )
        fingerprint_column, fingerprint_join = (
            ("signature.raster", _FINGERPRINT_JOIN) if with_fingerprints else ("NULL", "")
        )
        if with_fingerprints:
            fingerprint_column = (
                f"CASE WHEN typeof(signature.raster) = 'blob' AND length(signature.raster) = "
                f"{_FINGERPRINT_DTYPE.itemsize} THEN signature.raster END"
            )
        rows = conn.execute(
            f"""
            SELECT image.id,
                   CASE WHEN typeof(entry.vector) = 'blob' AND length(entry.vector) = {query.size * _INDEX_DTYPE.itemsize}
                        THEN entry.vector END, {fingerprint_column}
            FROM {sources}
                ON image.id = entry.image_id AND image.content_hash = entry.content_hash
            {fingerprint_join}
            WHERE entry.encoder_version = ? AND entry.vector IS NOT NULL AND {_CURRENT_PHOTO} AND {_CATALOG_PHOTO} {scope_filter}
            """,
            params,
        )
        top: list[tuple[float, float, int]] = []
        counted = 0
        while batch := rows.fetchmany(256):
            if request is not None:
                self._check_current(*request)
            if time.monotonic() >= deadline:
                raise VisualSearchError(503, "Die Suche dauert zu lange. Grenze den Suchbereich ein.")
            candidates = [(image_id, raw, raster) for image_id, raw, raster in batch if image_id != source_id]
            matches = [
                (image_id, raw, raster)
                for image_id, raw, raster in candidates
                if isinstance(raw, bytes) and len(raw) == query.size * _INDEX_DTYPE.itemsize
            ]
            if len(matches) != len(candidates):
                self._mark_vector_audit()
            if not matches:
                continue
            vectors = np.frombuffer(b"".join(raw for _, raw, _ in matches), dtype=_INDEX_DTYPE)
            vectors = vectors.reshape(len(matches), query.size).astype(np.float32)
            square_norms = np.einsum("ij,ij->i", vectors, vectors)
            valid = (square_norms >= 0.9) & (square_norms <= 1.1)
            if not valid.all():
                self._mark_vector_audit()
            scores = np.clip(np.einsum("ij,j->i", vectors, query), -1, 1)
            variants = (
                _photo_variant_scores([raster for _, _, raster in matches], fingerprint) if with_fingerprints else None
            )
            for position, ((image_id, _, _), score) in enumerate(zip(matches, scores)):
                if not valid[position] or not np.isfinite(score):
                    continue
                counted += 1
                candidate = (float(variants[position]) if variants is not None else 0.0, float(score), -image_id)
                # One extra entry tells whether more matches exist than are returned.
                if len(top) < limit + 1:
                    heapq.heappush(top, candidate)
                elif candidate > top[0]:
                    heapq.heapreplace(top, candidate)
        items = [
            {"id": -image_id, "score": score, **({"is_variant": True} if variant else {})}
            for variant, score, image_id in sorted(top, reverse=True)[:limit]
        ]
        return _Ranking(items, counted > limit, counted)

    def _result(
        self, items: list[dict], generation: int, revision: int, truncated: bool = False, candidates: int = 0
    ) -> dict:
        with self._lock:
            self._check_current(generation, revision)
            status = self.status()
            return {"items": items, "status": status, "truncated": truncated, "candidates": candidates}

    def similar(
        self, image_id: int, *, limit: int = 24, eligible_ids: Collection[int] | PhotoSearchScope | None = None
    ) -> dict:
        request = self._request_state()
        version = self._encoder_version()
        if not self._index_path.is_file():
            with self.library_read(*request) as conn:
                exists = conn.execute(f"SELECT 1 FROM image WHERE id = ? AND {_CURRENT_PHOTO}", (image_id,)).fetchone()
            if exists is None:
                raise VisualSearchError(404, "Das Foto ist nicht mehr in der Bibliothek verfügbar.")
            raise self._reference_waiting(image_id, request)
        with self._read_index(request) as conn:
            conn.execute("BEGIN")
            fingerprint_column, fingerprint_join = (
                ("signature.raster", _FINGERPRINT_JOIN)
                if self._fingerprints and self._has_fingerprints(conn)
                else ("NULL", "")
            )
            row = conn.execute(
                f"""
                SELECT entry.vector, entry.retry_after, {fingerprint_column}
                FROM image LEFT JOIN visual.photo_vector entry
                    ON entry.image_id = image.id AND entry.content_hash = image.content_hash
                    AND entry.encoder_version = ?
                {fingerprint_join}
                WHERE image.id = ? AND {_CURRENT_PHOTO} AND {_CATALOG_PHOTO}
                """,
                (version, image_id),
            ).fetchone()
            if row is None:
                raise VisualSearchError(404, "Das Foto ist nicht mehr in der Bibliothek verfügbar.")
            if row[0] is None:
                if row[1] is not None:
                    raise VisualSearchError(
                        409,
                        "Dieses Foto konnte nicht vorbereitet werden. Prüfe, ob die Bilddatei verfügbar und lesbar ist.",
                    )
                raise self._reference_waiting(image_id, request)
            if not self._valid_vector_shape(row[0]):
                self._mark_vector_audit()
                raise VisualSearchError(409, "Der Indexeintrag des Fotos wird erneut vorbereitet.")
            query = np.frombuffer(row[0], dtype=_INDEX_DTYPE).astype(np.float32)
            norm = np.linalg.norm(query)
            if not 0.9 <= norm * norm <= 1.1:
                self._mark_vector_audit()
                raise VisualSearchError(409, "Der Indexeintrag des Fotos wird erneut vorbereitet.")
            ranking = self._rank(
                conn, query / norm, version, limit, eligible_ids, image_id, fingerprint=row[2], request=request
            )
        return self._result(ranking.items, *request, ranking.truncated, ranking.candidates)

    def _reference_waiting(self, image_id: int, request: tuple[int, int]) -> VisualSearchError:
        return VisualSearchError(
            409,
            "Dieses Foto wird noch vorbereitet. Versuche die Suche später erneut.",
            reference_pending=self._request_reference(image_id, request),
        )

    def search_image(
        self, image: Image.Image, *, limit: int = 24, eligible_ids: Collection[int] | PhotoSearchScope | None = None
    ) -> dict:
        request = self._request_state()
        try:
            with self._inference(wait_seconds=0.15) as encoder, _analysis_pixels(image) as pixels:
                self._check_current(*request)
                query = _normalized_vector(encoder.encode(pixels))
                self._observe_dimensions(query.size)
                fingerprint = _photo_fingerprint(pixels) if self._fingerprints else None
                version = encoder.version
        except (OSError, ValueError, Image.DecompressionBombError) as error:
            raise VisualSearchError(422, "Das Beispielbild konnte nicht gelesen werden.") from error
        with self._lock:
            self._check_current(*request)
            if not self._index_path.is_file():
                return self._result([], *request)
        with self._read_index(request) as conn:
            ranking = self._rank(conn, query, version, limit, eligible_ids, fingerprint=fingerprint, request=request)
        return self._result(ranking.items, *request, ranking.truncated, ranking.candidates)

    @staticmethod
    def _coverage(
        conn: sqlite3.Connection, version: str | None, eligible_ids: Collection[int] | PhotoSearchScope | None
    ) -> dict:
        params = []
        indexed = "0"
        join = ""
        if version is not None:
            indexed = "count(entry.vector)"
            join = """
                LEFT JOIN visual.photo_vector entry
                    ON entry.image_id = image.id AND entry.content_hash = image.content_hash
                    AND entry.encoder_version = ?
            """
            params.append(version)
        scope = ""
        sources = "image"
        if isinstance(eligible_ids, PhotoSearchScope):
            sources, source_params, remaining = eligible_ids.sources()
            clause, scope_params = remaining.sql()
            scope = f"AND {clause}"
            params = [*source_params, *params, *scope_params]
        elif eligible_ids is not None:
            scope = "AND image.id IN (SELECT value FROM json_each(?))"
            params.append(json.dumps(sorted({int(image_id) for image_id in eligible_ids})))
        matched, total = conn.execute(
            f"""
            SELECT {indexed}, count(*) FROM {sources} {join} WHERE {_CURRENT_PHOTO} AND {_CATALOG_PHOTO} {scope}
            """,
            params,
        ).fetchone()
        return {"indexed": matched, "total": total}

    def _search_signature(self) -> tuple:
        """Describe the index and library files a cached text search was ranked on."""

        def stamp(path: str, journal: bool = False):
            try:
                info = os.stat(path)
            except OSError:
                return None
            # Opening a reader creates an empty journal; only content counts.
            return None if journal and not info.st_size else (info.st_mtime_ns, info.st_size)

        library_path = str(schema.DB_PATH)
        index_path = str(self._index_path)
        return (
            stamp(index_path),
            stamp(index_path + "-wal", True),
            stamp(library_path),
            stamp(library_path + "-wal", True),
        )

    @staticmethod
    def _scope_cache_key(eligible_ids) -> tuple | None:
        """Return a hashable scope, or None when the scope cannot be cached."""
        if eligible_ids is None:
            return ()
        if isinstance(eligible_ids, PhotoSearchScope):
            return (eligible_ids.selection, eligible_ids.person_id, eligible_ids.person_names)
        return None

    def _remember(self, cache: OrderedDict, key, value, limit: int) -> None:
        with self._lock:
            cache[key] = value
            cache.move_to_end(key)
            while len(cache) > limit:
                cache.popitem(last=False)

    def search_text(
        self, text: str, *, limit: int = 24, eligible_ids: Collection[int] | PhotoSearchScope | None = None
    ) -> dict:
        request = self._request_state()
        text = text.strip()
        if not text:
            raise VisualSearchError(422, "Gib einen Suchtext ein.")
        # Repeating a search must not encode and rank the whole index again
        # while neither the index nor the library has changed.
        scope_key = self._scope_cache_key(eligible_ids)
        version = self._known_version
        result_key = (request, text, scope_key, limit, version)
        signature = self._search_signature() if scope_key is not None and version else None
        if signature is not None:
            with self._lock:
                cached = self._text_results.get(result_key)
                if cached is not None and cached[0] == signature:
                    self._text_results.move_to_end(result_key)
                    return {
                        **self._result([dict(item) for item in cached[1]], *request, cached[3], cached[4]),
                        "coverage": dict(cached[2]),
                    }
        query = self._text_vectors.get((text, version)) if version else None
        if query is not None:
            with self._lock:
                self._text_vectors.move_to_end((text, version))
        else:
            # Text uses a separate model tower. Give it a foreground slot rather
            # than waiting for all already-running image encodes to finish.
            with self._inference(wait_seconds=0.15, text=True) as encoder:
                self._check_current(*request)
                encode_text = getattr(encoder, "encode_text", None)
                if not callable(encode_text):
                    raise VisualSearchError(503, "Das Modell unterstützt keine Textsuche.")
                try:
                    query = _normalized_vector(encode_text([text])[0])
                    self._observe_dimensions(query.size)
                except SemanticModelBusy as error:
                    raise VisualSearchError(503, str(error)) from error
                except Exception as error:
                    logger.debug("The visual text encoder is unavailable", exc_info=True)
                    raise VisualSearchError(503, "Das Modell für die Textsuche ist nicht verfügbar.") from error
                version = encoder.version
            self._remember(self._text_vectors, (text, version), query, 64)
        with self._lock:
            self._check_current(*request)
            has_index = self._index_path.is_file()
        if has_index:
            with self._read_index(request) as conn:
                conn.execute("BEGIN")
                ranking = self._rank(conn, query, version, limit, eligible_ids, request=request)
                with self._ranking_budget(conn):
                    coverage = self._coverage(conn, version, eligible_ids)
            if scope_key is not None and signature is not None and version == self._known_version:
                self._remember(
                    self._text_results,
                    result_key,
                    (
                        signature,
                        [dict(item) for item in ranking.items],
                        dict(coverage),
                        ranking.truncated,
                        ranking.candidates,
                    ),
                    16,
                )
        else:
            with self.library_read(*request) as conn:
                ranking = _Ranking([], False, 0)
                with self._ranking_budget(conn):
                    coverage = self._coverage(conn, None, eligible_ids)
        return {**self._result(ranking.items, *request, ranking.truncated, ranking.candidates), "coverage": coverage}
