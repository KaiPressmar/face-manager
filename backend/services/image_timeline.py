"""Month buckets of the photo list, in list order, for jumping through a large library.

The photo list sorts by ``image_location.created_at`` of each photo's preferred
location (the file date), with photos without that date last. This module
groups by the same column, so the cumulative ``offset`` of a bucket is the
exact ``offset`` of its first photo in ``list_images_page``. It is *not* the
EXIF capture date used by the date-range filter.
"""

import hashlib
import json
from contextlib import closing

from ..db.schema import get_conn
from .cache import app_cache
from .geo_query import GeoPhotoSelection
from .image_listing import (
    _matching_images_cte,
    _normalize_person_filters,
    normalize_face_status_filters,
)
from .search_keys import register_search_key_functions
from .storage import QUERY_CACHE_TAG_IMAGES, QUERY_CACHE_TAG_PERSONS, QUERY_CACHE_TTL_SECONDS


def list_timeline_buckets(
    folders=None,
    persons=None,
    sort_by: str = "date",
    sort_direction: str = "desc",
    face_statuses=None,
    *,
    all_photos: bool = False,
    selection: GeoPhotoSelection | None = None,
    import_job_id: str | None = None,
    search: str | None = None,
    media_type: str | None = None,
):
    """Count the matching photos per file-date month, in the order of ``list_images_page``.

    Returns ``{"sort_by", "sort_direction", "total", "buckets", "marker"}``. Each bucket is
    ``{"month": "YYYY-MM" | None, "count", "offset"}``; ``None`` collects photos without a
    file date and always comes last. ``marker`` changes whenever the buckets change, so a
    client can tell that remembered offsets may be stale. Listing by folder has no months:
    its buckets stay empty.
    """
    folders = folders or []
    persons = _normalize_person_filters(persons)
    face_statuses = normalize_face_status_filters(face_statuses)
    search = (search or "").strip()
    sort_by = "folder" if sort_by == "folder" else "date"
    sort_direction = "asc" if sort_direction == "asc" else "desc"

    def load():
        filters = dict(
            folders=folders,
            persons=persons,
            face_statuses=face_statuses,
            all_photos=all_photos,
            selection=selection,
            import_job_id=import_job_id,
            search=search,
            media_type=media_type,
        )
        cte, params = _matching_images_cte(**filters, include_locations=True)
        direction = "ASC" if sort_direction == "asc" else "DESC"
        with closing(get_conn()) as conn:
            if search:
                register_search_key_functions(conn)
            if sort_by == "folder":
                rows = []
                total = conn.execute(f"{cte} SELECT COUNT(*) AS total FROM matching_images", params).fetchone()["total"]
            else:
                # Same order as ``_image_order_by``: undated photos last, then by date.
                rows = conn.execute(
                    f"""{cte}
                    SELECT substr(created_at, 1, 7) AS month, COUNT(*) AS count
                    FROM matching_images
                    GROUP BY month
                    ORDER BY month IS NULL ASC, month {direction}""",
                    params,
                ).fetchall()
                total = sum(row["count"] for row in rows)
        buckets, offset = [], 0
        for row in rows:
            buckets.append({"month": row["month"], "count": row["count"], "offset": offset})
            offset += row["count"]
        digest = hashlib.sha1(
            json.dumps([sort_direction, total, [[b["month"], b["count"]] for b in buckets]]).encode("utf-8"),
        ).hexdigest()[:16]
        return {
            "sort_by": sort_by,
            "sort_direction": sort_direction,
            "total": total,
            "buckets": buckets,
            "marker": digest,
        }

    # Selections (map bounds, dates, albums, favorites) can change without an image
    # write, so they are never cached, like the list itself.
    if selection is not None or import_job_id is not None:
        return load()
    return app_cache.get_or_set(
        (
            "image_timeline",
            tuple(folders),
            tuple(persons),
            tuple(face_statuses),
            sort_by,
            sort_direction,
            all_photos,
            search,
            media_type,
        ),
        load,
        ttl_seconds=QUERY_CACHE_TTL_SECONDS,
        tags={QUERY_CACHE_TAG_IMAGES, QUERY_CACHE_TAG_PERSONS},
    )
