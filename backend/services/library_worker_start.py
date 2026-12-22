"""Wait for restore to finish before starting library workers."""

from __future__ import annotations

from asyncio import sleep
from collections.abc import Callable
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from .lock_monitor import MonitoredLock


class RecoveryState(Protocol):
    recovery_required: bool
    restoring: bool
    write_lock: MonitoredLock


async def start_workers_after_recovery(library: RecoveryState, on_recovered: Callable[[], None]) -> None:
    """Run the startup callback once, under the writer lock, when recovery is complete."""
    while True:
        if not library.recovery_required and library.write_lock.acquire(blocking=False):
            try:
                # Restore may have changed the state between the first check and this lock.
                if not library.restoring and not library.recovery_required:
                    on_recovered()
                    return
            finally:
                library.write_lock.release()
        await sleep(0.25)
