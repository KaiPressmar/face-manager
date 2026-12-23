"""Browser cache policy for photo thumbnails.

A photo payload carries ``thumbnail_version``, a short digest of the photo's
content hash and of everything that shapes the rendered thumbnail bytes. The
client puts it into the thumbnail URL as ``v``. Only a request whose ``v``
matches the version for the photo's current content may be cached forever;
any other request keeps revalidating with its ETag. A photo replaced by other
content, or an image id that now points to another photo after a library
restore or switch, has another content hash and therefore another URL.
"""

from __future__ import annotations

import hashlib

from .image_thumbnails import IMAGE_THUMBNAIL_MAX_SIZE, IMAGE_THUMBNAIL_QUALITY

REVALIDATE = "private, no-cache"
IMMUTABLE = "private, max-age=31536000, immutable"

# Bump the revision whenever the bytes rendered for the same source change
# (orientation handling, resampling, cache file format). Size and quality are
# part of the tag; "registered-v1" mirrors the thumbnail cache key version.
_RENDER_REVISION = 1
PHOTO_THUMBNAIL_RENDER_TAG = (
    f"registered-v1/r{_RENDER_REVISION}/{IMAGE_THUMBNAIL_MAX_SIZE}px/q{IMAGE_THUMBNAIL_QUALITY}/jpeg"
)


def photo_thumbnail_version(content_hash: str | None) -> str | None:
    """Return the URL version for a registered photo's thumbnail, if it has one."""
    if not content_hash:
        return None
    digest = hashlib.blake2b(f"{PHOTO_THUMBNAIL_RENDER_TAG}\0{content_hash}".encode(), digest_size=8)
    return digest.hexdigest()


def photo_thumbnail_cache_control(request, content_hash: str | None) -> str:
    """Allow long-lived caching only for a URL naming the served content's version."""
    query = getattr(request, "query_params", None) or {}
    requested = query.get("v")
    expected = photo_thumbnail_version(content_hash)
    return IMMUTABLE if expected is not None and requested == expected else REVALIDATE
