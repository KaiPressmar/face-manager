"""Decode import photos in helper processes so a native decoder crash spares the app.

Each helper is a long-lived child process of the same installation. It opens
the photo itself, decodes it exactly like the in-process path and hands the
RGB pixels back through a shared-memory block that this process owns, creates
and unlinks. A helper that dies or hangs while decoding a photo is replaced
and the photo is tried once more in a fresh helper. When that helper dies as
well, the photo is reported as an interrupted analysis and the import goes on.

Face detection stays in the app process: one model instance shares the
import's compute budget, and only the decoder runs in isolation.
"""

from __future__ import annotations

import atexit
import json
import logging
import mmap
import os
import struct
import subprocess
import sys
import threading
from contextlib import contextmanager
from dataclasses import asdict
from multiprocessing import shared_memory
from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image, ImageFile, UnidentifiedImageError

from .import_inflight import AnalysisInterrupted

logger = logging.getLogger("face_manager.decode_workers")

# Helpers run this module without the pipeline; keep recovering truncated JPEGs.
ImageFile.LOAD_TRUNCATED_IMAGES = True

ISOLATION_ENV = "FACE_MANAGER_DECODE_ISOLATION"
DECODE_TIMEOUT_SECONDS = 180.0
START_TIMEOUT_SECONDS = 60.0
_STOP_SECONDS = 2.0
# Crashes on this many photos in a row point at the helpers, not the photos.
SYSTEMIC_CRASH_LIMIT = 3
_SHM_DIRECTORY = Path("/dev/shm")
# Pillow memory blocks (16 MiB each) a helper keeps for the next photo. Without
# them the allocator returns every block after a decode and the next decode
# pays for fresh pages, which made a 12 MP decode about a third slower.
_RETAINED_PIXEL_BLOCKS = 8
_MAX_MESSAGE_BYTES = 1024 * 1024
_HEADER = struct.Struct("<I")
_CHANGED_MESSAGE = "Die Datei wurde während des Imports geändert."
_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_UBUNTU_APP_ROOT = Path("/opt/face-manager")

Decoded = tuple[np.ndarray, "tuple[int, int, int] | None", "str | None"]


class SourceChangedError(OSError):
    """Signal that a file no longer matches the version selected for import."""


class ImageDecodeError(OSError):
    """Signal that an accessible file could not be decoded as an image."""


class DecodeWorkerCrashed(AnalysisInterrupted):
    """Decoding this photo ended two helper processes in a row."""


class VideoDecodeInterrupted(AnalysisInterrupted, OSError):
    """Video reads repeatedly ended their isolated helper process."""


class IsolationUnavailable(Exception):
    """Helpers cannot be used; decode in this process instead."""


class _WorkerLost(Exception):
    """The helper exited, hung or broke the protocol during one request."""


def decode_file(path, identity=None, *, describe: bool = False) -> Decoded:
    """Decode one photo into RGB pixels, optionally with geometry and visual hash.

    Raises ``SourceChangedError`` when the open file no longer has ``identity``,
    ``ImageDecodeError`` for unreadable image data, and ``OSError`` with an
    error number for I/O failures.
    """
    from .photo_identity import file_identity, visual_photo_hash
    from .preview_cache import get_image_geometry

    geometry = visual_hash = None
    with open(path, "rb") as source:
        if identity is not None and file_identity(os.fstat(source.fileno())) != tuple(identity):
            raise SourceChangedError(_CHANGED_MESSAGE)
        try:
            with Image.open(source) as image:
                if describe:
                    geometry = get_image_geometry(image)
                pixels = np.asarray(image.convert("RGB"))
                if describe:
                    # An empty fingerprint denotes a format we decoded but
                    # cannot compare safely after its bytes have changed.
                    visual_hash = visual_photo_hash(image, geometry, pixels) or ""
        except (UnidentifiedImageError, Image.DecompressionBombError, ValueError) as exc:
            raise ImageDecodeError(str(exc)) from exc
        except OSError as exc:
            if exc.errno is not None or getattr(exc, "winerror", None) is not None:
                raise
            raise ImageDecodeError(str(exc)) from exc
        if identity is not None and file_identity(os.fstat(source.fileno())) != tuple(identity):
            raise SourceChangedError(_CHANGED_MESSAGE)
    return pixels, geometry, visual_hash


def _send(stream, message: dict) -> None:
    data = json.dumps(message, separators=(",", ":")).encode("utf-8")
    stream.write(_HEADER.pack(len(data)) + data)
    stream.flush()


def _read_exact(stream, size: int) -> bytes:
    data = stream.read(size)
    if data is None or len(data) != size:
        raise EOFError("Decode helper channel closed")
    return data


def _receive(stream) -> dict:
    (size,) = _HEADER.unpack(_read_exact(stream, _HEADER.size))
    if size > _MAX_MESSAGE_BYTES:
        raise ValueError("Decode helper message is too large")
    message = json.loads(_read_exact(stream, size))
    if not isinstance(message, dict):
        raise ValueError("Decode helper message is not an object")
    return message


def _error_reply(exc: BaseException) -> dict:
    if isinstance(exc, SourceChangedError):
        return {"error": "changed", "message": str(exc)}
    if isinstance(exc, ImageDecodeError):
        return {"error": "decode", "message": str(exc)}
    if isinstance(exc, OSError):
        return {
            "error": "os",
            "message": str(exc),
            "errno": exc.errno,
            "strerror": exc.strerror,
            "filename": exc.filename if isinstance(exc.filename, str) else None,
            "winerror": getattr(exc, "winerror", None),
        }
    if isinstance(exc, MemoryError):
        return {"error": "memory", "message": str(exc)}
    return {"error": "failed", "message": f"{type(exc).__name__}: {exc}"}


def _raise_reply(reply: dict) -> None:
    kind = reply.get("error")
    message = str(reply.get("message") or "")
    if kind == "changed":
        raise SourceChangedError(message)
    if kind == "decode":
        raise ImageDecodeError(message)
    if kind == "os":
        number = reply.get("errno")
        if number is None:
            raise OSError(message)
        arguments = [number, reply.get("strerror") or message, reply.get("filename")]
        if os.name == "nt" and reply.get("winerror") is not None:
            arguments.append(reply["winerror"])
        raise OSError(*arguments)
    if kind == "memory":
        raise MemoryError(message)
    raise RuntimeError(message)


def _attach_buffer(name: str) -> shared_memory.SharedMemory:
    """Map the app's block without registering it for cleanup by this helper.

    Otherwise the helper's resource tracker unlinks the app's block when the
    helper exits.
    """
    if sys.version_info >= (3, 13):
        return shared_memory.SharedMemory(name, track=False)
    if os.name == "nt":
        return shared_memory.SharedMemory(name)
    from multiprocessing import resource_tracker

    register = resource_tracker.register
    resource_tracker.register = lambda *args, **kwargs: None
    try:
        return shared_memory.SharedMemory(name)
    finally:
        resource_tracker.register = register


def _send_pixels(reader, writer, pixels: np.ndarray, **fields) -> None:
    _send(writer, {"need": pixels.nbytes})
    block = _receive(reader)
    if block.get("abort"):
        return
    buffer = _attach_buffer(block["buffer"])
    try:
        target = np.ndarray(pixels.shape, dtype=pixels.dtype, buffer=buffer.buf)
        target[...] = pixels
        del target
    finally:
        buffer.close()
    _send(
        writer,
        {
            "shape": list(pixels.shape),
            "dtype": pixels.dtype.str,
            **fields,
        },
    )


def _serve(request: dict, reader, writer) -> None:
    try:
        pixels, geometry, visual_hash = decode_file(
            request["path"],
            request.get("identity"),
            describe=bool(request.get("describe")),
        )
    except Exception as exc:
        _send(writer, _error_reply(exc))
        return
    _send_pixels(reader, writer, pixels, geometry=geometry, visual_hash=visual_hash)


def _serve_video(request: dict, reader, writer) -> None:
    from .photo_identity import RegisteredPhotoChanged, file_identity, open_registered_photo
    from .video_decode import _NativeVideoReader

    identity = tuple(request["identity"])
    try:
        source, _ = open_registered_photo(request["path"], None, identity)
    except RegisteredPhotoChanged:
        _send(writer, _error_reply(SourceChangedError(_CHANGED_MESSAGE)))
        return
    except OSError as exc:
        _send(writer, _error_reply(exc))
        return
    with source:

        def verify():
            if file_identity(os.fstat(source.fileno())) != identity:
                raise SourceChangedError(_CHANGED_MESSAGE)

        try:
            with _NativeVideoReader(source) as video:
                verify()
                _send(writer, {"metadata": asdict(video.metadata)})
                while True:
                    frame_request = _receive(reader)
                    if frame_request.get("op") != "video_frame":
                        return
                    try:
                        verify()
                        frame = video.frame_at(frame_request["time_ms"], step=frame_request["step"])
                        verify()
                    except (OSError, ValueError) as exc:
                        _send(writer, _error_reply(exc))
                    else:
                        _send_pixels(reader, writer, frame.pixels, time_ms=frame.timestamp_ms)
        except (OSError, ValueError) as exc:
            _send(writer, _error_reply(exc))


def _binary_stream(fd: int, mode: str):
    if os.name == "nt":
        import msvcrt

        msvcrt.setmode(fd, os.O_BINARY)
    return os.fdopen(fd, mode)


def worker_main(args: list[str]) -> int:
    """Serve decode requests from the app on standard input until it closes."""
    if args:
        return 2
    from .. import error_logging

    # A second open handle on the app's log file blocks its rotation on Windows.
    error_logging._CONFIGURED = True
    Image.core.set_blocks_max(_RETAINED_PIXEL_BLOCKS)
    reader = _binary_stream(os.dup(0), "rb")
    writer = _binary_stream(os.dup(1), "wb")
    # Stray output from native libraries must not corrupt the reply channel.
    quiet = os.open(os.devnull, os.O_RDWR)
    os.dup2(quiet, 0)
    os.dup2(quiet, 1)
    os.close(quiet)
    try:
        _send(writer, {"ready": True})
        while True:
            try:
                request = _receive(reader)
            except EOFError:
                return 0
            operation = request.get("op")
            if operation == "decode":
                _serve(request, reader, writer)
            elif operation == "video":
                _serve_video(request, reader, writer)
            else:
                return 2
    except (EOFError, BrokenPipeError):
        return 0


def _worker_command() -> tuple[list[str], dict]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--decode-worker"], {"env": dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")}
    if _PROJECT_ROOT == _UBUNTU_APP_ROOT:
        return [sys.executable, "-I", str(_PROJECT_ROOT / "launch.py"), "--decode-worker"], {}
    return [sys.executable, "-E", "-s", "-m", "backend.services.decode_workers"], {"cwd": _PROJECT_ROOT}


def _adopt_pixels(block: shared_memory.SharedMemory, shape: tuple, dtype: np.dtype) -> np.ndarray:
    """Return the pixels in ``block`` without copying them.

    The array is backed by a second, private mapping of the block. NumPy holds
    a buffer export on that mapping, so it stays mapped exactly as long as any
    view of the array exists, while ``block`` itself is closed and unlinked
    right away and can never leave a name behind.
    """
    count = int(np.prod(shape))
    size = count * dtype.itemsize
    try:
        if os.name == "nt":
            mapping = mmap.mmap(-1, size, tagname=block.name)
        elif _SHM_DIRECTORY.is_dir():
            descriptor = os.open(_SHM_DIRECTORY / block.name, os.O_RDWR)
            try:
                mapping = mmap.mmap(descriptor, size)
            finally:
                os.close(descriptor)
        else:
            mapping = None
    except (OSError, ValueError):
        mapping = None
    if mapping is None:
        return np.ndarray(shape, dtype=dtype, buffer=block.buf).copy()
    return np.frombuffer(mapping, dtype=dtype, count=count).reshape(shape)


class _Worker:
    """One helper process."""

    def __init__(self, command: list[str], options: dict, start_timeout: float, generation: int = 0):
        self.timed_out = False
        self.generation = generation
        self.process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            **options,
        )
        try:
            with self._deadline(start_timeout):
                ready = _receive(self.process.stdout)
            if ready.get("ready") is not True:
                raise ValueError("Unexpected decode helper greeting")
        except BaseException:
            self.stop()
            raise

    @contextmanager
    def _deadline(self, seconds: float):
        self.timed_out = False
        timer = threading.Timer(seconds, self._expire)
        timer.daemon = True
        timer.start()
        try:
            yield
        finally:
            timer.cancel()

    def _expire(self) -> None:
        self.timed_out = True
        self._kill()

    def _kill(self) -> None:
        try:
            self.process.kill()
        except OSError:
            pass

    def decode(self, path: str, identity, describe: bool, timeout: float) -> dict:
        """Return the helper's reply with the pixels it wrote into a fresh block."""
        return self.request(
            {
                "op": "decode",
                "path": path,
                "describe": describe,
                "identity": list(identity) if identity is not None else None,
            },
            timeout,
        )

    def request(self, request: dict, timeout: float, *, expect_pixels: bool = True) -> dict:
        stdin, stdout = self.process.stdin, self.process.stdout
        block = None
        try:
            with self._deadline(timeout):
                _send(stdin, request)
                reply = _receive(stdout)
                if "need" in reply:
                    try:
                        block = shared_memory.SharedMemory(create=True, size=max(1, int(reply["need"])))
                    except OSError:
                        _send(stdin, {"abort": True})
                        raise IsolationUnavailable("No shared memory for decoded pixels") from None
                    _send(stdin, {"buffer": block.name})
                    reply = _receive(stdout)
                if "error" in reply or not expect_pixels:
                    return reply
                if block is None:
                    raise ValueError("Decode helper sent pixels without a block")
                reply["pixels"] = _adopt_pixels(block, tuple(reply["shape"]), np.dtype(reply["dtype"]))
                return reply
        except (OSError, EOFError, ValueError, KeyError, TypeError) as exc:
            raise _WorkerLost(str(exc)) from exc
        finally:
            if block is not None:
                block.close()
                try:
                    block.unlink()
                except FileNotFoundError:
                    pass

    def stop(self, wait_seconds: float = _STOP_SECONDS) -> None:
        """Ask the helper to exit and kill it if it does not."""
        for stream in (self.process.stdin, self.process.stdout):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
        try:
            self.process.wait(timeout=wait_seconds)
        except subprocess.TimeoutExpired:
            self._kill()
            self.process.wait()


class VideoDecoderSession:
    """Keep one open video in a dedicated helper, retrying a lost frame once."""

    def __init__(self, path: str, identity):
        self._path = path
        self._identity = identity
        self._worker: _Worker | None = None

    def _open(self) -> dict:
        command, options = _worker_command()
        try:
            self._worker = _Worker(command, options, START_TIMEOUT_SECONDS)
        except (OSError, EOFError, ValueError, subprocess.SubprocessError) as exc:
            raise OSError("Der Videodecoder konnte nicht gestartet werden.") from exc
        reply = self._worker.request(
            {"op": "video", "path": self._path, "identity": self._identity},
            DECODE_TIMEOUT_SECONDS,
            expect_pixels=False,
        )
        if "error" in reply:
            _raise_reply(reply)
        return reply["metadata"]

    def _retry(self, operation):
        for attempt in (1, 2):
            try:
                return operation()
            except (_WorkerLost, IsolationUnavailable) as exc:
                worker, self._worker = self._worker, None
                reason = "did not finish in time" if worker and worker.timed_out else f"stopped ({exc})"
                if worker is not None:
                    worker.stop(wait_seconds=0)
                logger.warning("Video decoding helper %s on attempt %d for %s", reason, attempt, self._path)
        raise VideoDecodeInterrupted("Die Videoanalyse wurde wiederholt abgebrochen.")

    def open(self) -> dict:
        return self._retry(self._open)

    def frame(self, time_ms: int, step: int) -> dict:
        def read():
            if self._worker is None:
                self._open()
            assert self._worker is not None
            reply = self._worker.request(
                {"op": "video_frame", "time_ms": time_ms, "step": step},
                DECODE_TIMEOUT_SECONDS,
            )
            if "error" in reply:
                _raise_reply(reply)
            return reply

        return self._retry(read)

    def close(self) -> None:
        worker, self._worker = self._worker, None
        if worker is not None:
            worker.stop()


class DecodeWorkerPool:
    """Lazily started helpers shared by concurrent imports."""

    def __init__(
        self,
        *,
        max_workers: int = 2,
        command: Callable[[], tuple[list[str], dict]] = _worker_command,
        timeout: float = DECODE_TIMEOUT_SECONDS,
        start_timeout: float = START_TIMEOUT_SECONDS,
    ):
        self._command = command
        self._timeout = timeout
        self._start_timeout = start_timeout
        self._max_workers = max(1, int(max_workers))
        self._condition = threading.Condition()
        self._idle: list[_Worker] = []
        self._count = 0
        self._sessions = 0
        self._generation = 0
        self._unavailable = False
        self._consecutive_crashes = 0

    @property
    def unavailable(self) -> bool:
        return self._unavailable

    def retain(self, max_workers: int | None = None) -> None:
        """Keep helpers alive for one running import."""
        with self._condition:
            self._sessions += 1
            if max_workers is not None:
                self._max_workers = max(1, int(max_workers))
                self._condition.notify_all()

    def release(self) -> None:
        """Stop the helpers once the last running import has ended."""
        with self._condition:
            self._sessions = max(0, self._sessions - 1)
            if self._sessions:
                return
        self.shutdown()

    def shutdown(self) -> None:
        """Stop idle helpers now and busy ones when they return."""
        with self._condition:
            idle, self._idle = self._idle, []
            self._count -= len(idle)
            self._generation += 1
            self._condition.notify_all()
        for worker in idle:
            worker.stop()

    def _checkout(self) -> _Worker:
        with self._condition:
            while True:
                if self._unavailable:
                    raise IsolationUnavailable("Decode helpers are unavailable")
                if self._idle:
                    return self._idle.pop()
                if self._count < self._max_workers:
                    self._count += 1
                    generation = self._generation
                    break
                self._condition.wait()
        try:
            command, options = self._command()
            worker = _Worker(command, options, self._start_timeout, generation)
        except BaseException as exc:
            with self._condition:
                self._count -= 1
                self._condition.notify_all()
                if not isinstance(exc, (OSError, ValueError, EOFError, subprocess.SubprocessError)):
                    raise
                first = not self._unavailable
                self._unavailable = True
            if first:
                logger.warning("Photo decoding helpers could not be started; decoding in the app process: %s", exc)
            raise IsolationUnavailable(str(exc)) from exc
        return worker

    def _checkin(self, worker: _Worker) -> None:
        with self._condition:
            current = worker.generation == self._generation
            if current:
                self._idle.append(worker)
            else:
                self._count -= 1
            self._condition.notify_all()
        if not current:
            worker.stop()

    def _retire(self, worker: _Worker) -> None:
        with self._condition:
            self._count -= 1
            self._condition.notify_all()
        worker.stop(wait_seconds=0)

    def decode(self, path: str, identity=None, *, describe: bool = False) -> Decoded:
        """Decode in a helper, retrying once in a fresh helper after it died."""
        for attempt in (1, 2):
            worker = self._checkout()
            try:
                reply = worker.decode(path, identity, describe, self._timeout)
            except _WorkerLost as exc:
                reason = "did not finish in time" if worker.timed_out else f"stopped ({exc})"
                self._retire(worker)
                logger.warning("Photo decoding helper %s on attempt %d for %s", reason, attempt, path)
                continue
            except BaseException:
                self._retire(worker)
                raise
            self._checkin(worker)
            with self._condition:
                self._consecutive_crashes = 0
            if "error" in reply:
                _raise_reply(reply)
            geometry = reply.get("geometry")
            return reply["pixels"], tuple(geometry) if geometry is not None else None, reply.get("visual_hash")
        with self._condition:
            self._consecutive_crashes += 1
            systemic = self._consecutive_crashes >= SYSTEMIC_CRASH_LIMIT and not self._unavailable
            if systemic:
                self._unavailable = True
        if systemic:
            logger.warning(
                "Photo decoding helpers failed on %d photos in a row; decoding in the app process",
                SYSTEMIC_CRASH_LIMIT,
            )
        raise DecodeWorkerCrashed(path)


_pool: DecodeWorkerPool | None = None
_pool_lock = threading.Lock()


def isolation_enabled() -> bool:
    return os.environ.get(ISOLATION_ENV, "1").strip() != "0"


def shared_pool() -> DecodeWorkerPool | None:
    """Return the app-wide helper pool, or ``None`` when isolation is switched off."""
    global _pool
    if not isolation_enabled():
        return None
    with _pool_lock:
        if _pool is None:
            _pool = DecodeWorkerPool()
            atexit.register(_pool.shutdown)
        return _pool


def retain(max_workers: int) -> DecodeWorkerPool | None:
    """Hold the helpers for one import; pass the result to ``release``."""
    pool = shared_pool()
    if pool is not None:
        pool.retain(max_workers)
    return pool


def release(pool: DecodeWorkerPool | None) -> None:
    if pool is not None:
        pool.release()


def decode(path: str, identity=None, *, describe: bool = False) -> Decoded:
    """Decode a photo in a helper process, or in this process without helpers."""
    pool = shared_pool()
    if pool is not None:
        try:
            return pool.decode(path, identity, describe=describe)
        except IsolationUnavailable:
            pass
    return decode_file(path, identity, describe=describe)


if __name__ == "__main__":
    sys.exit(worker_main(sys.argv[1:]))
