"""Identify photo copies and near-bursts without relying on filesystem dates."""

from dataclasses import dataclass
from datetime import datetime, timezone


_BURST_SECONDS = 3


@dataclass(frozen=True)
class CaptureEvidence:
    image_id: int | None
    content_hash: str | None
    visual_hash: str | None
    directory: str | None
    instant: datetime | None
    video_time_ms: int | None = None


def exact_capture_keys(capture, image_id=None):
    """Return namespaced exact identities, excluding any capture time."""
    if isinstance(capture, CaptureEvidence):
        fields = (
            ("image", image_id if image_id is not None else capture.image_id),
            ("content", capture.content_hash or None),
            ("visual", capture.visual_hash or None),
        )
    else:
        fields = (("image", image_id), ("capture", capture))
    return tuple((kind, value) for kind, value in fields if value is not None)


def coordinate_keys(capture: CaptureEvidence, image_id=None):
    """Keep simultaneous faces comparable while distinct frames share capture evidence."""
    keys = exact_capture_keys(capture, image_id)
    if capture.video_time_ms is None:
        return keys
    return tuple((kind, (value, capture.video_time_ms)) for kind, value in keys)


def capture_evidence(row) -> CaptureEvidence:
    def value(key):
        try:
            return row[key]
        except (IndexError, KeyError):
            return None

    instant = None
    for field in ("captured_at_utc", "captured_at"):
        timestamp = value(field)
        if isinstance(timestamp, str) and timestamp:
            try:
                instant = datetime.fromisoformat(timestamp[:-1] + "+00:00" if timestamp.endswith("Z") else timestamp)
            except ValueError:
                continue
            if instant.tzinfo is None and field == "captured_at_utc":
                instant = instant.replace(tzinfo=timezone.utc)
            elif instant.tzinfo is not None:
                instant = instant.astimezone(timezone.utc)
            break
    if value("capture_time_source") in ("conflict", "unavailable"):
        instant = None
    return CaptureEvidence(
        value("image_id"),
        value("content_hash") or None,
        value("visual_hash") or None,
        value("directory") or None,
        instant,
        value("video_time_ms"),
    )


def same_capture(first, second) -> bool:
    if first is None or second is None:
        return False
    if not (isinstance(first, CaptureEvidence) and isinstance(second, CaptureEvidence)):
        return first == second
    if any(
        left is not None and left == right
        for left, right in (
            (first.image_id, second.image_id),
            (first.content_hash, second.content_hash),
            (first.visual_hash, second.visual_hash),
        )
    ):
        return True
    return (
        first.directory is not None
        and first.directory == second.directory
        and first.instant is not None
        and second.instant is not None
        and first.instant.tzinfo == second.instant.tzinfo
        and abs((first.instant - second.instant).total_seconds()) <= _BURST_SECONDS
    )


def distinct_capture_indexes(evidence):
    """Keep the first evidence for each copy or near-burst, in preference order."""
    exact = set()
    buckets = {}
    for index, item in enumerate(evidence):
        keys = set(exact_capture_keys(item))
        already_seen = bool(keys & exact)
        exact.update(keys)
        if already_seen:
            continue
        if item.directory is not None and item.instant is not None:
            seconds = (item.instant.replace(tzinfo=None) - datetime(1970, 1, 1)).total_seconds()
            window = int(seconds // _BURST_SECONDS)
            bucket = (item.directory, item.instant.tzinfo)
            if any(
                same_capture(item, candidate)
                for nearby in (window - 1, window, window + 1)
                for candidate in buckets.get((*bucket, nearby), ())
            ):
                continue
            buckets.setdefault((*bucket, window), []).append(item)
        yield index
