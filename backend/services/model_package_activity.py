"""Keep the last observed model setup operation available to all local views."""

import re
from collections.abc import Callable
from datetime import datetime, timezone
from threading import Lock
from uuid import uuid4


class ModelPackageActivity:
    def __init__(self) -> None:
        self._lock = Lock()
        self._snapshot: dict | None = None

    def status(self, check_installed: Callable[[], bool]) -> dict:
        # A phase update mutates the current record; starting or finishing
        # replaces it. Only repeat the filesystem probe if the record changed.
        with self._lock:
            previous = self._snapshot
        installed = check_installed()
        with self._lock:
            current = self._snapshot
            operation = current.copy() if current else None
        if current is not previous:
            # Keep this snapshot even if a further operation starts during the
            # one retry. Do not pair a new completion with an earlier probe.
            installed = check_installed()
        return {"installed": installed, **({"operation": operation} if operation else {})}

    def begin(self, method: str, phase: str, total_bytes: int | None = None, *, request_id: str | None = None) -> None:
        correlation = {}
        if request_id is not None and len(request_id) == 32 and re.fullmatch(r"[0-9a-f]{32}", request_id):
            correlation["request_id"] = request_id
        with self._lock:
            self._snapshot = {
                "id": uuid4().hex,
                "method": method,
                "state": "running",
                "phase": phase,
                "received_bytes": 0 if total_bytes else None,
                "total_bytes": total_bytes,
                **correlation,
            }

    def progress(self, phase: str, received_bytes: int | None = None, total_bytes: int | None = None) -> None:
        with self._lock:
            if self._snapshot and self._snapshot["state"] == "running":
                self._snapshot.update(phase=phase, received_bytes=received_bytes, total_bytes=total_bytes)

    def finish(self, error: str | None = None) -> None:
        with self._lock:
            if not self._snapshot or self._snapshot["state"] != "running":
                return
            self._snapshot = {
                "id": self._snapshot["id"],
                "method": self._snapshot["method"],
                "state": "failed" if error else "completed",
                "finished_at": datetime.now(timezone.utc).isoformat(),
                **({"error": error} if error else {}),
                **({"request_id": self._snapshot["request_id"]} if "request_id" in self._snapshot else {}),
            }
