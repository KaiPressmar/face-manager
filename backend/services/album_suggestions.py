"""Find reviewable photo groups using locally registered capture evidence."""

from __future__ import annotations

import json
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from itertools import islice
from uuid import NAMESPACE_URL, uuid5

from ..db.schema import get_conn
from .capture_evidence import capture_evidence, distinct_capture_indexes, same_capture
from .catalog_visibility import visible_photo_sql
from .geo_query import GeoPhotoSelection, photo_selection_sql
from .journey import (
    Observation,
    _UnlocatedCapture,
    _capture_clock,
    _distance_km,
    _infer_stop_membership,
    _read_capture_time,
    build_journey,
)

MAX_YEAR = 9998
MAX_CAPTURE_ROWS = 75_000
MAX_SUGGESTIONS = 500
_MAX_UTC_ONLY_GUARDS = 2_000
_MAX_OPTIONAL = 48
_CONTEXT = timedelta(days=22)
_EVENT_GAP = timedelta(minutes=45)
_EVENT_SPAN = timedelta(hours=5)
_TRIP_SPAN = timedelta(days=21)
OptionalSimilarity = Callable[[int, set[int]], set[int]]


@dataclass(frozen=True)
class Capture:
    row: dict
    wall: datetime
    utc: datetime | None
    observed: Observation | None
    visible: bool
    eligible: bool

    @property
    def id(self) -> int:
        return self.row["image_id"]

    @property
    def no_gps(self) -> bool:
        return self.row["latitude"] is None and self.row["longitude"] is None


@dataclass(frozen=True)
class Suggestion:
    kind: str
    members: tuple[Capture, ...]
    inferred_ids: tuple[int, ...] = ()
    possible_vacation: bool = False

    @property
    def id(self) -> str:
        # Prefer observed anchors for trips. A later import normally receives
        # a higher ID, so adding an earlier capture preserves linked albums.
        anchor = min(capture.id for capture in self.members if self.kind == "event" or capture.observed)
        return uuid5(NAMESPACE_URL, f"face-manager:album-suggestion:{self.kind}:{anchor}").hex

    @property
    def dates(self) -> tuple[date, date]:
        return min(photo.wall.date() for photo in self.members), max(photo.wall.date() for photo in self.members)

    def summary(self) -> dict:
        start, end = self.dates
        label = "Reise" if self.kind == "trip" else "Ereignis"
        title = f"{label} am {start.day:02d}.{start.month:02d}.{start.year}"
        if start != end:
            title = f"{label} vom {start.day:02d}.{start.month:02d}.{start.year} bis {end.day:02d}.{end.month:02d}.{end.year}"
        return {
            "id": self.id,
            "kind": self.kind,
            "possible_vacation": self.possible_vacation,
            "start_time": min(photo.wall for photo in self.members).strftime("%H:%M"),
            "title": title,
            "from_date": start.isoformat(),
            "to_date": end.isoformat(),
            "photo_count": len(self.members),
            "cover_image_id": next((photo.id for photo in self.members if photo.observed), self.members[0].id),
            "location_hints": _location_hints(self.members),
            "reason": (
                "Zeitlich zusammenhängende Aufnahmen mit passenden Standorten"
                if self.kind == "trip"
                else "Mehrere Aufnahmen in kurzer Folge"
            ),
        }


def _location_hints(members: tuple[Capture, ...]) -> list[dict[str, float]]:
    observed = [photo.observed for photo in members if photo.observed and photo.visible]
    if not observed:
        return []

    def cell(observation):
        return round(observation.latitude, 2), round(observation.longitude, 2)

    first, last = observed[0], observed[-1]
    first_key, last_key = cell(first), cell(last)
    intermediate = {}
    for location in observed[1:-1]:
        key = cell(location)
        if key not in (first_key, last_key):
            intermediate.setdefault(key, location)
    representatives = list(intermediate.values())
    if len(representatives) > 3:
        representatives = [representatives[len(representatives) * step // 4] for step in (1, 2, 3)]
    result = [first, *representatives]
    if first_key != last_key:
        result.append(last)
    return [location.location() for location in result]


def _capture(row) -> Capture | None:
    wall = _read_capture_time(row["captured_at"])
    utc, verified = _capture_clock(row)
    utc = utc if verified else None
    eligible = wall is not None and row["capture_time_source"] not in {"conflict", "unavailable", "missing"}
    display = wall or utc
    if display is None:
        return None
    wall = display.replace(tzinfo=None)
    latitude, longitude = row["latitude"], row["longitude"]
    observed = None
    if latitude is not None and longitude is not None and -90 <= latitude <= 90 and -180 <= longitude <= 180:
        observed = Observation(
            row["image_id"], latitude, longitude, wall, utc, bool(row["visible"]) and eligible, verified
        )
    return Capture(dict(row), wall, utc, observed, bool(row["visible"]), eligible)


def _event_candidates(captures: list[Capture]):
    group = []
    anchor = None
    for photo in captures:
        if not photo.visible or not photo.eligible:
            # Hidden records can prevent connecting two incompatible places
            # without being disclosed through a suggestion.
            if photo.observed and anchor and _distance_km(anchor, photo.observed) > 5:
                yield group
                group, anchor = [], None
            continue
        if group:
            first, previous = group[0], group[-1]
            incompatible_time = (
                photo.utc is not None
                and previous.utc is not None
                and not timedelta() <= photo.utc - previous.utc <= _EVENT_GAP
            )
            if (
                photo.wall - previous.wall > _EVENT_GAP
                or photo.wall - first.wall > _EVENT_SPAN
                or incompatible_time
                or (anchor and photo.observed and _distance_km(anchor, photo.observed) > 5)
            ):
                yield group
                group, anchor = [], None
        group.append(photo)
        anchor = anchor or photo.observed
    yield group


def _events(captures: list[Capture]):
    for group in _event_candidates(captures):
        if len(group) < 4:
            continue
        evidence = [capture_evidence(photo.row) for photo in group]
        if sum(1 for _ in islice(distinct_capture_indexes(evidence), 3)) == 3:
            yield Suggestion("event", tuple(group))


def _observed_trips(stops: list[dict], photos: dict[int, Capture], guards: list[Observation]):
    guard_times = [photo.utc_time for photo in guards]
    run = []
    for stop in stops:
        if stop["uncertain"] or not photos[int(stop["id"])].utc:
            yield run
            run = []
            continue
        if run:
            previous = run[-1]
            arrival = datetime.fromisoformat(stop["start_utc"])
            departure = datetime.fromisoformat(previous["end_utc"])
            gap = arrival - departure
            span = datetime.fromisoformat(stop["end_utc"]) - datetime.fromisoformat(run[0]["start_utc"])
            before = photos[int(previous["id"])].observed
            after = photos[int(stop["id"])].observed
            distance = _distance_km(before, after)
            detour = any(
                min(_distance_km(before, photo), _distance_km(after, photo)) > 20
                for photo in guards[bisect_left(guard_times, departure) : bisect_right(guard_times, arrival)]
            )
            if (
                gap < timedelta()
                or gap > timedelta(days=2)
                or detour
                or (previous["section"] != stop["section"] and distance > 20)
                or (distance > 200 and distance > 1100 * (gap.total_seconds() / 3600))
                or span > _TRIP_SPAN
            ):
                yield run
                run = []
        run.append(stop)
    yield run


def _day_outing(located: list[Capture]) -> bool:
    """A long leg or a documented return after a sustained stop away from home base."""
    origin = located[0].observed
    distances = [_distance_km(origin, photo.observed) for photo in located]
    if max(distances) >= 60:
        return True
    if distances[-1] > 5:
        return False
    # Short outings need more evidence than one remote GPS reading.
    away = [photo for photo, km in zip(located, distances) if km >= 15]
    return len(away) >= 3 and away[-1].utc - away[0].utc >= timedelta(minutes=30)


def _trips(captures: list[Capture]):
    photos = {photo.id: photo for photo in captures if photo.visible and photo.eligible}
    observations = [photo.observed for photo in captures if photo.observed is not None]
    unlocated = [
        _UnlocatedCapture(
            photo.id,
            photo.wall,
            photo.utc,
            photo.visible and photo.eligible and photo.no_gps and photo.utc is not None,
        )
        for photo in captures
        if photo.observed is None
    ]
    journey = build_journey(observations)
    _infer_stop_membership(journey, observations, unlocated)
    guards = sorted(
        (photo for photo in observations if not photo.in_area and photo.utc_time),
        key=lambda photo: photo.utc_time,
    )
    for stops in _observed_trips(journey["stops"], photos, guards):
        if not stops:
            continue
        members = tuple(photos[image_id] for stop in stops for image_id in stop["image_ids"])
        located = [photo for photo in members if photo.observed]
        days = {photo.wall.date() for photo in located}
        if len(located) < 2 or (len(days) < 2 and not _day_outing(located)):
            continue
        inferred = tuple(image_id for stop in stops for image_id in stop["inferred_image_ids"])
        yield Suggestion("trip", members, inferred, len(days) >= 2)


def _years(conn) -> list[int]:
    rows = conn.execute(
        f"""SELECT DISTINCT substr(i.captured_at, 1, 4) AS year FROM image i
            WHERE i.captured_at IS NOT NULL AND i.captured_at GLOB '[0-9][0-9][0-9][0-9]-*'
                AND {visible_photo_sql("i.id")}
            ORDER BY year DESC"""
    )
    return [int(row[0]) for row in rows if 1 <= int(row[0]) <= MAX_YEAR]


def _captures(conn, year: int) -> tuple[list[Capture], bool]:
    start = date.fromordinal(max(1, date(year, 1, 1).toordinal() - _CONTEXT.days))
    end = date(year + 1, 1, 1) + _CONTEXT
    rows = conn.execute(
        f"""SELECT i.id AS image_id, i.latitude, i.longitude, i.captured_at, i.captured_at_utc,
                   i.capture_time_source, i.content_hash, i.visual_hash, i.directory,
                   {visible_photo_sql("i.id")} AS visible
            FROM image i
            WHERE i.captured_at >= ? AND i.captured_at < ?
            ORDER BY i.captured_at DESC, i.id DESC LIMIT ?""",
        (start.isoformat(), end.isoformat(), MAX_CAPTURE_ROWS + 1),
    ).fetchall()
    truncated = len(rows) > MAX_CAPTURE_ROWS
    # Keep the latest full date. The extra row can fall in the middle of a day.
    cutoff = rows[-1]["captured_at"][:10] if truncated else ""
    captures = [photo for row in reversed(rows) if row["captured_at"][:10] > cutoff and (photo := _capture(row))]
    # A geocoded photo with UTC but no display time cannot create a stop.
    # It can still contradict an apparent gap between two visible anchors.
    guards = conn.execute(
        f"""SELECT i.id AS image_id, i.latitude, i.longitude, i.captured_at, i.captured_at_utc,
                   i.capture_time_source, i.content_hash, i.visual_hash, i.directory,
                   {visible_photo_sql("i.id")} AS visible
            FROM image i
            WHERE i.captured_at IS NULL AND i.captured_at_utc IS NOT NULL
                AND i.latitude IS NOT NULL AND i.longitude IS NOT NULL
                AND substr(i.captured_at_utc, 1, 10) >= ? AND substr(i.captured_at_utc, 1, 10) < ?
            LIMIT ?""",
        (max(start.isoformat(), cutoff), end.isoformat(), _MAX_UTC_ONLY_GUARDS + 1),
    ).fetchall()
    if len(guards) > _MAX_UTC_ONLY_GUARDS:
        # The unseen records may contradict the suggested route.
        return [], True
    if guards:
        captures.extend(photo for row in guards if (photo := _capture(row)))
        captures.sort(key=lambda photo: (photo.wall, photo.id))
    return captures, truncated


def _suggestions(captures, year: int):
    result = (*_events(captures), *_trips(captures))
    return sorted(
        (item for item in result if item.dates[0].year <= year <= item.dates[1].year),
        key=lambda item: (item.dates[1], item.kind == "trip", max(photo.wall for photo in item.members), item.id),
        reverse=True,
    )


def list_suggestions(year: int | None):
    with closing(get_conn()) as conn:
        conn.execute("BEGIN")
        years = _years(conn)
        if year is None:
            year = years[0] if years else None
        if year is None:
            return {"years": years, "year": None, "suggestions": [], "truncated": False}
        captures, truncated = _captures(conn, year)
    suggestions = _suggestions(captures, year)
    return {
        "years": years,
        "year": year,
        "suggestions": [item.summary() for item in suggestions[:MAX_SUGGESTIONS]],
        "truncated": truncated or len(suggestions) > MAX_SUGGESTIONS,
    }


def list_visits(selection: GeoPhotoSelection, year: int | None):
    """Find GPS days and intersect complete library events with their matching photo IDs."""
    where, params = photo_selection_sql(selection, require_coordinates=True)
    days = []
    years = []
    with closing(get_conn()) as conn:
        conn.execute("BEGIN")
        # Keep the full calendar even if the suggestion engine caps its capture window.
        rows = conn.execute(
            f"""SELECT substr(i.captured_at, 1, 10) AS day, COUNT(*) AS photo_count, MAX(i.id) AS cover_image_id
                FROM image i WHERE {where} AND i.captured_at IS NOT NULL
                GROUP BY day ORDER BY day DESC""",
            params,
        )
        for row in rows:
            try:
                day = date.fromisoformat(row["day"])
            except ValueError:
                continue
            if day.year > MAX_YEAR:
                continue
            if not years or years[-1] != day.year:
                years.append(day.year)
            if year is None:
                year = day.year
            if day.year == year:
                days.append(
                    {
                        "date": day.isoformat(),
                        "photo_count": row["photo_count"],
                        "cover_image_id": row["cover_image_id"],
                    }
                )
        if not days:
            return {"years": years, "year": year, "days": [], "suggestions": [], "truncated": False}

        # The same descending order and cap as _captures ensure every possible
        # member is covered, without materializing IDs for the entire library.
        matched = {
            row[0]
            for row in conn.execute(
                f"""SELECT i.id FROM image i WHERE {where} AND i.captured_at >= ? AND i.captured_at < ?
                    ORDER BY i.captured_at DESC, i.id DESC LIMIT ?""",
                (*params, date(year, 1, 1).isoformat(), date(year + 1, 1, 1).isoformat(), MAX_CAPTURE_ROWS),
            )
        }
        captures, truncated = _captures(conn, year)
    suggestions = []
    for item in _suggestions(captures, year):
        by_month = Counter(photo.wall.date().isoformat()[:7] for photo in item.members if photo.id in matched)
        if not by_month:
            continue
        if len(suggestions) == MAX_SUGGESTIONS:
            truncated = True
            break
        suggestions.append(
            {**item.summary(), "matching_count": sum(by_month.values()), "matching_months": dict(by_month)}
        )
    return {"years": years, "year": year, "days": days, "suggestions": suggestions, "truncated": truncated}


def _trusted_people(conn, photos: set[int]):
    people = defaultdict(set)
    for row in conn.execute(
        """SELECT f.image_id, m.trusted_person_id
           FROM json_each(?) selected
           JOIN face f ON f.image_id = selected.value
           JOIN face_assignment_metadata m ON m.face_id = f.id
           JOIN cluster c ON c.id = f.cluster_id AND c.person_id = m.trusted_person_id
           WHERE f.review_status = 'active' AND m.provenance IN ('manual', 'accepted')""",
        (json.dumps(sorted(photos)),),
    ):
        people[row["image_id"]].add(row["trusted_person_id"])
    return people


def _nearby_unlocated(suggestion: Suggestion, captures: list[Capture]):
    # Optional additions must lie inside a verified time window between
    # actual members. They can never extend a group or anchor more matches.
    anchors = sorted(
        (photo for photo in suggestion.members if photo.utc and (photo.observed or suggestion.kind == "event")),
        key=lambda photo: (photo.utc, photo.id),
    )
    member_ids = {photo.id for photo in suggestion.members}
    instants = [photo.utc for photo in anchors]
    if len(anchors) < 2:
        return {}
    contradictory = sorted(
        photo.utc for photo in captures if photo.utc and photo.observed and photo.id not in member_ids
    )
    candidates = {}
    for photo in captures:
        if not photo.visible or not photo.eligible or not photo.no_gps or not photo.utc or photo.id in member_ids:
            continue
        index = bisect_left(instants, photo.utc)
        if not 0 < index < len(anchors) or instants[index] == photo.utc:
            continue
        before, after = anchors[index - 1], anchors[index]
        if after.utc - before.utc > timedelta(hours=4) or bisect_left(contradictory, before.utc) != bisect_right(
            contradictory, after.utc
        ):
            continue
        if min(photo.utc - before.utc, after.utc - photo.utc) <= timedelta(minutes=35):
            candidates[photo.id] = (before, after)
            if len(candidates) >= _MAX_OPTIONAL:
                break
    return candidates


def get_suggestion(year: int, suggestion_id: str, similar: OptionalSimilarity | None = None):
    with closing(get_conn()) as conn:
        conn.execute("BEGIN")
        captures, _ = _captures(conn, year)
        suggestion = next((item for item in _suggestions(captures, year) if item.id == suggestion_id), None)
        if suggestion is None:
            return None
        nearby = _nearby_unlocated(suggestion, captures)
        reference_ids = {photo.id for pair in nearby.values() for photo in pair}
        people = _trusted_people(conn, reference_ids | nearby.keys()) if nearby else {}
    visual_matches = set()
    if similar:
        # Limit the total comparisons and compare each candidate only to
        # its own nearby references.
        by_reference = defaultdict(set)
        for photo_id, anchors in nearby.items():
            for anchor in anchors:
                by_reference[anchor.id].add(photo_id)
        for reference_id, eligible in sorted(by_reference.items(), key=lambda entry: (-len(entry[1]), entry[0]))[:4]:
            visual_matches.update(similar(reference_id, eligible) & eligible)
    optional = []
    for photo_id, (before, after) in nearby.items():
        joint = people.get(photo_id, set()) & people.get(before.id, set()) & people.get(after.id, set())
        people_match = len(joint) >= 2 and not same_capture(capture_evidence(before.row), capture_evidence(after.row))
        if people_match or photo_id in visual_matches:
            signals = ["Ähnliche Aufnahmen"] if photo_id in visual_matches else []
            if people_match:
                signals.append("dieselben bestätigten Personen" if signals else "Dieselben bestätigten Personen")
            optional.append({"id": photo_id, "reason": " und ".join(signals) + " im selben Zeitraum"})
    return {
        **suggestion.summary(),
        "image_ids": [photo.id for photo in suggestion.members],
        "optional_images": optional,
        "inferred_ids": list(suggestion.inferred_ids),
    }
