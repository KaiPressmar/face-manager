"""Normalized keys for photo filename and folder search.

One definition, shared by every writer of ``image_location`` and by the search
query, so the stored ``search_filename_key`` and ``search_path_key`` columns
always agree with what a query term is normalized to. This module imports
nothing from the rest of the application so that the schema, migrations,
services and storage can all use it without import cycles.
"""

from __future__ import annotations

import sqlite3
import unicodedata

SEARCH_KEY_COLUMNS = ("search_filename_key", "search_path_key")


def photo_search_key(value: str | None) -> str | None:
    """Return the NFC, case-folded form that photo search compares."""
    if value is None:
        return None
    return unicodedata.normalize("NFC", value).casefold()


def path_search_key(path: str | None) -> str | None:
    """Return the search key of a path, treating Windows backslashes as ``/``."""
    if path is None:
        return None
    return photo_search_key(path.replace("\\", "/"))


def location_search_keys(path: str | None, filename: str | None) -> tuple[str | None, str | None]:
    """Return ``(search_filename_key, search_path_key)`` for one location."""
    return photo_search_key(filename), path_search_key(path)


def register_search_key_functions(conn: sqlite3.Connection) -> None:
    """Expose the key functions to SQL for fallbacks and set-based writes."""
    conn.create_function("photo_search_key", 1, photo_search_key, deterministic=True)
    conn.create_function("path_search_key", 1, path_search_key, deterministic=True)
