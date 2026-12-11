"""Let a long read-only background pass wait for foreground reads instead of restarting."""

from collections.abc import Callable
from time import monotonic, sleep

# A paused pass keeps its read snapshot open, which holds back WAL checkpoints.
# Bound the extra time so browsing does not keep the snapshot indefinitely.
MAX_PAUSE_SECONDS = 60.0
CHECK_SECONDS = 0.05


class YieldingPass:
    """Gate one pass: continue while publishing is allowed, pause while only reads block it.

    ``may_publish`` is the strict gate for the final write and implies
    ``may_continue``. ``may_continue`` turns false for changes that make the
    result obsolete, such as writes or a stopping worker; the pass then stops.
    Without ``may_continue`` any blocked publication stops the pass. A pass
    stops as well once it has paused for ``max_pause_seconds`` in total.
    """

    def __init__(
        self,
        may_publish: Callable[[], bool] | None,
        may_continue: Callable[[], bool] | None = None,
        *,
        obsolete: Callable[[], bool] = lambda: False,
        max_pause_seconds: float | None = None,
        check_seconds: float | None = None,
        clock: Callable[[], float] = monotonic,
        wait: Callable[[float], None] | None = None,
    ) -> None:
        self._may_publish = may_publish or (lambda: True)
        self._may_continue = may_continue
        self._obsolete = obsolete
        self._max_pause = MAX_PAUSE_SECONDS if max_pause_seconds is None else max_pause_seconds
        self._check_seconds = CHECK_SECONDS if check_seconds is None else check_seconds
        self._clock = clock
        self._wait = sleep if wait is None else wait
        self._next_check = float("-inf")
        self.paused_seconds = 0.0

    def __call__(self) -> bool:
        """Cheap cancellation check for tight loops; consults the gates periodically."""
        if self._clock() < self._next_check:
            return True
        return self.wait_until_publishable()

    def wait_until_publishable(self) -> bool:
        """Return True once publishing is allowed, False if the pass must stop."""
        while True:
            if self._obsolete():
                return False
            if self._may_publish():
                self._next_check = self._clock() + self._check_seconds
                return True
            if (self._may_continue is None or self.paused_seconds >= self._max_pause
                    or not self._may_continue()):
                return False
            started = self._clock()
            self._wait(self._check_seconds)
            self.paused_seconds += max(0.0, self._clock() - started)
