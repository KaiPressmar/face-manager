#!/usr/bin/env python3
"""Quality gate for the production face grouping on a synthetic corpus.

The corpus is generated from fixed seeds, so it carries no personal data and
no third-party license. Vectors are 512-d and L2-normalized. Intra-identity
cosine distances have a median near 0.33 (95th percentile 0.40; noisy and
drifting identities reach 0.6) and unrelated identities sit near 1.0, so the
clouds straddle the 0.5 default neighbor threshold of the application. Hard
cases: look-alike identities, noisy faces, identity drift, singletons and one
very large identity. The score only guards against regressions of the
algorithm; it is not a measure of quality on real faces.
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys
from time import perf_counter

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
BASELINE = Path(__file__).with_name("clustering-quality-baseline.json")
DIMENSION = 512
SEEDS = (11, 23, 47)
# Absolute tolerances; results are deterministic, so these absorb only
# numeric differences between library versions and platforms.
F1_TOLERANCE = 0.01
FALSE_ASSIGNMENT_TOLERANCE = 0.005


def unit(vectors):
    return vectors / np.linalg.norm(vectors, axis=-1, keepdims=True)


def noise(random, count, scale):
    """Random directions whose norm is `scale` (so intra distance ~ s^2/(1+s^2))."""
    return unit(random.standard_normal((count, DIMENSION))) * np.asarray(scale)[:, None]


def generate(seed):
    """Return embeddings, identity labels and photo ids for one corpus."""
    random = np.random.default_rng(seed)
    vectors, people, kinds = [], [], []
    next_person = 0

    def add(centers, scales, kind, person):
        faces = unit(centers + noise(random, len(scales), scales)).astype(np.float32)
        vectors.extend(faces)
        people.extend([person] * len(faces))
        kinds.extend([kind] * len(faces))

    def center():
        return unit(random.standard_normal(DIMENSION))

    def sigmas(count, low=0.55, high=0.85):
        return random.uniform(low, high, count)

    # Ordinary identities: 3-14 faces each, intra distance about 0.25-0.40.
    for _ in range(70):
        count = int(random.integers(3, 15))
        add(np.tile(center(), (count, 1)), sigmas(count), "regular", next_person)
        next_person += 1
    # Look-alike pairs: centroids about 0.2-0.35 apart, so clouds overlap.
    for _ in range(8):
        first = center()
        gap = random.uniform(0.2, 0.35)
        mix = 1 - gap  # cosine between centroids
        second = unit(mix * first + np.sqrt(1 - mix**2) * unit(random.standard_normal(DIMENSION)))
        for centroid in (first, second):
            count = int(random.integers(6, 12))
            add(np.tile(centroid, (count, 1)), sigmas(count, 0.5, 0.75), "lookalike", next_person)
            next_person += 1
    # Low quality: one identity with a clean core and many noisy faces.
    for _ in range(10):
        base = center()
        clean, bad = int(random.integers(3, 6)), int(random.integers(3, 7))
        add(
            np.tile(base, (clean + bad, 1)),
            np.concatenate([sigmas(clean, 0.5, 0.7), sigmas(bad, 1.0, 1.5)]),
            "low_quality",
            next_person,
        )
        next_person += 1
    # Drift (aging): the centroid walks away; the ends are about 0.5-0.7 apart.
    for _ in range(10):
        start, direction = center(), unit(random.standard_normal(DIMENSION))
        count = int(random.integers(10, 16))
        progress = np.linspace(0, 1, count)[:, None]
        distance = random.uniform(0.5, 0.7)
        walk = unit(start * (1 - distance) + direction * np.sqrt(2 * distance - distance**2) * progress)
        add(walk, sigmas(count, 0.4, 0.6), "drift", next_person)
        next_person += 1
    # One large identity.
    add(np.tile(center(), (300, 1)), sigmas(300), "large", next_person)
    next_person += 1
    # Singletons with no partner anywhere.
    for _ in range(40):
        add(center()[None, :], np.array([0.5]), "singleton", next_person)
        next_person += 1

    vectors = np.asarray(vectors, dtype=np.float32)
    people = np.asarray(people)
    count = len(people)
    # Group faces into photos of 1-4 faces, never two faces of one identity in a photo.
    order = random.permutation(count)
    photo_ids = np.empty(count, dtype=np.int64)
    photo, members = 0, set()
    target = int(random.integers(1, 5))
    for row in order:
        if people[row] in members or len(members) >= target:
            photo, members, target = photo + 1, set(), int(random.integers(1, 5))
        members.add(people[row])
        photo_ids[row] = photo
    return vectors, people, photo_ids, np.asarray(kinds)


def cluster(vectors, photo_ids):
    from backend.services.storage import (
        DEFAULT_CLUSTER_DISTANCE_THRESHOLD,
        _derive_clustering_profile,
    )
    from backend.models.clustering import cluster_inbox_faces

    profile = _derive_clustering_profile(DEFAULT_CLUSTER_DISTANCE_THRESHOLD)
    return cluster_inbox_faces(
        vectors,
        profile["neighbor_threshold"],
        capture_ids=photo_ids,
        photo_ids=photo_ids,
        stable_ids=list(range(len(vectors))),
        cohesion_threshold=profile["cohesion_threshold"],
        outlier_threshold=profile["outlier_threshold"],
        merge_threshold=profile["merge_threshold"],
    )


def score(people, labels):
    n = len(people)
    joint = Counter(zip(people.tolist(), labels.tolist()))
    per_person, per_cluster = Counter(people.tolist()), Counter(labels.tolist())
    precision = recall = 0.0
    for (person, label), count in joint.items():
        # Each face contributes its cluster's same-identity share (BCubed).
        precision += count * count / per_cluster[label]
        recall += count * count / per_person[person]
    precision, recall = precision / n, recall / n
    majority = {}
    for (person, label), count in joint.items():
        if count > majority.get(label, (0, None))[0]:
            majority[label] = (count, person)
    false = sum(1 for person, label in zip(people.tolist(), labels.tolist()) if majority[label][1] != person)
    return {
        "bcubed_precision": round(precision, 4),
        "bcubed_recall": round(recall, 4),
        "bcubed_f1": round(2 * precision * recall / (precision + recall), 4),
        "false_assignment_rate": round(false / n, 4),
        "faces": n,
        "identities": len(per_person),
        "clusters": len(per_cluster),
    }


def evaluate():
    runs = []
    for seed in SEEDS:
        vectors, people, photo_ids, _ = generate(seed)
        runs.append(score(people, cluster(vectors, photo_ids)))
    mean = {
        key: round(sum(run[key] for run in runs) / len(runs), 4)
        for key in ("bcubed_precision", "bcubed_recall", "bcubed_f1", "false_assignment_rate")
    }
    return {"seeds": list(SEEDS), "mean": mean, "runs": runs}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--update-baseline", action="store_true")
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT))
    started = perf_counter()
    result = evaluate()
    print(json.dumps(result, indent=2))
    print(f"{perf_counter() - started:.1f} s")
    if args.update_baseline:
        BASELINE.write_text(json.dumps(result, indent=2) + "\n")
        print(f"Wrote {BASELINE}")
        return 0
    baseline = json.loads(BASELINE.read_text())["mean"]
    mean, failures = result["mean"], []
    if mean["bcubed_f1"] < baseline["bcubed_f1"] - F1_TOLERANCE:
        failures.append(f"BCubed F1 {mean['bcubed_f1']} fell below baseline {baseline['bcubed_f1']} - {F1_TOLERANCE}")
    if mean["false_assignment_rate"] > baseline["false_assignment_rate"] + FALSE_ASSIGNMENT_TOLERANCE:
        failures.append(
            f"False-assignment rate {mean['false_assignment_rate']} exceeds baseline "
            f"{baseline['false_assignment_rate']} + {FALSE_ASSIGNMENT_TOLERANCE}"
        )
    for failure in failures:
        print(f"FAIL: {failure}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
