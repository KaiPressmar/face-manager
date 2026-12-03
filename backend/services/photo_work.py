"""Share local execution capacity between photo indexing and desktop activity."""

import os
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from time import monotonic, time


def _boost_worker_count() -> int:
    # Keep one logical CPU for the app and OS where possible. Four simultaneous
    # inferences are the most tested configuration for the current model pack.
    affinity = getattr(os, "sched_getaffinity", None)
    try:
        available = len(affinity(0)) if affinity else os.cpu_count() or 1
    except OSError:
        available = os.cpu_count() or 1
    return max(1, min(4, available - 1))


class PhotoWork:
    def __init__(
        self, *, clock: Callable[[], float] = monotonic, wall_time: Callable[[], float] = time,
        boost_workers: int | None = None, boost_seconds: int = 7200,
    ) -> None:
        self._clock = clock
        self._wall_time = wall_time
        self._boost_workers = boost_workers if boost_workers is not None else _boost_worker_count()
        self._boost_seconds = boost_seconds
        self._lock = threading.Condition()
        self._foreground = self._mutations = self._background = 0
        self._last_foreground = float("-inf")
        self._boost_until = 0.0
        self._installing = False

    def begin_request(self, *, foreground: bool, mutation: bool) -> bool:
        """Record admission before handing a request to its possibly queued handler."""
        with self._lock:
            if self._installing and mutation:
                return False
            self._foreground += foreground
            self._mutations += mutation
            return True

    def end_request(self, *, foreground: bool, mutation: bool) -> None:
        with self._lock:
            self._foreground -= foreground
            self._mutations -= mutation
            if foreground:
                self._last_foreground = self._clock()

    def _may_start_locked(self, now: float) -> bool:
        return (not self._installing and not self._foreground and not self._mutations
                and now - self._last_foreground >= 1.0)

    def may_start(self) -> bool:
        with self._lock:
            return self._may_start_locked(self._clock())

    def parallelism(self) -> int:
        with self._lock:
            return self._boost_workers if self._clock() < self._boost_until else 1

    def boosted(self) -> bool:
        with self._lock:
            return self._clock() < self._boost_until

    @contextmanager
    def background_slot(self, eligible: Callable[[], bool]) -> Iterator[bool]:
        # A domain check may take locks of its own. Never call it under our lock.
        allowed = False
        if eligible():
            with self._lock:
                now = self._clock()
                capacity = self._boost_workers if now < self._boost_until else 1
                if self._may_start_locked(now) and self._background < capacity:
                    self._background += 1
                    allowed = True
        try:
            yield allowed
        finally:
            if allowed:
                with self._lock:
                    self._background -= 1
                    self._lock.notify_all()

    def boost(self) -> None:
        with self._lock:
            if not self._installing:
                self._boost_until = self._clock() + self._boost_seconds

    def reset_boost(self) -> None:
        with self._lock:
            self._boost_until = 0.0

    def status(self) -> dict:
        with self._lock:
            remaining = max(0.0, self._boost_until - self._clock())
            return {
                "boosted": remaining > 0,
                "workers": self._boost_workers if remaining else 1,
                "expires_at": int(self._wall_time() + remaining) if remaining else None,
            }

    @property
    def installing(self) -> bool:
        with self._lock:
            return self._installing

    def reserve_installer(self) -> bool:
        with self._lock:
            if self._mutations or self._installing:
                return False
            self._installing = True
            self._boost_until = 0.0
            return True

    def drain_background(self, timeout: float = 3.0) -> bool:
        with self._lock:
            return self._lock.wait_for(lambda: self._background == 0, timeout=timeout)

    def release_installer(self) -> None:
        with self._lock:
            self._installing = False
