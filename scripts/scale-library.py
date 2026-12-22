#!/usr/bin/env python3
"""Generate a deterministic synthetic Face Manager library at realistic scale.

Why: several bugs only showed up against a real library of about 125,000
faces, while CI fixtures hold a dozen faces. This tool builds a library with
the SCALE and the DATA SHAPES of a real one and contains no personal data:
every name, path, vector and date is synthetic.

    python scripts/scale-library.py DATA_DIR [--size small|medium|large]
        [--seed N] [--profile PROFILE.json] [--legacy-recipe] [--force]
    FACE_MANAGER_DATA_DIR=DATA_DIR python -m uvicorn backend.app:app

Photos are 160x120 JPEGs; ``--image-scale N`` renders them N times larger.
Sizes: large ~125,000 faces / 28 persons / ~71,000 photos / ~13,000 filename
rename candidates; medium is a tenth of that; small has ~2,000 faces (12
persons) and still contains every shape below. ``--profile`` takes the JSON
written by ``scripts/library-profile.py`` (aggregate counts of a real
library) and scales the distributions to it; ``--size`` then selects which
fraction of that profile is generated (large 1, medium 0.1, small 0.016).

Data shapes (each maps to a bug found only at scale)
  * 512-d float32 L2-normalized embeddings stored like the app stores them
    (little-endian blob, canonical ``embedding_space``). Identity center plus
    subgroup offset plus noise: subgroups of one person are ~0.1 apart
    (cosine distance), different persons ~1.0 apart; a few look-alike
    strangers sit at 0.35-0.55 from a named person; bursts of near-duplicate
    captures (consecutive shots, same folder, seconds apart); several faces
    per photo, never two faces of one identity in one photo.
  * Unnamed pool with a heavy tail (most groups 1-3 faces, some > 100) that
    also contains faces of the named persons (so person suggestions exist).
  * Named persons split into many subgroups (clusters bound through
    ``cluster.person_id``; the biggest persons get hundreds of subgroups).
  * Persons with ambiguous first names (two "Anna ..."), titles, particles,
    nicknames, kinship and group names (so name parts need review).
  * One person (index 0) whose majority is correct plus a coherent foreign
    group of other-identity faces (outlier view).
  * Archived faces (not_face, unknown_person), manual boxes, assignment
    provenance and trusted examples, person rejections, pair separations,
    batch dismissals, favorites, face action history (undo/redo entries).
  * Photos with real tiny JPEG files (unique pixels, real hashes and file
    identity, so thumbnails load and the library is not offline), year/event
    folders, GPS and capture dates on a share of them, and ~1,500 photos
    registered under BOTH ``photos/real/...`` and the symlink alias
    ``photos/alias -> real`` (separate image_location rows, the symlink
    duplicate bug). Some photos are already renamed (no rename candidate).

Derived state
  Written by this tool (so the app finds a consistent, already clustered
  library): ``clustering_recipe`` = ``<current>:current`` (``--legacy-recipe``
  records the previous version, which makes the app run its one-time regroup
  at startup), ``cluster_person_suggestion`` rows computed with the app's own
  thresholds plus ``person_suggestion_state`` generation == processed
  generation, photo search keys, image geometry/hashes/metadata scan marks,
  changelog/update/onboarding settings (``ui-preferences.sqlite``).
  NOT written, rebuilt by the app lazily or by its background workers: the
  face-assignment-review hint cache, face thumbnails and preview cache, the
  in-memory clustering index (``FaceClustering.load_existing``), visual and
  semantic search indexes, and import sources (none registered, nothing is
  scanned at startup).

Determinism: the same ``--seed`` and ``--size`` give the same logical content.
Only the filesystem identity columns (inode, ctime) depend on the machine.
The last stdout line is a one-line JSON summary; ``DATA_DIR/scale-library.json``
holds the same summary plus ids of the special shapes for tests.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import multiprocessing
import os
import shutil
import sys
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
DIM = 512
NOW = datetime(2026, 11, 1, 12, 0, 0, tzinfo=timezone.utc)
NOW_TEXT = NOW.strftime("%Y-%m-%d %H:%M:%S")
IMAGE_WIDTH, IMAGE_HEIGHT = 160, 120
KIND_NAMED, KIND_UNNAMED, KIND_UNKNOWN, KIND_NOT_FACE = 0, 1, 2, 3
STATUS_BY_KIND = {
    KIND_NAMED: "active",
    KIND_UNNAMED: "active",
    KIND_UNKNOWN: "unknown_person",
    KIND_NOT_FACE: "not_face",
}
CLUSTER_LABELS = ("1", "2", "3", "4-10", "11-100", ">100")
DEFAULT_CLUSTER_FRACTIONS = {"1": 0.50, "2": 0.273, "3": 0.167, "4-10": 0.03, "11-100": 0.029, ">100": 0.001}
SIZE_FACTOR = {"large": 1.0, "medium": 0.1, "small": 0.016}

# Fictional names only. The first entries carry the special shapes: index 0 is the
# outlier person, 1 and 2 share a first name, then title, particle, kinship,
# nickname, group name, umlaut/hyphen and compound first names.
PERSON_NAMES = (
    "Clara von Teststein",
    "Anna Muster",
    "Anna Beispiel",
    "Ben Beispiel",
    "Dr. David Probe",
    "Oma Hilde",
    "Jonas „Joni“ Probe",
    "Familie Probe",
    "Zoë Müller-Lüdenscheid",
    "Maria-Luisa de la Muestra",
    "Emma Mustermann",
    "Felix Lorem",
    "Greta Ipsum",
    "Max Muster",
    "Noah Beispiel",
    "Lena Testfall",
    "Paul Fiktiv",
    "Sophie Fiktiv",
    "Tim Dolor",
    "Uwe Sit",
    "Vera Amet",
    "Willi Consectetur",
    "Xaver Elit",
    "Yara Sed",
    "Zora Tempor",
    "Hannah Muster",
    "Leon Probe",
    "Mia Beispiel",
)
EXTRA_FIRST = ("Alma", "Bruno", "Cora", "Dario", "Elsa", "Finn", "Gita", "Hugo", "Ida", "Jari", "Kira", "Lars")
EXTRA_LAST = ("Fiktiv", "Platzhalter", "Testfall", "Probe", "Muster", "Beispiel")
EVENT_TITLES = (
    "Urlaub Ostsee",
    "Geburtstag",
    "Weihnachten",
    "Hochzeit",
    "Wanderung Alpen",
    "Stadtfest",
    "Einschulung",
    "Skiurlaub",
    "Klassenfahrt",
    "Sommerfest",
    "Ausflug Königssee",
    "Umzug",
    "Taufe",
    "Familienfeier",
    "Silvester",
    "Radtour Grünau",
    "Gartenparty",
    "Konzert",
    "Schulfest",
    "Sonntagsspaziergang",
)
CITIES = (
    (52.52, 13.405),
    (48.8566, 2.3522),
    (45.764, 4.8357),
    (43.2965, 5.3698),
    (46.2044, 6.1432),
    (38.7223, -9.1393),
    (35.6762, 139.6503),
    (40.7128, -74.006),
    (48.2085, 16.372),
    (47.5596, 7.5886),
    (53.5511, 9.9937),
    (50.9375, 6.9603),
)


@dataclass
class Config:
    size: str
    faces: int
    named_faces: int
    persons: int
    not_face: int
    unknown_person: int
    unnamed_clusters: int
    photos: int
    rename_candidates: int
    alias_photos: int
    foreign_faces: int
    history_entries: int
    manual_faces: int
    rejections: int
    separations: int
    fractions: dict = field(default_factory=lambda: dict(DEFAULT_CLUSTER_FRACTIONS))
    subgroup_mean: float = 4.5
    person_alpha: float = 0.85
    empty_photo_share: float = 0.08
    gps_share: float = 0.28
    date_share: float = 0.88
    # Shapes that make grouping hard; the defaults are the normal library (``--difficulty hard`` sets them).
    difficulty: str = "normal"
    lookalike_share: float = 0.015
    lookalike_gap: tuple = (0.35, 0.55)
    relative_pairs: int = 0
    relative_gap: tuple = (0.30, 0.45)
    twin_pairs: int = 0
    twin_gap: tuple = (0.15, 0.22)
    drift_share: float = 0.0
    drift_distance: tuple = (0.5, 0.7)
    sigma_range: tuple = (0.30, 0.55)
    noisy_share: float = 0.06
    noisy_sigma: tuple = (0.7, 1.1)
    tau_range: tuple = (0.22, 0.36)
    low_quality_share: float = 0.0
    low_quality_weight: tuple = (0.5, 1.2)
    mixed_persons: int = 0
    mixed_fraction: tuple = (0.15, 0.35)
    # Database states: at least this many named faces per person; at most ``named_cap`` (the rest of the
    # person's faces wait unnamed; 0 is a library where nobody is named yet); pairs of persons that are one
    # identity under two names; pairs where one person's groups were wrongly confirmed as another person.
    named_floor: int = 8
    named_cap: int | None = None
    duplicate_persons: int = 0
    merged_persons: int = 0

    @property
    def shaped(self) -> bool:
        return self.difficulty != "normal"

    @property
    def unnamed_faces(self) -> int:
        return self.faces - self.named_faces - self.not_face - self.unknown_person


PRESETS = {
    "large": dict(
        faces=125_000,
        named_faces=17_000,
        persons=28,
        not_face=1_700,
        unknown_person=3_800,
        unnamed_clusters=30_000,
        photos=71_000,
        rename_candidates=13_000,
        alias_photos=1_500,
        foreign_faces=150,
        history_entries=50,
        manual_faces=150,
        rejections=400,
        separations=150,
    ),
    "medium": dict(
        faces=12_500,
        named_faces=1_700,
        persons=28,
        not_face=170,
        unknown_person=380,
        unnamed_clusters=3_000,
        photos=7_100,
        rename_candidates=1_300,
        alias_photos=150,
        foreign_faces=40,
        history_entries=30,
        manual_faces=30,
        rejections=60,
        separations=30,
    ),
    "small": dict(
        faces=2_000,
        named_faces=300,
        persons=12,
        not_face=30,
        unknown_person=60,
        unnamed_clusters=480,
        photos=1_150,
        rename_candidates=220,
        alias_photos=40,
        foreign_faces=12,
        history_entries=12,
        manual_faces=8,
        rejections=12,
        separations=8,
    ),
}


# ``--difficulty hard``: more faces and persons, a steeper person imbalance, a heavier group-size tail and
# identity clouds that straddle the app's 0.5 neighbour threshold (see the module docstring).
HARD_PRESETS = {
    "large": dict(
        faces=160_000,
        named_faces=30_000,
        persons=60,
        not_face=3_000,
        unknown_person=5_000,
        unnamed_clusters=20_000,
        photos=90_000,
        rename_candidates=16_000,
        alias_photos=1_500,
        foreign_faces=300,
        history_entries=50,
        manual_faces=200,
        rejections=600,
        separations=200,
    ),
    "medium": dict(
        faces=16_000,
        named_faces=3_000,
        persons=60,
        not_face=300,
        unknown_person=500,
        unnamed_clusters=2_000,
        photos=9_000,
        rename_candidates=1_600,
        alias_photos=150,
        foreign_faces=60,
        history_entries=30,
        manual_faces=40,
        rejections=80,
        separations=40,
    ),
    "small": dict(
        faces=3_000,
        named_faces=600,
        persons=24,
        not_face=50,
        unknown_person=90,
        unnamed_clusters=380,
        photos=1_700,
        rename_candidates=300,
        alias_photos=40,
        foreign_faces=20,
        history_entries=12,
        manual_faces=10,
        rejections=16,
        separations=10,
    ),
}
HARD_SHAPES = dict(
    difficulty="hard",
    person_alpha=1.15,
    subgroup_mean=3.5,
    fractions={"1": 0.52, "2": 0.22, "3": 0.12, "4-10": 0.083, "11-100": 0.054, ">100": 0.003},
    lookalike_share=0.06,
    lookalike_gap=(0.25, 0.45),
    sigma_range=(0.45, 0.72),
    noisy_share=0.10,
    noisy_sigma=(0.85, 1.2),
    tau_range=(0.30, 0.55),
    drift_share=0.2,
    low_quality_share=0.08,
    mixed_fraction=(0.15, 0.35),
)


def resolve_config(size: str, profile: dict | None, difficulty: str = "normal") -> Config:
    if difficulty == "hard":
        if profile is not None:
            raise SystemExit("--difficulty hard uses its own distributions; it cannot be combined with --profile.")
        cfg = Config(size=size, **HARD_PRESETS[size], **HARD_SHAPES)
        cfg.relative_pairs = max(2, cfg.persons // 6)
        cfg.twin_pairs = 2 if cfg.persons >= 12 else 1
        cfg.mixed_persons = max(2, min(8, cfg.persons // 8))
        cfg.duplicate_persons = 1
        cfg.merged_persons = 2
        return cfg
    preset = dict(PRESETS[size])
    cfg = Config(size=size, **preset)
    if profile is None:
        return cfg
    counts, factor = profile["counts"], SIZE_FACTOR[size]

    def scaled(value, minimum=0):
        return max(minimum, int(round(value * factor)))

    cfg.faces = scaled(counts["faces"], 200)
    cfg.named_faces = scaled(counts["named_faces"], 60)
    archived = profile.get("archived_faces_by_review_status", {})
    cfg.not_face = scaled(archived.get("not_face", 0), 5)
    cfg.unknown_person = scaled(archived.get("unknown_person", 0), 5)
    cfg.unnamed_clusters = scaled(counts["unnamed_active_clusters"], 40)
    cfg.photos = scaled(counts["photos"], 100)
    cfg.rename_candidates = scaled(counts.get("rename_candidates_estimate", 0), 10)
    persons = int(counts["persons"]) or preset["persons"]
    cfg.persons = persons if size != "small" else min(persons, 12)
    cfg.persons = max(2, min(cfg.persons, 60, cfg.named_faces // 10))
    cfg.foreign_faces = max(3, min(cfg.foreign_faces, cfg.named_faces // 8))
    cfg.history_entries = min(50, max(0, int(counts.get("face_action_history_entries", preset["history_entries"]))))
    cfg.rejections = scaled(counts.get("person_rejections", 0), 5)
    cfg.separations = scaled(counts.get("pair_separations", 0), 5)
    cfg.manual_faces = scaled(counts.get("manual_faces", 0), 5)
    histogram = profile.get("unnamed_cluster_size_histogram", {})
    total = sum(histogram.get(label, 0) for label in CLUSTER_LABELS)
    if total > 0:
        cfg.fractions = {label: histogram.get(label, 0) / total for label in CLUSTER_LABELS}
    if counts.get("named_clusters") and counts.get("named_faces"):
        cfg.subgroup_mean = max(1.5, counts["named_faces"] / counts["named_clusters"])
    spread = profile.get("named_faces_per_person", {})
    if spread.get("min") and spread.get("max", 0) > spread["min"] and persons > 1:
        cfg.person_alpha = min(1.6, max(0.3, math.log(spread["max"] / spread["min"]) / math.log(persons)))
    photo_hist = profile.get("faces_per_photo_histogram", {})
    if sum(photo_hist.values()) > 0:
        cfg.empty_photo_share = min(0.4, photo_hist.get("0", 0) / sum(photo_hist.values()))
    if counts.get("photos"):
        cfg.gps_share = min(0.95, counts.get("photos_with_gps", 0) / counts["photos"])
        cfg.date_share = min(1.0, max(0.3, counts.get("photos_with_capture_date", 0) / counts["photos"]))
    cfg.alias_photos = max(10, min(cfg.alias_photos, cfg.photos // 20))
    if cfg.unnamed_faces <= cfg.unnamed_clusters:
        raise SystemExit("The profile leaves too few unnamed faces for its number of groups.")
    return cfg


def apply_shapes(cfg: Config, shapes: dict) -> None:
    """Override Config fields from a scenario file; lists become the tuples the fields hold."""
    known = {name for name in Config.__dataclass_fields__}
    unknown = sorted(set(shapes) - known)
    if unknown:
        raise SystemExit(f"Unknown shape fields: {', '.join(unknown)}")
    for name, value in shapes.items():
        setattr(cfg, name, tuple(value) if isinstance(value, list) else value)
    if cfg.difficulty == "normal":
        cfg.difficulty = "scenario"


def unit(vectors):
    return vectors / np.linalg.norm(vectors, axis=-1, keepdims=True)


def person_names(count: int) -> list[str]:
    names = list(PERSON_NAMES[:count])
    index = 0
    while len(names) < count:
        candidate = (
            f"{EXTRA_FIRST[index % len(EXTRA_FIRST)]} {EXTRA_LAST[(index // len(EXTRA_FIRST)) % len(EXTRA_LAST)]}"
        )
        rounds = index // (len(EXTRA_FIRST) * len(EXTRA_LAST))
        if rounds:  # every combination is taken: number the next round
            candidate = f"{candidate} {rounds + 1}"
        if candidate not in names:
            names.append(candidate)
        index += 1
    return names


# ---------------------------------------------------------------- structure


def split_total(rng, total: int, parts: int, sigma: float):
    """Split ``total`` into ``parts`` positive integers with a heavy tail."""
    parts = max(1, min(parts, total))
    weights = rng.lognormal(0.0, sigma, parts)
    extra = total - parts
    counts = rng.multinomial(extra, weights / weights.sum()) if extra else np.zeros(parts, dtype=np.int64)
    return counts + 1


def unnamed_cluster_sizes(rng, n_clusters: int, fractions: dict, total_faces: int):
    """Sample group sizes from the bucket histogram and fit them to the face total."""
    fractions = np.array([fractions.get(label, 0.0) for label in CLUSTER_LABELS], dtype=float)
    fractions /= fractions.sum()
    counts = np.floor(fractions * n_clusters).astype(int)
    for bucket in (3, 4, 5):  # keep every heavy-tail bucket represented
        counts[bucket] = max(counts[bucket], 1 if fractions[bucket] > 0 else 0)
    counts[0] += max(0, n_clusters - counts.sum())
    smallest = int(counts @ np.array([1, 2, 3, 4, 11, 101]))
    if smallest > total_faces:
        raise SystemExit(
            f"The group size shares need at least {smallest} unnamed faces, but the library has "
            f"{total_faces}: lower the large-group shares or the number of unnamed groups."
        )
    middle = np.arange(4, 11)
    parts = [
        np.full(counts[0], 1),
        np.full(counts[1], 2),
        np.full(counts[2], 3),
        rng.choice(middle, counts[3], p=(1 / middle) / (1 / middle).sum()),
        np.clip(np.exp(rng.uniform(math.log(11), math.log(101), counts[4])).astype(int), 11, 100),
        np.maximum(101, np.exp(rng.uniform(math.log(101), math.log(2500), counts[5])).astype(int)),
    ]
    sizes = np.concatenate(parts).astype(np.int64)
    bounds = ([0] * 0) + [(1, 1), (2, 2), (3, 3), (4, 10), (11, 100), (101, 10**6)]
    bucket_of = np.concatenate([np.full(len(part), index) for index, part in enumerate(parts)])
    for bucket in (5, 4, 3):  # fit the residual with the biggest groups first
        diff = total_faces - int(sizes.sum())
        index = np.flatnonzero(bucket_of == bucket)
        if diff == 0 or len(index) == 0:
            continue
        low, high = bounds[bucket]
        current = sizes[index].astype(float)
        target = np.clip(np.round(current + diff * current / current.sum()), low, high).astype(np.int64)
        sizes[index] = target
    diff = total_faces - int(sizes.sum())
    pool = np.flatnonzero(bucket_of >= 3)
    step = 1 if diff > 0 else -1
    guard = 0
    while diff != 0 and len(pool) and guard < 10 * abs(diff) + 100:
        guard += 1
        position = pool[rng.integers(len(pool))]
        low, high = bounds[bucket_of[position]]
        if low <= sizes[position] + step <= high:
            sizes[position] += step
            diff -= step
    if diff < 0:  # the random steps ran out: shrink the groups with most room, largest first
        for position in np.argsort(-(sizes - np.array([bounds[b][0] for b in bucket_of])), kind="stable"):
            low = bounds[bucket_of[position]][0]
            take = min(-diff, int(sizes[position]) - low)
            sizes[position] -= take
            diff += take
            if diff == 0:
                break
    if diff > 0:  # cannot grow any bucket further: add singleton groups
        sizes = np.concatenate([sizes, np.ones(diff, dtype=np.int64)])
    elif diff < 0:  # drop groups beyond what the buckets can absorb
        sizes = sizes[: len(sizes) + diff]
    rng.shuffle(sizes)
    return sizes


@dataclass
class Structure:
    names: list
    n_idents: int
    ident_person: list  # identity -> person index or -1
    lookalike_of: dict  # stranger identity -> person index
    cl_kind: np.ndarray
    cl_person: np.ndarray
    cl_ident: np.ndarray
    cl_size: np.ndarray
    cl_sigma: np.ndarray
    cl_tau: np.ndarray
    cl_foreign: np.ndarray
    face_cluster: np.ndarray
    foreign_clusters: list
    outlier_person: int
    person_face_counts: np.ndarray
    # Ground truth beyond one identity per group (hard library): per-face identity, related named persons
    # (person a, person b, cosine gap, kind), identities whose look drifts with age, faces of a foreign
    # identity inside a named person's group.
    face_ident: np.ndarray = None
    relatives: list = field(default_factory=list)
    drift_idents: list = field(default_factory=list)
    mixed_faces: np.ndarray = None
    duplicates: list = field(default_factory=list)
    merged: list = field(default_factory=list)


def build_structure(cfg: Config, rng) -> Structure:
    persons = cfg.persons
    weights = (np.arange(persons) + 1.0) ** -cfg.person_alpha
    weights /= weights.sum()
    floor = max(cfg.named_floor, cfg.named_faces // (persons * 6))
    n_named = np.maximum(floor, np.round(cfg.named_faces * weights)).astype(np.int64)
    excess = int(n_named.sum()) - cfg.named_faces
    while excess != 0:  # keep the exact total; take from or give to the biggest person first
        biggest = int(np.argmax(n_named))
        change = min(excess, int(n_named[biggest]) - floor) if excess > 0 else excess
        if change == 0:
            break
        n_named[biggest] -= change
        excess -= change
    foreign = int(min(cfg.foreign_faces, n_named[0] // 3))
    n_major = n_named.copy()
    n_major[0] -= foreign

    kinds, owners, idents, sizes, foreign_flag = [], [], [], [], []
    ident_person = list(range(persons))
    lookalike_of: dict[int, int] = {}

    def new_ident(person=-1):
        ident_person.append(person)
        return len(ident_person) - 1

    def add(kind, owner, ident, size, is_foreign=False):
        kinds.append(kind)
        owners.append(owner)
        idents.append(ident)
        sizes.append(int(size))
        foreign_flag.append(is_foreign)

    for person in range(persons):
        mean = max(1.5, cfg.subgroup_mean * rng.uniform(0.6, 1.4))
        subgroup_sizes = split_total(rng, int(n_major[person]), int(round(n_major[person] / mean)), 1.1)
        kept = 0
        for size in subgroup_sizes:
            size = int(size)
            if cfg.named_cap is None or kept + size <= cfg.named_cap:
                add(KIND_NAMED, person, person, size)
                kept += size
            else:  # beyond the cap the person's faces wait unnamed (a library where naming has just begun)
                take = max(0, cfg.named_cap - kept)
                if take:
                    add(KIND_NAMED, person, person, take)
                    kept += take
                add(KIND_UNNAMED, person, person, size - take)
    foreign_clusters = []
    if foreign:
        foreign_ident = new_ident()
        for size in split_total(rng, foreign, min(4, max(1, foreign // 4)), 0.4):
            foreign_clusters.append(len(kinds))
            add(KIND_NAMED, 0, foreign_ident, size, True)

    # Unnamed active groups: some belong to the named persons, the rest to strangers.
    sizes_unnamed = unnamed_cluster_sizes(rng, cfg.unnamed_clusters, cfg.fractions, cfg.unnamed_faces)
    chance = np.where(
        sizes_unnamed <= 3, 0.12, np.where(sizes_unnamed <= 10, 0.35, np.where(sizes_unnamed <= 100, 0.5, 0.75))
    )
    for size, named in zip(sizes_unnamed, rng.random(len(sizes_unnamed)) < chance):
        if named:
            person = int(rng.choice(persons, p=weights))
            add(KIND_UNNAMED, person, person, size)
        else:
            add(KIND_UNNAMED, -1, -1, size)  # identity assigned below
    stranger_slots = [i for i, ident in enumerate(idents) if ident == -1]
    position = 0
    while position < len(stranger_slots):
        chunk = min(len(stranger_slots) - position, 1 + int(rng.geometric(0.6)) - 1)
        ident = new_ident()
        if rng.random() < cfg.lookalike_share:
            lookalike_of[ident] = int(rng.choice(persons, p=weights))
        for slot in stranger_slots[position : position + chunk]:
            idents[slot] = ident
        position += chunk

    # Archived groups. Unknown persons are strangers; not-a-face groups are noise.
    def archived_sizes(total, shares):
        result, remaining = [], total
        while remaining > 0:
            size = min(remaining, int(rng.choice(shares[0], p=shares[1])))
            result.append(size)
            remaining -= size
        return result

    for size in archived_sizes(cfg.unknown_person, ((1, 2, 3, 6, 12), (0.45, 0.25, 0.15, 0.1, 0.05))):
        add(KIND_UNKNOWN, -1, new_ident(), size)
    for size in archived_sizes(cfg.not_face, ((1, 2, 4), (0.7, 0.2, 0.1))):
        add(KIND_NOT_FACE, -1, new_ident(), size)

    kinds_arr = np.array(kinds)
    sizes_arr = np.array(sizes, dtype=np.int64)
    sigma = rng.uniform(*cfg.sigma_range, len(kinds))
    if cfg.shaped:
        noisy = rng.random(len(kinds)) < cfg.noisy_share
        sigma[noisy] = rng.uniform(*cfg.noisy_sigma, int(noisy.sum()))
    else:  # the normal library draws one shared value first (kept so its content stays the same)
        shared = rng.uniform(*cfg.noisy_sigma)
        sigma[rng.random(len(kinds)) < cfg.noisy_share] = shared
    sigma[kinds_arr == KIND_NOT_FACE] = rng.uniform(0.9, 1.3, int((kinds_arr == KIND_NOT_FACE).sum()))
    tau = rng.uniform(*cfg.tau_range, len(kinds))
    plan = Structure(
        names=person_names(persons),
        n_idents=len(ident_person),
        ident_person=ident_person,
        lookalike_of=lookalike_of,
        cl_kind=kinds_arr,
        cl_person=np.array(owners),
        cl_ident=np.array(idents),
        cl_size=sizes_arr,
        cl_sigma=sigma,
        cl_tau=tau,
        cl_foreign=np.array(foreign_flag),
        face_cluster=np.repeat(np.arange(len(kinds)), sizes_arr),
        foreign_clusters=foreign_clusters,
        outlier_person=0,
        person_face_counts=n_named,
    )
    plan.face_ident = plan.cl_ident[plan.face_cluster].copy()
    plan.mixed_faces = np.zeros(len(plan.face_cluster), dtype=bool)
    if cfg.shaped:
        add_hard_shapes(cfg, rng, plan, weights)
    return plan


def add_hard_shapes(cfg: Config, rng, plan: Structure, weights) -> None:
    """Relatives and twins among named persons, drift, duplicated and merged persons, mixed named groups."""
    persons = cfg.persons
    order = [int(p) for p in rng.permutation(np.arange(1, persons))]  # person 0 keeps its foreign groups
    for kind, pairs, gap in (
        ("twin", cfg.twin_pairs, cfg.twin_gap),
        ("relative", cfg.relative_pairs, cfg.relative_gap),
    ):
        for _ in range(pairs):
            if len(order) < 2:
                break
            first, second = order.pop(), order.pop()
            plan.relatives.append((first, second, float(rng.uniform(*gap)), kind))
    # Drift (a child growing up): the person's groups lie along a path instead of around one center.
    plan.drift_idents = sorted(int(p) for p in np.flatnonzero(rng.random(persons) < cfg.drift_share))
    # One identity under two names: every face of the second person really shows the first.
    for _ in range(cfg.duplicate_persons):
        if len(order) < 2:
            break
        first, second = order.pop(), order.pop()
        plan.cl_ident[plan.cl_person == second] = first
        plan.duplicates.append((first, second))
    plan.face_ident = plan.cl_ident[plan.face_cluster].copy()
    # Two identities under one name: the second person's named groups were confirmed as the first person.
    for _ in range(cfg.merged_persons):
        if len(order) < 2:
            break
        first, second = order.pop(), order.pop()
        plan.cl_person[(plan.cl_kind == KIND_NAMED) & (plan.cl_person == second)] = first
        plan.merged.append((first, second))
    # Mixed groups: a share of one named group really shows somebody else (a stranger or a look-alike).
    first_face = np.concatenate([[0], np.cumsum(plan.cl_size)[:-1]])
    large_named = (plan.cl_kind == KIND_NAMED) & ~plan.cl_foreign & (plan.cl_size >= 12)
    candidates = sorted({int(p) for p in plan.cl_person[large_named]} - {0})
    for person in rng.permutation(candidates)[: cfg.mixed_persons]:
        groups = np.flatnonzero(large_named & (plan.cl_person == person))
        group = int(groups[np.argmax(plan.cl_size[groups])])
        size = int(plan.cl_size[group])
        count = max(5, int(round(size * rng.uniform(*cfg.mixed_fraction))))
        ident = plan.n_idents
        plan.ident_person.append(-1)
        plan.n_idents += 1
        if rng.random() < 0.5:
            plan.lookalike_of[ident] = int(person)
        members = first_face[group] + rng.choice(size, size=min(count, size - 3), replace=False)
        plan.face_ident[members] = ident
        plan.mixed_faces[members] = True


def near(rng, center, gap):
    """A unit vector whose cosine distance to ``center`` is ``gap``."""
    mix = 1.0 - gap
    return unit(mix * center + math.sqrt(1 - mix**2) * unit(rng.standard_normal(DIM).astype(np.float32)))


def build_vectors(cfg: Config, rng, plan: Structure):
    """Embeddings: identity center, subgroup offset, per-face noise, near-duplicate bursts.

    The hard library adds related named persons, identities that drift with age, faces of a foreign
    identity inside named groups and low-quality faces that lean towards one shared direction (blurred or
    tiny faces look alike across identities in real recognizers).
    """
    centers = unit(rng.standard_normal((plan.n_idents, DIM), dtype=np.float32))
    for ident, person in plan.lookalike_of.items():
        centers[ident] = near(rng, centers[person], rng.uniform(*cfg.lookalike_gap))
    for first, second, gap, _kind in plan.relatives:
        centers[second] = near(rng, centers[first], gap)
    cluster_base = centers[plan.cl_ident]
    for ident in plan.drift_idents:  # a walk from the young to the grown-up face; each group sits somewhere on it
        groups = np.flatnonzero(plan.cl_ident == ident)
        distance = rng.uniform(*cfg.drift_distance)
        direction = unit(rng.standard_normal(DIM).astype(np.float32))
        progress = rng.random(len(groups))[:, None].astype(np.float32)
        cluster_base[groups] = unit(
            centers[ident] * (1 - distance) + direction * math.sqrt(2 * distance - distance**2) * progress
        )
    offsets = unit(rng.standard_normal((len(plan.cl_kind), DIM), dtype=np.float32))
    cluster_centers = unit(cluster_base + plan.cl_tau[:, None].astype(np.float32) * offsets).astype(np.float32)
    del offsets, cluster_base
    faces = len(plan.face_cluster)
    vectors = np.empty((faces, DIM), dtype=np.float32)
    chunk = 16384
    for start in range(0, faces, chunk):
        stop = min(faces, start + chunk)
        owner = plan.face_cluster[start:stop]
        noise = unit(rng.standard_normal((stop - start, DIM), dtype=np.float32))
        vectors[start:stop] = unit(cluster_centers[owner] + noise * plan.cl_sigma[owner][:, None].astype(np.float32))
    mixed = np.flatnonzero(plan.mixed_faces)
    if len(mixed):  # foreign faces inside a named group: their own identity, the group's spread
        owner = plan.face_cluster[mixed]
        base = unit(
            centers[plan.face_ident[mixed]]
            + plan.cl_tau[owner][:, None].astype(np.float32)
            * unit(rng.standard_normal((len(mixed), DIM), dtype=np.float32))
        )
        noise = unit(rng.standard_normal((len(mixed), DIM), dtype=np.float32))
        vectors[mixed] = unit(base + noise * plan.cl_sigma[owner][:, None].astype(np.float32))
    low_quality = np.zeros(faces, dtype=bool)
    if cfg.low_quality_share > 0:
        hub = unit(rng.standard_normal(DIM).astype(np.float32))
        low_quality = (rng.random(faces) < cfg.low_quality_share) & (plan.cl_kind[plan.face_cluster] != KIND_NOT_FACE)
        weight = rng.uniform(*cfg.low_quality_weight, int(low_quality.sum())).astype(np.float32)[:, None]
        vectors[low_quality] = unit(vectors[low_quality] + weight * hub)
    # Bursts: runs of consecutive faces of one group become near-duplicates of the first.
    bursts, burst_of = [], np.full(faces, -1, dtype=np.int64)
    first_face = np.concatenate([[0], np.cumsum(plan.cl_size)[:-1]])
    starts = rng.random(faces) < 0.05
    for cluster in np.flatnonzero((plan.cl_size >= 2) & (plan.cl_kind != KIND_NOT_FACE)):
        base, size = int(first_face[cluster]), int(plan.cl_size[cluster])
        index = 0
        while index < size - 1:
            if starts[base + index]:
                length = min(size - index, int(rng.integers(2, 7)))
                # A burst copies its first face: it never spans a foreign face of a mixed group.
                if length >= 2 and not plan.mixed_faces[base + index : base + index + length].any():
                    members = np.arange(base + index, base + index + length)
                    burst_of[members] = len(bursts)
                    bursts.append(members)
                index += length
            else:
                index += 1
    for members in bursts:
        scale = rng.uniform(0.10, 0.25)
        noise = unit(rng.standard_normal((len(members) - 1, DIM), dtype=np.float32)) * scale
        vectors[members[1:]] = unit(vectors[members[0]] + noise)
    if low_quality.any():  # burst copies follow their first shot
        for members in bursts:
            low_quality[members] = low_quality[members[0]]
    return vectors, bursts, burst_of, low_quality


# ------------------------------------------------------------------- photos


def pack(rng, queue: deque, ident, sampler, extra_pool: deque | None = None, extra_chance: float = 0.0):
    """Group faces into photos; one photo never holds two faces of one identity."""
    photos = []
    while queue:
        size, current, taken, stash = sampler(), [], set(), []
        while queue and len(current) < size:
            face = queue.popleft()
            if ident[face] in taken:
                stash.append(face)
                if len(stash) > 60:
                    break
                continue
            current.append(face)
            taken.add(ident[face])
        queue.extendleft(reversed(stash))
        if extra_pool and rng.random() < extra_chance:
            for _ in range(1 + int(rng.random() < 0.3)):
                if extra_pool:
                    face = extra_pool.popleft()
                    if ident[face] in taken:
                        extra_pool.append(face)
                    else:
                        current.append(face)
                        taken.add(ident[face])
        photos.append(current)
    return photos


def build_photos(cfg: Config, rng, plan: Structure, bursts):
    """Return capture units: each unit is a list of photos, each photo a list of face indices.

    Single photos are one-photo units. A burst is one unit with a photo per face
    (shot seconds apart in one folder); empty photos hold no face.
    """
    face_ident = plan.face_ident
    face_kind = plan.cl_kind[plan.face_cluster]
    in_burst = np.zeros(len(plan.face_cluster), dtype=bool)
    for members in bursts:
        in_burst[members] = True
    # Named faces mostly alone, other faces in groups; bystanders join some named photos.
    named = deque(int(f) for f in rng.permutation(np.flatnonzero((face_kind == KIND_NAMED) & ~in_burst)))
    others = [int(f) for f in rng.permutation(np.flatnonzero((face_kind != KIND_NAMED) & ~in_burst))]
    named_sizes = rng.choice([1, 2, 3, 4], size=len(named) + 1, p=[0.80, 0.14, 0.04, 0.02])
    cursor = iter(range(10**9))
    named_photos = pack(
        rng,
        named,
        face_ident,
        lambda: int(named_sizes[next(cursor) % len(named_sizes)]),
        deque(others),
        extra_chance=0.18,
    )
    used = {face for photo in named_photos for face in photo}
    remaining = [face for face in others if face not in used]
    empties = int(round(cfg.photos * cfg.empty_photo_share))
    burst_photos = sum(len(members) for members in bursts)
    target = max(1, cfg.photos - empties - burst_photos - len(named_photos))
    mean, other_photos = max(1.0, len(remaining) / target), []
    for _ in range(6):  # tune the group size so the photo total matches the target
        trial = np.random.default_rng(int(rng.integers(2**31)))
        probability = 1.0 / mean
        other_photos = pack(rng, deque(remaining), face_ident, lambda: min(12, int(trial.geometric(probability))))
        if abs(len(other_photos) - target) <= max(3, target * 0.01):
            break
        mean = max(1.0, mean * len(other_photos) / target)
    units = [[photo] for photo in named_photos + other_photos]
    units += [[[int(face)] for face in members] for members in bursts]
    units += [[[]] for _ in range(empties)]
    return units


def layout_photos(cfg: Config, rng, plan: Structure, units, root: Path):
    """Place units into dated event folders; return photo records in import order."""
    n_events = max(6, int(round(cfg.photos / 150)))
    weights = rng.lognormal(0.0, 0.9, n_events)
    weights /= weights.sum()
    belongs = rng.choice(n_events, size=len(units), p=weights)
    years = np.arange(2008, 2027)
    year_weights = (years - 2006.0) ** 1.5
    year_weights /= year_weights.sum()
    gps_events = min(0.95, cfg.gps_share / 0.9)
    events, taken = [], set()
    for index in range(n_events):
        year = int(rng.choice(years, p=year_weights))
        day = datetime(year, 1, 1, 8) + timedelta(
            days=int(rng.integers(0, 300 if year == 2026 else 364)), hours=int(rng.integers(0, 11))
        )
        title = EVENT_TITLES[int(rng.integers(len(EVENT_TITLES)))]
        relative = f"{year}/{day:%Y-%m} {title}"
        while relative in taken:
            relative += f" {int(rng.integers(2, 99))}"
        taken.add(relative)
        if rng.random() < 0.10:
            relative += "/Auswahl"
        gps = None
        if rng.random() < gps_events:
            latitude, longitude = CITIES[int(rng.integers(len(CITIES)))]
            gps = (latitude + float(rng.normal(0, 0.05)), longitude + float(rng.normal(0, 0.05)))
        events.append(
            {
                "dir": relative,
                "start": day,
                "gps": gps,
                "style": int(rng.integers(3)),
                "counter": int(rng.integers(1, 8000)),
            }
        )
    photos = []
    for event_index in rng.permutation(n_events):
        event = events[event_index]
        members = [units[i] for i in np.flatnonzero(belongs == event_index)]
        rng.shuffle(members)
        clock, counter = event["start"], event["counter"]
        series = len(photos)
        for unit_photos in members:
            clock += timedelta(seconds=int(rng.exponential(240)) + 5)
            burst = len(unit_photos) > 1
            dated = burst or rng.random() < cfg.date_share
            for position, faces in enumerate(unit_photos):
                if position:
                    clock += timedelta(seconds=int(rng.integers(1, 3)))
                counter += 1
                style = event["style"]
                stem = {0: f"IMG_{counter:04d}", 1: f"DSC_{counter:04d}", 2: f"{clock:%Y%m%d_%H%M%S}"}[style]
                photos.append(
                    {
                        "faces": faces,
                        "event": event,
                        "time": clock,
                        "dated": dated,
                        "stem": stem,
                        "series": series if burst else None,
                        "ext": ".JPG" if style == 1 else ".jpg",
                        "renamed": None,
                        "alias": False,
                    }
                )
            series += 1
    return photos


def face_box(rng, count: int, slot: int):
    """A face box inside the tiny photo; several faces use separate grid cells."""
    if count == 1:
        side = int(rng.integers(36, 80)) if rng.random() > 0.04 else int(rng.integers(17, 22))
        return (
            int(rng.integers(4, IMAGE_WIDTH - side - 4)),
            int(rng.integers(4, IMAGE_HEIGHT - int(side * 1.2) - 4)),
            side,
            int(side * 1.2),
        )
    column, row = slot % 4, (slot // 4) % 3
    side = int(rng.integers(24, 31)) if rng.random() > 0.04 else int(rng.integers(16, 21))
    return (
        column * 40 + int(rng.integers(2, 40 - side - 1)),
        row * 40 + int(rng.integers(0, 40 - int(side * 1.2))),
        side,
        int(side * 1.2),
    )


def place_boxes(rng, photos, face_count):
    """Bounding boxes per face; shots of one burst reuse the first shot's box with a small jitter."""
    box = np.zeros((face_count, 4))
    anchors = {}
    for photo in photos:
        faces = photo["faces"]
        slots = rng.permutation(12)[: len(faces)]
        for position, face in enumerate(faces):
            series = photo["series"]
            if series in anchors:
                x, y, w, h = anchors[series]
                jitter = rng.integers(-2, 3, 2)
                box[face] = (
                    min(max(1, x + jitter[0]), IMAGE_WIDTH - w - 1),
                    min(max(1, y + jitter[1]), IMAGE_HEIGHT - h - 1),
                    w,
                    h,
                )
            else:
                box[face] = face_box(rng, len(faces), int(slots[position]))
                if series is not None:
                    anchors[series] = tuple(box[face])
    return box


# --------------------------------------------------------------- photo files


def _render(job):
    """Write one tiny JPEG with unique pixels and report its identity (runs in a worker)."""
    from PIL import Image, ImageDraw
    from backend.services.photo_identity import visual_photo_hash
    from backend.services.preview_cache import get_image_geometry

    path, seed, boxes, mtime_ns, scale = job
    rnd = np.random.default_rng(seed)
    blocks = rnd.integers(40, 216, (IMAGE_HEIGHT // 8, IMAGE_WIDTH // 8, 3), dtype=np.uint8)
    image = Image.fromarray(np.repeat(np.repeat(blocks, 8 * scale, axis=0), 8 * scale, axis=1), "RGB")
    boxes = [tuple(v * scale for v in b) for b in boxes]
    painter = ImageDraw.Draw(image)
    for x, y, w, h in boxes:
        painter.ellipse((x, y, x + w, y + h), fill=(226, 188, 160))
        eye = max(1, w // 10)
        for cx in (x + w * 0.32, x + w * 0.68):
            painter.ellipse((cx - eye, y + h * 0.38 - eye, cx + eye, y + h * 0.38 + eye), fill=(40, 30, 30))
    image.save(path, "JPEG", quality=70)
    os.utime(path, ns=(mtime_ns, mtime_ns))
    info = os.stat(path)
    digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    with Image.open(path) as opened:
        visual = visual_photo_hash(opened, get_image_geometry(opened)) or None
    return info.st_size, info.st_mtime_ns, info.st_dev, info.st_ino, info.st_ctime_ns, digest, visual


def render_files(jobs, workers: int):
    if workers <= 1 or os.name == "nt":  # worker processes rely on fork
        return [_render(job) for job in jobs]
    context = multiprocessing.get_context("fork")
    with context.Pool(workers) as pool:
        return pool.map(_render, jobs, chunksize=256)


# ----------------------------------------------------------------- database


def iso_naive(moment: datetime) -> str:
    return moment.replace(tzinfo=None).isoformat(timespec="seconds")


def compute_suggestions(
    rng, plan: Structure, vectors, cluster_first, face_id_of, cluster_id_of, capture_row, profile, generation
):
    """Person suggestions for unnamed groups of named persons, scored like the app scores them."""
    from backend.services.capture_evidence import capture_evidence, distinct_capture_indexes

    persons = len(plan.names)
    sample_idx, offsets, owners = [], [], []
    named_faces = np.flatnonzero((plan.cl_kind[plan.face_cluster] == KIND_NAMED) & ~plan.cl_foreign[plan.face_cluster])
    owner_of = plan.cl_person[plan.face_cluster[named_faces]]
    for person in range(persons):
        pool = named_faces[owner_of == person]
        if len(pool) == 0:
            continue
        pick = rng.choice(pool, size=min(40, len(pool)), replace=False)
        offsets.append(len(sample_idx))
        owners.append(person)
        sample_idx.extend(int(f) for f in pick)
    if not sample_idx:  # nothing named yet: no suggestions
        return []
    samples = vectors[np.array(sample_idx)]
    sample_person = np.repeat(owners, np.diff(offsets + [len(sample_idx)]))
    anchor_limit, margin_limit = profile["person_anchor_threshold"], profile["ambiguity_margin"]
    rows = []
    owner_position = {person: position for position, person in enumerate(owners)}
    for cluster in np.flatnonzero((plan.cl_kind == KIND_UNNAMED) & (plan.cl_person >= 0)):
        person = int(plan.cl_person[cluster])
        if person not in owner_position:
            continue
        size = int(plan.cl_size[cluster])
        faces = np.arange(cluster_first[cluster], cluster_first[cluster] + size)
        similarity = vectors[faces] @ samples.T
        per_person = np.maximum.reduceat(similarity, offsets, axis=1)
        order = np.argsort(-per_person, axis=1)
        winners = np.array(owners)[order[:, 0]]
        best = np.take_along_axis(per_person, order[:, :1], axis=1)[:, 0]
        runner = np.take_along_axis(per_person, order[:, 1:2], axis=1)[:, 0] if len(owners) > 1 else np.zeros(size)
        distances, margins = 1 - best, best - runner
        anchor = (distances <= anchor_limit) & (margins >= margin_limit) & (winners == person)
        supported = faces[anchor]
        if len(supported) == 0:
            continue
        captures = [capture_evidence(capture_row[int(f)]) for f in supported]
        independent = sum(1 for _ in distinct_capture_indexes(captures))
        own_samples = np.flatnonzero(sample_person == person)
        own_scores = (vectors[supported] @ samples[own_samples].T).mean(axis=0)
        ranked = own_samples[np.argsort(-own_scores)]
        if independent >= 3:
            kind = "group"
            references = [sample_idx[i] for i in ranked[:2]]
        else:
            strong = anchor & (distances <= min(anchor_limit, 0.22)) & (margins >= max(margin_limit, 0.12))
            if size > 2 or not np.all(strong):
                continue
            references = []
            for index in ranked:
                face = sample_idx[index]
                evidence = capture_evidence(capture_row[face])
                close_enough = all(float(vectors[f] @ vectors[face]) >= 0.78 for f in supported)
                # A reference must be a different capture than every target and than the other reference.
                distinct = all(
                    len(list(distinct_capture_indexes([evidence, other]))) == 2
                    for other in [*captures, *(capture_evidence(capture_row[r]) for r in references)]
                )
                if close_enough and distinct:
                    references.append(face)
                if len(references) == 2:
                    break
            if len(references) < 2:
                continue
            kind, independent = "hint", sum(1 for _ in distinct_capture_indexes(captures))
        ratio = len(supported) / size
        distance, margin = float(np.median(distances[anchor])), float(np.median(margins[anchor]))
        distance_quality = float(np.clip((anchor_limit - distance) / max(0.12, anchor_limit - 0.18), 0, 1))
        margin_quality = float(np.clip(margin / 0.16, 0, 1))
        score = 0.40 * ratio + 0.25 * distance_quality + 0.35 * margin_quality
        status = "dismissed" if rng.random() < 0.03 else "pending"
        token = hashlib.sha256(f"{generation}:{cluster}:{person}".encode()).hexdigest()[:32]
        rows.append(
            (
                int(cluster_id_of[cluster]),
                person + 1,
                float(score),
                distance,
                margin,
                len(supported),
                size,
                float(ratio),
                status,
                json.dumps(sorted(int(face_id_of[f]) for f in supported)),
                json.dumps(sorted(int(face_id_of[f]) for f in references)),
                kind,
                int(independent),
                generation,
                token,
            )
        )
    return rows


def write_history(cur, rng, cfg: Config, plan: Structure, face_id_of, cluster_id_of, cluster_first, next_cluster_id):
    """Journal undoable actions whose after-state is the library's current state."""
    from backend.services.face_action_history import _selected_states

    def faces_of(cluster):
        start = cluster_first[cluster]
        return [int(face_id_of[f]) for f in range(start, start + min(int(plan.cl_size[cluster]), 30))]

    pools = {
        "assign_person": np.flatnonzero((plan.cl_kind == KIND_NAMED) & ~plan.cl_foreign),
        "mark_not_face": np.flatnonzero(plan.cl_kind == KIND_NOT_FACE),
        "mark_unknown_person": np.flatnonzero(plan.cl_kind == KIND_UNKNOWN),
        # Only persons who still have a named group can have given a face away.
        "move_to_unnamed": np.flatnonzero(
            (plan.cl_kind == KIND_UNNAMED)
            & np.isin(plan.cl_person, np.unique(plan.cl_person[plan.cl_kind == KIND_NAMED]))
        ),
    }
    actions = rng.choice(list(pools), size=cfg.history_entries, p=[0.55, 0.12, 0.13, 0.20])
    cluster_counter = next_cluster_id
    for index, action in enumerate(actions):
        pool = pools[str(action)]
        if len(pool) == 0:
            continue
        cluster = int(rng.choice(pool))
        face_ids = faces_of(cluster)
        after = _selected_states(cur, face_ids)
        before = []
        for state in after:
            earlier = dict(state)
            if action == "move_to_unnamed":
                person = int(plan.cl_person[cluster])
                donor = next(
                    (
                        int(c)
                        for c in rng.permutation(
                            np.flatnonzero((plan.cl_person == person) & (plan.cl_kind == KIND_NAMED))
                        )[:1]
                    ),
                    None,
                )
                earlier.update(
                    cluster_id=int(cluster_id_of[donor]),
                    cluster_label=None,
                    person_id=person + 1,
                    person_name=plan.names[person],
                    review_status="active",
                )
            else:
                earlier.update(
                    cluster_id=cluster_counter,
                    cluster_label=None,
                    person_id=None,
                    person_name=None,
                    review_status="active",
                    provenance=None,
                    trusted_person_id=None,
                )
            before.append(earlier)
        cluster_counter += 1
        person_name = after[0]["person_name"] if action == "assign_person" else None
        created = (NOW - timedelta(hours=len(actions) - index, minutes=int(rng.integers(0, 50)))).isoformat(
            timespec="seconds"
        )
        cur.execute(
            """INSERT INTO face_action_history (id, action, person_name, face_count, created_at, before_state, after_state)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                hashlib.sha256(f"history:{index}:{cluster}".encode()).hexdigest()[:32],
                str(action),
                person_name,
                len(face_ids),
                created,
                json.dumps(before, separators=(",", ":")),
                json.dumps(after, separators=(",", ":")),
            ),
        )
        cur.executemany("INSERT OR IGNORE INTO face_action_watch(face_id) VALUES (?)", ((fid,) for fid in face_ids))
    count = cur.execute("SELECT COUNT(*) FROM face_action_history").fetchone()[0]
    cur.execute("UPDATE face_action_state SET revision = ? WHERE id = 1", (count,))
    return count


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate a synthetic Face Manager library at realistic scale.")
    parser.add_argument("data_dir", type=Path)
    parser.add_argument("--size", choices=sorted(PRESETS), default="small")
    parser.add_argument("--seed", type=int, default=20260101)
    parser.add_argument("--profile", type=Path, help="JSON from scripts/library-profile.py (aggregates only)")
    parser.add_argument(
        "--legacy-recipe",
        action="store_true",
        help="record the previous clustering recipe so the app runs its one-time regroup",
    )
    parser.add_argument(
        "--stale-suggestions",
        action="store_true",
        help="leave person suggestions unpublished so the app computes them at startup",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="replace a library this tool generated earlier (never touches other libraries)",
    )
    parser.add_argument(
        "--image-scale",
        type=int,
        default=1,
        help="multiply the 160x120 photo size (e.g. 10 renders 1600x1200 files for realistic decode cost)",
    )
    parser.add_argument("--workers", type=int, default=min(4, os.cpu_count() or 1))
    parser.add_argument(
        "--shapes",
        type=Path,
        help="JSON object of Config fields to override (a scenario: e.g. named_cap, persons); "
        "writes truth.npz like --difficulty hard",
    )
    parser.add_argument(
        "--difficulty",
        choices=("normal", "hard"),
        default="normal",
        help="hard: more persons, relatives and twins, drift, look-alikes, low-quality faces, mixed "
        "groups and a heavier size tail; writes truth.npz with each face's real identity",
    )
    args = parser.parse_args()
    scale = max(1, args.image_scale)

    root = args.data_dir.expanduser().resolve()
    database = root / "database.sqlite"
    if database.exists():
        if not (root / "scale-library.json").is_file():
            raise SystemExit(f"{database} exists and was not generated by this tool; refusing to touch it.")
        if not args.force:
            raise SystemExit(f"{database} exists; pass --force to replace the generated library in {root}.")
        for stale in (
            *root.glob("database.sqlite*"),
            root / "ui-preferences.sqlite",
            root / "scale-library.json",
            root / "truth.npz",
        ):
            stale.unlink(missing_ok=True)
        shutil.rmtree(root / "photos", ignore_errors=True)
        shutil.rmtree(root / "pre-migration-backups", ignore_errors=True)
    root.mkdir(parents=True, exist_ok=True)
    # Import backend modules only now: config resolves the database path at import time.
    os.environ["FACE_MANAGER_DATA_DIR"] = str(root)
    sys.path.insert(0, str(ROOT))

    started = last = time.perf_counter()
    timings: dict[str, float] = {}

    def lap(name):
        nonlocal last
        now = time.perf_counter()
        timings[name] = round(now - last, 1)
        last = now

    profile = json.loads(args.profile.read_text(encoding="utf-8")) if args.profile else None
    cfg = resolve_config(args.size, profile, args.difficulty)
    if args.shapes:
        apply_shapes(cfg, json.loads(args.shapes.read_text(encoding="utf-8")))
    structure_rng, vector_rng, photo_rng, misc_rng = (
        np.random.default_rng(s) for s in np.random.SeedSequence(args.seed).spawn(4)
    )

    plan = build_structure(cfg, structure_rng)
    lap("structure")
    vectors, bursts, _, low_quality = build_vectors(cfg, vector_rng, plan)
    lap("vectors")
    units = build_photos(cfg, photo_rng, plan, bursts)
    photos = layout_photos(cfg, photo_rng, plan, units, root)
    faces = len(plan.face_cluster)
    box = place_boxes(photo_rng, photos, faces)
    if low_quality.any():  # most low-quality faces are also tiny (the app compares those with care)
        tiny = np.flatnonzero(low_quality)[photo_rng.random(int(low_quality.sum())) < 0.6]
        side = photo_rng.integers(16, 22, len(tiny))
        box[tiny, 2], box[tiny, 3] = side, (side * 1.2).astype(int)
    lap("photos")

    face_kind = plan.cl_kind[plan.face_cluster]
    face_cluster = plan.face_cluster
    # Alias photos and already-renamed photos (those are no rename candidates).
    for index in photo_rng.choice(len(photos), size=min(cfg.alias_photos, len(photos)), replace=False):
        photos[int(index)]["alias"] = True
    names = plan.names
    named_photos = []
    for index, photo in enumerate(photos):
        ordered = sorted(photo["faces"], key=lambda f: (box[f, 0], f))
        photo["faces"] = ordered
        people = []
        for face in ordered:
            if face_kind[face] == KIND_NAMED and int(plan.cl_person[face_cluster[face]]) not in people:
                people.append(int(plan.cl_person[face_cluster[face]]))
        photo["people"] = people
        if people:
            named_photos.append(index)
    alias_named = sum(1 for i in named_photos if photos[i]["alias"])
    to_rename = max(0, len(named_photos) + alias_named - cfg.rename_candidates)
    eligible = [i for i in named_photos if not photos[i]["alias"]]
    for index in photo_rng.choice(eligible, size=min(to_rename, len(eligible)), replace=False) if eligible else []:
        photo = photos[int(index)]
        suffix = ", ".join(names[p] for p in photo["people"])
        photo["renamed"] = f" {suffix}"
        photo["stem"] += photo["renamed"]
    # The app lists a photo registered under its real folder and a symlink alias once.
    expected_candidates = sum(1 for i in named_photos if photos[i]["renamed"] is None)

    # Files on disk: photos/real/<year>/<event>/..., photos/alias -> real.
    real_root, alias_root = root / "photos" / "real", root / "photos" / "alias"
    real_root.mkdir(parents=True, exist_ok=True)
    if not alias_root.is_symlink():
        os.symlink("real", alias_root)
    jobs = []
    for index, photo in enumerate(photos):
        directory = real_root / photo["event"]["dir"]
        directory.mkdir(parents=True, exist_ok=True)
        photo["directory"] = str(directory)
        photo["filename"] = photo["stem"] + photo["ext"]
        photo["path"] = str(directory / photo["filename"])
        moment = photo["time"].replace(tzinfo=timezone.utc)
        jobs.append(
            (
                photo["path"],
                args.seed * 1_000_003 + index,
                [tuple(int(v) for v in box[f]) for f in photo["faces"]],
                int(moment.timestamp()) * 1_000_000_000,
                scale,
            )
        )
    from backend.db import schema  # noqa: E402  (data directory is set above)

    schema.init_db()
    lap("setup")
    results = render_files(jobs, max(1, args.workers))
    lap("files")

    from backend.services.person_names import sync_person_name_parts
    from backend.services.search_keys import location_search_keys
    from backend.services.storage import CLUSTERING_RECIPE_VERSION, get_clustering_profile
    from backend.models.embedding_space import CANONICAL_EMBEDDING_SPACE

    face_id_of = np.zeros(faces, dtype=np.int64)
    photo_of_face = np.zeros(faces, dtype=np.int64)
    sequence = []
    for index, photo in enumerate(photos):
        for face in photo["faces"]:
            sequence.append(face)
            photo_of_face[face] = index
    face_id_of[np.array(sequence)] = np.arange(1, faces + 1)
    permutation = misc_rng.permutation(len(plan.cl_kind))
    cluster_id_of = np.empty(len(plan.cl_kind), dtype=np.int64)
    cluster_id_of[permutation] = np.arange(1, len(plan.cl_kind) + 1)
    cluster_first = np.concatenate([[0], np.cumsum(plan.cl_size)[:-1]])

    # Per-photo database rows.
    image_rows, location_rows, alias_rows = [], [], []
    capture_of_photo = []
    for index, photo in enumerate(photos):
        size, mtime_ns, device, inode, ctime_ns, digest, visual = results[index]
        moment = photo["time"].replace(tzinfo=timezone.utc)
        dated = photo["dated"]
        lat = lon = captured = captured_utc = None
        source, scanned = "unavailable", "missing"
        if dated:
            scanned, captured = NOW_TEXT, iso_naive(photo["time"])
            if photo["event"]["gps"] and photo_rng.random() < 0.9:
                lat = photo["event"]["gps"][0] + float(photo_rng.normal(0, 0.002))
                lon = photo["event"]["gps"][1] + float(photo_rng.normal(0, 0.002))
                source, captured_utc = "gps_utc", moment.isoformat()
            elif photo_rng.random() < 0.5:
                source, captured_utc = "exif_original_offset", moment.isoformat()
            else:
                source = "local"
        image_id = index + 1
        image_rows.append(
            (
                image_id,
                photo["path"],
                photo["directory"],
                photo["filename"],
                digest,
                visual,
                NOW_TEXT,
                IMAGE_WIDTH * scale,
                IMAGE_HEIGHT * scale,
                1,
                lat,
                lon,
                captured,
                captured_utc,
                source,
                scanned,
            )
        )
        created = datetime.fromtimestamp(mtime_ns / 1e9, timezone.utc).isoformat()
        keys = location_search_keys(photo["path"], photo["filename"])
        location_rows.append(
            (
                image_id,
                image_id,
                photo["path"],
                photo["directory"],
                photo["filename"],
                created,
                size,
                mtime_ns,
                device,
                inode,
                ctime_ns,
                digest,
                photo["renamed"],
                *keys,
            )
        )
        capture_of_photo.append(
            {
                "image_id": image_id,
                "content_hash": digest,
                "visual_hash": visual,
                "directory": photo["directory"],
                "captured_at": captured,
                "captured_at_utc": captured_utc,
                "capture_time_source": source,
            }
        )
        if photo["alias"]:
            alias_dir = str(alias_root / photo["event"]["dir"])
            alias_path = str(Path(alias_dir) / photo["filename"])
            alias_keys = location_search_keys(alias_path, photo["filename"])
            alias_rows.append(
                (
                    image_id,
                    alias_path,
                    alias_dir,
                    photo["filename"],
                    created,
                    size,
                    mtime_ns,
                    device,
                    inode,
                    ctime_ns,
                    digest,
                    photo["renamed"],
                    *alias_keys,
                )
            )

    class CaptureLookup(dict):
        def __missing__(self, face):
            return capture_of_photo[int(photo_of_face[face])]

    capture_row = CaptureLookup()
    lap("rows")

    conn = schema.get_conn()
    conn.execute("PRAGMA synchronous = OFF")
    conn.execute("PRAGMA cache_size = -400000")
    conn.execute("BEGIN IMMEDIATE")
    cur = conn.cursor()
    cur.executemany("INSERT INTO person(id, name) VALUES (?, ?)", ((i + 1, n) for i, n in enumerate(names)))
    sync_person_name_parts(cur)
    cluster_rows = sorted(
        (int(cluster_id_of[c]), None, int(plan.cl_person[c]) + 1 if plan.cl_kind[c] == KIND_NAMED else None)
        for c in range(len(plan.cl_kind))
    )
    cur.executemany("INSERT INTO cluster(id, label, person_id) VALUES (?, ?, ?)", cluster_rows)
    cur.executemany(
        """INSERT INTO image(id, path, directory, filename, content_hash, visual_hash, processed_at, raw_width, raw_height,
           exif_orientation, latitude, longitude, captured_at, captured_at_utc, capture_time_source, metadata_scanned_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        image_rows,
    )
    cur.executemany(
        """INSERT INTO image_location(id, image_id, path, directory, filename, created_at, file_size, modified_at_ns,
           file_device, file_inode, file_changed_at_ns, content_hash, person_name_suffix, search_filename_key, search_path_key)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        location_rows,
    )
    cur.executemany(
        """INSERT INTO image_location(image_id, path, directory, filename, created_at, file_size, modified_at_ns,
           file_device, file_inode, file_changed_at_ns, content_hash, person_name_suffix, search_filename_key, search_path_key)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        alias_rows,
    )

    manual = set(
        int(f)
        for f in misc_rng.choice(
            np.flatnonzero(face_kind <= KIND_UNNAMED), size=min(cfg.manual_faces, faces), replace=False
        )
    )

    def face_rows():
        for face in sequence:
            x, y, w, h = box[face]
            yield (
                int(face_id_of[face]),
                int(photo_of_face[face]) + 1,
                float(x * scale),
                float(y * scale),
                float(w * scale),
                float(h * scale),
                int(cluster_id_of[face_cluster[face]]),
                STATUS_BY_KIND[int(face_kind[face])],
                vectors[face].tobytes(),
                "limited_v1" if min(w, h) < 24 else None,
                1 if face in manual else 0,
                CANONICAL_EMBEDDING_SPACE,
            )

    cur.executemany(
        """INSERT INTO face(id, image_id, bbox_x, bbox_y, bbox_w, bbox_h, cluster_id, review_status, embedding,
           comparison_quality, is_manual, embedding_space) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        face_rows(),
    )
    lap("insert_faces")

    named_faces = np.flatnonzero(face_kind == KIND_NAMED)
    draw = misc_rng.random(len(named_faces))
    meta = []
    for face, value in zip(named_faces, draw):
        person = int(plan.cl_person[face_cluster[face]]) + 1
        provenance = "manual" if (face in manual or value < 0.08) else "accepted" if value < 0.38 else "automatic"
        trusted = person if misc_rng.random() < 0.03 else None
        if cfg.shaped and (plan.cl_foreign[face_cluster[face]] or plan.mixed_faces[face]):
            trusted = None  # nobody confirms a stranger's face as an example on purpose
        meta.append((int(face_id_of[face]), provenance, trusted))
    cur.executemany(
        "INSERT INTO face_assignment_metadata(face_id, provenance, trusted_person_id) VALUES (?, ?, ?)", meta
    )

    # Rejections (look-alike strangers are not the person they resemble), dismissals, separations.
    rejections = set()
    for ident, person in plan.lookalike_of.items():
        for cluster in np.flatnonzero((plan.cl_ident == ident) & (plan.cl_kind == KIND_UNNAMED)):
            for face in range(cluster_first[cluster], cluster_first[cluster] + plan.cl_size[cluster]):
                if len(rejections) < cfg.rejections:
                    rejections.add((int(face_id_of[face]), person + 1))
    pool = np.flatnonzero(face_kind == KIND_UNNAMED)
    while len(rejections) < cfg.rejections and len(pool):
        face = int(misc_rng.choice(pool))
        rejections.add((int(face_id_of[face]), int(misc_rng.integers(1, cfg.persons + 1))))
    cur.executemany("INSERT OR IGNORE INTO face_person_rejection(face_id, person_id) VALUES (?, ?)", sorted(rejections))
    named_identity = np.flatnonzero((face_kind == KIND_UNNAMED) & (plan.cl_person[face_cluster] >= 0))
    dismissals = (
        {
            (int(face_id_of[f]), int(plan.cl_person[face_cluster[f]]) + 1)
            for f in misc_rng.choice(
                named_identity, size=min(len(named_identity), max(1, cfg.rejections // 2)), replace=False
            )
        }
        if len(named_identity)
        else set()
    )
    cur.executemany(
        "INSERT OR IGNORE INTO person_batch_dismissal(face_id, person_id) VALUES (?, ?)", sorted(dismissals)
    )
    separations, big = set(), np.flatnonzero((plan.cl_kind == KIND_UNNAMED) & (plan.cl_size >= 4))
    while len(separations) < cfg.separations and len(big):
        cluster = int(misc_rng.choice(big))
        first, second = sorted(
            int(face_id_of[cluster_first[cluster] + int(i)])
            for i in misc_rng.choice(plan.cl_size[cluster], size=2, replace=False)
        )
        separations.add((first, second))
    cur.executemany(
        "INSERT OR IGNORE INTO face_pair_separation(first_face_id, second_face_id) VALUES (?, ?)", sorted(separations)
    )

    favorites = misc_rng.choice(len(photos), size=min(len(photos), max(5, len(photos) // 250)), replace=False)
    cur.executemany(
        "INSERT INTO image_favorite(image_id, favorited_at) VALUES (?, ?)", ((int(i) + 1, NOW_TEXT) for i in favorites)
    )
    lap("insert_meta")

    # Suggestions, history and the settings that make the library look finished.
    generation = 1
    suggestions = []
    if not args.stale_suggestions:
        suggestions = compute_suggestions(
            misc_rng,
            plan,
            vectors,
            cluster_first,
            face_id_of,
            cluster_id_of,
            capture_row,
            get_clustering_profile(conn),
            generation,
        )
        cur.executemany(
            """INSERT INTO cluster_person_suggestion(cluster_id, person_id, confidence, best_distance, runner_up_margin,
               support_count, face_count, support_ratio, status, eligible_face_ids, reference_face_ids, proposal_kind,
               independent_capture_count, generation, snapshot_token) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            suggestions,
        )
        cur.execute(
            "UPDATE person_suggestion_state SET generation = ?, processed_generation = ? WHERE id = 1",
            (generation, generation),
        )
    history_count = (
        write_history(cur, misc_rng, cfg, plan, face_id_of, cluster_id_of, cluster_first, len(plan.cl_kind) + 1000)
        if cfg.history_entries
        else 0
    )
    recipe = CLUSTERING_RECIPE_VERSION - 1 if args.legacy_recipe else CLUSTERING_RECIPE_VERSION
    settings = [
        ("last_seen_changelog_version", (ROOT / "VERSION").read_text().strip()),
        ("automatic_update_checks", "0"),
    ]
    if recipe >= 1:
        settings.append(("clustering_recipe", f"{recipe}:current"))
    cur.executemany("INSERT OR REPLACE INTO app_settings(key, value) VALUES (?, ?)", settings)
    conn.commit()
    lap("insert_derived")

    summary = {
        "size": args.size,
        "seed": args.seed,
        "faces": faces,
        "named_faces": int((face_kind == KIND_NAMED).sum()),
        "unnamed_faces": int((face_kind == KIND_UNNAMED).sum()),
        "archived_faces": {
            "not_face": int((face_kind == KIND_NOT_FACE).sum()),
            "unknown_person": int((face_kind == KIND_UNKNOWN).sum()),
        },
        "persons": cfg.persons,
        "clusters": int(len(plan.cl_kind)),
        "named_clusters": int((plan.cl_kind == KIND_NAMED).sum()),
        "unnamed_clusters": int((plan.cl_kind == KIND_UNNAMED).sum()),
        "unnamed_cluster_sizes": {
            label: int(count)
            for label, count in zip(
                CLUSTER_LABELS,
                np.histogram(plan.cl_size[plan.cl_kind == KIND_UNNAMED], bins=[1, 2, 3, 4, 11, 101, 10**9])[0],
            )
        },
        "photos": len(photos),
        "photo_locations": len(photos) + len(alias_rows),
        "alias_photos": len(alias_rows),
        "photos_without_faces": sum(1 for p in photos if not p["faces"]),
        "rename_candidates": expected_candidates,
        "suggestions": len(suggestions),
        "history_entries": history_count,
        "recipe": f"{recipe}:current",
        "burst_faces": int(sum(len(b) for b in bursts)),
    }
    manifest = dict(summary)
    manifest["special"] = {
        "outlier_person_id": 1,
        "outlier_cluster_ids": sorted(int(cluster_id_of[c]) for c in plan.foreign_clusters),
        "outlier_foreign_faces": int(plan.cl_size[plan.foreign_clusters].sum()) if plan.foreign_clusters else 0,
        "ambiguous_first_name_person_ids": [2, 3],
        "person_names": names,
        "real_photo_root": str(real_root),
        "alias_photo_root": str(alias_root),
    }
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()
    from backend.services.ui_preferences import update_ui_preferences

    update_ui_preferences({"help_introduction_seen": True, "help_introduction_v2": "completed"})
    if cfg.shaped:
        manifest["difficulty"] = cfg.difficulty
        manifest["special"]["duplicate_person_ids"] = [[a + 1, b + 1] for a, b in plan.duplicates]
        manifest["special"]["merged_person_ids"] = [[a + 1, b + 1] for a, b in plan.merged]
        manifest["special"]["relatives"] = [
            {"person_ids": [first + 1, second + 1], "gap": round(gap, 3), "kind": kind}
            for first, second, gap, kind in plan.relatives
        ]
        manifest["special"]["drift_person_ids"] = [ident + 1 for ident in plan.drift_idents if ident < cfg.persons]
        manifest["special"]["mixed_cluster_ids"] = sorted(
            {int(cluster_id_of[c]) for c in plan.face_cluster[plan.mixed_faces]}
        )
        manifest["special"]["mixed_foreign_faces"] = int(plan.mixed_faces.sum())
        manifest["special"]["low_quality_faces"] = int(low_quality.sum())
        manifest["special"]["lookalike_identities"] = len(plan.lookalike_of)
        # Ground truth for scripts/evaluate-scale-clustering.py: rows sorted by face id.
        order = np.argsort(face_id_of)
        lookalike = np.full(plan.n_idents, -1, dtype=np.int64)
        for ident, person in plan.lookalike_of.items():
            lookalike[ident] = person + 1
        np.savez_compressed(
            root / "truth.npz",
            face_id=face_id_of[order],
            ident=plan.face_ident[order],
            kind=face_kind[order],
            low_quality=low_quality[order],
            mixed=plan.mixed_faces[order],
            ident_person=np.array([p + 1 if p >= 0 else 0 for p in plan.ident_person], dtype=np.int64),
            lookalike_person=lookalike,
            relatives=np.array(
                [(a + 1, b + 1, round(g, 4), 1 if k == "twin" else 0) for a, b, g, k in plan.relatives]
                or np.zeros((0, 4)),
                dtype=np.float64,
            ),
            drift_person=np.array([i + 1 for i in plan.drift_idents if i < cfg.persons], dtype=np.int64),
            duplicates=np.array([(a + 1, b + 1) for a, b in plan.duplicates] or np.zeros((0, 2)), dtype=np.int64),
            merged=np.array([(a + 1, b + 1) for a, b in plan.merged] or np.zeros((0, 2)), dtype=np.int64),
        )
    (root / "scale-library.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    lap("finish")
    summary["database_mb"] = round(sum(f.stat().st_size for f in root.glob("database.sqlite*")) / 1e6, 1)
    summary["seconds"] = round(time.perf_counter() - started, 1)
    summary["timings"] = timings
    print(json.dumps(summary, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
