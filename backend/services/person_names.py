"""Split full person names into parts and compute short, unique labels.

This module depends only on the standard library so the schema migration can
import it without creating import cycles.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from typing import NamedTuple

MAX_PERSON_NAME_PART_LENGTH = 255

NAME_PARTICLES = frozenset(
    {
        "von",
        "vom",
        "van",
        "de",
        "der",
        "den",
        "del",
        "della",
        "di",
        "da",
        "du",
        "le",
        "la",
        "zu",
        "zur",
        "zum",
        "ten",
        "ter",
        "dos",
        "das",
    }
)
_TITLES = frozenset({"dr.", "dr", "prof.", "prof", "med."})
_SALUTATIONS = frozenset({"herr", "frau"})
_KINSHIP_WORDS = frozenset(
    {
        "oma",
        "opa",
        "uroma",
        "uropa",
        "omi",
        "opi",
        "tante",
        "onkel",
        "mama",
        "papa",
        "mutti",
        "vati",
    }
)
_GROUP_WORDS = frozenset({"und", "u."})
_GROUP_CHARACTERS = frozenset("&+/")
_QUOTE_PAIRS = (
    ('"', '"'),
    ("„", "“"),
    ("„", "”"),
    ("“", "”"),
    ("”", "”"),
    ("‚", "‘"),
    ("‘", "’"),
    ("«", "»"),
    ("»", "«"),
    ("‹", "›"),
    ("›", "‹"),
)
_QUOTED_NICKNAME = re.compile(
    "|".join(f"{re.escape(start)}([^{re.escape(start + end)}]+){re.escape(end)}" for start, end in _QUOTE_PAIRS)
)
_PARENTHETICAL = re.compile(r"\([^()]*\)")
_WHITESPACE = re.compile(r"\s+")
_LABEL_SEPARATORS = frozenset("- '’‐‑")


class NameParts(NamedTuple):
    first: str | None
    last: str | None
    nickname: str | None
    needs_review: bool


def clean_person_name_part(value: str | None) -> str | None:
    """Return a stored name part: NFC, trimmed, single spaces, empty as None."""
    if value is None:
        return None
    cleaned = _WHITESPACE.sub(" ", unicodedata.normalize("NFC", str(value))).strip()
    return cleaned or None


def person_label_key(value: str | None) -> str:
    """Compare labels case-insensitively; accents stay significant."""
    return _WHITESPACE.sub(" ", unicodedata.normalize("NFC", value or "").casefold()).strip()


def normalize_person_name_key(name: str | None) -> str:
    """Normalize a person name for case-insensitive deduplication."""
    return (name or "").strip().casefold()


def person_name_sort_key(name: str | None) -> str:
    """Group accented names with their base letters in the person directory."""
    return search_key(name)


def person_search_text(first_name, last_name, nickname, name) -> str:
    """Return accent- and case-insensitive text covering every name part."""
    text = " ".join(part for part in (first_name, last_name, nickname, name) if part)
    return search_key(text)


def search_key(value: str | None) -> str:
    """Fold case and accents like the directory's person_name_sort_key."""
    decomposed = unicodedata.normalize("NFD", (value or "").strip().casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _join(words: list[str]) -> str | None:
    return " ".join(words) or None


def _is_group_or_not_a_name(words: list[str], text: str) -> bool:
    if any(char.isdigit() for char in text) or any(char in _GROUP_CHARACTERS for char in text):
        return True
    if any(word.casefold() in _GROUP_WORDS for word in words):
        return True
    if words and words[0].casefold() == "familie":
        return True
    return any(not any(char.isalpha() for char in word) for word in words)


def _distribute_words(words: list[str]) -> tuple[str | None, str | None, bool]:
    """Rule 8: assign words to first and last name."""
    if not words:
        return None, None, False
    if len(words) == 1:
        return words[0], None, False
    if len(words) == 2:
        return words[0], words[1], False
    start = len(words) - 1
    while start > 1 and words[start - 1].casefold() in NAME_PARTICLES:
        start -= 1
    particles = words[start:-1]
    first_words = words[:start]
    review = len(first_words) > 1
    review = review or any(not particle[:1].islower() for particle in particles)
    return _join(first_words), _join(words[start:]), review


def split_person_name(name: str | None, *, entered: bool = False) -> NameParts:
    """Split one full name into first name, last name and nickname.

    A name that starts with a kinship word is always uncertain, unless the user
    typed it (``entered``): then only the other doubts of the name remain.
    """
    text = clean_person_name_part(name)
    if text is None:
        return NameParts(None, None, None, False)
    words = text.split(" ")
    if _is_group_or_not_a_name(words, text):
        return NameParts(None, None, text, True)

    nickname = None
    review = False
    rest = text
    quoted = _QUOTED_NICKNAME.search(rest)
    if quoted is not None:
        nickname = clean_person_name_part(next(group for group in quoted.groups() if group is not None))
        rest = clean_person_name_part(rest[: quoted.start()] + " " + rest[quoted.end() :]) or ""

    without_suffix = clean_person_name_part(_PARENTHETICAL.sub(" ", rest)) or ""
    if without_suffix != rest:
        review = True
        rest = without_suffix

    if rest.count(",") == 1:
        last_text, first_text = (clean_person_name_part(part) for part in rest.split(","))
        if last_text and first_text:
            return NameParts(first_text, last_text, nickname, True)
        rest = last_text or first_text or ""
    elif rest.count(",") > 1:
        return NameParts(None, None, nickname or text, True)

    words = rest.split(" ") if rest else []
    if not words:
        return NameParts(None, None, nickname or text, review or nickname is None)

    titled = 0
    while titled < len(words) and words[titled].casefold() in (_TITLES | _SALUTATIONS):
        titled += 1
    if titled:
        words = words[titled:]
        if len(words) <= 1:
            return NameParts(None, _join(words), nickname or text, True)

    if words[0].casefold() in _KINSHIP_WORDS:
        remaining = words[1:]
        nickname = nickname or text
        uncertain = not entered
        if not remaining:
            return NameParts(None, None, nickname, uncertain or review)
        if len(remaining) == 1:
            return NameParts(remaining[0], None, nickname, uncertain or review)
        first, last, distribution_review = _distribute_words(remaining)
        return NameParts(first, last, nickname, uncertain or review or distribution_review)

    first, last, distribution_review = _distribute_words(words)
    return NameParts(first, last, nickname, review or distribution_review)


def sync_person_name_parts(cur, person_id: int | None = None, *, entered: bool = False) -> int:
    """Re-split people whose parts were derived from an older full name.

    Only the part columns are written, never ``person.name``, so triggers that
    watch ``UPDATE OF name`` stay silent. ``entered`` marks names a person just
    typed (creating or renaming): they are split as usual, but a kinship word
    alone ("Tante Berta") no longer flags the name for review.
    """
    if not any(row[1] == "name_parts_basis" for row in cur.execute("PRAGMA table_info(person)")):
        return 0  # Not migrated yet; the schema initialization splits later.
    query = "SELECT id, name FROM person WHERE name_parts_basis IS NOT name"
    params: tuple = ()
    if person_id is not None:
        query += " AND id = ?"
        params = (person_id,)
    rows = cur.execute(query, params).fetchall()
    for row in rows:
        person_id_value, name = row[0], row[1]
        parts = split_person_name(name, entered=entered)
        cur.execute(
            """UPDATE person
               SET first_name = ?, last_name = ?, nickname = ?,
                   name_parts_basis = ?, name_needs_review = ?
               WHERE id = ?""",
            (parts.first, parts.last, parts.nickname, name, int(parts.needs_review), person_id_value),
        )
    return len(rows)


# -----------------------------
# Labels
# -----------------------------


def _graphemes(text: str) -> list[str]:
    """Split text into extended grapheme approximations without dependencies."""
    clusters: list[str] = []
    join_next = False
    for char in text:
        code = ord(char)
        extends = (
            unicodedata.combining(char)
            or unicodedata.category(char) in {"Mn", "Me", "Mc"}
            or 0xFE00 <= code <= 0xFE0F
            or 0xE0100 <= code <= 0xE01EF
            or 0x1F3FB <= code <= 0x1F3FF
            or code == 0x200D
        )
        regional_pair = (
            0x1F1E6 <= code <= 0x1F1FF
            and clusters
            and len(clusters[-1]) == 1
            and 0x1F1E6 <= ord(clusters[-1]) <= 0x1F1FF
        )
        if clusters and (extends or join_next or regional_pair):
            clusters[-1] += char
        else:
            clusters.append(char)
        join_next = code == 0x200D
    return clusters


def _last_name_core(last_name: str) -> str:
    words = last_name.split(" ")
    index = 0
    while index < len(words) - 1 and words[index].casefold() in NAME_PARTICLES:
        index += 1
    return " ".join(words[index:])


def _common_prefix(left: list[str], right: list[str]) -> int:
    count = 0
    for a, b in zip(left, right):
        if a != b:
            break
        count += 1
    return count


def _value(person, key):
    if isinstance(person, Mapping):
        return person.get(key)
    return getattr(person, key, None)


def given_name(first_name: str | None) -> str | None:
    """Return the first word of the first name: the name a person is called by.

    The first-name field holds middle names too ("Anna Maria"). Labels and
    filenames use only the first word; hyphenated names ("Hans-Peter") are one
    word. A nickname overrides it where another given name is used.
    """
    cleaned = clean_person_name_part(first_name)
    return cleaned.split(" ", 1)[0] if cleaned else None


def _part(person, key: str) -> str | None:
    value = _value(person, key)
    return given_name(value) if key == "first_name" else clean_person_name_part(value)


def display_base(person) -> tuple[str, bool]:
    """Nickname, else given name, else last name, else the full name."""
    for key in ("nickname", "first_name", "last_name"):
        value = _part(person, key)
        if value:
            return value, key == "nickname"
    return (_value(person, "name") or "").strip(), False


def first_name_base(person) -> tuple[str, bool]:
    """Given name, else nickname, else last name, else the full name."""
    for key in ("first_name", "nickname", "last_name"):
        value = _part(person, key)
        if value:
            return value, key == "nickname"
    return (_value(person, "name") or "").strip(), False


LABEL_BASES: dict[str, Callable] = {
    "display": display_base,
    "nickname": display_base,
    "first": first_name_base,
    "full": lambda person: ((_value(person, "name") or "").strip(), False),
}


def person_label_abbreviations(person) -> set[str]:
    """Return filename labels that could have been shortened with a different group of people."""
    last = _part(person, "last_name")
    if not last:
        return set()
    core = _graphemes(_last_name_core(last))
    bases = {label for label, _ in (first_name_base(person), display_base(person)) if label}
    labels = set()
    for length in range(1, len(core) - 1):
        if core[length - 1] in _LABEL_SEPARATORS or core[length] in _LABEL_SEPARATORS:
            continue
        prefix = "".join(core[:length])
        for base in bases:
            labels.update((f"{base} {prefix}", f"{base} {prefix}."))
    return labels


def compute_person_labels(
    persons: Iterable,
    base: str | Callable = "display",
    *,
    abbreviation_dot: bool = True,
) -> dict:
    """Return a unique short label for every person, keyed by person id.

    ``base`` selects the starting text (see ``LABEL_BASES``) or is a callable
    returning ``(text, is_nickname)`` for one person.
    """
    base_of = LABEL_BASES[base] if isinstance(base, str) else base
    people = list(persons)
    info = {}
    groups: dict[str, list] = {}
    for person in people:
        person_id = _value(person, "id")
        text, from_nickname = base_of(person)
        info[person_id] = {
            "name": (_value(person, "name") or "").strip(),
            "base": text,
            "nickname_base": from_nickname,
            "last": clean_person_name_part(_value(person, "last_name")),
        }
        groups.setdefault(person_label_key(text), []).append(person_id)

    labels = {}
    for members in groups.values():
        if len(members) == 1:
            labels[members[0]] = info[members[0]]["base"]
            continue
        cores = {}
        for person_id in members:
            last = info[person_id]["last"]
            if last:
                core = _graphemes(_last_name_core(last))
                cores[person_id] = (core, [person_label_key(g) for g in core])
        for person_id in members:
            entry = info[person_id]
            if person_id not in cores:
                labels[person_id] = entry["base"]
                continue
            core, keys = cores[person_id]
            shared = max(
                (
                    _common_prefix(keys, other_keys)
                    for other_id, (_, other_keys) in cores.items()
                    if other_id != person_id
                ),
                default=0,
            )
            length = shared + 1
            while length < len(core) and (core[length - 1] in _LABEL_SEPARATORS or core[length] in _LABEL_SEPARATORS):
                length += 1
            if len(core) - length <= 1:
                labels[person_id] = f"{entry['base']} {entry['last']}"
            else:
                dot = "." if abbreviation_dot else ""
                labels[person_id] = f"{entry['base']} {''.join(core[:length])}{dot}"
        # Stage 2: identical results fall back to the full name.
        counts: dict[str, int] = {}
        for person_id in members:
            counts[person_label_key(labels[person_id])] = counts.get(person_label_key(labels[person_id]), 0) + 1
        for person_id in members:
            if counts[person_label_key(labels[person_id])] > 1:
                entry = info[person_id]
                if entry["nickname_base"] and person_label_key(entry["base"]) != person_label_key(entry["name"]):
                    labels[person_id] = f"{entry['base']} ({entry['name']})"
                else:
                    labels[person_id] = entry["name"]

    # Closing pass: anything still ambiguous shows the full name.
    while True:
        by_key: dict[str, list] = {}
        for person_id, label in labels.items():
            by_key.setdefault(person_label_key(label), []).append(person_id)
        changed = False
        for members in by_key.values():
            if len(members) < 2:
                continue
            for person_id in members:
                if labels[person_id] != info[person_id]["name"]:
                    labels[person_id] = info[person_id]["name"]
                    changed = True
        if not changed:
            break

    used = {person_label_key(label) for label in labels.values()}
    by_key = {}
    for person_id in sorted(labels, key=_sort_id):
        by_key.setdefault(person_label_key(labels[person_id]), []).append(person_id)
    for members in by_key.values():
        for person_id in members[1:]:
            number = 2
            while person_label_key(f"{labels[person_id]} ({number})") in used:
                number += 1
            labels[person_id] = f"{labels[person_id]} ({number})"
            used.add(person_label_key(labels[person_id]))
    return labels


def _sort_id(person_id):
    return (0, person_id) if isinstance(person_id, int) else (1, str(person_id))
