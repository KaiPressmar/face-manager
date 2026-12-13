"""Poll for durable person suggestion work without delaying interactive work.

Besides the worker, this module decides how the suggestion work is ordered and how
long reads may hold it off: a face score pass that only rescores the faces a change
can affect (``person_face_score_index``) takes a few seconds, so it starts after a
short read patience and before the slower group-level pass.
"""

from __future__ import annotations

import logging
import threading
from contextlib import AbstractContextManager, nullcontext
from typing import Callable


logger = logging.getLogger("face_manager.person_suggestion_worker")
# Reads may hold off an incremental face score pass this long (a full one: the caller's patience).
INCREMENTAL_READ_PATIENCE_SECONDS = 2.0
# While only reads hold off an incremental pass, look again this often.
INCREMENTAL_RECHECK_SECONDS = 1.0
# Wake a little after the settle period so that it has surely passed.
_SETTLE_MARGIN_SECONDS = 0.05


def _next_face_pass_is_incremental() -> bool:
    from .person_face_scoring import next_pass_is_incremental  # Heavy; only when the worker runs.

    return next_pass_is_incremental()


def face_scores_first() -> bool:
    """Run the face score pass before the group-level pass: before the first publication or when it is quick."""
    from .person_face_scoring import person_face_scores_published

    return not person_face_scores_published() or _next_face_pass_is_incremental()


def suggestion_read_patience_for_next_pass(patience: float) -> float:
    """How long reads alone may hold off the next suggestion pass.

    None while no face scores are published (see ``suggestion_read_patience``),
    ``INCREMENTAL_READ_PATIENCE_SECONDS`` when the next face pass is incremental.
    """
    from .person_suggestions import suggestion_read_patience

    patience = suggestion_read_patience(patience)
    if patience and _next_face_pass_is_incremental():
        return min(patience, INCREMENTAL_READ_PATIENCE_SECONDS)
    return patience


def next_suggestion_check(seconds_until_settled: Callable[[], float]) -> float | None:
    """When a worker that is not ready should look again: when changes settle, or soon for a quick pass."""
    remaining = seconds_until_settled()
    if remaining > 0:
        return remaining + _SETTLE_MARGIN_SECONDS
    return INCREMENTAL_RECHECK_SECONDS if _next_face_pass_is_incremental() else None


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
        next_check: Callable[[], float | None] | None = None,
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
        # Seconds until a worker that is not ready may become ready (None: unknown), so
        # that it looks again then instead of after a whole interval.
        self._next_check = next_check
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
                delay = self._interval
                try:
                    if not self._is_ready():
                        delay = self._wait_for_readiness()
                    elif not self._stop.is_set():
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
                self._wake.wait(self._retry if turned_away else delay)
        finally:
            with self._lock:
                self._thread = None
                if self._restart_on_exit:
                    self._start_locked()

    def _wait_for_readiness(self) -> float:
        if self._next_check is None:
            return self._interval
        try:
            delay = self._next_check()
        except Exception:
            logger.exception("Could not tell when %s may run", self._name)
            return self._interval
        # A delay of zero would poll without pause: readiness then waits on something else.
        return self._interval if delay is None or delay <= 0 else min(self._interval, max(0.01, delay))
