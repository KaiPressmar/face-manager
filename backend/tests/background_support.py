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
    # A deferred regroup can still start against the next test's library
    # even when the queue is already idle.
    app.idle_recluster_scheduler.clear()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        # A finished task's worker still notifies listeners and may promote pending work, which
        # reads the library; only an exited worker leaves the folder alone.
        if app.auto_cluster_queue.is_idle():
            return
        task = app.auto_cluster_queue.snapshot().get("task")
        if task is not None and task.get("status") in _ACTIVE and task.get("status") != "cancelling":
            app.auto_cluster_queue.cancel(task["id"])
        time.sleep(0.01)
