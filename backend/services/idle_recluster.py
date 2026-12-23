"""Debounce assignment changes and recluster once the backend is idle."""

from __future__ import annotations

import logging
import threading
from time import monotonic
from typing import Callable

logger = logging.getLogger("face_manager.idle_recluster")


class IdleReclusterScheduler:
    """Coalesce cluster mutations into one low-priority reclustering run."""

    def __init__(
        self,
        is_idle: Callable[[], bool],
        schedule: Callable[[str], object],
        *,
        debounce_seconds: float = 5.0,
        retry_seconds: float = 5.0,
        has_work: Callable[[], bool] | None = None,
    ) -> None:
        self._is_idle = is_idle
        self._schedule = schedule
        self._has_work = has_work
        self._debounce_seconds = max(0.0, debounce_seconds)
        self._retry_seconds = max(0.01, retry_seconds)
        self._lock = threading.Lock()
        self._dirty = False
        self._last_change = float("-inf")
        self._last_reason = "cluster_assignment_change"
        self._timer: threading.Timer | None = None
        self._stopped = False

    def mark_dirty(self, reason: str) -> None:
        """Record a mutation and restart the quiet-period countdown."""
        with self._lock:
            if self._stopped:
                return
            self._dirty = True
            self._last_change = monotonic()
            self._last_reason = reason or "cluster_assignment_change"
            self._arm_locked(self._debounce_seconds)

    def changes_settled(self, seconds: float) -> bool:
        """Let derived work wait out a burst without consuming its pending marker."""
        with self._lock:
            return monotonic() >= self._last_change + seconds

    def seconds_until_settled(self, seconds: float) -> float:
        """How long until ``changes_settled(seconds)`` holds, without new changes; 0 once it does."""
        with self._lock:
            return max(0.0, self._last_change + seconds - monotonic())

    def start(self) -> None:
        """Accept new work after a previous lifecycle shutdown."""
        with self._lock:
            self._stopped = False

    def resume_pending(self) -> None:
        """Check durable outstanding work after opening a library."""
        with self._lock:
            if self._has_work is not None and not self._stopped and not self._dirty:
                self._dirty = True
                self._last_reason = "resume_pending"
                self._arm_locked(self._debounce_seconds)

    def check_now(self) -> bool:
        """Schedule pending work when idle; otherwise arrange another check."""
        return self._check()

    def _check(self, timer: threading.Timer | None = None) -> bool:
        with self._lock:
            current_timer = self._timer
            if timer is not None and timer is not current_timer:
                return False
            self._timer = None
            if current_timer is not None and current_timer is not timer:
                current_timer.cancel()
            if self._stopped or not self._dirty:
                return False
        # The idle check takes queue locks; readiness callers wait on this lock.
        idle = self._is_idle()
        with self._lock:
            if self._stopped or not self._dirty or self._timer is not None:
                return False  # Stopped, cleared, or re-armed by a newer change meanwhile.
            if not idle:
                self._arm_locked(self._retry_seconds)
                return False
            reason = self._last_reason
            self._dirty = False

        try:
            if self._has_work is not None and not self._has_work():
                return False
            scheduled = self._schedule(f"idle:{reason}")
            if scheduled is not None:
                return True
            if self._has_work is not None and not self._has_work():
                return False
        except Exception:
            logger.exception("Could not schedule idle reclustering")
        with self._lock:
            if not self._stopped and not self._dirty:
                self._dirty = True
                self._arm_locked(self._retry_seconds)
        return False

    def clear(self) -> None:
        """Discard pending automatic work, for example before a manual run."""
        with self._lock:
            self._dirty = False
            self._last_change = float("-inf")
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None

    def stop(self) -> None:
        """Cancel timers and reject new work during application shutdown."""
        with self._lock:
            self._stopped = True
            self._dirty = False
            self._last_change = float("-inf")
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None

    def _arm_locked(self, delay: float) -> None:
        if self._timer is not None:
            self._timer.cancel()
        timer = threading.Timer(delay, lambda: self._check(timer))
        timer.name = "idle-recluster-scheduler"
        timer.daemon = True
        self._timer = timer
        timer.start()
