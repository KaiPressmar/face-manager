"""Mark photos as favorites in the local library."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from datetime import datetime, timezone

from ..db.errors import sqlite_is_busy
from ..db.schema import get_conn
from .events import event_hub
from .library_epoch import get_library_epoch
from .storage import QUERY_CACHE_TAG_IMAGES, invalidate_query_cache_tags

FAVORITES_TOPIC = "favorites"
MAX_FAVORITE_IMAGES = 10_000

_revision_lock = threading.Lock()
# Start above any revision a previous process handed to a connected client.
_revision = time.time_ns() // 1000


class FavoriteWriteBusyError(RuntimeError):
    """The favorite change could not acquire or keep SQLite's write lock."""


class FavoritePhotoMissingError(LookupError):
    """The photo does not exist in the library."""


def current_revision() -> int:
    with _revision_lock:
        return _revision


def _next_revision() -> int:
    global _revision
    with _revision_lock:
        _revision += 1
        return _revision


@contextmanager
def _favorite_write():
    try:
        with closing(get_conn()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
    except sqlite3.OperationalError as exc:
        if not sqlite_is_busy(exc):
            raise
        raise FavoriteWriteBusyError() from exc


def set_favorites(image_ids: list[int], favorite: bool) -> dict:
    """Set or remove the heart for up to 10 000 photos.

    Unknown IDs are ignored. The result lists the IDs that exist, in request
    order, and how many rows actually changed.
    """
    unique_ids = tuple(dict.fromkeys(image_ids))
    if not unique_ids or len(unique_ids) > MAX_FAVORITE_IMAGES:
        raise ValueError(f"Wähle zwischen 1 und {MAX_FAVORITE_IMAGES} Fotos aus.")
    serialized = json.dumps(unique_ids, separators=(",", ":"))
    with _favorite_write() as conn:
        found = {
            row[0]
            for row in conn.execute(
                "SELECT id FROM image WHERE id IN (SELECT value FROM json_each(?))",
                (serialized,),
            )
        }
        existing = [image_id for image_id in unique_ids if image_id in found]
        if favorite:
            changed = conn.execute(
                """INSERT OR IGNORE INTO image_favorite(image_id, favorited_at)
                   SELECT id, ? FROM image WHERE id IN (SELECT value FROM json_each(?))""",
                (datetime.now(timezone.utc).isoformat(), serialized),
            ).rowcount
        else:
            changed = conn.execute(
                "DELETE FROM image_favorite WHERE image_id IN (SELECT value FROM json_each(?))",
                (serialized,),
            ).rowcount
    return {"favorite": favorite, "image_ids": existing, "changed": changed}


def announce_favorites(result: dict) -> int:
    """Invalidate cached image pages and publish one revisioned change event.

    Call after the write committed. Returns the revision for the response; a
    change that touched no existing photo keeps the current revision.
    """
    image_ids = result["image_ids"]
    if not image_ids:
        return current_revision()
    # Only photo pages carry the heart. Face and group caches stay valid.
    invalidate_query_cache_tags(QUERY_CACHE_TAG_IMAGES)
    revision = _next_revision()
    event_hub.publish(
        FAVORITES_TOPIC,
        {
            "library_id": get_library_epoch(),
            "revision": revision,
            # Every ID is sent so other windows update hearts they keep loaded.
            "image_ids": image_ids,
            "favorite": result["favorite"],
        },
    )
    return revision
