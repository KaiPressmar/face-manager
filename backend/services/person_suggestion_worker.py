"""Poll for durable person suggestion work without delaying interactive work."""

from __future__ import annotations

import logging
import threading
from contextlib import AbstractContextManager, nullcontext
from typing import Callable


logger = logging.getLogger("face_manager.person_suggestion_worker")


class PersonSuggestionWorker:
    """Coalesce wake requests and retry durable work when the backend is ready."""

    def __init__(
        self,
        is_ready: Callable[[], bool],
        refresh: Callable[[], bool],
        on_publish: Callable[[], None],
        *,
        interval_seconds: float = 5.0,
        name: str = "person-suggestions",
        work_slot: Callable[[], AbstractContextManager[bool]] = lambda: nullcontext(True),
        prepare: Callable[[Callable[[], bool]], object] | None = None,
        retry_seconds: float | None = None,
    ) -> None:
        self._is_ready = is_ready
        self._refresh = refresh
        self._on_publish = on_publish
        self._interval = max(0.01, interval_seconds)
        # After the work slot turned the ready worker away. Short quanta of other
        # background work take turns in the slot; waiting a whole interval lets
        # them keep it for many seconds (the slot waits only briefly for a turn).
        self._retry = self._interval if retry_seconds is None else min(self._interval, max(0.01, retry_seconds))
        self._name = name
        self._work_slot = work_slot
        # Reads each start needs before its first pass, outside the work slot;
        # given a callable that turns false once the worker stops.
        self._prepare = prepare
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._restart_on_exit = False
        self.active = False

    def start(self) -> None:
        """Start polling and check for work left by a previous process."""
        with self._lock:
            if self._thread is not None:
                self._restart_on_exit = self._stop.is_set()
                return
            self._start_locked()

    def _start_locked(self) -> None:
        self._restart_on_exit = False
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name=f"{self._name}-worker", daemon=True
        )
        self._thread.start()

    def wake(self) -> None:
        """Ask for an early check after the surrounding state changes."""
        self._wake.set()

    @property
    def running(self) -> bool:
        with self._lock:
            return self._thread is not None

    @property
    def stopping(self) -> bool:
        return self._stop.is_set()

    def request_stop(self) -> None:
        with self._lock:
            self._restart_on_exit = False
            self._stop.set()
            self._wake.set()

    def stop(self, timeout: float = 2.0) -> bool:
        """Report whether a running worker stopped before the timeout."""
        self.request_stop()
        with self._lock:
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)
        return thread is not None and not thread.is_alive()

    def _run(self) -> None:
        publish_pending = False
        try:
            if self._prepare is not None:
                try:
                    self._prepare(lambda: not self._stop.is_set())
                except Exception:
                    logger.exception("Could not prepare %s", self._name)
            while True:
                self._wake.clear()
                if self._stop.is_set():
                    return
                turned_away = False
                try:
                    if self._is_ready() and not self._stop.is_set():
                        with self._work_slot() as admitted:
                            turned_away = not admitted
                            if admitted:
                                self.active = True
                                try:
                                    if self._refresh():
                                        publish_pending = True
                                finally:
                                    self.active = False
                        if publish_pending and not self._stop.is_set():
                            self._on_publish()
                            publish_pending = False
                except Exception:
                    logger.exception("Could not refresh %s", self._name)
                self._wake.wait(self._retry if turned_away else self._interval)
        finally:
            with self._lock:
                self._thread = None
                if self._restart_on_exit:
                    self._start_locked()
