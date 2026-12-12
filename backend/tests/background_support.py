"""Helpers for tests whose actions start background library work."""

import time

from backend import app

_ACTIVE = ("queued", "running", "paused", "cancelling")


def stop_background_tasks(timeout: float = 120.0) -> None:
    """Cancel queued placement or regroup work and wait until none runs.

    Call it before a temporary library folder is removed: a task that still runs
    would otherwise fail on the missing file or write into the folder while it
    is being deleted.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        task = app.auto_cluster_queue.snapshot().get("task")
        if task is None or task.get("status") not in _ACTIVE:
            return
        if task.get("status") != "cancelling":
            app.auto_cluster_queue.cancel(task["id"])
        time.sleep(0.01)
