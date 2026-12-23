"""Watch registered photo folders without putting filesystem probes on request threads."""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass
from time import monotonic

from .source_availability import PhotoSourceProbe, VerifiedSourcePhoto

logger = logging.getLogger("face_manager.photo_source_monitor")
_HEALTHY_INTERVAL = 30.0
_FIRST_RETRY = 3.0
_SLOW_PROBE = 4.0
_MAX_DISCOVERED_ROOTS = 96


@dataclass
class _SourceState:
    due: float = 0.0
    started: float | None = None
    attempts: int = 0
    unavailable: bool = False
    mountpoint: str | None = None
    reason: str | None = None
    retry_requested: bool = False
    rechecking: bool = False
    resume_pending: bool = False
    last_resume: float = float("-inf")
    verified_photo: VerifiedSourcePhoto | None = None


def _contains(root: str, path: str) -> bool:
    try:
        return os.path.commonpath((os.path.normcase(root), os.path.normcase(path))) == os.path.normcase(root)
    except ValueError:
        return False


def _network_path(path: str) -> bool:
    return path.startswith(("//", "\\\\"))


def _blocks_path(root: str, state: _SourceState, path: str) -> bool:
    if state.mountpoint and _contains(root, state.mountpoint):
        root = state.mountpoint
    return state.unavailable and _contains(root, path)


class PhotoSourceMonitor:
    def __init__(
        self,
        *,
        roots: Callable[[], tuple[int, list[str]]],
        probe: Callable[[int, str, threading.Event], PhotoSourceProbe | None],
        publish: Callable[[dict], None],
        recovered: Callable[[int, str], None],
        media_recovered: Callable[[int, str], None] | None = None,
    ) -> None:
        self._roots = roots
        self._probe = probe
        self._publish = publish
        self._recovered = recovered
        self._media_recovered = media_recovered
        self._lock = threading.Lock()
        self._signal = threading.Event()
        self._stop = threading.Event()
        self._worker: threading.Thread | None = None
        self._registered: set[str] = set()
        self._observed: dict[str, None] = {}
        self._sources: dict[str, _SourceState] = {}
        self._active: dict[str, bool] = {}
        self._due = 0.0
        self._generation: int | None = None
        self._revision = 0
        self._last_snapshot = {"unavailable": []}

    def start(self) -> None:
        with self._lock:
            if self._worker is not None and self._worker.is_alive():
                return
            self._stop = threading.Event()
            self._worker = threading.Thread(target=self._run, name="photo-source-monitor", daemon=True)
            self._worker.start()

    @property
    def running(self) -> bool:
        return self._worker is not None and self._worker.is_alive()

    def is_unavailable(self, path: str) -> bool:
        with self._lock:
            matches = [(root, state) for root, state in self._sources.items() if _contains(root, path)]
            blocked = [state for root, state in matches if _blocks_path(root, state, path)]
            if not blocked:
                return False
            # A positively verified, separately mounted subtree may still work.
            return not any(
                not source.unavailable
                and source.mountpoint
                and _contains(source.mountpoint, path)
                and all(other.mountpoint and other.mountpoint != source.mountpoint for other in blocked)
                for _, source in matches
            )

    def request_stop(self) -> None:
        self._stop.set()
        self._signal.set()

    def stop(self, timeout: float = 1.0) -> bool:
        self.request_stop()
        worker = self._worker
        if worker is not None:
            worker.join(timeout)
        return worker is None or not worker.is_alive()

    def invalidate(self) -> None:
        with self._lock:
            self._revision += 1
            self._generation = None
            self._registered.clear()
            self._observed.clear()
            self._sources.clear()
            self._due = 0.0
            self._publish_locked()
        self._signal.set()

    def observe_failure(self, path: str, *, retry_on_reachable: bool = False) -> None:
        """Learn a registered file's folder without performing filesystem I/O here."""
        folder = os.path.dirname(os.path.normpath(path))
        if not folder or self._stop.is_set():
            return
        with self._lock:
            covering = [root for root in self._registered if _contains(root, folder)]
            registered = max(covering, key=len, default=folder)
            # A folder can sit on its own mount below a healthy managed root.
            # When the parent volume is already known offline, group there.
            state = self._sources.get(registered)
            root = registered if state is not None and _blocks_path(registered, state, folder) else folder
            if root not in self._sources:
                if root not in self._registered:
                    if len(self._observed) >= _MAX_DISCOVERED_ROOTS:
                        healthy = next(
                            (
                                candidate
                                for candidate in self._observed
                                if not self._sources[candidate].unavailable and candidate not in self._active
                            ),
                            None,
                        )
                        if healthy is None:
                            return
                        self._observed.pop(healthy)
                        self._sources.pop(healthy)
                    self._observed[root] = None
                self._sources[root] = _SourceState()
            source = self._sources[root]
            if not source.unavailable:
                source.due = min(source.due, monotonic() + _FIRST_RETRY)
            if retry_on_reachable:
                source.resume_pending = True
        self._signal.set()

    def retry(self) -> None:
        with self._lock:
            self._due = 0.0
            for source in self._sources.values():
                source.due = 0.0
                source.retry_requested = True
                source.rechecking = source.unavailable
            self._publish_locked()
        self._signal.set()

    def observe_verified_photo(self, generation: int, photo: VerifiedSourcePhoto) -> None:
        """Use a verified original as fresh evidence for unavailable sources."""
        wake = False
        with self._lock:
            if self._generation != generation or self._stop.is_set():
                return
            for root, source in self._sources.items():
                if not source.unavailable or not _contains(root, photo.path):
                    continue
                # The first proof accelerates the probe. Subsequent reads may
                # improve the evidence without continuously rescheduling it.
                if source.verified_photo is None:
                    source.retry_requested = True
                    source.due = 0.0
                    wake = True
                source.verified_photo = photo
        if wake:
            self._signal.set()

    def verified_photo(self, generation: int, root: str) -> VerifiedSourcePhoto | None:
        with self._lock:
            source = self._sources.get(root)
            return source.verified_photo if self._generation == generation and source else None

    def _snapshot_locked(self) -> dict:
        groups: dict[str, tuple[list[str], set[str]]] = {}
        for path, state in sorted(self._sources.items()):
            if state.unavailable:
                label = state.mountpoint or path
                folders, reasons = groups.setdefault(label, ([], set()))
                folders.append(path)
                if state.reason:
                    reasons.add(state.reason)
        return {
            "unavailable": [
                {"path": label, "folders": paths, **({"reasons": sorted(reasons)} if reasons else {})}
                for label, (paths, reasons) in groups.items()
            ],
            **({"rechecking": True} if any(state.rechecking for state in self._sources.values()) else {}),
        }

    def snapshot(self) -> dict:
        with self._lock:
            return self._snapshot_locked()

    def _publish_locked(self) -> None:
        snapshot = self._snapshot_locked()
        if snapshot != self._last_snapshot:
            self._last_snapshot = snapshot
            self._publish(snapshot)

    def _refresh_roots(self) -> None:
        with self._lock:
            revision = self._revision
            if monotonic() < self._due:
                return
            self._due = monotonic() + _HEALTHY_INTERVAL
        try:
            generation, roots = self._roots()
        except Exception:
            logger.debug("Photo source list unavailable", exc_info=True)
            return
        with self._lock:
            if self._revision != revision:
                return
            self._generation = generation
            self._registered = set(roots)
            selected = self._registered | self._observed.keys()
            self._sources = {root: self._sources.get(root, _SourceState()) for root in selected}
            self._publish_locked()

    def _run(self) -> None:
        while not self._stop.is_set():
            self._signal.clear()
            self._refresh_roots()
            with self._lock:
                now = monotonic()
                for path, state in sorted(
                    self._sources.items(),
                    key=lambda entry: (
                        not entry[1].rechecking,
                        entry[1].due,
                        entry[0],
                    ),
                ):
                    network = _network_path(path)
                    lane_active = sum(uses_network == network for uses_network in self._active.values())
                    if path in self._active:
                        if state.started is not None and now - state.started >= _SLOW_PROBE:
                            state.unavailable = True
                    elif self._generation is not None and state.due <= now and lane_active < (1 if network else 3):
                        self._active[path] = network
                        state.started = now
                        state.retry_requested = False
                        threading.Thread(
                            target=self._check,
                            args=(self._generation, self._revision, path, state, self._stop),
                            name="photo-source-probe",
                            daemon=True,
                        ).start()
                self._publish_locked()
            self._signal.wait(1)

    def _check(self, generation: int, revision: int, path: str, state: _SourceState, stop: threading.Event) -> None:
        result = None
        completed = False
        try:
            result = self._probe(generation, path, stop)
            completed = True
        except Exception:
            logger.debug("Photo source probe interrupted", exc_info=True)
        resume = False
        media_scope = path
        with self._lock:
            current = (
                self._sources.get(path) is state
                and revision == self._revision
                and self._generation == generation
                and not stop.is_set()
            )
            if current and completed and result is None:
                # The folder was removed or its last photo was relinked.
                self._observed.pop(path, None)
                del self._sources[path]
                self._publish_locked()
            elif current:
                state.started = None
                now = monotonic()
                if result is None:
                    next_due = now + _FIRST_RETRY
                elif result.available:
                    if state.unavailable and state.mountpoint and _contains(path, state.mountpoint):
                        media_scope = state.mountpoint
                    resume = state.unavailable or (state.resume_pending and now - state.last_resume >= 60.0)
                    state.resume_pending = state.resume_pending or state.unavailable
                    state.unavailable = False
                    state.attempts = 0
                    state.mountpoint = result.mountpoint
                    state.reason = None
                    next_due = now + _HEALTHY_INTERVAL
                else:
                    state.unavailable = True
                    mountpoint = result.mountpoint
                    state.mountpoint = mountpoint if mountpoint and os.path.dirname(mountpoint) != mountpoint else None
                    state.reason = result.reason
                    state.attempts = min(5, state.attempts + 1)
                    next_due = now + min(_HEALTHY_INTERVAL, _FIRST_RETRY * 2 ** (state.attempts - 1))
                # A retry requested during this probe needs a new check.
                if not state.retry_requested:
                    state.due = next_due
                    state.rechecking = False
                self._publish_locked()
        resumed = False
        try:
            if resume:
                self._recovered(generation, path)
                resumed = True
                if self._media_recovered is not None:
                    self._media_recovered(generation, media_scope)
        except Exception:
            logger.debug("Could not wake work for a returning photo source", exc_info=True)
        finally:
            with self._lock:
                self._active.pop(path, None)
                if resume and revision == self._revision and state is self._sources.get(path):
                    state.resume_pending = not resumed
                    if resumed:
                        state.last_resume = monotonic()
                    else:
                        state.due = min(state.due, monotonic() + _FIRST_RETRY)
            self._signal.set()
