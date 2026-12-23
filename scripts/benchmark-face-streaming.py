#!/usr/bin/env python3
"""Compare incremental grouping, index reload and rebuild on hard capture layouts."""

from __future__ import annotations

import argparse
from collections import Counter
from importlib import import_module
import json
from pathlib import Path
import sys

import numpy as np


benchmark = import_module("benchmark-face-clustering")
sys.path.insert(0, str(benchmark.ROOT))
from backend.models.clustering import FaceClustering, cluster_inbox_faces  # noqa: E402


def vector(cohorts, cohort, angle, noise):
    result = np.zeros(cohorts * 3, dtype=np.float32)
    radians = np.deg2rad(angle)
    result[cohort * 3 : cohort * 3 + 3] = (np.cos(radians), np.sin(radians), noise)
    return result


def scene_rows(seed, cohorts=30):
    rng = np.random.default_rng(seed)
    for cohort in range(cohorts):
        for person, angles in enumerate(((0, 5, -5, 10, -10, 18, 38), (76, 71, 81, 66, 86, 58, 39))):
            for position, angle in enumerate(angles):
                # Both people occur in the same photo at two points in the
                # series. The last pose is almost indistinguishable by score.
                capture = f"{cohort}-shared-{position}" if position in (2, 6) else f"{cohort}-{person}-{position}"
                for copy in range(5 if position == 0 else 1):
                    yield (
                        vector(cohorts, cohort, angle + rng.normal(0, 0.9), rng.normal(0, 0.015)),
                        2 * cohort + person,
                        f"{capture}-{copy}",
                        capture,
                        (person * 100, 0, 30, 30),
                    )


def copied_rows(seed, cohorts=30):
    rng = np.random.default_rng(seed)
    for cohort in range(cohorts):
        # One capture repeats 24 times, on one side of a valid identity mode.
        angles = [0, -1, *([35] * 24), -28]
        for position, angle in enumerate(angles):
            photo = f"{cohort}-{position}"
            capture = f"{cohort}-3" if 2 <= position < 26 else photo
            yield (
                vector(cohorts, cohort, angle + rng.normal(0, 0.25), rng.normal(0, 0.01)),
                cohort,
                photo,
                capture,
                (0, 0, 30, 30),
            )


def metrics(person_ids, labels, photos, boxes):
    same_photo = Counter(zip(labels, photos, boxes))
    cluster_photo = Counter(zip(labels, photos))
    return {
        **benchmark.clustering_metrics(person_ids, labels),
        "distinct_crop_conflict_pairs": benchmark.pair_count(cluster_photo.values())
        - benchmark.pair_count(same_photo.values()),
    }


def streamed(vectors, photos, captures, boxes, order, reload_after=None):
    count, dimension = vectors.shape
    size = reload_after or count
    ids = np.empty(count, dtype=int)
    for offset in range(0, count, size):
        engine = FaceClustering(dim=dimension, capacity=count + 1)
        past = order[:offset]
        if len(past):
            engine.load_existing(
                vectors[past], ids[past], photo_ids=photos[past], capture_ids=captures[past], boxes=boxes[past]
            )
        batch = order[offset : offset + size]
        ids[batch], _ = engine.add_and_assign(
            vectors[batch],
            photo_ids=photos[batch],
            capture_ids=captures[batch],
            boxes=boxes[batch],
            allow_person_matches=False,
        )
    return ids


def evaluate(vectors, person_ids, photos, captures, boxes, seed):
    order = np.arange(len(vectors))
    shuffled = np.random.default_rng(seed).permutation(order)
    rebuild = cluster_inbox_faces(vectors, photo_ids=photos, capture_ids=captures, boxes=boxes)
    rebuilt_shuffled = cluster_inbox_faces(
        vectors[shuffled], photo_ids=photos[shuffled], capture_ids=captures[shuffled], boxes=boxes[shuffled]
    )[np.argsort(shuffled)]
    random_import = streamed(vectors, photos, captures, boxes, shuffled)
    resumed = streamed(vectors, photos, captures, boxes, shuffled, reload_after=61)
    states = {
        "ordered_import": streamed(vectors, photos, captures, boxes, order),
        "shuffled_import": random_import,
        "shuffled_with_reload": resumed,
        "rebuild": rebuild,
    }
    return {
        "methods": {name: metrics(person_ids, labels, photos, boxes) for name, labels in states.items()},
        "changed_pairs_after_reload": benchmark.changed_pairs(random_import, resumed),
        "changed_pairs_in_shuffled_rebuild": benchmark.changed_pairs(rebuild, rebuilt_shuffled),
    }


def synthetic(rows, seed):
    vectors, people, photos, captures, boxes = zip(*rows(seed))
    bounds = np.empty(len(boxes), dtype=object)
    bounds[:] = boxes
    return evaluate(np.asarray(vectors), np.asarray(people), np.asarray(photos), np.asarray(captures), bounds, seed)


def public(path):
    result = {}
    with np.load(path, allow_pickle=False) as corpus:
        for value, name in enumerate(benchmark.SPLIT_NAMES):
            rows = corpus["split"] == value
            vectors, people, photos, captures = (
                corpus[key][rows] for key in ("embeddings", "person_ids", "photo_ids", "capture_ids")
            )
            boxes = np.empty(len(vectors), dtype=object)
            boxes[:] = [(0, 0, 30, 30)] * len(vectors)
            result[name] = evaluate(vectors, people, photos, captures, boxes, 77)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--public-embeddings", type=Path, help="optional private cache from benchmark-face-clustering.py"
    )
    args = parser.parse_args()
    results = {
        scenario: {seed: synthetic(rows, seed) for seed in range(5)}
        for scenario, rows in (("similar_faces_in_shared_photo", scene_rows), ("duplicated_capture", copied_rows))
    }
    if args.public_embeddings is not None:
        results["public"] = public(args.public_embeddings)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
