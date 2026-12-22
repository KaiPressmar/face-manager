"""Durable, local background audit of existing face assignments."""

import json
import logging
import threading
from collections import Counter
from contextlib import closing, contextmanager, nullcontext
from time import monotonic, time

from ..db import schema
from ..db.schema import get_conn, normalize_person_name_key, person_name_sort_key
from .background_pass import YieldingPass


logger = logging.getLogger("face_manager.assignment_review")
_REVISION = 4  # Bump when evidence selection or interpretation changes.
_WINDOW_SIZE = 256


def _worker_tables(profile_comparisons):
    prefix = "assignment_profile_comparison" if profile_comparisons else "assignment_review"
    return f"{prefix}_scan", f"{prefix}_cached_hint"


def initialize_assignment_review_worker(cur):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS assignment_review_page_state (
            id INTEGER PRIMARY KEY CHECK(id = 1), generation INTEGER NOT NULL
        )
    """)
    cur.execute("INSERT OR IGNORE INTO assignment_review_page_state VALUES (1, 1)")
    for table, events in (
        ("person_suggestion_state", ("UPDATE OF generation",)),
        ("assignment_review_dismissal", ("INSERT", "DELETE")),
        ("face_pair_confirmation", ("INSERT", "DELETE")),
    ):
        for event in events:
            cur.execute(f"""
                CREATE TRIGGER IF NOT EXISTS assignment_review_page_{table}_{event.split()[0].lower()}
                AFTER {event} ON {table}
                BEGIN UPDATE assignment_review_page_state SET generation = generation + 1 WHERE id = 1; END
            """)
    for profile_comparisons in (False, True):
        scan, hints = _worker_tables(profile_comparisons)
        cur.execute(f"""
            CREATE TABLE IF NOT EXISTS {scan} (
                id INTEGER PRIMARY KEY CHECK(id = 1), generation INTEGER NOT NULL,
                revision INTEGER NOT NULL, cursor INTEGER NOT NULL,
                checked_faces INTEGER NOT NULL, done INTEGER NOT NULL, limited INTEGER NOT NULL
            )
        """)
        cur.execute(f"""
            CREATE TABLE IF NOT EXISTS {hints} (
                id TEXT PRIMARY KEY, rank INTEGER NOT NULL, first_face_id INTEGER NOT NULL,
                person_id INTEGER NOT NULL, payload TEXT NOT NULL
            )
        """)
        index = "assignment_profile_comparison_cached" if profile_comparisons else "assignment_review_cached"
        cur.execute(f"""
            CREATE INDEX IF NOT EXISTS idx_{index}_person
            ON {hints}(person_id, rank, first_face_id, id)
        """)
        cur.execute(f"""
            CREATE INDEX IF NOT EXISTS idx_{index}_rank
            ON {hints}(rank, first_face_id, id)
        """)
    # These thresholds are read by review but are outside the suggestion cache's settings.
    review_settings = "('cluster_cohesion_threshold', 'cluster_outlier_threshold')"
    for name, condition in (
        ("insert", f"AFTER INSERT ON app_settings WHEN NEW.key IN {review_settings}"),
        ("delete", f"AFTER DELETE ON app_settings WHEN OLD.key IN {review_settings}"),
        (
            "update",
            f"""AFTER UPDATE OF key, value ON app_settings
                       WHEN (OLD.key IN {review_settings} OR NEW.key IN {review_settings})
                         AND (OLD.key IS NOT NEW.key OR OLD.value IS NOT NEW.value)""",
        ),
    ):
        cur.execute(f"""
            CREATE TRIGGER IF NOT EXISTS assignment_review_settings_{name} {condition}
            BEGIN UPDATE person_suggestion_state SET generation = generation + 1 WHERE id = 1; END
        """)


class _ResultSet:
    """One completed scan, kept in memory while the next scan runs."""

    def __init__(self, set_id, generation, checked_faces, limited, items):
        self.set_id = set_id
        self.generation = generation
        self.checked_faces = checked_faces
        self.limited = limited
        self.items = items
        self.validated = None


_sets_lock = threading.Lock()
_sets = {}
_running_windows = Counter()
_last_set_id = 0
_KEPT_SETS = 2  # The previous set keeps serving pages a reader pinned before a swap.


def _set_key(profile_comparisons):
    from .library_epoch import get_library_epoch

    return schema.DB_PATH, get_library_epoch(), profile_comparisons


def _forget_sets(profile_comparisons=None):
    with _sets_lock:
        if profile_comparisons is None:
            _sets.clear()
        else:
            _sets.pop(_set_key(profile_comparisons), None)


def _load_set(conn, state, profile_comparisons):
    """Read a completed scan from its table into memory, in default page order."""
    global _last_set_id
    _, hints = _worker_tables(profile_comparisons)
    order = "person_id, first_face_id, id" if profile_comparisons else "rank, first_face_id, id"
    items = [json.loads(row[0]) for row in conn.execute(f"SELECT payload FROM {hints} ORDER BY {order}")]
    key = _set_key(profile_comparisons)
    with _sets_lock:
        kept = _sets.get(key, [])
        if kept and kept[0].generation == state["generation"]:
            return kept[0]
        # Millisecond-based IDs stay unique across restarts and exact in JavaScript.
        _last_set_id = max(_last_set_id + 1, int(time() * 1000))
        result = _ResultSet(_last_set_id, state["generation"], state["checked_faces"], bool(state["limited"]), items)
        _sets[key] = [result, *kept[: _KEPT_SETS - 1]]
        return result


def _completed_set(conn, state, profile_comparisons):
    """Return the newest completed scan, even while a newer scan is running."""
    if state is None or state["revision"] != _REVISION:
        _forget_sets(profile_comparisons)
        return None
    with _sets_lock:
        kept = _sets.get(_set_key(profile_comparisons), [])
    newest = kept[0] if kept else None
    if state["done"] and (newest is None or newest.generation != state["generation"]):
        # Finished in another process run, or a finished scan not yet read.
        return _load_set(conn, state, profile_comparisons)
    return newest


def _pinned_set(set_id, profile_comparisons):
    with _sets_lock:
        return next((kept for kept in _sets.get(_set_key(profile_comparisons), []) if kept.set_id == set_id), None)


def reset_assignment_review_cache():
    _forget_sets()
    with closing(get_conn()) as conn, conn:
        for profile_comparisons in (False, True):
            for table in _worker_tables(profile_comparisons):
                conn.execute(f"DELETE FROM {table}")


def _read_state(conn, scan):
    generation = conn.execute("SELECT generation FROM person_suggestion_state WHERE id = 1").fetchone()[0]
    state = conn.execute(f"SELECT * FROM {scan} WHERE id = 1").fetchone()
    return generation, state


def _current(state, generation):
    return state is not None and state["generation"] == generation and state["revision"] == _REVISION


@contextmanager
def _track_review_window(key, generation):
    work = (key, generation)
    with _sets_lock:
        _running_windows[work] += 1
    try:
        yield
    finally:
        with _sets_lock:
            _running_windows[work] -= 1
            if not _running_windows[work]:
                del _running_windows[work]


def refresh_assignment_review(can_continue, *, profile_comparisons=False, may_continue=None):
    """Scan one bounded window and publish only if its library evidence is still current.

    With ``may_continue``, a scanned window waits while only ``can_continue`` is
    false, for example during a foreground read, instead of being discarded.
    """
    from .assignment_review import assignment_review_window, profile_comparison_window, review_hint_rank

    scan, hints = _worker_tables(profile_comparisons)
    gate = YieldingPass(can_continue, may_continue)

    started = monotonic()
    if not can_continue():
        return False
    key = _set_key(profile_comparisons)
    with closing(get_conn()) as conn:
        conn.execute("BEGIN")
        generation, state = _read_state(conn, scan)
        existing = _current(state, generation)
        if existing and state["done"]:
            return False
        cursor = state["cursor"] if existing else 0
        if profile_comparisons:
            result = profile_comparison_window(scan_after=cursor, include_dismissed=True, connection=conn)
        else:
            with _track_review_window(key, generation):
                result = assignment_review_window(
                    scan_after=cursor,
                    scan_size=_WINDOW_SIZE,
                    include_dismissed=True,
                    connection=conn,
                )
    if not gate.wait_until_publishable():
        return False

    next_cursor = result["next_scan_after"]
    checked = (state["checked_faces"] if existing else 0) + result["scanned_count"]
    limited = bool(existing and state["limited"] or result["limited"])
    with closing(get_conn()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        active_generation, active_state = _read_state(conn, scan)
        if active_generation != generation or active_state != state or not can_continue():
            return False
        if not existing:
            if state is not None and state["done"] and state["revision"] == _REVISION:
                # Keep serving the finished scan from memory while this one runs.
                _completed_set(conn, state, profile_comparisons)
            conn.execute(f"DELETE FROM {hints}")
        conn.executemany(
            f"""
            INSERT OR IGNORE INTO {hints}(id, rank, first_face_id, person_id, payload)
            VALUES (?, ?, ?, ?, ?)
        """,
            (
                (
                    item["id"],
                    review_hint_rank(item["kind"]),
                    item["faces"][0]["face_id"],
                    item["person_id"],
                    json.dumps(item, ensure_ascii=False, separators=(",", ":")),
                )
                for item in result["items"]
            ),
        )
        conn.execute(
            f"""
            INSERT OR REPLACE INTO {scan}(id, generation, revision, cursor, checked_faces, done, limited)
            VALUES (1, ?, ?, ?, ?, ?, ?)
        """,
            (generation, _REVISION, next_cursor or cursor, checked, next_cursor is None, limited),
        )
    if next_cursor is None:
        with closing(get_conn()) as conn:
            conn.execute("BEGIN")
            generation, state = _read_state(conn, scan)
            if _current(state, generation) and state["done"]:
                _load_set(conn, state, profile_comparisons)
        logger.info(
            "Assignment review completed revision=%d profile_comparisons=%s faces=%d limited=%s last_window_ms=%d",
            _REVISION,
            profile_comparisons,
            checked,
            limited,
            (monotonic() - started) * 1000,
        )
    return True


def _visible_query(hints, person_id=None, *, join_people=False):
    people = "JOIN person p ON p.id = h.person_id" if join_people else ""
    sql = f"""FROM {hints} h {people} WHERE NOT EXISTS (
        SELECT 1 FROM assignment_review_dismissal WHERE fingerprint = h.id
    )"""
    parameters = []
    if person_id is not None:
        sql += " AND h.person_id = ?"
        parameters.append(person_id)
    return sql, parameters


def _status(conn, generation, state, hints):
    active = _current(state, generation)
    done = bool(active and state["done"])
    suggestions = conn.execute(f"SELECT COUNT(*) {_visible_query(hints)[0]}").fetchone()[0] if done else 0
    return {
        "pending": not done,
        "checked_faces": state["checked_faces"] if active else 0,
        "suggestions": suggestions,
        "complete": bool(done and not state["limited"]),
    }


def assignment_review_page_generation(conn):
    return conn.execute("SELECT generation FROM assignment_review_page_state WHERE id = 1").fetchone()[0]


def assignment_review_status(*, connection=None):
    scan, hints = _worker_tables(False)
    with closing(get_conn()) if connection is None else nullcontext(connection) as conn:
        if connection is None:
            conn.execute("BEGIN")
        return _status(conn, *_read_state(conn, scan), hints)


def assignment_review_activity():
    """Read durable progress without counting or loading cached hints."""
    key = _set_key(False)
    _, library_id, _ = key
    scan, _ = _worker_tables(False)
    with closing(get_conn()) as conn:
        conn.execute("BEGIN")
        generation, state = _read_state(conn, scan)
        current = _current(state, generation)
        phase = "idle"
        if not current or not state["done"]:
            with _sets_lock:
                phase = "running" if _running_windows[(key, generation)] else "waiting"
    return {"library_id": library_id, "phase": phase, "checked_faces": state["checked_faces"] if current else 0}


def cached_assignment_review(
    *, person_id=None, offset=0, limit=40, profile_comparisons=False, connection=None, person_sort=None, set_id=None
):
    """Page through the newest completed scan, checked against the current library.

    While a newer scan runs, the previous result stays available. Each item is
    checked against current assignments, review states, trust, rejections and
    dismissals, so changed cases disappear before the next scan finishes.
    With ``set_id``, only that pinned result set is used; ``None`` means it is gone.
    """
    scan, hints = _worker_tables(profile_comparisons)
    with closing(get_conn()) if connection is None else nullcontext(connection) as conn:
        if connection is None:
            conn.execute("BEGIN")
        generation, state = _read_state(conn, scan)
        status = _status(conn, generation, state, hints)
        current = _completed_set(conn, state, profile_comparisons)
        result_set = current if set_id is None else _pinned_set(set_id, profile_comparisons)
        if result_set is None:
            return None, status
        items = _validated_items(conn, result_set)
        if person_id is not None:
            items = [item for item in items if item["person_id"] == person_id]
        if person_sort is not None:
            items = sorted(
                items,
                key=lambda item: (
                    person_name_sort_key(item["person_name"]),
                    normalize_person_name_key(item["person_name"]),
                ),
                reverse=person_sort == "desc",
            )
        total = len(items)
        return {
            "items": items[offset : offset + limit],
            "total": total,
            "has_more": offset + limit < total,
            "scanned_count": result_set.checked_faces,
            "complete": status["complete"],
            "next_scan_after": None,
            "comparison_limited": result_set.limited,
            "set_id": result_set.set_id,
        }, status


def _validated_items(conn, result_set):
    page_generation = assignment_review_page_generation(conn)
    validated = result_set.validated
    if validated is not None and validated[0] == page_generation:
        return validated[1]
    items = _current_items(conn, result_set.items)
    result_set.validated = (page_generation, items)
    return items


def _item_faces(item):
    return (*item["faces"], *item.get("comparison_faces", ()))


def _current_items(conn, items):
    """Drop cases whose shown faces, names or decisions changed since the scan."""
    if not items:
        return []
    face_ids = json.dumps(sorted({face["face_id"] for item in items for face in _item_faces(item)}))
    tables = {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'face_assignment_metadata'",
        )
    }
    metadata = (
        (
            "m.provenance, COALESCE(m.trusted_person_id = p.id, 0)",
            "LEFT JOIN face_assignment_metadata m ON m.face_id = f.id",
        )
        if tables
        else ("NULL, 0", "")
    )
    faces = {
        row[0]: tuple(row[1:])
        for row in conn.execute(
            f"""
        SELECT f.id, p.id, p.name, f.review_status, {metadata[0]}, f.cluster_id
        FROM face f LEFT JOIN cluster c ON c.id = f.cluster_id LEFT JOIN person p ON p.id = c.person_id
        {metadata[1]}
        WHERE f.id IN (SELECT value FROM json_each(?))
    """,
            (face_ids,),
        )
    }
    rejected = {
        (row[0], row[1])
        for row in conn.execute(
            "SELECT face_id, person_id FROM face_person_rejection WHERE face_id IN (SELECT value FROM json_each(?))",
            (face_ids,),
        )
    }
    dismissed = {
        row[0]
        for row in conn.execute(
            "SELECT fingerprint FROM assignment_review_dismissal WHERE fingerprint IN (SELECT value FROM json_each(?))",
            (json.dumps([item["id"] for item in items]),),
        )
    }
    targets = json.dumps(sorted({item["target_person_id"] for item in items if item.get("target_person_id")}))
    people = dict(conn.execute("SELECT id, name FROM person WHERE id IN (SELECT value FROM json_each(?))", (targets,)))
    from .assignment_review import assignment_origin

    def unchanged(face):
        live = faces.get(face["face_id"])
        return live is not None and (
            live[:3] + (bool(live[4]), assignment_origin(live[3]))
            == (
                face["person_id"],
                face["person_name"],
                face["review_status"],
                face["is_trusted"],
                face["assignment_origin"],
            )
        )

    def regrouped(faces_shown):
        # Regrouping under the same person keeps a case valid; show the current group.
        return [
            face
            if face["cluster_id"] == faces[face["face_id"]][5]
            else {**face, "cluster_id": faces[face["face_id"]][5]}
            for face in faces_shown
        ]

    current = []
    for item in items:
        if (
            item["id"] not in dismissed
            and all(unchanged(face) for face in _item_faces(item))
            and (
                item["kind"] != "recurrence"
                or all((face["face_id"], face["person_id"]) in rejected for face in item["faces"])
            )
            and (not item.get("target_person_id") or people.get(item["target_person_id"]) == item["target_person_name"])
        ):
            if any(face["cluster_id"] != faces[face["face_id"]][5] for face in _item_faces(item)):
                item = {**item, "faces": regrouped(item["faces"])}
                if "comparison_faces" in item:
                    item["comparison_faces"] = regrouped(item["comparison_faces"])
            current.append(item)
    return current
