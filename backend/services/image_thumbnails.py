"""Disk-backed, size-limited thumbnails for library photos."""

from __future__ import annotations

from contextlib import closing
import json
import hashlib
from itertools import islice
import os
import re
import stat
import time
from pathlib import Path
from threading import Lock, Semaphore
from typing import Callable

from PIL import Image, ImageOps

from ..config import get_data_root
from ..db.schema import get_conn
from .filesystem_paths import filesystem_path
from .preview_cache import decode_verified_thumbnail, get_image_geometry, orient_image, write_preview_jpeg
from .preview_cache_budget import preview_exists
from .source_retry_scope import photo_source_scope

IMAGE_THUMBNAIL_MAX_SIZE = 480
IMAGE_THUMBNAIL_QUALITY = 85
_TOUCH_INTERVAL = 24 * 60 * 60
_MAX_CACHE_AGE = 90 * _TOUCH_INTERVAL
_MAX_SCAN_ENTRIES = 25_000
_MAX_PRUNED_ENTRIES = 1_000
_SHARD_NAME = re.compile(r"[0-9]{4,}")
_THUMBNAIL_NAME = re.compile(r"([0-9]+)-[0-9a-f]{20}\.jpg")

# Photo decodes can be large even with JPEG draft mode. Keep request bursts from
# decoding many originals simultaneously; striped locks also coalesce requests
# for the same image within one process without retaining one lock per image.
_decode_slots = Semaphore(2)
_image_locks = tuple(Lock() for _ in range(64))


def _source_signature(path: str) -> tuple[str, int, int, int, int, int]:
    source = filesystem_path(path)
    info = os.stat(source)
    return source, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _thumbnail_root() -> Path:
    return get_data_root() / "thumbnails" / "images"


def _thumbnail_path(image_id: int, signature: tuple[str, int, int, int, int, int]) -> Path:
    digest = hashlib.sha256(repr(signature).encode("utf-8")).hexdigest()[:20]
    return _thumbnail_root() / f"{image_id // 1000:04d}" / f"{image_id}-{digest}.jpg"


def _registered_thumbnail_path(image_id: int, content_hash: str) -> Path:
    digest = hashlib.sha256(f"registered-v1:{content_hash}".encode()).hexdigest()[:20]
    return _thumbnail_root() / f"{image_id // 1000:04d}" / f"{image_id}-{digest}.jpg"


def get_cached_image_thumbnail(image_id: int, content_hash: str, *, touch: bool = True) -> Path | None:
    """Look up a thumbnail of registered content without touching the original."""
    destination = _registered_thumbnail_path(image_id, content_hash)
    return destination if preview_exists(destination, touch=touch) else None


def write_image_thumbnail(
    image_id: int,
    content_hash: str,
    image: Image.Image,
    orientation: int,
    *,
    before_publish: Callable[[], None] | None = None,
) -> Path:
    """Write a preview from already verified raw image pixels."""
    with _image_locks[image_id % len(_image_locks)]:
        destination = _registered_thumbnail_path(image_id, content_hash)
        if preview_exists(destination):
            return destination
        thumbnail = image
        if max(image.size) > IMAGE_THUMBNAIL_MAX_SIZE:
            thumbnail = ImageOps.contain(image, (IMAGE_THUMBNAIL_MAX_SIZE,) * 2, Image.Resampling.LANCZOS)
        thumbnail = orient_image(thumbnail, orientation)
        return write_preview_jpeg(thumbnail, destination, IMAGE_THUMBNAIL_QUALITY, before_publish=before_publish)


def warm_missing_image_thumbnails(
    *,
    after_image_id: int,
    can_continue: Callable[[], bool],
    source_available: Callable[[str], bool],
    limit: int = 8,
    image_ids: tuple[int, ...] | None = None,
    source_root: str | None = None,
) -> tuple[int, bool]:
    """Prepare a bounded batch of missing gallery previews from verified sources."""
    with closing(get_conn()) as conn:
        scope = ""
        params = [after_image_id]
        if image_ids is not None:
            scope = " AND id IN (SELECT value FROM json_each(?))"
            params.append(json.dumps(image_ids))
        if source_root is not None:
            clause, source_params = photo_source_scope(source_root)
            scope += " AND " + clause
            params.extend(source_params)
        params.append(limit)
        rows = conn.execute(
            f"""SELECT id, content_hash FROM image WHERE id > ?
                AND content_hash IS NOT NULL AND content_hash <> '' AND media_type != 'video'{scope}
                ORDER BY id LIMIT ?""",
            params,
        ).fetchall()

    latest = after_image_id
    for image_id, content_hash in rows:
        if not can_continue():
            return latest, False
        if get_cached_image_thumbnail(image_id, content_hash, touch=False) is not None:
            latest = image_id
            continue
        with closing(get_conn()) as conn:
            sources = conn.execute(
                """SELECT path, coalesce(content_hash, ?) FROM image_location
                   WHERE image_id = ? ORDER BY id""",
                (content_hash, image_id),
            ).fetchall()

        def before_publish():
            if not can_continue():
                raise OSError("Preview work is no longer admitted")
            with closing(get_conn()) as conn:
                if (
                    conn.execute(
                        "SELECT 1 FROM image WHERE id = ? AND content_hash = ?", (image_id, content_hash)
                    ).fetchone()
                    is None
                ):
                    raise OSError("The registered preview source changed")

        for path, digest in sources:
            if not can_continue():
                return latest, False
            if not source_available(path):
                continue
            try:
                image, geometry = decode_verified_thumbnail(path, digest, IMAGE_THUMBNAIL_MAX_SIZE)
                with image:
                    write_image_thumbnail(
                        image_id,
                        content_hash,
                        image,
                        geometry[0],
                        before_publish=before_publish,
                    )
                break
            except (OSError, ValueError, Image.DecompressionBombError):
                if not can_continue():
                    return latest, False
                continue
        latest = image_id
    return latest, len(rows) < limit


def _is_directory(path: Path) -> bool:
    info = path.lstat()
    attributes = getattr(info, "st_file_attributes", 0)
    return stat.S_ISDIR(info.st_mode) and not attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT


def prune_image_thumbnails() -> int:
    """Discard a bounded number of expired generated JPEGs before serving requests."""
    root = _thumbnail_root()
    now = time.time()
    try:
        if not _is_directory(root.parent) or not _is_directory(root):
            return 0
        with os.scandir(root) as entries:
            shards = sorted(
                Path(entry.path) for entry in islice(entries, _MAX_SCAN_ENTRIES) if _SHARD_NAME.fullmatch(entry.name)
            )
    except OSError:
        return 0
    if not shards:
        return 0

    # Rotate the starting shard daily so large libraries do not always begin
    # cleanup with the same files, even if the previous scan exhausted its budget.
    start = int(now // _TOUCH_INTERVAL) % len(shards)
    remaining = _MAX_SCAN_ENTRIES
    removed = 0
    for shard in shards[start:] + shards[:start]:
        try:
            if not _is_directory(shard):
                continue
            with os.scandir(shard) as entries:
                for entry in islice(entries, remaining):
                    remaining -= 1
                    match = _THUMBNAIL_NAME.fullmatch(entry.name)
                    if not match:
                        continue
                    image_id = int(match[1])
                    if f"{image_id // 1000:04d}" != shard.name:
                        continue
                    try:
                        with _image_locks[image_id % len(_image_locks)]:
                            info = entry.stat(follow_symlinks=False)
                            if (
                                stat.S_ISREG(info.st_mode)
                                and info.st_nlink == 1
                                and info.st_mtime < now - _MAX_CACHE_AGE
                            ):
                                os.unlink(entry.path)
                                removed += 1
                                if removed == _MAX_PRUNED_ENTRIES:
                                    return removed
                    except OSError:
                        continue
        except OSError:
            continue
        if remaining == 0:
            break
    return removed


def ensure_image_thumbnail(image_id: int, path: str) -> str:
    """Return a cached upright RGB JPEG for the current version of a photo.

    Missing or unreadable originals raise to the caller. A source that changes
    during rendering also raises, so pixels are never stored under an obsolete
    source signature.
    """
    thumbnail, _ = _ensure_image_thumbnail(image_id, path, include_geometry=False)
    return str(thumbnail)


def read_legacy_preview_geometry(image_id: int, path: str) -> tuple[int, int, int] | None:
    """Read geometry from a source that can supply the legacy thumbnail."""
    _, geometry = _ensure_image_thumbnail(image_id, path, include_geometry=True)
    return geometry


def _ensure_image_thumbnail(
    image_id: int,
    path: str,
    *,
    include_geometry: bool,
) -> tuple[Path, tuple[int, int, int] | None]:
    image_id = int(image_id)
    with _image_locks[image_id % len(_image_locks)]:
        signature = _source_signature(path)
        thumbnail_path = _thumbnail_path(image_id, signature)

        def verify_source():
            if _source_signature(path) != signature:
                raise OSError(f"Source image changed while rendering: {path}")

        geometry = None
        if preview_exists(thumbnail_path):
            if include_geometry:
                with Image.open(signature[0]) as image:
                    geometry = get_image_geometry(image)
                verify_source()
            return thumbnail_path, geometry

        with _decode_slots:
            with Image.open(signature[0]) as image:
                if include_geometry:
                    geometry = get_image_geometry(image)
                # JPEG draft mode decodes at a reduced resolution when possible.
                image.draft("RGB", (IMAGE_THUMBNAIL_MAX_SIZE * 2,) * 2)
                oriented = ImageOps.exif_transpose(image)
                thumbnail = oriented.convert("RGB")
                thumbnail.thumbnail(
                    (IMAGE_THUMBNAIL_MAX_SIZE, IMAGE_THUMBNAIL_MAX_SIZE),
                    Image.Resampling.LANCZOS,
                )

            write_preview_jpeg(thumbnail, thumbnail_path, IMAGE_THUMBNAIL_QUALITY, before_publish=verify_source)

    return thumbnail_path, geometry
