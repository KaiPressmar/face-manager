"""Fill the caches of the first reads shortly after the backend starts.

The first visit to the folder list and to the photo grid otherwise pays for
the full computation while the startup workers are still busy. Each step is
the exact call the page makes, so its result lands in the cache the page
reads. A failing step is logged and never stops the others.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

logger = logging.getLogger("face_manager.startup_read_warmup")

# The photo grid asks for 120 photos and, separately, for a total (limit 1).
_FIRST_PAGE_LIMIT = 120


def _warm_folder_tree() -> None:
    from .storage import build_folder_tree

    build_folder_tree()


def _warm_first_image_pages() -> None:
    from .image_listing import list_available_image_persons, list_images_page
    from .library_data_generation import library_data_generation

    # Unfiltered pages are cached under the database fingerprint, which is not
    # trusted right after a write. Warm under the key the page will use.
    deadline = time.monotonic() + 1.0
    while library_data_generation() is None and time.monotonic() < deadline:
        time.sleep(0.1)

    for limit in (_FIRST_PAGE_LIMIT, 1):
        list_images_page(all_photos=True, limit=limit, offset=0)
    list_available_image_persons([])


STEPS: tuple[tuple[str, Callable[[], None]], ...] = (
    ("folder tree", _warm_folder_tree),
    ("first image page", _warm_first_image_pages),
)


def warm_startup_reads(steps=None) -> int:
    """Run every step once; return how many succeeded."""
    done = 0
    for name, step in STEPS if steps is None else steps:
        try:
            step()
            done += 1
        except Exception:
            logger.warning("Could not warm %s", name, exc_info=True)
    return done
