"""Keep photo dimensions that SQLite could not store yet and retry them later."""

from __future__ import annotations

import logging
import sqlite3
import threading
from collections import OrderedDict
from collections.abc import Callable

logger = logging.getLogger("face_manager.image_geometry")

Key = tuple[int, str]
Geometry = tuple[int, int, int]


class PendingImageGeometry:
    """Hold verified geometry until a busy library accepts it.

    Pending entries and the library gate are guarded by ``library.state_lock``.
    The event loop takes that lock for every request, so SQLite writes run
    outside it. A save lock serializes them, and a library change waits for
    it after closing the gate, so no write reaches a library being replaced.
    """

    def __init__(
        self,
        library,
        store: Callable[[int, str, Geometry], None],
        *,
        retry_seconds: float = 1.0,
        retry_batch: int = 32,
        max_pending: int = 1024,
    ) -> None:
        self._library = library
        self._store = store
        self._retry_seconds = retry_seconds
        self._retry_batch = retry_batch
        self._max_pending = max_pending
        self._pending: OrderedDict[Key, Geometry] = OrderedDict()
        self._timer: threading.Timer | None = None
        self._save_lock = threading.Lock()

    def get(self, key: Key) -> Geometry | None:
        with self._library.state_lock:
            return self._pending.get(key)

    def clear(self) -> None:
        """Drop pending entries; the caller holds the library state lock."""
        self._pending.clear()

    def wait_for_saves(self) -> None:
        """Return once a write that passed the closed gate has finished."""
        with self._save_lock:
            pass

    def close(self) -> None:
        with self._library.state_lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            self._pending.clear()

    def remember(self, image_id: int, content_hash: str, geometry: Geometry, generation: int) -> None:
        key = (image_id, content_hash)
        with self._library.state_lock:
            if not self._open(generation):
                return
            direct = not self._pending
        if direct and self._save([(key, geometry)], generation):
            return
        with self._library.state_lock:
            if not self._open(generation):
                return
            self._pending[key] = geometry
            if len(self._pending) > self._max_pending:
                self._pending.popitem(last=False)
            self._schedule_retry()

    def retry(self) -> None:
        with self._library.state_lock:
            self._timer = None
            if not self._open():
                return
            generation = self._library.generation
            batch = list(self._pending.items())[: self._retry_batch]
        saved = self._save(batch, generation)
        with self._library.state_lock:
            for key, geometry in saved:
                if self._pending.get(key) == geometry:
                    del self._pending[key]
            if self._pending and self._open(generation):
                self._schedule_retry()

    def _open(self, generation: int | None = None) -> bool:
        library = self._library
        return not (
            library.restoring
            or library.recovery_required
            or generation is not None
            and generation != library.generation
        )

    def _save(self, items: list[tuple[Key, Geometry]], generation: int) -> list[tuple[Key, Geometry]]:
        """Store items in order until SQLite is busy; return the handled ones."""
        saved = []
        with self._save_lock:
            for key, geometry in items:
                with self._library.state_lock:
                    if not self._open(generation):
                        break
                try:
                    self._store(*key, geometry)
                except sqlite3.Error as exc:
                    message = str(exc).lower()
                    if isinstance(exc, sqlite3.OperationalError) and ("locked" in message or "busy" in message):
                        break
                    logger.warning("Could not store photo dimensions for image %s", key[0], exc_info=True)
                saved.append((key, geometry))
        return saved

    def _schedule_retry(self) -> None:
        """Arm the retry timer; the caller holds the library state lock."""
        if self._timer is None:
            self._timer = threading.Timer(self._retry_seconds, self.retry)
            self._timer.daemon = True
            self._timer.start()
