"""Run reachability checks outside the process that owns the library."""

from __future__ import annotations

import json
import os
import tempfile
import threading
from dataclasses import asdict
from pathlib import Path

from .shared_sync_io import SharedSyncProcess
from .source_availability import PhotoSourceProbe, SourceExpectation

_PROBE_SECONDS = 7.0
_MAX_CHILDREN = 8
_lock = threading.Lock()
_active: set[str] = set()
_children: dict[str, SharedSyncProcess] = {}


def probe_photo_source_isolated(
    path: str | Path,
    *,
    expected: SourceExpectation,
    stop: threading.Event | None = None,
) -> PhotoSourceProbe:
    """Kill a slow probe, retaining a bounded registry of children awaiting exit."""
    path = os.fspath(path)
    key = os.path.normcase(os.path.normpath(path))
    unavailable = PhotoSourceProbe(False, reason="Der Bilderordner konnte nicht rechtzeitig geprüft werden.")
    stopped = stop or threading.Event()
    with _lock:
        for previous in _children.keys() - _active:
            child = _children[previous]
            child.poll()
            if not child.busy:
                del _children[previous]
        if stopped.is_set() or key in _children or len(_children) >= _MAX_CHILDREN:
            return unavailable
        child = SharedSyncProcess(timeout_seconds=_PROBE_SECONDS, publish_capable=False)
        _children[key] = child
        _active.add(key)
    try:
        with tempfile.TemporaryDirectory(prefix="face-manager-photo-source-") as directory:
            request = Path(directory) / "probe.json"
            request.write_text(
                json.dumps({"action": "photo_source_probe", "path": path, "expected": asdict(expected)}),
                encoding="utf-8",
            )
            child.start([str(request)])
            while not stopped.is_set():
                result = child.poll()
                if result is not None:
                    if result.status != "ok" or result.payload is None:
                        return unavailable
                    data = result.payload
                    return PhotoSourceProbe(
                        bool(data["available"]),
                        tuple(data["root_identity"]) if data["root_identity"] else None,
                        data["mountpoint"],
                        data["reason"],
                        observed_mounts=tuple(data["observed_mounts"]),
                        verified_original=bool(data.get("verified_original", False)),
                    )
                stopped.wait(0.025)
        return unavailable
    except (OSError, KeyError, TypeError, ValueError):
        return unavailable
    finally:
        child.stop(0)
        with _lock:
            _active.discard(key)
            if not child.busy:
                del _children[key]
