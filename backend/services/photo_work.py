"""Share local execution capacity between photo indexing and desktop activity."""

import os
import threading
from collections import defaultdict, deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from time import monotonic, time


def _available_cpus() -> int:
    affinity = getattr(os, "sched_getaffinity", None)
    try:
        available = len(affinity(0)) if affinity else os.cpu_count() or 1
    except OSError:
        available = os.cpu_count() or 1
    return available


def _memory_headroom() -> int | None:
    """Use a conservative allocation hint without making OS probes a dependency."""
    if os.name == "nt":
        import ctypes

        class MemoryStatus(ctypes.Structure):
            _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32)] + [
                (name, ctypes.c_uint64) for name in (
                    "total_phys", "available_phys", "total_page", "available_page",
                    "total_virtual", "available_virtual", "available_extended",
                )
            ]

        status = MemoryStatus()
        status.length = ctypes.sizeof(status)
        try:
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return status.available_phys // (1024 * 1024)
        except (AttributeError, OSError):
            pass
        return None
    try:
        with open("/proc/meminfo", encoding="ascii") as source:
            for line in source:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


@dataclass(frozen=True)
class WorkCost:
    cpu: int = 1
    memory_mib: int = 64
    gpu: int = 0
    io: int = 0

    def units(self) -> tuple[int, int, int, int]:
        return self.cpu, self.memory_mib, self.gpu, self.io


class PhotoWork:
    def __init__(
        self, *, clock: Callable[[], float] = monotonic, wall_time: Callable[[], float] = time,
        boost_workers: int | None = None, boost_seconds: int = 7200,
        memory_headroom: Callable[[], int | None] = _memory_headroom,
    ) -> None:
        self._clock = clock
        self._wall_time = wall_time
        # Leave a logical CPU to the app and OS. Four is the measured indexing
        # concurrency of the current model pair, also on larger machines.
        self._boost_workers = boost_workers if boost_workers is not None else max(1, min(4, _available_cpus() - 1))
        self._boost_seconds = boost_seconds
        self._memory_headroom = memory_headroom
        self._memory_checked = float("-inf")
        self._memory_limit = 768
        self._lock = threading.Condition()
        self._foreground = self._mutations = self._background = 0
        self._automatic = self._indexes = 0
        self._used = [0, 0, 0, 0]
        self._metrics: dict[tuple[str, str], deque[float]] = defaultdict(lambda: deque(maxlen=128))
        self._waiting_since: dict[str, float] = {}
        self._last_foreground = float("-inf")
        self._boost_until = 0.0
        self._installing = False
        self._closing = False

    def reopen(self) -> None:
        with self._lock:
            self._closing = self._installing = False

    def close(self) -> None:
        with self._lock:
            self._closing = True
            self._boost_until = 0.0

    def begin_request(self, *, foreground: bool, mutation: bool) -> bool:
        """Record admission before handing a request to its possibly queued handler."""
        with self._lock:
            if self._closing or (self._installing and mutation):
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
        return (not self._installing and not self._closing and not self._foreground and not self._mutations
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
    def background_slot(self, eligible: Callable[[], bool], name: str = "photo-index") -> Iterator[bool]:
        with self.slot(name, eligible, cost=WorkCost(memory_mib=192, io=1), index=True) as admitted:
            yield admitted

    def _refresh_memory_limit(self) -> None:
        now = self._clock()
        with self._lock:
            if now - self._memory_checked < 2:
                return
            self._memory_checked = now
        headroom = self._memory_headroom()
        if headroom is not None:
            with self._lock:
                # Account for in-flight work whose allocations may already be
                # reflected in the OS reading. Leave 256 MiB unassigned.
                self._memory_limit = max(0, min(1536, headroom + self._used[1] - 256))

    @contextmanager
    def slot(self, name: str, eligible: Callable[[], bool] = lambda: True, *,
             cost: WorkCost = WorkCost(), foreground_job: bool = False,
             index: bool = False) -> Iterator[bool]:
        """Try to reserve one bounded work quantum; callers can park on denial."""
        allowed = False
        units = cost.units()
        self._refresh_memory_limit()
        # A domain check may take locks of its own. Never call it under our lock.
        if eligible():
            with self._lock:
                now = self._clock()
                boost = now < self._boost_until
                index_capacity = self._boost_workers if boost else 1
                limits = (self._boost_workers, self._memory_limit, 1, self._boost_workers)
                automatic_room = self._automatic < (self._boost_workers if boost else 1)
                allowed = (
                    not self._installing and not self._closing
                    and (foreground_job or (self._may_start_locked(now) and automatic_room))
                    and (not index or self._indexes < index_capacity)
                    and all(active + demand <= limit for active, demand, limit in zip(self._used, units, limits))
                )
                if allowed:
                    self._background += 1
                    self._automatic += not foreground_job
                    self._indexes += index
                    for i, unit in enumerate(units):
                        self._used[i] += unit
                    since = self._waiting_since.pop(name, now)
                    self._metrics[name, "wait"].append(now - since)
        if not allowed:
            with self._lock:
                self._waiting_since.setdefault(name, self._clock())
        try:
            yield allowed
        finally:
            if allowed:
                with self._lock:
                    self._background -= 1
                    self._automatic -= not foreground_job
                    self._indexes -= index
                    for i, unit in enumerate(units):
                        self._used[i] -= unit
                    self._metrics[name, "execution"].append(self._clock() - now)
                    self._lock.notify_all()

    def observe(self, name: str, phase: str, seconds: float) -> None:
        with self._lock:
            self._metrics[name, phase].append(max(0.0, seconds))

    def measurements(self) -> dict:
        with self._lock:
            samples = {key: tuple(values) for key, values in self._metrics.items()}
            resources = dict(zip(("cpu", "memory_mib", "gpu", "io"), self._used))
            memory_limit = self._memory_limit
        durations = {}
        for (name, phase), series in sorted(samples.items()):
            values = sorted(series)
            durations.setdefault(name, {})[phase] = {
                "samples": len(values), "p95_ms": round(1000 * values[(len(values) * 95 - 1) // 100], 1),
            }
        return {"durations": durations, "active_resources": resources, "memory_limit_mib": memory_limit}

    def boost(self) -> None:
        with self._lock:
            if not self._installing and not self._closing:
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
