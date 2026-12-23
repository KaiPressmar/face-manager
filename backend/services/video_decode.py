"""Read frames and timing from local videos and animated GIFs."""

from __future__ import annotations

import os
from bisect import bisect_right
from contextlib import ExitStack
from dataclasses import dataclass
from math import ceil, isfinite
from typing import BinaryIO, Iterator

import cv2
import numpy as np
from PIL import Image

from .filesystem_paths import filesystem_path

VIDEO_SUFFIXES = frozenset({".mp4", ".mov", ".m4v", ".webm"})

_ISO_MEDIA_ATOMS = {b"ftyp", b"mdat", b"moov", b"wide", b"free", b"skip", b"pnot"}
_MAX_FRAME_PIXELS = 64_000_000
_MAX_GIF_FRAMES = 10_000
_MAX_CONTAINER_ATOMS = 1024
_MAX_SEEK_FRAMES = 600
_MAX_ANALYSIS_SAMPLES = 120
_VIDEO_TIMEOUT_MS = 15_000

MediaSource = BinaryIO | os.PathLike[str] | str


@dataclass(frozen=True)
class MediaMetadata:
    width: int
    height: int
    duration_ms: int
    fps: float
    frame_count: int


@dataclass(frozen=True)
class VideoFrame:
    timestamp_ms: int
    pixels: np.ndarray


def _media_source(source: MediaSource, stack: ExitStack) -> BinaryIO:
    if isinstance(source, (str, os.PathLike)):
        return stack.enter_context(open(filesystem_path(source), "rb"))
    return source


def _check_frame_size(width: int, height: int) -> None:
    if min(width, height) <= 0 or width * height > _MAX_FRAME_PIXELS:
        raise OSError("Die Datei hat eine nicht unterstützte Bildgröße.")


def _find_movie_atom(source: BinaryIO, start: int, end: int, wanted: bytes) -> tuple[int, int] | None:
    for _ in range(_MAX_CONTAINER_ATOMS):
        if start + 8 > end:
            break
        source.seek(start)
        header = source.read(8)
        if len(header) != 8:
            break
        size = int.from_bytes(header[:4], "big")
        kind = header[4:]
        header_size = 8
        if size == 1:
            size = int.from_bytes(source.read(8), "big")
            header_size = 16
        elif size == 0:
            size = end - start
        if size < header_size or size > end - start:
            break
        if kind == wanted:
            return start + header_size, start + size
        start += size
    return None


def _movie_duration_ms(source: BinaryIO) -> int | None:
    # A variable-rate stream's frame count and nominal rate can differ
    # substantially from its playback duration. Read the movie's own timebase.
    end = source.seek(0, os.SEEK_END)
    movie = _find_movie_atom(source, 0, end, b"moov")
    if movie is None:
        return None
    header = _find_movie_atom(source, *movie, b"mvhd")
    if header is None:
        return None
    source.seek(header[0])
    fields = source.read(min(32, header[1] - header[0]))
    if len(fields) >= 20 and fields[0] == 0:
        offset, duration_bytes = 12, 4
    elif len(fields) >= 32 and fields[0] == 1:
        offset, duration_bytes = 20, 8
    else:
        return None
    scale = int.from_bytes(fields[offset : offset + 4], "big")
    duration = int.from_bytes(fields[offset + 4 : offset + 4 + duration_bytes], "big")
    if scale and 0 < duration < (1 << (duration_bytes * 8)) - 1:
        return min((duration * 1000 + scale // 2) // scale, 2**63 - 1)
    return None


def _validate_video_header(source: BinaryIO) -> int | None:
    source.seek(0)
    header = source.read(256)
    source.seek(0)
    if len(header) >= 12 and header[4:8] in _ISO_MEDIA_ATOMS:
        duration = _movie_duration_ms(source)
        source.seek(0)
        return duration
    if header.startswith(b"\x1a\x45\xdf\xa3") and b"webm" in header:
        return None
    raise OSError("Die Datei ist kein unterstütztes Video.")


class _NativeVideoReader:
    """Decode a local video's upright RGB frames using a seekable binary handle.

    An open handle stays owned by the caller. Passing a handle lets a caller
    verify the identity before decoding without opening the pathname again.
    """

    def __init__(self, source: MediaSource):
        self._source = source

    def __enter__(self) -> _NativeVideoReader:
        with ExitStack() as stack:
            source = _media_source(self._source, stack)
            duration_ms = _validate_video_header(source)
            capture = cv2.VideoCapture()
            stack.callback(capture.release)
            # Use FFmpeg's native file I/O where the verified handle can be
            # addressed directly, avoiding callbacks into Python during seeks.
            descriptor = f"/proc/self/fd/{source.fileno()}"
            decoder_source = descriptor if os.path.isdir("/proc/self/fd") else source
            try:
                opened = capture.open(
                    decoder_source,
                    cv2.CAP_FFMPEG,
                    [
                        cv2.CAP_PROP_OPEN_TIMEOUT_MSEC,
                        _VIDEO_TIMEOUT_MS,
                        cv2.CAP_PROP_READ_TIMEOUT_MSEC,
                        _VIDEO_TIMEOUT_MS,
                        cv2.CAP_PROP_N_THREADS,
                        2,
                    ],
                )
                if not opened:
                    raise OSError("Das Video konnte nicht geöffnet werden.")
                capture.set(cv2.CAP_PROP_ORIENTATION_AUTO, 1)
                fps = capture.get(cv2.CAP_PROP_FPS)
                count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
                width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
                height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
            except (cv2.error, OverflowError, ValueError) as error:
                raise OSError("Das Video konnte nicht gelesen werden.") from error
            _check_frame_size(width, height)
            if not isfinite(fps) or not 0 < fps <= 1_000 or count <= 0:
                raise OSError("Die Wiedergabedauer des Videos konnte nicht bestimmt werden.")
            duration_ms = duration_ms or max(1, round(1000 * count / fps))
            self.metadata = MediaMetadata(width, height, duration_ms, fps, count)
            self._capture = capture
            self._stack = stack.pop_all()
        return self

    def __exit__(self, *_exception):
        self._stack.close()

    def _read_frame(self) -> tuple[int, np.ndarray] | None:
        capture = self._capture
        success, pixels = capture.read()
        if not success:
            return None
        height, width = pixels.shape[:2]
        _check_frame_size(width, height)
        timestamp = capture.get(cv2.CAP_PROP_POS_MSEC)
        if not isfinite(timestamp):
            raise OSError("Die Zeitposition des Videobilds konnte nicht gelesen werden.")
        return max(0, round(timestamp)), pixels

    def _read_from(self, target: int, step: int, unit: int, start: int):
        if not self._capture.set(unit, start):
            return None
        previous = current = None
        for _ in range(_MAX_SEEK_FRAMES):
            frame = self._read_frame()
            if frame is None:
                break
            if frame[0] > target:
                if current is None:
                    return frame if start == 0 else None
                if step > 0:
                    return frame
                break
            previous, current = current, frame
        else:
            return None
        return (previous or (current if start == 0 else None)) if step < 0 else current

    def _nearby_frame_index(self, target: int) -> int:
        # OpenCV converts time seeks to nominal frame indices. If this lands
        # beyond the requested presentation time, use decoded timestamps to
        # locate a nearby frame before trying sequential reads again.
        first, end = 0, self.metadata.frame_count
        while first < end:
            middle = (first + end) // 2
            frame = self._read_frame() if self._capture.set(cv2.CAP_PROP_POS_FRAMES, middle) else None
            if frame is None or frame[0] > target:
                end = middle
            else:
                first = middle + 1
        return max(0, first - 2)

    def frame_at(self, timestamp_ms: int, *, step: int = 0) -> VideoFrame:
        target = min(self.metadata.duration_ms - 1, max(0, timestamp_ms))
        preroll = max(50, ceil(3000 / self.metadata.fps))
        try:
            frame = self._read_from(target, step, cv2.CAP_PROP_POS_MSEC, max(0, target - preroll))
            if frame is None:
                index = self._nearby_frame_index(target)
                frame = self._read_from(target, step, cv2.CAP_PROP_POS_FRAMES, index)
                if frame is None and index:
                    frame = self._read_from(
                        target, step, cv2.CAP_PROP_POS_FRAMES, max(0, index - _MAX_SEEK_FRAMES // 2)
                    )
            if frame is None:
                raise OSError("An dieser Stelle konnte kein Videobild gelesen werden.")
            position, pixels = frame
            return VideoFrame(position, cv2.cvtColor(pixels, cv2.COLOR_BGR2RGB))
        except cv2.error as error:
            raise OSError("Das Videobild konnte nicht gelesen werden.") from error


class VideoReader:
    """Read an open, verified file through an isolated native decoder."""

    def __init__(self, source: MediaSource):
        self._source = source

    def __enter__(self) -> VideoReader:
        from .decode_workers import SourceChangedError, VideoDecoderSession
        from .photo_identity import RegisteredPhotoChanged, file_identity

        with ExitStack() as stack:
            source = _media_source(self._source, stack)
            if not isinstance(getattr(source, "name", None), (str, os.PathLike)):
                raise OSError("Das Video muss als lokale Datei vorliegen.")
            identity = file_identity(os.fstat(source.fileno()))
            session = VideoDecoderSession(os.path.abspath(source.name), identity)
            stack.callback(session.close)
            try:
                self.metadata = MediaMetadata(**session.open())
            except SourceChangedError as exc:
                raise RegisteredPhotoChanged(str(exc)) from exc
            self._session = session
            self._stack = stack.pop_all()
        return self

    def __exit__(self, *_exception):
        self._stack.close()

    def frame_at(self, timestamp_ms: int, *, step: int = 0) -> VideoFrame:
        from .decode_workers import SourceChangedError
        from .photo_identity import RegisteredPhotoChanged

        try:
            reply = self._session.frame(timestamp_ms, step)
        except SourceChangedError as exc:
            raise RegisteredPhotoChanged(str(exc)) from exc
        return VideoFrame(reply["time_ms"], reply["pixels"])

    def sample_frames(self) -> Iterator[VideoFrame]:
        """Sample short clips frequently and bound the work for long videos."""
        interval = max(500, ceil(self.metadata.duration_ms / _MAX_ANALYSIS_SAMPLES))
        previous_timestamp = -1
        for timestamp in range(0, self.metadata.duration_ms, interval):
            frame = self.frame_at(timestamp)
            if frame.timestamp_ms > previous_timestamp:
                yield frame
                previous_timestamp = frame.timestamp_ms


class GifReader:
    """Read the composited GIF frames, preserving animation delays and alpha."""

    def __init__(self, source: MediaSource):
        self._source = source

    def __enter__(self) -> GifReader:
        with ExitStack() as stack:
            source = _media_source(self._source, stack)
            source.seek(0)
            try:
                image = stack.enter_context(Image.open(source, formats=("GIF",)))
                _check_frame_size(*image.size)
            except (ValueError, Image.DecompressionBombError) as error:
                raise OSError("Die GIF-Datei konnte nicht gelesen werden.") from error
            self._image = image
            self.loop_count = image.info.get("loop")
            self._size = image.size
            self._frame_starts: list[int] = []
            self._duration = 0
            self._ended = False
            self._stack = stack.pop_all()
        return self

    def __exit__(self, *_exception):
        self._stack.close()

    def _index_next_frame(self) -> bool:
        if self._ended:
            return False
        index = len(self._frame_starts)
        try:
            self._image.seek(index)
        except EOFError:
            self._ended = True
            return False
        except (ValueError, Image.DecompressionBombError) as error:
            raise OSError("Die GIF-Datei konnte nicht gelesen werden.") from error
        if index == _MAX_GIF_FRAMES:
            raise OSError("Die GIF-Datei enthält zu viele Einzelbilder.")
        _check_frame_size(*self._image.size)
        self._frame_starts.append(self._duration)
        delay = self._image.info.get("duration", 100)
        # Browsers treat missing and very short GIF delays as 100 ms.
        self._duration += delay if delay >= 20 else 100
        return True

    @property
    def frame_timestamps_ms(self) -> tuple[int, ...]:
        while self._index_next_frame():
            pass
        return tuple(self._frame_starts)

    @property
    def metadata(self) -> MediaMetadata:
        count = len(self.frame_timestamps_ms)
        if not count:
            raise OSError("Die GIF-Datei enthält keine lesbaren Bilder.")
        return MediaMetadata(*self._size, self._duration, count * 1000 / self._duration, count)

    def frame_at(self, timestamp_ms: int, *, step: int = 0) -> VideoFrame:
        timestamp_ms = max(0, timestamp_ms)
        while timestamp_ms >= self._duration and self._index_next_frame():
            pass
        if not self._frame_starts:
            raise OSError("Die GIF-Datei enthält keine lesbaren Bilder.")
        index = bisect_right(self._frame_starts, timestamp_ms) - 1 + step
        if index >= len(self._frame_starts):
            self._index_next_frame()
        index = min(len(self._frame_starts) - 1, max(0, index))
        self._image.seek(index)
        with self._image.convert("RGBA") as frame:
            return VideoFrame(self._frame_starts[index], np.asarray(frame))
