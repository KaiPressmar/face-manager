"""Repair explicit archive contradictions and review evidence from local backups."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
import tempfile
import threading
import time
from collections import OrderedDict, defaultdict
from contextlib import ExitStack, closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from ..db.schema import get_conn, normalize_person_name_key, person_name_sort_key
from .assignment_review_metadata import assignment_metadata_available
from .shared_sync_backup import _sync_directory
from .shared_sync_merge import _intersection_over_union
from .shared_sync_snapshot import _bbox, _geometry

logger = logging.getLogger("face_manager.archive_repair")
_ARCHIVED = ("unknown_person", "not_face")
_HASH = re.compile(r"[a-f0-9]{64}", re.IGNORECASE)
_MAX_BACKUPS = 8
_MAX_FACES = 200_000
_MAX_SELECTION = 200
_LINEAGE = "archive_repair_library_lineage"
_ASSIGNMENT_ORIGINS = {"manual": "manual", "accepted": "confirmed", "automatic": "automatic"}
_BACKUP_PATTERNS = {
    "update-backups": "database-*.sqlite",
    "shared-library-backups": "database-pre-share-*.sqlite",
    "restore-backups": "database-before-restore-*.sqlite",
    "repair-snapshots": "*.sqlite",
}
_FIELDS = """f.id AS face_id, f.image_id, f.cluster_id, f.review_status,
             f.bbox_x, f.bbox_y, f.bbox_w, f.bbox_h, c.label AS cluster_label,
             p.id AS person_id, p.name AS person_name, i.content_hash,
             i.raw_width, i.raw_height, i.exif_orientation"""
_JOIN = """FROM face f JOIN image i ON i.id = f.image_id
           LEFT JOIN cluster c ON c.id = f.cluster_id LEFT JOIN person p ON p.id = c.person_id"""


class _ArchiveEvidenceLimit(ValueError):
    """A source contains more faces than a bounded scan can inspect."""


@dataclass(slots=True)
class _ArchiveEvidence:
    row: dict
    restore_status: str
    photo_filename: str | None
    source_name: str
    source_stamp: int
    source_identity: tuple[int, ...]


@dataclass(slots=True)
class _ArchiveScan:
    evidence: list[_ArchiveEvidence] = field(default_factory=list)
    dismissed: list[_ArchiveEvidence] = field(default_factory=list)
    conflicts: list[dict] = field(default_factory=list)
    sources: list[tuple[int, Path, tuple[int, ...]]] = field(default_factory=list)
    backup_sources: list[dict] = field(default_factory=list)
    checked_backups: int = 0
    skipped_conflicts: int = 0
    scan_limited: bool = False
    generation: int | None = None
    lineage: str | None = None


def initialize_archive_repair(connection):
    """Journal before-state with the mutation and keep a stable snapshot lineage."""
    connection.execute("""
        CREATE TABLE IF NOT EXISTS archive_repair_batch (
            id TEXT PRIMARY KEY, kind TEXT NOT NULL, created_at TEXT NOT NULL,
            snapshot_name TEXT NOT NULL, faces_before TEXT NOT NULL, undone_at TEXT
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS archive_repair_watch (
            batch_id TEXT NOT NULL REFERENCES archive_repair_batch(id) ON DELETE CASCADE,
            face_id INTEGER NOT NULL, changed INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (batch_id, face_id)
        )
    """)
    connection.execute("CREATE INDEX IF NOT EXISTS idx_archive_repair_watch_face ON archive_repair_watch(face_id)")
    connection.execute("""
        CREATE TABLE IF NOT EXISTS archive_repair_dismissal (
            evidence_key TEXT PRIMARY KEY,
            created_at TEXT NOT NULL
        )
    """)
    connection.execute("""
        CREATE TRIGGER IF NOT EXISTS archive_repair_face_changed
        AFTER UPDATE OF image_id, cluster_id, review_status, bbox_x, bbox_y, bbox_w, bbox_h ON face
        WHEN OLD.image_id IS NOT NEW.image_id OR OLD.cluster_id IS NOT NEW.cluster_id
          OR OLD.review_status IS NOT NEW.review_status OR OLD.bbox_x IS NOT NEW.bbox_x
          OR OLD.bbox_y IS NOT NEW.bbox_y OR OLD.bbox_w IS NOT NEW.bbox_w OR OLD.bbox_h IS NOT NEW.bbox_h
        BEGIN UPDATE archive_repair_watch SET changed = 1 WHERE face_id = OLD.id; END
    """)
    connection.execute("""
        CREATE TRIGGER IF NOT EXISTS archive_repair_face_deleted AFTER DELETE ON face
        BEGIN UPDATE archive_repair_watch SET changed = 1 WHERE face_id = OLD.id; END
    """)
    if assignment_metadata_available(connection):
        for table in ("face_assignment_metadata", "face_person_rejection"):
            for event, faces in (
                ("INSERT", "NEW.face_id"),
                ("UPDATE", "OLD.face_id, NEW.face_id"),
                ("DELETE", "OLD.face_id"),
            ):
                connection.execute(f"""
                    CREATE TRIGGER IF NOT EXISTS archive_repair_{table}_{event.lower()}
                    AFTER {event} ON {table}
                    BEGIN
                        UPDATE archive_repair_watch SET changed = 1 WHERE face_id IN ({faces});
                    END
                """)
    connection.execute("INSERT OR IGNORE INTO app_settings(key, value) VALUES (?, ?)", (_LINEAGE, uuid4().hex))
    connection.commit()
    try:
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                f"SELECT {_FIELDS} {_JOIN} WHERE f.review_status IN (?, ?) AND p.id IS NOT NULL",
                _ARCHIVED,
            ).fetchall()
            if rows:
                _record_and_detach(connection, [(dict(row), row["review_status"]) for row in rows], "automatic")
    except (OSError, ValueError, sqlite3.Error):
        # The live library remains usable and the repair can safely retry at the next launch.
        logger.warning(
            "Archive integrity repair deferred because its recovery copy or transaction failed", exc_info=True
        )


def _timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _database_file(connection):
    filename = connection.execute("PRAGMA database_list").fetchone()[2]
    return Path(filename).resolve() if filename else None


def _save_recovery_copy(connection, batch_id):
    """Snapshot the last committed state from a separate reader while writes are locked."""
    source_path = _database_file(connection)
    if source_path is None:
        raise ValueError("A local database file is required to back up archive changes")
    directory = source_path.parent / "archive-repair-backups"
    directory.mkdir(mode=0o700, exist_ok=True)
    if directory.resolve() != directory:
        raise ValueError("The archive recovery directory was redirected")
    _sync_directory(directory.parent)
    destination = directory / f"database-before-archive-repair-{batch_id}.sqlite"
    fd, name = tempfile.mkstemp(suffix=".partial", dir=directory)
    os.close(fd)
    partial = Path(name)
    deadline = time.monotonic() + 20

    def check_deadline(*_):
        if time.monotonic() > deadline:
            raise TimeoutError("The archive recovery copy took too long")

    try:
        with closing(sqlite3.connect(source_path.as_uri() + "?mode=ro", uri=True, timeout=0.25)) as reader:
            with closing(sqlite3.connect(partial)) as snapshot:
                reader.backup(snapshot, pages=256, progress=check_deadline, sleep=0.025)
                snapshot.execute("PRAGMA journal_mode = DELETE")
                snapshot.set_progress_handler(lambda: int(time.monotonic() > deadline), 5_000)
                if snapshot.execute("PRAGMA quick_check(1)").fetchone() != ("ok",):
                    raise sqlite3.DatabaseError("Archive recovery copy failed validation")
        with partial.open("rb+") as synced:
            os.fsync(synced.fileno())
        partial.rename(destination)
        _sync_directory(directory)
        return destination.name
    finally:
        partial.unlink(missing_ok=True)


def _mark_people_dirty(connection, selected):
    person_ids = {row["person_id"] for row, _ in selected if row["person_id"] is not None}
    connection.executemany(
        "INSERT OR IGNORE INTO recluster_dirty_person(person_id) VALUES (?)",
        ((person_id,) for person_id in sorted(person_ids)),
    )


def _assignment_metadata(connection, face_ids):
    if not face_ids or not assignment_metadata_available(connection):
        return {}
    encoded = json.dumps(face_ids)
    entries = {
        face_id: {"provenance": None, "trusted_person_id": None, "rejected_person_ids": []} for face_id in face_ids
    }
    for face_id, provenance, trusted in connection.execute(
        """
        SELECT face_id, provenance, trusted_person_id FROM face_assignment_metadata
        WHERE face_id IN (SELECT value FROM json_each(?))
    """,
        (encoded,),
    ):
        entries[face_id]["provenance"] = provenance
        entries[face_id]["trusted_person_id"] = trusted
    for face_id, person_id in connection.execute(
        """
        SELECT face_id, person_id FROM face_person_rejection
        WHERE face_id IN (SELECT value FROM json_each(?)) ORDER BY person_id
    """,
        (encoded,),
    ):
        entries[face_id]["rejected_person_ids"].append(person_id)
    return entries


def _record_and_detach(connection, selected, kind):
    batch_id = uuid4().hex
    snapshot_name = _save_recovery_copy(connection, batch_id)
    created_at = _timestamp()
    face_ids = [row["face_id"] for row, _ in selected]
    before = _assignment_metadata(connection, face_ids) if kind == "confirmed" else {}
    connection.executemany(
        "UPDATE face SET cluster_id = NULL, review_status = ? WHERE id = ?",
        ((status, row["face_id"]) for row, status in selected),
    )
    journal = selected
    if before:
        after = _assignment_metadata(connection, face_ids)
        journal = [
            (row, status, {"before": before[row["face_id"]], "after": after[row["face_id"]]})
            for row, status in selected
        ]
    connection.execute(
        """INSERT INTO archive_repair_batch (id, kind, created_at, snapshot_name, faces_before)
           VALUES (?, ?, ?, ?, ?)""",
        (batch_id, kind, created_at, snapshot_name, json.dumps(journal, separators=(",", ":"))),
    )
    if kind == "confirmed":
        connection.executemany(
            "INSERT INTO archive_repair_watch(batch_id, face_id) VALUES (?, ?)",
            ((batch_id, face_id) for face_id in face_ids),
        )
    _mark_people_dirty(connection, selected)
    return {"batch_id": batch_id, "count": len(selected), "created_at": created_at, "snapshot_name": snapshot_name}


def _file_identity(path):
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _candidate_backups(directory):
    candidates = []
    for folder, pattern in _BACKUP_PATTERNS.items():
        location = directory / folder
        try:
            if location.resolve() != location:
                continue
            for path in location.glob(pattern):
                if not path.is_symlink() and path.is_file() and path.resolve() == path:
                    identity = _file_identity(path)
                    candidates.append((identity[3], path, identity))
        except (OSError, RuntimeError, ValueError):
            logger.debug("Could not list an archive repair backup directory", exc_info=True)
    return sorted(candidates, reverse=True)


def _limit_scan_time(connection, seconds=3):
    deadline = time.monotonic() + seconds
    connection.set_progress_handler(lambda: int(time.monotonic() > deadline), 10_000)


def _open_snapshot(path, *, scan_seconds=3):
    # Only managed local snapshot files, with SQLite changes and extension
    # loading disabled. Immutable opens avoid creating journals or WAL files.
    for suffix in ("-wal", "-journal"):
        if Path(str(path) + suffix).exists():
            raise ValueError("Uncommitted snapshot sidecar")
    connection = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=0.15)
    try:
        connection.row_factory = sqlite3.Row
        _limit_scan_time(connection, scan_seconds)
        connection.execute("PRAGMA query_only = ON")
        connection.execute("PRAGMA trusted_schema = OFF")
        required_tables = {"image", "face", "cluster", "person"}
        actual_tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_schema WHERE type = 'table' AND sql LIKE 'CREATE TABLE %'"
            )
        }
        if not required_tables <= actual_tables:
            raise ValueError("Snapshot has no supported library schema")
    except (sqlite3.Error, ValueError):
        connection.close()
        raise
    return connection


def _read_lineage(connection):
    if connection.execute("SELECT 1 FROM sqlite_master WHERE name = 'app_settings' AND type = 'table'").fetchone():
        row = connection.execute("SELECT value FROM app_settings WHERE key = ?", (_LINEAGE,)).fetchone()
        if row is not None:
            return row[0]
    return None


def _lineage_anchors(connection):
    return {
        (row["id"], row["content_hash"].lower(), row["path"], row["processed_at"])
        for row in connection.execute(
            """SELECT id, content_hash, path, processed_at FROM image
               WHERE content_hash IS NOT NULL AND processed_at IS NOT NULL ORDER BY id LIMIT 512"""
        )
        if isinstance(row["content_hash"], str) and _HASH.fullmatch(row["content_hash"])
    }


def _same_library(connection, active_lineage, active_anchors):
    snapshot_lineage = _read_lineage(connection)
    if snapshot_lineage is not None:
        return snapshot_lineage == active_lineage
    # Before lineage was recorded, require two identical database import
    # records, including local row identity, image bytes hash, path and time.
    return len(active_anchors & _lineage_anchors(connection)) >= 2


def register_archive_repair_snapshot(payload: bytes):
    """Register an exported copy as evidence, without restoring its contents."""
    invalid_message = "Die ausgewählte Datei ist keine gültige Face-Manager-Sicherung für den Vergleich."
    if not payload.startswith(b"SQLite format 3\x00"):
        raise ValueError(invalid_message)

    with closing(get_conn()) as connection:
        database = _database_file(connection)
        if database is None:
            raise OSError("A local data directory is needed for archive snapshots")
        directory = database.parent / "repair-snapshots"
        if directory.resolve() != directory:
            raise OSError("The archive snapshot directory was redirected")
        directory.mkdir(mode=0o700, exist_ok=True)
        _sync_directory(directory.parent)
        destination = directory / f"registered-{hashlib.sha256(payload).hexdigest()}.sqlite"
        descriptor, name = tempfile.mkstemp(prefix=".registration-", suffix=".partial", dir=directory)
        partial = Path(name)
        try:
            with os.fdopen(descriptor, "wb") as staged:
                staged.write(payload)
                staged.flush()
                os.fsync(staged.fileno())
            with connection:
                try:
                    snapshot = _open_snapshot(partial, scan_seconds=20)
                except (sqlite3.Error, ValueError) as exc:
                    raise ValueError(invalid_message) from exc
                with closing(snapshot):
                    try:
                        snapshot.execute(f"SELECT {_FIELDS} {_JOIN} LIMIT 0")
                        check = snapshot.execute("PRAGMA quick_check(1)").fetchone()
                        if check is None or check[0] != "ok":
                            raise sqlite3.DatabaseError("Archive evidence failed its integrity check")
                    except sqlite3.Error as exc:
                        raise ValueError(invalid_message) from exc
                    connection.execute("BEGIN IMMEDIATE")
                    live_lineage, live_anchors = _read_lineage(connection), _lineage_anchors(connection)
                    try:
                        same_library = _same_library(snapshot, live_lineage, live_anchors)
                    except sqlite3.Error as exc:
                        raise ValueError(invalid_message) from exc
                if not same_library:
                    raise ValueError("Die ausgewählte Sicherung gehört nicht nachweisbar zu dieser Fotobibliothek.")
                if directory.resolve() != directory:
                    raise OSError("The archive snapshot directory was redirected")
                partial.replace(destination)
                _sync_directory(directory)
        finally:
            partial.unlink(missing_ok=True)
    return {"snapshot_name": destination.name}


def _read_faces(connection, *, include_filename=False, hashes=None):
    grouped = defaultdict(list)
    filename_field = ", i.filename AS photo_filename" if include_filename else ""
    # Look up the photos first: scanning every face row reads all embeddings.
    hash_filter = (
        """AND f.image_id IN (
        SELECT id FROM image WHERE lower(content_hash) IN (SELECT value FROM json_each(?))
    )"""
        if hashes is not None
        else ""
    )
    parameters = (json.dumps(sorted(hashes)),) if hashes is not None else ()
    for index, row in enumerate(
        connection.execute(
            f"""SELECT {_FIELDS}{filename_field} {_JOIN} WHERE length(i.content_hash) = 64
            AND i.raw_width > 0 AND i.raw_height > 0 AND i.exif_orientation BETWEEN 1 AND 8
            {hash_filter}""",
            parameters,
        )
    ):
        if index >= _MAX_FACES:
            raise _ArchiveEvidenceLimit("Archive evidence exceeds the scan limit")
        digest = row["content_hash"]
        if isinstance(digest, str) and _HASH.fullmatch(digest):
            grouped[digest.lower()].append(dict(row))
    return grouped


def _archived_photo_hashes(connection):
    return {
        row[0]
        for row in connection.execute(
            f"""SELECT DISTINCT lower(i.content_hash) {_JOIN}
                WHERE f.review_status IN ({", ".join("?" for _ in _ARCHIVED)}) AND length(i.content_hash) = 64
                  AND i.raw_width > 0 AND i.raw_height > 0 AND i.exif_orientation BETWEEN 1 AND 8""",
            _ARCHIVED,
        )
    }


def _in_scope(row, person_id, face_id):
    return (
        row["review_status"] == "active"
        and row["person_id"] is not None
        and (person_id is None or row["person_id"] == person_id)
        and (face_id is None or row["face_id"] == face_id)
    )


def _scoped_photo_hashes(connection, person_id, face_id):
    # Match every face on these photos, even when only one face is in scope.
    predicates = ["f.review_status = ?", "p.id IS NOT NULL", "length(i.content_hash) = 64"]
    parameters: list[str | int] = ["active"]
    if person_id is not None:
        predicates.append("p.id = ?")
        parameters.append(person_id)
    if face_id is not None:
        predicates.append("f.id = ?")
        parameters.append(face_id)
    clause = " AND ".join(predicates)
    return {
        row[0]
        for row in connection.execute(
            f"SELECT DISTINCT lower(i.content_hash) {_JOIN} WHERE {clause}",
            parameters,
        )
    }


def _reciprocal_matches(active, old):
    if len(active) > 100 or len(old) > 100:
        return (), set()
    # Keep the hash plus raw geometry tied to one canonical photo on each side.
    if len({row["image_id"] for row in active}) != 1 or len({row["image_id"] for row in old}) != 1:
        return (), set()
    if _geometry(active[0]) != _geometry(old[0]):
        return (), set()
    active_boxes = [_bbox(row, _geometry(row)) for row in active]
    old_boxes = [_bbox(row, _geometry(row)) for row in old]
    matches = [
        [
            index
            for index, other in enumerate(old_boxes)
            if box is not None and other is not None and _intersection_over_union(box, other) >= 0.8
        ]
        for box in active_boxes
    ]
    archival_hints = {
        row["face_id"]
        for row, choices in zip(active, matches)
        if row["review_status"] == "active"
        and row["person_id"] is not None
        and any(old[index]["review_status"] in _ARCHIVED for index in choices)
    }
    # Unknown geometry could overlap any valid face and therefore prevents a
    # unique match on a photo with multiple faces.
    if None in active_boxes or None in old_boxes:
        return (), archival_hints
    reverse = defaultdict(int)
    for choices in matches:
        for index in choices:
            reverse[index] += 1
    reciprocal = [
        (row, old[choices[0]])
        for row, choices in zip(active, matches)
        if len(choices) == 1 and reverse[choices[0]] == 1
    ]
    return reciprocal, archival_hints


def _token(evidence, scan):
    encoded = json.dumps(
        [
            evidence.row,
            evidence.restore_status,
            evidence.source_name,
            evidence.source_identity,
            scan.generation,
            scan.lineage,
        ],
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(encoded.encode()).hexdigest()


def _dismissal_key(evidence):
    # Cluster IDs and labels can change in a rebuild. A person's decision
    # still applies to the same face, owner and previous archive status.
    identity = (
        "face_id",
        "image_id",
        "content_hash",
        "raw_width",
        "raw_height",
        "exif_orientation",
        "bbox_x",
        "bbox_y",
        "bbox_w",
        "bbox_h",
        "person_id",
    )
    value = [*(evidence.row[key] for key in identity), evidence.restore_status]
    return hashlib.sha256(json.dumps(value, separators=(",", ":")).encode()).hexdigest()


def _snapshot_date(stamp):
    return datetime.fromtimestamp(stamp / 1e9, timezone.utc).isoformat(timespec="seconds")


def _scan_archive_evidence(connection, *, person_id=None, face_id=None, include_conflicts=False):
    scan = _ArchiveScan()
    database = _database_file(connection)
    if database is None:
        return scan
    scan.sources = _candidate_backups(database.parent)
    if not scan.sources:
        return scan
    scan.scan_limited = len(scan.sources) > _MAX_BACKUPS
    scan.lineage = _read_lineage(connection)
    active_anchors = _lineage_anchors(connection)
    scan.generation = connection.execute("SELECT generation FROM person_suggestion_state WHERE id = 1").fetchone()[0]
    scoped = person_id is not None or face_id is not None
    hashes = _scoped_photo_hashes(connection, person_id, face_id) if scoped else None
    with ExitStack() as snapshots:
        # Only photos with an archived face in some backup can produce a
        # proposal or a hint, and conflicts are only reported for those faces.
        # Reading just these photos keeps the scan small in large libraries.
        opened = []
        archived = set()
        for stamp, path, identity in scan.sources[:_MAX_BACKUPS]:
            try:
                snapshot = snapshots.enter_context(closing(_open_snapshot(path)))
                if not _same_library(snapshot, scan.lineage, active_anchors):
                    opened.append((stamp, path, identity, "foreign"))
                    continue
                archived.update(_archived_photo_hashes(snapshot))
                opened.append((stamp, path, identity, snapshot))
            except (OSError, sqlite3.Error, ValueError):
                logger.debug("A local backup could not be used as evidence for archive repair", exc_info=True)
                opened.append((stamp, path, identity, None))
        hashes = archived if hashes is None else hashes & archived
        try:
            live = _read_faces(connection, include_filename=True, hashes=hashes)
        except _ArchiveEvidenceLimit:
            scan.scan_limited = True
            return scan
        proposals = {}
        conflicts = set()
        archival_hints = {}
        for stamp, path, identity, snapshot in opened:
            diagnostic = {"name": path.name, "date": _snapshot_date(stamp), "state": "unavailable"}
            scan.backup_sources.append(diagnostic)
            if snapshot == "foreign":
                diagnostic["state"] = "foreign"
                continue
            if snapshot is None:
                continue
            try:
                _limit_scan_time(snapshot)
                previous = _read_faces(snapshot, hashes=hashes)
                if _file_identity(path) != identity:
                    diagnostic["state"] = "changed"
                    continue
            except _ArchiveEvidenceLimit:
                scan.scan_limited = True
                continue
            except (OSError, sqlite3.Error, ValueError):
                logger.debug("A local backup could not be used as evidence for archive repair", exc_info=True)
                continue
            diagnostic["state"] = "checked"
            scan.checked_backups += 1
            for digest in live.keys() & previous.keys():
                matches, hints = _reciprocal_matches(live[digest], previous[digest])
                matched_ids = {current["face_id"] for current, _ in matches}
                # Missing or ambiguous counterparts are conflicts for this scope.
                for row in live[digest]:
                    if not _in_scope(row, person_id, face_id):
                        continue
                    current_id = row["face_id"]
                    if current_id in hints:
                        archival_hints[current_id] = row
                    if current_id not in matched_ids:
                        conflicts.add(current_id)
                for current, old in matches:
                    if not _in_scope(current, person_id, face_id):
                        continue
                    current_id = current["face_id"]
                    status = old["review_status"]
                    if status not in _ARCHIVED:
                        conflicts.add(current_id)
                        continue
                    existing = proposals.get(current_id)
                    if existing is None:
                        fields = {key: value for key, value in current.items() if key != "photo_filename"}
                        proposals[current_id] = _ArchiveEvidence(
                            fields,
                            status,
                            current["photo_filename"] or None,
                            path.name,
                            stamp,
                            identity,
                        )
                    elif existing.restore_status != status:
                        conflicts.add(current_id)

    dismissed_keys = {row[0] for row in connection.execute("SELECT evidence_key FROM archive_repair_dismissal")}
    for current_id in sorted(proposals.keys() - conflicts):
        evidence = proposals[current_id]
        if dismissed_keys and _dismissal_key(evidence) in dismissed_keys:
            scan.dismissed.append(evidence)
        else:
            scan.evidence.append(evidence)
    conflict_ids = archival_hints.keys() & conflicts
    scan.skipped_conflicts = len(conflict_ids)
    if include_conflicts:
        scan.conflicts = [archival_hints[face_id] for face_id in sorted(conflict_ids)]
    return scan


def _preview_item(evidence, scan, metadata, *, dismissed=False):
    row = evidence.row
    return {
        "face_id": row["face_id"],
        "image_id": row["image_id"],
        "person_id": row["person_id"],
        "cluster_id": row["cluster_id"],
        "review_status": row["review_status"],
        "person_name": row["person_name"],
        "photo_filename": evidence.photo_filename,
        "restore_status": evidence.restore_status,
        "source_name": evidence.source_name,
        "source_date": _snapshot_date(evidence.source_stamp),
        "assignment_origin": _ASSIGNMENT_ORIGINS.get(metadata.get("provenance"), "unknown"),
        "is_trusted": metadata.get("trusted_person_id") == row["person_id"],
        "token": _token(evidence, scan),
        "dismissed": dismissed,
    }


def _conflict_id(row):
    # No repair token is derived from contradictory evidence.
    identity = (
        "face_id",
        "image_id",
        "person_id",
        "content_hash",
        "raw_width",
        "raw_height",
        "exif_orientation",
        "bbox_x",
        "bbox_y",
        "bbox_w",
        "bbox_h",
    )
    payload = ["archive_conflict", *(row[key] for key in identity)]
    return hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest()


def _preview_conflict(fingerprint, row, metadata):
    fields = ("face_id", "image_id", "person_id", "person_name", "cluster_id", "photo_filename")
    return {
        **{key: row[key] for key in fields},
        "id": fingerprint,
        "reason": "conflicting_backup_evidence",
        "assignment_origin": _ASSIGNMENT_ORIGINS.get(metadata.get("provenance"), "unknown"),
        "is_trusted": metadata.get("trusted_person_id") == row["person_id"],
    }


def _batch_summary(row):
    return {
        "batch_id": row["id"],
        "count": len(json.loads(row["faces_before"])),
        "created_at": row["created_at"],
        "snapshot_name": row["snapshot_name"],
    }


def _batch_in_scope(batch, person_id, face_id):
    if person_id is None and face_id is None:
        return True
    return all(
        (person_id is None or entry[0]["person_id"] == person_id)
        and (face_id is None or entry[0]["face_id"] == face_id)
        for entry in json.loads(batch["faces_before"])
    )


_SCAN_CACHE_SECONDS = 60
_SCAN_CACHE_ENTRIES = 16
_scan_cache: OrderedDict = OrderedDict()
_scan_cache_lock = threading.Lock()


def _scan_fingerprint(connection):
    from .library_epoch import get_library_epoch

    database = _database_file(connection)
    if database is None:
        return None
    sources = tuple((str(path), identity) for _, path, identity in _candidate_backups(database.parent))
    if not sources:
        return None
    state = connection.execute("""
        SELECT (SELECT generation FROM person_suggestion_state WHERE id = 1),
               (SELECT COUNT(*) FROM archive_repair_dismissal),
               (SELECT COALESCE(MAX(rowid), 0) FROM archive_repair_dismissal)
    """).fetchone()
    return str(database), get_library_epoch(), tuple(state), _read_lineage(connection), sources


def _cached_scan(connection, **scope):
    """Reuse a read-only preview scan while the library and its backups are unchanged.

    Assignment, review, trust, rename and image-evidence changes raise the
    library generation. The time limit covers the few inputs without one.
    Applying a repair always rescans.
    """
    fingerprint = _scan_fingerprint(connection)
    if fingerprint is None:
        return _scan_archive_evidence(connection, **scope)
    key = (fingerprint[0], tuple(sorted(scope.items())))
    now = time.monotonic()
    with _scan_cache_lock:
        cached = _scan_cache.get(key)
        if cached is not None and cached[0] == fingerprint and cached[1] > now:
            _scan_cache.move_to_end(key)
            return cached[2]
    scan = _scan_archive_evidence(connection, **scope)
    with _scan_cache_lock:
        _scan_cache[key] = (fingerprint, now + _SCAN_CACHE_SECONDS, scan)
        _scan_cache.move_to_end(key)
        while len(_scan_cache) > _SCAN_CACHE_ENTRIES:
            _scan_cache.popitem(last=False)
    return scan


def preview_archive_repair(
    *,
    person_id=None,
    face_id=None,
    offset=0,
    limit=None,
    include_dismissed=False,
    include_conflicts=False,
    person_sort=None,
):
    """Show historical archive evidence without writing or inferring intent."""
    if offset < 0 or (limit is not None and not 1 <= limit <= _MAX_SELECTION):
        raise ValueError("Die angeforderte Seite ist ungültig.")
    page_size = _MAX_SELECTION if limit is None else limit
    with closing(get_conn()) as connection:
        connection.execute("BEGIN")
        scan = _cached_scan(
            connection,
            person_id=person_id,
            face_id=face_id,
            include_conflicts=include_conflicts,
        )
        automatic = connection.execute(
            "SELECT faces_before FROM archive_repair_batch WHERE kind = 'automatic'",
        ).fetchall()
        batch = connection.execute(
            """SELECT * FROM archive_repair_batch WHERE kind = 'confirmed' AND undone_at IS NULL
               ORDER BY rowid DESC LIMIT 1""",
        ).fetchone()
        candidates = [(item, False) for item in scan.evidence]
        if include_dismissed:
            candidates.extend((item, True) for item in scan.dismissed)
            candidates.sort(key=lambda entry: entry[0].row["face_id"])
        conflicts = []
        if scan.conflicts:
            dismissed = {row[0] for row in connection.execute("SELECT fingerprint FROM assignment_review_dismissal")}
            conflicts = [
                (identifier, row) for row in scan.conflicts if (identifier := _conflict_id(row)) not in dismissed
            ]
        ordered_page = None
        if person_sort is None:
            page = candidates[offset : offset + page_size]
            conflict_page = conflicts[max(0, offset - len(candidates)) : max(0, offset + page_size - len(candidates))]
        else:
            # Keep actionable and conflicting records in the same name order
            # before applying the shared archive offset.
            entries = [(candidate[0].row, candidate, None) for candidate in candidates]
            entries.extend((conflict[1], None, conflict) for conflict in conflicts)
            entries.sort(
                key=lambda entry: (
                    person_name_sort_key(entry[0]["person_name"]),
                    normalize_person_name_key(entry[0]["person_name"]),
                ),
                reverse=person_sort == "desc",
            )
            ordered_page = entries[offset : offset + page_size]
            page = [candidate for _, candidate, _ in ordered_page if candidate is not None]
            conflict_page = [conflict for _, _, conflict in ordered_page if conflict is not None]
        metadata = _assignment_metadata(
            connection,
            [item.row["face_id"] for item, _ in page] + [row["face_id"] for _, row in conflict_page],
        )
        review_count = len(candidates) + len(conflicts)
        has_more = offset + page_size < review_count
        result = {
            "candidates": [
                _preview_item(item, scan, metadata.get(item.row["face_id"], {}), dismissed=dismissed)
                for item, dismissed in page
            ],
            "candidate_count": len(candidates),
            "dismissed_count": len(scan.dismissed),
            "offset": offset,
            "limit": page_size,
            "has_more": has_more,
            "checked_backups": scan.checked_backups,
            "skipped_conflicts": scan.skipped_conflicts,
            "available_backups": len(scan.sources),
            "backup_sources": scan.backup_sources,
            "skipped_backups": len(scan.backup_sources) - scan.checked_backups,
            "scope": {"person_id": person_id, "face_id": face_id},
            "automatic_repaired": sum(len(json.loads(row[0])) for row in automatic),
            "latest_batch": _batch_summary(batch) if batch and _batch_in_scope(batch, person_id, face_id) else None,
            "scan_limited": scan.scan_limited,
            "truncated": scan.scan_limited or (limit is None and has_more),
        }
        if include_conflicts:
            result["conflicts"] = [
                _preview_conflict(identifier, row, metadata.get(row["face_id"], {}))
                for identifier, row in conflict_page
            ]
            result["review_count"] = review_count
        if ordered_page is not None:
            by_face = {item["face_id"]: item for item in result["candidates"] + result.get("conflicts", [])}
            result["ordered_items"] = [by_face[row["face_id"]] for row, _, _ in ordered_page]
        return result


def _face_rows(connection, face_ids):
    return {
        row["face_id"]: dict(row)
        for row in connection.execute(
            f"SELECT {_FIELDS} {_JOIN} WHERE f.id IN (SELECT value FROM json_each(?))",
            (json.dumps(face_ids),),
        )
    }


def _select_evidence(connection, tokens, *, person_id, face_id):
    if not (1 <= len(tokens) <= _MAX_SELECTION) or len(set(tokens)) != len(tokens):
        raise ValueError("Bitte wähle zwischen 1 und 200 eindeutige Reparaturvorschläge aus.")
    wanted = set(tokens)
    with connection:
        connection.execute("BEGIN")
        scan = _scan_archive_evidence(connection, person_id=person_id, face_id=face_id)
        candidates = {}
        for evidence in scan.evidence:
            token = _token(evidence, scan)
            if token in wanted:
                candidates[token] = evidence
                if len(candidates) == len(wanted):
                    break
    if len(candidates) != len(wanted):
        raise LookupError("Die Vorschau ist veraltet. Bitte lade die Vorschläge erneut.")
    return [candidates[token] for token in tokens], scan


def _verify_write(connection, selected, scan):
    now = connection.execute("SELECT generation FROM person_suggestion_state WHERE id = 1").fetchone()[0]
    current = _face_rows(connection, [item.row["face_id"] for item in selected])
    if (
        scan.lineage != _read_lineage(connection)
        or scan.generation != now
        or any(current.get(item.row["face_id"]) != item.row for item in selected)
    ):
        raise LookupError("Die Bibliothek wurde seit der Vorschau geändert. Bitte lade die Vorschläge erneut.")
    if scan.sources != _candidate_backups(_database_file(connection).parent):
        raise LookupError("Die Sicherungen wurden geändert. Bitte lade die Vorschläge erneut.")
    keys = [_dismissal_key(item) for item in selected]
    if connection.execute(
        "SELECT 1 FROM archive_repair_dismissal WHERE evidence_key IN (SELECT value FROM json_each(?)) LIMIT 1",
        (json.dumps(keys),),
    ).fetchone():
        raise LookupError("Ein Vorschlag wurde bereits ausgeblendet. Bitte lade die Vorschläge erneut.")
    return keys


def apply_archive_repair(tokens: list[str], *, person_id=None, face_id=None):
    """Apply an explicitly selected batch only if the evidence is still current."""
    with closing(get_conn()) as connection:
        selected, scan = _select_evidence(connection, tokens, person_id=person_id, face_id=face_id)
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            _verify_write(connection, selected, scan)
            return _record_and_detach(connection, [(item.row, item.restore_status) for item in selected], "confirmed")


def dismiss_archive_repair(tokens: list[str], *, person_id=None, face_id=None):
    """Hide confirmed evidence without changing the face assignment."""
    with closing(get_conn()) as connection:
        selected, scan = _select_evidence(connection, tokens, person_id=person_id, face_id=face_id)
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            keys = _verify_write(connection, selected, scan)
            created_at = _timestamp()
            connection.executemany(
                "INSERT INTO archive_repair_dismissal(evidence_key, created_at) VALUES (?, ?)",
                ((key, created_at) for key in keys),
            )
    return {"count": len(selected)}


def _verify_undo_metadata(connection, journal):
    metadata = {entry[0]["face_id"]: entry[2] for entry in journal if len(entry) == 3}
    current = _assignment_metadata(connection, [entry[0]["face_id"] for entry in journal])
    for face_id, states in metadata.items():
        if current.get(face_id) != states["after"]:
            raise LookupError("Die Zuordnungsprüfung wurde seit der Reparatur geändert.")
    # Old batches did not store metadata. Existing rejections must survive
    # undo, and a newer named decision cannot safely be cleared.
    for face_id, value in current.items():
        if face_id not in metadata and (value["provenance"] is not None or value["trusted_person_id"] is not None):
            raise LookupError("Die Zuordnungsprüfung wurde seit der Reparatur geändert.")
    person_ids = {
        person_id
        for states in metadata.values()
        for person_id in [states["before"]["trusted_person_id"], *states["before"]["rejected_person_ids"]]
        if person_id is not None
    }
    if person_ids:
        known = connection.execute(
            "SELECT COUNT(*) FROM person WHERE id IN (SELECT value FROM json_each(?))",
            (json.dumps(sorted(person_ids)),),
        ).fetchone()[0]
        if known != len(person_ids):
            raise LookupError("Eine Person aus der früheren Zuordnungsprüfung wurde inzwischen gelöscht.")
    return metadata


def _restore_undo_metadata(connection, metadata):
    for face_id, states in metadata.items():
        before = states["before"]
        if before["provenance"] is not None or before["trusted_person_id"] is not None:
            connection.execute(
                """
                INSERT INTO face_assignment_metadata(face_id, provenance, trusted_person_id) VALUES (?, ?, ?)
            """,
                (face_id, before["provenance"], before["trusted_person_id"]),
            )
        if before["rejected_person_ids"] != states["after"]["rejected_person_ids"]:
            connection.execute("DELETE FROM face_person_rejection WHERE face_id = ?", (face_id,))
            connection.executemany(
                "INSERT INTO face_person_rejection(face_id, person_id) VALUES (?, ?)",
                ((face_id, person_id) for person_id in before["rejected_person_ids"]),
            )


def undo_archive_repair(batch_id: str):
    """Restore a confirmed batch only while affected faces still match the repair."""
    with closing(get_conn()) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        batch = connection.execute(
            """SELECT * FROM archive_repair_batch WHERE kind = 'confirmed' AND undone_at IS NULL
               ORDER BY rowid DESC LIMIT 1""",
        ).fetchone()
        if batch is None or batch["id"] != batch_id:
            raise LookupError("Diese Reparatur kann nicht mehr rückgängig gemacht werden.")
        changed = connection.execute(
            "SELECT 1 FROM archive_repair_watch WHERE batch_id = ? AND changed = 1 LIMIT 1",
            (batch_id,),
        ).fetchone()
        if changed:
            raise LookupError("Gesichter wurden seit der Reparatur erneut bearbeitet.")
        journal = json.loads(batch["faces_before"])
        selected = [(entry[0], entry[1]) for entry in journal]
        metadata = _verify_undo_metadata(connection, journal)
        current = _face_rows(connection, [before["face_id"] for before, _ in selected])
        for before, status in selected:
            expected = {
                **before,
                "review_status": status,
                "cluster_id": None,
                "cluster_label": None,
                "person_id": None,
                "person_name": None,
            }
            person = connection.execute("SELECT name FROM person WHERE id = ?", (before["person_id"],)).fetchone()
            if current.get(before["face_id"]) != expected or person is None or person[0] != before["person_name"]:
                raise LookupError("Gesichter oder Personen wurden seit der Reparatur geändert.")
        _save_recovery_copy(connection, uuid4().hex)
        clusters = {}
        for before, _ in selected:
            original_id = before["cluster_id"]
            if original_id not in clusters:
                cluster = connection.execute(
                    "SELECT label, person_id FROM cluster WHERE id = ?", (original_id,)
                ).fetchone()
                identity = before["cluster_label"], before["person_id"]
                if cluster is None or tuple(cluster) != identity:
                    original = connection.execute("INSERT INTO cluster(label, person_id) VALUES (?, ?)", identity)
                    clusters[original_id] = original.lastrowid
                else:
                    clusters[original_id] = original_id
            connection.execute(
                "UPDATE face SET review_status = ?, cluster_id = ? WHERE id = ?",
                (before["review_status"], clusters[original_id], before["face_id"]),
            )
        _restore_undo_metadata(connection, metadata)
        _mark_people_dirty(connection, selected)
        connection.execute("UPDATE archive_repair_batch SET undone_at = ? WHERE id = ?", (_timestamp(), batch_id))
        connection.execute("DELETE FROM archive_repair_watch WHERE batch_id = ?", (batch_id,))
        return _batch_summary(batch)
