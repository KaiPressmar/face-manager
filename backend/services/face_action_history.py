"""Transactional local undo and redo for face assignments and person names."""

from __future__ import annotations

import json
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from ..db.schema import FACE_REVIEW_STATUS_ACTIVE, get_conn
from .assignment_review_metadata import assignment_metadata_available

_ACTIONS = (
    "assign_person",
    "mark_unknown_person",
    "mark_not_face",
    "move_to_unnamed",
    "restore_to_review",
    "trust_example",
    "untrust_example",
    "reject_person",
    "accept_person_suggestions",
    "accept_review_suggestions",
    "accept_person_batch",
    "split_weak_pair",
    "confirm_weak_pair",
)
_PERSON_ACTIONS = ("rename_person", "merge_persons")
_HISTORY_LIMIT = 50
_PREVIEW_LIMIT = 10
# Parts of one large accept (each a short transaction) journal as one undo step within these limits.
MAX_GROUPED_FACES = 50_000
GROUP_WINDOW = timedelta(minutes=10)
_MAX_ENTRIES = _HISTORY_LIMIT
_THUMBNAIL_FACES = 6
_SOURCE_NAMES = 5
# Person actions also show the earlier name, which is the label of their before state.
_SUMMARY_FIELDS = """id, action, person_name, face_count, created_at, undone,
    CASE WHEN action IN ('rename_person', 'merge_persons') THEN json_extract(before_state, '$.label') END AS previous_name"""
# List entries also carry a few affected faces and the people they came from, read from the stored
# states inside the same query. Person renames touch no faces; a merge lists the faces it moved.
_ENTRY_FIELDS = f"""{_SUMMARY_FIELDS},
    CASE WHEN action = 'rename_person' THEN '[]' ELSE (
        SELECT json_group_array(face_id) FROM (
            SELECT json_extract(value, '$.id') AS face_id
            FROM json_each(
                CASE WHEN action = 'merge_persons' THEN before_state ELSE after_state END,
                CASE WHEN action = 'merge_persons' THEN '$.faces' ELSE '$' END
            ) ORDER BY face_id LIMIT {_THUMBNAIL_FACES}
        )
    ) END AS face_ids,
    CASE WHEN action = 'rename_person' THEN '[]'
         WHEN action = 'merge_persons' THEN json_array(json_extract(before_state, '$.label'))
         ELSE (
        SELECT json_group_array(name) FROM (
            SELECT DISTINCT json_extract(value, '$.person_name') AS name FROM json_each(before_state)
            WHERE json_extract(value, '$.person_name') IS NOT NULL
              AND json_extract(value, '$.person_name') IS NOT face_action_history.person_name
            ORDER BY name LIMIT {_SOURCE_NAMES}
        )
    ) END AS source_person_names"""
_CONFLICT = "Die betroffenen Gesichter oder ihre Zuordnungen wurden inzwischen geändert."
_GROUP_CONFLICT = (
    "Mindestens ein Gesicht dieses Sammelschritts wurde inzwischen geändert; "
    "deshalb lässt sich der ganze Schritt nicht mehr zurücknehmen."
)
MAX_PART_FACES = 5000  # the most one accept call journals; bigger entries are merged parts
_STALE = "Der Änderungsverlauf wurde inzwischen geändert. Lade ihn erneut."
_ASSIGNMENT_METADATA_DEFAULTS = {"provenance": None, "trusted_person_id": None, "rejected_person_ids": []}
_PERSON_CONFLICT = "Die Person wurde inzwischen geändert oder gelöscht."
_MERGE_CONFLICT = "Die zusammengeführten Personen oder ihre Gesichter wurden inzwischen geändert."


class FaceActionConflict(ValueError):
    """The history head or its current face evidence no longer matches."""


def initialize_face_action_history(cur):
    """Add a local history and watch only faces that have appeared in it."""
    cur.execute("""
        CREATE TABLE IF NOT EXISTS face_action_history (
            position INTEGER PRIMARY KEY AUTOINCREMENT,
            id TEXT NOT NULL UNIQUE,
            action TEXT NOT NULL,
            person_name TEXT,
            face_count INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            undone INTEGER NOT NULL DEFAULT 0,
            before_state TEXT NOT NULL, after_state TEXT NOT NULL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS face_action_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            revision INTEGER NOT NULL DEFAULT 0,
            pause_watch INTEGER NOT NULL DEFAULT 0
        )
    """)
    cur.execute("INSERT OR IGNORE INTO face_action_state(id) VALUES (1)")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS face_action_watch (
            face_id INTEGER PRIMARY KEY, revision INTEGER NOT NULL DEFAULT 0
        )
    """)
    triggers = (
        (
            "face_update",
            """AFTER UPDATE OF image_id, cluster_id, review_status, bbox_x, bbox_y, bbox_w, bbox_h, is_manual ON face
                           WHEN OLD.image_id IS NOT NEW.image_id OR OLD.cluster_id IS NOT NEW.cluster_id
                             OR OLD.review_status IS NOT NEW.review_status OR OLD.is_manual IS NOT NEW.is_manual
                             OR OLD.bbox_x IS NOT NEW.bbox_x OR OLD.bbox_y IS NOT NEW.bbox_y
                             OR OLD.bbox_w IS NOT NEW.bbox_w OR OLD.bbox_h IS NOT NEW.bbox_h""",
            "OLD.id",
        ),
        ("face_delete", "AFTER DELETE ON face", "OLD.id"),
        (
            "cluster_update",
            """AFTER UPDATE OF label, person_id ON cluster
                              WHEN OLD.label IS NOT NEW.label OR OLD.person_id IS NOT NEW.person_id""",
            "SELECT id FROM face WHERE cluster_id = OLD.id",
        ),
        (
            "person_update",
            "AFTER UPDATE OF name ON person WHEN OLD.name IS NOT NEW.name",
            "SELECT f.id FROM face f JOIN cluster c ON c.id = f.cluster_id WHERE c.person_id = OLD.id",
        ),
        (
            "image_update",
            "AFTER UPDATE OF content_hash ON image WHEN OLD.content_hash IS NOT NEW.content_hash",
            "SELECT id FROM face WHERE image_id = OLD.id",
        ),
    )
    for name, event, affected in triggers:
        cur.execute(f"""
            CREATE TRIGGER IF NOT EXISTS face_action_{name} {event}
            BEGIN
                UPDATE face_action_watch SET revision = revision + 1
                WHERE face_id IN ({affected}) AND (SELECT pause_watch FROM face_action_state WHERE id = 1) = 0;
            END
        """)
    if assignment_metadata_available(cur):
        for table, events in (
            ("face_assignment_metadata", ("INSERT", "UPDATE", "DELETE")),
            ("face_person_rejection", ("INSERT", "DELETE")),
        ):
            for event in events:
                change = "OLD" if event == "DELETE" else "NEW"
                cur.execute(f"""
                    CREATE TRIGGER IF NOT EXISTS face_action_{table}_{event.lower()} AFTER {event} ON {table}
                    BEGIN
                        UPDATE face_action_watch SET revision = revision + 1
                        WHERE face_id = {change}.face_id AND (SELECT pause_watch FROM face_action_state WHERE id = 1) = 0;
                    END
                """)


def face_action_watch_available(cur):
    return (
        cur.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'face_action_state'").fetchone()
        is not None
    )


@contextmanager
def pause_face_action_watch(cur, *, enabled=True):
    """Suspend external-change tracking inside a known, atomic transition."""
    if enabled:
        cur.execute("UPDATE face_action_state SET pause_watch = 1 WHERE id = 1")
    try:
        yield
    finally:
        if enabled:
            cur.execute("UPDATE face_action_state SET pause_watch = 0 WHERE id = 1")


def _json(value):
    return json.dumps(value, separators=(",", ":"))


def _selected_states(cur, face_ids):
    metadata = assignment_metadata_available(cur)
    fields = (
        """, m.provenance, m.trusted_person_id, (
        SELECT json_group_array(person_id) FROM (
            SELECT person_id FROM face_person_rejection WHERE face_id = f.id ORDER BY person_id
        )
    ) AS rejected_person_ids"""
        if metadata
        else ""
    )
    join = "LEFT JOIN face_assignment_metadata m ON m.face_id = f.id" if metadata else ""
    rows = [
        dict(row)
        for row in cur.execute(
            f"""
        SELECT f.id, f.image_id, f.is_manual, i.content_hash,
               f.bbox_x, f.bbox_y, f.bbox_w, f.bbox_h,
               f.review_status, f.cluster_id, c.label AS cluster_label, c.person_id, p.name AS person_name,
               COALESCE(w.revision, 0) AS watch_revision{fields}
        FROM face f JOIN image i ON i.id = f.image_id
        LEFT JOIN cluster c ON c.id = f.cluster_id LEFT JOIN person p ON p.id = c.person_id
        LEFT JOIN face_action_watch w ON w.face_id = f.id
        {join}
        WHERE f.id IN (SELECT value FROM json_each(?)) ORDER BY f.id
    """,
            (_json(face_ids),),
        )
    ]
    for row in rows:
        if metadata:
            row["rejected_person_ids"] = json.loads(row["rejected_person_ids"])
    return rows


def _summary(row, *, detailed=False) -> dict:
    summary = {
        "id": row["id"],
        "action": row["action"],
        "face_count": row["face_count"],
        "person_name": row["person_name"],
        "created_at": row["created_at"],
        "undone": bool(row["undone"]),
    }
    if row["action"] in _PERSON_ACTIONS:
        summary["previous_name"] = row["previous_name"]
    if detailed and row["action"] != "rename_person":
        summary["face_ids"] = json.loads(row["face_ids"])
        summary["source_person_names"] = json.loads(row["source_person_names"])
    return summary


def _include_pair_confirmation(cur, rows, case_id):
    confirmed = (
        cur.execute(
            "SELECT 1 FROM face_pair_confirmation WHERE fingerprint = ?",
            (case_id,),
        ).fetchone()
        is not None
    )
    for row in rows:
        row["weak_case_confirmation"] = [case_id, confirmed]


def record_face_action(cur, face_ids, action, mutation, *, case_id=None, continue_entry=None):
    """Run a normal assignment/archive mutation with a journal in its SQLite transaction.

    ``continue_entry`` names the history entry of the previous part of one large action. If it is still
    the newest entry and fits (see ``_continue_history``), this part is appended to it so that the parts
    are one undo step; otherwise a new entry is written. The returned entry then carries ``continued``.
    """
    if not cur.connection.in_transaction or action not in _ACTIONS:
        raise RuntimeError("A face action must have a write transaction and a reversible operation")
    before = _selected_states(cur, face_ids)
    if len(before) != len(face_ids):
        raise LookupError("Mindestens ein ausgewähltes Gesicht wurde nicht gefunden.")
    if case_id is not None:
        _include_pair_confirmation(cur, before, case_id)
    newest_person = _newest_person_id(cur)
    with pause_face_action_watch(cur):
        result = mutation()
    after = _selected_states(cur, face_ids)
    if case_id is not None:
        _include_pair_confirmation(cur, after, case_id)
    changed = [(previous, current) for previous, current in zip(before, after) if previous != current]
    if not changed:
        return result, None
    previous, current = map(list, zip(*changed))
    person_names = {row["person_name"] for row in current}
    cur.executemany("INSERT OR IGNORE INTO face_action_watch(face_id) VALUES (?)", ((row["id"],) for row in previous))
    person_name = (
        next(iter(person_names))
        if len(person_names) == 1 and action in ("assign_person", "accept_person_suggestions", "accept_person_batch")
        else None
    )
    entry = (
        None
        if continue_entry is None
        else _continue_history(
            cur,
            continue_entry,
            action,
            person_name,
            previous,
            current,
        )
    )
    if entry is None:
        entry = _append_history(cur, action, person_name, len(changed), previous, current)
    if continue_entry is not None:
        entry["continued"] = entry.pop("_continued", False)
    _remember_created_people(cur, entry["id"], newest_person)
    return result, entry


def _continue_history(cur, entry_id, action, person_name, before, after):
    """Append one part to the newest entry of the same action; None if it may not grow."""
    head = cur.execute(
        "SELECT id, action, person_name, face_count, created_at, undone FROM face_action_history"
        " ORDER BY position DESC LIMIT 1"
    ).fetchone()
    if (
        head is None
        or head["id"] != entry_id
        or head["undone"]
        or head["action"] != action
        or head["person_name"] != person_name
        or head["face_count"] + len(after) > MAX_GROUPED_FACES
    ):
        return None
    try:
        age = datetime.now(timezone.utc) - datetime.fromisoformat(head["created_at"])
    except ValueError:
        return None
    if age > GROUP_WINDOW:
        return None
    # Parts are disjoint (accepted faces are no longer proposable); never journal a face twice.
    if (
        cur.execute(
            """
        SELECT 1 FROM json_each((SELECT after_state FROM face_action_history WHERE id = ?))
        WHERE json_extract(value, '$.id') IN (SELECT value FROM json_each(?)) LIMIT 1
    """,
            (entry_id, _json([row["id"] for row in after])),
        ).fetchone()
        is not None
    ):
        return None
    # Splice the new array in as text: appending does not re-parse the growing JSON blob.
    cur.execute(
        """
        UPDATE face_action_history SET face_count = face_count + :added,
            before_state = substr(before_state, 1, length(before_state) - 1) || ',' || substr(:before, 2),
            after_state = substr(after_state, 1, length(after_state) - 1) || ',' || substr(:after, 2)
        WHERE id = :id
    """,
        {"added": len(after), "before": _json(before), "after": _json(after), "id": entry_id},
    )
    cur.execute("UPDATE face_action_state SET revision = revision + 1 WHERE id = 1")
    return {
        "id": entry_id,
        "action": action,
        "face_count": head["face_count"] + len(after),
        "person_name": person_name,
        "created_at": head["created_at"],
        "undone": False,
        "_continued": True,
    }


def _append_history(cur, action, person_name, face_count, before, after, *, previous_name=None):
    """Journal one action as the new head; it discards the redo branch."""
    cur.execute("DELETE FROM face_action_history WHERE undone = 1")
    entry = {
        "id": uuid4().hex,
        "action": action,
        "face_count": face_count,
        "person_name": person_name,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "undone": False,
    }
    cur.execute(
        """
        INSERT INTO face_action_history (id, action, person_name, face_count, created_at, before_state, after_state)
        VALUES (:id, :action, :person_name, :face_count, :created_at, :before_state, :after_state)
    """,
        {**entry, "before_state": _json(before), "after_state": _json(after)},
    )
    cur.execute("UPDATE face_action_state SET revision = revision + 1 WHERE id = 1")
    cur.execute(
        """
        DELETE FROM face_action_history WHERE position < (
            SELECT position FROM face_action_history ORDER BY position DESC LIMIT 1 OFFSET ?
        )
    """,
        (_HISTORY_LIMIT - 1,),
    )
    if action in _PERSON_ACTIONS:
        entry["previous_name"] = previous_name
    return entry


def _require_person_history_transaction(cur):
    if not cur.connection.in_transaction:
        raise RuntimeError("A person action must have a write transaction")


def _table_exists(cur, name):
    return cur.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def _person_row(cur, person_id):
    row = cur.execute("SELECT * FROM person WHERE id = ?", (person_id,)).fetchone()
    return None if row is None else dict(row)


def _person_face_ids(cur, person_id):
    """Every face whose stored state refers to the person, directly or through its group."""
    sql = "SELECT f.id FROM face f JOIN cluster c ON c.id = f.cluster_id WHERE c.person_id = :person"
    if assignment_metadata_available(cur):
        sql += """
            UNION SELECT face_id FROM face_person_rejection WHERE person_id = :person
            UNION SELECT face_id FROM face_assignment_metadata WHERE trusted_person_id = :person"""
    return sorted(row[0] for row in cur.execute(sql, {"person": person_id}))


def _person_links(cur, person_id):
    if not _table_exists(cur, "shared_sync_person_link"):
        return []
    return [
        list(row)
        for row in cur.execute(
            """
        SELECT scope, shared_person_key FROM shared_sync_person_link
        WHERE person_id = ? ORDER BY scope, shared_person_key
    """,
            (person_id,),
        )
    ]


def _dismissed_suggestions(cur, person_id):
    if not _table_exists(cur, "cluster_person_suggestion"):
        return []
    return [
        dict(row)
        for row in cur.execute(
            """
        SELECT * FROM cluster_person_suggestion WHERE person_id = ? AND status = 'dismissed' ORDER BY cluster_id
    """,
            (person_id,),
        )
    ]


def record_person_rename(cur, person_id, mutation):
    """Journal an in-place change of a person's full name or name parts."""
    _require_person_history_transaction(cur)
    before = _person_row(cur, person_id)
    if before is None:
        return mutation(), None
    # The watch stays paused: a rename changes no assignment, and a replayed rename must not block
    # older actions whose face state is identical again. A changed name still shows up in the stored
    # person name of the face states, so older face actions conflict for as long as it differs.
    with pause_face_action_watch(cur):
        result = mutation()
    after = _person_row(cur, person_id)
    if after is None or after == before:
        return result, None
    entry = _append_history(
        cur,
        "rename_person",
        after["name"],
        0,
        {"label": before["name"], "person": before},
        {"label": after["name"], "person": after},
        previous_name=before["name"],
    )
    return result, entry


def record_person_merge(cur, source_id, target_id, mutation):
    """Journal a merge with every reference to the source that the merge rewrites or drops."""
    _require_person_history_transaction(cur)
    source, target = _person_row(cur, source_id), _person_row(cur, target_id)
    if source is None or target is None or source_id == target_id:
        return mutation(), None
    face_ids = _person_face_ids(cur, source_id)
    before = {
        "label": source["name"],
        "source": source,
        "target": target,
        "faces": _selected_states(cur, face_ids),
        "clusters": [
            list(row)
            for row in cur.execute(
                "SELECT id, label FROM cluster WHERE person_id = ? ORDER BY id",
                (source_id,),
            )
        ],
        "links": _person_links(cur, source_id),
        "dismissed": _dismissed_suggestions(cur, source_id),
    }
    with pause_face_action_watch(cur):
        result = mutation()
    if _person_row(cur, source_id) is not None:
        return result, None
    cur.executemany("INSERT OR IGNORE INTO face_action_watch(face_id) VALUES (?)", ((face_id,) for face_id in face_ids))
    after_target = _person_row(cur, target_id)
    after = {
        "label": after_target["name"],
        "source": None,
        "target": after_target,
        "faces": _selected_states(cur, face_ids),
    }
    moved = sum(1 for row in before["faces"] if row["person_id"] == source_id and row["review_status"] == "active")
    entry = _append_history(
        cur, "merge_persons", after_target["name"], moved, before, after, previous_name=source["name"]
    )
    return result, entry


def _newest_person_id(cur):
    """The highest person ID ever issued; people created later have a larger one (AUTOINCREMENT)."""
    sequence = (
        cur.execute("SELECT seq FROM sqlite_sequence WHERE name = 'person'").fetchone()
        if _table_exists(cur, "sqlite_sequence")
        else None
    )
    newest = cur.execute("SELECT MAX(id) FROM person").fetchone()[0]
    return max(sequence[0] if sequence else 0, newest or 0)


def _remember_created_people(cur, action_id, newest_before):
    """Note the people an action created so that undo can remove them again."""
    if not _table_exists(cur, "face_action_created_person"):
        return
    cur.execute(
        """
        INSERT OR IGNORE INTO face_action_created_person(action_id, person_id, person_name)
        SELECT ?, id, name FROM person WHERE id > ?
    """,
        (action_id, newest_before),
    )


def _created_people(cur, action_id):
    if not _table_exists(cur, "face_action_created_person"):
        return []
    return [
        (row[0], row[1])
        for row in cur.execute(
            "SELECT person_id, person_name FROM face_action_created_person WHERE action_id = ? ORDER BY person_id",
            (action_id,),
        )
    ]


# Everything that still points at a person and is not derived data. A pending suggestion is
# recomputed and cascades away with the person; a dismissed one is a decision and keeps it.
_PERSON_REFERENCES = (
    ("person_batch_dismissal", "SELECT 1 FROM person_batch_dismissal WHERE person_id = :person"),
    ("face_person_rejection", "SELECT 1 FROM face_person_rejection WHERE person_id = :person"),
    ("face_assignment_metadata", "SELECT 1 FROM face_assignment_metadata WHERE trusted_person_id = :person"),
    (
        "cluster_person_suggestion",
        "SELECT 1 FROM cluster_person_suggestion WHERE person_id = :person AND status = 'dismissed'",
    ),
    ("shared_sync_person_link", "SELECT 1 FROM shared_sync_person_link WHERE person_id = :person"),
)


def _person_is_unused(cur, person):
    if (
        cur.execute(
            """
        SELECT 1 FROM face f JOIN cluster c ON c.id = f.cluster_id WHERE c.person_id = ? LIMIT 1
    """,
            (person,),
        ).fetchone()
        is not None
    ):
        return False
    return not any(
        _table_exists(cur, table) and cur.execute(f"{sql} LIMIT 1", {"person": person}).fetchone() is not None
        for table, sql in _PERSON_REFERENCES
    )


def _remove_created_people(cur, action_id):
    """Delete the people the action created if nothing but the undone assignment used them."""
    removed = {}
    for person_id, name in _created_people(cur, action_id):
        person = _person_row(cur, person_id)
        if person is None or person["name"] != name or not _person_is_unused(cur, person_id):
            continue
        # Groups without faces would block the delete (cluster.person_id has no ON DELETE action).
        cur.execute("DELETE FROM cluster WHERE person_id = ?", (person_id,))
        if _table_exists(cur, "recluster_dirty_person"):
            cur.execute("DELETE FROM recluster_dirty_person WHERE person_id = ?", (person_id,))
        cur.execute("DELETE FROM person WHERE id = ?", (person_id,))
        removed[person_id] = name
    return removed


def _restore_created_people(cur, action_id):
    """Recreate people that an undo removed, with their original ID and name."""
    from .person_names import sync_person_name_parts

    for person_id, name in _created_people(cur, action_id):
        if _person_row(cur, person_id) is not None:
            continue
        _require_free_person_name(cur, name, person_id)
        cur.execute("INSERT INTO person(id, name) VALUES (?, ?)", (person_id, name))
        # Recorded people were created from a typed name, so they get the flag they had back.
        sync_person_name_parts(cur, person_id, entered=True)


def _history_head(cur, undone, *, with_states=False):
    order = "ASC" if undone else "DESC"
    fields = f"{_SUMMARY_FIELDS}, before_state, after_state" if with_states else _SUMMARY_FIELDS
    return cur.execute(
        f"SELECT {fields} FROM face_action_history WHERE undone = ? ORDER BY position {order} LIMIT 1",
        (undone,),
    ).fetchone()


def _history(cur, library_id, *, blocked_reason=None, limit=_PREVIEW_LIMIT):
    revision = cur.execute("SELECT revision FROM face_action_state WHERE id = 1").fetchone()[0]
    if blocked_reason:
        return {
            "library_id": library_id,
            "revision": revision,
            "undo": None,
            "redo": None,
            "entries": [],
            "blocked_reason": blocked_reason,
        }
    undo, redo = (_history_head(cur, undone) for undone in (False, True))
    entries = cur.execute(
        f"SELECT {_ENTRY_FIELDS} FROM face_action_history ORDER BY position DESC LIMIT ?",
        (max(1, min(limit, _MAX_ENTRIES)),),
    ).fetchall()
    return {
        "library_id": library_id,
        "revision": revision,
        "undo": _summary(undo) if undo else None,
        "redo": _summary(redo) if redo else None,
        "entries": [_summary(row, detailed=True) for row in entries],
    }


def face_action_history(library_id, *, blocked_reason=None, limit=_PREVIEW_LIMIT):
    with closing(get_conn()) as conn, conn:
        conn.execute("BEGIN")
        return _history(conn.cursor(), library_id, blocked_reason=blocked_reason, limit=limit)


def _same_assignment(actual, expected):
    # Trusted reclustering may regenerate active groups without changing the
    # person or archive decision. The watch revision catches manual regrouping.
    actual = {**_ASSIGNMENT_METADATA_DEFAULTS, **actual}
    expected = {**_ASSIGNMENT_METADATA_DEFAULTS, **expected}
    ignored = (
        {"cluster_id", "cluster_label"} if actual["review_status"] == expected["review_status"] == "active" else set()
    )
    return all(actual.get(key) == expected.get(key) for key in actual.keys() | expected.keys() if key not in ignored)


def _cluster_identity(state):
    return state["cluster_label"], state["person_id"]


def _check_weak_pair_replay(cur, actual, expected, desired, redo):
    """Confirm the exact two-face partition even if a rebuild changed its IDs."""
    ids = [row["id"] for row in actual]
    if len(ids) != 2 or any(row["cluster_id"] is None or row["person_id"] is not None for row in actual):
        raise FaceActionConflict(_CONFLICT)
    if (actual[0]["cluster_id"] == actual[1]["cluster_id"]) != (expected[0]["cluster_id"] == expected[1]["cluster_id"]):
        raise FaceActionConflict(_CONFLICT)
    clusters = sorted({row["cluster_id"] for row in [*actual, *desired]})
    outsiders = cur.execute(
        """
        SELECT 1 FROM face WHERE cluster_id IN (SELECT value FROM json_each(?))
          AND id NOT IN (SELECT value FROM json_each(?)) LIMIT 1
    """,
        (_json(clusters), _json(ids)),
    ).fetchone()
    previously_separated = cur.execute(
        """
        SELECT 1 FROM face_pair_separation WHERE first_face_id = ? AND second_face_id = ?
    """,
        ids,
    ).fetchone()
    if (
        outsiders
        or bool(previously_separated) != (not redo)
        or any(row["cluster_label"] != snapshot["cluster_label"] for row, snapshot in zip(actual, expected))
    ):
        raise FaceActionConflict("Die frühere Gesichtsgruppe wurde inzwischen geändert.")
    return ids


def _restore_states(cur, actual, desired):
    active_clusters = {row["cluster_id"]: _cluster_identity(row) for row in actual if row["cluster_id"] is not None}
    target_clusters = {row["cluster_id"]: row for row in desired if row["cluster_id"] is not None}
    affected_ids = _json([row["id"] for row in actual])
    recreated_clusters: set[int] = set()
    for cluster_id, target in target_clusters.items():
        identity = _cluster_identity(target)
        if target["person_id"] is not None:
            person = cur.execute("SELECT name FROM person WHERE id = ?", (target["person_id"],)).fetchone()
            if person is None or person[0] != target["person_name"]:
                raise FaceActionConflict("Die frühere Person wurde inzwischen geändert oder gelöscht.")
        cluster = cur.execute("SELECT label, person_id FROM cluster WHERE id = ?", (cluster_id,)).fetchone()
        if cluster is None:
            cur.execute("INSERT INTO cluster(id, label, person_id) VALUES (?, ?, ?)", (cluster_id, *identity))
            recreated_clusters.add(cluster_id)
            continue
        if tuple(cluster) != identity:
            outsiders = cur.execute(
                """
                SELECT 1 FROM face WHERE cluster_id = ?
                AND id NOT IN (SELECT value FROM json_each(?)) LIMIT 1
            """,
                (cluster_id, affected_ids),
            ).fetchone()
            if outsiders or active_clusters.get(cluster_id) != tuple(cluster):
                raise FaceActionConflict("Eine frühere Gesichtsgruppe wurde inzwischen geändert.")
            cur.execute("UPDATE cluster SET label = ?, person_id = ? WHERE id = ?", (*identity, cluster_id))
    cur.executemany(
        "UPDATE face SET cluster_id = ?, review_status = ? WHERE id = ?",
        ((row["cluster_id"], row["review_status"], row["id"]) for row in desired),
    )
    if assignment_metadata_available(cur):
        trusted_or_rejected = {
            person_id
            for row in desired
            for person_id in [row.get("trusted_person_id"), *row.get("rejected_person_ids", [])]
            if person_id is not None
        }
        if trusted_or_rejected:
            people = cur.execute(
                "SELECT COUNT(*) FROM person WHERE id IN (SELECT value FROM json_each(?))",
                (_json(sorted(trusted_or_rejected)),),
            ).fetchone()[0]
            if people != len(trusted_or_rejected):
                raise FaceActionConflict("Eine Person aus der früheren Zuordnungsprüfung wurde inzwischen gelöscht.")
        cur.execute(
            "DELETE FROM face_assignment_metadata WHERE face_id IN (SELECT value FROM json_each(?))", (affected_ids,)
        )
        cur.execute(
            "DELETE FROM face_person_rejection WHERE face_id IN (SELECT value FROM json_each(?))", (affected_ids,)
        )
        cur.executemany(
            "INSERT INTO face_assignment_metadata(face_id, provenance, trusted_person_id) VALUES (?, ?, ?)",
            (
                (row["id"], row.get("provenance"), row.get("trusted_person_id"))
                for row in desired
                if row.get("provenance") is not None or row.get("trusted_person_id") is not None
            ),
        )
        cur.executemany(
            "INSERT INTO face_person_rejection(face_id, person_id) VALUES (?, ?)",
            ((row["id"], person_id) for row in desired for person_id in row.get("rejected_person_ids", [])),
        )
    cur.executemany(
        """
        DELETE FROM cluster WHERE id = ? AND NOT EXISTS (SELECT 1 FROM face WHERE cluster_id = cluster.id)
    """,
        ((cluster_id,) for cluster_id in active_clusters.keys() - target_clusters.keys()),
    )
    _queue_recreated_single_faces(cur, recreated_clusters, desired)


def _queue_recreated_single_faces(cur, recreated_clusters, desired) -> None:
    """A replay that brings back a one-face unnamed group lets the placement pass sort it in again."""
    members: dict[int, list] = {}
    for row in desired:
        if row["cluster_id"] in recreated_clusters:
            members.setdefault(row["cluster_id"], []).append(row)
    single = [
        rows[0]["id"]
        for rows in members.values()
        if len(rows) == 1
        and rows[0]["person_id"] is None
        and rows[0].get("cluster_label") is None
        and rows[0]["review_status"] == FACE_REVIEW_STATUS_ACTIVE
    ]
    if single:
        from .inbox_placement import queue_inbox_placement

        queue_inbox_placement(cur, {face_id: None for face_id in single})


def _replay_pair_confirmation(cur, case_id, face_ids, redo):
    if redo:
        from .assignment_review import require_weak_pair

        try:
            require_weak_pair(cur, case_id, face_ids)
        except ValueError as exc:
            raise FaceActionConflict(_CONFLICT) from exc
        cur.execute("INSERT INTO face_pair_confirmation VALUES (?, ?, ?)", (case_id, *face_ids))
    else:
        cur.execute("DELETE FROM face_pair_confirmation WHERE fingerprint = ?", (case_id,))


def _check_faces(cur, expected, message=_CONFLICT):
    actual = _selected_states(cur, [row["id"] for row in expected])
    if len(actual) != len(expected) or any(
        not _same_assignment(row, snapshot) for row, snapshot in zip(actual, expected)
    ):
        raise FaceActionConflict(message)
    return actual


def _require_free_person_name(cur, name, person_id):
    owner = cur.execute(
        """
        SELECT 1 FROM person
        WHERE id != ? AND (person_name_key(name) = person_name_key(?) OR TRIM(name) = TRIM(?) COLLATE NOCASE)
        LIMIT 1
    """,
        (person_id, name, name),
    ).fetchone()
    if owner is not None:
        raise FaceActionConflict(
            f"Der Name „{name}“ gehört inzwischen einer anderen Person. Benenne diese Person zuerst um."
        )


def _write_person(cur, person, *, insert=False):
    columns = [row[1] for row in cur.execute("PRAGMA table_info(person)")]
    if set(person) != set(columns):
        raise FaceActionConflict(_PERSON_CONFLICT)
    if insert:
        names = ", ".join(f'"{column}"' for column in columns)
        cur.execute(
            f"INSERT INTO person({names}) VALUES ({', '.join('?' for _ in columns)})",
            [person[column] for column in columns],
        )
        return
    fields = [column for column in columns if column != "id"]
    assignments = ", ".join('"' + column + '" = ?' for column in fields)
    cur.execute(f"UPDATE person SET {assignments} WHERE id = ?", [*(person[column] for column in fields), person["id"]])


def _replay_rename(cur, before, after, redo):
    expected, desired = (before, after) if redo else (after, before)
    if _person_row(cur, expected["person"]["id"]) != expected["person"]:
        raise FaceActionConflict(_PERSON_CONFLICT)
    _require_free_person_name(cur, desired["person"]["name"], desired["person"]["id"])
    _write_person(cur, desired["person"])


def _undo_merge(cur, before, after):
    source, target = before["source"], after["target"]
    if _person_row(cur, source["id"]) is not None or _person_row(cur, target["id"]) != target:
        raise FaceActionConflict(_MERGE_CONFLICT)
    _require_free_person_name(cur, source["name"], source["id"])
    actual = _check_faces(cur, after["faces"], _MERGE_CONFLICT)
    _write_person(cur, source, insert=True)
    _restore_states(cur, actual, before["faces"])
    # Groups without faces are not covered by the face states.
    occupied = {row["cluster_id"] for row in before["faces"]}
    cur.executemany(
        """
        UPDATE cluster SET person_id = ? WHERE id = ? AND person_id = ?
          AND NOT EXISTS (SELECT 1 FROM face WHERE cluster_id = cluster.id)
    """,
        (
            (source["id"], cluster_id, target["id"])
            for cluster_id, _ in before["clusters"]
            if cluster_id not in occupied
        ),
    )
    for scope, key in before["links"]:
        link = cur.execute(
            """
            SELECT person_id FROM shared_sync_person_link WHERE scope = ? AND shared_person_key = ?
        """,
            (scope, key),
        ).fetchone()
        if link is None:
            continue  # The shared library was removed together with its links.
        if link[0] is not None:
            raise FaceActionConflict(_MERGE_CONFLICT)
        cur.execute(
            "UPDATE shared_sync_person_link SET person_id = ? WHERE scope = ? AND shared_person_key = ?",
            (source["id"], scope, key),
        )
    if before["dismissed"]:
        columns = {row[1] for row in cur.execute("PRAGMA table_info(cluster_person_suggestion)")}
        for row in before["dismissed"]:
            current = cur.execute(
                "SELECT status FROM cluster_person_suggestion WHERE cluster_id = ?",
                (row["cluster_id"],),
            ).fetchone()
            exists = cur.execute("SELECT 1 FROM cluster WHERE id = ?", (row["cluster_id"],)).fetchone()
            if exists is None or (current is not None and current[0] == "dismissed"):
                continue
            fields = [field for field in row if field in columns]
            cur.execute(
                f"INSERT OR REPLACE INTO cluster_person_suggestion({', '.join(fields)}) "
                f"VALUES ({', '.join('?' for _ in fields)})",
                [row[field] for field in fields],
            )
    return {source["id"], target["id"]}


def _redo_merge(cur, before, after):
    from .person_directory import _rename_person_in_transaction

    source, target = before["source"], before["target"]
    if _person_row(cur, source["id"]) != source or _person_row(cur, target["id"]) != target:
        raise FaceActionConflict(_MERGE_CONFLICT)
    face_ids = [row["id"] for row in before["faces"]]
    # The merge must not drop a reference that was added after the undo.
    if (
        set(_person_face_ids(cur, source["id"])) - set(face_ids)
        or {tuple(link) for link in _person_links(cur, source["id"])} - {tuple(link) for link in before["links"]}
        or {row["cluster_id"] for row in _dismissed_suggestions(cur, source["id"])}
        - {row["cluster_id"] for row in before["dismissed"]}
    ):
        raise FaceActionConflict(_MERGE_CONFLICT)
    _check_faces(cur, before["faces"], _MERGE_CONFLICT)
    try:
        _rename_person_in_transaction(cur, source["id"], target["name"], target["id"], source["name"])
    except (LookupError, ValueError) as exc:
        raise FaceActionConflict(_MERGE_CONFLICT) from exc
    if _person_row(cur, target["id"]) != after["target"]:
        raise FaceActionConflict(_MERGE_CONFLICT)
    _check_faces(cur, after["faces"], _MERGE_CONFLICT)
    return {source["id"], target["id"]}


def replay_face_action(action_id, revision, library_id, *, redo=False):
    """Apply one matching head once, returning the new history snapshot."""
    from .library_epoch import library_epoch_guard
    from .storage import invalidate_image_query_cache, mark_persons_dirty_for_recluster

    # Undo and redo are interactive: report a busy publisher instead of queueing behind it.
    with library_epoch_guard(interactive=True) as current_library, closing(get_conn()) as conn, conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        if library_id != current_library:
            raise FaceActionConflict("Die Bibliothek wurde gewechselt. Lade den Änderungsverlauf neu.")
        entry = _history_head(cur, redo, with_states=True)
        previous_revision = cur.execute("SELECT revision FROM face_action_state WHERE id = 1").fetchone()[0]
        if entry is None or entry["id"] != action_id or previous_revision != revision:
            raise FaceActionConflict(_STALE)
        before, after = (json.loads(entry[key]) for key in ("before_state", "after_state"))
        removed_people = {}
        if entry["action"] == "rename_person":
            with pause_face_action_watch(cur):
                _replay_rename(cur, before, after, redo)
        elif entry["action"] == "merge_persons":
            with pause_face_action_watch(cur):
                people = (_redo_merge if redo else _undo_merge)(cur, before, after)
            mark_persons_dirty_for_recluster(cur, people)
        else:
            expected, desired = (before, after) if redo else (after, before)
            # A merged entry lists its parts one after another; compare in the order the states are read.
            expected = sorted(expected, key=lambda row: row["id"])
            actual = _selected_states(cur, [row["id"] for row in expected])
            confirmation = expected[0]["weak_case_confirmation"][0] if entry["action"] == "confirm_weak_pair" else None
            if confirmation is not None:
                _include_pair_confirmation(cur, actual, confirmation)
            if len(actual) != len(expected) or any(
                not _same_assignment(row, snapshot) for row, snapshot in zip(actual, expected)
            ):
                raise FaceActionConflict(_GROUP_CONFLICT if entry["face_count"] > MAX_PART_FACES else _CONFLICT)
            split_pair_ids = (
                _check_weak_pair_replay(cur, actual, expected, desired, redo)
                if entry["action"] == "split_weak_pair"
                else None
            )
            with pause_face_action_watch(cur):
                if confirmation is None:
                    if redo:
                        _restore_created_people(cur, action_id)
                    _restore_states(cur, actual, desired)
                    if not redo:
                        removed_people = _remove_created_people(cur, action_id)
                else:
                    _replay_pair_confirmation(cur, confirmation, [row["id"] for row in actual], redo)
                if split_pair_ids is not None:
                    sql = (
                        "INSERT INTO face_pair_separation VALUES (?, ?)"
                        if redo
                        else """
                        DELETE FROM face_pair_separation WHERE first_face_id = ? AND second_face_id = ?
                    """
                    )
                    cur.execute(sql, split_pair_ids)
            # Restored states keep their groups; only faces left without one need the unnamed pool rebuilt.
            mark_persons_dirty_for_recluster(
                cur,
                {row["person_id"] for row in [*actual, *desired]} - removed_people.keys(),
                include_unassigned=any(
                    row["cluster_id"] is None and row["review_status"] == FACE_REVIEW_STATUS_ACTIVE for row in desired
                ),
            )
        cur.execute("UPDATE face_action_history SET undone = ? WHERE id = ?", (not redo, action_id))
        cur.execute("UPDATE face_action_state SET revision = revision + 1 WHERE id = 1")
        action = {**_summary(entry), "undone": not redo}
        history = _history(cur, library_id)
    invalidate_image_query_cache()
    result = {"status": "ok", "action": action, "history": history}
    if removed_people:
        result["removed_people"] = sorted(removed_people.values())
    return result
