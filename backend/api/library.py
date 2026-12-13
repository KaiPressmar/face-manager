"""Coordinate API operations with replacement of the active library."""

import sqlite3
import threading
from itertools import count
from contextlib import contextmanager

from fastapi import HTTPException

from ..services.events import publish_cluster_change
from ..services.lock_monitor import MonitoredLock

# Serializes database replacement with cluster mutations and album writes.
write_lock = MonitoredLock("library.write_lock", threading.RLock())
# Also guards pending image geometry in the API during a library change. The
# event loop takes it for every request: hold it only for in-memory updates.
state_lock = MonitoredLock("library.state_lock")
_readers = threading.Condition(state_lock)
_active_reads = 0
_restore_requested = False
restoring = False
generation = 0
recovery_required = False
recovery_reason: str | None = None
_background_revisions = count(1)
RECOVERY_REASON_INTERRUPTED_RESTORE = "interrupted_restore"
RECOVERY_REASON_LIBRARY_NEWER_THAN_APP = "library_newer_than_app"
_RECOVERY_MESSAGES = {
    RECOVERY_REASON_INTERRUPTED_RESTORE: "Die Bibliothek muss nach einer unterbrochenen Wiederherstellung repariert werden.",
    RECOVERY_REASON_LIBRARY_NEWER_THAN_APP: (
        "Diese Bibliothek wurde mit einer neueren Version von Face Manager gespeichert. "
        "Installiere die aktuelle Version von Face Manager, um sie wieder zu öffnen. "
        "Die Bibliothek bleibt unverändert."
    ),
}


def recovery_message() -> str:
    """Explain why the library cannot be opened right now."""
    return _RECOVERY_MESSAGES.get(recovery_reason or "", _RECOVERY_MESSAGES[RECOVERY_REASON_INTERRUPTED_RESTORE])


def get_generation(expected: int | None = None) -> int:
    with state_lock:
        if recovery_required:
            raise HTTPException(503, recovery_message())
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
            raise HTTPException(503, recovery_message())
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


def set_recovery_required(required: bool, reason: str | None = None) -> None:
    """Close or reopen the library; a closed library reports why it is closed."""
    global recovery_required, recovery_reason, generation
    with state_lock:
        recovery_reason = (reason or RECOVERY_REASON_INTERRUPTED_RESTORE) if required else None
        if recovery_required != required:
            recovery_required = required
            generation += 1


def _current_persons_revision() -> str | None:
    """Best effort: without a revision clients fall back to the reason of the event."""
    if restoring or recovery_required:
        return None
    from ..services.person_directory import person_list_revision

    try:
        return person_list_revision()
    except (sqlite3.Error, OSError):
        return None


def publish_active_cluster_change(reason: str, *, source: str | None = None) -> None:
    persons_revision = _current_persons_revision()  # Reads the database: never under the state lock.
    # Publishing only reads the library epoch without its lock and hands the
    # payload to the event loop, so this stays short under the state lock.
    with state_lock:
        if not restoring and not recovery_required:
            if source is None:
                publish_cluster_change(reason, persons_revision=persons_revision)
            else:
                publish_cluster_change(
                    reason, source=source, revision=next(_background_revisions), persons_revision=persons_revision)
