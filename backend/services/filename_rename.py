"""Filename suggestions from recognised people and their safe execution."""

import ctypes
import errno
import hashlib
import hmac
import json
import logging
import os
import sqlite3
import stat
import sys
import threading
import time
import unicodedata
from collections import defaultdict
from contextlib import closing, contextmanager
from functools import lru_cache
from typing import NamedTuple
from uuid import uuid4

from ..db.schema import calculate_file_hash, get_conn
from .catalog_visibility import visible_location_sql
from .cache import app_cache
from .filename_format import build_person_filename_preview, filename_validation_error
from .filesystem_paths import filesystem_path, stored_path
from .person_names import LABEL_BASES, compute_person_labels, given_name, person_label_abbreviations
from .photo_identity import RegisteredPhotoChanged, database_file_identity, file_identity, open_registered_photo
from .search_keys import location_search_keys
from .storage import (
    QUERY_CACHE_TAG_IMAGES,
    QUERY_CACHE_TAG_PERSONS,
    QUERY_CACHE_TAG_RENAMES,
    QUERY_CACHE_TAG_SETTINGS,
    _id_batches,
    get_filename_person_block_separator,
    get_filename_person_joiner,
    get_filename_person_name_form,
    get_filename_person_suffix_format,
    invalidate_image_query_cache,
)
from .image_listing import (
    MAX_IMAGE_PAGE_SIZE,
    _descendant_filter,
    _matching_images_cte,
    _normalize_person_filters,
)
from .location_aliases import alias_location_ids
from .person_directory import _load_person_name_rows

logger = logging.getLogger("face_manager.filename_rename")


def _rename_filename_limit(directory: str) -> int:
    if os.name == "nt":
        return 255
    try:
        return os.pathconf(directory, "PC_NAME_MAX")
    except (AttributeError, OSError, ValueError):
        return 255


# After this age the list is rebuilt for preview and apply. The page and the
# count may still show it (while one background thread rebuilds it) until the
# hard TTL, but never after a write invalidated it by tag (see
# ``AppCache.get_or_set_soft``).
RENAME_CANDIDATE_CACHE_TTL_SECONDS = 600.0
RENAME_CANDIDATE_CACHE_HARD_TTL_SECONDS = 3600.0
# Measuring tens of thousands of nested candidates costs about as much as
# building them, so the entry is charged a flat budget instead.
_RENAME_CANDIDATE_CACHE_BYTES = 32 * 1024 * 1024
_RENAME_CANDIDATE_CACHE_TAGS = frozenset(
    {
        QUERY_CACHE_TAG_RENAMES,
        QUERY_CACHE_TAG_IMAGES,
        QUERY_CACHE_TAG_PERSONS,
        QUERY_CACHE_TAG_SETTINGS,
    }
)


def _dedupe_alias_candidates(candidates: list[dict]) -> list[dict]:
    """Drop candidates that name the same file as another candidate of the photo.

    A photo can be registered under its real folder and under a symlinked alias
    of that folder. Renaming both entries would collide, so only the location
    under the real path stays (otherwise the one with the lowest id). Copies of
    a photo in different real folders are separate files and all stay.
    """
    ignored = alias_location_ids(
        (candidate["location_id"], candidate["image_id"], candidate["path"]) for candidate in candidates
    )
    if not ignored:
        return candidates
    return [candidate for candidate in candidates if candidate["location_id"] not in ignored]


def _load_all_filename_rename_candidates(
    *,
    block_separator,
    joiner,
    name_form,
    folders,
    persons,
    sort_by,
    sort_direction,
) -> list[dict]:
    conn = get_conn()
    try:
        # One pass over tens of thousands of photo rows: reading through a
        # memory map avoids a system call per page (about a third faster).
        conn.execute("PRAGMA mmap_size = 268435456")
        rows = _fetch_filename_rename_candidate_rows(
            conn,
            folders=folders,
            persons=persons,
            sort_by=sort_by,
            sort_direction=sort_direction,
            limit=None,
            offset=0,
        )
    finally:
        conn.close()
    candidates = _build_filename_rename_candidates_from_rows(
        rows,
        block_separator=block_separator,
        joiner=joiner,
        name_form=name_form,
    )
    return _dedupe_alias_candidates(candidates)


class _CandidateListSpec(NamedTuple):
    """One filter, sort and name format: the identity of a cached candidate list."""

    suffix_format: str
    block_separator: str
    joiner: str
    name_form: str
    folders: list
    persons: list
    sort_by: str
    sort_direction: str

    @property
    def cache_key(self) -> tuple:
        return (
            "filename_rename_candidate_list",
            self.suffix_format,
            self.block_separator,
            self.joiner,
            self.name_form,
            tuple(self.folders),
            tuple(self.persons),
            self.sort_by,
            self.sort_direction,
        )


_last_candidate_request = float("-inf")


def last_candidate_request_at() -> float:
    """Return when (``time.monotonic``) a candidate list was last requested."""
    return _last_candidate_request


def _note_candidate_request() -> None:
    global _last_candidate_request
    _last_candidate_request = time.monotonic()


def _candidate_list_spec(suffix_format, folders, persons, sort_by, sort_direction) -> _CandidateListSpec:
    return _CandidateListSpec(
        suffix_format or get_filename_person_suffix_format(),
        get_filename_person_block_separator(),
        get_filename_person_joiner(),
        get_filename_person_name_form(),
        folders or [],
        _normalize_person_filters(persons),
        "folder" if sort_by == "folder" else "date",
        "asc" if sort_direction == "asc" else "desc",
    )


def _cached_candidate_list(spec: _CandidateListSpec, *, allow_stale: bool = False) -> list[dict]:
    """Return the cached list; only pages and the count pass ``allow_stale``.

    Preview and apply (including "rename all") must act on a list that is
    younger than the soft TTL and was never invalidated, so they never pass it.
    """
    return app_cache.get_or_set_soft(
        spec.cache_key,
        lambda: _load_all_filename_rename_candidates(
            block_separator=spec.block_separator,
            joiner=spec.joiner,
            name_form=spec.name_form,
            folders=spec.folders,
            persons=spec.persons,
            sort_by=spec.sort_by,
            sort_direction=spec.sort_direction,
        ),
        soft_ttl_seconds=RENAME_CANDIDATE_CACHE_TTL_SECONDS,
        ttl_seconds=RENAME_CANDIDATE_CACHE_HARD_TTL_SECONDS,
        tags=set(_RENAME_CANDIDATE_CACHE_TAGS),
        size_bytes=_RENAME_CANDIDATE_CACHE_BYTES,
        allow_stale=allow_stale,
    )


def _filename_rename_candidate_list(
    suffix_format,
    folders,
    persons,
    sort_by,
    sort_direction,
    *,
    allow_stale: bool = False,
) -> list[dict]:
    """Return the complete ordered candidate list for one filter and sort.

    Whether a photo is a candidate depends on its file on disk and on the name
    preview, so the list cannot be cut in SQL. It is built once per filter and
    sort and reused by every page and by the count, which keeps page cost
    independent of the offset and the total stable across pages. Image,
    person, rename and setting changes invalidate it.
    """
    _note_candidate_request()
    return _cached_candidate_list(
        _candidate_list_spec(
            suffix_format,
            folders,
            persons,
            sort_by,
            sort_direction,
        ),
        allow_stale=allow_stale,
    )


def warm_default_filename_rename_candidates() -> int:
    """Build the unfiltered, newest-first list (the page's start) into the cache."""
    return len(_cached_candidate_list(_candidate_list_spec(None, [], [], "date", "desc")))


def default_filename_rename_candidates_cached() -> bool:
    """Whether a list younger than the soft TTL is cached (an older one still needs a rebuild)."""
    spec = _candidate_list_spec(None, [], [], "date", "desc")
    age = app_cache.peek_age(spec.cache_key)
    return age is not None and age <= RENAME_CANDIDATE_CACHE_TTL_SECONDS


_background_builds: set[tuple] = set()
_background_builds_lock = threading.Lock()


def _build_full_list_in_background(spec: _CandidateListSpec) -> None:
    """Finish the complete list off the request thread (single flight per list)."""
    key = spec.cache_key
    with _background_builds_lock:
        if key in _background_builds:
            return
        _background_builds.add(key)

    def build() -> None:
        try:
            _cached_candidate_list(spec)
        except Exception:
            logger.warning("Could not build the filename candidate list in the background", exc_info=True)
        finally:
            with _background_builds_lock:
                _background_builds.discard(key)

    threading.Thread(target=build, name="rename-candidate-list", daemon=True).start()


# A first page is cut from an exact ordered prefix of the library while the
# full list builds. Beyond this many rows the full list is the better deal.
_PREFIX_MAX_ROWS = 2000
_PREFIX_CHUNK = 300
_PREFIX_SLACK = 50


def _ordered_date_prefix_locations(conn, spec: _CandidateListSpec, wanted: int):
    """Return (location_id, image_id) of the first ``wanted`` rows of the date order, ties included.

    Walks the ``created_at`` index lazily and checks each chunk against the
    filters, so only the head of the library is touched. ``None`` when fewer
    rows have a date: undated locations sort last and the head is not exact.
    """
    cte, params = _matching_images_cte(folders=spec.folders, persons=spec.persons)
    folder_conditions, folder_params = _descendant_filter(spec.folders)
    folder_scope = f"AND ({' OR '.join(folder_conditions)})" if folder_conditions else ""
    direction = "ASC" if spec.sort_direction == "asc" else "DESC"
    try:
        cursor = conn.execute(
            f"""
            SELECT location.id, location.image_id, location.created_at
            FROM image_location location INDEXED BY idx_image_location_created_at
            WHERE location.created_at IS NOT NULL {folder_scope}
              AND {visible_location_sql("location")}
              AND EXISTS (
                SELECT 1
                FROM face named_face
                JOIN cluster named_cluster ON named_cluster.id = named_face.cluster_id
                JOIN person named_person ON named_person.id = named_cluster.person_id
                WHERE named_face.image_id = location.image_id
              )
            ORDER BY location.created_at {direction}
            """,
            folder_params,
        )
    except sqlite3.OperationalError:
        return None
    selected: list[tuple[int, int]] = []
    boundary = None
    try:
        while True:
            chunk = cursor.fetchmany(_PREFIX_CHUNK)
            if not chunk:
                break
            matching = {
                row[0]
                for row in conn.execute(
                    f"{cte} SELECT image_id FROM matching_images WHERE image_id IN (SELECT value FROM json_each(?))",
                    [*params, json.dumps(sorted({row[1] for row in chunk}))],
                )
            }
            for location_id, image_id, created_at in chunk:
                if image_id not in matching:
                    continue
                if len(selected) >= wanted:
                    if created_at != boundary:
                        return selected
                else:
                    boundary = created_at
                selected.append((location_id, image_id))
    finally:
        cursor.close()
    return selected if len(selected) >= wanted else None


def _filename_rename_prefix_page(spec: _CandidateListSpec, limit: int, offset: int) -> list[dict] | None:
    """Return the page ``offset``..``offset + limit`` of the list without building all of it.

    The rows are the exact head of the full list: the date order is cut at a
    row of the ``created_at`` index (ties included), the cut rows go through
    the same filters, file check, preview and alias de-duplication, and
    alias siblings of these photos are loaded even when they sort later, so
    a pair that straddles the cut is still reduced to one candidate.
    ``None`` means the head cannot be cut exactly or cheaply; use the full list.
    """
    wanted = offset + limit
    if spec.sort_by != "date" or wanted > _PREFIX_MAX_ROWS:
        return None
    window = wanted + max(_PREFIX_SLACK, wanted // 4)
    conn = get_conn()
    try:
        while window <= 4 * _PREFIX_MAX_ROWS:
            prefix = _ordered_date_prefix_locations(conn, spec, window)
            if prefix is None:
                return None
            head = {location_id for location_id, _ in prefix}
            folder_conditions, folder_params = _descendant_filter(spec.folders)
            folder_scope = f"AND ({' OR '.join(folder_conditions)})" if folder_conditions else ""
            rows = conn.execute(
                f"""
                WITH matching_locations AS (
                    SELECT
                        location.id AS location_id,
                        location.image_id,
                        location.path,
                        location.directory,
                        location.filename,
                        location.created_at,
                        location.person_name_suffix
                    FROM catalog_image_location location
                    WHERE location.image_id IN (SELECT value FROM json_each(?))
                    {folder_scope}
                )
                {_rename_face_rows_select("matching_locations", spec.sort_by, spec.sort_direction)}
                """,
                [json.dumps(sorted({image_id for _, image_id in prefix})), *folder_params],
            ).fetchall()
            candidates = _dedupe_alias_candidates(
                _build_filename_rename_candidates_from_rows(
                    rows,
                    block_separator=spec.block_separator,
                    joiner=spec.joiner,
                    name_form=spec.name_form,
                )
            )
            head_candidates = [candidate for candidate in candidates if candidate["location_id"] in head]
            if len(head_candidates) >= wanted:
                return head_candidates[offset:wanted]
            window *= 2
        return None
    finally:
        conn.close()


def list_filename_rename_candidates(
    suffix_format: str | None = None,
    folders=None,
    persons=None,
    sort_by: str = "date",
    sort_direction: str = "desc",
    limit: int | None = 100,
    offset: int = 0,
    *,
    allow_prefix: bool = False,
    allow_stale: bool | None = None,
):
    """List image locations whose filenames should be updated with person names.

    With ``allow_prefix`` a caller that does not need the total gets a first
    page from an exact ordered prefix while the complete list is not cached
    yet (the total is then ``None`` and the full list builds in the background).
    A page (``limit`` given) may come from a list that outlived its soft TTL
    while it rebuilds; the complete list (``limit=None``, used by preview and
    "rename all") never does. ``allow_stale`` overrides that default.
    """
    _note_candidate_request()
    spec = _candidate_list_spec(suffix_format, folders, persons, sort_by, sort_direction)
    if allow_prefix and limit is not None and app_cache.peek(spec.cache_key) is None:
        page_limit = max(1, min(int(limit), MAX_IMAGE_PAGE_SIZE))
        page = _filename_rename_prefix_page(spec, page_limit, max(0, int(offset)))
        if page is not None:
            _build_full_list_in_background(spec)
            return page, None
    if allow_stale is None:
        allow_stale = limit is not None
    candidates = _cached_candidate_list(spec, allow_stale=allow_stale)
    total = len(candidates)
    if limit is None:
        return list(candidates), total
    limit = max(1, min(int(limit), MAX_IMAGE_PAGE_SIZE))
    offset = max(0, int(offset))
    return candidates[offset : offset + limit], total


def _filename_rename_location_order(prefix: str, sort_by: str, sort_direction: str):
    """Return the ORDER BY clause for filename rename candidate locations."""
    direction = "ASC" if sort_direction == "asc" else "DESC"
    if sort_by == "folder":
        return (
            f"{prefix}directory COLLATE NOCASE {direction}, "
            f"{prefix}filename COLLATE NOCASE ASC, "
            f"{prefix}path COLLATE NOCASE ASC, "
            f"{prefix}location_id ASC"
        )
    return (
        f"{prefix}created_at IS NULL ASC, "
        f"{prefix}created_at {direction}, "
        f"{prefix}filename COLLATE NOCASE ASC, "
        f"{prefix}path COLLATE NOCASE ASC, "
        f"{prefix}location_id ASC"
    )


def _fetch_filename_rename_candidate_rows(
    conn,
    *,
    folders,
    persons,
    sort_by: str,
    sort_direction: str,
    limit: int | None,
    offset: int,
):
    """Fetch ordered face rows for a slice of image locations."""
    cte, params = _matching_images_cte(folders=folders, persons=persons)
    folder_conditions, folder_params = _descendant_filter(folders)
    folder_scope = f"AND ({' OR '.join(folder_conditions)})" if folder_conditions else ""
    query_params = [*params, *folder_params]
    location_order = _filename_rename_location_order("matching_locations.", sort_by, sort_direction)
    if limit is None:
        paging_cte = ""
        from_table = "matching_locations"
    else:
        paging_cte = f"""
        , paged_locations AS (
            SELECT *
            FROM matching_locations
            ORDER BY {location_order}
            LIMIT ? OFFSET ?
        )
        """
        from_table = "paged_locations"
        query_params.extend((limit, offset))

    return conn.execute(
        f"""
        {cte}
        , matching_locations AS (
            SELECT
                location.id AS location_id,
                location.image_id,
                location.path,
                location.directory,
                location.filename,
                location.created_at,
                location.person_name_suffix
            FROM catalog_image_location location
            JOIN matching_images
                ON matching_images.image_id = location.image_id
            WHERE EXISTS (
                SELECT 1
                FROM face named_face
                JOIN cluster named_cluster ON named_cluster.id = named_face.cluster_id
                JOIN person named_person ON named_person.id = named_cluster.person_id
                WHERE named_face.image_id = location.image_id
            )
            {folder_scope}
        )
        {paging_cte}
        {_rename_face_rows_select(from_table, sort_by, sort_direction)}
        """,
        query_params,
    ).fetchall()


def _rename_face_rows_select(from_table: str, sort_by: str, sort_direction: str) -> str:
    """Select the face rows of already chosen image locations in list order."""
    return f"""
        SELECT
            {from_table}.location_id,
            {from_table}.image_id,
            {from_table}.path,
            {from_table}.directory,
            {from_table}.filename,
            {from_table}.created_at,
            {from_table}.person_name_suffix,
            f.id AS face_id,
            f.bbox_x,
            p.id AS person_id,
            p.name AS person_name,
            p.first_name AS person_first_name,
            p.last_name AS person_last_name,
            p.nickname AS person_nickname
        FROM {from_table}
        JOIN face f ON f.image_id = {from_table}.image_id
        JOIN cluster c ON f.cluster_id = c.id
        JOIN person p ON c.person_id = p.id
        ORDER BY {_filename_rename_location_order(f"{from_table}.", sort_by, sort_direction)}, f.bbox_x ASC, f.id ASC
    """


def _filename_person_names(location_rows, name_form: str) -> tuple[list[str], list[str], list[str]]:
    """Return the written names, aligned full names and legacy short forms.

    People are deduplicated by id. In the first-name and nickname forms, equal
    forms of different people in the same photo are told apart with the label
    algorithm, limited to this photo and without an abbreviation dot.
    """
    people = {}
    for row in location_rows:
        people.setdefault(
            row["person_id"],
            {
                "id": row["person_id"],
                "name": row["person_name"],
                "first_name": row["person_first_name"],
                "last_name": row["person_last_name"],
                "nickname": row["person_nickname"],
            },
        )
    short_forms = {
        form: compute_person_labels(people.values(), base=LABEL_BASES[form], abbreviation_dot=False)
        for form in ("first", "nickname")
    }
    forms = short_forms.get(name_form)
    if forms is None:
        forms = {person_id: person["name"] for person_id, person in people.items()}
    written, full_names, seen = [], [], set()
    for person_id, person in people.items():
        form = (forms[person_id] or "").strip()
        if not form or form.casefold() in seen:
            continue
        seen.add(form.casefold())
        written.append(form)
        full_names.append((person["name"] or "").strip())
    short_names = [name for labels in short_forms.values() for name in labels.values()]
    for person in people.values():
        first_name = person["first_name"]
        last_name = person["last_name"]
        first = given_name(first_name)
        short_names.extend((person["nickname"], first_name, first, last_name))
        short_names.extend(sorted(person_label_abbreviations(person)))
        if first and first != first_name and last_name:
            short_names.append(f"{first} {last_name}")
    return written, full_names, [name for name in short_names if name]


def _build_filename_rename_candidates_from_rows(
    rows,
    *,
    block_separator: str,
    joiner: str,
    name_form: str = "full",
    library_names: list[str] | None = None,
):
    """Build rename candidates from ordered face rows.

    ``library_names`` (default: every person's full name) lets the preview
    recognize an older appendix that still names someone no longer tagged.
    """
    if library_names is None:
        library_names = [person["name"] for person in _load_person_name_rows()]
    candidates = []
    grouped_rows = []
    current_location_rows = []
    current_location_id = None
    for row in rows:
        location_id = row["location_id"]
        if current_location_id is None or current_location_id == location_id:
            current_location_rows.append(row)
            current_location_id = location_id
            continue
        grouped_rows.append(current_location_rows)
        current_location_rows = [row]
        current_location_id = location_id
    if current_location_rows:
        grouped_rows.append(current_location_rows)

    filename_limits = {}
    people_names: dict[tuple, tuple] = {}
    for location_rows in grouped_rows:
        first_row = location_rows[0]
        if not os.path.isfile(filesystem_path(first_row["path"])):
            continue
        directory = first_row["directory"]
        if directory not in filename_limits:
            filename_limits[directory] = _rename_filename_limit(directory)
        # Photos of the same people in the same order share their written names.
        people_key = tuple(
            (
                row["person_id"],
                row["person_name"],
                row["person_first_name"],
                row["person_last_name"],
                row["person_nickname"],
            )
            for row in location_rows
        )
        names = people_names.get(people_key)
        if names is None:
            names = people_names[people_key] = _filename_person_names(location_rows, name_form)
        written_names, full_names, short_names = names
        preview = build_person_filename_preview(
            first_row["filename"],
            written_names,
            block_separator=block_separator,
            joiner=joiner,
            filename_limit=filename_limits[directory],
            known_names=None if name_form == "full" else full_names,
            stored_suffix=first_row["person_name_suffix"],
            short_names=short_names,
            library_names=library_names,
        )
        if not preview:
            continue
        candidates.append(
            {
                "location_id": first_row["location_id"],
                "image_id": first_row["image_id"],
                "path": first_row["path"],
                "directory": first_row["directory"],
                "created_at": first_row["created_at"],
                "current_filename": preview["current_filename"],
                "proposed_filename": preview["proposed_filename"],
                "proposed_path": os.path.join(first_row["directory"], preview["proposed_filename"]),
                "detected_person_names": preview["detected_person_names"],
                "detected_person_full_names": list(full_names),
                "current_suffix_person_names": preview["current_suffix_person_names"],
                "person_name_suffix": preview["person_name_suffix"],
                "validation_error": preview["validation_error"],
                "omitted_person_count": preview["omitted_person_count"],
            }
        )
    return candidates


def count_filename_rename_candidates(
    suffix_format: str | None = None,
    folders=None,
    persons=None,
    sort_by: str = "date",
    sort_direction: str = "desc",
):
    """Count rename candidates after preview filtering (may use a list that is rebuilding)."""
    return len(
        _filename_rename_candidate_list(
            suffix_format,
            folders,
            persons,
            sort_by,
            sort_direction,
            allow_stale=True,
        )
    )


def list_filename_rename_candidates_for_paths(
    paths: list[str] | None,
    *,
    suffix_format: str | None = None,
    folders=None,
    persons=None,
):
    """Build rename candidates for specific image paths only."""
    requested_paths = list(dict.fromkeys(path for path in (paths or []) if path))
    if not requested_paths:
        return []

    block_separator = get_filename_person_block_separator()
    joiner = get_filename_person_joiner()
    name_form = get_filename_person_name_form()
    folders = folders or []
    persons = _normalize_person_filters(persons)
    placeholders = ",".join("?" for _ in requested_paths)

    conn = get_conn()
    try:
        cte, params = _matching_images_cte(folders=folders, persons=persons)
        folder_conditions, folder_params = _descendant_filter(folders)
        folder_scope = f"AND ({' OR '.join(folder_conditions)})" if folder_conditions else ""
        rows = conn.execute(
            f"""
            {cte}
            SELECT
                location.id AS location_id,
                location.image_id,
                location.path,
                location.directory,
                location.filename,
                location.created_at,
                location.person_name_suffix,
                f.id AS face_id,
                f.bbox_x,
                p.id AS person_id,
                p.name AS person_name,
                p.first_name AS person_first_name,
                p.last_name AS person_last_name,
                p.nickname AS person_nickname
            FROM catalog_image_location location
            JOIN matching_images
                ON matching_images.image_id = location.image_id
            JOIN face f ON f.image_id = location.image_id
            JOIN cluster c ON f.cluster_id = c.id
            JOIN person p ON c.person_id = p.id
            WHERE location.path IN ({placeholders})
            {folder_scope}
            ORDER BY location.path COLLATE NOCASE ASC, location.id ASC, f.bbox_x ASC, f.id ASC
            """,
            [*params, *requested_paths, *folder_params],
        ).fetchall()
    finally:
        conn.close()

    candidates = _build_filename_rename_candidates_from_rows(
        rows,
        block_separator=block_separator,
        joiner=joiner,
        name_form=name_form,
    )
    candidate_by_path = {candidate["path"]: candidate for candidate in candidates}
    return [candidate_by_path[path] for path in requested_paths if path in candidate_by_path]


def list_all_filename_rename_candidates(
    suffix_format: str | None = None,
    folders=None,
    persons=None,
    sort_by: str = "date",
    sort_direction: str = "desc",
):
    """Return the complete rename candidate list without pagination."""
    candidates, _ = list_filename_rename_candidates(
        suffix_format=suffix_format,
        folders=folders,
        persons=persons,
        sort_by=sort_by,
        sort_direction=sort_direction,
        limit=None,
        offset=0,
    )
    return candidates


def _refresh_canonical_image_location(cur, image_id: int):
    """Keep the legacy canonical image columns aligned with image locations."""
    row = cur.execute(
        """
        SELECT path, directory, filename
        FROM image_location
        WHERE image_id = ?
        ORDER BY path COLLATE NOCASE ASC
        LIMIT 1
        """,
        (image_id,),
    ).fetchone()
    if row:
        cur.execute(
            """
            UPDATE image
            SET path = ?, directory = ?, filename = ?
            WHERE id = ?
            """,
            (row["path"], row["directory"], row["filename"], image_id),
        )


def _selected_rename_candidates(
    selected_paths: list[str] | None = None,
    rename_all: bool = False,
    excluded_paths: list[str] | None = None,
    folders=None,
    persons=None,
    sort_by: str = "date",
    sort_direction: str = "desc",
):
    selected_paths = list(dict.fromkeys(selected_paths or []))
    excluded = {path for path in (excluded_paths or []) if path}

    if rename_all:
        candidates = list_all_filename_rename_candidates(
            suffix_format=None,
            folders=folders,
            persons=persons,
            sort_by=sort_by,
            sort_direction=sort_direction,
        )
        return [candidate for candidate in candidates if candidate["path"] not in excluded]
    return list_filename_rename_candidates_for_paths(
        selected_paths,
        suffix_format=None,
        folders=folders,
        persons=persons,
    )


def _rename_name_key(name: str) -> str:
    if os.name == "nt":
        return name.upper()
    if sys.platform == "darwin":
        return unicodedata.normalize("NFD", name).casefold()
    return name


def _case_only_existing_target(source: str, target: str) -> bool:
    source_name, target_name = os.path.basename(source), os.path.basename(target)
    source_key = unicodedata.normalize("NFD", source_name).casefold()
    target_key = unicodedata.normalize("NFD", target_name).casefold()
    if source_name == target_name or source_key != target_key:
        return False
    try:
        if not os.path.samefile(source, target):
            return False
        # A distinct entry can be a hard link to the same file. It is occupied.
        with os.scandir(os.path.dirname(source)) as entries:
            return not any(entry.name == target_name for entry in entries)
    except OSError:
        return False


def _rename_file_identity(source_stat):
    return (
        source_stat.st_dev,
        source_stat.st_ino,
        stat.S_IFMT(source_stat.st_mode),
        source_stat.st_size,
        source_stat.st_mtime_ns,
    )


def _rename_source_token(source_stat) -> str:
    identity = (*_rename_file_identity(source_stat), source_stat.st_ctime_ns)
    return hashlib.sha256(repr(identity).encode("ascii")).hexdigest()


def _rename_destination(candidate):
    source = candidate["path"]
    filename = candidate["proposed_filename"]
    directory = os.path.dirname(source)
    target = os.path.join(directory, filename)
    error = filename_validation_error(filename, _rename_filename_limit(directory))
    if not error and os.name == "nt":
        extended_units = len(filesystem_path(target).encode("utf-16-le", errors="surrogatepass")) // 2
        if extended_units >= 32767:
            error = "filename_too_long"
    if error:
        return target, error, None
    if source == target:
        return target, "already_matches", None
    source_fs, target_fs = filesystem_path(source), filesystem_path(target)
    try:
        source_stat = os.lstat(source_fs)
    except OSError:
        return target, "missing_source", None
    if stat.S_ISLNK(source_stat.st_mode):
        return target, "source_alias", None
    if not stat.S_ISREG(source_stat.st_mode):
        return target, "missing_source", None
    if os.path.lexists(target_fs) and not _case_only_existing_target(source_fs, target_fs):
        return target, "target_exists", None
    return target, None, source_stat


def _build_location_rename_plan(candidates):
    plan = []
    source_entries = defaultdict(list)
    target_entries = defaultdict(list)
    real_directories = {}
    ready_paths = set()

    def entry_key(path):
        directory = os.path.dirname(path)
        if directory not in real_directories:
            real_directories[directory] = os.path.normcase(os.path.realpath(filesystem_path(directory)))
        return real_directories[directory], _rename_name_key(os.path.basename(path))

    for candidate in candidates:
        source = candidate["path"]
        target, reason, source_stat = _rename_destination(candidate)
        item = {
            "path": source,
            "target_path": target,
            "reason": reason,
            "source_token": _rename_source_token(source_stat) if source_stat is not None else None,
        }
        plan.append(item)
        if reason not in (None, "target_exists"):
            continue
        source_entries[entry_key(source)].append(item)
        target_entries[entry_key(target)].append(item)
        if reason is None:
            ready_paths.add(target)

    for entries in source_entries.values():
        if len(entries) > 1:
            for item in entries:
                item["reason"] = "source_alias"
    for entries in target_entries.values():
        if len(entries) > 1:
            for item in entries:
                if item["reason"] is None:
                    item["reason"] = "batch_target_conflict"

    # A registered but disconnected copy must keep its database path too.
    registered_paths = set()
    if ready_paths:
        image_ids = sorted({candidate["image_id"] for candidate in candidates})
        with closing(get_conn()) as conn:
            for paths in _id_batches(sorted(ready_paths)):
                marks = ",".join("?" for _ in paths)
                rows = conn.execute(f"SELECT path FROM image_location WHERE path IN ({marks})", paths)
                registered_paths.update(row["path"] for row in rows)
            # Renaming a source through one directory alias would otherwise
            # orphan other paths registered for the same photo.
            for batch in _id_batches(image_ids):
                marks = ",".join("?" for _ in batch)
                rows = conn.execute(f"SELECT path FROM image_location WHERE image_id IN ({marks})", batch)
                for row in rows:
                    for item in source_entries.get(entry_key(row["path"]), ()):
                        if item["reason"] is None and item["path"] != row["path"]:
                            item["reason"] = "source_alias"
    for item in plan:
        if item["reason"] is None and item["target_path"] in registered_paths:
            item["reason"] = "target_exists"
        if item["reason"] is not None:
            item["source_token"] = None
    return plan


def preview_image_location_renames(**selection):
    """Inspect the real destinations for the selected batch without renaming files."""
    items = _build_location_rename_plan(_selected_rename_candidates(**selection))
    planned_paths = {item["path"] for item in items}
    if not selection.get("rename_all"):
        for path in dict.fromkeys(selection.get("selected_paths") or []):
            if path not in planned_paths:
                items.append({"path": path, "target_path": None, "reason": "preview_changed", "source_token": None})
    ready = sum(item["reason"] is None for item in items)
    return {"items": items, "ready_count": ready, "skipped_count": len(items) - ready}


@lru_cache(maxsize=1)
def _exclusive_rename_function():
    try:
        libc = ctypes.CDLL(None, use_errno=True)
    except OSError:
        return None
    if sys.platform == "darwin":
        rename = getattr(libc, "renamex_np", None)
        if rename is not None:
            rename.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
            return lambda source, target: rename(source, target, 0x00000004)  # RENAME_EXCL
    elif sys.platform.startswith("linux"):
        rename = getattr(libc, "renameat2", None)
        if rename is not None:
            rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
            return lambda source, target: rename(-100, source, -100, target, 1)  # AT_FDCWD, RENAME_NOREPLACE
    return None


def _rename_noreplace(source: str, target: str):
    """Move on one filesystem using an exclusive destination operation."""
    if os.name == "nt":
        os.rename(source, target)
        return
    exclusive_rename = _exclusive_rename_function()
    if exclusive_rename is not None:
        if exclusive_rename(os.fsencode(source), os.fsencode(target)) == 0:
            return
        error_number = ctypes.get_errno()
        if error_number not in {errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP}:
            raise OSError(error_number, os.strerror(error_number), target)
    # A link/unlink fallback cannot atomically protect the source from being
    # replaced between those operations. Leave both paths alone in that case.
    raise OSError(errno.EOPNOTSUPP, "Das Dateisystem unterstützt kein sicheres Umbenennen.", target)


class _RenameSourceChanged(OSError):
    """The file moved into staging differs from the approved file."""


class _RenameRecoveryRequired(OSError):
    """The staged file was kept because its original path could not be restored."""

    def __init__(self, path: str):
        self.recovery_path = path
        super().__init__(f"Die Umbenennung ist noch offen. Prüfe den Wiederherstellungspfad {path}.")


@contextmanager
def _rename_operation_lock():
    """Serialize file moves and recovery across processes sharing a library."""
    from ..db.schema import DB_PATH

    fd = os.open(
        filesystem_path(os.fspath(DB_PATH) + ".rename.lock"),
        os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0),
        0o600,
    )
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("Die Umbenennungssperre ist nicht verfügbar.")
        if os.name == "nt":
            import msvcrt

            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

        # Backups may carry the journal, but only the originating installation
        # can authorize recovery writes to the original files.
        os.lseek(fd, 1, os.SEEK_SET)
        key = os.read(fd, 32)
        if len(key) != 32:
            key = os.urandom(32)
            os.lseek(fd, 1, os.SEEK_SET)
            if os.write(fd, key) != len(key):
                raise OSError("Der Wiederherstellungsschlüssel konnte nicht gespeichert werden.")
            os.fsync(fd)
        yield key
    finally:
        os.close(fd)


_RENAME_INTENT_FIELDS = ("location_id", "image_id", "source_path", "target_path", "staging_path", "file_identity")


def _rename_intent_proof(intent, key: bytes) -> bytes:
    fields = [intent[name] for name in _RENAME_INTENT_FIELDS]
    if intent["source_hash"]:
        fields.append(intent["source_hash"])
    return hmac.digest(key, json.dumps(fields).encode(), "sha256")


def _rename_intent_is_local(intent, key: bytes) -> bool:
    proof = intent["proof"]
    return isinstance(proof, bytes) and hmac.compare_digest(proof, _rename_intent_proof(intent, key))


def _move_rename_location(source: str, target: str, source_stat, staging: str):
    # Verify the actual moved file in a private directory before occupying the
    # public target. The two moves also handle case changes on insensitive filesystems.
    staging_dir = os.path.dirname(staging)
    os.mkdir(staging_dir, mode=0o700)
    try:
        _rename_noreplace(source, staging)
        try:
            if _rename_file_identity(os.lstat(staging)) != _rename_file_identity(source_stat):
                raise _RenameSourceChanged()
            _rename_noreplace(staging, target)
        except OSError:
            try:
                _rename_noreplace(staging, source)
            except OSError as exc:
                logger.exception("Could not restore source path; file retained at %s", staging)
                raise _RenameRecoveryRequired(staging) from exc
            raise
    finally:
        try:
            os.rmdir(staging_dir)
        except OSError:
            logger.debug("Rename staging directory retained at %s", staging_dir)


_KEEP_PERSON_NAME_SUFFIX = object()


def _publish_registered_rename(
    intent,
    destination: str,
    file_info,
    person_name_suffix=_KEEP_PERSON_NAME_SUFFIX,
) -> None:
    """Publish a moved file; a new name also records the appended person block."""
    device, inode, size, modified, changed = database_file_identity(file_identity(file_info))
    keep_suffix = person_name_suffix is _KEEP_PERSON_NAME_SUFFIX
    with closing(get_conn()) as conn, conn:
        cur = conn.execute(
            """UPDATE image_location
               SET path = ?, filename = ?, file_size = ?, modified_at_ns = ?,
                   file_device = ?, file_inode = ?, file_changed_at_ns = ?,
                   person_name_suffix = CASE WHEN ? THEN person_name_suffix ELSE ? END,
                   search_filename_key = ?, search_path_key = ?
               WHERE id = ? AND image_id = ? AND path = ?""",
            (
                destination,
                os.path.basename(destination),
                size,
                modified,
                device,
                inode,
                changed,
                int(keep_suffix),
                None if keep_suffix else person_name_suffix,
                *location_search_keys(destination, os.path.basename(destination)),
                intent["location_id"],
                intent["image_id"],
                intent["source_path"],
            ),
        )
        if cur.rowcount == 0:
            raise sqlite3.IntegrityError("Der registrierte Dateipfad wurde geändert.")
        _refresh_canonical_image_location(cur, intent["image_id"])
        cur.execute("DELETE FROM image_rename_intent WHERE location_id = ?", (intent["location_id"],))


def _verified_rename_info(path, identity, source_hash):
    """Verify candidate bytes before blessing a new filesystem identity."""
    try:
        info = os.lstat(filesystem_path(path))
        if _rename_file_identity(info) != identity:
            return None
        source, verified = open_registered_photo(path, source_hash, None)
        with source:
            return verified if _rename_file_identity(verified) == identity else None
    except (FileNotFoundError, RegisteredPhotoChanged):
        return None


def _rename_registered_file(candidate, source: str, target: str, source_stat) -> None:
    source_fs, target_fs = filesystem_path(source), filesystem_path(target)
    stage_directory = os.path.join(os.path.realpath(os.path.dirname(source_fs)), f".face-manager-rename-{uuid4().hex}")
    stage_fs = os.path.join(stage_directory, os.path.basename(source_fs))
    source_identity = _rename_file_identity(source_stat)
    intent = {
        "location_id": candidate["location_id"],
        "image_id": candidate["image_id"],
        "source_path": source,
        "target_path": target,
        "staging_path": stored_path(stage_fs),
        "file_identity": json.dumps(source_identity),
    }
    with _rename_operation_lock() as key:
        with closing(get_conn()) as conn, conn:
            pending = conn.execute(
                """SELECT staging_path FROM image_rename_intent
                   WHERE location_id = ? OR source_path = ? OR target_path = ?""",
                (intent["location_id"], target, target),
            ).fetchone()
            if pending is not None:
                raise _RenameRecoveryRequired(pending["staging_path"])
            registered = conn.execute(
                """SELECT COALESCE(location.content_hash, image.content_hash),
                          location.file_device, location.file_inode, location.file_size,
                          location.modified_at_ns, location.file_changed_at_ns
                   FROM image_location AS location JOIN image ON image.id = location.image_id
                   WHERE location.id = ? AND location.image_id = ? AND location.path = ?""",
                (intent["location_id"], intent["image_id"], source),
            ).fetchone()
            if registered is None:
                raise _RenameSourceChanged()
            content_hash, *expected_identity = registered
            if content_hash or all(value is not None for value in expected_identity):
                try:
                    verified, verified_info = open_registered_photo(source, content_hash, tuple(expected_identity))
                except RegisteredPhotoChanged as exc:
                    raise _RenameSourceChanged() from exc
                with verified:
                    if _rename_file_identity(verified_info) != source_identity:
                        raise _RenameSourceChanged()
            if not content_hash:
                content_hash = calculate_file_hash(source_fs)
                if _rename_source_token(os.lstat(source_fs)) != _rename_source_token(source_stat):
                    raise _RenameSourceChanged()
            intent["source_hash"] = content_hash
            cursor = conn.execute(
                """INSERT INTO image_rename_intent
                   (location_id, image_id, source_path, target_path, staging_path, file_identity, source_hash, proof,
                    person_name_suffix)
                   SELECT id, image_id, ?, ?, ?, ?, ?, ?, ? FROM image_location
                   WHERE id = ? AND image_id = ? AND path = ?""",
                (
                    source,
                    target,
                    intent["staging_path"],
                    intent["file_identity"],
                    content_hash,
                    _rename_intent_proof(intent, key),
                    candidate.get("person_name_suffix"),
                    intent["location_id"],
                    intent["image_id"],
                    source,
                ),
            )
            if cursor.rowcount == 0:
                raise _RenameSourceChanged()

        try:
            _move_rename_location(source_fs, target_fs, source_stat, stage_fs)
        except _RenameRecoveryRequired:
            raise
        except OSError:
            with closing(get_conn()) as conn, conn:
                conn.execute("DELETE FROM image_rename_intent WHERE location_id = ?", (intent["location_id"],))
            raise
        try:
            file_info = _verified_rename_info(target, source_identity, content_hash)
            if file_info is None:
                raise OSError("Die Datei wurde beim Umbenennen ausgetauscht.")
            _publish_registered_rename(intent, target, file_info, candidate.get("person_name_suffix"))
        except (sqlite3.DatabaseError, OSError) as exc:
            raise _RenameRecoveryRequired(target) from exc


def list_interrupted_image_renames() -> dict:
    with closing(get_conn()) as conn:
        pending_count = conn.execute("SELECT COUNT(*) FROM image_rename_intent").fetchone()[0]
        pending = conn.execute(
            """SELECT source_path, target_path, staging_path FROM image_rename_intent
               ORDER BY location_id LIMIT 20""",
        )
        quarantined_count = conn.execute("SELECT COUNT(*) FROM image_rename_quarantine").fetchone()[0]
        quarantined = conn.execute(
            """SELECT source_path, target_path, staging_path FROM image_rename_quarantine
               ORDER BY id DESC LIMIT 20""",
        )
        return {
            "pending_count": pending_count,
            "pending": [dict(row) for row in pending],
            "quarantined_count": quarantined_count,
            "quarantined": [dict(row) for row in quarantined],
        }


def quarantine_restored_rename_intents() -> int:
    """Retain foreign recovery information without locking local photo actions."""
    if not list_interrupted_image_renames()["pending_count"]:
        return 0
    with _rename_operation_lock() as key, closing(get_conn()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        foreign = [
            row["location_id"]
            for row in conn.execute("SELECT * FROM image_rename_intent")
            if not _rename_intent_is_local(row, key)
        ]
        conn.executemany(
            """INSERT INTO image_rename_quarantine
               (location_id, image_id, source_path, target_path, staging_path,
                file_identity, source_hash, proof, quarantined_at)
               SELECT location_id, image_id, source_path, target_path, staging_path,
                      file_identity, source_hash, proof, CURRENT_TIMESTAMP
               FROM image_rename_intent WHERE location_id = ?""",
            ((location_id,) for location_id in foreign),
        )
        conn.executemany(
            "DELETE FROM image_rename_intent WHERE location_id = ?", ((location_id,) for location_id in foreign)
        )
    return len(foreign)


def _recover_registered_rename(intent, key: bytes) -> bool:
    if not _rename_intent_is_local(intent, key):
        return False
    identity = tuple(json.loads(intent["file_identity"]))
    if not identity[1]:
        return False
    source, target, staging = (filesystem_path(intent[name]) for name in ("source_path", "target_path", "staging_path"))
    stage_directory = os.path.dirname(staging)
    if os.path.islink(stage_directory) or os.path.normcase(
        os.path.realpath(os.path.dirname(source))
    ) != os.path.normcase(os.path.dirname(stage_directory)):
        return False

    with closing(get_conn()) as conn:
        source_row = conn.execute(
            """SELECT COALESCE(location.content_hash, image.content_hash)
               FROM image_location AS location JOIN image ON image.id = location.image_id
               WHERE location.id = ? AND location.image_id = ? AND location.path = ?""",
            (intent["location_id"], intent["image_id"], intent["source_path"]),
        ).fetchone()
    if source_row is None:
        return False
    source_hash = intent["source_hash"] or source_row[0]
    if not source_hash:
        return False

    original_info = _verified_rename_info(intent["source_path"], identity, source_hash)
    new_info = _verified_rename_info(intent["target_path"], identity, source_hash)
    if os.path.lexists(staging):
        with_stage = _verified_rename_info(intent["staging_path"], identity, source_hash)
        if with_stage is None or os.path.lexists(source) or new_info is not None:
            return False
        _rename_noreplace(staging, source)
        original_info = _verified_rename_info(intent["source_path"], identity, source_hash)
    if original_info is not None and not (new_info is not None and _case_only_existing_target(target, source)):
        _publish_registered_rename(intent, intent["source_path"], original_info)
    elif new_info is not None:
        # Intents from older versions carry no block; the filename parser takes over.
        suffix = intent["person_name_suffix"] if "person_name_suffix" in intent.keys() else None
        _publish_registered_rename(intent, intent["target_path"], new_info, suffix)
    else:
        return False
    try:
        os.rmdir(stage_directory)
    except OSError:
        pass
    return True


def recover_interrupted_image_renames() -> dict:
    """Resolve intact interrupted moves without touching ambiguous files."""
    resolved_count = 0
    if list_interrupted_image_renames()["pending_count"]:
        with _rename_operation_lock() as key:
            with closing(get_conn()) as conn:
                intents = conn.execute("SELECT * FROM image_rename_intent ORDER BY location_id").fetchall()
            for intent in intents:
                try:
                    resolved_count += int(_recover_registered_rename(intent, key))
                except (OSError, sqlite3.DatabaseError, ValueError):
                    logger.warning(
                        "Could not reconcile file rename for location %s", intent["location_id"], exc_info=True
                    )
    if resolved_count:
        invalidate_image_query_cache()
    return {**list_interrupted_image_renames(), "resolved_count": resolved_count}


def rename_image_locations_to_match_people(
    selected_paths: list[str] | None = None,
    rename_all: bool = False,
    excluded_paths: list[str] | None = None,
    folders=None,
    persons=None,
    sort_by: str = "date",
    sort_direction: str = "desc",
    *,
    confirmed_targets: dict[str, str] | None = None,
    confirmed_source_tokens: dict[str, str] | None = None,
):
    """Apply still-valid, confirmed file renames without replacing any path."""
    candidates = _selected_rename_candidates(
        selected_paths,
        rename_all,
        excluded_paths,
        folders,
        persons,
        sort_by,
        sort_direction,
    )
    plan = _build_location_rename_plan(candidates)

    renamed = []
    skipped = []
    errors = []
    current_paths = {item["path"] for item in plan}
    for path in confirmed_targets or {}:
        if path not in current_paths:
            skipped.append({"path": path, "reason": "preview_changed"})
    for candidate, item in zip(candidates, plan):
        source_path, target_path = item["path"], item["target_path"]
        reason = item["reason"]
        if confirmed_targets is not None:
            if source_path not in confirmed_targets:
                continue
            if confirmed_targets[source_path] != target_path:
                reason = "preview_changed"
        if reason is None:
            _, reason, source_stat = _rename_destination(candidate)
            if reason is None:
                expected_token = item["source_token"]
                if confirmed_source_tokens is not None:
                    expected_token = confirmed_source_tokens.get(source_path)
                if _rename_source_token(source_stat) != expected_token:
                    reason = "source_changed"
        if reason:
            skipped.append({"path": source_path, "reason": reason})
            continue
        try:
            _rename_registered_file(candidate, source_path, target_path, source_stat)
        except (OSError, sqlite3.DatabaseError) as exc:
            if isinstance(exc, _RenameSourceChanged):
                skipped.append({"path": source_path, "reason": "source_changed"})
                continue
            if isinstance(exc, FileExistsError):
                skipped.append({"path": source_path, "reason": "target_exists"})
                continue
            if isinstance(exc, FileNotFoundError):
                skipped.append({"path": source_path, "reason": "missing_source"})
                continue
            error_number = getattr(exc, "errno", None)
            if error_number == errno.EOPNOTSUPP:
                skipped.append({"path": source_path, "reason": "exclusive_rename_unavailable"})
                continue
            if error_number == errno.ENAMETOOLONG or getattr(exc, "winerror", None) == 206:
                skipped.append({"path": source_path, "reason": "filename_too_long"})
                continue
            logger.exception(
                "Could not rename image from %s to %s",
                source_path,
                target_path,
            )
            failure = {"path": source_path, "reason": str(exc)}
            if isinstance(exc, _RenameRecoveryRequired):
                failure["recovery_path"] = exc.recovery_path
            errors.append(failure)
            continue
        renamed.append(
            {
                "from_path": source_path,
                "to_path": target_path,
                "image_id": candidate["image_id"],
            }
        )

    if renamed:
        invalidate_image_query_cache()

    return {
        "renamed": renamed,
        "skipped": skipped,
        "errors": errors,
        "renamed_count": len(renamed),
        "skipped_count": len(skipped),
        "error_count": len(errors),
    }
