"""Let a long read-only background pass yield to foreground work instead of restarting."""

from collections.abc import Callable
from time import monotonic, sleep

# A paused pass keeps its read snapshot open, which holds back WAL checkpoints.
# After this much pausing in total a pass stops yielding to reads and finishes.
MAX_PAUSE_SECONDS = 60.0
CHECK_SECONDS = 0.05
# While reads keep arriving, a pass pauses about as long as its last quantum of
# work ran, but never longer than this, so that it still finishes (#273).
MAX_YIELD_SECONDS = 0.5


class YieldingPass:
    """Gate one pass: run while publishing is allowed, yield while only reads block it.

    ``may_publish`` is the strict gate for a quiet library. ``may_continue``
    turns false for changes that make the result obsolete, such as writes or a
    stopping worker; the pass then stops. Without ``may_continue`` any blocked
    publication stops the pass. While ``may_continue`` holds and
    ``may_progress`` (default: always) reports that only reads block the pass,
    the pass alternates short pauses with short quanta of work, so a steady
    stream of reads slows it down but cannot starve it. ``may_progress`` false,
    for example during a foreground write, pauses the pass completely. Once the
    pass has paused for ``max_pause_seconds`` in total it stops yielding to reads.
    ``wait_until_publishable()`` without ``strict=False`` is the strict gate
    before a write: it waits for ``may_publish`` and stops after the budget.
    """

    def __init__(
        self,
        may_publish: Callable[[], bool] | None,
        may_continue: Callable[[], bool] | None = None,
        *,
        may_progress: Callable[[], bool] | None = None,
        obsolete: Callable[[], bool] = lambda: False,
        max_pause_seconds: float | None = None,
        check_seconds: float | None = None,
        clock: Callable[[], float] = monotonic,
        wait: Callable[[float], None] | None = None,
    ) -> None:
        self._may_publish = may_publish or (lambda: True)
        self._may_continue = may_continue
        self._may_progress = may_progress
        self._obsolete = obsolete
        self._max_pause = MAX_PAUSE_SECONDS if max_pause_seconds is None else max_pause_seconds
        self._check_seconds = CHECK_SECONDS if check_seconds is None else check_seconds
        self._clock = clock
        self._wait = sleep if wait is None else wait
        self._next_check = float("-inf")
        self._granted_at: float | None = None
        self._owed_pause = 0.0
        self._yield_to_reads = True
        self.paused_seconds = 0.0
        # Why the pass stopped, for diagnostics: obsolete, write, blocked or pause_budget.
        self.stop_reason: str | None = None

    def __call__(self) -> bool:
        """Cheap check for tight loops: consults the gates periodically and yields to reads."""
        if self._clock() < self._next_check:
            return True
        return self.wait_until_publishable(strict=False)

    def stop_yielding_to_reads(self) -> None:
        """Run at full speed while only reads block: someone is waiting for this result."""
        self._yield_to_reads = False

    def _grant(self) -> bool:
        now = self._clock()
        self._granted_at = now
        self._next_check = now + self._check_seconds
        return True

    def wait_until_publishable(self, *, strict: bool = True) -> bool:
        """Return True once the pass may go on, False if it must stop.

        Strictly, only ``may_publish`` lets it go on, and a pass that has paused
        for the whole budget stops. Otherwise reads only slow it down (see above).
        """
        if self._granted_at is not None:
            # Should reads block the pass now, it owes a pause as long as its last quantum of work.
            ran = max(0.0, self._clock() - self._granted_at)
            self._owed_pause = min(MAX_YIELD_SECONDS, max(self._check_seconds, ran))
            self._granted_at = None
        paused = 0.0
        while True:
            if self._obsolete():
                self.stop_reason = "obsolete"
                return False
            if self._may_publish():
                return self._grant()
            if self._may_continue is None:
                self.stop_reason = "blocked"
                return False
            if strict and self.paused_seconds >= self._max_pause:
                self.stop_reason = "pause_budget"
                return False
            if not self._may_continue():
                self.stop_reason = "write"
                return False
            if not strict and (self._may_progress is None or self._may_progress()):
                if (
                    not self._yield_to_reads
                    or paused + 1e-9 >= self._owed_pause
                    or self.paused_seconds >= self._max_pause
                ):
                    return self._grant()
            started = self._clock()
            self._wait(self._check_seconds)
            elapsed = max(0.0, self._clock() - started)
            paused += elapsed
            self.paused_seconds += elapsed
