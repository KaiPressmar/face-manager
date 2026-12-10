import hashlib
import logging
import math
import os
import shutil
import sqlite3
import threading
import unicodedata
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path

from ..services.library_recovery import has_pending_restore
from ..services.person_names import person_search_text, sync_person_name_parts
from ..config import DB_PATH
from ..error_logging import configure_error_logging
from ..services.face_geometry import face_boxes_overlap
from ..services.photo_index_changes import initialize_photo_index_changes
from ..services.search_keys import register_search_key_functions
from .import_sources import create_import_source_tables
from .migrations import (
    SCHEMA_VERSION,
    LibraryNewerThanAppError,
    PreMigrationBackupError,
    apply_migrations,
    backfill_search_keys,
    has_library_tables,
    mark_baseline,
    read_schema_version,
    snapshot_before_migration,
)

configure_error_logging()
logger = logging.getLogger("face_manager.db")

HASH_CHUNK_SIZE = 1024 * 1024
_IMAGE_CONTENT_HASH_INDEX_SQL = (
    "CREATE UNIQUE INDEX idx_image_content_hash "
    "ON image(content_hash) WHERE content_hash IS NOT NULL"
)
DATABASE_RECOVERY_LOCK = threading.Lock()
_connection_busy_timeout = ContextVar[int | None]("connection_busy_timeout", default=None)
FACE_REVIEW_STATUS_ACTIVE = "active"
FACE_REVIEW_STATUS_UNKNOWN_PERSON = "unknown_person"
FACE_REVIEW_STATUS_NOT_FACE = "not_face"
VALID_FACE_REVIEW_STATUSES = {
    FACE_REVIEW_STATUS_ACTIVE,
    FACE_REVIEW_STATUS_UNKNOWN_PERSON,
    FACE_REVIEW_STATUS_NOT_FACE,
}
RECOVERABLE_DATABASE_ERROR_MARKERS = (
    "database disk image is malformed",
    "malformed",
    "not a database",
    "file is not a database",
)


def normalize_person_name_key(name: str | None) -> str:
    """Normalize person names consistently in Python and SQLite."""
    """Normalize a person name for case-insensitive deduplication."""
    return (name or "").strip().casefold()


def person_name_sort_key(name: str | None) -> str:
    """Group accented names with their base letters in the person directory."""
    decomposed = unicodedata.normalize("NFD", normalize_person_name_key(name))
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _repair_person_name_duplicates(cur):
    """Merge duplicate people that differ only by case or surrounding whitespace."""
    rows = cur.execute(
        "SELECT id, name FROM person ORDER BY id"
    ).fetchall()
    grouped = {}
    for row in rows:
        normalized_name = (row["name"] or "").strip()
        if not normalized_name:
            continue
        key = normalize_person_name_key(row["name"])
        grouped.setdefault(key, []).append(
            {
                "id": row["id"],
                "name": row["name"],
                "trimmed_name": normalized_name,
            }
        )

    for duplicates in grouped.values():
        if len(duplicates) < 2:
            continue
        duplicates.sort(
            key=lambda row: (
                0 if row["name"] == row["trimmed_name"] else 1,
                row["id"],
            )
        )
        canonical = duplicates[0]
        duplicate_ids = [row["id"] for row in duplicates[1:]]
        placeholders = ",".join("?" for _ in duplicate_ids)
        cur.execute(
            f"""
            UPDATE cluster
            SET person_id = ?
            WHERE person_id IN ({placeholders})
            """,
            (canonical["id"], *duplicate_ids),
        )
        cur.execute(
            f"DELETE FROM person WHERE id IN ({placeholders})",
            duplicate_ids,
        )
        if canonical["name"] != canonical["trimmed_name"]:
            cur.execute(
                "UPDATE person SET name = ? WHERE id = ?",
                (canonical["trimmed_name"], canonical["id"]),
            )


def _ensure_person_name_indexes(cur):
    """Enforce case-insensitive uniqueness for person names."""
    _repair_person_name_duplicates(cur)
    cur.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_person_name_normalized
        ON person(TRIM(name) COLLATE NOCASE)
        """
    )


def _ensure_person_name_part_columns(cur):
    """Add optional name parts; the full name stays the person's identity."""
    columns = {row["name"] for row in cur.execute("PRAGMA table_info(person)")}
    for name, definition in (
        ("first_name", "TEXT"),
        ("last_name", "TEXT"),
        ("nickname", "TEXT"),
        ("name_parts_basis", "TEXT"),
        ("name_needs_review", "INTEGER NOT NULL DEFAULT 0"),
    ):
        if name not in columns:
            cur.execute(f"ALTER TABLE person ADD COLUMN {name} {definition}")


def _reassign_zero_cluster_id(cur):
    """Migrate the legacy cluster id 0 onto a fresh positive identifier.

    Older clustering runs numbered clusters from 0. A cluster id of 0 is falsy
    in both Python and JavaScript, which lets it slip through "no cluster"
    guards and, when the row is missing entirely, leaves faces pointing at a
    cluster that never appears in the overview. Rewriting id 0 to a normal
    positive id removes the ambiguity for good.
    """
    references_zero = cur.execute(
        """
        SELECT 1
        FROM face
        WHERE cluster_id = 0
        LIMIT 1
        """
    ).fetchone()
    zero_cluster = cur.execute(
        "SELECT id, label, person_id FROM cluster WHERE id = 0"
    ).fetchone()
    if references_zero is None and zero_cluster is None:
        return

    label = zero_cluster["label"] if zero_cluster is not None else None
    person_id = zero_cluster["person_id"] if zero_cluster is not None else None
    cur.execute(
        "INSERT INTO cluster(label, person_id) VALUES (?, ?)",
        (label, person_id),
    )
    new_cluster_id = int(cur.lastrowid)
    cur.execute(
        "UPDATE face SET cluster_id = ? WHERE cluster_id = 0",
        (new_cluster_id,),
    )
    cur.execute("DELETE FROM cluster WHERE id = 0")
    logger.info(
        "Reassigned legacy cluster id 0 to cluster %s during integrity repair",
        new_cluster_id,
    )


def _repair_cluster_integrity(cur):
    """Repair common cluster-table inconsistencies."""
    _reassign_zero_cluster_id(cur)

    missing_cluster_ids = [
        row["cluster_id"]
        for row in cur.execute(
            """
            SELECT DISTINCT f.cluster_id
            FROM face f
            LEFT JOIN cluster c ON c.id = f.cluster_id
            WHERE f.cluster_id IS NOT NULL
              AND c.id IS NULL
            ORDER BY f.cluster_id
            """
        ).fetchall()
    ]
    for cluster_id in missing_cluster_ids:
        cur.execute(
            "INSERT INTO cluster(id, label, person_id) VALUES (?, NULL, NULL)",
            (cluster_id,),
        )

    cur.execute(
        """
        UPDATE cluster
        SET person_id = NULL
        WHERE person_id IS NOT NULL
          AND NOT EXISTS (
              SELECT 1
              FROM person p
              WHERE p.id = cluster.person_id
          )
        """
    )

    cur.execute(
        """
        DELETE FROM cluster
        WHERE NOT EXISTS (
            SELECT 1
            FROM face
            WHERE face.cluster_id = cluster.id
        )
        """
    )


@contextmanager
def sqlite_busy_timeout(milliseconds: int):
    """Set the wait budget for SQLite connections opened by this operation."""
    token = _connection_busy_timeout.set(milliseconds)
    try:
        yield
    finally:
        _connection_busy_timeout.reset(token)


def _open_connection():
    """Open a configured SQLite connection without recovery side effects."""
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    budget = _connection_busy_timeout.get()
    conn = sqlite3.connect(DB_PATH, timeout=30 if budget is None else budget / 1000)
    try:
        conn.row_factory = sqlite3.Row
        conn.create_function("person_name_key", 1, normalize_person_name_key, deterministic=True)
        conn.create_function("person_name_sort_key", 1, person_name_sort_key, deterministic=True)
        conn.create_function("person_search_text", 4, person_search_text, deterministic=True)
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute(f"PRAGMA busy_timeout = {5000 if budget is None else budget}")
        conn.execute("PRAGMA foreign_keys = ON")
    except BaseException:
        conn.close()
        raise
    return conn


def _is_recoverable_database_error(exc: sqlite3.DatabaseError) -> bool:
    """Return whether a SQLite error suggests on-disk corruption."""
    message = str(exc).lower()
    return any(marker in message for marker in RECOVERABLE_DATABASE_ERROR_MARKERS)


def _quarantine_database_file() -> Path | None:
    """Move a broken database and its sidecars out of the active location."""
    database_path = Path(DB_PATH)
    if not database_path.exists():
        return None

    recovery_dir = database_path.parent / "recovery"
    recovery_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    target_path = recovery_dir / f"{database_path.stem}.corrupt-{timestamp}{database_path.suffix}"
    suffix_counter = 1
    while target_path.exists():
        suffix_counter += 1
        target_path = recovery_dir / (
            f"{database_path.stem}.corrupt-{timestamp}-{suffix_counter}{database_path.suffix}"
        )

    shutil.move(str(database_path), str(target_path))
    for sidecar_suffix in ("-wal", "-shm"):
        sidecar_path = database_path.with_name(f"{database_path.name}{sidecar_suffix}")
        if sidecar_path.exists():
            shutil.move(
                str(sidecar_path),
                str(target_path.with_name(f"{target_path.name}{sidecar_suffix}")),
            )
    return target_path


def recover_database(exc: sqlite3.DatabaseError, context: str) -> Path | None:
    """Archive a corrupted database so the app can recreate a healthy one."""
    with DATABASE_RECOVERY_LOCK:
        archived_path = _quarantine_database_file()
    if archived_path is not None:
        logger.exception(
            "Recovered corrupted database during %s; archived previous file to %s",
            context,
            archived_path,
            exc_info=exc,
        )
    else:
        logger.exception(
            "Detected recoverable database issue during %s, but no active database file was present",
            context,
            exc_info=exc,
        )
    return archived_path


def get_conn():
    """Open a configured SQLite connection.

    Returns:
        SQLite connection with row mapping, WAL, and foreign keys enabled.
    """
    try:
        return _open_connection()
    except sqlite3.DatabaseError as exc:
        if not _is_recoverable_database_error(exc) or has_pending_restore(Path(DB_PATH)):
            raise
        recover_database(exc, "connection open")
        return _open_connection()


def _split_image_path(image_path: str):
    """Split an image path into stored path metadata.

    Args:
        image_path: Image path to normalize.

    Returns:
        Original path, normalized directory, and filename.
    """
    normalized = os.path.normpath(image_path)
    return image_path, os.path.dirname(normalized), os.path.basename(normalized)


def get_file_created_at(path: str, stat_result=None) -> str | None:
    """Return the best available filesystem creation timestamp for one path."""
    if stat_result is None:
        try:
            stat_result = os.stat(path)
        except OSError:
            return None

    created_timestamp = getattr(stat_result, "st_birthtime", None)
    if created_timestamp is None:
        created_timestamp = stat_result.st_mtime

    try:
        return datetime.fromtimestamp(created_timestamp, timezone.utc).isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def _create_image_table(cur):
    """Create the canonical image table when missing.

    Args:
        cur: SQLite cursor executing schema statements.
    """
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS image (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            path TEXT NOT NULL UNIQUE,
            directory TEXT NOT NULL,
            filename TEXT NOT NULL,
            content_hash TEXT,
            visual_hash TEXT,
            processed_at TEXT,
            raw_width INTEGER,
            raw_height INTEGER,
            exif_orientation INTEGER
        )
        """
    )


def _create_image_location_table(cur):
    """Create the table mapping images to filesystem locations.

    Args:
        cur: SQLite cursor executing schema statements.
    """
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS image_location (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            image_id INTEGER NOT NULL,
            path TEXT NOT NULL UNIQUE,
            directory TEXT NOT NULL,
            filename TEXT NOT NULL,
            created_at TEXT,
            file_size INTEGER,
            modified_at_ns INTEGER,
            file_device INTEGER,
            file_inode INTEGER,
            file_changed_at_ns INTEGER,
            content_hash TEXT,
            FOREIGN KEY(image_id) REFERENCES image(id) ON DELETE CASCADE
        )
        """
    )


def _create_album_tables(cur):
    cur.execute(
        """CREATE TABLE IF NOT EXISTS album (
            id TEXT PRIMARY KEY NOT NULL,
            name TEXT NOT NULL,
            cover_image_id INTEGER REFERENCES image(id) ON DELETE SET NULL,
            journey TEXT,
            layout_draft TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )"""
    )
    cur.execute(
        """CREATE TABLE IF NOT EXISTS album_photo (
            album_id TEXT NOT NULL REFERENCES album(id) ON DELETE CASCADE,
            image_id INTEGER NOT NULL REFERENCES image(id) ON DELETE CASCADE,
            position INTEGER NOT NULL,
            PRIMARY KEY (album_id, image_id)
        )"""
    )
    cur.execute("CREATE INDEX IF NOT EXISTS idx_album_photo_image ON album_photo(image_id)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_album_photo_position ON album_photo(album_id, position, image_id)")


def _create_favorite_table(cur):
    cur.execute(
        """CREATE TABLE IF NOT EXISTS image_favorite (
            image_id INTEGER PRIMARY KEY REFERENCES image(id) ON DELETE CASCADE,
            favorited_at TEXT NOT NULL
        )"""
    )


def calculate_file_hash(path: str):
    """Calculate a streaming SHA-256 digest.

    Args:
        path: File path to hash.

    Returns:
        Hexadecimal SHA-256 digest.
    """
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        while chunk := source.read(HASH_CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def _ensure_content_hash_column(cur):
    """Add the image content hash column to legacy databases.

    Args:
        cur: SQLite cursor executing migration statements.
    """
    columns = {
        row["name"] for row in cur.execute("PRAGMA table_info(image)").fetchall()
    }
    if "content_hash" not in columns:
        cur.execute("ALTER TABLE image ADD COLUMN content_hash TEXT")


def _face_box(face):
    box = tuple(face[column] for column in ("bbox_x", "bbox_y", "bbox_w", "bbox_h"))
    if all(isinstance(value, (int, float)) and math.isfinite(value) for value in box):
        if box[2] > 0 and box[3] > 0:
            return box
    return None


def _manual_pair_compatible(manual, automatic):
    """Keep a distinct explicit review, assignment, or custom label."""
    if automatic["review_status"] != manual["review_status"]:
        return False
    if manual["person_id"] == automatic["person_id"] and manual["label"] == automatic["label"]:
        return True
    has_default_label = automatic["label"] in (
        None, f'Cluster {automatic["cluster_id"]}', "Neue Gesichtsgruppe",
    )
    return has_default_label and automatic["person_id"] in (None, manual["person_id"])


def _face_has_embedding_space(cur) -> bool:
    """Return whether the face table already records embedding spaces."""
    return any(row[1] == "embedding_space" for row in cur.execute("PRAGMA table_info(face)").fetchall())


def _merge_duplicate_image_faces(cur, canonical_id, duplicate_id):
    """Keep distinct or conflicting face records when collapsing image aliases."""
    faces = cur.execute(
        """SELECT f.id, f.image_id, f.bbox_x, f.bbox_y, f.bbox_w, f.bbox_h,
                  f.review_status, f.is_manual, f.embedding, c.id AS cluster_id, c.person_id, c.label
           FROM face f LEFT JOIN cluster c ON c.id = f.cluster_id
           WHERE f.image_id IN (?, ?) ORDER BY f.id""",
        (canonical_id, duplicate_id),
    ).fetchall()
    canonical_by_box = {}
    alias_by_box = {}
    for face in faces:
        box = _face_box(face)
        if box is not None:
            by_box = canonical_by_box if face["image_id"] == canonical_id else alias_by_box
            by_box.setdefault(box, []).append(face)

    default_annotation = (FACE_REVIEW_STATUS_ACTIVE, None, None)
    paired = set()
    has_manual_face = any(face["is_manual"] for face in faces)
    for face in faces:
        if face["image_id"] != duplicate_id:
            continue
        box = _face_box(face)
        matches = canonical_by_box.get(box, ())
        if has_manual_face and box is not None and not matches and len(alias_by_box[box]) == 1:
            # Different boxes may describe the same face. Only coalesce
            # manual/automatic pairs with a unique match in both directions.
            matches = [
                candidate for other_box, candidates in canonical_by_box.items()
                if face_boxes_overlap(box, other_box, minimum_iou=0.55)
                for candidate in candidates
            ]
            if len(matches) == 1:
                candidate = matches[0]
                reverse_matches = sum(
                    len(incoming) for alias_box, incoming in alias_by_box.items()
                    if face_boxes_overlap(_face_box(candidate), alias_box, minimum_iou=0.55)
                )
                if reverse_matches != 1 or candidate["is_manual"] == face["is_manual"]:
                    matches = ()
        if len(matches) == 1 and matches[0]["id"] not in paired:
            canonical = matches[0]
            existing = (canonical["review_status"], canonical["person_id"], canonical["label"])
            incoming = (face["review_status"], face["person_id"], face["label"])
            compatible = existing == incoming or default_annotation in (existing, incoming)
            if canonical["is_manual"] != face["is_manual"]:
                manual, automatic = (canonical, face) if canonical["is_manual"] else (face, canonical)
                compatible = _manual_pair_compatible(manual, automatic)
            if compatible:
                if face["is_manual"] and not canonical["is_manual"]:
                    # Keep the manual id (and its associated crop) and exact
                    # user-selected geometry when its automatic counterpart matched.
                    cur.execute("DELETE FROM face WHERE id = ?", (canonical["id"],))
                    cur.execute("UPDATE face SET image_id = ? WHERE id = ?", (canonical_id, face["id"]))
                    paired.add(canonical["id"])
                    continue
                if not canonical["is_manual"] and existing == default_annotation and incoming != existing:
                    cur.execute(
                        "UPDATE face SET cluster_id = ?, review_status = ? WHERE id = ?",
                        (face["cluster_id"], face["review_status"], canonical["id"]),
                    )
                if not canonical["is_manual"] and canonical["embedding"] is None and face["embedding"] is not None:
                    if _face_has_embedding_space(cur):
                        cur.execute(
                            """UPDATE face SET embedding = ?,
                                      embedding_space = (SELECT embedding_space FROM face WHERE id = ?)
                               WHERE id = ?""",
                            (face["embedding"], face["id"], canonical["id"]),
                        )
                    else:
                        cur.execute(
                            "UPDATE face SET embedding = ? WHERE id = ?",
                            (face["embedding"], canonical["id"]),
                        )
                paired.add(canonical["id"])
                cur.execute("DELETE FROM face WHERE id = ?", (face["id"],))
                continue
        cur.execute("UPDATE face SET image_id = ? WHERE id = ?", (canonical_id, face["id"]))


def _merge_duplicate_image_metadata(cur, canonical_id, duplicate_id):
    rows = cur.execute(
        """SELECT id, latitude, longitude, captured_at, captured_at_utc, capture_time_source, metadata_scanned_at,
                  raw_width, raw_height, exif_orientation
           FROM image WHERE id IN (?, ?)""",
        (canonical_id, duplicate_id),
    ).fetchall()
    by_id = {row["id"]: row for row in rows}
    canonical, duplicate = by_id[canonical_id], by_id[duplicate_id]
    latitude, longitude = canonical["latitude"], canonical["longitude"]
    if (latitude is None or longitude is None) and (
        duplicate["latitude"] is not None and duplicate["longitude"] is not None
    ):
        latitude, longitude = duplicate["latitude"], duplicate["longitude"]
    captured_at = canonical["captured_at"] or duplicate["captured_at"]
    timing = canonical
    if (captured_at == duplicate["captured_at"] and
            (canonical["captured_at"] is None or canonical["capture_time_source"] in (None, "unavailable") or
             canonical["captured_at_utc"] is None and duplicate["captured_at_utc"] is not None)):
        timing = duplicate
    scanned_at = canonical["metadata_scanned_at"]
    if scanned_at in (None, "missing") and duplicate["metadata_scanned_at"] not in (None, "missing"):
        scanned_at = duplicate["metadata_scanned_at"]
    geometry_columns = ("raw_width", "raw_height", "exif_orientation")
    geometry = tuple(canonical[column] for column in geometry_columns)
    if any(value is None for value in geometry):
        duplicate_geometry = tuple(duplicate[column] for column in geometry_columns)
        if all(value is not None for value in duplicate_geometry):
            geometry = duplicate_geometry
    cur.execute(
        """UPDATE image SET latitude = ?, longitude = ?, captured_at = ?, captured_at_utc = ?,
                            capture_time_source = ?, metadata_scanned_at = ?,
                            raw_width = ?, raw_height = ?, exif_orientation = ?
           WHERE id = ?""",
        (latitude, longitude, captured_at, timing["captured_at_utc"], timing["capture_time_source"],
         scanned_at, *geometry, canonical_id),
    )


def _merge_duplicate_album_photos(cur, canonical_id, duplicate_id):
    cur.execute(
        """INSERT INTO album_photo (album_id, image_id, position)
           SELECT album_id, ?, position FROM album_photo WHERE image_id = ?
           ON CONFLICT (album_id, image_id) DO UPDATE
           SET position = MIN(album_photo.position, excluded.position)""",
        (canonical_id, duplicate_id),
    )
    cur.execute(
        "UPDATE album SET cover_image_id = ? WHERE cover_image_id = ?",
        (canonical_id, duplicate_id),
    )


def _merge_duplicate_favorites(cur, canonical_id, duplicate_id):
    cur.execute(
        """INSERT INTO image_favorite (image_id, favorited_at)
           SELECT ?, favorited_at FROM image_favorite WHERE image_id = ?
           ON CONFLICT (image_id) DO UPDATE
           SET favorited_at = MIN(image_favorite.favorited_at, excluded.favorited_at)""",
        (canonical_id, duplicate_id),
    )


def _migrate_image_locations(conn, *, scan_sources: bool):
    """Migrate legacy image paths and merge duplicate content.

    Args:
        conn: SQLite connection to migrate.
        scan_sources: Whether to backfill metadata from original files.
    """
    cur = conn.cursor()
    _ensure_content_hash_column(cur)
    _create_image_location_table(cur)
    location_columns = {
        row["name"] for row in cur.execute("PRAGMA table_info(image_location)").fetchall()
    }
    if "created_at" not in location_columns:
        cur.execute("ALTER TABLE image_location ADD COLUMN created_at TEXT")
    if "file_size" not in location_columns:
        cur.execute("ALTER TABLE image_location ADD COLUMN file_size INTEGER")
    if "modified_at_ns" not in location_columns:
        cur.execute("ALTER TABLE image_location ADD COLUMN modified_at_ns INTEGER")
    for name in ("file_device", "file_inode", "file_changed_at_ns"):
        if name not in location_columns:
            cur.execute(f"ALTER TABLE image_location ADD COLUMN {name} INTEGER")
    if "content_hash" not in location_columns:
        cur.execute("ALTER TABLE image_location ADD COLUMN content_hash TEXT")
    if "person_name_suffix" not in location_columns:
        # The exact person block Face Manager appended at the last rename.
        cur.execute("ALTER TABLE image_location ADD COLUMN person_name_suffix TEXT")
    if {"search_filename_key", "search_path_key"} <= location_columns:
        # Copied rows get their search keys too; a library below version 4 gets them from migration 4.
        register_search_key_functions(conn)
        cur.execute(
            """
            INSERT OR IGNORE INTO image_location(
                image_id, path, directory, filename, created_at, search_filename_key, search_path_key
            )
            SELECT id, path, directory, filename, NULL, photo_search_key(filename), path_search_key(path)
            FROM image
            """
        )
    else:
        cur.execute(
            """
            INSERT OR IGNORE INTO image_location(
                image_id, path, directory, filename, created_at
            )
            SELECT id, path, directory, filename, NULL FROM image
            """
        )

    # A current unique index already rules out duplicate hashes unless we add new ones.
    if not scan_sources:
        index = cur.execute(
            "SELECT sql FROM sqlite_master "
            "WHERE type = 'index' AND tbl_name = 'image' AND name = 'idx_image_content_hash'"
        ).fetchone()
        if index is not None and " ".join(index["sql"].split()) == _IMAGE_CONTENT_HASH_INDEX_SQL:
            return

    # Backfilling file hashes may reveal duplicates even when the index is current.
    cur.execute("DROP INDEX IF EXISTS idx_image_content_hash")
    if scan_sources:
        unhashed = cur.execute(
            "SELECT id, path FROM image WHERE content_hash IS NULL"
        ).fetchall()
        for row in unhashed:
            if not os.path.isfile(row["path"]):
                continue
            try:
                content_hash = calculate_file_hash(row["path"])
            except OSError:
                continue
            cur.execute(
                "UPDATE image SET content_hash = ? WHERE id = ?",
                (content_hash, row["id"]),
            )

    duplicate_hashes = cur.execute(
        """
        SELECT content_hash
        FROM image
        WHERE content_hash IS NOT NULL
        GROUP BY content_hash
        HAVING COUNT(*) > 1
        """
    ).fetchall()
    for row in duplicate_hashes:
        image_ids = [
            image_row["id"]
            for image_row in cur.execute(
                """
                SELECT id
                FROM image
                WHERE content_hash = ?
                ORDER BY processed_at IS NULL, id
                """,
                (row["content_hash"],),
            ).fetchall()
        ]
        canonical_id, duplicate_ids = image_ids[0], image_ids[1:]
        for duplicate_id in duplicate_ids:
            _merge_duplicate_image_faces(cur, canonical_id, duplicate_id)
            _merge_duplicate_image_metadata(cur, canonical_id, duplicate_id)
            _merge_duplicate_album_photos(cur, canonical_id, duplicate_id)
            _merge_duplicate_favorites(cur, canonical_id, duplicate_id)
            cur.execute(
                "UPDATE image_location SET image_id = ? WHERE image_id = ?",
                (canonical_id, duplicate_id),
            )
            cur.execute("DELETE FROM image WHERE id = ?", (duplicate_id,))

    cur.execute(_IMAGE_CONTENT_HASH_INDEX_SQL)

    if scan_sources:
        missing_created_at = cur.execute(
            "SELECT id, path FROM image_location WHERE created_at IS NULL"
        ).fetchall()
        for row in missing_created_at:
            cur.execute(
                "UPDATE image_location SET created_at = ? WHERE id = ?",
                (get_file_created_at(row["path"]), row["id"]),
            )


def _create_face_table(cur, table_name="face"):
    """Create a face table.

    Args:
        cur: SQLite cursor executing schema statements.
        table_name: Table name used for normal creation or migration.
    """
    cur.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {table_name} (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            image_id INTEGER NOT NULL,
            bbox_x REAL,
            bbox_y REAL,
            bbox_w REAL,
            bbox_h REAL,
            cluster_id INTEGER,
            review_status TEXT NOT NULL DEFAULT '{FACE_REVIEW_STATUS_ACTIVE}',
            embedding BLOB,
            comparison_quality TEXT,
            is_manual INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY(image_id) REFERENCES image(id) ON DELETE CASCADE,
            FOREIGN KEY(cluster_id) REFERENCES cluster(id)
        )
        """
    )


def _ensure_face_review_columns(cur):
    """Ensure the face review lifecycle columns exist and contain valid values."""
    columns = {
        row["name"]
        for row in cur.execute("PRAGMA table_info(face)").fetchall()
    }
    if "review_status" not in columns:
        cur.execute(
            f"""
            ALTER TABLE face
            ADD COLUMN review_status TEXT NOT NULL DEFAULT '{FACE_REVIEW_STATUS_ACTIVE}'
            """
        )
    if "is_manual" not in columns:
        cur.execute("ALTER TABLE face ADD COLUMN is_manual INTEGER NOT NULL DEFAULT 0")
    if "comparison_quality" not in columns:
        cur.execute("ALTER TABLE face ADD COLUMN comparison_quality TEXT")
    placeholders = ",".join("?" for _ in VALID_FACE_REVIEW_STATUSES)
    cur.execute(
        f"""
        UPDATE face
        SET review_status = ?
        WHERE review_status IS NULL
           OR TRIM(review_status) = ''
           OR review_status NOT IN ({placeholders})
        """,
        (FACE_REVIEW_STATUS_ACTIVE, *sorted(VALID_FACE_REVIEW_STATUSES)),
    )


def create_import_job_table(cur):
    """Create and migrate the durable import queue table.

    Args:
        cur: SQLite cursor executing schema statements.
    """
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS import_job (
            id TEXT PRIMARY KEY,
            folder_path TEXT NOT NULL,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL,
            started_at TEXT,
            finished_at TEXT,
            total_images INTEGER NOT NULL DEFAULT 0,
            hashed_images INTEGER NOT NULL DEFAULT 0,
            processed_images INTEGER NOT NULL DEFAULT 0,
            unavailable_images INTEGER NOT NULL DEFAULT 0,
            unreadable_images INTEGER NOT NULL DEFAULT 0,
            total_faces INTEGER NOT NULL DEFAULT 0,
            processed_faces INTEGER NOT NULL DEFAULT 0,
            stage TEXT,
            stage_started_at TEXT,
            stage_current INTEGER NOT NULL DEFAULT 0,
            stage_total INTEGER NOT NULL DEFAULT 0,
            current_file TEXT,
            last_error TEXT,
            issue_report TEXT NOT NULL DEFAULT '{}',
            retry_paths TEXT NOT NULL DEFAULT '[]',
            queue_order INTEGER NOT NULL
        )
        """
    )
    columns = {
        row["name"]
        for row in cur.execute("PRAGMA table_info(import_job)").fetchall()
    }
    additions = {
        "stage": "TEXT",
        "stage_started_at": "TEXT",
        "stage_current": "INTEGER NOT NULL DEFAULT 0",
        "stage_total": "INTEGER NOT NULL DEFAULT 0",
        "current_file": "TEXT",
        "hashed_images": "INTEGER NOT NULL DEFAULT 0",
        "unavailable_images": "INTEGER NOT NULL DEFAULT 0",
        "unreadable_images": "INTEGER NOT NULL DEFAULT 0",
        "issue_report": "TEXT NOT NULL DEFAULT '{}'",
        "retry_paths": "TEXT NOT NULL DEFAULT '[]'",
    }
    for column, definition in additions.items():
        if column not in columns:
            cur.execute(
                f"ALTER TABLE import_job ADD COLUMN {column} {definition}"
            )
    cur.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_import_job_queue_order
        ON import_job(queue_order)
        """
    )


def create_import_review_tables(cur):
    """Keep photo provenance when a completed import is removed from history."""
    cur.execute("""
        CREATE TABLE IF NOT EXISTS import_review_run (
            job_id TEXT PRIMARY KEY REFERENCES import_job(id) ON DELETE CASCADE,
            ready INTEGER NOT NULL DEFAULT 0
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS import_photo (
            image_id INTEGER PRIMARY KEY REFERENCES image(id) ON DELETE CASCADE,
            job_id TEXT NOT NULL
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_import_photo_job ON import_photo(job_id)")


def _create_app_settings_table(cur):
    """Create the key-value application settings table when missing."""
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )


def _create_recluster_dirty_person_table(cur):
    """Track which persons still need their subclusters rebuilt.

    Rows are written in the same transaction as the assignment change, so the
    scope can never drift from the data. ``person_id = -1`` is the sentinel for
    the pool of faces that belong to no person yet.
    """
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS recluster_dirty_person (
            person_id INTEGER PRIMARY KEY
        )
        """
    )


def _create_person_suggestion_generation(cur):
    """Invalidate proposal snapshots in the same transaction as evidence changes."""
    columns = {row["name"] for row in cur.execute("PRAGMA table_info(cluster_person_suggestion)")}
    capture_evidence_migration = "independent_capture_count" not in columns
    for name, kind in (
        ("generation", "INTEGER"),
        ("snapshot_token", "TEXT"),
        ("eligible_face_ids", "TEXT"),
        ("reference_face_ids", "TEXT"),
        ("proposal_kind", "TEXT"),
        ("independent_capture_count", "INTEGER"),
    ):
        if name not in columns:
            cur.execute(f"ALTER TABLE cluster_person_suggestion ADD COLUMN {name} {kind}")

    cur.execute(
        """CREATE TABLE IF NOT EXISTS person_suggestion_state (
               id INTEGER PRIMARY KEY CHECK (id = 1),
               generation INTEGER NOT NULL,
               processed_generation INTEGER NOT NULL
           )"""
    )
    cur.execute("INSERT OR IGNORE INTO person_suggestion_state VALUES (1, 1, 0)")
    cur.execute(
        """CREATE TABLE IF NOT EXISTS person_suggestion_append_state (
               id INTEGER PRIMARY KEY CHECK (id = 1),
               generation INTEGER NOT NULL
           )"""
    )
    cur.execute("INSERT OR IGNORE INTO person_suggestion_append_state VALUES (1, 0)")
    cur.execute(
        """CREATE TABLE IF NOT EXISTS person_suggestion_review_state (
               id INTEGER PRIMARY KEY CHECK (id = 1),
               generation INTEGER NOT NULL,
               processed_generation INTEGER NOT NULL
           )"""
    )
    cur.execute("INSERT OR IGNORE INTO person_suggestion_review_state VALUES (1, 0, 0)")
    cur.execute(
        """CREATE TABLE IF NOT EXISTS person_suggestion_review_cluster (
               cluster_id INTEGER PRIMARY KEY REFERENCES cluster(id) ON DELETE CASCADE,
               face_count INTEGER NOT NULL
           )"""
    )
    if capture_evidence_migration:
        cur.execute("DELETE FROM cluster_person_suggestion WHERE status = 'pending'")
        cur.execute("UPDATE person_suggestion_state SET generation = generation + 1 WHERE id = 1")
    settings_keys = """
        ('cluster_distance_threshold', 'cluster_person_anchor_threshold',
         'cluster_ambiguity_margin', 'cluster_support_ratio')
    """
    triggers = (
        ("face_insert", "AFTER INSERT ON face"),
        ("face_delete", "AFTER DELETE ON face"),
        ("face_update", """AFTER UPDATE OF image_id, cluster_id, review_status, embedding,
                            bbox_x, bbox_y, bbox_w, bbox_h ON face
                         WHEN OLD.image_id IS NOT NEW.image_id
                           OR OLD.cluster_id IS NOT NEW.cluster_id
                           OR OLD.review_status IS NOT NEW.review_status
                           OR OLD.embedding IS NOT NEW.embedding
                           OR OLD.bbox_x IS NOT NEW.bbox_x OR OLD.bbox_y IS NOT NEW.bbox_y
                           OR OLD.bbox_w IS NOT NEW.bbox_w OR OLD.bbox_h IS NOT NEW.bbox_h"""),
        ("cluster_person", """AFTER UPDATE OF person_id ON cluster
                               WHEN OLD.person_id IS NOT NEW.person_id"""),
        ("person_insert", "AFTER INSERT ON person"),
        ("person_rename", """AFTER UPDATE OF name ON person
                              WHEN OLD.name IS NOT NEW.name"""),
        ("person_delete", "AFTER DELETE ON person"),
        ("face_comparison_quality", """AFTER UPDATE OF comparison_quality ON face
                                        WHEN OLD.comparison_quality IS NOT NEW.comparison_quality"""),
        ("image_capture_evidence", """AFTER UPDATE OF content_hash, visual_hash, captured_at,
                                      captured_at_utc, capture_time_source, directory ON image
                                      WHEN OLD.content_hash IS NOT NEW.content_hash
                                        OR OLD.visual_hash IS NOT NEW.visual_hash
                                        OR OLD.captured_at IS NOT NEW.captured_at
                                        OR OLD.captured_at_utc IS NOT NEW.captured_at_utc
                                        OR OLD.capture_time_source IS NOT NEW.capture_time_source
                                        OR OLD.directory IS NOT NEW.directory"""),
        ("image_review_filename", """AFTER UPDATE OF filename ON image
                                      WHEN OLD.filename IS NOT NEW.filename AND EXISTS (
                                          SELECT 1 FROM face f JOIN cluster c ON c.id = f.cluster_id
                                          WHERE f.image_id = NEW.id AND f.review_status = 'active'
                                            AND c.person_id IS NOT NULL
                                      )"""),
        ("settings_insert", f"AFTER INSERT ON app_settings WHEN NEW.key IN {settings_keys}"),
        ("settings_delete", f"AFTER DELETE ON app_settings WHEN OLD.key IN {settings_keys}"),
        ("settings_update", f"""AFTER UPDATE OF key, value ON app_settings
                                WHEN (OLD.key IN {settings_keys} OR NEW.key IN {settings_keys})
                                 AND (OLD.key IS NOT NEW.key OR OLD.value IS NOT NEW.value)"""),
    )
    for name, condition in triggers:
        cur.execute(
            f"""CREATE TRIGGER IF NOT EXISTS person_suggestion_{name} {condition}
                BEGIN UPDATE person_suggestion_state
                    SET generation = generation + 1 WHERE id = 1;
                END"""
        )


def _migrate_legacy_faces(conn):
    """Migrate face rows that referenced image paths directly.

    Args:
        conn: SQLite connection to migrate.
    """
    cur = conn.cursor()
    columns = {row["name"] for row in cur.execute("PRAGMA table_info(face)").fetchall()}
    if "image_path" not in columns or "image_id" in columns:
        return

    paths = cur.execute("SELECT DISTINCT image_path FROM face").fetchall()
    for row in paths:
        path, directory, filename = _split_image_path(row["image_path"])
        cur.execute(
            """
            INSERT OR IGNORE INTO image(path, directory, filename, processed_at)
            VALUES (?, ?, ?, CURRENT_TIMESTAMP)
            """,
            (path, directory, filename),
        )

    _create_face_table(cur, "face_migrated")
    cur.execute(
        """
        INSERT INTO face_migrated(
            id, image_id, bbox_x, bbox_y, bbox_w, bbox_h, cluster_id, review_status, embedding
        )
        SELECT
            f.id, i.id, f.bbox_x, f.bbox_y, f.bbox_w, f.bbox_h,
            f.cluster_id, ?, f.embedding
        FROM face f
        JOIN image i ON i.path = f.image_path
        """,
        (FACE_REVIEW_STATUS_ACTIVE,),
    )
    cur.execute("DROP TABLE face")
    cur.execute("ALTER TABLE face_migrated RENAME TO face")


def _initialize_schema(conn, *, scan_sources: bool):
    """Create and migrate the application database schema on one connection."""
    cur = conn.cursor()

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS person (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS cluster (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            label TEXT,
            person_id INTEGER,
            FOREIGN KEY(person_id) REFERENCES person(id)
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS cluster_person_suggestion (
            cluster_id INTEGER PRIMARY KEY,
            person_id INTEGER NOT NULL,
            confidence REAL NOT NULL,
            best_distance REAL NOT NULL,
            runner_up_margin REAL NOT NULL,
            support_count INTEGER NOT NULL,
            face_count INTEGER NOT NULL,
            support_ratio REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK(status IN ('pending', 'dismissed')),
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(cluster_id) REFERENCES cluster(id) ON DELETE CASCADE,
            FOREIGN KEY(person_id) REFERENCES person(id) ON DELETE CASCADE
        )
        """
    )
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS cluster_review_suggestion (
            cluster_id INTEGER PRIMARY KEY,
            review_status TEXT NOT NULL
                CHECK(review_status IN ('unknown_person', 'not_face')),
            confidence REAL NOT NULL,
            best_distance REAL NOT NULL,
            support_count INTEGER NOT NULL,
            face_count INTEGER NOT NULL,
            support_ratio REAL NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK(status IN ('pending', 'dismissed')),
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(cluster_id) REFERENCES cluster(id) ON DELETE CASCADE
        )
        """
    )
    _create_image_table(cur)
    image_columns = {row["name"] for row in cur.execute("PRAGMA table_info(image)")}
    for name, column_type in (
        ("latitude", "REAL"),
        ("longitude", "REAL"),
        ("captured_at", "TEXT"),
        ("captured_at_utc", "TEXT"),
        ("capture_time_source", "TEXT"),
        ("metadata_scanned_at", "TEXT"),
        ("raw_width", "INTEGER"),
        ("raw_height", "INTEGER"),
        ("exif_orientation", "INTEGER"),
        ("visual_hash", "TEXT"),
    ):
        if name not in image_columns:
            cur.execute(f"ALTER TABLE image ADD COLUMN {name} {column_type}")

    face_exists = cur.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'face'"
    ).fetchone()
    if face_exists:
        _migrate_legacy_faces(conn)
    else:
        _create_face_table(cur)
    _ensure_face_review_columns(cur)

    _create_album_tables(cur)
    _create_favorite_table(cur)
    _migrate_image_locations(conn, scan_sources=scan_sources)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS photo_data_backfill_retry (
            location_id INTEGER PRIMARY KEY,
            reason TEXT NOT NULL,
            retry_after INTEGER NOT NULL,
            FOREIGN KEY(location_id) REFERENCES image_location(id) ON DELETE CASCADE
        )
    """)
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS image_rename_intent (
            location_id INTEGER PRIMARY KEY,
            image_id INTEGER NOT NULL,
            source_path TEXT NOT NULL,
            target_path TEXT NOT NULL,
            staging_path TEXT NOT NULL,
            file_identity TEXT NOT NULL,
            source_hash TEXT,
            proof BLOB NOT NULL
        )
        """
    )
    intent_columns = {row["name"] for row in cur.execute("PRAGMA table_info(image_rename_intent)")}
    if "source_hash" not in intent_columns:
        cur.execute("ALTER TABLE image_rename_intent ADD COLUMN source_hash TEXT")
    if "person_name_suffix" not in intent_columns:
        # Lets recovery of an interrupted rename keep the appended person block.
        cur.execute("ALTER TABLE image_rename_intent ADD COLUMN person_name_suffix TEXT")
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS image_rename_quarantine (
            id INTEGER PRIMARY KEY,
            location_id INTEGER NOT NULL,
            image_id INTEGER NOT NULL,
            source_path TEXT NOT NULL,
            target_path TEXT NOT NULL,
            staging_path TEXT NOT NULL,
            file_identity TEXT NOT NULL,
            source_hash TEXT,
            proof BLOB NOT NULL,
            quarantined_at TEXT NOT NULL
        )
        """
    )
    create_import_job_table(cur)
    create_import_review_tables(cur)
    create_import_source_tables(cur)
    _create_app_settings_table(cur)
    _create_recluster_dirty_person_table(cur)
    _create_person_suggestion_generation(cur)

    cur.execute("CREATE INDEX IF NOT EXISTS idx_image_directory ON image(directory)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_image_visual_hash ON image(visual_hash) WHERE visual_hash IS NOT NULL")
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_image_geo_date "
        "ON image(latitude, longitude, captured_at) "
        "WHERE latitude IS NOT NULL AND longitude IS NOT NULL"
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_image_metadata_pending "
        "ON image(id) WHERE metadata_scanned_at IS NULL"
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_image_timing_pending "
        "ON image(id) WHERE capture_time_source IS NULL AND latitude IS NOT NULL AND longitude IS NOT NULL"
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_image_capture_date "
        "ON image(captured_at) WHERE captured_at IS NOT NULL"
    )
    cur.execute("CREATE INDEX IF NOT EXISTS idx_image_capture_utc_day "
                "ON image(substr(captured_at_utc, 1, 10)) WHERE captured_at_utc IS NOT NULL")
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_image_location_image_id "
        "ON image_location(image_id)"
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_image_location_directory "
        "ON image_location(directory)"
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_image_location_image_path "
        "ON image_location(image_id, path)"
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_image_location_content_hash "
        "ON image_location(content_hash) WHERE content_hash IS NOT NULL"
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_image_location_created_at "
        "ON image_location(created_at)"
    )
    cur.execute("CREATE INDEX IF NOT EXISTS idx_face_image_id ON face(image_id)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_face_cluster_id ON face(cluster_id)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_cluster_person_id ON cluster(person_id)")
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_cluster_person_suggestion_person "
        "ON cluster_person_suggestion(person_id, status, confidence DESC)"
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_cluster_review_suggestion_status "
        "ON cluster_review_suggestion(review_status, status, confidence DESC)"
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_face_review_status ON face(review_status)"
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_face_review_cluster "
        "ON face(review_status, cluster_id)"
    )
    _repair_cluster_integrity(cur)
    _ensure_person_name_indexes(cur)
    _ensure_person_name_part_columns(cur)
    sync_person_name_parts(cur)

    from ..services.assignment_review_metadata import initialize_assignment_review_metadata
    from ..services.assignment_review_worker import initialize_assignment_review_worker
    from ..services.face_action_history import initialize_face_action_history
    from ..services.face_calibration import initialize_face_calibration

    initialize_assignment_review_metadata(cur)
    initialize_face_calibration(cur)
    initialize_assignment_review_worker(cur)
    initialize_face_action_history(cur)
    initialize_photo_index_changes(conn)
    conn.commit()
    # This repair snapshots the last committed library from a separate
    # connection before writing. It must run outside the schema transaction.
    from ..services.archive_repair import initialize_archive_repair

    initialize_archive_repair(conn)


def _snapshot_before_migration(conn, from_version: int) -> None:
    """Keep a copy of an existing library before any step can transform it."""
    try:
        path = snapshot_before_migration(conn, Path(DB_PATH).parent, from_version, SCHEMA_VERSION)
    except sqlite3.DatabaseError as exc:
        if _is_recoverable_database_error(exc):
            # A damaged file follows the established corruption recovery.
            raise
        raise PreMigrationBackupError(_PRE_MIGRATION_BACKUP_FAILED) from exc
    except OSError as exc:
        raise PreMigrationBackupError(_PRE_MIGRATION_BACKUP_FAILED) from exc
    logger.info("Saved library version %s before migration to %s", from_version, path)


_PRE_MIGRATION_BACKUP_FAILED = (
    "Die Bibliothek konnte vor der Aktualisierung nicht gesichert werden und wurde nicht verändert. "
    "Prüfe den freien Speicherplatz und starte Face Manager erneut."
)


def _initialize_versioned_schema(conn, *, scan_sources: bool):
    """Refuse newer libraries, save older ones, then run baseline and steps."""
    version = read_schema_version(conn)
    if version > SCHEMA_VERSION:
        raise LibraryNewerThanAppError(version, SCHEMA_VERSION)
    if version < SCHEMA_VERSION and has_library_tables(conn):
        _snapshot_before_migration(conn, version)
    # The baseline is idempotent and also repairs integrity at every start.
    _initialize_schema(conn, scan_sources=scan_sources)
    mark_baseline(conn)
    apply_migrations(conn)
    # Rows written by raw SQL that skipped the keys stay searchable through the
    # query fallback; this restores their fast path at the next start.
    repair_missing_search_keys(conn)


def repair_missing_search_keys(conn) -> int:
    """Fill photo search keys that a writer left NULL and return how many rows changed."""
    if conn.execute(
        "SELECT 1 FROM image_location WHERE search_filename_key IS NULL OR search_path_key IS NULL LIMIT 1"
    ).fetchone() is None:
        return 0
    try:
        changed = backfill_search_keys(conn)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return changed


def count_embedding_space_mismatches(conn, space: str) -> int:
    """Count stored embeddings that were not created in the given space."""
    return conn.execute(
        "SELECT COUNT(*) FROM face WHERE embedding_space IS NOT ? AND embedding IS NOT NULL",
        (space,),
    ).fetchone()[0]


def init_db(*, recover: bool = True, scan_sources: bool = True):
    """Create and migrate the application database schema.

    Raises:
        LibraryNewerThanAppError: The library was saved by a newer app version.
        PreMigrationBackupError: A required pre-migration copy could not be saved.
    """
    conn = None
    try:
        conn = _open_connection()
        _initialize_versioned_schema(conn, scan_sources=scan_sources)
    except sqlite3.DatabaseError as exc:
        if conn is not None:
            conn.close()
            conn = None
        if not recover or not _is_recoverable_database_error(exc):
            raise
        recover_database(exc, "database initialization")
        conn = _open_connection()
        _initialize_versioned_schema(conn, scan_sources=scan_sources)
    finally:
        if conn is not None:
            conn.close()
