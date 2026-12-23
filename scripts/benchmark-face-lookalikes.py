#!/usr/bin/env python3
"""Measure merging and batch person suggestions for lookalike unknowns (relatives).

Public mode (default) downloads the pinned LFW parquet from Hugging Face into
``--cache``, verifies its SHA-256, embeds the faces of the relatives listed in
``scripts/lookalike-families.json`` plus background identities with the app's
own ``FaceModel`` and runs the real person-suggestion and clustering code:

    python scripts/benchmark-face-lookalikes.py --cache /tmp/fm-lookalikes

Private mode measures two (or more) persons of your own library, for example
siblings or children, and prints aggregate counts only:

    python scripts/benchmark-face-lookalikes.py --cache /tmp/fm-lookalikes \
        --private-library /path/to/data-dir --pairs "Anna:Bernd,Clara:Dora"

PRIVACY RULE (do not weaken it): the private report contains counts and
distances only. Never names, ids, file names, paths or images. The names given
with ``--pairs`` are used only to look the persons up; the library is opened
read-only and no application code is pointed at it. No photos, embeddings or
names of the library are written anywhere except the aggregate report.
Public data is downloaded into ``--cache`` at run time and never committed.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
from urllib.parse import quote

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
FAMILIES_FILE = Path(__file__).resolve().with_name("lookalike-families.json")
HF_REPO = "logasja/lfw"
HF_FILE = "data/train-00000-of-00001.parquet"
HF_REVISION = "0ee47979927a48dadf11083cb53b51439fa92dc9"
HF_SHA256 = "40a011f060ab5f67b9363c5bcf228a7bcde1d871e313717d7967fe592684f91b"
SELECTION_SEED = 20261213
FAMILY_CAP = 60  # faces per relative (George_W_Bush alone has 530)
BACKGROUND_MIN = 10  # identities with at least this many images are background persons
BACKGROUND_CAP = 20
SINGLETONS = 800  # identities with a single image: unrelated unknown faces
DETECTOR_PIXELS = 320  # LFW crops are 250 px; as in the other benchmarks
PRIVATE_PAIR_CAP = 200
PRIVATE_BACKGROUND_PERSONS = 150
MAX_PAIRS = 20


# --------------------------------------------------------------------------- pure helpers


def parse_pairs(text: str) -> list[tuple[str, str]]:
    """Parse ``"A:B,C:D"`` into name pairs. Names may contain spaces, not ':' or ','."""
    pairs = []
    for part in text.split(","):
        names = [name.strip() for name in part.split(":")]
        if len(names) != 2 or not all(names) or names[0].casefold() == names[1].casefold():
            raise ValueError("Each pair must look like 'First:Second' with two different names")
        pairs.append((names[0], names[1]))
    if not pairs or len(pairs) > MAX_PAIRS:
        raise ValueError(f"Give between 1 and {MAX_PAIRS} pairs")
    return pairs


def aggregate(parts):
    """Sum counters key by key (per seed or per pair)."""
    total = Counter()
    for part in parts:
        total.update(part)
    return dict(total)


def shares(counts: dict) -> dict:
    """Percentage of each outcome within one scenario; the numbers stay in ``counts``."""
    total = sum(counts.values())
    return {key: round(100.0 * value / total, 2) for key, value in sorted(counts.items())} if total else {}


def sha256_file(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_families() -> dict[str, list[str]]:
    return json.loads(FAMILIES_FILE.read_text(encoding="utf-8"))["families"]


@dataclass
class Corpus:
    """Normalised vectors with integer person labels; ``families`` maps a key to person names."""

    vectors: np.ndarray
    labels: np.ndarray
    names: list[str]
    families: dict[str, list[str]]

    def __post_init__(self):
        norms = np.linalg.norm(self.vectors, axis=1, keepdims=True)
        self.vectors = (self.vectors / norms).astype(np.float32)
        self.labels = np.asarray(self.labels, dtype=np.int64)
        self.count = Counter(self.labels.tolist())
        index = {name: position for position, name in enumerate(self.names)}
        self.family_of = {}
        self.members = {}
        for key, names in self.families.items():
            labels = [index[name] for name in names if name in index and self.count[index[name]] > 0]
            if len(labels) >= 2:
                self.members[key] = labels
                self.family_of.update({label: key for label in labels})
        self.background = sorted(
            label for label, n in self.count.items() if label not in self.family_of and n >= BACKGROUND_MIN
        )
        self.singletons = sorted(
            label for label, n in self.count.items() if label not in self.family_of and n < BACKGROUND_MIN
        )
        self.rows_of = defaultdict(list)
        for row, label in enumerate(self.labels.tolist()):
            self.rows_of[label].append(row)


# --------------------------------------------------------------------------- production code binding


def production():
    """Import the app's real scoring and clustering code (kept lazy: the helpers above need no backend)."""
    sys.path.insert(0, str(ROOT))
    from backend.models.clustering import cluster_inbox_faces
    from backend.services import person_face_scoring as scoring
    from backend.services.cluster_merge import group_merge_threshold
    from backend.services.storage import _derive_clustering_profile

    return scoring, cluster_inbox_faces, group_merge_threshold, _derive_clustering_profile


def _centroid(corpus, rows):
    c = corpus.vectors[rows].sum(axis=0)
    return c / np.linalg.norm(c)


def distances(corpus):
    cents = {label: _centroid(corpus, rows) for label, rows in corpus.rows_of.items() if len(rows) >= 3}
    within = [
        float(np.mean(1 - corpus.vectors[rows] @ cents[label]))
        for label, rows in corpus.rows_of.items()
        if label in cents
    ]
    relatives = []
    for key, members in corpus.members.items():
        for i, a in enumerate(members):
            for b in members[i + 1 :]:
                if a in cents and b in cents:
                    relatives.append([key, corpus.names[a], corpus.names[b], round(1 - float(cents[a] @ cents[b]), 3)])
    background = [label for label in corpus.background if label in cents]
    unrelated = [1 - float(cents[a] @ cents[b]) for i, a in enumerate(background) for b in background[i + 1 :]]

    def q(values, p):
        return round(float(np.quantile(values, p)), 3) if len(values) else None

    return {
        "within_person_mean_distance_to_centre": {"median": q(within, 0.5), "p90": q(within, 0.9)},
        "relative_centre_distances": relatives,
        "unrelated_centre_distances": {
            "min": q(unrelated, 0),
            "p1": q(unrelated, 0.01),
            "p5": q(unrelated, 0.05),
            "median": q(unrelated, 0.5),
        },
    }


def vote(corpus, scoring, named_rows, named_labels, query_rows):
    """Proposals of the production vote: query row -> person label (only qualifying ones)."""
    order = np.argsort(named_labels, kind="stable")
    named_rows, named_labels = np.asarray(named_rows)[order], np.asarray(named_labels)[order]
    refs = scoring._References.build(
        corpus.vectors[named_rows], named_labels, np.asarray(named_rows), np.full(len(named_rows), -1)
    )
    out = {}
    for start in range(0, len(query_rows), 1024):
        chunk = np.asarray(query_rows[start : start + 1024])
        result = scoring._vote(corpus.vectors[chunk], refs, min_similarity=1.0 - scoring.MAX_DISTANCE)
        best, votes, distance, _, second = scoring._winners(result)
        ok = scoring._qualifies(votes, distance, second - distance)
        for local in np.flatnonzero(ok):
            out[int(chunk[result.rows[local]])] = int(refs.persons[best[local]])
    return out


def batch_scenarios(corpus, scoring, seed):
    rng = np.random.default_rng(seed)
    split = {}
    for label, rows in corpus.rows_of.items():
        rows = list(rows)
        rng.shuffle(rows)
        split[label] = (rows[: len(rows) // 2], rows[len(rows) // 2 :])
    persons = [
        label for ms in corpus.members.values() for label in ms if len(corpus.rows_of[label]) >= 2
    ] + corpus.background
    results = {"both_named": Counter(), "one_unknown": Counter(), "unrelated_unknown": Counter()}
    named_rows = [r for label in persons for r in split[label][0]]
    named_labels = [label for label in persons for _ in split[label][0]]
    queries = [r for label in persons for r in split[label][1]] + [
        r for label in corpus.singletons for r in corpus.rows_of[label]
    ]
    proposals = vote(corpus, scoring, named_rows, named_labels, queries)
    for row in queries:
        truth, got = int(corpus.labels[row]), proposals.get(row)
        if truth in corpus.family_of:
            kind = (
                "none"
                if got is None
                else "correct"
                if got == truth
                else "relative"
                if corpus.family_of.get(got) == corpus.family_of[truth]
                else "other"
            )
            results["both_named"][kind] += 1
        elif truth in corpus.singletons:
            results["unrelated_unknown"]["proposed" if got is not None else "none"] += 1
    for key, members in corpus.members.items():
        for unknown in members:
            if len(corpus.rows_of[unknown]) < 3:
                continue
            keep = [p for p in persons if p != unknown]
            named_rows_k = [r for label in keep for r in split[label][0]]
            named_labels_k = [label for label in keep for _ in split[label][0]]
            got = vote(corpus, scoring, named_rows_k, named_labels_k, corpus.rows_of[unknown])
            for row in corpus.rows_of[unknown]:
                g = got.get(row)
                results["one_unknown"][
                    "none" if g is None else "relative" if corpus.family_of.get(g) == key else "other"
                ] += 1
    return results


def grouping(corpus):
    """Cluster all faces without any names (the unnamed pool) with the app's derived profile."""
    scoring, cluster_inbox_faces, group_merge_threshold, derive_profile = production()
    profile = derive_profile(0.5)
    rows = np.asarray(
        [r for ms in corpus.members.values() for label in ms for r in corpus.rows_of[label]]
        + [r for label in corpus.background for r in corpus.rows_of[label]]
        + [r for label in corpus.singletons for r in corpus.rows_of[label]]
    )
    out = cluster_inbox_faces(
        corpus.vectors[rows],
        profile["neighbor_threshold"],
        photo_ids=rows.tolist(),
        stable_ids=rows.tolist(),
        cohesion_threshold=profile["cohesion_threshold"],
        outlier_threshold=profile["outlier_threshold"],
        merge_threshold=group_merge_threshold(profile, None),
    )
    clusters = defaultdict(list)
    for row, cluster in zip(rows.tolist(), out.tolist()):
        clusters[cluster].append(int(corpus.labels[row]))
    mixed_relatives = mixed_relative_faces = impure = faces_in_impure = 0
    precision, recall = [], []
    size_of = Counter(corpus.labels[rows].tolist())
    for members in clusters.values():
        c = Counter(members)
        if len(c) > 1:
            impure += 1
            faces_in_impure += len(members)
        in_family = [label for label in c if label in corpus.family_of]
        if len(in_family) > 1 and len({corpus.family_of[label] for label in in_family}) == 1:
            mixed_relatives += 1
            mixed_relative_faces += len(members)
        for label, n in c.items():
            precision.extend([n / len(members)] * n)
            recall.extend([n / size_of[label]] * n)
    return {
        "faces": len(rows),
        "clusters": len(clusters),
        "impure_clusters": impure,
        "faces_in_impure": faces_in_impure,
        "clusters_mixing_relatives": mixed_relatives,
        "faces_in_relative_mixes": mixed_relative_faces,
        "family_faces": int(sum(1 for r in rows.tolist() if corpus.labels[r] in corpus.family_of)),
        "bcubed_precision": round(float(np.mean(precision)), 4),
        "bcubed_recall": round(float(np.mean(recall)), 4),
    }


def _named(corpus, scoring, rows, other_labels):
    """Scoring input: person 1 owns ``rows`` (one cluster), every other label is its own named person."""
    all_rows, all_persons, all_clusters = list(rows), [1] * len(rows), [10] * len(rows)
    for index, label in enumerate(other_labels):
        r = corpus.rows_of[label]
        all_rows += r
        all_persons += [100 + index] * len(r)
        all_clusters += [1000 + index] * len(r)
    order = np.argsort(all_persons, kind="stable")
    all_rows = np.asarray(all_rows)[order]
    n = len(all_rows)
    return scoring._Named(
        face_ids=all_rows.astype(np.int64),
        image_ids=all_rows.astype(np.int64),
        cluster_ids=list(np.asarray(all_clusters)[order]),
        person_ids=np.asarray(all_persons)[order],
        vectors=corpus.vectors[all_rows],
        groups=all_rows.astype(np.int64),
        folders=np.full(n, -1),
        is_reference=np.ones(n, dtype=bool),
        rejections=set(),
        photo_boxes={},
        trusted=np.zeros(n, dtype=bool),
    )


def mixed_groups(corpus, scoring, seed, *, split=True):
    """One person's faces plus k injected faces of a relative (or stranger) in the same named group.

    ``split=False`` measures the foreign-group check without splitting mixed groups
    (``person_mixed_groups``), as before #294-6.
    """
    rng = np.random.default_rng(seed)
    out = Counter()
    pool = corpus.background[20:] if len(corpus.background) > 25 else corpus.background
    strangers = [label for label in pool if len(corpus.rows_of[label]) >= 5]
    others = corpus.background[:20]
    for members in corpus.members.values():
        for a in members:
            stranger = strangers[int(rng.integers(len(strangers)))] if strangers else None
            for b in [*members, stranger]:
                if b is None or a == b or len(corpus.rows_of[a]) < 8 or len(corpus.rows_of[b]) < 3:
                    continue
                tag = "stranger_" if b == stranger else "relative_"
                for k in (3, 5):
                    if len(corpus.rows_of[b]) < k:
                        continue
                    injected = [int(r) for r in rng.choice(corpus.rows_of[b], k, replace=False)]
                    named = _named(corpus, scoring, list(corpus.rows_of[a]) + injected, others)
                    groups = scoring._detect_foreign_groups(named, lambda: True, split_units=split)
                    refs, cols = scoring._references(named)
                    outliers = scoring._rank_outliers(named, refs, cols, lambda: True)[1]
                    top = {o.face_id for o in outliers[:k]}
                    flagged = {fid for g in groups.get(1, []) for fid, _ in g.faces}
                    out[f"{tag}k{k}_topk_hits"] += len(top & set(injected))
                    out[f"{tag}k{k}_flagged_injected"] += len(flagged & set(injected))
                    out[f"{tag}k{k}_flagged_own"] += len(flagged - set(injected))
                    out[f"{tag}k{k}_injected"] += k
                    out[f"{tag}k{k}_cases"] += 1
    return out


def false_splits(corpus, min_faces=6):
    """Groups of one person only: how many would the mixed-group split cut in two (all identities, >= min_faces)."""
    from backend.services.person_mixed_groups import split_unit

    units = faces = split = 0
    for label, rows in sorted(corpus.rows_of.items()):
        if len(rows) < min_faces:
            continue
        units += 1
        faces += len(rows)
        split += split_unit(corpus.vectors[rows], np.asarray(rows)) is not None
    return {"single_person_groups": units, "faces": faces, "false_splits": split}


def evaluate(corpus, seeds=5, *, with_grouping=True):
    """Run all scenarios. Counts are summed over ``seeds`` deterministic shuffles (seed 0 .. seeds-1)."""
    scoring = production()[0]
    report = {
        "faces": int(len(corpus.vectors)),
        "identities": len(corpus.count),
        "families": {key: [corpus.names[m] for m in ms] for key, ms in corpus.members.items()},
        "family_faces": {corpus.names[m]: len(corpus.rows_of[m]) for ms in corpus.members.values() for m in ms},
        "distances": distances(corpus),
        "seeds": seeds,
    }
    runs = [batch_scenarios(corpus, scoring, seed) for seed in range(seeds)]
    batch = {key: aggregate(run[key] for run in runs) for key in ("both_named", "one_unknown", "unrelated_unknown")}
    report["batch_suggestions"] = batch
    report["batch_suggestions_percent"] = {key: shares(value) for key, value in batch.items()}
    if with_grouping:
        report["grouping_unnamed"] = grouping(corpus)
    report["mixed_group_baseline"] = aggregate(
        mixed_groups(corpus, scoring, seed, split=False) for seed in range(seeds)
    )
    report["mixed_group_with_split"] = aggregate(mixed_groups(corpus, scoring, seed) for seed in range(seeds))
    report["mixed_group_false_splits"] = false_splits(corpus)
    return report


# --------------------------------------------------------------------------- private mode


def private_corpus(first, second, other_groups, *, seed=0) -> Corpus:
    """Corpus of two persons (+ background persons) with anonymous names.

    ``first``/``second``: arrays of vectors; ``other_groups``: list of arrays of other persons' vectors.
    The corpus never sees real names, so nothing identifying can reach the report.
    """
    rng = np.random.default_rng(seed)
    parts, labels = [], []
    names = ["first", "second"]
    for label, vectors in enumerate([first, second, *other_groups]):
        vectors = np.asarray(vectors, dtype=np.float32)
        cap = PRIVATE_PAIR_CAP if label < 2 else BACKGROUND_CAP
        if len(vectors) > cap:
            vectors = vectors[np.sort(rng.choice(len(vectors), cap, replace=False))]
        parts.append(vectors)
        labels += [label] * len(vectors)
        if label >= 2:
            names.append(f"other{label - 1}")
    return Corpus(np.vstack(parts), np.asarray(labels), names, {"pair": ["first", "second"]})


def private_report(pairs_data, seeds=5):
    """Aggregate counts for several pairs. ``pairs_data``: iterable of (first, second, others) vector arrays."""
    pairs = []
    for index, (first, second, others) in enumerate(pairs_data, 1):
        corpus = private_corpus(first, second, others, seed=index)
        if "pair" not in corpus.members:
            pairs.append({"pair": index, "error": "a person has no usable faces"})
            continue
        one = evaluate(corpus, seeds)
        for key in ("families", "identities", "seeds"):
            one.pop(key)
        one.pop("faces")
        one["distances"].pop("relative_centre_distances")
        one["pair"] = index
        one["faces_first"], one["faces_second"] = len(corpus.rows_of[0]), len(corpus.rows_of[1])
        one["background_persons"] = len(corpus.background)
        one["pair_centre_distance"] = pair_distance(corpus)
        one.pop("family_faces")
        pairs.append(one)
    good = [p for p in pairs if "error" not in p]
    return {
        "mode": "private-library",
        "privacy": "aggregate counts only; no names, ids, paths or images",
        "pairs": pairs,
        "seeds": seeds,
        "totals": {key: aggregate(p["batch_suggestions"][key] for p in good) for key in ("both_named", "one_unknown")}
        if good
        else {},
    }


def pair_distance(corpus):
    a, b = (_centroid(corpus, corpus.rows_of[label]) for label in (0, 1))
    return round(1 - float(a @ b), 3)


def read_private_pairs(data_dir: Path, pairs, seed=0):
    """Read vectors of the named persons from the library read-only; yields (first, second, others)."""
    database = data_dir / "database.sqlite"
    if not database.is_file():
        raise SystemExit("No database.sqlite in the given data directory")
    conn = sqlite3.connect(f"file:{quote(str(database))}?mode=ro", uri=True)
    try:
        rows = conn.execute("""
            SELECT c.person_id, p.name, COALESCE(f.embedding_space, ''), f.embedding
            FROM face f JOIN cluster c ON c.id = f.cluster_id JOIN person p ON p.id = c.person_id
            WHERE f.review_status = 'active' AND c.person_id IS NOT NULL AND length(f.embedding) = 2048
        """).fetchall()
    finally:
        conn.close()
    by_person = defaultdict(lambda: defaultdict(list))
    name_of = {}
    for person_id, name, space, blob in rows:
        by_person[person_id][space].append(np.frombuffer(blob, dtype=np.float32))
        name_of[person_id] = name
    ids_by_name = {name.casefold(): person_id for person_id, name in name_of.items()}
    rng = np.random.default_rng(seed)
    for first_name, second_name in pairs:
        ids = [ids_by_name.get(first_name.casefold()), ids_by_name.get(second_name.casefold())]
        if None in ids:
            yield np.zeros((0, 512), np.float32), np.zeros((0, 512), np.float32), []
            continue
        # Only vectors of one embedding space are comparable: use the space both persons share most.
        spaces = Counter()
        for person_id in ids:
            for space, vectors in by_person[person_id].items():
                spaces[space] += len(vectors)
        space = max(spaces, key=lambda s: min(len(by_person[i].get(s, ())) for i in ids) * 10**6 + spaces[s])
        first, second = (
            np.vstack(by_person[i][space]) if by_person[i].get(space) else np.zeros((0, 512), np.float32) for i in ids
        )
        others = [
            np.vstack(spaces_of[space])
            for person_id, spaces_of in by_person.items()
            if person_id not in ids and len(spaces_of.get(space, ())) >= BACKGROUND_MIN
        ]
        picked = rng.permutation(len(others))[:PRIVATE_BACKGROUND_PERSONS]
        yield first, second, [others[i] for i in sorted(picked)]


# --------------------------------------------------------------------------- public mode


def download_lfw(cache: Path) -> Path:
    from huggingface_hub import hf_hub_download

    path = Path(
        hf_hub_download(HF_REPO, HF_FILE, repo_type="dataset", revision=HF_REVISION, local_dir=str(cache / "lfw"))
    )
    digest = sha256_file(path)
    if digest != HF_SHA256:
        raise SystemExit(f"Downloaded LFW parquet has SHA-256 {digest}, expected {HF_SHA256}")
    return path


def select_rows(labels, names, families):
    """Seeded, deterministic selection: relatives (capped), background identities (capped), singletons."""
    rng = np.random.default_rng(SELECTION_SEED)
    family_names = {name for members in families.values() for name in members}
    counts = np.bincount(labels, minlength=len(names))
    selected = []
    for index, name in enumerate(names):
        rows = np.flatnonzero(labels == index)
        if name in family_names or counts[index] >= BACKGROUND_MIN:
            cap = FAMILY_CAP if name in family_names else BACKGROUND_CAP
            rows = rows if len(rows) <= cap else np.sort(rng.choice(rows, cap, replace=False))
            selected.extend(rows.tolist())
    single = np.flatnonzero(counts[labels] == 1)
    selected.extend(np.sort(rng.choice(single, min(SINGLETONS, len(single)), replace=False)).tolist())
    return sorted(set(selected))


def embed_lfw(parquet: Path, families, output: Path):
    """Embed the selected images with the app's FaceModel; keep the face closest to the image centre."""
    import io
    import pyarrow.parquet as pq
    from PIL import Image

    sys.path.insert(0, str(ROOT))
    import backend.models.face_model as face_model

    # LFW crops are 250 px; a 320 px detector input finds the same faces much faster. Recognition still
    # aligns every face from its landmarks, exactly as in the app.
    face_model.DETECTION_SIZE = (DETECTOR_PIXELS, DETECTOR_PIXELS)
    model = face_model.FaceModel()
    meta = json.loads(pq.read_schema(parquet).metadata[b"huggingface"])
    names = meta["info"]["features"]["label"]["names"]
    labels = np.asarray(pq.read_table(parquet, columns=["label"]).column("label").to_pylist())
    selected = select_rows(labels, names, families)
    images = pq.read_table(parquet, columns=["image"]).column("image")
    vectors, keep = [], []
    started = time.time()
    for count, row in enumerate(selected):
        pixels = np.asarray(Image.open(io.BytesIO(images[row].as_py()["bytes"])).convert("RGB"))
        faces = model.detect_and_embed(pixels)
        if not faces:
            continue
        height, width = pixels.shape[:2]

        def offset(face):
            x, y, w, h = face["bbox"]
            return (x + w / 2 - width / 2) ** 2 + (y + h / 2 - height / 2) ** 2

        vectors.append(np.asarray(min(faces, key=offset)["embedding"], dtype=np.float32))
        keep.append(row)
        if count % 250 == 0:
            print(f"embedded {count}/{len(selected)} ({round(time.time() - started)} s)", file=sys.stderr, flush=True)
    np.savez_compressed(
        output,
        vectors=np.vstack(vectors),
        rows=np.asarray(keep),
        labels=labels[keep],
        names=np.asarray(names),
        embedding_space=model.embedding_space,
        seconds=round(time.time() - started),
        requested=len(selected),
    )
    return model.embedding_space


def prepare_environment(cache: Path):
    """Keep model weights and the app's data directory inside the cache; must run before backend imports."""
    cache.mkdir(parents=True, exist_ok=True)
    os.environ["HOME"] = str(cache / "home")
    os.environ["FACE_MANAGER_DATA_DIR"] = str(cache / "app-data")
    os.environ.setdefault("FACE_MANAGER_CPU_ONLY", "1")
    for sub in ("home", "app-data"):
        (cache / sub).mkdir(exist_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--cache", type=Path, help="Directory for downloads, model weights and embeddings (default: temporary)"
    )
    parser.add_argument("--seeds", type=int, default=5)
    parser.add_argument("--output", type=Path, help="JSON report path (default: CACHE/report.json)")
    parser.add_argument("--pylib", type=Path, help="Directory with pyarrow (pip install --target DIR pyarrow)")
    parser.add_argument(
        "--private-library",
        type=Path,
        metavar="DATA_DIR",
        help="Measure persons of your own library (read-only, aggregate counts only)",
    )
    parser.add_argument("--pairs", help='Person pairs for --private-library, e.g. "Anna:Bernd,Clara:Dora"')
    args = parser.parse_args(argv)
    if args.seeds < 1:
        parser.error("--seeds must be positive")
    if bool(args.private_library) != bool(args.pairs):
        parser.error("--private-library and --pairs belong together")
    cache = args.cache or Path(tempfile.mkdtemp(prefix="fm-lookalikes-"))
    prepare_environment(cache)
    output = args.output or cache / "report.json"
    if args.pylib:
        sys.path.insert(0, str(args.pylib))
    if args.private_library:
        try:
            pairs = parse_pairs(args.pairs)
        except ValueError as error:
            parser.error(str(error))
        report = private_report(read_private_pairs(args.private_library, pairs), args.seeds)
    else:
        families = load_families()
        parquet = download_lfw(cache)
        npz = cache / "lfw-lookalike-embeddings.npz"
        if not npz.exists():
            embed_lfw(parquet, families, npz)
        data = np.load(npz, allow_pickle=False)
        corpus = Corpus(data["vectors"], data["labels"], [str(n) for n in data["names"]], families)
        report = evaluate(corpus, args.seeds)
        report["dataset"] = {
            "source": f"{HF_REPO}@{HF_REVISION}",
            "sha256": HF_SHA256,
            "embedding_space": str(data["embedding_space"]),
            "embedding_seconds": int(data["seconds"]),
            "images_requested": int(data["requested"]),
        }
    text = json.dumps(report, indent=1)
    output.write_text(text + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
