"""Share one in-flight source read for registered preview requests."""

import asyncio
from collections import deque
from concurrent.futures import CancelledError as WorkerCancelled
from concurrent.futures import Future
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from typing import Awaitable, Callable


@dataclass(frozen=True)
class PreviewRequest:
    preview_id: int
    box: tuple[int, int, int, int] | None
    needs_geometry: bool = field(compare=False)
    video_time_ms: int | None = None


class PreviewQueueFull(Exception):
    """A single source already has as many subscribers as the source pool."""


class PreviewBatch:
    """Pending derivatives and subscribers for one immutable source snapshot."""

    def __init__(self, limit: int):
        self._limit = limit
        self._lock = Lock()
        self._requests: dict[PreviewRequest, Future[Path]] = {}
        self._pending: deque[PreviewRequest] = deque()
        self._subscribers = 0
        self._sealed = False
        self._failure: Exception | None = None

    def add(self, request: PreviewRequest) -> Future[Path] | None:
        with self._lock:
            if self._sealed:
                return None
            result = self._requests.get(request)
            if self._subscribers >= self._limit or (result is None and len(self._requests) >= self._limit):
                raise PreviewQueueFull()
            if result is None:
                result = self._requests[request] = Future()
                self._pending.append(request)
            self._subscribers += 1
            return result

    def detach(self) -> bool:
        with self._lock:
            self._subscribers -= 1
            return self._subscribers == 0

    def take(self) -> PreviewRequest | None:
        with self._lock:
            if not self._sealed and self._pending:
                return self._pending.popleft()
            self._sealed = True
            return None

    def check_active(self) -> None:
        with self._lock:
            if self._failure is not None:
                raise self._failure

    def finish(self, request: PreviewRequest, result: Path | Exception) -> None:
        with self._lock:
            future = self._requests[request]
            if future.done():
                return
            if isinstance(result, Exception):
                future.set_exception(result)
            else:
                future.set_result(result)

    def fail(self, error: Exception) -> None:
        with self._lock:
            self._sealed = True
            self._failure = error
            self._pending.clear()
            for future in self._requests.values():
                if not future.done():
                    future.set_exception(error)


class PreviewRequests:
    """Enroll followers before the bounded source pool sees any work."""

    def __init__(self, limit: int):
        self._limit = limit
        self._batches: dict[tuple[asyncio.AbstractEventLoop, int, int, str], PreviewBatch] = {}
        self._tasks: dict[PreviewBatch, asyncio.Task] = {}

    async def request(
        self,
        generation: int,
        image_id: int,
        content_hash: str,
        request: PreviewRequest,
        run: Callable[[PreviewBatch], Awaitable[None]],
    ) -> Path:
        key = (asyncio.get_running_loop(), generation, image_id, content_hash)
        batch = self._batches.get(key)
        result = batch.add(request) if batch is not None else None
        if result is None:
            batch = self._batches[key] = PreviewBatch(self._limit)
            result = batch.add(request)
            self._tasks[batch] = asyncio.create_task(self._run(key, batch, run))
        assert batch is not None and result is not None
        wrapped = asyncio.wrap_future(result)
        try:
            return await asyncio.shield(wrapped)
        except asyncio.CancelledError:
            # The batch may still be serving other requests for this derivative.
            wrapped.add_done_callback(lambda future: None if future.cancelled() else future.exception())
            raise
        finally:
            if batch.detach():
                # Cancel queued work when the last subscriber leaves. A running
                # source read can finish, but the batch can no longer publish.
                task = self._tasks.pop(batch, None)
                if task is not None:
                    batch.fail(WorkerCancelled())
                    task.cancel()
                if self._batches.get(key) is batch:
                    del self._batches[key]

    async def _run(self, key, batch: PreviewBatch, run: Callable[[PreviewBatch], Awaitable[None]]) -> None:
        try:
            await run(batch)
        except asyncio.CancelledError:
            batch.fail(WorkerCancelled())
        except Exception as error:
            batch.fail(error)
        finally:
            self._tasks.pop(batch, None)
            if self._batches.get(key) is batch:
                del self._batches[key]
