"""Image list, filters and search queries."""

import os
import sqlite3
from contextlib import closing

from ..db.schema import (
    FACE_REVIEW_STATUS_ACTIVE,
    FACE_REVIEW_STATUS_NOT_FACE,
    FACE_REVIEW_STATUS_UNKNOWN_PERSON,
    get_conn,
    normalize_person_name_key,
)
from .cache import app_cache
from .desktop import is_windows_path, translate_windows_path
from .geo_query import GeoPhotoSelection, photo_selection_sql
from .library_data_generation import library_data_generation
from .search_keys import photo_search_key, register_search_key_functions
from .storage import (
    QUERY_CACHE_TAG_IMAGES,
    QUERY_CACHE_TAG_PERSONS,
    QUERY_CACHE_TTL_SECONDS,
    UNKNOWN_PERSON_LABEL,
    _face_row_to_dict,
)

MAX_IMAGE_PAGE_SIZE = 200
# Lifetime of unfiltered pages whose key holds the library data fingerprint.
DEFAULT_PAGE_CACHE_TTL_SECONDS = 120.0


def normalize_folder_path(folder_path: str):
    """Trim and normalize a folder path.

    Args:
        folder_path: User-provided folder path.

    Returns:
        Platform-normalized folder path.
    """
    return os.path.normpath(folder_path.strip())


def _descendant_filter(folders):
    """Build SQL conditions selecting folders and descendants.

    Args:
        folders: Folder paths to include.

    Returns:
        SQL condition fragments and bound parameters.
    """
    conditions = []
    params = []
    for folder in dict.fromkeys(normalize_folder_path(path) for path in folders if path):
        # Escape the complete literal prefix, including its trailing separator.
        # On Windows a raw trailing ``\\`` would otherwise escape the SQL ``%``
        # wildcard itself, so only an exact (usually deepest) directory matched.
        separator = "\\" if "\\" in folder and "/" not in folder else os.sep
        trimmed_folder = folder.rstrip(separator)
        prefix = f"{trimmed_folder}{separator}"
        if separator == "/":
            # A binary prefix range respects case-sensitive POSIX paths and
            # keeps literal wildcard characters eligible for an index scan.
            upper = trimmed_folder + chr(ord(separator) + 1)
            conditions.append(
                "(location.directory COLLATE BINARY = ? OR "
                "(location.directory COLLATE BINARY >= ? AND location.directory COLLATE BINARY < ?))"
            )
            params.extend((folder, prefix, upper))
            continue
        escaped = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        conditions.append("(location.directory = ? OR location.directory LIKE ? ESCAPE '\\')")
        params.extend((folder, f"{escaped}%"))
    return conditions, params


def _normalize_person_filters(persons):
    """Normalize person names for deterministic SQL filtering."""
    normalized = []
    seen = set()
    for person in persons or []:
        trimmed = (person or "").strip()
        if not trimmed:
            continue
        key = normalize_person_name_key(trimmed)
        if key in seen:
            continue
        seen.add(key)
        normalized.append(trimmed)
    return normalized


def active_photo_people_sql(photo_id_column: str, persons) -> tuple[str, list]:
    """Match every selected name using the same active faces as the gallery."""
    names = _normalize_person_filters(persons)
    if not names:
        return "1 = 1", []
    placeholders = ",".join("?" for _ in names)
    name_key = f"person_name_key(COALESCE(p.name, '{UNKNOWN_PERSON_LABEL}'))"
    return (
        f"""{photo_id_column} IN (
            SELECT f.image_id
            FROM face f
            LEFT JOIN cluster c ON f.cluster_id = c.id
            LEFT JOIN person p ON c.person_id = p.id
            WHERE f.review_status = ? AND {name_key} IN ({placeholders})
            GROUP BY f.image_id
            HAVING COUNT(DISTINCT {name_key}) = ?
        )""",
        [FACE_REVIEW_STATUS_ACTIVE, *(normalize_person_name_key(name) for name in names), len(names)],
    )


def normalize_face_status_filters(face_statuses):
    """Keep only the archived review statuses a caller may filter on.

    Tolerates non-sequence input because the API functions are also called
    directly in tests, where an unfilled query default is not a list.
    """
    if not isinstance(face_statuses, (list, tuple, set, frozenset)):
        return []
    allowed = {FACE_REVIEW_STATUS_UNKNOWN_PERSON, FACE_REVIEW_STATUS_NOT_FACE}
    return sorted({str(status) for status in face_statuses} & allowed)


_photo_search_key = photo_search_key


def _photo_search_path_keys(query: str) -> tuple[str, ...]:
    path_key = _photo_search_key(query.replace("\\", "/"))
    if not is_windows_path(query):
        return (path_key,)
    translated_path = translate_windows_path(query).replace("\\", "/")
    if query.endswith(("/", "\\")) and not translated_path.endswith("/"):
        translated_path += "/"
    return tuple(dict.fromkeys((path_key, _photo_search_key(translated_path))))


def _matching_images_cte(
    folders=None,
    persons=None,
    face_statuses=None,
    *,
    all_photos=False,
    selection=None,
    person_id=None,
    include_locations=False,
    import_job_id=None,
    search="",
    materialize_matches=False,
    media_type=None,
):
    """Select one matching image ID, with preferred location details when requested."""
    folders = folders or []
    persons = _normalize_person_filters(persons)
    face_statuses = normalize_face_status_filters(face_statuses)
    folder_conditions, params = _descendant_filter(folders)
    location_conditions = [f"({' OR '.join(folder_conditions)})"] if folder_conditions else []
    if search:
        # Match the same location that passes the folder filter. This also makes
        # the displayed filename for a deduplicated image the one that matched.
        path_keys = _photo_search_path_keys(search)
        # The stored keys are precomputed by every writer. The COALESCE fallback keeps
        # a row searchable (slowly) if a writer ever left its keys NULL.
        path_matches = " OR ".join(
            "instr(COALESCE(location.search_path_key, photo_search_key(replace(location.path, char(92), '/'))), ?) > 0"
            for _ in path_keys
        )
        location_conditions.append(
            "(instr(COALESCE(location.search_filename_key, photo_search_key(location.filename)), ?) > 0 "
            f"OR {path_matches})"
        )
        params.extend((_photo_search_key(search), *path_keys))
    location_where = f"WHERE {' AND '.join(location_conditions)}" if location_conditions else ""
    selection_sql, selection_params = (
        photo_selection_sql(selection, include_hidden=True) if selection is not None else ("1 = 1", [])
    )
    import_join = ""
    import_params = []
    if import_job_id is not None:
        import_join = "JOIN import_photo ON import_photo.image_id = i.id AND import_photo.job_id = ?"
        import_params = [import_job_id]

    media_clause = ""
    if media_type == "video":
        media_clause = "AND i.media_type = 'video'"
    elif media_type == "photo":
        media_clause = "AND i.media_type != 'video'"

    face_clause = ""
    face_params = []
    if not all_photos and not persons and not face_statuses and person_id is None:
        face_clause = """
        AND EXISTS (
            SELECT 1 FROM face f
            WHERE f.image_id = i.id AND f.review_status = ?
        )
        """
        face_params = [FACE_REVIEW_STATUS_ACTIVE]

    person_clause = ""
    person_params = []
    if persons:
        people_sql, person_params = active_photo_people_sql("i.id", persons)
        person_clause = f"AND {people_sql}"

    status_clause = ""
    status_params = []
    if face_statuses:
        status_placeholders = ",".join("?" for _ in face_statuses)
        status_clause = f"""
        AND i.id IN (
            SELECT f.image_id
            FROM face f
            WHERE f.review_status IN ({status_placeholders})
        )
        """
        status_params = list(face_statuses)

    person_images = ""
    profile_params = []
    profile_location_join = ""
    if person_id is not None:
        person_images = """
        person_images AS (
            SELECT DISTINCT f.image_id
            FROM cluster c
            JOIN face f ON f.cluster_id = c.id AND f.review_status = ?
            WHERE c.person_id = ?
        ),
        """
        profile_params = [FACE_REVIEW_STATUS_ACTIVE, person_id]
        profile_location_join = "JOIN person_images ON person_images.image_id = location.image_id"

    if include_locations:
        # The selected path is unique. Fetch its columns only when building the page.
        location_columns = "location.image_id, MIN(location.path) AS path"
        location_group = "GROUP BY location.image_id"
        location_details = ", location.path AS image_path, location.directory, location.filename, location.created_at"
        location_join = """
        JOIN catalog_image_location location ON location.path = location_matches.path
                                    AND location.image_id = location_matches.image_id
        """
    else:
        location_columns = "DISTINCT location.image_id"
        location_group = location_details = location_join = ""

    matches_name = "matching_images"
    match_storage = ""
    matches_columns = location_details
    details_cte = ""
    if materialize_matches:
        # Share the filtered IDs and preferred paths between COUNT and paging.
        # The count does not need filenames, folders, or timestamps.
        matches_name = "matching_paths"
        match_storage = "MATERIALIZED "
        matches_columns = ", location_matches.path"
        location_join = ""
        details_cte = f"""
        , matching_images AS (
            SELECT matching_paths.image_id{location_details}
            FROM matching_paths
            JOIN catalog_image_location location ON location.path = matching_paths.path
                                        AND location.image_id = matching_paths.image_id
        )
        """
    sql = f"""
    WITH {person_images} location_matches AS (
        SELECT {location_columns}
        FROM catalog_image_location location
        {profile_location_join}
        {location_where}
        {location_group}
    ),
    {matches_name} AS {match_storage}(
        SELECT i.id AS image_id{matches_columns}
        FROM image i
        {import_join}
        JOIN location_matches ON location_matches.image_id = i.id
        {location_join}
        WHERE {selection_sql}
        {media_clause}
        {face_clause}
        {person_clause}
        {status_clause}
    )
    {details_cte}
    """
    return sql, [
        *profile_params,
        *params,
        *import_params,
        *selection_params,
        *face_params,
        *person_params,
        *status_params,
    ]


def _image_order_by(prefix: str, sort_by: str, sort_direction: str):
    """Return the ORDER BY clause for image pagination."""
    direction = "ASC" if sort_direction == "asc" else "DESC"
    if sort_by == "folder":
        return (
            f"{prefix}directory COLLATE NOCASE {direction}, "
            f"{prefix}filename COLLATE NOCASE ASC, "
            f"{prefix}image_path COLLATE NOCASE ASC, {prefix}image_id ASC"
        )
    return (
        f"{prefix}created_at IS NULL ASC, "
        f"{prefix}created_at {direction}, "
        f"{prefix}filename COLLATE NOCASE ASC, "
        f"{prefix}image_path COLLATE NOCASE ASC, {prefix}image_id ASC"
    )


def _list_library_persons():
    """List the names on active faces of listed photos in the whole library.

    Same result as the folder query without a folder filter, but driven from the
    small person table: one indexed EXISTS probe per person (cluster -> face ->
    location) instead of a DISTINCT over every face. ``CROSS JOIN`` and
    ``+f.review_status`` keep SQLite on that index path. Faces without a named
    person are reported once as the unknown-person label.
    """
    with closing(get_conn()) as conn:
        rows = conn.execute(
            """
            SELECT p.name AS person_name
            FROM person p
            WHERE EXISTS (
                SELECT 1
                FROM cluster c
                CROSS JOIN face f ON f.cluster_id = c.id
                WHERE c.person_id = p.id
                  AND +f.review_status = ?
                  AND EXISTS (SELECT 1 FROM catalog_image_location location WHERE location.image_id = f.image_id)
            )
            UNION
            SELECT ? WHERE EXISTS (
                SELECT 1
                FROM face f
                LEFT JOIN cluster c ON c.id = f.cluster_id
                LEFT JOIN person p ON p.id = c.person_id
                WHERE f.review_status = ?
                  AND p.id IS NULL
                  AND EXISTS (SELECT 1 FROM catalog_image_location location WHERE location.image_id = f.image_id)
            )
            ORDER BY person_name COLLATE NOCASE
            """,
            [FACE_REVIEW_STATUS_ACTIVE, UNKNOWN_PERSON_LABEL, FACE_REVIEW_STATUS_ACTIVE],
        ).fetchall()
    return [row["person_name"] for row in rows]


def list_available_image_persons(folders=None, *, import_job_id=None, media_type=None):
    """List person names available within the current folder selection."""
    folders = folders or []
    cache_key = ("available_persons", tuple(folders), media_type)

    def load_people():
        if not folders and import_job_id is None and media_type is None:
            return _list_library_persons()
        cte, params = _matching_images_cte(folders=folders, import_job_id=import_job_id, media_type=media_type)
        conn = get_conn()
        rows = conn.execute(
            f"""
            {cte}
            SELECT DISTINCT COALESCE(p.name, '{UNKNOWN_PERSON_LABEL}') AS person_name
            FROM matching_images
            JOIN face f ON f.image_id = matching_images.image_id
            LEFT JOIN cluster c ON f.cluster_id = c.id
            LEFT JOIN person p ON c.person_id = p.id
            WHERE f.review_status = ?
            ORDER BY person_name COLLATE NOCASE
            """,
            [*params, FACE_REVIEW_STATUS_ACTIVE],
        ).fetchall()
        conn.close()
        return [row["person_name"] for row in rows]

    if import_job_id is not None:
        return load_people()
    generation = library_data_generation()
    if generation is not None:
        cache_key = (*cache_key, generation)
    return app_cache.get_or_set(
        cache_key,
        load_people,
        ttl_seconds=QUERY_CACHE_TTL_SECONDS if generation is None else DEFAULT_PAGE_CACHE_TTL_SECONDS,
        tags={
            QUERY_CACHE_TAG_IMAGES,
            QUERY_CACHE_TAG_PERSONS,
        },
    )


def list_images_page(
    folders=None,
    persons=None,
    sort_by: str = "date",
    sort_direction: str = "desc",
    limit: int = 40,
    offset: int = 0,
    face_statuses=None,
    *,
    all_photos: bool = False,
    selection: GeoPhotoSelection | None = None,
    person_id: int | None = None,
    import_job_id: str | None = None,
    search: str | None = None,
    media_type: str | None = None,
):
    """List one page of images with clustered faces and preferred locations."""
    folders = folders or []
    persons = _normalize_person_filters(persons)
    face_statuses = normalize_face_status_filters(face_statuses)
    search = (search or "").strip()
    # Faces of a filtered-for status are shown too, so the user can see exactly
    # what made the image match.
    visible_statuses = [FACE_REVIEW_STATUS_ACTIVE, *face_statuses]
    sort_by = "folder" if sort_by == "folder" else "date"
    sort_direction = "asc" if sort_direction == "asc" else "desc"
    limit = max(1, min(int(limit), MAX_IMAGE_PAGE_SIZE))
    offset = max(0, int(offset))

    cache_key = (
        "image_page",
        tuple(folders),
        tuple(persons),
        tuple(face_statuses),
        sort_by,
        sort_direction,
        limit,
        offset,
        all_photos,
        person_id,
        search,
        media_type,
    )

    # Unfiltered browsing (no search, selection or import) is cached for longer,
    # keyed on the library's data fingerprint so that every writer is seen, also
    # those that do not clear the query cache.
    generation = None
    if selection is None and import_job_id is None and not search:
        generation = library_data_generation()
    if generation is not None:
        cache_key = (*cache_key, generation)

    def load_page():
        filters = dict(
            folders=folders,
            persons=persons,
            face_statuses=face_statuses,
            all_photos=all_photos,
            selection=selection,
            person_id=person_id,
            import_job_id=import_job_id,
            search=search,
            media_type=media_type,
        )
        materialize_matches = bool(search) and sqlite3.sqlite_version_info >= (3, 35, 0)
        page_cte, page_params = _matching_images_cte(
            **filters,
            include_locations=True,
            materialize_matches=materialize_matches,
        )
        matching_order = _image_order_by("matching_images.", sort_by, sort_direction)
        paged_order = _image_order_by("paged_images.", sort_by, sort_direction)
        visible_placeholders = ",".join("?" for _ in visible_statuses)
        location_count = """
            (SELECT COUNT(*) FROM catalog_image_location all_locations WHERE all_locations.image_id = paged_images.image_id)
        """
        page_name = "paged_images"
        count_row = ""
        image_join = "JOIN"
        if materialize_matches:
            # The last row carries the total even when the requested page is empty.
            # Keep the existing SQLite row shape for real photos.
            page_name = "page_matches"
            count_row = """
                , paged_images AS (
                    SELECT image_id, image_path, directory, filename, created_at, NULL AS total FROM page_matches
                    UNION ALL
                    SELECT NULL, NULL, NULL, NULL, NULL, COUNT(*) FROM matching_paths
                )
            """
            location_count = f"COALESCE(paged_images.total, {location_count})"
            image_join = "LEFT JOIN"
            paged_order = f"paged_images.image_id IS NULL ASC, {paged_order}"
        page_sql = f"""
            {page_cte}, {page_name} AS (
                SELECT *
                FROM matching_images
                ORDER BY {matching_order}
                LIMIT ? OFFSET ?
            )
            {count_row}
            SELECT
                paged_images.image_id,
                paged_images.image_path,
                paged_images.directory,
                paged_images.filename,
                paged_images.created_at,
                i.content_hash,
                i.raw_width, i.raw_height, i.exif_orientation,
                i.media_type, i.duration_ms,
                EXISTS (SELECT 1 FROM pending_face_analysis pa WHERE pa.image_id = i.id) AS face_analysis_pending,
                {location_count} AS location_count,
                f.id AS face_id,
                f.bbox_x,
                f.bbox_y,
                f.bbox_w,
                f.bbox_h,
                f.video_time_ms,
                f.cluster_id,
                p.name AS person_name,
                f.review_status,
                EXISTS (
                    SELECT 1 FROM image_favorite fav WHERE fav.image_id = paged_images.image_id
                ) AS is_favorite
            FROM paged_images
            {image_join} image i ON i.id = paged_images.image_id
            LEFT JOIN face f ON f.image_id = paged_images.image_id
                AND +f.review_status IN ({visible_placeholders})
            LEFT JOIN cluster c ON f.cluster_id = c.id
            LEFT JOIN person p ON c.person_id = p.id
            ORDER BY {paged_order}, f.id
        """
        with closing(get_conn()) as conn:
            if search:
                register_search_key_functions(conn)
            conn.execute("BEGIN")
            if not materialize_matches:
                count_cte, count_params = _matching_images_cte(**filters)
                total = conn.execute(
                    f"{count_cte} SELECT COUNT(*) AS total FROM matching_images",
                    count_params,
                ).fetchone()["total"]
            rows = conn.execute(page_sql, [*page_params, limit, offset, *visible_statuses]).fetchall()
            if materialize_matches:
                total = rows.pop()["location_count"]
        return rows, total

    # Metadata backfill can change a geographic selection between requests.
    if selection is not None or import_job_id is not None:
        return load_page()
    return app_cache.get_or_set(
        cache_key,
        load_page,
        ttl_seconds=QUERY_CACHE_TTL_SECONDS if generation is None else DEFAULT_PAGE_CACHE_TTL_SECONDS,
        tags={
            QUERY_CACHE_TAG_IMAGES,
            QUERY_CACHE_TAG_PERSONS,
        },
    )


def list_images(folders=None):
    """List images with clustered faces and preferred locations.

    Args:
        folders: Optional folder roots used to filter results.

    Returns:
        SQLite rows containing image, face, cluster, and person data.
    """
    folders = folders or []
    conditions, params = _descendant_filter(folders)
    where = ["f.review_status = ?"]
    location_where = f"WHERE {' OR '.join(conditions)}" if conditions else ""

    conn = get_conn()
    rows = conn.execute(
        f"""
        WITH ranked_locations AS (
            SELECT
                location.image_id,
                location.path,
                location.directory,
                location.filename,
                ROW_NUMBER() OVER (
                    PARTITION BY location.image_id ORDER BY location.path
                ) AS location_rank
            FROM catalog_image_location location
            {location_where}
        )
        SELECT
            i.id AS image_id,
            location.path AS image_path,
            location.directory,
            location.filename,
            i.content_hash,
            i.raw_width, i.raw_height, i.exif_orientation,
            i.media_type, i.duration_ms,
            (
                SELECT COUNT(*) FROM catalog_image_location all_locations
                WHERE all_locations.image_id = i.id
            ) AS location_count,
            f.id AS face_id,
            f.bbox_x,
            f.bbox_y,
            f.bbox_w,
            f.bbox_h,
            f.video_time_ms,
            f.cluster_id,
            p.name AS person_name,
            f.review_status
        FROM image i
        JOIN ranked_locations location
            ON location.image_id = i.id AND location.location_rank = 1
        JOIN face f ON f.image_id = i.id
        LEFT JOIN cluster c ON f.cluster_id = c.id
        LEFT JOIN person p ON c.person_id = p.id
        WHERE {" AND ".join(where)}
        ORDER BY location.path, f.id
        """,
        [*params, FACE_REVIEW_STATUS_ACTIVE],
    ).fetchall()
    conn.close()
    return rows


def list_faces_by_folder(folder_path: str):
    """List clustered faces below a folder.

    Args:
        folder_path: Folder root used to filter images.

    Returns:
        Face dictionaries for matching images.
    """
    rows = list_images([folder_path])
    return [
        _face_row_to_dict(
            {
                "id": row["face_id"],
                "image_id": row["image_id"],
                "image_path": row["image_path"],
                "bbox_x": row["bbox_x"],
                "bbox_y": row["bbox_y"],
                "bbox_w": row["bbox_w"],
                "bbox_h": row["bbox_h"],
                "cluster_id": row["cluster_id"],
                "person_name": row["person_name"],
                "review_status": FACE_REVIEW_STATUS_ACTIVE,
            }
        )
        for row in rows
    ]
