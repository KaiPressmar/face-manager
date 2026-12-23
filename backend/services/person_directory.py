"""Person list, profiles, renaming, merging and deletion."""

import hashlib
from contextlib import closing

from ..db.schema import (
    FACE_REVIEW_STATUS_ACTIVE,
    FACE_REVIEW_STATUS_NOT_FACE,
    FACE_REVIEW_STATUS_UNKNOWN_PERSON,
    get_conn,
    normalize_person_name_key,
)
from .assignment_review_metadata import clear_person_rejection, record_assignment_provenance
from .catalog_visibility import visible_photo_sql
from .cache import app_cache
from .face_action_history import face_action_watch_available, record_person_merge, record_person_rename
from .inbox_placement import group_detached_faces
from .person_names import compute_person_labels, search_key, sync_person_name_parts
from .storage import (
    QUERY_CACHE_TAG_CLUSTERS,
    QUERY_CACHE_TAG_IMAGES,
    QUERY_CACHE_TAG_PERSONS,
    QUERY_CACHE_TAG_PERSON_FACES,
    QUERY_CACHE_TTL_SECONDS,
    REVIEW_GROUP_UNASSIGNED,
    REVIEW_GROUP_UNKNOWN_PERSON,
    _delete_empty_clusters,
    _face_row_to_dict,
    _move_faces_to_hidden_review_status,
    _resolve_person_id,
    invalidate_image_query_cache,
    invalidate_query_cache_tags,
    normalize_face_review_group,
)


MAX_PERSON_DIRECTORY_PAGE_SIZE = 100


class StalePersonRenameTargetError(ValueError):
    """The name has a different owner from the one the user confirmed."""

    def __init__(self, message: str, conflict: dict | None = None):
        super().__init__(message)
        self.conflict = conflict


class PersonChangedError(StalePersonRenameTargetError):
    """The person's full name differs from the one the form was based on."""


_UNGUARDED_PERSON_RENAME = object()


PERSON_NAME_PART_FIELDS = ("first_name", "last_name", "nickname")


MISSING_PERSON_NAME_PART_MESSAGE = "Gib mindestens einen Vor-, Nach- oder Spitznamen ein."


def _rename_person_in_transaction(cur, person_id, normalized_name, expected_target_person_id, expected_source_name):
    source = cur.execute("SELECT name FROM person WHERE id = ?", (person_id,)).fetchone()
    if source is None:
        raise LookupError(f"Person {person_id} not found")
    if expected_source_name is not None and source["name"] != expected_source_name:
        raise StalePersonRenameTargetError("Die Person wurde inzwischen umbenannt. Lade das Profil neu.")

    if expected_target_person_id is _UNGUARDED_PERSON_RENAME:
        canonical_person_id = _resolve_person_id(cur, normalized_name)
    else:
        # Resolve the confirmed target while holding the writer transaction.
        targets = cur.execute(
            "SELECT id, name FROM person WHERE id != ? AND person_name_key(name) = ? ORDER BY id",
            (person_id, normalize_person_name_key(normalized_name)),
        ).fetchall()
        target_ids = [row["id"] for row in targets]
        expected_ids = [] if expected_target_person_id is None else [expected_target_person_id]
        if target_ids != expected_ids:
            conflict = {"id": targets[0]["id"], "name": targets[0]["name"]} if targets else None
            raise StalePersonRenameTargetError(
                "Das Namensziel hat sich geändert. Prüfe den Namen und die Personen erneut.",
                conflict,
            )
        canonical_person_id = person_id if expected_target_person_id is None else expected_target_person_id
        if canonical_person_id == person_id:
            cur.execute(
                "UPDATE person SET name = ? WHERE id = ? AND name != ?", (normalized_name, person_id, normalized_name)
            )

    if canonical_person_id != person_id:
        moved_faces = [
            row["id"]
            for row in cur.execute(
                """SELECT f.id FROM face f JOIN cluster c ON c.id = f.cluster_id
               WHERE c.person_id = ? AND f.review_status = ?""",
                (person_id, FACE_REVIEW_STATUS_ACTIVE),
            )
        ]
        cur.execute(
            "UPDATE cluster SET person_id = ? WHERE person_id = ?",
            (canonical_person_id, person_id),
        )
        record_assignment_provenance(cur, moved_faces, "manual")
        clear_person_rejection(cur, moved_faces, canonical_person_id)
        cur.execute("DELETE FROM person WHERE id = ?", (person_id,))
    # A merge target keeps its parts; a renamed person is split again.
    sync_person_name_parts(cur, canonical_person_id, entered=canonical_person_id == person_id)
    return canonical_person_id


def _write_person_name_parts(cur, person_id: int, name_parts: dict) -> None:
    """Store edited parts without touching ``name`` (its triggers stay silent)."""
    if not name_parts:
        cur.execute("UPDATE person SET name_needs_review = 0 WHERE id = ? AND name_needs_review != 0", (person_id,))
        return
    current = cur.execute(
        "SELECT first_name, last_name, nickname FROM person WHERE id = ?",
        (person_id,),
    ).fetchone()
    if current is None:
        raise LookupError(f"Person {person_id} not found")
    values = [name_parts[field] if field in name_parts else current[field] for field in PERSON_NAME_PART_FIELDS]
    if not any(values):
        raise ValueError(MISSING_PERSON_NAME_PART_MESSAGE)
    cur.execute(
        """UPDATE person
           SET first_name = ?, last_name = ?, nickname = ?,
               name_parts_basis = name, name_needs_review = 0
           WHERE id = ?""",
        (*values, person_id),
    )


def _record_person_change(cur, person_id, merge_target_person_id, mutate, record_history):
    """Journal a confirmed rename or merge; an unguarded legacy rename stays unrecorded."""
    if not record_history or merge_target_person_id is _UNGUARDED_PERSON_RENAME or not face_action_watch_available(cur):
        return mutate(), None
    if merge_target_person_id is None:
        return record_person_rename(cur, person_id, mutate)
    return record_person_merge(cur, person_id, merge_target_person_id, mutate)


def rename_person(
    person_id: int,
    name: str,
    *,
    expected_target_person_id=_UNGUARDED_PERSON_RENAME,
    expected_source_name=None,
    record_history: bool = False,
):
    """Rename or explicitly merge a person while keeping assigned clusters attached.

    With ``record_history`` it returns the person id and the journaled action.
    """
    normalized_name = (name or "").strip()
    if not normalized_name:
        raise ValueError("Missing person_name")
    with closing(get_conn()) as conn, conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        canonical_person_id, history_action = _record_person_change(
            cur,
            person_id,
            expected_target_person_id,
            lambda: _rename_person_in_transaction(
                cur,
                person_id,
                normalized_name,
                expected_target_person_id,
                expected_source_name,
            ),
            record_history,
        )
    invalidate_image_query_cache()
    return (canonical_person_id, history_action) if record_history else canonical_person_id


def update_person_names(
    person_id: int,
    *,
    expected_name: str | None,
    name_parts: dict,
    name: str | None = None,
    expected_target_person_id=None,
    expected_source_name=None,
    record_history: bool = False,
) -> tuple:
    """Write edited name parts and, if it changes, the full name in one transaction.

    Returns the resulting person id and whether the full name changed, plus
    the journaled action with ``record_history``. A confirmed merge keeps the
    target's parts.
    """
    normalized_name = (name or "").strip() or None
    with closing(get_conn()) as conn, conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        row = cur.execute("SELECT name FROM person WHERE id = ?", (person_id,)).fetchone()
        if row is None:
            raise LookupError(f"Person {person_id} not found")
        if expected_name is not None and row["name"] != expected_name:
            raise PersonChangedError("Die Person wurde inzwischen geändert. Lade sie erneut.")
        renamed = normalized_name is not None and normalized_name != row["name"]

        def mutate():
            result_person_id = person_id
            if renamed:
                result_person_id = _rename_person_in_transaction(
                    cur,
                    person_id,
                    normalized_name,
                    expected_target_person_id,
                    expected_source_name,
                )
            # A rename without parts keeps the review mark its new split may set.
            if result_person_id == person_id and (name_parts or not renamed):
                _write_person_name_parts(cur, person_id, name_parts)
            return result_person_id

        result_person_id, history_action = _record_person_change(
            cur,
            person_id,
            expected_target_person_id if renamed else None,
            mutate,
            record_history,
        )
    if renamed:
        invalidate_image_query_cache()
    else:
        invalidate_query_cache_tags(QUERY_CACHE_TAG_PERSONS)
    return (result_person_id, renamed, history_action) if record_history else (result_person_id, renamed)


def delete_person(person_id: int, reassignment_group: str):
    """Delete one person and reclassify all assigned faces."""
    normalized_group = normalize_face_review_group(reassignment_group)
    conn = get_conn()
    cur = conn.cursor()
    person_row = cur.execute(
        "SELECT id FROM person WHERE id = ?",
        (person_id,),
    ).fetchone()
    if person_row is None:
        conn.close()
        raise LookupError(f"Person {person_id} not found")

    cluster_ids = [
        row["id"]
        for row in cur.execute(
            "SELECT id FROM cluster WHERE person_id = ?",
            (person_id,),
        ).fetchall()
    ]

    if cluster_ids:
        placeholders = ",".join("?" for _ in cluster_ids)
        if normalized_group == REVIEW_GROUP_UNASSIGNED:
            face_ids = [
                int(row["id"])
                for row in cur.execute(
                    f"""
                    SELECT id
                    FROM face
                    WHERE cluster_id IN ({placeholders})
                    """,
                    (*cluster_ids,),
                ).fetchall()
            ]
            cur.execute(
                f"""
                UPDATE face
                SET cluster_id = NULL, review_status = ?
                WHERE cluster_id IN ({placeholders})
                """,
                (FACE_REVIEW_STATUS_ACTIVE, *cluster_ids),
            )
            # Group the faces only among themselves now; placement into the pool follows after the write (#300).
            group_detached_faces(cur, face_ids, dict.fromkeys(face_ids))
        elif normalized_group == REVIEW_GROUP_UNKNOWN_PERSON:
            face_ids = [
                int(row["id"])
                for row in cur.execute(
                    f"""
                    SELECT id
                    FROM face
                    WHERE cluster_id IN ({placeholders})
                    """,
                    (*cluster_ids,),
                ).fetchall()
            ]
            _move_faces_to_hidden_review_status(
                cur,
                face_ids,
                FACE_REVIEW_STATUS_UNKNOWN_PERSON,
            )
        else:
            face_ids = [
                int(row["id"])
                for row in cur.execute(
                    f"""
                    SELECT id
                    FROM face
                    WHERE cluster_id IN ({placeholders})
                    """,
                    (*cluster_ids,),
                ).fetchall()
            ]
            _move_faces_to_hidden_review_status(
                cur,
                face_ids,
                FACE_REVIEW_STATUS_NOT_FACE,
            )

    # Emptied clusters still reference the person; remove them before the
    # person row so the foreign key holds for every reassignment group.
    _delete_empty_clusters(cur, cluster_ids)
    cur.execute("UPDATE cluster SET person_id = NULL WHERE person_id = ?", (person_id,))
    cur.execute("DELETE FROM person WHERE id = ?", (person_id,))
    conn.commit()
    conn.close()
    invalidate_image_query_cache()


def list_persons():
    """List known people alphabetically.

    Returns:
        Person identifier and name dictionaries.
    """
    return app_cache.get_or_set(
        ("person_list",),
        _load_persons,
        ttl_seconds=QUERY_CACHE_TTL_SECONDS,
        tags={QUERY_CACHE_TAG_PERSONS},
    )


_PERSON_NAME_COLUMNS = "id, name, first_name, last_name, nickname, name_needs_review"


def person_list_revision() -> str:
    """Content revision of what ``GET /api/persons`` derives from.

    Hashes the person rows, so every writer (create, rename, merge, delete, undo,
    shared sync, restore) is covered; assigning faces leaves it unchanged.
    """
    return app_cache.get_or_set(
        ("person_list_revision",),
        _load_person_list_revision,
        ttl_seconds=QUERY_CACHE_TTL_SECONDS,
        tags={QUERY_CACHE_TAG_PERSONS},
    )


def _load_person_list_revision() -> str:
    with closing(get_conn()) as conn:
        rows = conn.execute(f"SELECT {_PERSON_NAME_COLUMNS} FROM person ORDER BY id").fetchall()
    return hashlib.blake2b(repr([tuple(row) for row in rows]).encode(), digest_size=8).hexdigest()


def _person_name_item(row, labels) -> dict:
    item = dict(row)
    item["name_needs_review"] = bool(item.get("name_needs_review"))
    item["label"] = labels.get(item["id"], item["name"])
    return item


def _load_person_name_rows() -> list[dict]:
    with closing(get_conn()) as conn:
        rows = conn.execute(f"SELECT {_PERSON_NAME_COLUMNS} FROM person ORDER BY name COLLATE NOCASE, id").fetchall()
    return [dict(row) for row in rows]


def _load_persons():
    """Load known people with their parts and library-wide unique labels."""
    people = _load_person_name_rows()
    labels = compute_person_labels(people)
    return [_person_name_item(person, labels) for person in people]


def person_labels() -> dict[int, str]:
    """Return the library-wide display label of every person by id."""
    return app_cache.get_or_set(
        ("person_labels",),
        lambda: compute_person_labels(_load_person_name_rows()),
        ttl_seconds=QUERY_CACHE_TTL_SECONDS,
        tags={QUERY_CACHE_TAG_PERSONS},
    )


def preview_person_names(
    person_id: int | None,
    name_parts: dict,
    name: str | None = None,
) -> dict:
    """Show the label and the labels of other people after a hypothetical edit."""
    people = [dict(person) for person in list_persons()]
    current = next((person for person in people if person["id"] == person_id), None)
    if person_id is not None and current is None:
        raise LookupError(f"Person {person_id} not found")
    if current is None:
        person_id = max((person["id"] for person in people), default=0) + 1
        current = {"id": person_id, "name": "", **{field: None for field in PERSON_NAME_PART_FIELDS}}
        people.append(current)
    edited = {**current, **{field: name_parts[field] for field in PERSON_NAME_PART_FIELDS if field in name_parts}}
    normalized_name = (name or "").strip()
    if normalized_name:
        edited["name"] = normalized_name
    elif not edited["name"]:
        edited["name"] = (
            " ".join(edited[field] for field in ("first_name", "last_name") if edited[field])
            or edited["nickname"]
            or ""
        )
    before = {person["id"]: person.get("label", person["name"]) for person in people}
    after = compute_person_labels([edited if person["id"] == person_id else person for person in people])
    edited_key = normalize_person_name_key(edited["name"])
    conflict = next(
        (
            {"id": person["id"], "name": person["name"]}
            for person in people
            if person["id"] != person_id and edited_key and normalize_person_name_key(person["name"]) == edited_key
        ),
        None,
    )
    affected = [
        {
            "id": person["id"],
            "name": person["name"],
            "label_before": before[person["id"]],
            "label_after": after[person["id"]],
        }
        for person in people
        if person["id"] != person_id and before[person["id"]] != after[person["id"]]
    ]
    return {"label": after[person_id], "name_conflict": conflict, "affected": affected}


_PERSON_DIRECTORY_STATS = """
    SELECT p.id, p.name, p.first_name, p.last_name, p.nickname, p.name_needs_review,
           MIN(f.id) AS representative_face_id,
           COUNT(DISTINCT f.image_id) AS photo_count
    FROM directory_people p
    LEFT JOIN cluster c ON c.person_id = p.id
    LEFT JOIN face f ON f.cluster_id = c.id AND f.review_status = ?
        AND EXISTS (SELECT 1 FROM catalog_image_location WHERE image_id = f.image_id)
    GROUP BY p.id, p.name
    ORDER BY person_name_sort_key(p.name), person_name_key(p.name), p.id
"""

# The same page, in the order of the sorted CTE (re-read through the face counts).
_PERSON_DIRECTORY_STATS_BY_FACES = _PERSON_DIRECTORY_STATS.replace(
    "ORDER BY person_name_sort_key(p.name), person_name_key(p.name), p.id",
    "ORDER BY COALESCE((SELECT face_total FROM face_counts WHERE counted_person_id = p.id), 0) DESC, "
    "person_name_sort_key(p.name), person_name_key(p.name), p.id",
)


PERSON_DIRECTORY_SORTS = ("name", "faces")

# People with the most active faces first; the name order breaks ties and orders those without faces.
_PERSON_DIRECTORY_FACE_COUNTS = f"""
    face_counts AS (
        SELECT c.person_id AS counted_person_id, COUNT(*) AS face_total
        FROM face f JOIN cluster c ON c.id = f.cluster_id
        WHERE f.review_status = ? AND c.person_id IS NOT NULL AND {visible_photo_sql("f.image_id")}
        GROUP BY c.person_id
    )
"""


def list_person_directory(
    search: str = "",
    limit: int = 24,
    offset: int = 0,
    *,
    needs_review: bool = False,
    sort: str = "name",
) -> dict:
    """Return one page of profiles, aggregating faces only for the requested people.

    ``sort`` is ``name`` (default) or ``faces`` (most faces first); an unknown value sorts by name.
    """
    by_faces = sort == "faces"
    sort = "faces" if by_faces else "name"
    tokens = tuple(dict.fromkeys(token for token in (search_key(word) for word in (search or "").split()) if token))
    limit = max(1, min(limit, MAX_PERSON_DIRECTORY_PAGE_SIZE))
    offset = max(0, offset)
    conditions = ["instr(person_search_text(first_name, last_name, nickname, name), ?) > 0" for _ in tokens]
    if needs_review:
        conditions.append("name_needs_review != 0")
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    filter_params = list(tokens)

    def load_page():
        labels = person_labels()
        with closing(get_conn()) as conn:
            conn.execute("BEGIN")
            total = conn.execute(f"SELECT COUNT(*) FROM person {where}", filter_params).fetchone()[0]
            if by_faces:
                rows = conn.execute(
                    f"""WITH {_PERSON_DIRECTORY_FACE_COUNTS},
                        directory_people AS (
                            SELECT {_PERSON_NAME_COLUMNS} FROM person
                            LEFT JOIN face_counts ON face_counts.counted_person_id = person.id {where}
                            ORDER BY COALESCE(face_total, 0) DESC, person_name_sort_key(name), person_name_key(name), id
                            LIMIT ? OFFSET ?
                        )
                        {_PERSON_DIRECTORY_STATS_BY_FACES}""",
                    (FACE_REVIEW_STATUS_ACTIVE, *filter_params, limit, offset, FACE_REVIEW_STATUS_ACTIVE),
                ).fetchall()
            else:
                rows = conn.execute(
                    f"""WITH directory_people AS (
                            SELECT {_PERSON_NAME_COLUMNS} FROM person {where}
                            ORDER BY person_name_sort_key(name), person_name_key(name), id
                            LIMIT ? OFFSET ?
                        )
                        {_PERSON_DIRECTORY_STATS}""",
                    (*filter_params, limit, offset, FACE_REVIEW_STATUS_ACTIVE),
                ).fetchall()
        items = [_person_name_item(row, labels) for row in rows]
        return {
            "items": items,
            "total": total,
            "offset": offset,
            "limit": limit,
            "has_more": offset + len(items) < total,
        }

    return app_cache.get_or_set(
        ("person_directory", tokens, needs_review, limit, offset) + (("faces",) if by_faces else ()),
        load_page,
        ttl_seconds=QUERY_CACHE_TTL_SECONDS,
        tags={QUERY_CACHE_TAG_IMAGES, QUERY_CACHE_TAG_PERSONS},
    )


def person_review_counts() -> dict:
    """Count open review work from stored rows only, without building the cluster overview.

    ``open_groups`` are groups with active faces and no person; ``suggestions``
    are published person suggestions for such groups. Both are hints for the
    "Gesichter prüfen" entry, not a replacement for the review lists.
    """
    from .person_suggestions import _PUBLISHED_PERSON_SUGGESTIONS

    def load_counts():
        with closing(get_conn()) as conn:
            conn.execute("BEGIN")
            groups = conn.execute(
                """SELECT COUNT(DISTINCT f.cluster_id) FROM face f JOIN cluster c ON c.id = f.cluster_id
                   WHERE f.review_status = ? AND c.person_id IS NULL""",
                (FACE_REVIEW_STATUS_ACTIVE,),
            ).fetchone()[0]
            suggestions = conn.execute(f"SELECT COUNT(*) FROM ({_PUBLISHED_PERSON_SUGGESTIONS})").fetchone()[0]
        return {"open_groups": int(groups), "suggestions": int(suggestions)}

    return app_cache.get_or_set(
        ("person_review_counts",),
        load_counts,
        ttl_seconds=QUERY_CACHE_TTL_SECONDS,
        tags={QUERY_CACHE_TAG_CLUSTERS, QUERY_CACHE_TAG_IMAGES, QUERY_CACHE_TAG_PERSONS},
    )


def get_person_directory_entry(person_id: int) -> dict | None:
    """Read one profile using the same portrait and photo scope as the directory."""

    def load_entry():
        labels = person_labels()
        with closing(get_conn()) as conn:
            row = conn.execute(
                f"""WITH directory_people AS (
                        SELECT {_PERSON_NAME_COLUMNS} FROM person WHERE id = ?
                    )
                    {_PERSON_DIRECTORY_STATS}""",
                (person_id, FACE_REVIEW_STATUS_ACTIVE),
            ).fetchone()
        return _person_name_item(row, labels) if row is not None else None

    return app_cache.get_or_set(
        ("person_directory_entry", person_id),
        load_entry,
        ttl_seconds=QUERY_CACHE_TTL_SECONDS,
        tags={QUERY_CACHE_TAG_IMAGES, QUERY_CACHE_TAG_PERSONS},
    )


def get_person_faces(person_id: int):
    """List faces assigned to a person through clusters.

    Args:
        person_id: Person identifier.

    Returns:
        Face dictionaries assigned to the person.
    """
    return app_cache.get_or_set(
        ("person_faces", int(person_id)),
        lambda: _load_person_faces(person_id),
        ttl_seconds=QUERY_CACHE_TTL_SECONDS,
        tags={
            QUERY_CACHE_TAG_PERSON_FACES,
            QUERY_CACHE_TAG_PERSONS,
            QUERY_CACHE_TAG_CLUSTERS,
            QUERY_CACHE_TAG_IMAGES,
        },
    )


def _load_person_faces(person_id: int):
    """Load faces assigned to a person through clusters."""
    conn = get_conn()
    rows = conn.execute(
        f"""
        SELECT
            f.id, f.image_id, COALESCE((SELECT path FROM catalog_image_location
                WHERE image_id = i.id ORDER BY path LIMIT 1), i.path) AS image_path,
            f.bbox_x, f.bbox_y, f.bbox_w, f.bbox_h, f.cluster_id,
            p.name AS person_name, f.review_status
        FROM face f
        JOIN image i ON i.id = f.image_id
        JOIN cluster c ON f.cluster_id = c.id
        JOIN person p ON p.id = c.person_id
        WHERE c.person_id = ?
          AND f.review_status = ? AND {visible_photo_sql("f.image_id")}
        """,
        (person_id, FACE_REVIEW_STATUS_ACTIVE),
    ).fetchall()
    conn.close()
    return [_face_row_to_dict(r) for r in rows]
