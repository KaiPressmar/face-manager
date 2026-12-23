"""Versioned library migrations above the version 1 schema baseline.

``PRAGMA user_version`` records the newest step a library has completed.
Version 1 means that ``schema._initialize_schema`` has run. That baseline stays
idempotent and runs at every start, together with its integrity repairs. Each
step listed here runs once, in its own transaction, and raises the version in
the same commit.
"""

from __future__ import annotations

import logging
import os
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from ..services.search_keys import location_search_keys

logger = logging.getLogger("face_manager.db.migrations")

# Photo changes that person suggestions depend on. As in capture_evidence, a
# capture time marked conflicting or unavailable counts as none, so a metadata
# retry that only relabels a missing time does not start a new suggestion pass.
_EFFECTIVE_CAPTURE = (
    "CASE WHEN {row}.capture_time_source IN ('conflict', 'unavailable') THEN NULL ELSE {row}.{column} END"
)
IMAGE_CAPTURE_EVIDENCE_TRIGGER = f"""AFTER UPDATE OF content_hash, visual_hash, captured_at,
                                      captured_at_utc, capture_time_source, directory ON image
                                      WHEN OLD.content_hash IS NOT NEW.content_hash
                                        OR OLD.visual_hash IS NOT NEW.visual_hash
                                        OR OLD.directory IS NOT NEW.directory
                                        OR ({_EFFECTIVE_CAPTURE.format(row="OLD", column="captured_at")})
                                           IS NOT ({_EFFECTIVE_CAPTURE.format(row="NEW", column="captured_at")})
                                        OR ({_EFFECTIVE_CAPTURE.format(row="OLD", column="captured_at_utc")})
                                           IS NOT ({_EFFECTIVE_CAPTURE.format(row="NEW", column="captured_at_utc")})"""

BASELINE_SCHEMA_VERSION = 1
LIBRARY_NEWER_THAN_APP = "library_newer_than_app"
PRE_MIGRATION_BACKUP_DIR = "pre-migration-backups"
PRE_MIGRATION_BACKUPS_KEPT = 3
_BACKUP_NAME = re.compile(r"database-v\d+-to-v\d+-(\d{8}-\d{6}-\d{6})\.sqlite")

# The space of every embedding written before the column existed. Face
# Manager only ever shipped the standard buffalo_l pack with this
# preprocessing, so legacy vectors belong to it. Keep this literal frozen:
# a later model or preprocessing change must not relabel old vectors.
LEGACY_EMBEDDING_SPACE = "det-5838f7fe0536+rec-4c06341c33c2+exif-upright-pillow-rgb-insightface-l2-f32le-512-v3"


class LibraryNewerThanAppError(RuntimeError):
    """The library was written by a newer Face Manager and must stay untouched."""

    reason = LIBRARY_NEWER_THAN_APP

    def __init__(self, library_version: int, supported_version: int):
        super().__init__(
            f"Library schema version {library_version} is newer than the supported version {supported_version}."
        )
        self.library_version = library_version
        self.supported_version = supported_version


class PreMigrationBackupError(RuntimeError):
    """The library could not be copied before an update, so it stays unchanged."""


@dataclass(frozen=True)
class Migration:
    """One numbered schema step above the baseline."""

    version: int
    description: str
    apply: Callable[[sqlite3.Connection], None]


def _add_face_embedding_space(conn: sqlite3.Connection) -> None:
    """Record the vector space of each stored face embedding."""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(face)").fetchall()}
    if "embedding_space" not in columns:
        conn.execute("ALTER TABLE face ADD COLUMN embedding_space TEXT")
    conn.execute(
        "UPDATE face SET embedding_space = ? WHERE embedding IS NOT NULL AND embedding_space IS NULL",
        (LEGACY_EMBEDDING_SPACE,),
    )


def _add_import_crash_tracking(conn: sqlite3.Connection) -> None:
    """Remember photos under analysis and how often analyzing them ended the app."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS import_inflight (
            id INTEGER PRIMARY KEY,
            path TEXT NOT NULL,
            job_id TEXT,
            started_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS import_crash (
            path TEXT PRIMARY KEY,
            crash_count INTEGER NOT NULL CHECK (crash_count > 0),
            last_crash_at TEXT NOT NULL
        )
        """
    )


SEARCH_KEY_BACKFILL_BATCH = 5000


def backfill_search_keys(conn: sqlite3.Connection, *, only_missing: bool = True) -> int:
    """Fill the photo search keys of ``image_location`` in id-ordered batches.

    The keys use the same normalization as the search query: the filename, and
    the path with backslashes replaced by ``/``. Returns the number of rows
    written. With ``only_missing`` false every row is recomputed.
    """
    condition = "AND (search_filename_key IS NULL OR search_path_key IS NULL)" if only_missing else ""
    last_id = 0
    written = 0
    while True:
        rows = conn.execute(
            f"SELECT id, path, filename FROM image_location WHERE id > ? {condition} ORDER BY id LIMIT ?",
            (last_id, SEARCH_KEY_BACKFILL_BATCH),
        ).fetchall()
        if not rows:
            return written
        conn.executemany(
            "UPDATE image_location SET search_filename_key = ?, search_path_key = ? WHERE id = ?",
            [(*location_search_keys(row[1], row[2]), row[0]) for row in rows],
        )
        last_id = rows[-1][0]
        written += len(rows)


def _add_photo_search_keys(conn: sqlite3.Connection) -> None:
    """Precompute the normalized filename and path keys that photo search compares."""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(image_location)").fetchall()}
    if not columns:
        return
    for name in ("search_filename_key", "search_path_key"):
        if name not in columns:
            conn.execute(f"ALTER TABLE image_location ADD COLUMN {name} TEXT")
    backfill_search_keys(conn)


def _add_person_batch_dismissals(conn: sqlite3.Connection) -> None:
    """Remember per face which person a batch suggestion was declined for.

    Keyed by face rather than group, so a decision survives regrouping.
    """
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS person_batch_dismissal (
            face_id INTEGER NOT NULL REFERENCES face(id) ON DELETE CASCADE,
            person_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
            dismissed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (face_id, person_id)
        ) WITHOUT ROWID
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_person_batch_dismissal_person ON person_batch_dismissal(person_id)")


def _add_deferred_review_state(conn: sqlite3.Connection) -> None:
    """Support short review writes and an exact undo of newly created persons.

    ``face_inbox_placement`` lists unnamed faces whose placement into an
    existing group runs after the write, outside the library lock. The
    excluded group is the one the person just took the face out of; it has no
    foreign key because groups come and go during regrouping.

    ``face_action_created_person`` remembers which person an undoable action
    created, so undoing it can remove the person again instead of leaving an
    empty profile.
    """
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS face_inbox_placement (
            face_id INTEGER PRIMARY KEY REFERENCES face(id) ON DELETE CASCADE,
            excluded_cluster_id INTEGER,
            queued_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS face_action_created_person (
            action_id TEXT NOT NULL REFERENCES face_action_history(id) ON DELETE CASCADE,
            person_id INTEGER NOT NULL,
            person_name TEXT NOT NULL,
            PRIMARY KEY (action_id, person_id)
        ) WITHOUT ROWID
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_face_person_rejection_person ON face_person_rejection(person_id)")
    conn.execute(
        """CREATE INDEX IF NOT EXISTS idx_face_assignment_metadata_trusted_person
           ON face_assignment_metadata(trusted_person_id)"""
    )


def _ignore_relabelled_missing_capture_times(conn: sqlite3.Connection) -> None:
    """Start a suggestion pass only when a photo's effective capture time changes."""
    conn.execute("DROP TRIGGER IF EXISTS person_suggestion_image_capture_evidence")
    conn.execute(
        f"""CREATE TRIGGER person_suggestion_image_capture_evidence {IMAGE_CAPTURE_EVIDENCE_TRIGGER}
            BEGIN UPDATE person_suggestion_state
                SET generation = generation + 1 WHERE id = 1;
            END"""
    )


# Raise the media revision whenever the bytes behind an existing face crop URL
# could change (see services/media_revision.py). Photo content, orientation and
# raw size count only when they replace a known value: crops of photos without
# them are never cached for long. New detections need no bump (fresh
# AUTOINCREMENT ids); deletions do, so a reused id can never meet a cached crop.
_MEDIA_REVISION_BUMP = "BEGIN UPDATE media_revision SET revision = revision + 1 WHERE id = 1; END"
MEDIA_REVISION_TRIGGERS = (
    (
        "media_revision_face_box",
        """AFTER UPDATE OF id, image_id, bbox_x, bbox_y, bbox_w, bbox_h ON face
                                   WHEN OLD.id IS NOT NEW.id OR OLD.image_id IS NOT NEW.image_id
                                     OR OLD.bbox_x IS NOT NEW.bbox_x OR OLD.bbox_y IS NOT NEW.bbox_y
                                     OR OLD.bbox_w IS NOT NEW.bbox_w OR OLD.bbox_h IS NOT NEW.bbox_h""",
    ),
    ("media_revision_face_delete", "AFTER DELETE ON face"),
    ("media_revision_manual_face", "AFTER INSERT ON face WHEN NEW.is_manual = 1"),
    (
        "media_revision_image",
        """AFTER UPDATE OF id, content_hash, exif_orientation, raw_width, raw_height ON image
                                WHEN OLD.id IS NOT NEW.id
                                  OR (OLD.content_hash IS NOT NULL AND OLD.content_hash IS NOT NEW.content_hash)
                                  OR (OLD.exif_orientation IS NOT NULL
                                      AND OLD.exif_orientation IS NOT NEW.exif_orientation)
                                  OR (OLD.raw_width IS NOT NULL AND OLD.raw_width IS NOT NEW.raw_width)
                                  OR (OLD.raw_height IS NOT NULL AND OLD.raw_height IS NOT NEW.raw_height)""",
    ),
)


def _add_media_revision(conn: sqlite3.Connection) -> None:
    """Count the changes that alter existing face crops, for browser caching."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS media_revision (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            revision INTEGER NOT NULL
        )
        """
    )
    conn.execute("INSERT OR IGNORE INTO media_revision(id, revision) VALUES (1, 1)")
    for name, condition in MEDIA_REVISION_TRIGGERS:
        conn.execute(f"DROP TRIGGER IF EXISTS {name}")
        conn.execute(f"CREATE TRIGGER {name} {condition} {_MEDIA_REVISION_BUMP}")


def _add_import_folder_exclusions(conn: sqlite3.Connection) -> None:
    columns = {row[1] for row in conn.execute("PRAGMA table_info(import_source)")}
    if "excluded_folders" not in columns:
        conn.execute("ALTER TABLE import_source ADD COLUMN excluded_folders TEXT NOT NULL DEFAULT '[]'")


def _add_catalog_visibility(conn: sqlite3.Connection) -> None:
    from ..services.catalog_visibility import visible_location_sql

    conn.execute("""
        CREATE TABLE IF NOT EXISTS catalog_hidden_branch (
            source_id TEXT NOT NULL REFERENCES import_source(id) ON DELETE CASCADE,
            path_key TEXT NOT NULL,
            relative_path TEXT NOT NULL,
            PRIMARY KEY (source_id, path_key)
        ) WITHOUT ROWID
    """)
    conn.execute(f"""
        CREATE VIEW IF NOT EXISTS catalog_image_location AS
        SELECT location.* FROM image_location location
        WHERE {visible_location_sql("location")}
    """)


def create_pending_face_analysis_schema(conn: sqlite3.Connection) -> None:
    """Keep local face analysis that could not run during photo import."""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(import_job)")}
    if "face_analysis_only" not in columns:
        conn.execute("ALTER TABLE import_job ADD COLUMN face_analysis_only INTEGER NOT NULL DEFAULT 0")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS pending_face_analysis (
            image_id INTEGER PRIMARY KEY REFERENCES image(id) ON DELETE CASCADE,
            job_id TEXT NOT NULL REFERENCES import_job(id) ON DELETE RESTRICT,
            content_hash TEXT NOT NULL,
            path TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_pending_face_analysis_job
        ON pending_face_analysis(job_id)
    """)


def _add_motion_media(conn: sqlite3.Connection) -> None:
    image_columns = {row[1] for row in conn.execute("PRAGMA table_info(image)")}
    if "media_type" not in image_columns:
        conn.execute(
            "ALTER TABLE image ADD COLUMN media_type TEXT NOT NULL DEFAULT 'photo' "
            "CHECK (media_type IN ('photo', 'video', 'animated_gif'))"
        )
    if "duration_ms" not in image_columns:
        conn.execute("ALTER TABLE image ADD COLUMN duration_ms INTEGER CHECK (duration_ms >= 0)")
    face_columns = {row[1] for row in conn.execute("PRAGMA table_info(face)")}
    if "video_time_ms" not in face_columns:
        conn.execute("ALTER TABLE face ADD COLUMN video_time_ms INTEGER CHECK (video_time_ms >= 0)")


def _add_album_suggestion_metadata(conn: sqlite3.Connection) -> None:
    columns = {row[1] for row in conn.execute("PRAGMA table_info(album)")}
    if "kind" not in columns:
        conn.execute("ALTER TABLE album ADD COLUMN kind TEXT CHECK (kind IN ('event', 'trip', 'vacation'))")
        conn.execute("UPDATE album SET kind = 'trip' WHERE journey IS NOT NULL")
    if "suggestion_id" not in columns:
        conn.execute("ALTER TABLE album ADD COLUMN suggestion_id TEXT")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS album_suggestion_id ON album(suggestion_id) WHERE suggestion_id IS NOT NULL"
    )


MIGRATIONS: tuple[Migration, ...] = (
    Migration(2, "Record the embedding space of stored faces", _add_face_embedding_space),
    Migration(3, "Track photos whose analysis ended the app", _add_import_crash_tracking),
    Migration(4, "Precompute photo search keys for filenames and folders", _add_photo_search_keys),
    Migration(5, "Remember declined per-face person batch suggestions", _add_person_batch_dismissals),
    Migration(6, "Defer unnamed face placement and remember persons created by an action", _add_deferred_review_state),
    Migration(
        7, "Ignore metadata retries that only relabel a missing capture time", _ignore_relabelled_missing_capture_times
    ),
    Migration(8, "Count changes to face crops so browsers can keep them", _add_media_revision),
    Migration(9, "Remember excluded subfolders of managed import sources", _add_import_folder_exclusions),
    Migration(10, "Remember which managed folder branches are hidden from the catalog", _add_catalog_visibility),
    Migration(11, "Keep imported photos awaiting face analysis", create_pending_face_analysis_schema),
    Migration(12, "Record video duration and the time of each detected face", _add_motion_media),
    Migration(13, "Keep album categories and suggestion links", _add_album_suggestion_metadata),
)
SCHEMA_VERSION = MIGRATIONS[-1].version if MIGRATIONS else BASELINE_SCHEMA_VERSION


def read_schema_version(conn: sqlite3.Connection) -> int:
    """Return the library's recorded schema version."""
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def has_library_tables(conn: sqlite3.Connection) -> bool:
    """Return whether the database already holds any application table."""
    return (
        conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' LIMIT 1").fetchone()
        is not None
    )


def _set_schema_version(conn: sqlite3.Connection, version: int) -> None:
    conn.execute(f"PRAGMA user_version = {int(version)}")


def mark_baseline(conn: sqlite3.Connection) -> None:
    """Record that the idempotent baseline schema has been initialized."""
    if read_schema_version(conn) < BASELINE_SCHEMA_VERSION:
        _set_schema_version(conn, BASELINE_SCHEMA_VERSION)


def apply_migrations(conn: sqlite3.Connection, migrations=None) -> int:
    """Apply pending steps in order and return the resulting version.

    A failing step rolls back its own changes and leaves the version at the
    last completed step.
    """
    steps = MIGRATIONS if migrations is None else migrations
    version = read_schema_version(conn)
    for migration in steps:
        if migration.version <= version:
            continue
        if conn.in_transaction:
            conn.commit()
        conn.execute("BEGIN IMMEDIATE")
        try:
            migration.apply(conn)
            _set_schema_version(conn, migration.version)
            conn.commit()
        except BaseException:
            conn.rollback()
            logger.exception("Library migration %s failed: %s", migration.version, migration.description)
            raise
        logger.info("Library migrated to version %s: %s", migration.version, migration.description)
        version = migration.version
    return version


def _sync_file(path: Path) -> None:
    with path.open("rb+") as stream:
        os.fsync(stream.fileno())


def _sync_directory(path: Path) -> None:
    if os.name == "nt":
        return
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _prune_pre_migration_backups(folder: Path, keep: int) -> None:
    dated = []
    for path in folder.iterdir():
        match = _BACKUP_NAME.fullmatch(path.name)
        if match is not None and path.is_file() and not path.is_symlink():
            dated.append((match.group(1), path.name, path))
    for _, _, path in sorted(dated, reverse=True)[keep:]:
        try:
            path.unlink()
        except OSError:
            logger.warning("Could not remove old pre-migration backup %s", path, exc_info=True)


def snapshot_before_migration(
    conn: sqlite3.Connection,
    data_root: Path,
    from_version: int,
    to_version: int,
) -> Path:
    """Write a consistent, durable copy of the library before it is migrated.

    The newest ``PRE_MIGRATION_BACKUPS_KEPT`` copies are kept.
    """
    folder = data_root / PRE_MIGRATION_BACKUP_DIR
    folder.mkdir(parents=True, exist_ok=True)
    if folder.is_symlink():
        raise OSError("The pre-migration backup directory must be local")
    for stale in folder.glob("*.partial"):
        stale.unlink(missing_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    target = folder / f"database-v{from_version}-to-v{to_version}-{stamp}.sqlite"
    partial = target.with_name(target.name + ".partial")
    try:
        with closing(sqlite3.connect(partial)) as backup:
            conn.backup(backup)
            backup.execute("PRAGMA journal_mode = DELETE")
            backup.commit()
        _sync_file(partial)
        os.replace(partial, target)
        _sync_directory(folder)
    finally:
        partial.unlink(missing_ok=True)
    _prune_pre_migration_backups(folder, PRE_MIGRATION_BACKUPS_KEPT)
    return target
