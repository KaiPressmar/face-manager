"""Keep the source registry independent of import history and schedule its scans."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
from contextlib import closing, nullcontext
from datetime import datetime, timezone
from uuid import uuid4

from ..db.errors import sqlite_is_busy
from ..db.schema import get_conn, sqlite_busy_timeout
from .filesystem_paths import filesystem_path
from .catalog_visibility import catalog_visibility_preview
from .folder_exclusions import FolderExclusions, absolute_folder, normalize_relative_folder
from .photo_identity import database_file_identity, matches_file_identity
from .search_keys import location_search_keys
from .source_availability import load_photo_source_expectation, missing_source_mount, remember_source_mounts
from .source_reconciliation import (
    Location,
    ObservedFile,
    ScanInterrupted,
    SourceUnavailable,
    find_moves,
    inspect_source,
    path_key,
    root_contains,
    root_identity,
)
from .source_retry_scope import photo_location_scope

logger = logging.getLogger("face_manager.import_sources")
SCAN_INTERVAL = 15 * 60
INITIAL_DELAY = 30
OFFLINE_RETRY = 60
OFFLINE_RETRY_LIMIT = 15 * 60
SCAN_DISPATCH_BUSY_TIMEOUT_MS = 100
COUNTERS = ("scanned_files", "new_files", "new_folders", "relinked_files", "unavailable_files", "conflicts")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _source_payload(row) -> dict:
    data = {
        name: row[name]
        for name in (
            "id",
            "folder_path",
            "status",
            "last_scan_at",
            "last_success_at",
            "pending_path",
            "error",
        )
    }
    for name in ("auto_scan", "auto_import"):
        data[name] = bool(row[name])
    summary = json.loads(row["summary"])
    data.update({name: summary.get(name, 0) for name in COUNTERS})
    data["conflict_candidates"] = summary.get("conflict_candidates", [])
    data["auto_import_blocked"] = bool(row["auto_import"] and row["auto_import_blocked"])
    data["excluded_folders"] = json.loads(row["excluded_folders"])
    return data


def _catalog_hidden_folders(conn, source_id: str) -> list[str]:
    return [
        row[0]
        for row in conn.execute(
            "SELECT relative_path FROM catalog_hidden_branch WHERE source_id = ? ORDER BY relative_path COLLATE NOCASE",
            (source_id,),
        )
    ]


def _known_folders(conn, row) -> list[str]:
    root = row["folder_path"]
    known = set(json.loads(row["directories"]))
    scope, bounds = photo_location_scope(root)
    for (directory,) in conn.execute(
        f"SELECT DISTINCT location.directory FROM image_location location WHERE {scope}",
        bounds,
    ):
        if directory and root_contains(root, directory) and path_key(root) != path_key(directory):
            known.add(os.path.relpath(directory, root))
    return sorted({folder.replace(os.sep, "/") for folder in known}, key=str.casefold)


def _import_may_have_exclusions_in_use(conn) -> bool:
    return (
        conn.execute(
            """SELECT 1 FROM import_job WHERE status IN ('running', 'paused', 'cancelling')
           OR (status = 'queued' AND started_at IS NOT NULL) LIMIT 1"""
        ).fetchone()
        is not None
    )


def _ensure_exclusion_change_is_idle(conn, path: str) -> None:
    # A running worker reads its rules once. Under BEGIN IMMEDIATE it either
    # sees the new rule before starting or the edit sees its running state.
    busy = (
        _import_may_have_exclusions_in_use(conn)
        or conn.execute("SELECT 1 FROM import_source WHERE status = 'running' LIMIT 1").fetchone() is not None
    )
    roots = conn.execute(
        """SELECT folder_path FROM import_source WHERE pending_path IS NOT NULL
           UNION SELECT pending_path FROM import_source WHERE pending_path IS NOT NULL"""
    )
    if busy or any(root_contains(root, path) or root_contains(path, root) for (root,) in roots):
        raise ValueError("Beende laufende oder pausierte Importe und Ordnerprüfungen, bevor du den Ausschluss änderst.")


def _source(conn, source_id: str):
    row = conn.execute("SELECT * FROM import_source WHERE id = ?", (source_id,)).fetchone()
    if row is None:
        raise LookupError("Der Bilderordner wurde entfernt.")
    return row


_REGISTERED_PHOTO = """(i.processed_at IS NOT NULL OR EXISTS (
    SELECT 1 FROM pending_face_analysis pa WHERE pa.image_id = i.id AND pa.content_hash = i.content_hash
))"""


def _locations(conn, root: str) -> list[Location]:
    fields = f"""
        SELECT l.id, l.image_id, l.path, COALESCE(l.content_hash, i.content_hash) AS digest,
               l.file_device, l.file_inode, l.file_size, l.modified_at_ns, l.file_changed_at_ns
        FROM image_location l JOIN image i ON i.id = l.image_id
        WHERE {_REGISTERED_PHOTO}
    """
    prefix = path_key(root).rstrip(os.sep) + os.sep
    if os.name == "nt":
        # SQLite NOCASE only folds ASCII. Stream old spellings through the same
        # Unicode and separator normalization used by reconciliation.
        rows = (row for row in conn.execute(fields) if path_key(row[2]).startswith(prefix))
    else:
        # A binary prefix range can use the UNIQUE path index on POSIX.
        end = prefix[:-1] + chr(ord(os.sep) + 1)
        rows = conn.execute(fields + " AND l.path >= ? AND l.path < ?", (prefix, end))
    return [Location(row[0], row[1], row[2], row[3], tuple(row)[4:]) for row in rows]


def _digest_matches(conn, files) -> set[str]:
    digests = list({photo.digest for photo in files})
    known = set()
    for start in range(0, len(digests), 400):
        batch = digests[start : start + 400]
        placeholders = ",".join("?" for _ in batch)
        known.update(
            row[0]
            for row in conn.execute(
                f"SELECT i.content_hash FROM image i WHERE {_REGISTERED_PHOTO} AND i.content_hash IN ({placeholders})",
                batch,
            )
        )
        known.update(
            row[0]
            for row in conn.execute(
                f"""SELECT DISTINCT location.content_hash FROM image_location location
                JOIN image i ON i.id = location.image_id
                WHERE {_REGISTERED_PHOTO} AND location.content_hash IN ({placeholders})""",
                batch,
            )
        )
    return known


def _move_location(conn, old: Location, new: ObservedFile) -> bool:
    # Refuse stale decisions after a manual rename, reconciliation, or edit.
    # Check destination in both tables because the canonical path is unique.
    existing = conn.execute(
        """SELECT l.path, l.image_id, COALESCE(l.content_hash, i.content_hash),
                  l.file_device, l.file_inode, l.file_size, l.modified_at_ns, l.file_changed_at_ns
           FROM image_location l JOIN image i ON i.id = l.image_id WHERE l.id = ?
           AND NOT EXISTS (SELECT 1 FROM image_rename_intent WHERE location_id = l.id)""",
        (old.id,),
    ).fetchone()
    if existing is None or tuple(existing) != (old.path, old.image_id, new.digest, *old.identity):
        return False
    same_path = old.path == new.path
    if (
        not same_path
        and conn.execute(
            """SELECT 1 FROM image_location WHERE path = ?
           UNION ALL SELECT 1 FROM image WHERE path = ?
           UNION ALL SELECT 1 FROM image_rename_intent WHERE source_path = ? OR target_path = ?""",
            (new.path, new.path, new.path, new.path),
        ).fetchone()
    ):
        return False
    device, inode, size, modified, changed = database_file_identity(new.identity)
    directory, filename = os.path.split(new.path)
    conn.execute(
        """UPDATE image_location SET path = ?, directory = ?, filename = ?,
           file_size = ?, modified_at_ns = ?, file_device = ?, file_inode = ?, file_changed_at_ns = ?,
           search_filename_key = ?, search_path_key = ?
           WHERE id = ?""",
        (
            new.path,
            directory,
            filename,
            size,
            modified,
            device,
            inode,
            changed,
            *location_search_keys(new.path, filename),
            old.id,
        ),
    )
    if not same_path:
        conn.execute(
            "UPDATE image SET path = ?, directory = ?, filename = ? WHERE id = ? AND path = ?",
            (new.path, directory, filename, old.image_id, old.path),
        )
    return True


class ImportSources:
    """Run one inventory at a time, with short, library-guarded database writes."""

    def __init__(
        self,
        *,
        library_lock,
        generation,
        is_idle,
        enqueue,
        relocate,
        suffixes,
        publish,
        changed,
        work_slot=lambda: nullcontext(True),
    ):
        self._library_lock = library_lock
        self._generation = generation
        self._is_idle = is_idle
        self._enqueue = enqueue
        self._relocate = relocate
        self._suffixes = frozenset(suffixes)
        self._publish = publish
        self._changed = changed
        self._work_slot = work_slot
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._lifecycle = threading.Lock()
        self._restart_pending = False
        self._worker = None
        self._running: dict[str, int] = {}
        self._offline_attempts: dict[str, int] = {}

    def list(self, *, include_folders: bool = False) -> list[dict]:
        with self._library_lock, closing(get_conn()) as conn:
            rows = conn.execute("SELECT * FROM import_source ORDER BY folder_path COLLATE NOCASE").fetchall()
            sources = [_source_payload(row) for row in rows]
            for source, row in zip(sources, rows):
                if source["status"] == "running":
                    source["scanned_files"] = self._running.get(source["id"], 0)
                if include_folders:
                    source["known_folders"] = _known_folders(conn, row)
                    source["catalog_hidden_folders"] = _catalog_hidden_folders(conn, source["id"])
            return sources

    def register(self, path: str) -> dict:
        with self._library_lock, closing(get_conn()) as conn, conn:
            existing = conn.execute("SELECT * FROM import_source").fetchall()
            for row in existing:
                if path_key(row["folder_path"]) == path_key(path):
                    return _source_payload(row)
            source_id = uuid4().hex
            conn.execute(
                "INSERT INTO import_source(id, folder_path, due_at) VALUES (?, ?, ?)",
                (source_id, path, time.time() + INITIAL_DELAY),
            )
            return _source_payload(_source(conn, source_id))

    def update(self, source_id: str, *, auto_scan: bool | None, auto_import: bool | None) -> dict:
        with self._library_lock, closing(get_conn()) as conn, conn:
            row = _source(conn, source_id)
            scanning = row["auto_scan"] if auto_scan is None else auto_scan
            importing = row["auto_import"] if auto_import is None else auto_import
            blocked = 0 if auto_import is True else row["auto_import_blocked"]
            conn.execute(
                "UPDATE import_source SET auto_scan = ?, auto_import = ?, auto_import_blocked = ? WHERE id = ?",
                (scanning, importing, blocked, source_id),
            )
            if auto_scan is True:
                conn.execute("UPDATE import_source SET due_at = 0 WHERE id = ?", (source_id,))
            result = _source_payload(_source(conn, source_id))
        self._wake.set()
        return result

    def block_automatic_import(self, job_id: str) -> None:
        with self._library_lock, closing(get_conn()) as conn, conn:
            conn.execute(
                """UPDATE import_source SET auto_import_blocked = 1 WHERE folder_path = (
                   SELECT folder_path FROM import_job WHERE id = ?)""",
                (job_id,),
            )

    def remove(self, source_id: str) -> None:
        with self._library_lock:
            with closing(get_conn()) as conn, conn:
                _source(conn, source_id)
                had_hidden_folders = bool(_catalog_hidden_folders(conn, source_id))
                conn.execute("DELETE FROM import_source WHERE id = ?", (source_id,))
                self._offline_attempts.pop(source_id, None)
            if had_hidden_folders:
                self._changed()

    def set_exclusion(self, source_id: str, relative_path: str, *, excluded: bool) -> dict:
        relative = normalize_relative_folder(relative_path)
        with self._library_lock, closing(get_conn()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            row = _source(conn, source_id)
            root = row["folder_path"]
            path = absolute_folder(root, relative)
            exclusions = {
                path_key(absolute_folder(root, entry)): entry for entry in json.loads(row["excluded_folders"])
            }
            key = path_key(path)
            if excluded != (key in exclusions):
                if row["pending_path"] is not None:
                    raise ValueError("Übernimm oder verwirf zuerst die Vorschau des neuen Speicherorts.")
                _ensure_exclusion_change_is_idle(conn, path)
                if excluded:
                    exclusions[key] = relative
                else:
                    del exclusions[key]
                conn.execute(
                    "UPDATE import_source SET excluded_folders = ? WHERE id = ?",
                    (json.dumps(sorted(exclusions.values(), key=str.casefold)), source_id),
                )
                row = _source(conn, source_id)
            return {
                **_source_payload(row),
                "known_folders": _known_folders(conn, row),
                "catalog_hidden_folders": _catalog_hidden_folders(conn, source_id),
            }

    def catalog_visibility(self, source_id: str, relative_path: str, *, hidden: bool, expected=None) -> dict:
        relative = normalize_relative_folder(relative_path)
        key = path_key(relative)
        with self._library_lock:
            with closing(get_conn()) as conn, conn:
                conn.execute("BEGIN" if expected is None else "BEGIN IMMEDIATE")
                row = _source(conn, source_id)
                if row["pending_path"] is not None or row["status"] in {"queued", "running"}:
                    raise ValueError("Schließe zuerst die laufende Prüfung oder die Änderung des Speicherorts ab.")
                current = conn.execute(
                    "SELECT relative_path FROM catalog_hidden_branch WHERE source_id = ? AND path_key = ?",
                    (source_id, key),
                ).fetchone()
                if hidden == (current is not None):
                    raise ValueError("Der Stand wurde geändert. Prüfe den Ordner erneut.")
                if current is not None:
                    relative = current[0]
                preview = catalog_visibility_preview(
                    conn,
                    source_id=source_id,
                    relative=relative,
                    path_key=key,
                    hidden=hidden,
                    source_revision=row["revision"],
                )
                if expected is None:
                    return preview
                if preview != expected:
                    raise ValueError("Die Auswirkungen haben sich geändert. Prüfe den Ordner erneut.")
                if hidden:
                    conn.execute(
                        "INSERT INTO catalog_hidden_branch(source_id, path_key, relative_path) VALUES (?, ?, ?)",
                        (source_id, key, relative),
                    )
                else:
                    conn.execute(
                        "DELETE FROM catalog_hidden_branch WHERE source_id = ? AND path_key = ?",
                        (source_id, key),
                    )
                result = {
                    **_source_payload(row),
                    "known_folders": _known_folders(conn, row),
                    "catalog_hidden_folders": _catalog_hidden_folders(conn, source_id),
                }
            self._changed()
            return result

    def schedule(self, source_id: str, *, import_new: bool = False) -> dict:
        return self._request(source_id, "import" if import_new else "scan")

    def retry_offline_sources(self, root: str | None = None) -> None:
        """Bring managed reconciliation forward without enabling automatic imports."""
        prefix = os.path.normpath(root).rstrip(os.sep) + os.sep if root is not None else ""
        end = prefix[:-1] + chr(ord(os.sep) + 1)
        with self._library_lock, closing(get_conn()) as conn, conn:
            conn.execute(
                """UPDATE import_source SET due_at = 0
                   WHERE status = 'offline' AND (auto_scan OR mode = 'import')
                   AND pending_path IS NULL AND (? IS NULL OR folder_path = ?
                     OR (folder_path >= ? AND folder_path < ?))""",
                (root, root, prefix, end),
            )
        self._wake.set()

    def relink(self, source_id: str, path: str, *, confirm: bool) -> dict:
        return self._request(source_id, "relink" if confirm else "preview", path)

    def resolve(self, source_id: str, original: str, destination: str) -> dict:
        return self._request(source_id, "resolve", resolution=(original, destination))

    def cancel_preview(self, source_id: str) -> dict:
        with self._library_lock, closing(get_conn()) as conn, conn:
            row = _source(conn, source_id)
            if row["pending_path"] is not None:
                if row["mode"] == "relink" and row["status"] in {"queued", "running"}:
                    raise ValueError("Warte, bis der bestätigte Speicherort geprüft wurde.")
                conn.execute(
                    """UPDATE import_source SET status = 'idle', mode = 'scan', pending_path = NULL,
                       resolution = NULL, summary = '{}', error = NULL, due_at = ?, revision = revision + 1 WHERE id = ?""",
                    (time.time() + SCAN_INTERVAL, source_id),
                )
                self._offline_attempts.pop(source_id, None)
            return _source_payload(_source(conn, source_id))

    def _request(self, source_id: str, mode: str, path: str | None = None, *, resolution=None) -> dict:
        with self._library_lock, closing(get_conn()) as conn, conn:
            row = _source(conn, source_id)
            if mode == "relink" and (row["status"] != "preview_ready" or row["pending_path"] != path):
                raise ValueError("Prüfe den gewählten Speicherort zuerst.")
            if mode in {"scan", "import"} and row["pending_path"] is not None:
                raise ValueError("Übernimm oder verwirf zuerst die Vorschau des neuen Speicherorts.")
            if path is not None:
                for other in conn.execute("SELECT id, folder_path FROM import_source WHERE id != ?", (source_id,)):
                    if path_key(other["folder_path"]) == path_key(path):
                        raise ValueError("Dieser Ordner wird bereits verwaltet.")
            if resolution is not None:
                original, destination = resolution
                matches = _source_payload(row)["conflict_candidates"]
                if row["status"] != "completed" or not any(
                    item["original_path"] == original and destination in item["candidate_paths"] for item in matches
                ):
                    raise ValueError("Die Auswahl ist nicht mehr aktuell. Prüfe den Ordner erneut.")
            if row["status"] in {"queued", "running"} and row["mode"] != "auto":
                if row["mode"] == mode and row["pending_path"] == path:
                    return _source_payload(row)
                raise ValueError("Warte, bis die laufende Ordnerprüfung abgeschlossen ist.")
            conn.execute(
                """UPDATE import_source SET status = 'queued', mode = ?, pending_path = ?, resolution = ?, due_at = 0,
                   revision = revision + 1, error = NULL WHERE id = ?""",
                (mode, path, json.dumps(resolution) if resolution else None, source_id),
            )
            result = _source_payload(_source(conn, source_id))
        self._wake.set()
        return result

    def start(self) -> None:
        with self._lifecycle:
            if self._worker is not None:
                self._restart_pending = self._stop.is_set()
                return
            self._start_worker()

    def _start_worker(self) -> None:
        self._stop.clear()
        self.recover_interrupted_scans()
        self._worker = threading.Thread(target=self._run, name="import-source-scan", daemon=True)
        self._worker.start()

    def request_stop(self) -> None:
        with self._lifecycle:
            self._restart_pending = False
            self._stop.set()
            self._wake.set()

    def stop(self, timeout: float = 0.5) -> bool:
        self.request_stop()
        with self._lifecycle:
            worker = self._worker
        if worker is not None:
            worker.join(timeout)
        return worker is None or not worker.is_alive()

    def reset_restored_work(self) -> None:
        # A backup can contain an in-flight move or import from another device.
        with self._library_lock, closing(get_conn()) as conn, conn:
            conn.execute("UPDATE import_source SET auto_scan = 0, auto_import = 0")
            conn.execute(
                """UPDATE import_source SET status = 'idle', mode = 'scan', pending_path = NULL,
                   resolution = NULL, auto_scan = 0, auto_import = 0, due_at = 0, revision = revision + 1
                   WHERE status IN ('queued', 'running', 'preview_ready')"""
            )

    def recover_interrupted_scans(self) -> None:
        with self._library_lock, closing(get_conn()) as conn, conn:
            conn.execute("UPDATE import_source SET status = 'queued' WHERE status = 'running'")
        self._wake.set()

    def _next(self):
        with self._library_lock, sqlite_busy_timeout(SCAN_DISPATCH_BUSY_TIMEOUT_MS), closing(get_conn()) as conn, conn:
            generation = self._generation()
            row = conn.execute(
                """SELECT * FROM import_source
                   WHERE (status = 'queued' OR (status = 'offline' AND mode = 'import')
                     OR (auto_scan AND status NOT IN ('running', 'preview_ready')
                     AND pending_path IS NULL)) AND due_at <= ?
                   ORDER BY (status = 'queued') DESC, due_at, id LIMIT 1""",
                (time.time(),),
            ).fetchone()
            if row is None:
                return None
            mode = row["mode"] if row["status"] in {"queued", "offline"} else "auto"
            conn.execute(
                "UPDATE import_source SET status = 'running', mode = ?, last_scan_at = ?, error = NULL WHERE id = ?",
                (mode, _now(), row["id"]),
            )
            source = dict(row)
            source["mode"] = mode
            root = source["pending_path"] or source["folder_path"]
            source["exclusions"] = FolderExclusions.load(conn, projection=(source["id"], root))
            source_locations = _locations(conn, source["folder_path"])
            destination_locations = (
                source_locations if path_key(root) == path_key(source["folder_path"]) else _locations(conn, root)
            )
            previous_locations = (
                location for earlier in json.loads(source["previous_roots"]) for location in _locations(conn, earlier)
            )
            all_locations = {location.id: location for location in previous_locations}
            all_locations.update((location.id, location) for location in source_locations)
            cached = {
                path_key(item[0]): ObservedFile(item[0], tuple(json.loads(item[1])), item[2])
                for item in conn.execute(
                    "SELECT path, identity, digest FROM import_source_file WHERE source_id = ?",
                    (source["id"],),
                )
            }
            return generation, source, root, list(all_locations.values()), destination_locations, cached

    def _run(self) -> None:
        try:
            while not self._stop.is_set():
                try:
                    try:
                        job = self._next() if self._is_idle() else None
                    except sqlite3.OperationalError as error:
                        if not sqlite_is_busy(error):
                            raise
                        job = None
                    if job is not None:
                        self._scan(*job)
                        continue
                except Exception:
                    logger.exception("Could not dispatch a source scan")
                self._wake.wait(2)
                self._wake.clear()
        finally:
            with self._lifecycle:
                self._worker = None
                if self._restart_pending:
                    self._restart_pending = False
                    self._start_worker()

    def _scan(self, generation, source, root, known, destination, cached) -> None:
        source_id = source["id"]
        self._running[source_id] = 0
        self._publish(source_id, "running", 0)
        last_update = 0.0

        def progress(count: int) -> None:
            nonlocal last_update
            self._running[source_id] = count
            now = time.monotonic()
            if now - last_update < 0.5:
                return
            while not self._is_idle():
                if self._stop.wait(0.25):
                    raise ScanInterrupted()
            self._generation(generation)
            last_update = time.monotonic()
            self._publish(source_id, "running", count)

        preview = source["mode"] == "preview"
        relink = source["mode"] == "relink"
        expected = None
        if not (preview or relink) and source["device"] is not None and source["inode"] is not None:
            expected = int(source["device"]), int(source["inode"])

        def work_slot():
            self._generation(generation)
            return self._work_slot()

        try:
            excluded = source["exclusions"].at_root(root)
            if excluded(root):
                if preview or relink:
                    raise ValueError("Der neue Speicherort ist von der Erfassung ausgeschlossen.")
                self._finish_excluded(generation, source)
                return
            old_excluded = FolderExclusions(
                absolute_folder(earlier, relative)
                for earlier in json.loads(source["previous_roots"])
                for relative in json.loads(source["excluded_folders"])
            )
            covered = source["exclusions"].contains
            included = [
                location for location in known if not (covered(location.path) or old_excluded.contains(location.path))
            ]
            source["excluded_known_locations"] = len(included) != len(known)
            known = included
            locations = {path_key(location.path): location for location in destination if not excluded(location.path)}
            with closing(get_conn()) as conn:
                known_mounts = tuple(
                    path for path in load_photo_source_expectation(conn, root).known_mounts if not excluded(path)
                )
            inventory = inspect_source(
                root,
                locations,
                cached,
                self._suffixes,
                self._stop,
                progress,
                expected_root=expected,
                expected_mountpoint=None if preview or relink else source.get("mountpoint"),
                work_slot=work_slot,
                known_mounts=known_mounts,
                excluded=excluded,
            )
            reconciliation = find_moves(
                source["folder_path"],
                root,
                known,
                locations,
                inventory,
            )
            if preview or relink:
                if inventory.failed_paths or (
                    known and not (reconciliation.moves or reconciliation.verified or reconciliation.choices)
                ):
                    raise ValueError(
                        "Der Ordner enthält keine sicher zuordenbare Kopie. Prüfe den ausgewählten Speicherort."
                    )
            if source["mode"] == "resolve":
                original, selected = json.loads(source["resolution"])
                old = next((location for location in known if location.path == original), None)
                key = path_key(selected)
                new = inventory.files.get(key)
                if old is None or new is None or old.digest != new.digest or key in locations:
                    raise ValueError("Die Datei wurde geändert oder verschoben. Prüfe den Ordner erneut.")
                if (old, new) not in reconciliation.moves:
                    if not any(
                        choice["original_path"] == original and selected in choice["candidate_paths"]
                        for choice in reconciliation.choices
                    ) or any(location == old or photo.path == new.path for location, photo in reconciliation.moves):
                        raise ValueError("Die Auswahl ist nicht mehr aktuell. Prüfe den Ordner erneut.")
                    reconciliation.moves.insert(0, (old, new))
                    reconciliation.unresolved = max(0, reconciliation.unresolved - 1)
                reconciliation.matched.add(key)
                reconciliation.choices = [
                    {**choice, "candidate_paths": [path for path in choice["candidate_paths"] if path != selected]}
                    for choice in reconciliation.choices
                    if choice["original_path"] != original
                ]
                reconciliation.choices = [choice for choice in reconciliation.choices if choice["candidate_paths"]]
            self._finish(generation, source, root, preview, relink, inventory, reconciliation, cached)
        except ScanInterrupted:
            pass  # start() requeues an interrupted scan.
        except SourceUnavailable as exc:
            self._record_failure(generation, source, "offline", str(exc))
        except Exception as exc:
            logger.info("Source scan could not finish: %s", source_id, exc_info=True)
            self._record_failure(generation, source, "failed", str(exc))
        finally:
            self._running.pop(source_id, None)

    def _finish_excluded(self, generation, source) -> None:
        with self._library_lock, closing(get_conn()) as conn, conn:
            if self._current(conn, generation, source) is None or self._stop.is_set():
                return
            conn.execute(
                """UPDATE import_source SET status = 'completed', mode = 'scan', summary = '{}',
                   due_at = ?, error = NULL, resolution = NULL WHERE id = ?""",
                (time.time() + SCAN_INTERVAL, source["id"]),
            )
        self._publish(source["id"], "completed", 0, 0)

    def _current(self, conn, generation, source):
        self._generation(generation)
        row = conn.execute("SELECT * FROM import_source WHERE id = ?", (source["id"],)).fetchone()
        return row if row is not None and row["revision"] == source["revision"] else None

    def _finish(self, generation, source, root, preview, relink, inventory, reconciliation, cached):
        source_id = source["id"]
        refreshed = []
        if not preview:
            stable = []
            for old, new in reconciliation.moves:
                if self._stop.is_set():
                    raise ScanInterrupted()
                try:
                    if matches_file_identity(filesystem_path(new.path), new.identity):
                        stable.append((old, new))
                except OSError:
                    pass
            changed = len(reconciliation.moves) - len(stable)
            if changed and (relink or source["mode"] == "resolve"):
                raise ValueError("Dateien wurden während der Prüfung geändert. Prüfe den Ordner erneut.")
            reconciliation.unresolved += changed
            reconciliation.ambiguities += changed
            reconciliation.moves = stable
            for old, new in reconciliation.refreshed:
                if self._stop.is_set():
                    raise ScanInterrupted()
                try:
                    if matches_file_identity(filesystem_path(new.path), new.identity):
                        refreshed.append((old, new))
                except OSError:
                    continue
        if missing_source_mount(inventory.observed_mounts) or root_identity(root) != inventory.root_identity:
            raise SourceUnavailable("Der Bilderordner wurde während der Prüfung getrennt oder ersetzt.")
        with self._library_lock, closing(get_conn()) as conn:
            row = self._current(conn, generation, source)
            if row is None or self._stop.is_set():
                return
            known_hashes = _digest_matches(conn, inventory.files.values())
            unknown = [
                photo
                for key, photo in inventory.files.items()
                if key not in reconciliation.matched and photo.digest not in known_hashes
            ]
            # Changed bytes at an existing location are reported as conflicts.
            current_locations = _locations(conn, root)
            blocked_paths = {path_key(location.path) for location in current_locations}
            unknown = [photo for photo in unknown if path_key(photo.path) not in blocked_paths]
            directories = set(json.loads(row["directories"]))
            if not row["last_success_at"] and not (preview or relink):
                for location in current_locations:
                    ancestor = os.path.dirname(os.path.relpath(location.path, root))
                    while ancestor and ancestor not in directories:
                        directories.add(ancestor)
                        ancestor = os.path.dirname(ancestor)
            summary = {
                "scanned_files": len(inventory.seen),
                "new_files": len(unknown),
                "new_folders": len(inventory.directories - directories),
                "relinked_files": len(reconciliation.moves),
                "unavailable_files": reconciliation.unresolved + len(inventory.failed_paths),
                "conflicts": inventory.conflicts + reconciliation.ambiguities,
                "conflict_candidates": reconciliation.choices,
            }
            status = "preview_ready" if preview else "completed"
            error = "Einige Pfade konnten nicht geprüft werden." if inventory.failed_paths else None
            if inventory.failed_paths:
                directories |= inventory.directories
            else:
                # The last known folder remains selectable while its branch
                # is excluded, even though no scan can currently observe it.
                excluded = source["exclusions"].contains
                directories = inventory.directories | {
                    folder for folder in directories if excluded(os.path.join(root, folder))
                }

            refreshed_count = 0

            def persist(connection):
                nonlocal refreshed_count
                if relink:
                    if json.loads(row["excluded_folders"]) and _import_may_have_exclusions_in_use(connection):
                        raise ValueError(
                            "Beende laufende oder pausierte Importe vor dem Ändern des Speicherorts mit Ausschlüssen."
                        )
                    # Dormant jobs and the new root commit in the same transaction.
                    earlier = set(json.loads(row["previous_roots"]))
                    if source["folder_path"] != root and (
                        reconciliation.unresolved or source["excluded_known_locations"]
                    ):
                        earlier.add(source["folder_path"])
                    earlier.discard(root)
                    connection.execute(
                        "UPDATE import_source SET folder_path = ?, previous_roots = ? WHERE id = ?",
                        (root, json.dumps(sorted(earlier)), source_id),
                    )
                if not preview:
                    remember_source_mounts(connection, inventory.observed_mounts)
                    moves = reconciliation.moves
                    applied = sum(_move_location(connection, old, new) for old, new in moves)
                    if (relink or source["mode"] == "resolve") and applied != len(moves):
                        raise ValueError("Speicherorte haben sich geändert. Prüfe den Ordner erneut.")
                    summary["conflicts"] += len(moves) - applied
                    summary["unavailable_files"] += len(moves) - applied
                    summary["relinked_files"] = applied
                    refreshed_count = sum(_move_location(connection, old, new) for old, new in refreshed)
                    remaining = {
                        key: photo for key, photo in inventory.files.items() if key not in reconciliation.matched
                    }
                    connection.executemany(
                        "DELETE FROM import_source_file WHERE source_id = ? AND path = ?",
                        (
                            (source_id, photo.path)
                            for key, photo in cached.items()
                            if key not in remaining or remaining[key].path != photo.path
                        ),
                    )
                    connection.executemany(
                        """INSERT INTO import_source_file(source_id, path, identity, digest) VALUES (?, ?, ?, ?)
                           ON CONFLICT (source_id, path) DO UPDATE SET identity = excluded.identity, digest = excluded.digest""",
                        (
                            (source_id, photo.path, json.dumps(photo.identity), photo.digest)
                            for key, photo in remaining.items()
                            if cached.get(key) != photo
                        ),
                    )
                connection.execute(
                    """UPDATE import_source SET status = ?, mode = 'scan', pending_path = ?, resolution = NULL, summary = ?,
                       error = ?, last_success_at = ?, directories = ?, device = ?, inode = ?, mountpoint = ?, due_at = ?
                       WHERE id = ?""",
                    (
                        status,
                        root if preview else None,
                        json.dumps(summary),
                        error,
                        row["last_success_at"] if preview or error else _now(),
                        row["directories"] if preview else json.dumps(sorted(directories)),
                        row["device"] if preview else str(inventory.root_identity[0]),
                        row["inode"] if preview else str(inventory.root_identity[1]),
                        row["mountpoint"] if preview else inventory.mountpoint,
                        time.time() + SCAN_INTERVAL,
                        source_id,
                    ),
                )

            if relink:
                self._relocate(source["folder_path"], root, persist=persist)
            else:
                with conn:
                    conn.execute("BEGIN IMMEDIATE")
                    persist(conn)
            self._offline_attempts.pop(source_id, None)
            explicit_import = source["mode"] == "import"
            auto_import = row["auto_scan"] and row["auto_import"] and not row["auto_import_blocked"]
            if not (preview or relink) and unknown and (explicit_import or auto_import):
                active = conn.execute(
                    """SELECT 1 FROM import_job WHERE folder_path = ?
                       AND status IN ('queued', 'running', 'paused', 'waiting_for_source', 'cancelling') LIMIT 1""",
                    (root,),
                ).fetchone()
                if active is None:
                    self._enqueue(
                        root, retry_paths=[{"path": photo.path, "kind": "image_unavailable"} for photo in unknown]
                    )
            if summary["relinked_files"] or refreshed_count or (relink and _catalog_hidden_folders(conn, source_id)):
                self._changed()
        self._publish(source_id, "completed", summary["scanned_files"], summary["unavailable_files"])

    def _record_failure(self, generation, source, status: str, message: str) -> None:
        source_id = source["id"]
        try:
            with self._library_lock, closing(get_conn()) as conn, conn:
                if self._current(conn, generation, source) is None or self._stop.is_set():
                    return
                attempts = min(5, self._offline_attempts.get(source_id, 0) + 1)
                self._offline_attempts[source_id] = attempts
                delay = min(OFFLINE_RETRY * 2 ** (attempts - 1), OFFLINE_RETRY_LIMIT)
                conn.execute(
                    """UPDATE import_source SET status = ?, error = ?, due_at = ? WHERE id = ?""",
                    (status, message, time.time() + delay, source_id),
                )
            self._publish(source_id, "failed", self._running.get(source_id, 0))
        except Exception:
            logger.debug("Ignoring scan result after a library replacement", exc_info=True)
