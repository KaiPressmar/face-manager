import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import date

from ..config import get_data_root


UiPreferences = dict[str, str | bool]

_PREFERENCE_CHOICES = {
    "map_style": ("standard", "landscape", "satellite"),
    "map_online_details": (False, True),
    "map_country_names": (False, True),
    "photo_date_grouping": ("none", "year", "month", "day"),
    "photo_folder_grouping": (False, True),
    "image_grid_size": ("xsmall", "small", "medium", "large"),
    "photo_gallery_details_open": (False, True),
    "photo_gallery_details_width": ("narrow", "medium", "wide"),
    "photo_work_idle_acceleration": (False, True),
    "model_setup_v1_dismissed": (False, True),
    "model_setup_v2_dismissed": (False, True),
    "help_introduction_seen": (False, True),
    "help_introduction_v2": (
        "not_started",
        *(f"step_{number}" for number in range(1, 8)),
        "completed",
        "skipped",
    ),
    # Which face frames the photo view draws; the client treats a missing value as "all".
    "photo_face_overlay_mode": ("all", "assigned", "none"),
}

_SAVED_FILTER_LIMIT = 60
_SAVED_FILTER_KEYS = {"photos": "saved_photo_filters", "review": "saved_review_filters"}


class SavedFilterConflict(Exception):
    pass


def _bounded_text(value: object, limit: int, *, empty: bool = True) -> bool:
    return isinstance(value, str) and len(value) <= limit and (empty or bool(value.strip()))


def _iso_day(value: object) -> bool:
    if not isinstance(value, str) or len(value) != 10:
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _valid_saved_filter(value: object, kind: str) -> bool:
    if not isinstance(value, dict) or set(value) != {"id", "libraryId", "name", "filter"}:
        return False
    if not all(
        _bounded_text(value[field], limit, empty=False)
        for field, limit in (("id", 100), ("libraryId", 200), ("name", 64))
    ):
        return False
    predicates = value["filter"]
    if not isinstance(predicates, dict) or not _bounded_text(predicates.get("search"), 1024):
        return False
    if kind == "review":
        return set(predicates) == {"view", "search"} and predicates["view"] in (
            "suggestions",
            "open",
            "people",
            "archive",
        )
    required = {"search", "folders", "persons", "statuses"}
    date_fields = {"fromDate", "toDate"}
    if not required <= predicates.keys() or predicates.keys() - (required | date_fields | {"favoritesOnly"}):
        return False
    if "favoritesOnly" in predicates and type(predicates["favoritesOnly"]) is not bool:
        return False
    if any(not _iso_day(predicates[field]) for field in date_fields & predicates.keys()):
        return False
    if "fromDate" in predicates and "toDate" in predicates and predicates["fromDate"] > predicates["toDate"]:
        return False
    for field in ("folders", "persons", "statuses"):
        entries = predicates[field]
        if not isinstance(entries, list) or len(entries) > 100:
            return False
        if not all(_bounded_text(entry, 4096, empty=False) for entry in entries):
            return False
    return all(status in ("active", "unknown_person", "not_face", "unassigned") for status in predicates["statuses"])


def validate_ui_preferences(values: object) -> UiPreferences:
    if not isinstance(values, dict):
        raise ValueError("Die Anzeigeeinstellungen müssen als Objekt angegeben werden.")
    for name, value in values.items():
        if type(value) not in (str, bool) or value not in _PREFERENCE_CHOICES.get(name, ()):
            raise ValueError("Eine Anzeigeeinstellung ist unbekannt oder ungültig.")
    return values


@contextmanager
def _connect():
    root = get_data_root()
    root.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(root / "ui-preferences.sqlite", timeout=1)) as connection, connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS ui_preferences (
                name TEXT PRIMARY KEY NOT NULL,
                value TEXT NOT NULL
            )
        """)
        yield connection


def _read(connection: sqlite3.Connection) -> UiPreferences:
    rows = connection.execute(
        "SELECT name, value FROM ui_preferences WHERE name NOT IN (?, ?)", tuple(_SAVED_FILTER_KEYS.values())
    )
    return {name: json.loads(value) for name, value in rows}


def load_ui_preferences() -> UiPreferences:
    with _connect() as connection:
        return _read(connection)


def update_ui_preferences(values: UiPreferences, *, only_if_absent: bool = False) -> UiPreferences:
    conflict_action = "DO NOTHING" if only_if_absent else "DO UPDATE SET value = excluded.value"
    with _connect() as connection:
        connection.executemany(
            f"INSERT INTO ui_preferences (name, value) VALUES (?, ?) ON CONFLICT(name) {conflict_action}",
            ((name, json.dumps(value)) for name, value in values.items()),
        )
        return _read(connection)


def _read_filters(connection: sqlite3.Connection, key: str) -> list[dict]:
    row = connection.execute("SELECT value FROM ui_preferences WHERE name = ?", (key,)).fetchone()
    return json.loads(row[0]) if row else []


def list_saved_filters(kind: str, library_id: str) -> list[dict]:
    with _connect() as connection:
        return [
            entry for entry in _read_filters(connection, _SAVED_FILTER_KEYS[kind]) if entry["libraryId"] == library_id
        ]


def change_saved_filter(kind: str, library_id: str, change: object) -> list[dict]:
    if not isinstance(change, dict) or not _bounded_text(change.get("id"), 100, empty=False):
        raise ValueError("Ein gespeicherter Filter ist ungültig.")
    action = change.get("action")
    filter_id = change["id"]
    fields = {"action", "id"}
    entry = None
    if action == "create" and change.keys() == fields | {"name", "filter"}:
        entry = {"id": filter_id, "libraryId": library_id, "name": change["name"], "filter": change["filter"]}
        if not _valid_saved_filter(entry, kind):
            raise ValueError("Ein gespeicherter Filter ist ungültig.")
    elif action == "rename" and change.keys() == fields | {"name"}:
        if not _bounded_text(change["name"], 64, empty=False):
            raise ValueError("Der Name des Filters ist ungültig.")
    elif action != "delete" or change.keys() != fields:
        raise ValueError("Die Aktion für den gespeicherten Filter ist ungültig.")

    key = _SAVED_FILTER_KEYS[kind]
    with _connect() as connection:
        # Acquire the write lock before reading so independent edits from
        # different windows can never replace an older version of the list.
        connection.execute("BEGIN IMMEDIATE")
        entries = _read_filters(connection, key)
        scoped = [item for item in entries if item["libraryId"] == library_id]
        existing = next((item for item in scoped if item["id"] == filter_id), None)
        if action in ("create", "rename"):
            name = change["name"].strip()
            if any(item["name"].strip().casefold() == name.casefold() and item["id"] != filter_id for item in scoped):
                raise SavedFilterConflict("Diesen Namen gibt es bereits.")
            if action == "create":
                entry["name"] = name
                if existing == entry:
                    return scoped  # Safe to retry after an interrupted response.
                if any(item["id"] == filter_id for item in entries):
                    raise SavedFilterConflict("Der Filter konnte nicht erneut angelegt werden.")
                if len(scoped) >= _SAVED_FILTER_LIMIT:
                    raise SavedFilterConflict("Die Höchstzahl gespeicherter Filter ist erreicht.")
                entries.append(entry)
            elif existing:
                existing["name"] = name
            else:
                raise SavedFilterConflict("Der Filter ist nicht mehr verfügbar.")
        elif existing:
            entries.remove(existing)
        connection.execute(
            """
            INSERT INTO ui_preferences (name, value) VALUES (?, ?)
            ON CONFLICT(name) DO UPDATE SET value = excluded.value
        """,
            (key, json.dumps(entries)),
        )
        return [item for item in entries if item["libraryId"] == library_id]
