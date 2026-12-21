"""Open configured library connections without deciding recovery or migrations."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from ..services.person_names import normalize_person_name_key, person_name_sort_key, person_search_text


_connection_busy_timeout = ContextVar[int | None]("connection_busy_timeout", default=None)


@contextmanager
def sqlite_busy_timeout(milliseconds: int) -> Iterator[None]:
    """Set the wait budget for SQLite connections opened by this operation."""
    token = _connection_busy_timeout.set(milliseconds)
    try:
        yield
    finally:
        _connection_busy_timeout.reset(token)


def open_library_connection(path: str | Path) -> sqlite3.Connection:
    """Open and configure SQLite; leave recovery and initialization to the caller."""
    from ..services.catalog_visibility import register_catalog_functions

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    budget = _connection_busy_timeout.get()
    conn = sqlite3.connect(path, timeout=30 if budget is None else budget / 1000)
    try:
        conn.row_factory = sqlite3.Row
        register_catalog_functions(conn)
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
