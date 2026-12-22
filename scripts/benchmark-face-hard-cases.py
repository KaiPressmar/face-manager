#!/usr/bin/env python3
"""Stress-test the existing clustering and review with repeatable photo edits.

Read a permitted labeled corpus locally. Keep source images and vector caches
outside the repository. The JSON summary contains only aggregate results.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stdout
from hashlib import sha256
from importlib import import_module
from io import BytesIO
import json
from pathlib import Path, PurePosixPath
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image


sys.path.insert(0, str(Path(__file__).resolve().parent))
benchmark = import_module("benchmark-face-clustering")
sys.path.insert(0, str(benchmark.ROOT))

CONDITIONS = (
    "original",
    "low_light",
    "motion_blur",
    "small_32px",
    "upper_cover",
    "lower_cover",
    "dark_small",
    "low_light_clahe",
)
REFERENCE_COUNT = 3


def center_face(model, pixels):
    from insightface.app.common import Face

    height, width = pixels.shape[:2]
    center = np.array([width / 2, height / 2])
    boxes, landmarks = model.det_model.detect(pixels)
    matches = [index for index, box in enumerate(boxes) if np.all(box[:2] <= center) and np.all(center <= box[2:4])]
    if not matches:
        return None, None
    index = min(matches, key=lambda idx: np.linalg.norm((boxes[idx, :2] + boxes[idx, 2:4]) / 2 - center))
    face = Face(bbox=boxes[index, :4], kps=landmarks[index], det_score=boxes[index, 4])
    values = np.asarray(model.models["recognition"].get(pixels, face), dtype=np.float32)
    norm = np.linalg.norm(values)
    valid = values.shape == (512,) and np.isfinite(norm) and norm > 0
    return (values / norm if valid else None), face


def dim_image(pixels):
    return np.rint(6 + 87 * (pixels / 255.0) ** 2.15).astype(np.uint8)


def shrink_face(pixels, box, face_width):
    height, width = pixels.shape[:2]
    scale = min(1.0, face_width / (box[2] - box[0]))
    small = cv2.resize(
        pixels, (max(1, round(width * scale)), max(1, round(height * scale))), interpolation=cv2.INTER_AREA
    )
    return cv2.resize(small, (width, height), interpolation=cv2.INTER_LINEAR)


def cover_face(pixels, face, above):
    x0, y0, x1, y1 = face.bbox
    width, height = x1 - x0, y1 - y0
    # The mask covers only part of the target face. Original landmarks are
    # used for placing it, never for detecting or encoding the edited image.
    if above:
        top, bottom = y0 + 0.05 * height, float(face.kps[:2, 1].mean() + 0.05 * height)
        color = (27, 30, 33)
    else:
        top, bottom = float(face.kps[2, 1] - 0.03 * height), y0 + 0.90 * height
        color = (107, 130, 141)
    edited = pixels.copy()
    cv2.rectangle(edited, (round(x0 + 0.04 * width), round(top)), (round(x1 - 0.04 * width), round(bottom)), color, -1)
    return edited


def edited_photos(pixels, face):
    low = dim_image(pixels)
    blur_length = max(3, int(round((face.bbox[2] - face.bbox[0]) * 0.18)) | 1)
    blur = np.full((1, blur_length), 1 / blur_length, dtype=np.float32)
    lab = cv2.cvtColor(low, cv2.COLOR_RGB2LAB)
    lab[:, :, 0] = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(lab[:, :, 0])
    yield low
    yield cv2.filter2D(pixels, -1, blur)
    yield shrink_face(pixels, face.bbox, 32)
    yield cover_face(pixels, face, above=True)
    yield cover_face(pixels, face, above=False)
    yield dim_image(shrink_face(pixels, face.bbox, 24))
    yield cv2.cvtColor(lab, cv2.COLOR_LAB2RGB)


def select_sources(source, people_count, seed):
    people = defaultdict(list)
    for name in sorted(benchmark.photo_paths(source)):
        people[PurePosixPath(name).parent.as_posix()].append(name)
    eligible = [files for files in people.values() if len(files) >= 6]
    if len(eligible) < people_count:
        raise ValueError(f"Need {people_count} identities with six images, have {len(eligible)}")
    rng = np.random.default_rng(seed)
    selected = [list(rng.permutation(eligible[index])[:6]) for index in rng.permutation(len(eligible))[:people_count]]
    paths = {name for names in selected for name in names}
    payloads = {name: data for _, name, data in benchmark.photos(source, paths)}
    manifest = sha256()
    groups = []
    seen_payloads = set()
    for files in selected:
        originals = []
        prior_hashes = []
        for name in files:
            data = payloads[name]
            digest = sha256(data).digest()
            manifest.update(name.encode() + b"\0" + digest)
            if digest in seen_payloads:
                continue
            seen_payloads.add(digest)
            with Image.open(BytesIO(data)) as image:
                hashes = benchmark.duplicate_hashes(image)
                if any((value ^ prior).bit_count() <= 4 for value in hashes for prior in prior_hashes):
                    continue
                prior_hashes.extend(hashes)
                originals.append(np.asarray(image.convert("RGB")))
        groups.append(originals)
    return groups, manifest.hexdigest(), len(paths)


def extract(args):
    from backend.services.face_image_quality import face_comparison_quality

    model, weights = benchmark.model_session(args.weights, args.detector_pixels, 1)
    groups, manifest, source_files = select_sources(args.photos, args.identities, args.seed)

    def process(originals):
        references = []
        for pixels in originals:
            vector, face = center_face(model, pixels)
            if vector is None:
                continue
            if len(references) < REFERENCE_COUNT:
                references.append(vector)
                continue
            variants = [(pixels, vector, face)]
            variants.extend((variant, *center_face(model, variant)) for variant in edited_photos(pixels, face))
            missing = np.full(512, np.nan, dtype=np.float32)
            probes, quality = [], []
            for photo, result, detected in variants:
                # NaNs preserve detection failures in denominators without fake vectors.
                probes.append(result if result is not None else missing)
                flag = None
                if detected is not None:
                    left, top, right, bottom = detected.bbox.astype(int)
                    flag = face_comparison_quality(photo, (left, top, right - left, bottom - top))
                quality.append(flag or "")
            return references, probes, quality
        return None

    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        rows = []
        membership = []
        # Assignment to a split is fixed before filtering usable originals.
        for index, row in enumerate(executor.map(process, groups)):
            if row is not None:
                membership.append(index % 2)
                rows.append(row)
            if (index + 1) % 20 == 0:
                print(f"Processed {index + 1} of {len(groups)} identities", file=sys.stderr, flush=True)
    if not rows or len(set(membership)) < 2:
        raise ValueError("Both splits must contain usable identities")
    refs, probes, quality = zip(*rows)
    metadata = {
        "input_sha256": benchmark.file_digest(args.photos) if args.photos.is_file() else None,
        "selected_manifest_sha256": manifest,
        "candidate_source_files": source_files,
        "weight_sha256": weights,
        "seed": args.seed,
        "detector_pixels": args.detector_pixels,
        "selected_identities": args.identities,
        "usable_identities": len(rows),
        "edits": CONDITIONS,
        "sources_used": len(rows) * (REFERENCE_COUNT + 1),
    }
    benchmark.save_private_npz(
        args.cache,
        references=np.asarray(refs, dtype=np.float32),
        probes=np.asarray(probes, dtype=np.float32),
        split=np.asarray(membership),
        quality=np.asarray(quality),
        metadata=np.asarray(json.dumps(metadata)),
    )


def scored_review(references, probes, owners, source_people, quality=None):
    from backend.db import schema
    from backend.services import assignment_review

    with TemporaryDirectory(prefix="face-manager-hard-cases-") as temp:
        root = Path(temp)
        with patch.object(schema, "DB_PATH", str(root / "library.sqlite")):
            schema.init_db(recover=False, scan_sources=False)
            with closing(schema.get_conn()) as conn:
                count = len(references)
                vectors = np.concatenate((references.reshape(-1, 512), probes), axis=0)
                training_owners = np.repeat(np.arange(count), REFERENCE_COUNT)
                truth = np.concatenate((np.zeros(len(training_owners), dtype=bool), source_people != owners))
                corpus = {"embeddings": vectors, "capture_ids": np.arange(len(vectors))}
                fixture = {
                    "eval_row_indices": np.arange(len(vectors)),
                    "eval_owner_ids": np.concatenate((training_owners, owners)),
                    "eval_trusted": np.arange(len(vectors)) < len(training_owners),
                    "eval_wrong": truth,
                }
                known = benchmark.populate_profiles(conn, root, corpus, fixture, "eval")
                if quality is not None:
                    probe_faces = sorted(known)[len(training_owners) :]
                    conn.executemany(
                        "UPDATE face SET comparison_quality = ? WHERE id = ?",
                        ((str(flag), face) for face, flag in zip(probe_faces, quality) if flag),
                    )
                items = benchmark.anomaly_window(assignment_review, conn)
                neutral_faces = set()
                if quality is not None:
                    after = None
                    while True:
                        page = assignment_review.profile_comparison_window(scan_after=after, connection=conn)
                        for item in page["items"]:
                            neutral_faces.update(
                                face["face_id"] for face in (*item["faces"], *item["comparison_faces"])
                            )
                        after = page["next_scan_after"]
                        if after is None:
                            break
    # Trusted anchors do not count toward the genuine probe denominator.
    probe_faces = sorted(known)[len(training_owners) :]
    flagged = {face["face_id"] for item in items for face in item["faces"]}
    reasons = Counter(item.get("reason_code", item["kind"]) for item in items)
    metrics = {"flagged_probes": sum(face in flagged for face in probe_faces), "warning_reasons": dict(reasons)}
    if quality is not None:
        metrics["probes_in_review_or_comparison"] = sum(
            face in flagged or face in neutral_faces for face in probe_faces
        )
    return metrics


def score_corpus(cache, selected_split):
    from backend.models.clustering import cluster_inbox_faces
    from backend.services.storage import _derive_clustering_profile, DEFAULT_CLUSTER_DISTANCE_THRESHOLD

    metadata = json.loads(str(cache["metadata"]))
    if tuple(metadata["edits"]) != CONDITIONS:
        raise ValueError("Embedding cache was built with a different conditions list")
    profile = _derive_clustering_profile(DEFAULT_CLUSTER_DISTANCE_THRESHOLD)
    results = {}
    for code, split in enumerate(benchmark.SPLIT_NAMES):
        if split != selected_split and selected_split != "both":
            continue
        eligible = cache["split"] == code
        all_refs = cache["references"][eligible]
        captured_quality = cache["quality"][eligible] if "quality" in cache else None
        anchors = all_refs.reshape(-1, 512)
        people_count = len(all_refs)
        if people_count < 2:
            raise ValueError(f"Need at least two usable identities in {split}")
        reference_owners = np.repeat(np.arange(people_count), REFERENCE_COUNT)
        # The nearest wrong profile is selected using the clean original only.
        # Every condition faces the same competitor, including when the edit
        # changes which person appears nearest.
        similarities = (cache["probes"][eligible, 0, :] @ anchors.T).reshape(
            people_count, people_count, REFERENCE_COUNT
        )
        best_other = similarities.max(axis=2)
        np.fill_diagonal(best_other, -np.inf)
        nearest = best_other.argmax(axis=1)
        conditions = {}
        for index, condition in enumerate(CONDITIONS):
            values = cache["probes"][eligible, index, :]
            active = np.flatnonzero(np.isfinite(values).all(axis=1))
            probes = values[active]
            vectors = np.concatenate((anchors, probes), axis=0)
            captures = np.arange(len(vectors))
            labels = cluster_inbox_faces(
                vectors,
                profile["neighbor_threshold"],
                capture_ids=captures,
                photo_ids=captures,
                cohesion_threshold=profile["cohesion_threshold"],
                outlier_threshold=profile["outlier_threshold"],
                merge_threshold=profile["merge_threshold"],
            )
            people = np.concatenate((reference_owners, active))
            anchor_labels = labels[: len(anchors)].reshape(people_count, REFERENCE_COUNT)
            probe_labels = labels[len(anchors) :]
            own_links = anchor_labels[active] == probe_labels[:, None]
            cross_links = [(labels == label) & (people != person) for person, label in zip(active, probe_labels)]
            # A failed detection remains excluded from review and counts as
            # a missed attachment in the end-to-end denominator.
            genuine = scored_review(all_refs, probes, active, active) if len(active) else {"flagged_probes": 0}
            wrong = scored_review(all_refs, probes, nearest[active], active) if len(active) else {"flagged_probes": 0}
            conditions[condition] = {
                "detected": len(active),
                "expected": people_count,
                "joined_own": int(own_links.any(axis=1).sum()),
                "joined_foreign": sum(bool(np.any(links)) for links in cross_links),
                "own_anchor_links": int(own_links.sum()),
                "all_cross_person_links": benchmark.clustering_metrics(people, labels)["cross_identity_pairs"],
                "genuine_review": genuine,
                "wrong_owner_review": wrong,
            }
            if captured_quality is not None:
                quality = captured_quality[active, index]
                conditions[condition]["limited_quality"] = int(np.count_nonzero(quality))
                if np.any(quality):
                    conditions[condition]["genuine_review_with_quality"] = scored_review(
                        all_refs, probes, active, active, quality
                    )
                    conditions[condition]["wrong_owner_review_with_quality"] = scored_review(
                        all_refs, probes, nearest[active], active, quality
                    )
        results[split] = conditions
    return {
        "git_revision": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=benchmark.ROOT, text=True).strip(),
        "corpus": metadata,
        "profile": profile,
        "results": results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--photos", type=Path, help="local identity-directory corpus, ZIP or TAR")
    parser.add_argument("--weights", type=Path, help="local InsightFace buffalo_l weights directory")
    parser.add_argument("--cache", type=Path, required=True, help="private NPZ to build or read")
    parser.add_argument("--identities", type=int, default=140)
    parser.add_argument("--seed", type=int, default=2513)
    parser.add_argument("--detector-pixels", type=int, default=320, help="320 for tight crops, 1024 matches the app")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--split", choices=(*benchmark.SPLIT_NAMES, "both"), default="both")
    args = parser.parse_args()
    if args.identities < 6 or args.workers < 1 or args.detector_pixels < 32:
        parser.error("Use at least six identities, one worker and 32 detector pixels")
    if args.photos is not None:
        if args.weights is None or args.cache.exists():
            parser.error("Extraction requires --weights and a new cache path")
        with redirect_stdout(sys.stderr):
            extract(args)
    with np.load(args.cache, allow_pickle=False) as cache:
        print(json.dumps(score_corpus(cache, args.split), ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
