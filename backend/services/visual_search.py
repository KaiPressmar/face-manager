"""Optional local photo similarity with a rebuildable SQLite index."""

from __future__ import annotations

import heapq
import json
import logging
import os
import sqlite3
import tempfile
import threading
import time
from collections.abc import Callable, Collection, Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Protocol

import numpy as np
from PIL import Image, ImageOps

from ..db import schema
from .photo_identity import file_identity, open_registered_photo

logger = logging.getLogger(__name__)
MAX_INDEX_IMAGES = 50_000
MAX_IMAGE_PIXELS = 40_000_000
_MAX_VECTOR_SIZE = 1280
_MAX_RESULTS = 100
_IMAGE_EDGE = 768
_BATCH_SIZE = 12
_SCAN_INTERVAL_SECONDS = 60
_IDLE_RETRY_SECONDS = 2
_RETRY_SECONDS = 900
_INDEX_DTYPE = np.dtype("<f2")
_CURRENT_PHOTO = """
    image.processed_at IS NOT NULL
    AND image.content_hash IS NOT NULL AND image.content_hash != ''
    AND EXISTS (SELECT 1 FROM image_location WHERE image_id = image.id)
"""


class VisualEncoder(Protocol):
    version: str

    def encode(self, image: Image.Image) -> np.ndarray: ...


class VisualSearchError(Exception):
    """An expected condition that can be presented without exposing local paths."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _normalized_vector(encoder: VisualEncoder, image: Image.Image) -> np.ndarray:
    if min(image.size) <= 0 or image.width * image.height > MAX_IMAGE_PIXELS:
        raise VisualSearchError(422, "Das Bild hat eine zu hohe Auflösung für die visuelle Suche.")
    if getattr(image, "n_frames", 1) != 1:
        raise VisualSearchError(422, "Wähle ein Bild mit einer einzelnen Aufnahme.")
    # JPEG decoders can reduce the image before allocating a full-size pixel
    # buffer. Transpose before final resizing to preserve the visible orientation.
    image.draft("RGB", (_IMAGE_EDGE, _IMAGE_EDGE))
    with ImageOps.exif_transpose(image) as oriented:
        oriented.thumbnail((_IMAGE_EDGE, _IMAGE_EDGE), Image.Resampling.BICUBIC)
        with oriented.convert("RGB") as pixels:
            vector = np.asarray(encoder.encode(pixels), dtype=np.float32).reshape(-1)
    if not vector.size or vector.size > _MAX_VECTOR_SIZE:
        raise RuntimeError("Visual encoder returned an unsupported vector dimension")
    norm = np.linalg.norm(vector)
    if not np.isfinite(norm) or norm <= 0:
        raise RuntimeError("Visual encoder returned an invalid embedding")
    return vector / norm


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
    ):
        self._data_root = Path(data_root)
        self._settings_path = self._data_root / "visual-search-settings.json"
        self._index_path = self._data_root / "visual-search.sqlite"
        self._is_idle = is_idle
        self._generation = generation
        self._model_loader = model_loader
        self._known_version = encoder_version
        self._lock = threading.RLock()
        self._inference_lock = threading.Lock()
        self._library_read_lock = threading.Lock()
        self._signal = threading.Event()
        self._stop = threading.Event()
        self._worker: threading.Thread | None = None
        self._encoder: VisualEncoder | None = None
        self._enabled, self._paused = self._load_options()
        self._revision = 0
        self._readers = 0
        self._counts_loaded = False
        self._scan_generation: int | None = None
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
                "limit": MAX_INDEX_IMAGES,
                "encoder_version": (self._encoder.version if self._encoder else self._known_version)
                if self._enabled else None,
            }

    def _observe_generation(self, generation: int) -> None:
        if self._scan_generation != generation:
            self._scan_generation = generation
            self._state = "pending"
            self._indexed = self._total = self._unavailable = 0
            self._counts_loaded = False

    def _load_paused_counts(self, generation: int) -> None:
        if not self._enabled or not self._paused or self._counts_loaded:
            return
        version = self._known_version or (self._encoder.version if self._encoder else None)
        if version and self._index_path.is_file():
            with self._read_index((generation, self._revision)) as conn:
                self._total = self._total_photos(conn)
                self._indexed, self._unavailable = conn.execute(f"""
                    SELECT count(entry.vector), count(entry.retry_after)
                    FROM visual.photo_vector entry JOIN image
                        ON image.id = entry.image_id AND image.content_hash = entry.content_hash
                    WHERE entry.encoder_version = ? AND {_CURRENT_PHOTO}
                    """, (version,)).fetchone()
        else:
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
                if not enabled and self._inference_lock.acquire(blocking=False):
                    try:
                        self._encoder = None
                    finally:
                        self._inference_lock.release()
        self.wake()
        return self.status()

    def set_paused(self, paused: bool) -> dict:
        with self._lock:
            if self._enabled and self._paused != paused:
                self._save_options(True, paused)
                self._paused = paused
                self._state = "pending"
                self._revision += 1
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
            for suffix in ("", "-journal", "-wal", "-shm"):
                self._index_path.with_name(self._index_path.name + suffix).unlink(missing_ok=True)
            self._indexed = self._unavailable = 0
            self._state = "pending"
        self._signal.set()
        return self.status()

    def wake(self) -> None:
        with self._lock:
            if self._enabled and not self._paused and (self._worker is None or not self._worker.is_alive()):
                self._stop.clear()
                self._worker = threading.Thread(target=self._run, name="visual-search-index", daemon=True)
                self._worker.start()
            self._signal.set()

    def stop(self, timeout: float = 10) -> bool:
        with self._lock:
            self._stop.set()
            self._revision += 1
            worker = self._worker
            self._signal.set()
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
        if not self._library_read_lock.acquire(timeout=.4):
            raise VisualSearchError(409, "Die Bildsuche ist gerade beschäftigt. Versuche es erneut.")
        try:
            if revision is not None:
                self._check_current(generation, revision)
            elif not self._enabled or generation != self._generation():
                raise VisualSearchError(409, "Die visuelle Suche wurde geändert. Versuche es erneut.")
            database_uri = Path(schema.DB_PATH).resolve().as_uri() + "?mode=ro"
            try:
                with closing(sqlite3.connect(database_uri, uri=True, timeout=.3)) as conn:
                    conn.row_factory = sqlite3.Row
                    yield conn
            except sqlite3.OperationalError as error:
                if getattr(error, "sqlite_errorcode", 0) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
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

    @contextmanager
    def _inference(self, wait: float = 0) -> Iterator[VisualEncoder]:
        if not self._inference_lock.acquire(timeout=wait):
            raise VisualSearchError(409, "Die Bildanalyse ist gerade beschäftigt. Versuche es erneut.")
        try:
            if not self._enabled:
                raise VisualSearchError(409, "Aktiviere zuerst die visuelle Suche.")
            if self._encoder is None:
                try:
                    encoder = self._model_loader()
                    if not isinstance(encoder.version, str) or not 1 <= len(encoder.version) <= 200:
                        raise ValueError("Invalid visual encoder version")
                    if self._known_version is not None and encoder.version != self._known_version:
                        raise ValueError("Visual encoder does not match the configured version")
                    self._encoder = encoder
                except Exception as error:
                    logger.debug("The visual encoder is unavailable", exc_info=True)
                    raise VisualSearchError(503, "Das Modell für die visuelle Suche ist nicht verfügbar.") from error
            yield self._encoder
        finally:
            if not self._enabled:
                self._encoder = None
            self._inference_lock.release()

    def _connect_index(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._index_path, timeout=.3)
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

    @contextmanager
    def _read_index(self, request: tuple[int, int]) -> Iterator[sqlite3.Connection]:
        # A concurrent request can invalidate these results, but even on
        # Windows it must not unlink a database with a reader attached.
        with self._lock:
            self._check_current(*request)
            if not self._index_path.is_file():
                raise VisualSearchError(409, "Die Bildanalyse hat noch keinen Suchindex aufgebaut.")
            self._readers += 1
        try:
            with self.library_read(*request) as conn:
                index_uri = self._index_path.resolve().as_uri() + "?mode=ro"
                conn.execute("ATTACH DATABASE ? AS visual", (index_uri,))
                yield conn
        finally:
            with self._lock:
                self._readers -= 1

    @staticmethod
    def _total_photos(conn: sqlite3.Connection) -> int:
        return conn.execute(f"SELECT count(*) FROM image WHERE {_CURRENT_PHOTO}").fetchone()[0]

    def _start_scan(self, request: tuple[int, int], version: str) -> int:
        with self._lock:
            self._check_current(*request)
            self._initialize_index()
        with self._read_index(request) as conn:
            conn.execute("BEGIN")
            total = self._total_photos(conn)
            max_id = conn.execute(f"""
                SELECT coalesce(max(id), 0) FROM (
                    SELECT id FROM image WHERE {_CURRENT_PHOTO} ORDER BY id LIMIT ?
                )
                """, (MAX_INDEX_IMAGES,)).fetchone()[0]
            matching = conn.execute(f"""
                SELECT entry.image_id, entry.vector IS NOT NULL
                FROM visual.photo_vector entry JOIN image
                    ON image.id = entry.image_id AND image.content_hash = entry.content_hash
                WHERE image.id <= ? AND entry.encoder_version = ? AND {_CURRENT_PHOTO}
                """, (max_id, version)).fetchall()
        with self._lock:
            self._check_current(*request)
            self._total = total
            self._indexed = sum(has_vector for _, has_vector in matching)
            self._unavailable = len(matching) - self._indexed
            self._counts_loaded = True
            self._state = "indexing" if self._indexed < min(total, MAX_INDEX_IMAGES) else "ready"
            # Reconcile once per scan so replaced files and old library
            # contents cannot grow the retained index over the configured cap.
            with closing(self._connect_index()) as conn, conn:
                conn.execute(
                    "DELETE FROM photo_vector WHERE image_id NOT IN (SELECT value FROM json_each(?))",
                    (json.dumps([image_id for image_id, _ in matching]),),
                )
        return max_id

    def _pending(self, request: tuple[int, int], version: str, after_id: int, max_id: int):
        with self._read_index(request) as conn:
            return conn.execute(f"""
                SELECT image.id, image.content_hash, entry.retry_after IS NOT NULL
                FROM image LEFT JOIN visual.photo_vector entry ON entry.image_id = image.id
                    AND entry.content_hash = image.content_hash AND entry.encoder_version = ?
                WHERE image.id > ? AND image.id <= ? AND {_CURRENT_PHOTO}
                    AND (entry.image_id IS NULL OR entry.retry_after <= ?)
                ORDER BY image.id LIMIT ?
                """, (version, after_id, max_id, int(time.time()), _BATCH_SIZE)).fetchall()

    def _encode_registered(self, encoder: VisualEncoder, image_id: int, content_hash: str,
                           request: tuple[int, int]) -> bytes | None:
        with self.library_read(*request) as conn:
            locations = conn.execute("""
                SELECT location.path, COALESCE(location.content_hash, image.content_hash),
                       location.file_device, location.file_inode, location.file_size,
                       location.modified_at_ns, location.file_changed_at_ns
                FROM image_location location JOIN image ON image.id = location.image_id
                WHERE image.id = ? AND image.content_hash = ?
                ORDER BY location.path
                """, (image_id, content_hash)).fetchall()
        for path, source_hash, *identity in locations:
            try:
                source, was = open_registered_photo(path, source_hash, tuple(identity))
                with source, Image.open(source) as image:
                    vector = _normalized_vector(encoder, image)
                    if file_identity(os.fstat(source.fileno())) == file_identity(was):
                        return vector.astype(_INDEX_DTYPE).tobytes()
            except (OSError, ValueError, Image.DecompressionBombError, VisualSearchError):
                logger.debug("Could not index a registered photograph", exc_info=True)
        return None

    def _save_vector(self, image_id: int, content_hash: str, version: str, vector: bytes | None,
                     was_unavailable: bool, request: tuple[int, int]) -> None:
        with self.library_read(*request) as conn:
            current = conn.execute(
                f"SELECT content_hash FROM image WHERE id = ? AND {_CURRENT_PHOTO}",
                (image_id,),
            ).fetchone()
        if current is None or current[0] != content_hash:
            return
        with self._lock:
            self._check_current(*request)
            with closing(self._connect_index()) as conn, conn:
                conn.execute("""
                    INSERT INTO photo_vector(image_id, content_hash, encoder_version, vector, retry_after)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(image_id) DO UPDATE SET content_hash=excluded.content_hash,
                        encoder_version=excluded.encoder_version, vector=excluded.vector,
                        retry_after=excluded.retry_after
                    """, (image_id, content_hash, version, vector, None if vector is not None
                          else int(time.time()) + _RETRY_SECONDS))
                self._check_current(*request)
            self._indexed += vector is not None
            self._unavailable += int(vector is None) - int(was_unavailable)

    def _wait_until_idle(self, request: tuple[int, int]) -> bool:
        while not self._stop.is_set():
            self._check_current(*request)
            if self._is_idle():
                with self._lock:
                    self._check_current(*request)
                    self._state = "indexing"
                return True
            with self._lock:
                self._state = "pending"
            self._signal.wait(_IDLE_RETRY_SECONDS)
            self._signal.clear()
        return False

    def _index_cycle(self) -> None:
        request = self._request_state()
        with self._inference() as encoder:
            version = encoder.version
        max_id = self._start_scan(request, version)
        last_id = 0
        while self._wait_until_idle(request):
            pending = self._pending(request, version, last_id, max_id)
            if not pending:
                with self._lock:
                    self._check_current(*request)
                    self._state = "partial" if self._indexed < self._total else "ready"
                return
            for image_id, content_hash, was_unavailable in pending:
                if not self._is_idle() and not self._wait_until_idle(request):
                    return
                if self._stop.is_set():
                    return
                with self._inference() as encoder:
                    self._check_current(*request)
                    vector = self._encode_registered(encoder, image_id, content_hash, request)
                self._save_vector(image_id, content_hash, version, vector, was_unavailable, request)
                last_id = image_id
                self._stop.wait(.015)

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
                        self._index_cycle()
                    else:
                        wait = _IDLE_RETRY_SECONDS
                except VisualSearchError as error:
                    if error.status_code == 503:
                        with self._lock:
                            self._state = "unavailable"
                    elif error.status_code == 409:
                        wait = .35
                except Exception:
                    # Restore gates can temporarily reject generation reads.
                    # The next idle iteration uses the current library again.
                    logger.debug("Visual index work deferred", exc_info=True)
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

    def _rank(self, conn: sqlite3.Connection, query: np.ndarray, version: str, limit: int,
              eligible_ids: Collection[int] | None, source_id: int | None = None) -> list[dict]:
        limit = max(1, min(int(limit), _MAX_RESULTS))
        sources = "visual.photo_vector entry JOIN image"
        params = [version]
        if eligible_ids is not None:
            ids = sorted({int(image_id) for image_id in eligible_ids})
            if not ids:
                return []
            # Start with the eligible IDs so SQLite looks up only their vector rows.
            sources = """
                json_each(?) AS scope
                CROSS JOIN visual.photo_vector entry ON entry.image_id = scope.value
                CROSS JOIN image
            """
            params.insert(0, json.dumps(ids))
        rows = conn.execute(f"""
            SELECT image.id, entry.vector
            FROM {sources}
                ON image.id = entry.image_id AND image.content_hash = entry.content_hash
            WHERE entry.encoder_version = ? AND entry.vector IS NOT NULL AND {_CURRENT_PHOTO}
            """, params)
        top: list[tuple[float, int]] = []
        while batch := rows.fetchmany(256):
            matches = [
                (image_id, raw)
                for image_id, raw in batch
                if image_id != source_id
                and len(raw) == query.size * _INDEX_DTYPE.itemsize
            ]
            if not matches:
                continue
            vectors = np.frombuffer(b"".join(raw for _, raw in matches), dtype=_INDEX_DTYPE)
            vectors = vectors.reshape(len(matches), query.size).astype(np.float32)
            scores = np.clip(np.einsum("ij,j->i", vectors, query), -1, 1)
            for (image_id, _), score in zip(matches, scores):
                if not np.isfinite(score):
                    continue
                candidate = (float(score), -image_id)
                if len(top) < limit:
                    heapq.heappush(top, candidate)
                elif candidate > top[0]:
                    heapq.heapreplace(top, candidate)
        return [{"id": -image_id, "score": score} for score, image_id in sorted(top, reverse=True)]

    def _result(self, items: list[dict], generation: int, revision: int) -> dict:
        with self._lock:
            self._check_current(generation, revision)
            status = self.status()
            return {"items": items, "status": status}

    def similar(self, image_id: int, *, limit: int = 24,
                eligible_ids: Collection[int] | None = None) -> dict:
        request = self._request_state()
        version = self._encoder_version()
        with self._read_index(request) as conn:
            conn.execute("BEGIN")
            row = conn.execute(f"""
                SELECT entry.vector, entry.retry_after
                FROM image LEFT JOIN visual.photo_vector entry
                    ON entry.image_id = image.id AND entry.content_hash = image.content_hash
                    AND entry.encoder_version = ?
                WHERE image.id = ? AND {_CURRENT_PHOTO}
                """, (version, image_id)).fetchone()
            if row is None:
                raise VisualSearchError(404, "Das Foto ist nicht mehr in der Bibliothek verfügbar.")
            if row[0] is None:
                if row[1] is not None:
                    raise VisualSearchError(409, "Dieses Foto konnte nicht vorbereitet werden. Prüfe, ob die Bilddatei verfügbar und lesbar ist.")
                beyond_limit = conn.execute(f"""
                    SELECT 1 FROM image WHERE id < ? AND {_CURRENT_PHOTO}
                    ORDER BY id LIMIT 1 OFFSET ?
                    """, (image_id, MAX_INDEX_IMAGES - 1)).fetchone()
                if beyond_limit:
                    raise VisualSearchError(
                        409, "Dieses Foto liegt außerhalb der Indexgrenze. Du kannst seine Datei als Beispielbild wählen."
                    )
                raise VisualSearchError(409, "Dieses Foto wird noch vorbereitet. Versuche die Suche später erneut.")
            if not 0 < len(row[0]) <= _MAX_VECTOR_SIZE * _INDEX_DTYPE.itemsize or len(row[0]) % _INDEX_DTYPE.itemsize:
                raise VisualSearchError(409, "Der Indexeintrag des Fotos kann nicht verwendet werden.")
            query = np.frombuffer(row[0], dtype=_INDEX_DTYPE).astype(np.float32)
            norm = np.linalg.norm(query)
            if not np.isfinite(norm) or norm <= 0:
                raise VisualSearchError(409, "Der Indexeintrag des Fotos kann nicht verwendet werden.")
            items = self._rank(conn, query / norm, version, limit, eligible_ids, image_id)
        return self._result(items, *request)

    def search_image(self, image: Image.Image, *, limit: int = 24,
                     eligible_ids: Collection[int] | None = None) -> dict:
        request = self._request_state()
        try:
            with self._inference(wait=.15) as encoder:
                self._check_current(*request)
                query = _normalized_vector(encoder, image)
                version = encoder.version
        except (OSError, ValueError, Image.DecompressionBombError) as error:
            raise VisualSearchError(422, "Das Beispielbild konnte nicht gelesen werden.") from error
        with self._lock:
            self._check_current(*request)
            if not self._index_path.is_file():
                return self._result([], *request)
        with self._read_index(request) as conn:
            items = self._rank(conn, query, version, limit, eligible_ids)
        return self._result(items, *request)
