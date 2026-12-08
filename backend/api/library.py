"""Coordinate API operations with replacement of the active library."""

import threading
from itertools import count
from contextlib import contextmanager

from fastapi import HTTPException

from ..services.events import publish_cluster_change

# Serializes database replacement with cluster mutations and album writes.
write_lock = threading.RLock()
# Also guards pending image geometry in the API during a library change.
state_lock = threading.Lock()
_readers = threading.Condition(state_lock)
_active_reads = 0
_restore_requested = False
restoring = False
generation = 0
recovery_required = False
_background_revisions = count(1)


def get_generation(expected: int | None = None) -> int:
    with state_lock:
        if recovery_required:
            raise HTTPException(503, "Die Bibliothek muss nach einer unterbrochenen Wiederherstellung repariert werden.")
        if restoring or (
            expected is not None and expected != generation
        ):
            raise HTTPException(
                status_code=409,
                detail="Die Bibliothek wird gewechselt. Bitte versuche es erneut.",
            )
        return generation


def start_read() -> None:
    global _active_reads
    with _readers:
        if recovery_required:
            raise HTTPException(503, "Die Bibliothek muss nach einer unterbrochenen Wiederherstellung repariert werden.")
        if restoring or _restore_requested:
            raise HTTPException(409, "Die Bibliothek wird gewechselt. Bitte versuche es erneut.")
        _active_reads += 1


def finish_read() -> None:
    global _active_reads
    with _readers:
        _active_reads -= 1
        if _active_reads == 0:
            _readers.notify_all()


def drain_reads(timeout: float = 0.4) -> bool:
    with _readers:
        return _readers.wait_for(lambda: _active_reads == 0, timeout)


@contextmanager
def reserve_restore():
    """Close read admission before the caller waits for the library writer."""
    global _restore_requested
    with _readers:
        if _restore_requested or restoring:
            raise HTTPException(409, "Die Bibliothek wird gewechselt. Bitte versuche es erneut.")
        _restore_requested = True
    try:
        if not drain_reads():
            raise HTTPException(409, "Eine Bibliotheksansicht wird noch geladen. Bitte versuche es erneut.")
        yield
    finally:
        with _readers:
            _restore_requested = False


def set_recovery_required(required: bool) -> None:
    global recovery_required, generation
    with state_lock:
        if recovery_required != required:
            recovery_required = required
            generation += 1


def publish_active_cluster_change(reason: str, *, source: str | None = None) -> None:
    with state_lock:
        if not restoring and not recovery_required:
            if source is None:
                publish_cluster_change(reason)
            else:
                publish_cluster_change(reason, source=source, revision=next(_background_revisions))
