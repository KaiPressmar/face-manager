"""Log long lock waits and dump all thread stacks when a request stalls.

Both helpers stay off the fast path: an uncontended acquire costs one extra
non-blocking attempt, and a request costs one dictionary insert and removal.
"""

from __future__ import annotations

import logging
import sys
import threading
import traceback
from itertools import count
from time import monotonic

logger = logging.getLogger("face_manager.lock_monitor")

LOCK_WAIT_WARNING_SECONDS = 1.0
SLOW_REQUEST_SECONDS = 10.0
_HOLDER_STACK_INTERVAL_SECONDS = 30.0


def _thread_name(ident: int | None) -> str:
    if ident is None:
        return "unknown"
    name = next((thread.name for thread in threading.enumerate() if thread.ident == ident), "thread")
    return f"{name} ({ident})"


def _stack(ident: int | None, limit: int = 12) -> str:
    frame = sys._current_frames().get(ident) if ident is not None else None  # noqa: SLF001
    return "".join(traceback.format_stack(frame, limit=limit)) if frame is not None else ""


class MonitoredLock:
    """A Lock or RLock that warns once a caller waits longer than ``warn_after``.

    The warning names the waiting and the holding thread. The holder's stack
    is added at most every 30 seconds per lock to keep a stall's log readable.
    """

    def __init__(self, name: str, lock=None, *, warn_after: float = LOCK_WAIT_WARNING_SECONDS) -> None:
        self.name = name
        self._lock = threading.Lock() if lock is None else lock
        self._warn_after = warn_after
        self._owner: int | None = None
        self._depth = 0
        self._last_holder_stack = float("-inf")

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        if self._lock.acquire(False):
            self._acquired()
            return True
        if not blocking:
            return False
        started = monotonic()
        budget = None if timeout is None or timeout < 0 else timeout
        if budget is not None and budget <= self._warn_after:
            acquired = self._lock.acquire(True, budget)
        elif self._lock.acquire(True, self._warn_after):
            acquired = True
        else:
            self._warn_waiting(monotonic() - started)
            remaining = -1 if budget is None else max(0.0, budget - (monotonic() - started))
            acquired = self._lock.acquire(True, remaining)
            logger.warning(
                "%s %s after %.1f s in %s",
                self.name,
                "acquired" if acquired else "not acquired",
                monotonic() - started,
                _thread_name(threading.get_ident()),
            )
        if acquired:
            self._acquired()
        return acquired

    def release(self) -> None:
        # Clear ownership first: once released, another thread may record itself.
        if self._depth > 1:
            self._depth -= 1
        else:
            self._depth = 0
            self._owner = None
        self._lock.release()

    __enter__ = acquire

    def __exit__(self, *_exc) -> None:
        self.release()

    def locked(self) -> bool:
        return self._owner is not None

    def _is_owned(self) -> bool:
        """Let threading.Condition check ownership without a trial acquire."""
        return self._owner == threading.get_ident()

    def _acquired(self) -> None:
        self._owner = threading.get_ident()
        self._depth += 1

    def _warn_waiting(self, waited: float) -> None:
        holder = self._owner
        now = monotonic()
        stack = ""
        if now - self._last_holder_stack >= _HOLDER_STACK_INTERVAL_SECONDS:
            self._last_holder_stack = now
            stack = _stack(holder)
        logger.warning(
            "%s waited %.1f s in %s; held by %s%s",
            self.name,
            waited,
            _thread_name(threading.get_ident()),
            _thread_name(holder),
            f"\nHolder stack:\n{stack}" if stack else "",
        )


class SlowRequestWatchdog:
    """Write one all-thread stack dump to the log when a request runs too long.

    A daemon thread checks the open requests, so a dump is written even while
    the event loop itself is blocked. Dumps are rate-limited process-wide.
    """

    def __init__(
        self,
        *,
        threshold_seconds: float = SLOW_REQUEST_SECONDS,
        interval_seconds: float = 1.0,
        min_dump_interval_seconds: float = 300.0,
    ) -> None:
        self._threshold = threshold_seconds
        self._interval = interval_seconds
        self._min_dump_interval = min_dump_interval_seconds
        self._requests: dict[int, tuple[float, str]] = {}
        self._tokens = count(1)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_dump = float("-inf")

    def begin(self, method: str, path: str) -> int:
        token = next(self._tokens)
        self._requests[token] = (monotonic(), f"{method} {path}")
        if self._thread is None:
            self._start()
        return token

    def end(self, token: int) -> None:
        self._requests.pop(token, None)

    def stop(self) -> None:
        self._stop.set()

    def _start(self) -> None:
        with self._lock:
            if self._thread is None:
                self._thread = threading.Thread(target=self._watch, name="slow-request-watchdog", daemon=True)
                self._thread.start()

    def _watch(self) -> None:
        while not self._stop.wait(self._interval):
            now = monotonic()
            if now - self._last_dump < self._min_dump_interval:
                continue
            slow = sorted(
                (now - started, label)
                for started, label in self._requests.copy().values()
                if now - started >= self._threshold
            )
            if slow:
                self._last_dump = now
                self._dump(slow[::-1])

    @staticmethod
    def _dump(slow: list[tuple[float, str]]) -> None:
        requests = ", ".join(f"{label} ({age:.1f} s)" for age, label in slow)
        stacks = []
        for ident, frame in sys._current_frames().items():  # noqa: SLF001
            stacks.append(f"Thread {_thread_name(ident)}:\n{''.join(traceback.format_stack(frame))}")
        logger.warning("Slow requests: %s. All thread stacks:\n%s", requests, "\n".join(stacks))


# Process-wide watchdog used by the request middleware.
slow_requests = SlowRequestWatchdog()
