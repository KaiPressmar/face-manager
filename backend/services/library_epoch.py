"""Identity of the active library and the fence for publishing its snapshots."""

from collections.abc import Iterator
from contextlib import contextmanager
from uuid import uuid4

from .lock_monitor import MonitoredLock


class LibraryEpochBusyError(RuntimeError):
    """A publisher or library replacement holds the epoch fence."""


# Keep the diagnostics label used by the existing lock-chain instrumentation.
_epoch_lock = MonitoredLock("person_suggestion_epoch_lock")
_epoch = uuid4().hex


def get_library_epoch() -> str:
    """Read the identity without waiting for a publisher.

    Callers may already hold the library writer or state lock. Use the guard
    before acquiring a SQLite writer slot if the identity must stay stable.
    """
    return _epoch


@contextmanager
def library_epoch_guard(*, interactive: bool = False) -> Iterator[str]:
    """Hold the epoch stable for publication or a guarded write.

    Check scheduler or queue readiness outside the guard. Those checks can
    take other locks, while interactive callers have only a short wait budget.
    """
    if not _epoch_lock.acquire(timeout=0.15 if interactive else -1):
        raise LibraryEpochBusyError()
    try:
        yield _epoch
    finally:
        _epoch_lock.release()


def invalidate_library_epoch() -> None:
    """Invalidate issued tokens and snapshots when the library is replaced."""
    global _epoch
    with library_epoch_guard():
        _epoch = uuid4().hex
