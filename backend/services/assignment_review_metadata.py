"""Durable local evidence used when reviewing previously assigned faces."""

from contextlib import closing, contextmanager
import json

from ..db.schema import get_conn


def initialize_assignment_review_metadata(cur):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS face_assignment_metadata (
            face_id INTEGER PRIMARY KEY REFERENCES face(id) ON DELETE CASCADE,
            provenance TEXT CHECK (provenance IN ('manual', 'accepted', 'automatic')),
            trusted_person_id INTEGER REFERENCES person(id) ON DELETE SET NULL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS face_person_rejection (
            face_id INTEGER NOT NULL REFERENCES face(id) ON DELETE CASCADE,
            person_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
            PRIMARY KEY(face_id, person_id)
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS face_pair_separation (
            first_face_id INTEGER NOT NULL REFERENCES face(id) ON DELETE CASCADE,
            second_face_id INTEGER NOT NULL REFERENCES face(id) ON DELETE CASCADE,
            PRIMARY KEY(first_face_id, second_face_id),
            CHECK(first_face_id < second_face_id)
        )
    """)
    cur.execute("""
        CREATE INDEX IF NOT EXISTS idx_face_pair_separation_second ON face_pair_separation(second_face_id)
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS face_pair_confirmation (
            fingerprint TEXT PRIMARY KEY,
            first_face_id INTEGER NOT NULL REFERENCES face(id) ON DELETE CASCADE,
            second_face_id INTEGER NOT NULL REFERENCES face(id) ON DELETE CASCADE,
            CHECK(first_face_id < second_face_id)
        )
    """)
    cur.execute("""
        CREATE TRIGGER IF NOT EXISTS face_pair_separation_changed_crop
        AFTER UPDATE OF image_id, bbox_x, bbox_y, bbox_w, bbox_h ON face
        WHEN OLD.image_id IS NOT NEW.image_id OR OLD.bbox_x IS NOT NEW.bbox_x OR OLD.bbox_y IS NOT NEW.bbox_y
          OR OLD.bbox_w IS NOT NEW.bbox_w OR OLD.bbox_h IS NOT NEW.bbox_h
        BEGIN
            DELETE FROM face_pair_separation WHERE first_face_id = NEW.id OR second_face_id = NEW.id;
        END
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS assignment_review_dismissal (
            fingerprint TEXT PRIMARY KEY
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS assignment_review_metadata_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            preserving_groups INTEGER NOT NULL DEFAULT 0
        )
    """)
    cur.execute("INSERT OR IGNORE INTO assignment_review_metadata_state(id) VALUES (1)")
    cur.execute("""
        CREATE TRIGGER IF NOT EXISTS assignment_metadata_face_changed
        AFTER UPDATE OF cluster_id, review_status, image_id ON face
        WHEN OLD.image_id IS NOT NEW.image_id OR OLD.review_status IS NOT NEW.review_status
          OR ((SELECT person_id FROM cluster WHERE id = OLD.cluster_id)
              IS NOT (SELECT person_id FROM cluster WHERE id = NEW.cluster_id)
              AND (SELECT preserving_groups FROM assignment_review_metadata_state WHERE id = 1) = 0)
        BEGIN
            DELETE FROM face_assignment_metadata WHERE face_id = NEW.id;
            DELETE FROM face_person_rejection WHERE face_id = NEW.id AND OLD.image_id IS NOT NEW.image_id;
        END
    """)
    cur.execute("""
        CREATE TRIGGER IF NOT EXISTS assignment_metadata_cluster_changed
        AFTER UPDATE OF person_id ON cluster
        WHEN OLD.person_id IS NOT NEW.person_id
          AND (SELECT preserving_groups FROM assignment_review_metadata_state WHERE id = 1) = 0
        BEGIN
            DELETE FROM face_assignment_metadata WHERE face_id IN (SELECT id FROM face WHERE cluster_id = NEW.id);
        END
    """)
    for table, events in (
        (
            "face_assignment_metadata",
            (
                ("insert", "AFTER INSERT", "NEW.trusted_person_id IS NOT NULL"),
                ("update", "AFTER UPDATE OF trusted_person_id", "NEW.trusted_person_id IS NOT OLD.trusted_person_id"),
                ("delete", "AFTER DELETE", "OLD.trusted_person_id IS NOT NULL"),
            ),
        ),
        ("face_person_rejection", (("insert", "AFTER INSERT", "1"), ("delete", "AFTER DELETE", "1"))),
    ):
        for name, event, changed in events:
            cur.execute(f"""
                CREATE TRIGGER IF NOT EXISTS assignment_review_generation_{table}_{name}
                {event} ON {table} WHEN {changed}
                BEGIN UPDATE person_suggestion_state SET generation = generation + 1 WHERE id = 1; END
            """)
    for name, event, changed in (
        ("insert", "AFTER INSERT", "NEW.provenance IS NOT NULL"),
        ("update", "AFTER UPDATE OF provenance", "NEW.provenance IS NOT OLD.provenance"),
        ("delete", "AFTER DELETE", "OLD.provenance IS NOT NULL"),
    ):
        cur.execute(f"""
            CREATE TRIGGER IF NOT EXISTS assignment_review_generation_provenance_{name}
            {event} ON face_assignment_metadata WHEN {changed}
            BEGIN UPDATE person_suggestion_state SET generation = generation + 1 WHERE id = 1; END
        """)


def assignment_metadata_available(cur) -> bool:
    return (
        cur.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'face_assignment_metadata'",
        ).fetchone()
        is not None
    )


@contextmanager
def preserve_metadata_during_regrouping(cur):
    """Preserve evidence during an atomic rebuild that retains every person's faces."""
    enabled = assignment_metadata_available(cur)
    if enabled:
        cur.execute("UPDATE assignment_review_metadata_state SET preserving_groups = 1 WHERE id = 1")
    try:
        yield
    finally:
        if enabled:
            cur.execute("UPDATE assignment_review_metadata_state SET preserving_groups = 0 WHERE id = 1")


def record_assignment_provenance(cur, face_ids, provenance: str):
    if not face_ids or not assignment_metadata_available(cur):
        return
    cur.execute(
        """
        INSERT INTO face_assignment_metadata(face_id, provenance)
        SELECT value, ? FROM json_each(?) WHERE 1
        ON CONFLICT(face_id) DO UPDATE SET provenance = excluded.provenance
        WHERE face_assignment_metadata.provenance IS NOT excluded.provenance
    """,
        (provenance, json.dumps(face_ids)),
    )


def set_trusted_person(cur, face_ids, person_id: int, trusted: bool):
    if trusted:
        cur.execute(
            """
            INSERT INTO face_assignment_metadata(face_id, trusted_person_id)
            SELECT value, ? FROM json_each(?) WHERE 1
            ON CONFLICT(face_id) DO UPDATE SET trusted_person_id = excluded.trusted_person_id
            WHERE face_assignment_metadata.trusted_person_id IS NOT excluded.trusted_person_id
        """,
            (person_id, json.dumps(face_ids)),
        )
        clear_person_rejection(cur, face_ids, person_id)
    else:
        cur.execute(
            """
            UPDATE face_assignment_metadata SET trusted_person_id = NULL
            WHERE trusted_person_id = ? AND face_id IN (SELECT value FROM json_each(?))
        """,
            (person_id, json.dumps(face_ids)),
        )


def record_person_rejection(cur, face_ids, person_id: int):
    cur.execute(
        """
        INSERT OR IGNORE INTO face_person_rejection(face_id, person_id)
        SELECT value, ? FROM json_each(?)
    """,
        (person_id, json.dumps(face_ids)),
    )
    set_trusted_person(cur, face_ids, person_id, False)


def clear_person_rejection(cur, face_ids, person_id: int):
    if not face_ids or not assignment_metadata_available(cur):
        return
    cur.execute(
        """
        DELETE FROM face_person_rejection WHERE person_id = ? AND face_id IN (SELECT value FROM json_each(?))
    """,
        (person_id, json.dumps(face_ids)),
    )


def enforce_unnamed_pair_separations(cur, cluster_ids, *, movable_face_ids):
    """Keep explicit separations during automated updates of unnamed groups."""
    if not cluster_ids or not movable_face_ids or not _pair_separation_available(cur):
        return
    movable = set(movable_face_ids)
    conflicts = cur.execute(
        """
        SELECT a.id, b.id
        FROM face_pair_separation s
        JOIN face a ON a.id = s.first_face_id
        JOIN face b ON b.id = s.second_face_id AND b.cluster_id = a.cluster_id
        JOIN cluster c ON c.id = a.cluster_id
        WHERE c.person_id IS NULL AND a.review_status = 'active' AND b.review_status = 'active'
          AND c.id IN (SELECT value FROM json_each(?))
        ORDER BY a.id, b.id
    """,
        (json.dumps(list(cluster_ids)),),
    ).fetchall()
    isolated = set()
    for first, second in conflicts:
        if first in isolated or second in isolated:
            continue
        face_id = second if second in movable else first if first in movable else None
        if face_id is not None:
            cur.execute("INSERT INTO cluster DEFAULT VALUES")
            cur.execute("UPDATE face SET cluster_id = ? WHERE id = ?", (cur.lastrowid, face_id))
            isolated.add(face_id)


def clear_unnamed_pair_separations(cur, face_ids):
    if len(face_ids) < 2 or not _pair_separation_available(cur):
        return
    selection = json.dumps(list(face_ids))
    cur.execute(
        """
        DELETE FROM face_pair_separation
        WHERE first_face_id IN (SELECT value FROM json_each(?))
          AND second_face_id IN (SELECT value FROM json_each(?))
    """,
        (selection, selection),
    )


def _pair_separation_available(cur):
    return (
        cur.execute("""
        SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'face_pair_separation'
    """).fetchone()
        is not None
    )


def dismiss_evidence(fingerprint: str) -> bool:
    """Remember a reviewed case until its exact evidence changes."""
    if not isinstance(fingerprint, str) or not fingerprint.strip() or len(fingerprint) > 256:
        raise ValueError("Der Prüffall konnte nicht erkannt werden.")
    with closing(get_conn()) as conn, conn:
        return (
            conn.execute(
                "INSERT OR IGNORE INTO assignment_review_dismissal(fingerprint) VALUES (?)",
                (fingerprint,),
            ).rowcount
            > 0
        )
