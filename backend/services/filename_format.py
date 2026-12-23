"""Generate and validate photo filenames that include recognized people."""

import functools
import os
import re
import unicodedata

DEFAULT_FILENAME_PERSON_BLOCK_SEPARATOR = " "
DEFAULT_FILENAME_PERSON_JOINER = ", "
FILENAME_PERSON_NAME_FORMS = ("full", "first", "nickname")
DEFAULT_FILENAME_PERSON_NAME_FORM = "full"


def normalize_filename_person_name_form(value) -> str:
    """Read a stored name form; unknown values keep the full-name behaviour."""
    return value if value in FILENAME_PERSON_NAME_FORMS else DEFAULT_FILENAME_PERSON_NAME_FORM


def build_filename_person_format_summary(
    joiner: str | None = None,
    block_separator: str | None = None,
) -> str:
    """Return a human-readable format string for UI display and compatibility."""
    joiner = DEFAULT_FILENAME_PERSON_JOINER if joiner is None else joiner
    block_separator = DEFAULT_FILENAME_PERSON_BLOCK_SEPARATOR if block_separator is None else block_separator
    names_placeholder = f"Name 1{joiner}Name 2"
    return f"DATEI{block_separator}{names_placeholder}.jpg"


def _dedupe_names_in_order(names):
    """Keep the first occurrence of each non-empty name."""
    seen = set()
    ordered = []
    for name in names:
        normalized = (name or "").strip()
        if not normalized:
            continue
        key = normalized.casefold()
        if key in seen:
            continue
        seen.add(key)
        ordered.append(normalized)
    return ordered


_NAME_SEPARATOR = re.compile(r"[\s,;:+&/|()[\]{}._\-–—]+")
# Older versions or hand-written names often join with words instead of commas.
_JOINER_WORD = re.compile(r"[\s,;]*\s(?:und|and|u\.)\s[\s,;]*", re.IGNORECASE)
_LIST_SEPARATOR_CHARS = re.compile(r"[,;&+]")
_LEGACY_LIST_SEPARATOR = re.compile(r"\s+[.]\s+")
# Separators other programs or older settings used before the appendix.
_FALLBACK_BLOCK_SEPARATOR = re.compile(r"[\s_\-–—]+")
_TITLE_PREPOSITION = re.compile(r"(?:^|\s)(?:bei|beim|mit|von|vom|für|ohne|with|for|by|of)\Z", re.IGNORECASE)
_APPENDIX_PUNCTUATION = re.compile(r"[_\-–—.,;&+]")
_PHOTO, _SHORT, _LIBRARY = "photo", "short", "library"
_MAX_PARSE_STEPS = 5000


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text or "")


def _original_prefix(original: str, normalized: str, length: int) -> str:
    """Return the prefix of ``original`` whose NFC form is ``normalized[:length]``."""
    if original == normalized:
        return original[:length]
    target = normalized[:length]
    for index in range(len(original) + 1):
        if _nfc(original[:index]) == target:
            return original[:index]
    return target


@functools.lru_cache(maxsize=8)
def _cached_name_entries(kind: str, names: tuple[str, ...]):
    entries = {name.casefold(): (name, kind) for name in _dedupe_names_in_order(_nfc(n) for n in names)}
    return entries, frozenset(len(name) for name, _ in entries.values())


def _name_table(groups):
    """Map casefolded names to (written name, kind); earlier groups win.

    Returns the table and its name lengths, longest first. The large library
    group is cached, so a preview over many photos builds it only once.
    """
    table, lengths = {}, set()
    for kind, names in reversed(groups):
        if names:
            entries, entry_lengths = _cached_name_entries(kind, tuple(names))
            table.update(entries)
            lengths.update(entry_lengths)
    return table, sorted(lengths, reverse=True)


def _iter_name_parses(text: str, table: dict, lengths: list[int], joiner: str, joiner_words: bool):
    """Yield every way to read ``text`` as names and separators.

    Each result is ``(entries, list_like)``: the matched table entries and,
    per gap between two names, whether it reads like a list separator (the
    configured joiner, a comma or semicolon, & or +, or a word like "und").
    """
    folded_joiner = joiner.casefold() if joiner else ""
    steps = [0]

    def separators(position):
        seen = set()
        if not joiner:
            seen.add(position)
            yield position, True
        elif text[position : position + len(joiner)].casefold() == folded_joiner:
            seen.add(position + len(joiner))
            yield position + len(joiner), True
        if joiner_words:
            match = _JOINER_WORD.match(text, position)
            if match and match.end() not in seen:
                seen.add(match.end())
                yield match.end(), True
        match = _NAME_SEPARATOR.match(text, position)
        if match and match.end() not in seen:
            gap = match.group()
            yield match.end(), bool(_LIST_SEPARATOR_CHARS.search(gap) or _LEGACY_LIST_SEPARATOR.fullmatch(gap))

    def parses_from(position):
        steps[0] += 1
        if steps[0] > _MAX_PARSE_STEPS:
            return
        for length in lengths:
            end = position + length
            if end > len(text):
                continue
            entry = table.get(text[position:end].casefold())
            if entry is None:
                continue
            if end == len(text):
                yield [entry], []
                continue
            for next_position, list_like in separators(end):
                for entries, gaps in parses_from(next_position):
                    yield [entry, *entries], [list_like, *gaps]

    return parses_from(0)


def _acceptable_parse(entries, gaps, root_stem, separator) -> bool:
    """Keep title phrases intact and require a list for people outside the photo."""
    clear_list = bool(gaps) and all(gaps)
    if (
        entries[0][1] == _SHORT
        and not clear_list
        and separator.isspace()
        and _TITLE_PREPOSITION.search(root_stem.rstrip())
    ):
        return False
    if all(kind != _LIBRARY for _, kind in entries):
        return True
    return clear_list and any(kind != _LIBRARY for _, kind in entries)


def _find_trailing_block(normalized_stem, starts, names, joiner, joiner_words):
    table, lengths = names
    for start, end in starts:
        root_stem = normalized_stem[:start]
        suffix_text = normalized_stem[end:].strip()
        if not root_stem or not suffix_text:
            continue
        for entries, gaps in _iter_name_parses(suffix_text, table, lengths, joiner, joiner_words):
            if _acceptable_parse(entries, gaps, root_stem, normalized_stem[start:end]):
                return start, [name for name, _ in entries]
    return None


def _names_occur_in(normalized_stem: str, *name_groups) -> bool:
    """Whether any of the photo's own names (detected or short) can occur in the stem.

    A block is only accepted when it holds at least one name of the photo
    (``_acceptable_parse``), and a match compares a slice of the stem with a
    casefolded name. Python's casefold works per character, so such a name
    must be a substring of the casefolded stem. Most photos do not name
    anyone yet and leave early, before any name table is built.
    """
    folded_stem = normalized_stem.casefold()
    for names in name_groups:
        for name in names or ():
            key = _nfc(name).strip().casefold()
            if key and key in folded_stem:
                return True
    return False


def _extract_trailing_person_names(
    stem: str,
    detected_names: list[str],
    block_separator: str | None = None,
    joiner: str | None = None,
    *,
    expected_names: list[str] | None = None,
    short_names: list[str] | None = None,
    library_names: list[str] | None = None,
):
    """Split a filename stem into root text and a trailing person appendix.

    ``detected_names`` are the photo's people in every recognized form. A
    block can also hold ``short_names`` (other forms of the photo's people)
    and ``library_names`` (other people, for example someone no longer in
    the photo). Names outside the photo require a clear list with at least
    one of the photo's people. Older joiner words such as "und", other
    separators before the block and differently normalized Unicode are
    recognized too. A block that already equals ``expected_names`` keeps
    its boundary unless an earlier separator identifies a longer list.
    """
    if not stem or not detected_names:
        return stem, []

    block_separator = DEFAULT_FILENAME_PERSON_BLOCK_SEPARATOR if block_separator is None else block_separator
    joiner = DEFAULT_FILENAME_PERSON_JOINER if joiner is None else joiner
    normalized_stem = _nfc(stem)
    if not _names_occur_in(normalized_stem, detected_names, short_names):
        return stem, []
    strict_table = _name_table([(_PHOTO, detected_names)])
    if not strict_table[0]:
        return stem, []
    table = _name_table([(_PHOTO, detected_names), (_SHORT, short_names), (_LIBRARY, library_names)])

    primary_starts = []
    search_from = 0
    while block_separator and (index := normalized_stem.find(block_separator, search_from)) >= 0:
        primary_starts.append((index, index + len(block_separator)))
        search_from = index + len(block_separator)

    strict = _find_trailing_block(normalized_stem, primary_starts, strict_table, joiner, False)
    expected = [name.casefold() for name in _dedupe_names_in_order(_nfc(name) for name in expected_names or ())]
    fallback_starts = [(match.start(), match.end()) for match in _FALLBACK_BLOCK_SEPARATOR.finditer(normalized_stem)]
    # Check earlier name starts first. For the same name start, preserve the
    # configured split (e.g. the dash in "IMG - Anna" when the separator is a space).
    starts = sorted([*primary_starts, *fallback_starts], key=lambda boundary: boundary[1])
    found = _find_trailing_block(normalized_stem, starts, table, joiner, True)
    if strict and expected and [name.casefold() for name in strict[1]] == expected:
        # A current appendix outranks extra words separated only by spaces.
        # Legacy punctuation or a list word can mark an earlier boundary.
        preceding = normalized_stem[found[0] : strict[0]] if found else ""
        if not (_APPENDIX_PUNCTUATION.search(preceding) or _JOINER_WORD.search(preceding + " ")):
            found = strict
    if not found:
        return stem, []
    start, names = found
    return _original_prefix(stem, normalized_stem, start), names


def build_person_filename_preview(
    filename: str,
    detected_names: list[str],
    block_separator: str | None = None,
    joiner: str | None = None,
    *,
    filename_limit: int | None = None,
    known_names: list[str] | None = None,
    stored_suffix: str | None = None,
    short_names: list[str] | None = None,
    library_names: list[str] | None = None,
):
    """Build a rename preview for one filename based on detected people.

    ``detected_names`` are written in this order. ``known_names`` (default:
    the detected names) are recognized in an existing appendix when no
    ``stored_suffix`` (the exact text Face Manager appended last time) matches.
    ``short_names`` and ``library_names`` help to recognize appendices that
    older versions or other tools wrote (see ``_extract_trailing_person_names``).
    """
    ordered_names = _dedupe_names_in_order(detected_names)
    if not ordered_names:
        return None
    block_separator = DEFAULT_FILENAME_PERSON_BLOCK_SEPARATOR if block_separator is None else block_separator
    joiner = DEFAULT_FILENAME_PERSON_JOINER if joiner is None else joiner
    recognized_names = ordered_names if known_names is None else [*ordered_names, *known_names]

    stem, extension = os.path.splitext(filename)
    names_text = joiner.join(ordered_names)
    parse_options = {
        "block_separator": block_separator,
        "joiner": joiner,
        "expected_names": ordered_names,
        "short_names": short_names,
        "library_names": library_names,
    }
    normalized_stem = _nfc(stem)
    normalized_suffix = _nfc(stored_suffix) if stored_suffix else ""
    stored_block = (
        bool(normalized_suffix)
        and len(normalized_stem) > len(normalized_suffix)
        and normalized_stem.endswith(normalized_suffix)
    )
    if stored_block:
        root_stem = _original_prefix(stem, normalized_stem, len(normalized_stem) - len(normalized_suffix))
        parsed_root, current_suffix_names = _extract_trailing_person_names(
            stem,
            recognized_names,
            **parse_options,
        )
        if parsed_root != root_stem:
            current_suffix_names = []
    else:
        root_stem, current_suffix_names = _extract_trailing_person_names(
            stem,
            recognized_names,
            **parse_options,
        )
        if not block_separator:
            normalized_names = _nfc(names_text)
            if normalized_stem.endswith(normalized_names) and len(_nfc(root_stem)) >= (
                len(normalized_stem) - len(normalized_names)
            ):
                return None
        if not root_stem:
            root_stem = stem

    next_filename = f"{root_stem}{block_separator}{names_text}".strip() + extension
    validation_error = None
    omitted_person_count = 0
    if filename_limit is not None:
        validation_error = filename_validation_error(next_filename, filename_limit)
        if validation_error == "filename_too_long" and block_separator:
            # Keep the original text and extension intact. Only propose whole
            # names. A separator lets later previews recognize the appendix.
            shortened_stem = f"{root_stem}{block_separator}"
            for index, name in enumerate(ordered_names):
                shortened_stem += f"{joiner}{name}" if index else name
                shortened = shortened_stem.strip() + extension
                if filename_validation_error(shortened, filename_limit):
                    break
                next_filename = shortened
                omitted_person_count = len(ordered_names) - index - 1
                validation_error = None

    if _nfc(next_filename) == _nfc(filename) and (
        stored_block or current_suffix_names == ordered_names or omitted_person_count
    ):
        return None

    proposed_stem = next_filename[: len(next_filename) - len(extension)] if extension else next_filename
    appended = proposed_stem[len(root_stem) :] if proposed_stem.startswith(root_stem) else ""
    return {
        "current_filename": filename,
        "proposed_filename": next_filename,
        "detected_person_names": ordered_names,
        "current_suffix_person_names": current_suffix_names,
        "validation_error": validation_error,
        "omitted_person_count": omitted_person_count,
        "person_name_suffix": appended or None,
    }


def filename_validation_error(filename: str, maximum: int) -> str | None:
    """Validate the final basename in the filesystem's filename units."""
    forbidden = "/\\\x00"
    if os.name == "nt":
        forbidden += '<>:"|?*'
    if not filename or filename in {".", ".."} or any(char in filename for char in forbidden):
        return "invalid_filename"
    if os.name == "nt":
        stem = filename.split(".", 1)[0].rstrip().upper()
        if (
            filename.endswith((".", " "))
            or any(ord(char) < 32 for char in filename)
            or re.fullmatch(r"CON|PRN|AUX|NUL|(?:COM|LPT)[1-9¹²³]", stem)
        ):
            return "invalid_filename"
        units = len(filename.encode("utf-16-le", errors="surrogatepass")) // 2
    else:
        units = len(os.fsencode(filename))
    return "filename_too_long" if maximum >= 0 and units > maximum else None
