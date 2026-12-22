"""Keep the last computed face scores on disk so that "Pro Person" is ready after a restart.

A full scoring pass takes many seconds in a large library. The published result
is written to a derived file in the data folder, next to the library and outside
it, so backups and restores never carry it. A later process uses the file only
when it was written by the same app version and scoring parameters for inputs
with the same digest (``suggestion_inputs``), which covers the faces, named
people, human decisions and settings. Anything else, including a damaged or
oversized file, is ignored and the scores are computed as before.

The file is a cache, never a record of decisions: listings and accepts still
check every face against the library (``_still_proposable``, ``accept_person_batch``).
It is JSON, one record per line and gzip-compressed, never pickle. Issued tokens
embed the epoch of the running process, so a loaded snapshot takes the current one.
"""

from __future__ import annotations

import dataclasses
import gzip
import json
import logging
import os
import tempfile
import zlib
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from ..config import APP_VERSION
from ..db import schema
from . import person_mixed_groups

FORMAT = 2
FILE_NAME = "person-face-scores.v1.json.gz"
# Large libraries need a few MB; anything far beyond that is not worth reading at start.
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_DATA_BYTES = 512 * 1024 * 1024
_MAX_LINE_BYTES = 64 * 1024 * 1024
_NAMED_PER_LINE = 4096
logger = logging.getLogger("face_manager.person_face_score_store")


def store_path() -> Path:
    return Path(schema.DB_PATH).parent / "cache" / FILE_NAME


def _scoring():
    from . import person_face_scoring  # It imports this module.

    return person_face_scoring


def algorithm_version() -> str:
    """The app version, the scoring parameters and the stored layout; any change recomputes."""
    scoring = _scoring()
    parameters = {
        name: getattr(scoring, name)
        for name in (
            "NEIGHBOURS",
            "MIN_VOTES",
            "MAX_DISTANCE",
            "MIN_MARGIN",
            "APPEARANCE_MODES",
            "_BURST_SECONDS",
            "_CANDIDATES",
            "_CANDIDATE_ORDER",
            "_MODE_ITERATIONS",
            "_ATYPICAL_DISTANCE",
            "_COMPONENT_LINK",
            "FOREIGN_GROUP_DISTANCE",
            "FOREIGN_GROUP_MIN_FACES",
            "_SUGGEST_GROUP_DISTANCE",
            "CORE_REFERENCE_FACES",
        )
    }
    parameters.update(
        {
            f"mixed.{name}": getattr(person_mixed_groups, name)
            for name in (
                "SPLIT_DISTANCE",
                "SPLIT_ITERATIONS",
            )
        }
    )
    layout = {
        cls.__name__: [item.name for item in dataclasses.fields(cls)]
        for cls in (scoring._Proposal, scoring._Outlier, scoring._ForeignGroup, scoring._Core)
    }
    return json.dumps([FORMAT, APP_VERSION, parameters, layout], sort_keys=True)


def _database_name() -> str:
    return Path(schema.DB_PATH).name


def _plain(value):
    if isinstance(value, np.generic):
        return value.item()
    raise TypeError(f"Cannot store {type(value).__name__}")


def _row(item) -> list:
    return [getattr(item, field.name) for field in dataclasses.fields(item)]


def _records(snapshot):
    for person_id, items in snapshot.proposals.items():
        yield ["proposals", person_id, [_row(item) for item in items]]
    for person_id, items in snapshot.outliers.items():
        yield ["outliers", person_id, [_row(item) for item in items]]
    for person_id, items in snapshot.foreign_groups.items():
        yield ["foreign_groups", person_id, [_row(item) for item in items]]
    for person_id, core in snapshot.cores.items():
        yield ["cores", person_id, _row(core)]
    if snapshot.reference_captures:
        yield ["captures", None, sorted(snapshot.reference_captures.items())]
    named = list(snapshot.named.items())
    for start in range(0, len(named), _NAMED_PER_LINE):
        yield ["named", None, named[start : start + _NAMED_PER_LINE]]


def save_snapshot(snapshot) -> bool:
    """Replace the stored scores with ``snapshot``; failures only cost the next start a pass.

    Only a complete snapshot is stored: one whose outliers are still pending is not.
    """
    if snapshot.inputs is None or snapshot.outliers is None:
        return False
    header = {
        "format": FORMAT,
        "algorithm": algorithm_version(),
        "database": _database_name(),
        "inputs": snapshot.inputs,
        "generation": snapshot.generation,
        "stats": snapshot.stats,
        "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    # Encode record by record: each call holds the interpreter only briefly.
    compressor = zlib.compressobj(6, zlib.DEFLATED, 31)

    def encode(record):
        return compressor.compress(json.dumps(record, default=_plain, separators=(",", ":")).encode() + b"\n")

    parts, size, count = [], 0, 0
    for record in [header, *_records(snapshot)]:
        count += 1
        parts.append(encode(record))
        size += len(parts[-1])
        if size > MAX_FILE_BYTES:
            break
    else:
        parts += [encode(["end", None, count]), compressor.flush()]
        size += len(parts[-2]) + len(parts[-1])
    if size > MAX_FILE_BYTES:
        logger.warning("Face scores not stored: more than %d MB", MAX_FILE_BYTES // (1024 * 1024))
        discard_snapshot()
        return False
    path = store_path()
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix=f".{FILE_NAME}.", suffix=".tmp", dir=path.parent)
        with os.fdopen(descriptor, "wb") as handle:
            for part in parts:
                handle.write(part)
        os.replace(temporary, path)
        temporary = None
    except OSError:
        logger.warning("Could not store face scores at %s", path, exc_info=True)
        return False
    finally:
        if temporary is not None:
            Path(temporary).unlink(missing_ok=True)
    return True


def discard_snapshot() -> None:
    """Remove the stored scores, for example before another library replaces this one."""
    try:
        store_path().unlink(missing_ok=True)
    except OSError:
        logger.warning("Could not remove stored face scores", exc_info=True)


class _Unusable(ValueError):
    pass


def _lines(handle):
    total = 0
    while True:
        line = handle.readline(_MAX_LINE_BYTES + 1)
        if not line:
            return
        total += len(line)
        if len(line) > _MAX_LINE_BYTES or total > MAX_DATA_BYTES or not line.endswith(b"\n"):
            raise _Unusable("record too large or cut off")
        yield json.loads(line)


def _decode(lines, header, epoch, generation, inputs):
    scoring = _scoring()
    proposals, outliers, foreign_groups, named, cores, captures = {}, {}, {}, {}, {}, {}
    count = 1  # The header.
    for kind, person_id, items in lines:
        if kind == "end":
            if items != count:
                raise _Unusable("record count differs")
            break
        count += 1
        if kind == "named":
            named.update((int(face_id), tuple(key)) for face_id, key in items)
            continue
        if kind == "captures":
            captures.update((int(pid), int(count)) for pid, count in items)
            continue
        person_id = int(person_id)
        if kind == "proposals":
            proposals[person_id] = [scoring._Proposal(*row) for row in items]
            for item in proposals[person_id]:
                item.box = tuple(item.box)
        elif kind == "outliers":
            outliers[person_id] = [scoring._Outlier(*row) for row in items]
        elif kind == "foreign_groups":
            foreign_groups[person_id] = [scoring._ForeignGroup(*row) for row in items]
            for group in foreign_groups[person_id]:
                group.faces = [tuple(face) for face in group.faces]
        elif kind == "cores":
            cores[person_id] = scoring._Core(*items)
            cores[person_id].preview = [tuple(face) for face in cores[person_id].preview]
        else:
            raise _Unusable(f"unknown record {kind!r}")
    else:
        raise _Unusable("end marker missing")
    digests = {
        person_id: scoring._digest(person_id, [item.face_id for item in items])
        for person_id, items in proposals.items()
    }
    return scoring._Snapshot(
        epoch,
        generation,
        proposals,
        digests,
        outliers,
        dict(header["stats"]),
        foreign_groups=foreign_groups,
        named=named,
        inputs=inputs,
        cores=cores,
        reference_captures=captures,
    )


def load_snapshot(epoch: str, generation: int, inputs: int):
    """Return the stored scores for these inputs as a snapshot of ``epoch`` and ``generation``, or None."""
    path = store_path()
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            logger.warning("Ignoring stored face scores: file larger than %d MB", MAX_FILE_BYTES // (1024 * 1024))
            discard_snapshot()
            return None
    except FileNotFoundError:
        return None
    except OSError:
        logger.warning("Could not read stored face scores", exc_info=True)
        return None
    try:
        with gzip.open(path, "rb") as handle:
            lines = _lines(handle)
            header = next(lines, None)
            if not isinstance(header, dict) or (
                header.get("format"),
                header.get("algorithm"),
                header.get("database"),
                header.get("inputs"),
            ) != (FORMAT, algorithm_version(), _database_name(), inputs):
                return None
            snapshot = _decode(lines, header, epoch, generation, inputs)
    except FileNotFoundError:
        return None
    except (OSError, EOFError, zlib.error, ValueError, TypeError, KeyError, AttributeError) as error:
        logger.warning("Ignoring damaged stored face scores: %s", error)
        discard_snapshot()
        return None
    return snapshot
