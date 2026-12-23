"""Derive frames from a registered video or GIF."""

import os
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path

from PIL import Image

from .face_thumbnails import face_preview_content_version, write_oriented_face_thumbnail
from .image_thumbnails import write_image_thumbnail
from .photo_identity import RegisteredPhotoChanged, file_identity
from .video_decode import VIDEO_SUFFIXES, GifReader, VideoReader


@contextmanager
def open_motion_media(available):
    """Keep the original handle open and check it again after decoding."""
    path, source, info = available
    with source:
        suffix = Path(path).suffix.lower()
        if suffix in VIDEO_SUFFIXES:
            reader_type = VideoReader
        elif suffix == ".gif":
            reader_type = GifReader
        else:
            raise ValueError("Für dieses Bild stehen keine Einzelbilder zur Verfügung.")

        with reader_type(source) as reader:
            yield reader
        if file_identity(os.fstat(source.fileno())) != file_identity(info):
            raise RegisteredPhotoChanged("Die Originaldatei wurde beim Lesen geändert.")


def describe_motion_media(available) -> dict:
    with open_motion_media(available) as reader:
        meta = reader.metadata
        gif = isinstance(reader, GifReader)
        media_type = "video"
        if gif:
            media_type = "animated_gif" if meta.frame_count > 1 else "photo"
        return {
            "media_type": media_type,
            "width": meta.width,
            "height": meta.height,
            "duration_ms": meta.duration_ms,
            "fps": meta.fps,
            "frame_count": meta.frame_count,
            **({"frame_times_ms": reader.frame_timestamps_ms, "loop_count": reader.loop_count} if gif else {}),
        }


def encode_motion_frame(available, time_ms: int, step: int = 0) -> tuple[bytes, int]:
    with open_motion_media(available) as reader:
        frame = reader.frame_at(time_ms, step=step)
        with Image.fromarray(frame.pixels) as pixels, BytesIO() as output:
            pixels.save(output, "PNG", compress_level=2)
            return output.getvalue(), frame.timestamp_ms


def encode_video_poster(available, max_side: int) -> bytes:
    with open_motion_media(available) as reader:
        frame = reader.frame_at(0)
    with Image.fromarray(frame.pixels) as pixels, BytesIO() as output:
        pixels.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        pixels.save(output, "JPEG", quality=89)
        return output.getvalue()


def write_motion_thumbnail(available, request, content_hash, before_publish):
    with open_motion_media(available) as reader:
        frame = reader.frame_at(request.video_time_ms)
    with Image.fromarray(frame.pixels) as pixels:
        if request.box is None:
            return write_image_thumbnail(request.preview_id, content_hash, pixels, 1, before_publish=before_publish)
        return write_oriented_face_thumbnail(
            request.preview_id,
            face_preview_content_version(content_hash, request.video_time_ms),
            request.box,
            pixels,
            1,
            before_publish=before_publish,
        )
