"""Classify retryable SQLite write contention across supported runtimes."""

import sqlite3


def sqlite_is_busy(error: sqlite3.OperationalError) -> bool:
    code = getattr(error, "sqlite_errorcode", None)
    if code is not None:
        return (code & 0xFF) in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}
    # Python 3.10 does not expose SQLite result codes.
    message = str(error).casefold()
    lock, _, _detail = message.partition(":")
    return lock in {"database is busy", "database is locked", "database table is locked", "database schema is locked"}
