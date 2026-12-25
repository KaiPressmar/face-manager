#!/usr/bin/env python3
"""Seed an isolated example library for the README screenshots.

    python scripts/readme-screenshot-fixture.py DATA_DIR --sources CACHE_DIR

The library uses real, redistributable photographs (see
docs/screenshots/photo-credits.md), downloaded into CACHE_DIR when missing:

* Eileen Collins: public-domain NASA portrait shipped with scikit-image
  (``skimage.data.astronaut``).
* Grace Hopper: public-domain U.S. Navy portrait from Matplotlib's sample data.
* 30 public-domain National Park Service photos, as the reduced copies that
  Vistarium serves (https://github.com/joshkaspar/vistarium).

The `search` and `indexing` variants install the two optional search models into a copy of the library from
`--models DIR` (the semantic archive and the visual checkpoint are downloaded there when missing; they are never
committed). The app verifies both files against its pinned checksums.

The face recognition model is not needed. Each portrait photo is a cropped,
mirrored or colour-, brightness- and sharpness-adjusted variant of one of the
two portraits; its face box sits on the real face. Faces receive synthetic
512-d embeddings (identity centre + group offset + noise, as
scripts/scale-library.py builds them), stored in the canonical embedding space.
Persons, groups, archive entries and the travel album are example data. The
app itself computes suggestions, "Pro Person", outliers and review hints from
these embeddings after it starts.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import sqlite3
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
from PIL import Image, ImageEnhance, ImageOps

ROOT = Path(__file__).resolve().parent.parent
GRACE_URL = "https://raw.githubusercontent.com/matplotlib/matplotlib/v3.10.1/lib/matplotlib/mpl-data/sample_data/grace_hopper.jpg"
VISTARIUM_THUMB = "https://raw.githubusercontent.com/joshkaspar/vistarium/master/docs/thumbs/{}.webp"
NOW = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)
NOW_TEXT = NOW.strftime("%Y-%m-%d %H:%M:%S")
DIM = 512
# Face boxes (x, y, w, h) on the original portraits.
EILEEN_BOX = (178, 66, 86, 108)
GRACE_BOX = (165, 138, 185, 205)

# NPS asset id, park, short file name, latitude, longitude, local capture time.
# The September 2025 trip runs Grand Canyon -> Joshua Tree -> Death Valley -> Zion -> Bryce -> Arches near Moab;
# Moab was also visited in 2023 and 2024 (three stops at the same place). The first and last stops lie
# within 12 km of places in the map's bundled place index, so the trip suggestion gets a name.
NPS = [
    ("6b918358-2e2f-4adc-a41a-064076de12a5", "Grand Canyon", "Mather-Point", 36.0619, -112.1076, "2025-09-10T08:00"),
    ("73081278-ccd9-4dc0-8be6-e15ad35ab41d", "Grand Canyon", "Cape-Royal", 36.1190, -111.9480, "2025-09-10T10:00"),
    ("4e764f92-d17d-4d57-b809-3367f5f7c470", "Grand Canyon", "Lipan-Point", 36.0330, -111.8530, "2025-09-10T12:30"),
    ("3053935e-1dd8-b71b-0bb9-57e4b4014c17", "Grand Canyon", "Wintersturm", 36.0570, -112.1400, "2025-09-10T15:00"),
    ("402e69b6-8b1a-40a0-8df5-4ef99d7b6671", "Grand Canyon", "Rauch-am-Rand", 36.0600, -112.1200, "2025-09-10T17:30"),
    (
        "4b9fb924-7665-4ea3-b2e4-e6155b2db7da",
        "Joshua Tree",
        "Hidden-Valley-Campground",
        34.0128,
        -116.1680,
        "2025-09-11T08:10",
    ),
    (
        "9560b49b-7079-4920-b475-ffbfa440f7e2",
        "Joshua Tree",
        "Hidden-Valley-Zeltplatz",
        34.0131,
        -116.1683,
        "2025-09-11T08:40",
    ),
    (
        "adcb6564-3066-4086-b3c3-197e6458b75c",
        "Joshua Tree",
        "Cholla-Garden-Milchstrasse",
        33.9253,
        -115.9290,
        "2025-09-11T21:30",
    ),
    (
        "40e8947a-e6c7-440f-83b5-a8388b2cc8e4",
        "Joshua Tree",
        "Hidden-Valley-Camping",
        34.0126,
        -116.1678,
        "2025-09-11T09:05",
    ),
    ("d830ce89-b969-4846-982b-566ee45201e9", "Joshua Tree", "Elk-Fire", 34.0700, -116.0400, "2025-09-11T11:20"),
    ("406cd58d-1dd8-b71b-0b1b-8f084925f832", "Death Valley", "Badwater", 36.2300, -116.7700, "2025-09-12T09:15"),
    ("cc311a3f-fea8-4835-b3a5-f6a2b877e5f4", "Death Valley", "Nachthimmel", 36.4620, -116.8670, "2025-09-12T22:10"),
    (
        "8cb57b28-1eb8-40a2-b6f6-6fc7d0f02aa1",
        "Death Valley",
        "Mesquite-Flat-Duenen",
        36.6060,
        -117.1150,
        "2025-09-12T16:40",
    ),
    ("224a40e0-e9fa-42f2-be30-1512c2955c8d", "Death Valley", "Flutsee", 36.2290, -116.7690, "2025-09-12T10:30"),
    (
        "51dea8fb-a860-41d6-ae04-81bab036eee0",
        "Death Valley",
        "Panamint-Mountains",
        36.4640,
        -117.0850,
        "2025-09-12T14:00",
    ),
    (
        "80b8a417-ae4c-4380-b9d6-c9285871f190",
        "Zion",
        "Bridge-Mountain-Milchstrasse",
        37.1990,
        -112.9870,
        "2025-09-13T22:30",
    ),
    ("ca7c87d7-2723-4639-aa45-19a0cafa08a2", "Zion", "Watchman", 37.1985, -112.9860, "2025-09-13T23:00"),
    ("2501fa4c-155d-451f-6785-6e3144f8cb36", "Zion", "Kolob-Canyons-Road", 37.4530, -113.2250, "2025-09-13T09:30"),
    ("a9eccfab-02de-451b-9131-3e3681af47a0", "Zion", "Temple-of-Sinawava", 37.2850, -112.9480, "2025-09-13T13:00"),
    ("bca62c3b-155d-451f-676f-60bfd2a60e9e", "Zion", "Plateau-Regen", 37.2600, -112.9500, "2025-09-13T16:20"),
    (
        "cc789c21-2bb4-4285-9de9-dbcd85f669c0",
        "Bryce Canyon",
        "Inspiration-Point",
        37.6080,
        -112.1690,
        "2025-09-14T09:00",
    ),
    ("477e38b7-45f4-4438-8911-88245b85e81a", "Bryce Canyon", "Whiteman-Trail", 37.5580, -112.2120, "2025-09-14T11:10"),
    (
        "786c0619-efe3-481a-905c-977e4523f95f",
        "Bryce Canyon",
        "Noon-Canyon-Butte",
        37.5550,
        -112.2100,
        "2025-09-14T12:00",
    ),
    ("edd4cc77-26c1-45b2-bee8-1dbc979a4606", "Bryce Canyon", "Swamp-Canyon", 37.5950, -112.1600, "2025-09-14T14:30"),
    ("629cc2bf-10e5-4c76-bbec-a08a6edc24c4", "Bryce Canyon", "Mud-Canyon", 37.5940, -112.1620, "2025-09-14T15:00"),
    ("273fe915-155d-451f-6782-2c0ac6b3ca09", "Arches", "Moab-Highway-191", 38.6203, -109.6011, "2023-09-15T11:30"),
    ("39417b42-1dd8-b71b-0bc6-3976281a46b3", "Arches", "Balanced-Rock", 38.6209, -109.6014, "2024-09-15T12:30"),
    ("27329a04-fa91-4cb2-be01-30fac623170d", "Arches", "Courthouse-Towers", 38.6205, -109.6012, "2025-09-15T13:30"),
    ("20ba3976-155d-451f-677c-de4ce8418f54", "Arches", "Turret-Arch", 38.6206, -109.6013, "2025-09-15T14:30"),
    ("1fe16d77-155d-451f-67be-aa70882ebd52", "Arches", "Double-O-Arch", 38.6207, -109.6010, "2025-09-15T15:30"),
]
PARK_ZONES = {"Joshua Tree": -7, "Death Valley": -7, "Zion": -6, "Bryce Canyon": -6, "Grand Canyon": -7, "Arches": -6}


def download(url: str, target: Path) -> Path:
    if not target.is_file() or not target.stat().st_size:
        target.parent.mkdir(parents=True, exist_ok=True)
        request = urllib.request.Request(url, headers={"User-Agent": "face-manager-readme-screenshots"})
        partial = target.with_suffix(target.suffix + ".part")
        with urllib.request.urlopen(request, timeout=60) as response, partial.open("wb") as stream:
            shutil.copyfileobj(response, stream, 1024 * 1024)
        partial.replace(target)
    return target


def fetch_models(cache: Path) -> dict:
    """Download the two search models the app itself offers (pinned URLs) into CACHE_DIR when missing."""
    sys.path.insert(0, str(ROOT))
    from backend.models import semantic_model, visual_model

    cache.mkdir(parents=True, exist_ok=True)
    archive = download(semantic_model.SEMANTIC_ARCHIVE_URL, cache / "semantic-model.zip")
    checkpoint = download(visual_model._CHECKPOINT_URL, cache / "visual-checkpoint.pth")
    return {"semantic": archive, "visual": checkpoint}


def sources(cache: Path) -> dict:
    from skimage import data

    cache.mkdir(parents=True, exist_ok=True)
    astronaut = cache / "astronaut.png"
    if not astronaut.is_file():
        Image.fromarray(data.astronaut()).save(astronaut)
    grace = download(GRACE_URL, cache / "grace_hopper.jpg")
    nps = {}
    for asset, *_ in NPS:
        nps[asset] = download(VISTARIUM_THUMB.format(asset), cache / "nps" / f"{asset}.webp")
    return {"eileen": astronaut, "grace": grace, "nps": nps}


def unit(vectors):
    vectors = np.asarray(vectors, dtype=np.float32)
    return vectors / np.linalg.norm(vectors, axis=-1, keepdims=True)


def blend(center, direction, similarity):
    """A unit vector with the given cosine similarity to ``center``."""
    direction = unit(direction - (direction @ center) * center)
    return unit(similarity * center + math.sqrt(1 - similarity**2) * direction)


def variant(original: Image.Image, box, rng, *, style="normal", size=640):
    """Crop around the face and adjust the result; return the image and its face box."""
    x, y, w, h = box
    cx, cy = x + w / 2 + rng.uniform(-0.25, 0.25) * w, y + h / 2 + rng.uniform(-0.2, 0.3) * h
    side = min(original.width, original.height, w * rng.uniform(2.2, 3.6))
    left = min(max(0, cx - side / 2), original.width - side)
    top = min(max(0, cy - side / 2), original.height - side)
    scale = size / side
    image = original.crop((round(left), round(top), round(left + side), round(top + side))).resize(
        (size, size), Image.LANCZOS
    )
    face = [(x - left) * scale, (y - top) * scale, w * scale, h * scale]
    if rng.random() < 0.45:
        image = ImageOps.mirror(image)
        face[0] = size - face[0] - face[2]
    image = ImageEnhance.Brightness(image).enhance(rng.uniform(0.82, 1.2))
    image = ImageEnhance.Contrast(image).enhance(rng.uniform(0.85, 1.15))
    image = ImageEnhance.Sharpness(image).enhance(rng.uniform(0.3, 1.8))
    if style == "sepia":
        gray = ImageOps.grayscale(image)
        image = ImageOps.colorize(gray, black=(38, 26, 14), white=(250, 236, 205))
    elif style == "faded":
        image = ImageEnhance.Color(image).enhance(rng.uniform(0.15, 0.35))
    else:
        image = ImageEnhance.Color(image).enhance(rng.uniform(0.65, 1.35))
    return image.convert("RGB"), tuple(round(v, 1) for v in face)


def add_import_review(root: Path) -> None:
    """Record a finished import of two photos from an unnamed group, ready for face review."""
    manifest = json.loads((root / "readme-screenshots.json").read_text(encoding="utf-8"))
    created = NOW - timedelta(hours=3)
    with sqlite3.connect(root / "database.sqlite") as conn:
        images = [
            row[0]
            for row in conn.execute(
                "SELECT image_id FROM face WHERE cluster_id = ? ORDER BY id DESC LIMIT 2",
                (manifest["clusters"]["eileen-open-4"],),
            )
        ]
        conn.execute(
            """INSERT INTO import_job(id, folder_path, status, created_at, started_at, finished_at, total_images,
               hashed_images, processed_images, total_faces, processed_faces, queue_order)
               VALUES (?, ?, 'completed', ?, ?, ?, ?, ?, ?, ?, ?, 1)""",
            (
                "readme-import",
                str(root / "Fotos" / "Neue Porträts"),
                created.isoformat(),
                created.isoformat(),
                (created + timedelta(minutes=2)).isoformat(),
                len(images),
                len(images),
                len(images),
                len(images),
                len(images),
            ),
        )
        # The folder also held a WebP file, which the import skipped.
        conn.execute(
            "UPDATE import_job SET issue_report = ? WHERE id = 'readme-import'",
            (
                json.dumps(
                    {
                        "added_images": len(images),
                        "known_images": 0,
                        "unsupported_format_scan": {"counts": {"dng": 1}, "scope": "folder", "complete": True},
                    }
                ),
            ),
        )
        conn.execute("INSERT INTO import_review_run(job_id, ready) VALUES ('readme-import', 1)")
        conn.executemany(
            "INSERT INTO import_photo(image_id, job_id) VALUES (?, 'readme-import')", [(image,) for image in images]
        )


def take_source_offline(root: Path) -> None:
    """Register a travel photo folder that has gone missing, with an import still queued for it.

    On start the app finds the folder unreachable, warns about it, and keeps the import waiting.
    """
    folder = str(root.parent / "Reisefotos")
    checked = (NOW - timedelta(days=2)).isoformat()
    with sqlite3.connect(root / "database.sqlite") as conn:
        conn.execute(
            """INSERT INTO import_source(id, folder_path, last_scan_at, last_success_at, due_at)
               VALUES ('readme-travel', ?, ?, ?, 0)""",
            (folder, checked, checked),
        )
        conn.execute(
            """INSERT INTO import_job(id, folder_path, status, created_at, queue_order)
               VALUES ('readme-travel-import', ?, 'queued', ?, 1)""",
            (folder, (NOW - timedelta(minutes=5)).isoformat()),
        )


def install_search_models(root: Path, models: Path | None) -> None:
    """Install both search models offline; the scenes switch the indexes on through the API.

    The semantic archive goes through the app's own installer. The visual weights are fetched by the app on first
    use; here the installer reads the cached checkpoint instead of the network.
    """
    if models is None:
        raise SystemExit("--models is required for this variant")
    os.environ["FACE_MANAGER_DATA_DIR"] = str(root)
    sys.path.insert(0, str(ROOT))
    from backend.models import semantic_model, visual_model

    files = fetch_models(models.expanduser().resolve())
    with files["semantic"].open("rb") as archive:
        semantic_model.install_semantic_model(root, archive)
    visual_model._CHECKPOINT_URL = files["visual"].as_uri()
    visual_model.download_visual_model(root)
    print(f"Installed the search models in {root}")


def add_sync_folder(root: Path) -> None:
    """Create the empty sync folder in which the shared library scene starts a shared state."""
    (root.parent / "Abgleich").mkdir(exist_ok=True)


def prepare_recovery(root: Path) -> None:
    """Save an external backup next to the library, then leave an unreadable restore record behind.

    On the next start the app cannot finish the interrupted restore and asks for an external backup.
    """
    backup = root.parent / "Externe-Rettungskopie.sqlite"
    with sqlite3.connect(root / "database.sqlite") as source, sqlite3.connect(backup) as target:
        source.backup(target)
    stamp = int(NOW.timestamp() * 1e9)
    os.utime(backup, ns=(stamp, stamp))
    (root / "database.sqlite.restore-recovery.json").write_text("{}", encoding="utf-8")


def add_album_suggestion_examples(root: Path) -> None:
    with sqlite3.connect(root / "database.sqlite") as conn:
        portraits = conn.execute(
            "SELECT id FROM image WHERE latitude IS NULL AND media_type = 'photo' "
            "AND content_hash IS NOT NULL GROUP BY content_hash ORDER BY id LIMIT 6"
        ).fetchall()
        start = datetime(2025, 10, 4, 15, 30)
        conn.executemany(
            "UPDATE image SET captured_at = ?, captured_at_utc = NULL, capture_time_source = 'local' WHERE id = ?",
            [
                ((start + timedelta(minutes=5 * offset)).isoformat(), image_id)
                for offset, (image_id,) in enumerate(portraits)
            ],
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("data_dir", type=Path)
    parser.add_argument("--sources", type=Path, help="cache directory for the downloaded originals")
    parser.add_argument("--seed", type=int, default=323)
    parser.add_argument("--models", type=Path, help="cache directory for the search models (search/indexing variants)")
    variants = {
        "album-suggestions": add_album_suggestion_examples,
        "search": lambda root: install_search_models(root, args.models),
        "indexing": lambda root: install_search_models(root, args.models),
        "wlan": lambda root: None,
        "import-review": add_import_review,
        "source-offline": take_source_offline,
        "shared-library": add_sync_folder,
        "recovery": prepare_recovery,
    }
    parser.add_argument(
        "--variant", choices=variants, help="adjust a copy of a seeded library for the scenes of a later phase"
    )
    args = parser.parse_args()
    root = args.data_dir.expanduser().resolve()
    if args.variant:
        variants[args.variant](root)
        return 0
    if args.sources is None:
        parser.error("--sources is required")
    if (root / "database.sqlite").exists():
        raise SystemExit(f"{root} already holds a library; use an empty directory.")
    root.mkdir(parents=True, exist_ok=True)
    originals = sources(args.sources.expanduser().resolve())

    os.environ["FACE_MANAGER_DATA_DIR"] = str(root)
    sys.path.insert(0, str(ROOT))
    from backend.db import schema
    from backend.db.schema import get_file_created_at
    from backend.models.embedding_space import CANONICAL_EMBEDDING_SPACE
    from backend.services.person_names import sync_person_name_parts
    from backend.services.photo_identity import visual_photo_hash
    from backend.services.preview_cache import get_image_geometry
    from backend.services.search_keys import location_search_keys
    from backend.services.storage import CLUSTERING_RECIPE_VERSION
    from backend.services.ui_preferences import update_ui_preferences

    rng = np.random.default_rng(args.seed)
    eileen_photo = Image.open(originals["eileen"]).convert("RGB")
    grace_photo = Image.open(originals["grace"]).convert("RGB")
    identity = {"eileen": unit(rng.standard_normal(DIM)), "grace": unit(rng.standard_normal(DIM))}
    # A second appearance of Eileen (older, sepia prints): same profile, clearly different embeddings.
    eileen_b = blend(identity["eileen"], rng.standard_normal(DIM), 0.38)

    # (key, person (named) or None, identity, archive status, style, group size(s), group centre spread)
    groups = []

    def group(
        key,
        size,
        ident,
        *,
        person=None,
        status="active",
        style="normal",
        center=None,
        tau=0.18,
        sigma=0.22,
        provenance="automatic",
    ):
        groups.append(
            {
                "key": key,
                "size": size,
                "ident": ident,
                "person": person,
                "status": status,
                "style": style,
                "center": center,
                "tau": tau,
                "sigma": sigma,
                "provenance": provenance,
            }
        )

    group("eileen-a1", 6, "eileen", person=1, provenance="manual")
    group("eileen-a2", 5, "eileen", person=1, provenance="accepted")
    group("eileen-b", 4, "eileen", person=1, style="sepia", center=eileen_b, tau=0.05, provenance="accepted")
    group("grace-1", 7, "grace", person=2, provenance="manual")
    group("grace-2", 6, "grace", person=2, provenance="accepted")
    # A wrongly assigned group: Grace's faces in Eileen's profile ("Gruppen, die nicht zu Eileen passen").
    group(
        "grace-in-eileen",
        3,
        "grace",
        person=1,
        center=blend(identity["grace"], rng.standard_normal(DIM), 0.72),
        tau=0.05,
        provenance="automatic",
    )
    # Unnamed groups that look like Eileen: five larger groups and many single faces ("Pro Person").
    for index, size in enumerate((9, 8, 7, 6, 5)):
        group(f"eileen-open-{index}", size, "eileen")
    for index in range(38):
        group(f"eileen-single-{index}", 1, "eileen", tau=0.2)
    group("grace-open-1", 5, "grace")
    group("grace-open-2", 3, "grace")
    group("grace-single-1", 1, "grace")
    # A two-face group with little comparison material (weak pair).
    weak = blend(identity["eileen"], rng.standard_normal(DIM), 0.80)
    group("weak-pair", 2, "eileen", center=weak, tau=0.0, sigma=0.0)
    # Archive: unknown persons and false detections.
    group("unknown-1", 2, "grace", status="unknown_person", style="faded")
    group("unknown-2", 3, "eileen", status="unknown_person", style="faded")
    group("not-face", 3, "none", status="not_face")

    photos_root = root / "Fotos"
    portraits = photos_root / "Porträts"
    portraits.mkdir(parents=True)
    schema.init_db()
    conn = schema.get_conn()
    cur = conn.cursor()
    cur.executemany(
        "INSERT INTO person(id, name) VALUES (?, ?)", [(1, "Eileen Marie Collins"), (2, "Grace Brewster Hopper")]
    )
    sync_person_name_parts(cur)

    image_id = 0
    face_id = 0
    cluster_id = 0
    manifest = {"clusters": {}, "photos": {}, "group_photos": {}}

    def add_image(path: Path, *, latitude=None, longitude=None, captured=None, captured_utc=None, source="unavailable"):
        nonlocal image_id
        image_id += 1
        info = path.stat()
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        with Image.open(path) as opened:
            width, height = opened.size
            visual = visual_photo_hash(opened, get_image_geometry(opened)) or None
        cur.execute(
            """INSERT INTO image(id, path, directory, filename, content_hash, visual_hash, processed_at, raw_width,
               raw_height, exif_orientation, latitude, longitude, captured_at, captured_at_utc, capture_time_source,
               metadata_scanned_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?)""",
            (
                image_id,
                str(path),
                str(path.parent),
                path.name,
                digest,
                visual,
                NOW_TEXT,
                width,
                height,
                latitude,
                longitude,
                captured,
                captured_utc,
                source,
                NOW_TEXT if captured else "missing",
            ),
        )
        keys = location_search_keys(str(path), path.name)
        cur.execute(
            """INSERT INTO image_location(image_id, path, directory, filename, created_at, file_size, modified_at_ns,
               file_device, file_inode, file_changed_at_ns, content_hash, search_filename_key, search_path_key)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                image_id,
                str(path),
                str(path.parent),
                path.name,
                get_file_created_at(str(path), info),
                info.st_size,
                info.st_mtime_ns,
                info.st_dev,
                info.st_ino,
                info.st_ctime_ns,
                digest,
                *keys,
            ),
        )
        manifest["photos"][path.name] = image_id
        return image_id

    # Portrait photos: one face each, one capture per day.
    photo_number = 0
    capture_day = datetime(2019, 3, 2, 10, 0)
    pending = []
    for g in groups:
        cluster_id += 1
        g["cluster_id"] = cluster_id
        manifest["clusters"][g["key"]] = cluster_id
        cur.execute("INSERT INTO cluster(id, label, person_id) VALUES (?, NULL, ?)", (cluster_id, g["person"]))
        if g["ident"] == "none":
            center = None
        else:
            base = g["center"] if g["center"] is not None else identity[g["ident"]]
            center = unit(base + g["tau"] * unit(rng.standard_normal(DIM))) if g["tau"] else base
        for member in range(g["size"]):
            pending.append((g, center, member))
    # Interleave the groups over time so capture dates look like a real library.
    rng.shuffle(pending)
    for g, center, member in pending:
        photo_number += 1
        capture_day += timedelta(days=int(rng.integers(9, 26)), minutes=int(rng.integers(0, 300)))
        path = portraits / f"Porträt-{photo_number:03d}.jpg"
        if g["ident"] == "none":
            # A false detection: a box on the shuttle, the flag or the helmet.
            image, _ = variant(eileen_photo, EILEEN_BOX, rng)
            box = [(420, 40, 90, 110), (20, 300, 110, 110), (470, 470, 120, 110)][member % 3]
        else:
            original, face_box = (eileen_photo, EILEEN_BOX) if g["ident"] == "eileen" else (grace_photo, GRACE_BOX)
            image, box = variant(original, face_box, rng, style=g["style"])
        image.save(path, "JPEG", quality=88)
        stamp = int(capture_day.replace(tzinfo=timezone.utc).timestamp() * 1e9)
        os.utime(path, ns=(stamp, stamp))
        image_row = add_image(path, captured=capture_day.isoformat(timespec="seconds"), source="local")
        manifest["group_photos"].setdefault(g["key"], []).append(path.name)
        face_id += 1
        if center is None:
            vector = unit(rng.standard_normal(DIM))
        else:
            vector = unit(center + g["sigma"] * unit(rng.standard_normal(DIM))) if g["sigma"] else center
            if g["key"] == "weak-pair" and member == 1:
                vector = blend(center, rng.standard_normal(DIM), 0.58)
        cur.execute(
            """INSERT INTO face(id, image_id, bbox_x, bbox_y, bbox_w, bbox_h, cluster_id, review_status, embedding,
               comparison_quality, is_manual, embedding_space) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, 0, ?)""",
            (
                face_id,
                image_row,
                *box,
                g["cluster_id"],
                g["status"],
                vector.astype("<f4").tobytes(),
                CANONICAL_EMBEDDING_SPACE,
            ),
        )
        if g["person"]:
            # Faces the user assigned by hand also serve as confirmed references for the review hints.
            trusted = g["person"] if g["provenance"] == "manual" else None
            cur.execute(
                "INSERT INTO face_assignment_metadata(face_id, provenance, trusted_person_id) VALUES (?, ?, ?)",
                (face_id, g["provenance"], trusted),
            )

    # The unmodified portraits without a detected face (for manual face marking).
    for name, original in (("Eileen-Collins-NASA.jpg", eileen_photo), ("Grace-Hopper-Navy.jpg", grace_photo)):
        path = portraits / name
        original.save(path, "JPEG", quality=92)
        stamp = int(datetime(2024, 1, 1, 12, 0, tzinfo=timezone.utc).timestamp() * 1e9)
        os.utime(path, ns=(stamp, stamp))
        add_image(path, captured="2024-01-01T12:00:00", source="local")

    # National park photos with GPS and capture times, plus the travel album.
    album_images = []
    for asset, park, name, latitude, longitude, local in NPS:
        directory = photos_root / "Nationalparks" / park
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{name}.jpg"
        with Image.open(originals["nps"][asset]) as thumb:
            thumb.convert("RGB").save(path, "JPEG", quality=90)
        captured = datetime.fromisoformat(local)
        moment = captured.replace(tzinfo=timezone(timedelta(hours=PARK_ZONES[park])))
        stamp = int(moment.timestamp() * 1e9)
        os.utime(path, ns=(stamp, stamp))
        album_images.append(
            add_image(
                path,
                latitude=latitude,
                longitude=longitude,
                captured=captured.isoformat(timespec="seconds"),
                captured_utc=moment.astimezone(timezone.utc).isoformat(),
                source="gps_utc",
            )
        )
    album_id = hashlib.sha256(b"Nationalparks im Westen").hexdigest()[:32]
    cur.execute(
        "INSERT INTO album(id, name, cover_image_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
        (album_id, "Nationalparks im Westen", album_images[-2], NOW.isoformat(), NOW.isoformat()),
    )
    cur.executemany(
        "INSERT INTO album_photo(album_id, image_id, position) VALUES (?, ?, ?)",
        [(album_id, image, position) for position, image in enumerate(album_images)],
    )
    cur.executemany(
        "INSERT INTO image_favorite(image_id, favorited_at) VALUES (?, ?)",
        [(album_images[i], NOW_TEXT) for i in (2, 4, 6, 10, 15, 21, 27, 28)],
    )
    manifest["album_id"] = album_id
    # A small portrait album (named groups only) for the album dialogs and the cleanup preview.
    portrait_album = hashlib.sha256("Porträts und Gruppen".encode()).hexdigest()[:32]
    members = [
        manifest["photos"][name] for key in ("eileen-a1", "grace-1") for name in manifest["group_photos"][key][:4]
    ]
    cur.execute(
        "INSERT INTO album(id, name, cover_image_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
        (portrait_album, "Porträts und Gruppen", members[0], NOW.isoformat(), NOW.isoformat()),
    )
    cur.executemany(
        "INSERT INTO album_photo(album_id, image_id, position) VALUES (?, ?, ?)",
        [(portrait_album, image, position) for position, image in enumerate(members)],
    )
    manifest["portrait_album_id"] = portrait_album
    manifest["photos_root"] = str(photos_root)
    # A new photo in a managed folder that is not in the library yet (folder check: „1 neues Foto“).
    with Image.open(originals["nps"][NPS[-2][0]]) as thumb:
        thumb.convert("RGB").crop((240, 0, 1200, 675)).save(
            photos_root / "Nationalparks" / "Arches" / "Turret-Arch-Ausschnitt.jpg", "JPEG", quality=90
        )

    # A cut-out of a library photo to search with („Mit Bild suchen“), kept outside the library.
    example = root.parent / "Beispiel"
    example.mkdir(exist_ok=True)
    with Image.open(photos_root / "Nationalparks" / "Joshua Tree" / "Cholla-Garden-Milchstrasse.jpg") as photo:
        width, height = photo.size
        photo.crop((round(width * 0.12), round(height * 0.1), round(width * 0.88), round(height * 0.9))).save(
            example / "Milchstraße-Ausschnitt.jpg", "JPEG", quality=90
        )
    manifest["example_file"] = str(example / "Milchstraße-Ausschnitt.jpg")

    cur.executemany(
        "INSERT OR REPLACE INTO app_settings(key, value) VALUES (?, ?)",
        [
            ("last_seen_changelog_version", (ROOT / "VERSION").read_text().strip()),
            ("automatic_update_checks", "0"),
            ("ui_theme", "system" if os.environ.get("README_SCREENSHOT_LIGHT_OUT") else "dark"),
            ("clustering_recipe", f"{CLUSTERING_RECIPE_VERSION}:current"),
        ],
    )
    conn.commit()
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()
    update_ui_preferences(
        {
            "map_online_details": False,
            "help_introduction_seen": True,
            "help_introduction_v2": "completed",
            "model_setup_v2_dismissed": True,
        }
    )
    manifest.update(faces=face_id, images=image_id, persons={"eileen": 1, "grace": 2})
    (root / "readme-screenshots.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"Seeded {image_id} photos, {face_id} faces, {cluster_id} groups in {root}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
