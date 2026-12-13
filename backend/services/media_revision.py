"""Library media revision: lets the browser keep face crops until they change.

Face crop URLs carry the library's media token as ``m``. The server allows a
crop to be cached forever only when the request names the current token;
every other request revalidates with the crop's ETag. The token changes
whenever the bytes behind an existing crop URL could change:

- the database counter ``media_revision.revision`` (migration step 8) is raised
  by triggers on the only two tables that shape crop bytes: a face's photo or
  box is rewritten, a face is deleted (also when its photo is removed or
  re-detected, which keeps a reused id safe), a face is marked by hand, or an
  existing photo's content hash, orientation or raw size changes;
- the epoch (``get_person_suggestion_epoch``) is new at every app start and
  whenever a backup is restored or another library is opened, so ids issued by
  another timeline of the library never meet a cached crop;
- ``CROP_RENDER_TAG`` changes with the crop renderer.

Any future table that shapes crop bytes must raise the counter as well. A file
edited on disk keeps its bytes under the current token until it is indexed
again; its new content hash then raises the counter. A legacy face-table
rebuild (pre-baseline libraries) can lose the AUTOINCREMENT high-water mark;
it only runs at start, which already gives a new epoch.

Safety rule for callers: read the token BEFORE the face row the crop is
rendered from. A change committed in between can then only make the served
bytes newer than the token, never older.

The token is cached in memory so that crop and JSON responses do not query the
database: it is re-read after ``_TOKEN_MAX_AGE_SECONDS``, when the epoch
changes, and immediately when a write request asks for a fresh value.
"""

from __future__ import annotations

import hashlib
import logging
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path

from starlette.concurrency import run_in_threadpool

from ..db import schema
from .face_thumbnails import FACE_THUMBNAIL_MAX_SIZE, FACE_THUMBNAIL_QUALITY
from .person_suggestions import get_person_suggestion_epoch
from .thumbnail_cache_headers import IMMUTABLE, REVALIDATE

logger = logging.getLogger("face_manager.media_revision")

MEDIA_REVISION_HEADER = "X-Media-Revision"
MEDIA_TOKEN_QUERY = "m"
# Bump the revision whenever the crop bytes rendered for the same face row
# change (cropping margin, orientation handling, resampling, file format).
_CROP_RENDER_REVISION = 1
CROP_RENDER_TAG = (
    f"registered-v1/r{_CROP_RENDER_REVISION}/{FACE_THUMBNAIL_MAX_SIZE}px/q{FACE_THUMBNAIL_QUALITY}/jpeg"
)
_TOKEN_MAX_AGE_SECONDS = 1.0

_lock = threading.Lock()
_cached: tuple[str, str | None, float] | None = None  # (epoch, token, monotonic read time)


def read_media_revision(conn: sqlite3.Connection) -> int | None:
    """Return the stored counter, or None for a library without the table."""
    try:
        row = conn.execute("SELECT revision FROM media_revision WHERE id = 1").fetchone()
    except sqlite3.OperationalError:
        return None
    return None if row is None else int(row[0])


def _render_digest() -> str:
    return hashlib.blake2b(CROP_RENDER_TAG.encode(), digest_size=3).hexdigest()


def format_media_token(epoch: str, revision: int) -> str:
    """Combine the library epoch, the stored counter and the renderer into the URL token."""
    return f"{epoch[:8]}.{revision}.{_render_digest()}"


def _open_existing_library() -> sqlite3.Connection:
    # Never create, repair or recover a library just to read the counter.
    uri = Path(schema.DB_PATH).resolve().as_uri() + "?mode=rw"
    return sqlite3.connect(uri, uri=True, timeout=0.5)


def _read_token() -> tuple[str, str | None]:
    epoch = get_person_suggestion_epoch()
    try:
        with closing(_open_existing_library()) as conn:
            revision = read_media_revision(conn)
    except Exception:  # noqa: BLE001 - best effort during restore, recovery or migration
        logger.debug("Media revision unavailable", exc_info=True)
        return epoch, None
    if revision is None or get_person_suggestion_epoch() != epoch:
        # The library was replaced while reading: the counter may belong to either one.
        return epoch, None
    return epoch, format_media_token(epoch, revision)


def current_media_token(*, max_age: float = _TOKEN_MAX_AGE_SECONDS) -> str | None:
    """Return the current token (cached for ``max_age`` seconds); None when unknown.

    Blocking: may read the database. Async callers use ``media_token``.
    """
    global _cached
    cached = _cached
    if cached is not None and cached[0] == get_person_suggestion_epoch() and time.monotonic() - cached[2] < max_age:
        return cached[1]
    started = time.monotonic()
    epoch, token = _read_token()
    if token is not None:
        with _lock:
            current = _cached
            # Never replace a value read later by an older read.
            if current is None or current[0] != epoch or current[2] <= started:
                _cached = (epoch, token, started)
    return token


async def media_token(*, fresh: bool = False) -> str | None:
    """Return the token without blocking the event loop when the cache is current."""
    cached = _cached
    if not fresh and cached is not None and cached[0] == get_person_suggestion_epoch() \
            and time.monotonic() - cached[2] < _TOKEN_MAX_AGE_SECONDS:
        return cached[1]
    return await run_in_threadpool(current_media_token, max_age=0.0 if fresh else _TOKEN_MAX_AGE_SECONDS)


def forget_media_token() -> None:
    """Drop the cached token, e.g. in tests or after replacing the database file."""
    global _cached
    with _lock:
        _cached = None


def crop_cache_control(request, token: str | None, content_hash: str | None, needs_geometry: bool) -> str:
    """Allow long-lived caching only for a crop URL naming the token read before its face row."""
    query = getattr(request, "query_params", None) or {}
    if token is None or not content_hash or needs_geometry:
        return REVALIDATE
    return IMMUTABLE if query.get(MEDIA_TOKEN_QUERY) == token else REVALIDATE
