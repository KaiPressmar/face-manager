"""Bounded photo changes committed together with the library rows.

Each derived index owns its checkpoint separately. Consumers must reconcile
the library if the journal is absent, belongs to another epoch, or no longer
retains every change after their checkpoint.
"""

import sqlite3


_RETAINED_CHANGES = 32768
_PRUNE_INTERVAL = 256
_MAX_PAGE = 1024


def _row_triggers(table: str, key: str, watched: tuple[str, ...]):
    changed = " OR ".join(f"OLD.{field} IS NOT NEW.{field}" for field in watched)
    yield f"{table}_insert", f"AFTER INSERT ON {table}", f"VALUES (NEW.{key})"
    yield f"{table}_delete", f"AFTER DELETE ON {table}", f"VALUES (OLD.{key})"
    yield (
        f"{table}_update",
        f"AFTER UPDATE OF {', '.join(watched)} ON {table} WHEN {changed}",
        f"SELECT OLD.{key} WHERE OLD.{key} IS NOT NEW.{key} UNION ALL SELECT NEW.{key}",
    )


def initialize_photo_index_changes(conn: sqlite3.Connection) -> None:
    """Install the journal after the library tables have been migrated."""
    if not conn.in_transaction:
        raise ValueError("Photo index changes require a schema transaction")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS photo_index_change (
            seq INTEGER PRIMARY KEY AUTOINCREMENT,
            image_id INTEGER NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS photo_index_change_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            epoch TEXT NOT NULL
        )
    """)
    triggers = [
        *_row_triggers("image", "id", ("id", "content_hash", "processed_at")),
        *_row_triggers("image_location", "image_id", ("image_id", "path", "content_hash")),
    ]
    expected = {"photo_index_change_prune", *(f"photo_index_change_{name}" for name, _, _ in triggers)}
    installed = {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'trigger' AND name GLOB 'photo_index_change_*'"
        )
    }
    if not expected <= installed:
        # A dropped or rebuilt trigger can leave an undetectable hole. Change
        # the epoch so existing readers must establish a new authoritative base.
        conn.execute("DELETE FROM photo_index_change")
        conn.execute("""
            INSERT INTO photo_index_change_state (id, epoch) VALUES (1, lower(hex(randomblob(16))))
            ON CONFLICT (id) DO UPDATE SET epoch = excluded.epoch
        """)
    else:
        conn.execute("""
            INSERT OR IGNORE INTO photo_index_change_state (id, epoch) VALUES (1, lower(hex(randomblob(16))))
        """)
    for name, event, affected in triggers:
        conn.execute(f"""
            CREATE TRIGGER IF NOT EXISTS photo_index_change_{name} {event}
            BEGIN INSERT INTO photo_index_change (image_id) {affected}; END
        """)
    # Prune in small groups rather than adding a DELETE to each row mutation.
    # Retain headroom for appends before the next pruning boundary.
    kept_after_prune = _RETAINED_CHANGES - _PRUNE_INTERVAL + 1
    conn.execute(f"""
        CREATE TRIGGER IF NOT EXISTS photo_index_change_prune
        AFTER INSERT ON photo_index_change
        WHEN NEW.seq % {_PRUNE_INTERVAL} = 0 AND NEW.seq > {kept_after_prune}
        BEGIN DELETE FROM photo_index_change WHERE seq <= NEW.seq - {kept_after_prune}; END
    """)


def read_state(conn: sqlite3.Connection) -> tuple[str, int, int] | None:
    """Return epoch, minimum usable checkpoint and last committed sequence.

    The caller can hold a read transaction to page against the same snapshot.
    Old or minimal standalone databases without the journal return None.
    """
    try:
        row = conn.execute("""
            SELECT state.epoch,
                   coalesce((SELECT min(seq) - 1 FROM photo_index_change), sequence.seq, 0),
                   coalesce(sequence.seq, 0)
            FROM photo_index_change_state AS state
            LEFT JOIN sqlite_sequence AS sequence ON sequence.name = 'photo_index_change'
            WHERE state.id = 1
        """).fetchone()
    except sqlite3.OperationalError as error:
        if str(error) not in {
            "no such table: photo_index_change_state",
            "no such table: photo_index_change",
            "no such table: sqlite_sequence",
        }:
            raise
        return None
    return (row[0], row[1], row[2]) if row is not None else None


def read_changes(conn: sqlite3.Connection, after: int, through: int, limit: int) -> tuple[tuple[int, int], ...]:
    """Read an ordered page within a previously observed sequence window."""
    if not all(type(value) is int for value in (after, through, limit)) or not (
        0 <= after <= through and 1 <= limit <= _MAX_PAGE
    ):
        raise ValueError("Invalid photo index change window or page limit")
    return tuple(
        (row[0], row[1])
        for row in conn.execute(
            """
        SELECT seq, image_id FROM photo_index_change
        WHERE seq > ? AND seq <= ? ORDER BY seq LIMIT ?
    """,
            (after, through, limit),
        )
    )
