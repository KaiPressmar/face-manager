"""A cheap fingerprint that changes whenever any writer commits to the library database.

Cached reads of the photo list used to rely on a 5 s lifetime because several
writers (geo data, backfill, favorites, alias merge, imports, shared sync) do
not invalidate the query cache. Keying a longer-lived entry on this
fingerprint makes it correct for every writer, including ones added later:
a commit always appends to the write-ahead log (or, after a checkpoint,
rewrites the main file), so the size or modification time of one of the two
files changes. An unchanged fingerprint therefore means unchanged data.
"""

from __future__ import annotations

import os
import time

from ..db import schema

# A write that lands in the same file-system timestamp tick as the reader's
# stat could leave the fingerprint unchanged. Fingerprints younger than this
# are not trusted (like git's "racy" index entries).
_RACY_WINDOW_NS = 250_000_000


def library_data_generation() -> tuple | None:
    """Return the fingerprint of the current database state, or ``None`` when it cannot be trusted."""
    base = str(schema.DB_PATH)
    parts = []
    newest = 0
    for suffix in ("", "-wal"):
        try:
            info = os.stat(base + suffix)
        except OSError:
            parts.append(None)
            continue
        parts.append((info.st_mtime_ns, info.st_size))
        newest = max(newest, info.st_mtime_ns)
    if not newest or time.time_ns() - newest < _RACY_WINDOW_NS:
        return None
    return (base, *parts)
