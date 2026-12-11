"""Durable, local background audit of existing face assignments."""

import json
import logging
from contextlib import closing, nullcontext
from time import monotonic

from ..db.schema import get_conn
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
        ("update", f"""AFTER UPDATE OF key, value ON app_settings
                       WHEN (OLD.key IN {review_settings} OR NEW.key IN {review_settings})
                         AND (OLD.key IS NOT NEW.key OR OLD.value IS NOT NEW.value)"""),
    ):
        cur.execute(f"""
            CREATE TRIGGER IF NOT EXISTS assignment_review_settings_{name} {condition}
            BEGIN UPDATE person_suggestion_state SET generation = generation + 1 WHERE id = 1; END
        """)


def reset_assignment_review_cache():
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
            result = assignment_review_window(
                scan_after=cursor, scan_size=_WINDOW_SIZE, include_dismissed=True, connection=conn,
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
            conn.execute(f"DELETE FROM {hints}")
        conn.executemany(f"""
            INSERT OR IGNORE INTO {hints}(id, rank, first_face_id, person_id, payload)
            VALUES (?, ?, ?, ?, ?)
        """, (
            (item["id"], review_hint_rank(item["kind"]), item["faces"][0]["face_id"], item["person_id"],
             json.dumps(item, ensure_ascii=False, separators=(",", ":"))) for item in result["items"]
        ))
        conn.execute(f"""
            INSERT OR REPLACE INTO {scan}(id, generation, revision, cursor, checked_faces, done, limited)
            VALUES (1, ?, ?, ?, ?, ?, ?)
        """, (generation, _REVISION, next_cursor or cursor, checked, next_cursor is None, limited))
    if next_cursor is None:
        logger.info("Assignment review completed revision=%d profile_comparisons=%s faces=%d limited=%s last_window_ms=%d",
                    _REVISION, profile_comparisons, checked, limited, (monotonic() - started) * 1000)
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
        "pending": not done, "checked_faces": state["checked_faces"] if active else 0,
        "suggestions": suggestions, "complete": bool(done and not state["limited"]),
    }


def assignment_review_page_generation(conn):
    return conn.execute("SELECT generation FROM assignment_review_page_state WHERE id = 1").fetchone()[0]


def assignment_review_status(*, connection=None):
    scan, hints = _worker_tables(False)
    with (closing(get_conn()) if connection is None else nullcontext(connection)) as conn:
        if connection is None:
            conn.execute("BEGIN")
        return _status(conn, *_read_state(conn, scan), hints)


def cached_assignment_review(*, person_id=None, offset=0, limit=40, profile_comparisons=False, connection=None,
                             person_sort=None):
    """Return the completed generation or defer to the current foreground scan."""
    scan, hints = _worker_tables(profile_comparisons)
    with (closing(get_conn()) if connection is None else nullcontext(connection)) as conn:
        if connection is None:
            conn.execute("BEGIN")
        generation, state = _read_state(conn, scan)
        status = _status(conn, generation, state, hints)
        if status["pending"]:
            return None, status
        if person_id is not None and state["limited"]:
            # A library-wide limit may come from another profile. Let the
            # foreground scan report coverage for the requested person.
            return None, status
        sql, parameters = _visible_query(hints, person_id, join_people=person_sort is not None)
        total = conn.execute(f"SELECT COUNT(*) {sql}", parameters).fetchone()[0]
        order = "h.person_id, h.first_face_id, h.id" if profile_comparisons else "h.rank, h.first_face_id, h.id"
        if person_sort is not None:
            direction = "DESC" if person_sort == "desc" else "ASC"
            order = f"person_name_sort_key(p.name) {direction}, person_name_key(p.name) {direction}, {order}"
        rows = conn.execute(f"""
            SELECT h.payload {sql} ORDER BY {order} LIMIT ? OFFSET ?
        """, (*parameters, limit, offset))
        return {
            "items": [json.loads(row[0]) for row in rows], "total": total,
            "has_more": offset + limit < total, "scanned_count": status["checked_faces"],
            "complete": status["complete"], "next_scan_after": None, "comparison_limited": bool(state["limited"]),
        }, status
