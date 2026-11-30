"""Durable, local background audit of existing face assignments."""

import json
import logging
from contextlib import closing
from time import monotonic

from ..db.schema import get_conn


logger = logging.getLogger("face_manager.assignment_review")
_REVISION = 3  # Bump when evidence selection or interpretation changes.
_WINDOW_SIZE = 256


def initialize_assignment_review_worker(cur):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS assignment_review_scan (
            id INTEGER PRIMARY KEY CHECK(id = 1), generation INTEGER NOT NULL,
            revision INTEGER NOT NULL, cursor INTEGER NOT NULL,
            checked_faces INTEGER NOT NULL, done INTEGER NOT NULL, limited INTEGER NOT NULL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS assignment_review_cached_hint (
            id TEXT PRIMARY KEY, rank INTEGER NOT NULL, first_face_id INTEGER NOT NULL,
            person_id INTEGER NOT NULL, payload TEXT NOT NULL
        )
    """)
    cur.execute("""
        CREATE INDEX IF NOT EXISTS idx_assignment_review_cached_person
        ON assignment_review_cached_hint(person_id, rank, first_face_id, id)
    """)
    cur.execute("""
        CREATE INDEX IF NOT EXISTS idx_assignment_review_cached_rank
        ON assignment_review_cached_hint(rank, first_face_id, id)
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
        conn.execute("DELETE FROM assignment_review_scan")
        conn.execute("DELETE FROM assignment_review_cached_hint")


def _read_state(conn):
    generation = conn.execute("SELECT generation FROM person_suggestion_state WHERE id = 1").fetchone()[0]
    state = conn.execute("SELECT * FROM assignment_review_scan WHERE id = 1").fetchone()
    return generation, state


def _current(state, generation):
    return state is not None and state["generation"] == generation and state["revision"] == _REVISION


def refresh_assignment_review(can_continue):
    """Scan one bounded window and publish only if its library evidence is still current."""
    from .assignment_review import assignment_review_window, review_hint_rank

    started = monotonic()
    if not can_continue():
        return False
    with closing(get_conn()) as conn:
        conn.execute("BEGIN")
        generation, state = _read_state(conn)
        existing = _current(state, generation)
        if existing and state["done"]:
            return False
        cursor = state["cursor"] if existing else 0
        result = assignment_review_window(
            scan_after=cursor, scan_size=_WINDOW_SIZE, include_dismissed=True, connection=conn,
        )
    if not can_continue():
        return False

    next_cursor = result["next_scan_after"]
    checked = (state["checked_faces"] if existing else 0) + result["scanned_count"]
    limited = bool(existing and state["limited"] or result["limited"])
    with closing(get_conn()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        active_generation, active_state = _read_state(conn)
        if active_generation != generation or active_state != state or not can_continue():
            return False
        if not existing:
            conn.execute("DELETE FROM assignment_review_cached_hint")
        conn.executemany("""
            INSERT OR IGNORE INTO assignment_review_cached_hint(id, rank, first_face_id, person_id, payload)
            VALUES (?, ?, ?, ?, ?)
        """, (
            (item["id"], review_hint_rank(item["kind"]), item["faces"][0]["face_id"], item["person_id"],
             json.dumps(item, ensure_ascii=False, separators=(",", ":"))) for item in result["items"]
        ))
        conn.execute("""
            INSERT OR REPLACE INTO assignment_review_scan(id, generation, revision, cursor, checked_faces, done, limited)
            VALUES (1, ?, ?, ?, ?, ?, ?)
        """, (generation, _REVISION, next_cursor or cursor, checked, next_cursor is None, limited))
    if next_cursor is None:
        logger.info("Assignment review completed revision=%d faces=%d limited=%s last_window_ms=%d",
                    _REVISION, checked, limited, (monotonic() - started) * 1000)
    return True


def _visible_query(person_id=None):
    sql = """FROM assignment_review_cached_hint h WHERE NOT EXISTS (
        SELECT 1 FROM assignment_review_dismissal WHERE fingerprint = h.id
    )"""
    parameters = []
    if person_id is not None:
        sql += " AND h.person_id = ?"
        parameters.append(person_id)
    return sql, parameters


def _status(conn, generation, state):
    active = _current(state, generation)
    done = bool(active and state["done"])
    suggestions = conn.execute(f"SELECT COUNT(*) {_visible_query()[0]}").fetchone()[0] if done else 0
    return {
        "pending": not done, "checked_faces": state["checked_faces"] if active else 0,
        "suggestions": suggestions, "complete": bool(done and not state["limited"]),
    }


def assignment_review_status():
    with closing(get_conn()) as conn:
        conn.execute("BEGIN")
        return _status(conn, *_read_state(conn))


def cached_assignment_review(*, person_id=None, offset=0, limit=40):
    """Return the completed generation or defer to the current foreground scan."""
    with closing(get_conn()) as conn:
        conn.execute("BEGIN")
        generation, state = _read_state(conn)
        status = _status(conn, generation, state)
        if status["pending"]:
            return None, status
        if person_id is not None and state["limited"]:
            # A library-wide limit may come from another profile. Let the
            # foreground scan report coverage for the requested person.
            return None, status
        sql, parameters = _visible_query(person_id)
        total = conn.execute(f"SELECT COUNT(*) {sql}", parameters).fetchone()[0]
        rows = conn.execute(f"""
            SELECT h.payload {sql} ORDER BY h.rank, h.first_face_id, h.id LIMIT ? OFFSET ?
        """, (*parameters, limit, offset))
        return {
            "items": [json.loads(row[0]) for row in rows], "total": total,
            "has_more": offset + limit < total, "scanned_count": status["checked_faces"],
            "complete": status["complete"], "next_scan_after": None, "comparison_limited": bool(state["limited"]),
        }, status
