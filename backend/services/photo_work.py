"""Share local execution capacity between photo indexing and desktop activity."""

import math
import os
import sys
import threading
from collections import defaultdict, deque
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from time import monotonic, time


MAX_PHOTO_WORKERS = 12
IDLE_ACCELERATION_SECONDS = 90
_ADMISSION_WAIT_SECONDS = 0.125
_WORKER_STATUS_SECONDS = 5.0
_IMPORT_READ_YIELD_SECONDS = 1.0
_MIB = 1024 * 1024
_WAITABLE_BLOCKERS = frozenset(
    {
        "fair_turn",
        "worker_capacity",
        "cpu_capacity",
        "source_io",
        "gpu_capacity",
        "memory_capacity",
    }
)
_MEMORY_RESERVE_MIB = 256


def _read_file(path: Path) -> str:
    try:
        return path.read_text(encoding="ascii")
    except (OSError, UnicodeError):
        return ""


def _cgroup_paths(
    controller: str, root: Path = Path("/sys/fs/cgroup"), membership: Path = Path("/proc/self/cgroup")
) -> Iterator[tuple[Path, bool]]:
    """Find limits at the current group and its visible ancestors."""
    if sys.platform != "linux":
        return
    for line in _read_file(membership).splitlines():
        parts = line.split(":", 2)
        if len(parts) != 3:
            continue
        _, controllers, raw_path = parts
        unified = not controllers
        if not unified and controller not in controllers.split(","):
            continue
        path = Path(raw_path.lstrip("/"))
        # A namespaced proc mount can refer to an ancestor outside the visible
        # hierarchy. Use the visible root in that case.
        prefixes = (root,) if unified else (root / controllers, root / controller)
        for prefix in dict.fromkeys(prefixes):
            if ".." not in path.parts:
                for entry in (path, *path.parents):
                    if entry.parts:
                        yield prefix / entry, unified
            yield prefix, unified


def _cgroup_cpu_limit() -> int | None:
    limits = []
    for path, unified in _cgroup_paths("cpu"):
        fields = (
            _read_file(path / "cpu.max").split()
            if unified
            else _read_file(path / "cpu.cfs_quota_us").split() + _read_file(path / "cpu.cfs_period_us").split()
        )
        if len(fields) == 2 and all(value.isdecimal() and len(value) <= 20 for value in fields):
            quota, period = map(int, fields)
            if quota and period:
                limits.append(max(1, quota // period))
    return min(limits, default=None)


def _cgroup_inactive_file(path: Path, unified: bool) -> int:
    """Reclaimable page cache of one group, 0 when it cannot be read reliably."""
    # v1 `inactive_file` covers only the group itself; `total_inactive_file` includes children.
    key = "inactive_file" if unified else "total_inactive_file"
    for line in _read_file(path / "memory.stat").splitlines():
        fields = line.split()
        if len(fields) == 2 and fields[0] == key:
            return int(fields[1]) if fields[1].isdecimal() and len(fields[1]) <= 20 else 0
    return 0


def _cgroup_memory_headroom() -> int | None:
    remaining = []
    for path, unified in _cgroup_paths("memory"):
        usage = _read_file(path / ("memory.current" if unified else "memory.usage_in_bytes")).split()
        if len(usage) != 1 or not usage[0].isdecimal() or len(usage[0]) > 20:
            continue
        # Page cache counts as usage but the kernel gives it back on demand.
        used = int(usage[0])
        used -= min(_cgroup_inactive_file(path, unified), used)
        ceilings = ("memory.max", "memory.high") if unified else ("memory.limit_in_bytes",)
        for name in ceilings:
            limit = _read_file(path / name).split()
            if len(limit) == 1 and limit[0].isdecimal() and len(limit[0]) <= 20:
                remaining.append(max(0, (int(limit[0]) - used) // _MIB))
    return min(remaining, default=None)


def _available_cpus() -> int:
    affinity = getattr(os, "sched_getaffinity", None)
    try:
        available = len(affinity(0)) if affinity else os.cpu_count() or 1
    except OSError:
        available = os.cpu_count() or 1
    quota = _cgroup_cpu_limit()
    return max(1, min(available, quota) if quota is not None else available)


def _memory_headroom() -> int | None:
    """Use a conservative allocation hint without making OS probes a dependency."""
    if os.name == "nt":
        import ctypes

        class MemoryStatus(ctypes.Structure):
            _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32)] + [
                (name, ctypes.c_uint64)
                for name in (
                    "total_phys",
                    "available_phys",
                    "total_page",
                    "available_page",
                    "total_virtual",
                    "available_virtual",
                    "available_extended",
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
                    host = int(line.split()[1]) // 1024
                    cgroup = _cgroup_memory_headroom()
                    return min(host, cgroup) if cgroup is not None else host
    except (OSError, ValueError, IndexError):
        pass
    return _cgroup_memory_headroom()


@dataclass(frozen=True)
class WorkCost:
    cpu: int = 1
    memory_mib: int = 64
    gpu: int = 0
    io: int = 0

    def units(self) -> tuple[int, int, int, int]:
        return self.cpu, self.memory_mib, self.gpu, self.io


_INDEX_COST = WorkCost(memory_mib=192, io=1)
# The model loader reserves its own memory. No photos are decoded during setup.
_INDEX_PREPARATION_COST = WorkCost(memory_mib=0, io=1)


@dataclass(frozen=True)
class _WorkRequest:
    name: str
    units: tuple[int, int, int, int]
    foreground_job: bool
    index: bool
    prepare_index: bool
    sharing_import: bool
    yield_to_foreground: bool
    read_patience: float | None = None


class _Durations:
    """Keep recent exact timings and a fixed-resolution lifetime histogram."""

    def __init__(self) -> None:
        self.recent: deque[float] = deque(maxlen=128)
        self.buckets: dict[int, int] = {}
        self.total = 0
        self.maximum = 0.0

    def append(self, seconds: float) -> None:
        self.recent.append(seconds)
        self.total += 1
        self.maximum = max(self.maximum, seconds)
        # One millisecond for small values, then roughly 16–32 bins per
        # power of two. Put durations over one day into the final bucket.
        milliseconds = math.ceil(min(86400, seconds) * 1000)
        width = 1 << max(0, milliseconds.bit_length() - 5)
        bucket = (milliseconds + width - 1) // width * width
        self.buckets[bucket] = self.buckets.get(bucket, 0) + 1

    def snapshot(self):
        return tuple(self.recent), self.buckets.copy(), self.total, self.maximum


class PhotoWork:
    def __init__(
        self,
        *,
        clock: Callable[[], float] = monotonic,
        wall_time: Callable[[], float] = time,
        boost_workers: int | None = None,
        boost_seconds: int = 7200,
        memory_headroom: Callable[[], int | None] = _memory_headroom,
        idle_seconds: int = IDLE_ACCELERATION_SECONDS,
    ) -> None:
        self._clock = clock
        self._wall_time = wall_time
        # Reserve one logical CPU. Bound simultaneous source reads even on
        # high-core hosts where the source may be a slow disk or network share.
        self._requested_workers = boost_workers
        self._boost_workers = self._device_workers()
        self._boost_seconds = boost_seconds
        self._memory_headroom = memory_headroom
        self._memory_checked = float("-inf")
        self._memory_limit = 768
        self._lock = threading.Condition()
        self._change_token = 0
        self._foreground = self._foreground_reads = self._interactive_reads = self._mutations = self._background = 0
        self._automatic = self._indexes = 0
        self._reclustering = 0
        self._import_writer = False
        self._used = [0, 0, 0, 0]
        self._used_import = [0, 0, 0, 0]
        self._metrics: dict[tuple[str, str], _Durations] = defaultdict(_Durations)
        self._waiting_since: dict[str, float] = {}
        self._waiting_turns: dict[object, tuple[float, _WorkRequest]] = {}
        self._active_workers: dict[str, int] = defaultdict(int)
        self._worker_denials: dict[str, tuple[float, str]] = {}
        self._read_waits: dict[str, float] = {}
        self._last_foreground = float("-inf")
        self._idle_seconds = idle_seconds
        self._idle_acceleration = False
        self._last_interaction: float | None = None
        self._boost_until = 0.0
        self._boost_sequence = 0
        self._installing = False
        self._closing = False

    def _device_workers(self) -> int:
        workers = self._requested_workers
        if workers is None:
            workers = _available_cpus() - 1
        return max(1, min(MAX_PHOTO_WORKERS, workers))

    def change_token(self) -> int:
        """Capture the resource state before trying to acquire a slot."""
        with self._lock:
            return self._change_token

    def wait_for_change(self, token: int, timeout: float) -> None:
        """Wait for a state change, including one made before this call."""
        with self._lock:
            self._lock.wait_for(lambda: self._change_token != token, timeout=timeout)

    def wake_waiters(self) -> None:
        """Wake workers whose external eligibility may have changed."""
        with self._lock:
            self._notify_change_locked()

    def _notify_change_locked(self) -> None:
        self._change_token += 1
        self._lock.notify_all()

    def reopen(self) -> None:
        with self._lock:
            self._closing = self._installing = False
            self._last_interaction = None
            self._waiting_turns.clear()
            self._waiting_since.clear()
            self._worker_denials.clear()
            self._read_waits.clear()
            self._notify_change_locked()

    def close(self) -> None:
        with self._lock:
            self._closing = True
            self._boost_until = 0.0
            self._notify_change_locked()

    def begin_request(self, *, foreground: bool, mutation: bool, interactive_read: bool = False) -> bool:
        """Record admission before handing a request to its possibly queued handler."""
        with self._lock:
            if self._closing or (self._installing and mutation):
                return False
            self._foreground += foreground
            self._foreground_reads += foreground and not mutation
            self._interactive_reads += interactive_read
            self._mutations += mutation
            return True

    def end_request(self, *, foreground: bool, mutation: bool, interactive_read: bool = False) -> None:
        with self._lock:
            self._foreground -= foreground
            self._foreground_reads -= foreground and not mutation
            self._interactive_reads -= interactive_read
            self._mutations -= mutation
            if foreground:
                self._last_foreground = self._clock()
            if (
                (foreground and not self._foreground)
                or (mutation and not self._mutations)
                or (interactive_read and not self._interactive_reads)
            ):
                self._notify_change_locked()

    def _may_start_locked(self, now: float) -> bool:
        return (
            not self._installing
            and not self._closing
            and not self._foreground
            and not self._mutations
            and now - self._last_foreground >= 1.0
        )

    def may_start(self) -> bool:
        with self._lock:
            return self._may_start_locked(self._clock())

    def may_start_background(self, name: str, patience: float) -> bool:
        """Like ``may_start``, but work kept waiting by reads alone for ``patience`` seconds may start.

        Such work must yield to the reads while it runs (see ``YieldingPass``).
        """
        with self._lock:
            return self._read_patience_spent_locked(name, patience, self._clock())

    def _read_patience_spent_locked(self, name: str, patience: float, now: float) -> bool:
        if self._may_start_locked(now):
            self._read_waits.pop(name, None)
            return True
        if self._installing or self._closing or self._mutations:
            return False
        return now - self._read_waits.setdefault(name, now) >= patience

    def accepting_background(self) -> bool:
        """Report whether background work may run at all (no update install or shutdown)."""
        with self._lock:
            return not (self._installing or self._closing)

    def writes_idle(self) -> bool:
        """Report whether started background reads may continue; foreground reads only pause them."""
        with self._lock:
            return not (self._installing or self._closing or self._mutations)

    def may_start_index(self, *, sharing_import: bool = False) -> bool:
        self._refresh_memory_limit()
        with self._lock:
            return self._index_blocker_locked(sharing_import) is None

    def parallelism(self, *, sharing_import: bool = False) -> int:
        self._refresh_memory_limit()
        with self._lock:
            return self._index_capacity_locked(self._clock(), sharing_import)

    def _index_capacity_locked(self, now: float, sharing_import: bool = False) -> int:
        if sharing_import:
            # Keep one CPU, source-I/O and inference-memory permit for imports.
            return int(self._boost_workers >= 2 and self._memory_limit >= 2 * _INDEX_COST.memory_mib)
        workers = self._worker_capacity_locked(now) if self._may_start_locked(now) else 1
        return min(workers, self._memory_limit // _INDEX_COST.memory_mib)

    def _index_blocker_locked(self, sharing_import: bool) -> str | None:
        if self._closing:
            return "application_stopping"
        if self._installing:
            return "update_install"
        if self._mutations:
            return "foreground_write"
        if self._interactive_reads:
            return "interactive_read"
        if self._memory_limit < (1 + sharing_import) * _INDEX_COST.memory_mib:
            return "memory"
        if sharing_import and self._boost_workers < 2:
            return "concurrent_import"
        return None

    def set_idle_acceleration(self, enabled: bool) -> None:
        with self._lock:
            self._idle_acceleration = enabled
            if not enabled:
                self._last_interaction = None

    def note_interaction(self) -> None:
        with self._lock:
            self._last_interaction = self._clock()

    def _idle_accelerated_locked(self, now: float) -> bool:
        return (
            self._idle_acceleration
            and self._last_interaction is not None
            and now - self._last_interaction >= self._idle_seconds
            and self._may_start_locked(now)
        )

    def _worker_capacity_locked(self, now: float) -> int:
        return self._boost_workers if now < self._boost_until or self._idle_accelerated_locked(now) else 1

    def boosted(self) -> bool:
        with self._lock:
            return self._clock() < self._boost_until

    @contextmanager
    def background_slot(
        self,
        eligible: Callable[[], bool],
        name: str = "photo-index",
        *,
        sharing_import: Callable[[], bool] = lambda: False,
    ) -> Iterator[bool]:
        with self.slot(name, eligible, cost=_INDEX_COST, index=True, sharing_import=sharing_import) as admitted:
            yield admitted

    def index_preparation_slot(
        self, eligible: Callable[[], bool], name: str = "photo-index"
    ) -> AbstractContextManager[bool]:
        """Admit model setup with the normal index turn and CPU and I/O limits."""
        return self.slot(name, eligible, cost=_INDEX_PREPARATION_COST, index=True, prepare_index=True)

    @contextmanager
    def reserve_model_memory(self, name: str, memory_mib: int) -> Iterator[bool]:
        """Reserve cold model memory without consuming another inference lane."""
        self._refresh_memory_limit(force=True)
        with self.slot(name, cost=WorkCost(cpu=0, memory_mib=memory_mib), foreground_job=True) as admitted:
            try:
                yield admitted
            finally:
                if admitted:
                    # The initialized runtime retains memory after the cold
                    # reservation is released. Refresh before admitting work.
                    self._refresh_memory_limit(force=True)

    def _refresh_memory_limit(self, *, force: bool = False) -> None:
        now = self._clock()
        with self._lock:
            if not force and now - self._memory_checked < 2:
                return
            self._memory_checked = now
        headroom = self._memory_headroom()
        workers = self._device_workers()
        with self._lock:
            if self._memory_checked != now:
                return
            previous_limits = self._boost_workers, self._memory_limit
            self._boost_workers = workers
            if headroom is not None:
                # Reservations may not have been allocated yet. Account for
                # them again conservatively rather than exhausting the host.
                self._memory_limit = max(
                    0, min(MAX_PHOTO_WORKERS * _INDEX_COST.memory_mib, headroom - _MEMORY_RESERVE_MIB)
                )
            if (workers, self._memory_limit) != previous_limits:
                self._notify_change_locked()

    def _normal_room_locked(self, name: str, index: bool) -> bool:
        # A long clustering calculation can share capacity with one index.
        return (
            self._automatic == 0
            or self._automatic == 1
            and ((index and self._reclustering > 0) or (name == "recluster" and self._indexes > 0))
        )

    def _import_turn_locked(self, name: str, now: float, accelerated: bool) -> bool:
        # A continuous stream of reads must still leave room for one import
        # quantum. Interactive mutations always take priority.
        return not self._mutations and (
            not self._foreground
            or accelerated
            or now - self._waiting_since.get(name, now) >= _IMPORT_READ_YIELD_SECONDS
        )

    def _work_blocker_locked(self, request: _WorkRequest, now: float) -> str | None:
        if self._closing:
            return "application_stopping"
        if self._installing:
            return "update_install"
        accelerated = now < self._boost_until or self._idle_accelerated_locked(now)
        if request.index:
            reason = self._index_blocker_locked(request.sharing_import)
            if reason:
                return reason
            if request.prepare_index and not self._may_start_locked(now):
                return "foreground_read"
            if self._indexes >= self._index_capacity_locked(now, request.sharing_import):
                return "worker_capacity"
        elif (
            not request.foreground_job
            and not self._may_start_locked(now)
            and not (
                request.read_patience is not None
                and self._read_patience_spent_locked(request.name, request.read_patience, now)
            )
        ):
            return "foreground_write" if self._mutations else "foreground_read"
        if not request.foreground_job:
            room = (
                self._automatic < self._boost_workers
                if accelerated
                else self._normal_room_locked(request.name, request.index)
            )
            if not room:
                return "worker_capacity"
        if request.yield_to_foreground:
            if not self._import_turn_locked(request.name, now, accelerated):
                return "foreground_write" if self._mutations else "foreground_read"
            if not accelerated and self._active_workers.get(request.name):
                return "worker_capacity"
        limits = (self._boost_workers, self._memory_limit, 1, self._boost_workers)
        if request.sharing_import:
            # Keep permits available for any import stage that has not acquired
            # its own permit yet. Active imports already count against the pool.
            reserve = (1, _INDEX_COST.memory_mib, 0, 1)
            limits = tuple(
                limit - max(0, minimum - held) for limit, held, minimum in zip(limits, self._used_import, reserve)
            )
        for used, units, limit, reason in zip(
            self._used,
            request.units,
            limits,
            ("cpu_capacity", "memory", "gpu_capacity", "source_io"),
        ):
            if units and used + units > limit:
                if reason == "memory" and units <= limit:
                    return "memory_capacity"
                return reason
        return None

    def _record_denial_locked(self, name: str, now: float, reason: str) -> None:
        previous = self._worker_denials.get(name)
        if previous is not None and now - previous[0] >= _WORKER_STATUS_SECONDS:
            self._waiting_since.pop(name, None)
        self._waiting_since.setdefault(name, now)
        self._worker_denials[name] = (now, reason)

    def _start_worker_locked(self, name: str, now: float) -> None:
        self._active_workers[name] += 1
        self._read_waits.pop(name, None)
        previous = self._worker_denials.pop(name, None)
        since = self._waiting_since.pop(name, now)
        if previous is not None and now - previous[0] >= _WORKER_STATUS_SECONDS:
            since = now
        self._metrics[name, "wait"].append(now - since)

    def _finish_worker_locked(self, name: str, started: float) -> None:
        self._active_workers[name] -= 1
        if not self._active_workers[name]:
            del self._active_workers[name]
        self._metrics[name, "execution"].append(self._clock() - started)
        self._notify_change_locked()

    @contextmanager
    def slot(
        self,
        name: str,
        eligible: Callable[[], bool] = lambda: True,
        *,
        cost: WorkCost = WorkCost(),
        foreground_job: bool = False,
        index: bool = False,
        prepare_index: bool = False,
        sharing_import: Callable[[], bool] = lambda: False,
        yield_to_foreground: bool = False,
        read_patience: float | None = None,
        hold_turn: float = 0.0,
    ) -> Iterator[bool]:
        """Reserve one quantum, leaving a queue entry only during an actual wait.

        With ``read_patience``, background work that only foreground reads kept
        waiting for that many seconds starts anyway and must yield to them.

        With ``hold_turn`` (for work someone waits for that retries on a short
        timer), a request turned away for lack of capacity keeps its place in
        the fair queue for that many seconds. Otherwise other short quanta take
        the free slot between two attempts, because one attempt waits only
        briefly. The place belongs to the name, so a retry resumes it.
        """
        started = None
        units = cost.units()
        reclustering = name == "recluster" and not foreground_job
        deadline = monotonic() + _ADMISSION_WAIT_SECONDS
        ticket = ("held-turn", name) if hold_turn > 0 and not foreground_job else object()
        held = isinstance(ticket, tuple)
        blocker = None
        self._refresh_memory_limit()
        try:
            while True:
                # Domain checks can take their own locks, never the scheduler lock.
                external_gate_open = eligible()
                request = _WorkRequest(
                    name,
                    units,
                    foreground_job,
                    index,
                    prepare_index,
                    index and sharing_import(),
                    yield_to_foreground,
                    read_patience,
                )
                with self._lock:
                    now = self._clock()
                    real_now = monotonic()
                    blocker = self._work_blocker_locked(request, now) if external_gate_open else "domain_gate"
                    if not foreground_job and blocker is None:
                        # Give the first *fitting* live contender its turn; a
                        # waiter for a saturated resource cannot hold other work.
                        expired = []
                        for earlier, (expires, contender) in self._waiting_turns.items():
                            if earlier == ticket:
                                break
                            if real_now >= expires:
                                if isinstance(earlier, tuple):
                                    expired.append(earlier)
                                continue
                            if self._work_blocker_locked(contender, now) is None:
                                blocker = "fair_turn"
                                break
                        for earlier in expired:
                            del self._waiting_turns[earlier]
                    if blocker is None:
                        started = now
                        self._background += 1
                        self._automatic += not foreground_job
                        self._reclustering += reclustering
                        self._indexes += index
                        for i, unit in enumerate(units):
                            self._used[i] += unit
                            if yield_to_foreground:
                                self._used_import[i] += unit
                        self._start_worker_locked(name, now)
                        break
                    self._record_denial_locked(name, now, blocker)
                    remaining = deadline - real_now
                    if foreground_job or remaining <= 0 or blocker not in _WAITABLE_BLOCKERS:
                        break
                    registered = ticket in self._waiting_turns
                    self._waiting_turns[ticket] = (deadline, request)
                    if not registered:
                        self._lock.notify_all()
                    self._lock.wait(remaining)
        finally:
            with self._lock:
                keep_place = held and started is None and blocker in _WAITABLE_BLOCKERS
                if keep_place and ticket in self._waiting_turns:
                    self._waiting_turns[ticket] = (monotonic() + hold_turn, self._waiting_turns[ticket][1])
                elif keep_place:
                    # Turned away without a wait (the admission time was spent).
                    self._waiting_turns[ticket] = (monotonic() + hold_turn, request)
                    self._notify_change_locked()
                elif self._waiting_turns.pop(ticket, None) is not None:
                    self._notify_change_locked()
        try:
            yield started is not None
        finally:
            if started is not None:
                with self._lock:
                    self._background -= 1
                    self._automatic -= not foreground_job
                    self._reclustering -= reclustering
                    self._indexes -= index
                    for i, unit in enumerate(units):
                        self._used[i] -= unit
                        if yield_to_foreground:
                            self._used_import[i] -= unit
                    self._finish_worker_locked(name, started)

    @contextmanager
    def import_writer_slot(self, eligible: Callable[[], bool]) -> Iterator[bool]:
        """Admit one import transaction while no interactive write is waiting."""
        admitted = False
        if eligible():
            with self._lock:
                now = self._clock()
                admitted = (
                    not self._installing
                    and not self._closing
                    and not self._import_writer
                    and self._import_turn_locked("import-write", now, now < self._boost_until)
                )
                if admitted:
                    self._import_writer = True
                    self._background += 1
                    self._start_worker_locked("import-write", now)
                else:
                    reason = (
                        "foreground_write"
                        if self._mutations
                        else "worker_capacity"
                        if self._import_writer
                        else "foreground_read"
                    )
                    self._record_denial_locked("import-write", now, reason)
        try:
            yield admitted
        finally:
            if admitted:
                with self._lock:
                    self._import_writer = False
                    self._background -= 1
                    self._finish_worker_locked("import-write", now)

    def observe(self, name: str, phase: str, seconds: float) -> None:
        with self._lock:
            self._metrics[name, phase].append(max(0.0, seconds))

    def measurements(self) -> dict:
        with self._lock:
            samples = {key: value.snapshot() for key, value in self._metrics.items()}
            resources = dict(zip(("cpu", "memory_mib", "gpu", "io"), self._used))
            memory_limit = self._memory_limit
        durations = {}
        for (name, phase), (series, buckets, total, maximum) in sorted(samples.items()):
            values = sorted(series)
            remaining = (total * 95 + 99) // 100
            for bucket, count in sorted(buckets.items()):
                remaining -= count
                if remaining <= 0:
                    break
            durations.setdefault(name, {})[phase] = {
                "samples": len(values),
                "p95_ms": round(1000 * values[(len(values) * 95 - 1) // 100], 1),
                "total_samples": total,
                "aggregate_p95_ms": min(bucket, round(1000 * maximum, 1)),
                "max_ms": round(1000 * maximum, 1),
            }
        return {"durations": durations, "active_resources": resources, "memory_limit_mib": memory_limit}

    def boost(self, *, until_complete: bool = False) -> None:
        with self._lock:
            if not self._installing and not self._closing:
                self._boost_sequence += 1
                self._boost_until = float("inf") if until_complete else self._clock() + self._boost_seconds
                self._notify_change_locked()

    def active_boost(self) -> int | None:
        with self._lock:
            return self._boost_sequence if self._clock() < self._boost_until else None

    def reset_boost(self, *, expected: int | None = None) -> bool:
        with self._lock:
            if expected is not None and expected != self._boost_sequence:
                return False
            if self._boost_until:
                self._boost_until = 0.0
                self._notify_change_locked()
            return True

    def status(self, *, sharing_import: bool = False, index_blocked_reason: str | None = None) -> dict:
        self._refresh_memory_limit()
        with self._lock:
            now = self._clock()
            remaining = max(0.0, self._boost_until - now)
            quiet = self._may_start_locked(now)
            workers = self._worker_capacity_locked(now)
            denials = {
                name: reason
                for name, (seen, reason) in self._worker_denials.items()
                if now - seen < _WORKER_STATUS_SECONDS
            }
            return {
                "boosted": remaining > 0,
                "automatic_boost": remaining == 0 and self._idle_accelerated_locked(now),
                "workers": workers,
                "effective_workers": min(workers, self._memory_limit // _INDEX_COST.memory_mib),
                "active_workers": self._indexes,
                "admission_paused": not quiet,
                "expires_at": int(self._wall_time() + remaining) if 0 < remaining < float("inf") else None,
                "index_lane_limit": self._index_capacity_locked(now, sharing_import),
                "index_mode": "import" if sharing_import else "idle" if quiet else "foreground",
                "index_blocked_reason": index_blocked_reason or self._index_blocker_locked(sharing_import),
                "foreground_reads": self._foreground_reads,
                "interactive_reads": self._interactive_reads,
                "foreground_writes": self._mutations,
                "workers_status": {
                    name: {
                        "active": self._active_workers.get(name, 0),
                        "waiting_ms": round(1000 * (now - self._waiting_since[name])) if name in denials else None,
                        "blocked_reason": denials.get(name),
                    }
                    for name in sorted(self._active_workers.keys() | denials.keys())
                },
            }

    @property
    def installing(self) -> bool:
        with self._lock:
            return self._installing

    def reserve_installer(self) -> bool:
        with self._lock:
            if self._mutations or self._installing or self._closing:
                return False
            self._installing = True
            self._boost_until = 0.0
            self._notify_change_locked()
            return True

    def drain_background(self, timeout: float = 3.0) -> bool:
        with self._lock:
            return self._lock.wait_for(lambda: self._background == 0, timeout=timeout)

    def release_installer(self) -> None:
        with self._lock:
            self._installing = False
            self._notify_change_locked()
