"""Warm the first reads, then keep the filename candidate list built while idle.

The first call after a start (or after any image, person or setting change)
builds the whole candidate list: one SQL read plus a file check and a name
preview per photo. For a large library that is more than a second. The page
and the count both wait for it, so the unfiltered, newest-first list is built
ahead of time in a low-priority thread:

* once, right at the start (without waiting for an idle backend or a work
  slot, so the first count of a large library joins or hits it), and
* again after an invalidation, but only while the page was used recently,
  so a library nobody renames from is not rebuilt after every change.

The same thread first fills the caches of the folder list and the first photo
page (``startup_read_warmup``). Slow background passes wait for these
start-up reads (``wait_for_startup_reads``), so the first page loads after a
start do not share the CPU with them.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext

from . import filename_rename, startup_read_warmup

logger = logging.getLogger("face_manager.rename_candidate_warmup")


class RenameCandidateWarmup:
    def __init__(
        self,
        is_idle: Callable[[], bool],
        *,
        work_slot: Callable[[], AbstractContextManager[bool]] = lambda: nullcontext(True),
        warm: Callable[[], object] = filename_rename.warm_default_filename_rename_candidates,
        is_cached: Callable[[], bool] = filename_rename.default_filename_rename_candidates_cached,
        last_used: Callable[[], float] = filename_rename.last_candidate_request_at,
        startup_reads: Callable[[], object] | None = startup_read_warmup.warm_startup_reads,
        clock: Callable[[], float] = time.monotonic,
        startup_delay_seconds: float = 0.0,
        first_build_patience_seconds: float = 0.0,
        poll_seconds: float = 15.0,
        recent_use_seconds: float = 1800.0,
    ) -> None:
        self._is_idle = is_idle
        self._work_slot = work_slot
        self._warm = warm
        self._is_cached = is_cached
        self._last_used = last_used
        self._startup_reads = startup_reads
        self._clock = clock
        self._startup_delay = max(0.0, startup_delay_seconds)
        self._first_build_patience = max(0.0, first_build_patience_seconds)
        self._poll = max(0.01, poll_seconds)
        self._recent_use = recent_use_seconds
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._first_warm_done = False
        self._startup_reads_done = threading.Event()

    def start(self) -> None:
        """Start the daemon thread once; later calls do nothing."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._startup_reads_done.clear()
            self._thread = threading.Thread(target=self._run, name="rename-candidate-warmup", daemon=True)
            self._thread.start()

    def stop(self, timeout: float = 2.0) -> bool:
        self._stop.set()
        with self._lock:
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)
        return thread is None or not thread.is_alive()

    def wait_for_startup_reads(self, timeout: float, keep_waiting: Callable[[], bool] = lambda: True) -> bool:
        """Wait until the first reads after a start are warm; True if they are.

        Gives up after ``timeout`` seconds, once ``keep_waiting`` turns false
        or when the thread does not run, so waiting work never stalls.
        """
        deadline = self._clock() + max(0.0, timeout)
        while not self._startup_reads_done.is_set():
            with self._lock:
                thread = self._thread
            remaining = deadline - self._clock()
            if thread is None or not thread.is_alive() or remaining <= 0 or not keep_waiting():
                break
            self._startup_reads_done.wait(min(0.1, remaining))
        return self._startup_reads_done.is_set()

    def due(self) -> bool:
        """Whether the default list should be built now (ignoring idleness)."""
        if self._is_cached():
            return False
        if not self._first_warm_done:
            return True
        return self._clock() - self._last_used() < self._recent_use

    def warm_once(self) -> bool:
        """Build the list if it is due and a slot is free.

        The first build does not wait for an idle backend: the start-up work
        that keeps it busy is what makes the first request slow. Later
        rebuilds (after invalidations) do.
        """
        if not self.due() or (self._first_warm_done and not self._is_idle()):
            return False
        with self._work_slot() as admitted:
            if not admitted or self._stop.is_set():
                return False
            started = self._clock()
            self._warm()
            logger.info("Warmed the filename candidate list in %.2f s", self._clock() - started)
        self._first_warm_done = True
        return True

    def _first_build(self) -> None:
        """Build the list once at the start, even when the work scheduler stays closed.

        Start-up work and repairs keep the scheduler's slot taken or its gate
        shut, and the first request would then build the same list on its own,
        slower and later. The build therefore runs without a slot, as that
        request would (after ``first_build_patience_seconds`` of waiting for one).
        """
        deadline = self._clock() + self._first_build_patience
        while not self._stop.is_set():
            try:
                if not self.due():
                    return
                if self._clock() >= deadline:
                    started = self._clock()
                    self._warm()
                    self._first_warm_done = True
                    logger.info("Warmed the filename candidate list in %.2f s", self._clock() - started)
                    return
                if self.warm_once():
                    return
            except Exception:
                logger.warning("Could not warm the filename candidate list", exc_info=True)
                return
            self._stop.wait(0.2)

    def _run(self) -> None:
        try:
            if not self._stop.wait(self._startup_delay):
                self._warm_startup()
        finally:
            self._startup_reads_done.set()
        self._poll_loop()

    def _warm_startup(self) -> None:
        # The candidate list is the slowest first read (and the first one the
        # scale harness asks for), so it goes before the other reads.
        self._first_build()
        if self._startup_reads is not None:
            try:
                # Plain reads, like the requests they prepare: they run even
                # when the scheduler keeps its slot closed during start-up.
                with self._work_slot():
                    if not self._stop.is_set():
                        started = self._clock()
                        self._startup_reads()
                        logger.info("Warmed the first reads in %.2f s", self._clock() - started)
            except Exception:
                logger.warning("Could not warm the first reads", exc_info=True)

    def _poll_loop(self) -> None:
        while not self._stop.is_set():
            wait = self._poll
            try:
                self.warm_once()
            except Exception:
                logger.warning("Could not warm the filename candidate list", exc_info=True)
                wait = self._poll * 4
            self._stop.wait(wait)
