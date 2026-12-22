"""Keep the last observed model setup operation available to all local views."""

from datetime import datetime, timezone
from threading import Lock
from uuid import uuid4


class ModelPackageActivity:
    def __init__(self) -> None:
        self._lock = Lock()
        self._snapshot: dict | None = None

    def snapshot(self) -> dict:
        with self._lock:
            return {"operation": self._snapshot.copy()} if self._snapshot else {}

    def begin(self, method: str, phase: str, total_bytes: int | None = None) -> None:
        with self._lock:
            self._snapshot = {
                "id": uuid4().hex, "method": method, "state": "running", "phase": phase,
                "received_bytes": 0 if total_bytes else None, "total_bytes": total_bytes,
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
                "id": self._snapshot["id"], "method": self._snapshot["method"],
                "state": "failed" if error else "completed",
                "finished_at": datetime.now(timezone.utc).isoformat(),
                **({"error": error} if error else {}),
            }
