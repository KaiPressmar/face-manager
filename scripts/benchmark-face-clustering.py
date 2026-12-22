#!/usr/bin/env python3
"""Evaluate inbox clustering and named-profile review on local labeled photos.

Keep source images and extracted embeddings outside the repository. Select a
research corpus permitted for this use, for example Labeled Faces in the Wild
(UMass Amherst technical report 07-49, Huang/Ramesh/Berg/Learned-Miller).

Use an identity-directory tree, ZIP, or tarball. The center face is the labeled
target. Without session metadata, a deduplicated photo is a capture surrogate.
All captures of a person stay in one split. Inspect calibration first, freeze
settings, then run the held-out split. These are application-level evaluation
splits; the upstream recognizer's training identities may overlap the corpus.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, nullcontext
from hashlib import sha256
import importlib.util
from io import BytesIO
from itertools import islice
import json
import os
from pathlib import Path, PurePosixPath
import sys
import tarfile
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch
import zipfile

import numpy as np
from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
PHOTO_SUFFIXES = {".jpg", ".jpeg", ".png", ".pgm"}
LFW_SHA256 = "055f7d9c632d7370e6fb4afc7468d40f970c34a80d4c6f50ffec63f5a8d536c0"
SPLIT_NAMES = ("calibration", "held_out")


def file_digest(path):
    digest = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def save_private_npz(path, **arrays):
    with open(path, "xb", opener=lambda filename, flags: os.open(filename, flags, 0o600)) as target:
        np.savez_compressed(target, **arrays)


def photo_paths(source):
    if source.is_dir():
        return [
            path.relative_to(source).as_posix()
            for path in sorted(source.glob("*/*"))
            if path.is_file() and path.suffix.lower() in PHOTO_SUFFIXES
        ]
    if source.suffix.lower() == ".zip":
        with zipfile.ZipFile(source) as archive:
            return [name for name in archive.namelist() if is_photo_path(name)]
    with tarfile.open(source, "r|*") as archive:
        return [member.name for member in archive if member.isfile() and is_photo_path(member.name)]


def is_photo_path(path):
    name = PurePosixPath(path)
    return not path.endswith("/") and len(name.parts) >= 2 and name.suffix.lower() in PHOTO_SUFFIXES


def select_photos(args, paths):
    if args.sample_identities is None:
        return None
    people = defaultdict(list)
    for name in sorted(paths):
        people[PurePosixPath(name).parent.as_posix()].append(name)
    random = np.random.default_rng(args.seed)
    repeated = [person for person, names in people.items() if len(names) >= args.min_person_photos]
    singletons = [person for person, names in people.items() if len(names) == 1]
    selected = {}
    cohort = list(random.permutation(repeated)[: args.sample_identities])
    cohort.extend(random.permutation(singletons)[: args.sample_singletons])
    for person in cohort:
        names = people[person]
        selected.update(dict.fromkeys(random.permutation(names)[: args.max_person_photos]))
    return selected.keys()


def photos(source, selected=None):
    if source.is_dir():
        for path in sorted(source.glob("*/*")):
            name = path.relative_to(source).as_posix()
            if path.is_file() and path.suffix.lower() in PHOTO_SUFFIXES and (selected is None or name in selected):
                yield path.parent.name, name, path.read_bytes()
        return
    if source.suffix.lower() == ".zip":
        with zipfile.ZipFile(source) as archive:
            for name in archive.namelist():
                if is_photo_path(name) and (selected is None or name in selected):
                    yield PurePosixPath(name).parent.as_posix(), name, archive.read(name)
        return
    # Read payloads without unpacking potentially unsafe archive paths.
    with tarfile.open(source, "r|*") as archive:
        for member in archive:
            name = PurePosixPath(member.name)
            if member.isfile() and is_photo_path(member.name):
                if selected is not None and member.name not in selected:
                    continue
                stream = archive.extractfile(member)
                if stream is not None:
                    with stream:
                        yield name.parent.as_posix(), name.as_posix(), stream.read()


def model_session(weights, detector_pixels, threads):
    # Delay heavyweight model imports so the metrics can run on an existing NPZ.
    import cv2
    import onnxruntime as ort
    from insightface.app import FaceAnalysis
    from insightface.model_zoo.model_zoo import ModelRouter

    cv2.setNumThreads(1)
    options = ort.SessionOptions()
    options.intra_op_num_threads = threads
    options.inter_op_num_threads = 1
    # The detector supports dynamic input sizes. Its ONNX graph advertises
    # shapes for 640px and otherwise repeats harmless warnings for each crop.
    options.log_severity_level = 3
    models = {"detection": weights / "det_10g.onnx", "recognition": weights / "w600k_r50.onnx"}
    app = FaceAnalysis.__new__(FaceAnalysis)
    app.models = {
        task: ModelRouter(str(path)).get_model(sess_options=options, providers=["CPUExecutionProvider"])
        for task, path in models.items()
    }
    if any(model is None or model.taskname != task for task, model in app.models.items()):
        raise ValueError("Expected the InsightFace buffalo_l detector and recognizer")
    app.det_model = app.models["detection"]
    app.prepare(ctx_id=0, det_size=(detector_pixels, detector_pixels))
    return app, {task: file_digest(path) for task, path in models.items()}


def centered_embedding(model, pixels):
    height, width = pixels.shape[:2]
    center = np.asarray([width / 2, height / 2])
    boxes, landmarks = model.det_model.detect(pixels)
    containing_center = np.flatnonzero(np.all(boxes[:, :2] <= center, axis=1) & np.all(center <= boxes[:, 2:4], axis=1))
    if len(containing_center) == 0:
        return None
    from insightface.app.common import Face

    index = min(containing_center, key=lambda i: np.linalg.norm((boxes[i, :2] + boxes[i, 2:4]) / 2 - center))
    face = Face(bbox=boxes[index, :4], kps=landmarks[index], det_score=boxes[index, 4])
    embedding = np.asarray(model.models["recognition"].get(pixels, face), dtype=np.float32).reshape(-1)
    norm = np.linalg.norm(embedding)
    if embedding.shape != (512,) or not np.isfinite(norm) or norm <= 0:
        return None
    return embedding / norm


def duplicate_hashes(image):
    pixels = np.asarray(image.convert("L").resize((9, 8), Image.Resampling.LANCZOS))

    def encode(values):
        return int.from_bytes(np.packbits(values[:, 1:] > values[:, :-1]).tobytes(), "big")

    return encode(pixels), encode(pixels[:, ::-1])


def identity_splits(person_ids, seed):
    # Keep both common and rare identities distributed across splits.
    people, counts = np.unique(person_ids, return_counts=True)
    strata = defaultdict(list)
    for person, count in zip(people, counts):
        strata[int(count).bit_length()].append(person)
    random = np.random.default_rng(seed)
    held_out = set()
    for members in strata.values():
        shuffled = random.permutation(members)
        held_out.update(shuffled[::2])
    return np.isin(person_ids, list(held_out)).astype(np.int8)


def encoded_photos(model, items, workers):
    def encode(entry):
        return entry[:3], centered_embedding(model, entry[3])

    if workers == 1:
        yield from map(encode, items)
        return
    # Yield in source order, with bounded outstanding inference calls.
    with ThreadPoolExecutor(max_workers=workers) as executor:
        while batch := list(islice(items, workers * 8)):
            yield from executor.map(encode, batch)


def extract(args):
    if args.output.exists():
        raise ValueError("Choose a new embeddings file")
    source_digest = file_digest(args.photos) if args.photos.is_file() else None
    if args.verify_lfw and source_digest != LFW_SHA256:
        raise ValueError("Source does not match scikit-learn's original LFW SHA-256")
    model, weights = model_session(args.weights, args.detector_pixels, args.threads)
    captures = json.loads(args.capture_manifest.read_text()) if args.capture_manifest else {}
    embeddings, person_ids, photo_ids, capture_ids = [], [], [], []
    exact, by_person, identities, capture_keys = set(), defaultdict(list), {}, {}
    skipped = Counter()
    source_manifest = sha256()
    started = perf_counter()

    def unique_photos(source):
        for i, (person, name, data) in enumerate(source):
            digest = sha256(data).digest()
            source_manifest.update(name.encode() + b"\0" + digest)
            if digest in exact:
                skipped["identical_bytes"] += 1
                continue
            exact.add(digest)
            try:
                with Image.open(BytesIO(data)) as image:
                    variants = duplicate_hashes(image)
                    if any(
                        (variant ^ known).bit_count() <= args.dedup_distance
                        for variant in variants
                        for known in by_person[person]
                    ):
                        skipped["perceptual_duplicate"] += 1
                        continue
                    pixels = np.asarray(image.convert("RGB"))
            except OSError:
                skipped["unreadable_image"] += 1
                continue
            by_person[person].extend(variants)
            yield i, person, name, pixels

    selected = None
    if args.sample_identities is not None or args.exclude_prefix:
        paths = [
            name
            for name in photo_paths(args.photos)
            if not any(PurePosixPath(name).is_relative_to(prefix) for prefix in args.exclude_prefix)
        ]
        selected = set(paths) if args.sample_identities is None else select_photos(args, paths)
    source = islice(photos(args.photos, selected), args.max_photos)
    for (i, person, name), embedding in encoded_photos(model, unique_photos(source), args.workers):
        if embedding is None:
            skipped["no_center_embedding"] += 1
            continue
        embeddings.append(embedding)
        person_ids.append(identities.setdefault(person, len(identities)))
        photo_ids.append(i)
        # Namespacing capture markers avoids merging separate capture sessions
        # from manifests that use local names such as "session1" per subject.
        capture_key = (person, captures.get(name, person if args.capture_per_identity else name))
        capture_ids.append(capture_keys.setdefault(capture_key, len(capture_keys)))
        if len(embeddings) % 250 == 0:
            print(f"{len(embeddings)} embeddings in {perf_counter() - started:.1f} s", file=sys.stderr, flush=True)
    if len(identities) < 2:
        raise ValueError("A benchmark needs several distinct identities")
    labels = np.asarray(person_ids, dtype=np.int32)
    split = identity_splits(labels, args.seed)
    if len(np.unique(split)) != 2:
        raise ValueError("Need labeled photos in both identity-disjoint splits")
    metadata = {
        "dataset": args.dataset,
        "source_sha256": source_digest,
        "photo_manifest_sha256": source_manifest.hexdigest(),
        "weight_sha256": weights,
        "detector_pixels": args.detector_pixels,
        "seed": args.seed,
        "capture_manifest_sha256": file_digest(args.capture_manifest) if args.capture_manifest else None,
        "capture_per_identity": args.capture_per_identity,
        "excluded_prefixes": args.exclude_prefix,
        "sample_identities": args.sample_identities,
        "sample_singletons": args.sample_singletons,
        "min_person_photos": args.min_person_photos,
        "max_person_photos": args.max_person_photos,
        "dedup_distance": args.dedup_distance,
        "embeddings": len(labels),
        "people": len(identities),
        "skipped": dict(skipped),
        "seconds": round(perf_counter() - started, 3),
    }
    save_private_npz(
        args.output,
        embeddings=np.asarray(embeddings, dtype=np.float32),
        person_ids=labels,
        photo_ids=np.asarray(photo_ids, dtype=np.int32),
        capture_ids=np.asarray(capture_ids, dtype=np.int32),
        split=split,
        metadata=np.asarray(json.dumps(metadata)),
    )
    print(json.dumps(metadata, indent=2))


def baseline_labels(module, vectors, threshold):
    clusterer = module.FaceClustering()
    labels = np.asarray(
        [clusterer.add_and_assign(vector[None, :], threshold, allow_person_matches=False)[0][0] for vector in vectors],
        dtype=np.int64,
    )
    labels = module.consolidate_small_clusters(vectors, labels, threshold)
    return module.split_heterogeneous_clusters(vectors, labels, threshold, outlier_threshold=min(1, threshold * 1.12))


def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ValueError(f"Cannot load clustering implementation from {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def pair_count(counts):
    return sum(count * (count - 1) // 2 for count in counts)


def ratio(numerator, denominator):
    return round(numerator / denominator, 6) if denominator else None


def clustering_metrics(person_ids, cluster_ids):
    people = Counter(person_ids)
    clusters = Counter(cluster_ids)
    joint = Counter(zip(person_ids, cluster_ids))
    references_per_cluster = Counter(cluster for _, cluster in joint)
    split_people = Counter(person for person, _ in joint)
    correct_pairs = pair_count(joint.values())
    predicted_pairs = pair_count(clusters.values())
    same_person_pairs = pair_count(people.values())
    reviewable_faces = sum(size for size in clusters.values() if size > 1)
    mixed = [cluster for cluster, count in references_per_cluster.items() if count > 1]
    return {
        "faces": len(person_ids),
        "identities": len(people),
        "clusters": len(clusters),
        "singleton_faces": sum(size == 1 for size in clusters.values()),
        "reviewable_faces": reviewable_faces,
        "mixed_clusters": len(mixed),
        "faces_in_mixed_clusters": sum(clusters[cluster] for cluster in mixed),
        "cross_identity_pairs": predicted_pairs - correct_pairs,
        "correct_pairs": correct_pairs,
        "predicted_pairs": predicted_pairs,
        "same_identity_pairs": same_person_pairs,
        "pair_precision": ratio(correct_pairs, predicted_pairs),
        "pair_recall": ratio(correct_pairs, same_person_pairs),
        "fragmented_multi_photo_identities": sum(
            people[person] > 1 and count > 1 for person, count in split_people.items()
        ),
    }


def compare(args):
    corpus = np.load(args.embeddings, allow_pickle=False)
    sys.path.insert(0, str(ROOT))
    baseline = load_module(args.baseline, "face_manager_benchmark_baseline")
    from backend.models.clustering import cluster_inbox_faces

    result = {"dataset": json.loads(str(corpus["metadata"])), "results": {}}
    for split, name in enumerate(SPLIT_NAMES):
        if args.split != "both" and name != args.split:
            continue
        indices = np.flatnonzero(corpus["split"] == split)
        embeddings = corpus["embeddings"][indices]
        people = corpus["person_ids"][indices]
        captures = corpus["capture_ids"][indices]
        photos = corpus["photo_ids"][indices]
        rows = {}
        for method in ("baseline", "candidate"):
            canonical = None
            order_trials = []
            for trial in range(args.orders):
                seed = args.seed + split + trial * len(SPLIT_NAMES)
                order = np.random.default_rng(seed).permutation(len(indices))
                vectors = embeddings[order]
                start = perf_counter()
                if method == "baseline":
                    clusters = baseline_labels(baseline, vectors, args.threshold)
                else:
                    clusters = cluster_inbox_faces(
                        vectors,
                        args.threshold,
                        capture_ids=captures[order],
                        photo_ids=photos[order],
                        cohesion_threshold=args.cohesion_threshold,
                        outlier_threshold=args.outlier_threshold,
                        merge_threshold=args.merge_threshold,
                    )
                elapsed = round(perf_counter() - start, 3)
                partition = clusters[np.argsort(order)]
                metrics = clustering_metrics(people, partition)
                if canonical is None:
                    canonical = partition
                    rows[method] = {**metrics, "seconds": elapsed}
                else:
                    order_trials.append(
                        {
                            "seed": seed,
                            "pair_recall": metrics["pair_recall"],
                            "seconds": elapsed,
                            "changed_pairs": changed_pairs(canonical, partition),
                        }
                    )
            if order_trials:
                rows[method]["alternate_orders"] = order_trials
        result["results"][name] = rows
    print(json.dumps(result, indent=2))


def changed_pairs(first, second):
    """Count pair membership changes regardless of the actual cluster labels."""
    shared = pair_count(Counter(zip(first, second)).values())
    return pair_count(Counter(first).values()) + pair_count(Counter(second).values()) - 2 * shared


def negative_probes(pool, embeddings, people, captures, wrong_per_profile, pair_distance):
    if wrong_per_profile == 1:
        return pool[:, None]
    by_person = defaultdict(list)
    for index in pool:
        by_person[people[index]].append(index)
    pairs = []
    for indices in by_person.values():
        ordered = np.asarray(indices)
        first, second = np.triu_indices(len(indices), 1)
        left, right = ordered[first], ordered[second]
        vectors = embeddings[ordered]
        similarities = vectors @ vectors.T
        similarity = similarities[first, second]
        valid = (captures[left] != captures[right]) & (similarity >= 1 - pair_distance)
        pairs.extend(zip(left[valid], right[valid]))
    return np.asarray(pairs, dtype=np.int64).reshape(-1, 2)


def contaminated_profiles(corpus, split, *, seed=76, profile_limit=48, wrong_per_profile=1, pair_distance=0.35):
    """Build realistic wrong-owner probes from nearest unrelated captures.

    Four independent captures form a named person's reference cohort. All
    remaining genuine captures of that person are untrusted controls. Every
    other profile receives a hard negative or a close pair of wrong faces
    from distinct captures of one identity held outside the profile set.
    """
    random = np.random.default_rng(seed + split)
    indices = np.flatnonzero(corpus["split"] == split)
    embeddings = corpus["embeddings"]
    people = corpus["person_ids"]
    captures = corpus["capture_ids"]
    by_person = defaultdict(dict)
    for index in random.permutation(indices):
        by_person[int(people[index])].setdefault(int(captures[index]), index)
    eligible = [person for person, photos in by_person.items() if len(photos) >= 6]
    profile_count = min(profile_limit, max(2, 2 * len(by_person) // 3))
    profiles = set(random.permutation(eligible)[:profile_count])
    pool = np.asarray([index for index in indices if people[index] not in profiles])
    probes = negative_probes(pool, embeddings, people, captures, wrong_per_profile, pair_distance)
    if len(profiles) < 2 or len(probes) == 0:
        raise ValueError("Need multiple well-represented profiles and unrelated distractors")
    chosen, owners, trusted, wrong = [], [], [], []
    for number, person in enumerate(sorted(profiles)):
        members = np.asarray(list(by_person[person].values()))
        chosen.extend(members)
        owners.extend([person] * len(members))
        trusted.extend([True] * 4 + [False] * (len(members) - 4))
        wrong.extend([False] * len(members))
        if number % 2 == 0 and len(probes):
            similarity = (embeddings[probes] @ embeddings[members[:4]].T).max(axis=2)
            negatives = probes[int(np.argmax(similarity.min(axis=1)))]
            chosen.extend(negatives)
            probes = probes[~np.isin(probes, negatives).any(axis=1)]
            owners.extend([person] * len(negatives))
            trusted.extend([False] * len(negatives))
            wrong.extend([True] * len(negatives))
    return {
        key: np.asarray(value)
        for key, value in (("row_indices", chosen), ("owner_ids", owners), ("trusted", trusted), ("wrong", wrong))
    }


def contaminate(args):
    corpus = np.load(args.embeddings, allow_pickle=False)
    data = {}
    for split, name in enumerate(SPLIT_NAMES):
        profiles = contaminated_profiles(
            corpus,
            split,
            seed=args.seed,
            profile_limit=args.profile_limit,
            wrong_per_profile=args.wrong_per_profile,
            pair_distance=args.pair_distance,
        )
        data.update({f"{name}_{key}": value for key, value in profiles.items()})
        print(
            f"{name}: {len(profiles['row_indices'])} faces, "
            f"{len(np.unique(profiles['owner_ids']))} profiles, {int(profiles['wrong'].sum())} wrong assignments"
        )
    save_private_npz(args.output, **data)


def anomaly_metrics(scores, wrong, k=10):
    """Return exact numerator and denominators for a ranked set of hints."""
    wrong = np.asarray(wrong, dtype=bool)
    scores = np.asarray(scores, dtype=float)
    if scores.shape != wrong.shape or k < 1:
        raise ValueError("Provide one score per face and a positive k")
    finite = np.flatnonzero(np.isfinite(scores))
    ranked = finite[np.argsort(-scores[finite], kind="stable")]
    top = ranked[:k]
    correct = int(wrong[top].sum())
    return {
        "k": k,
        "hints_at_k": len(top),
        "wrong_at_k": correct,
        "wrong_total": int(wrong.sum()),
        "precision_at_k": ratio(correct, len(top)),
        "recall_at_k": ratio(correct, int(wrong.sum())),
        "hints_total": len(ranked),
        "wrong_with_hint": int(wrong[ranked].sum()),
    }


def populate_profiles(conn, root, corpus, probes, split, *, unnamed=False):
    row_ids, owners, trusted, wrong = (
        probes[f"{split}_{key}"] for key in ("row_indices", "owner_ids", "trusted", "wrong")
    )
    embeddings = corpus["embeddings"]
    capture_ids = corpus["capture_ids"]
    owner_rows = {}
    for number, owner in enumerate(np.unique(owners)):
        # Distinct anonymous names avoid contaminating this geometry test
        # with similarly named owners and do not identify benchmark subjects.
        name = sha256(str(owner).encode()).hexdigest()[:14]
        person = conn.execute("INSERT INTO person(name) VALUES (?)", (name,)).lastrowid
        cluster = conn.execute("INSERT INTO cluster(person_id) VALUES (?)", (person,)).lastrowid
        open_group = cluster
        separate_negative = None
        if unnamed:
            open_group = conn.execute("INSERT INTO cluster DEFAULT VALUES").lastrowid
            if number % 4 == 0 and np.any(wrong & (owners == owner)):
                separate_negative = conn.execute("INSERT INTO cluster DEFAULT VALUES").lastrowid
        owner_rows[owner] = person, cluster, open_group, separate_negative
    known = {}
    for index, owner, trust, is_wrong in zip(row_ids, owners, trusted, wrong):
        person, named, open_group, separate_negative = owner_rows[owner]
        cluster = named if trust else (separate_negative if is_wrong and separate_negative else open_group)
        filename = f"probe-{index}.jpg"
        image = conn.execute(
            "INSERT INTO image(path, directory, filename, visual_hash) VALUES (?, ?, ?, ?)",
            (str(root / filename), str(root), filename, f"capture-{capture_ids[index]}"),
        ).lastrowid
        face = conn.execute(
            """INSERT INTO face(cluster_id,image_id,embedding,bbox_x,bbox_y,bbox_w,bbox_h,review_status)
               VALUES (?, ?, ?, 0, 0, 40, 40, 'active')""",
            (cluster, image, embeddings[index].astype(np.float32).tobytes()),
        ).lastrowid
        if trust:
            conn.execute(
                "INSERT INTO face_assignment_metadata(face_id,provenance,trusted_person_id) VALUES (?,'accepted',?)",
                (face, person),
            )
        if unnamed:
            if not trust:
                known[face] = (None if is_wrong else person, cluster)
        else:
            known[face] = bool(is_wrong)
    conn.commit()
    return known


def anomaly_window(review, conn):
    after = None
    all_items = {}
    while True:
        result = review.assignment_review_window(scan_after=after, connection=conn)
        all_items.update((item["id"], item) for item in result["items"])
        after = result["next_scan_after"]
        if after is None:
            break
    return sorted(
        all_items.values(),
        key=lambda item: (review.review_hint_rank(item["kind"]), item["faces"][0]["face_id"], item["id"]),
    )


def anomaly_summary(items, known, top_k):
    score = {face: float("-inf") for face in known}
    reasons = defaultdict(Counter)
    wrong_items = 0
    for rank, item in enumerate(items):
        faces = {face["face_id"] for face in item["faces"]}
        reason = reasons[item.get("reason_code", item["kind"])]
        wrong_faces = sum(known[face] for face in faces)
        reason["wrong_faces"] += wrong_faces
        reason["genuine_faces"] += len(faces) - wrong_faces
        for face in faces:
            score[face] = max(score[face], -rank)
        if rank < top_k:
            wrong_items += wrong_faces == len(faces)
    top_items = min(len(items), top_k)
    metrics = anomaly_metrics(list(score.values()), list(known.values()), top_k)
    return {
        **metrics,
        "genuine_total": len(known) - metrics["wrong_total"],
        "items_at_k": top_items,
        "all_wrong_items_at_k": wrong_items,
        "item_precision_at_k": ratio(wrong_items, top_items),
        "reasons": {reason: dict(counts) for reason, counts in reasons.items()},
    }


def compare_anomalies(args):
    corpus = np.load(args.embeddings, allow_pickle=False)
    probes = np.load(args.probes, allow_pickle=False)
    sys.path.insert(0, str(ROOT))
    from backend.db import schema
    from backend.services import assignment_review as review
    from backend.services.storage import get_clustering_profile

    result = {"dataset": json.loads(str(corpus["metadata"])), "results": {}}
    for split in SPLIT_NAMES:
        if args.split != "both" and split != args.split:
            continue
        with TemporaryDirectory(prefix="face-manager-benchmark-") as temporary:
            root = Path(temporary)
            with patch.object(schema, "DB_PATH", str(root / "library.sqlite")):
                schema.init_db(recover=False, scan_sources=False)
                with closing(schema.get_conn()) as conn:
                    known = populate_profiles(conn, root, corpus, probes, split)
                    methods = {}
                    for method in ("baseline", "candidate"):
                        disable_pair = (
                            patch.object(review, "_mixed_cluster_pair", return_value=None)
                            if method == "baseline"
                            else nullcontext()
                        )
                        with disable_pair:
                            started = perf_counter()
                            items = anomaly_window(review, conn)
                        methods[method] = {
                            **anomaly_summary(items, known, args.top_k),
                            "seconds": round(perf_counter() - started, 3),
                        }
                    result["results"][split] = {"profile": get_clustering_profile(conn), **methods}
    print(json.dumps(result, indent=2))


def proposal_summary(proposals, known):
    expected = {face: person for face, (person, _) in known.items()}
    groups = defaultdict(list)
    for person, group in known.values():
        groups[group].append(person is not None)
    selected = {(face, proposal["person_id"]) for proposal in proposals for face in proposal["face_ids"]}
    correct = sum(expected[face] == person for face, person in selected)
    recommended = {
        (face, proposal["person_id"])
        for proposal in proposals
        if proposal["recommended"]
        for face in proposal["preview_face_ids"]
    }
    genuine = sum(person is not None for person in expected.values())
    top = proposals[:10]
    correct_top = sum(all(expected[face] == proposal["person_id"] for face in proposal["face_ids"]) for proposal in top)
    return {
        "target_faces": len(expected),
        "genuine_targets": genuine,
        "unknown_targets": len(expected) - genuine,
        "pure_genuine_groups": sum(all(group) for group in groups.values()),
        "mixed_groups": sum(any(group) and not all(group) for group in groups.values()),
        "unknown_only_groups": sum(not any(group) for group in groups.values()),
        "proposal_count": len(proposals),
        "proposed_faces": len(selected),
        "correct_proposed_faces": correct,
        "wrong_proposed_faces": len(selected) - correct,
        "face_precision": ratio(correct, len(selected)),
        "genuine_face_recall": ratio(correct, genuine),
        "recommended_faces": len(recommended),
        "incorrect_recommended_faces": sum(expected[face] != person for face, person in recommended),
        "proposals_at_10": len(top),
        "wholly_correct_proposals_at_10": correct_top,
        "proposal_precision_at_10": ratio(correct_top, len(top)),
    }


def measure_proposals(args):
    corpus = np.load(args.embeddings, allow_pickle=False)
    probes = np.load(args.probes, allow_pickle=False)
    sys.path.insert(0, str(ROOT))
    from backend.db import schema
    from backend.services import person_suggestions

    result = {"dataset": json.loads(str(corpus["metadata"])), "results": {}}
    for split in SPLIT_NAMES:
        if args.split != "both" and split != args.split:
            continue
        with TemporaryDirectory(prefix="face-manager-benchmark-") as temporary:
            root = Path(temporary)
            with patch.object(schema, "DB_PATH", str(root / "library.sqlite")):
                schema.init_db(recover=False, scan_sources=False)
                with closing(schema.get_conn()) as conn:
                    known = populate_profiles(conn, root, corpus, probes, split, unnamed=True)
                started = perf_counter()
                if not person_suggestions.refresh_pending_person_suggestions():
                    raise RuntimeError("The seeded suggestions were not published")
                proposals, pending, _, reviewable = person_suggestions.get_person_suggestion_snapshot()
                if pending or not reviewable:
                    raise RuntimeError("The seeded snapshot is not ready for review")
                result["results"][split] = {
                    **proposal_summary(proposals, known),
                    "seconds": round(perf_counter() - started, 3),
                }
    print(json.dumps(result, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    extraction = commands.add_parser("extract", help="Extract local embeddings from a labeled photo corpus")
    extraction.add_argument("photos", type=Path)
    extraction.add_argument("output", type=Path)
    extraction.add_argument("--dataset", required=True)
    extraction.add_argument(
        "--weights", required=True, type=Path, help="Directory with the existing buffalo_l ONNX models"
    )
    extraction.add_argument(
        "--capture-manifest", type=Path, help="Optional JSON map from photo path to capture session"
    )
    extraction.add_argument(
        "--capture-per-identity",
        action="store_true",
        help="Use one session per person, e.g. images extracted from a single video",
    )
    extraction.add_argument(
        "--exclude-prefix",
        action="append",
        default=[],
        help="Exclude an archive preview or index directory, relative to the source",
    )
    extraction.add_argument(
        "--verify-lfw", action="store_true", help="Require the scikit-learn original LFW archive SHA-256"
    )
    extraction.add_argument("--seed", default=76, type=int)
    extraction.add_argument("--detector-pixels", default=320, type=int)
    extraction.add_argument("--threads", default=1, type=int)
    extraction.add_argument("--workers", default=1, type=int)
    extraction.add_argument("--max-photos", type=int)
    extraction.add_argument(
        "--sample-identities", type=int, help="Sample this many repeat identities at the fixed seed"
    )
    extraction.add_argument("--sample-singletons", default=0, type=int)
    extraction.add_argument("--min-person-photos", default=6, type=int)
    extraction.add_argument("--max-person-photos", default=10, type=int)
    extraction.add_argument("--dedup-distance", type=int, default=3)
    extraction.set_defaults(run=extract)
    comparison = commands.add_parser("compare", help="Compare both clustering algorithms on the same identity splits")
    comparison.add_argument("embeddings", type=Path)
    comparison.add_argument("--baseline", required=True, type=Path, help="Snapshot of the pre-change clustering.py")
    comparison.add_argument("--threshold", default=0.5, type=float)
    comparison.add_argument("--cohesion-threshold", type=float)
    comparison.add_argument("--outlier-threshold", type=float)
    comparison.add_argument("--merge-threshold", type=float, help="merge close groups, for example 0.30")
    comparison.add_argument("--split", choices=("both", *SPLIT_NAMES), default="both")
    comparison.add_argument("--seed", default=76, type=int)
    comparison.add_argument("--orders", default=1, type=int, help="Evaluate this many fixed input permutations")
    comparison.set_defaults(run=compare)
    contamination = commands.add_parser("contaminate", help="Create known profiles with labeled wrong-owner probes")
    contamination.add_argument("embeddings", type=Path)
    contamination.add_argument("output", type=Path)
    contamination.add_argument("--seed", default=76, type=int)
    contamination.add_argument("--profile-limit", default=48, type=int)
    contamination.add_argument("--wrong-per-profile", choices=(1, 2), default=1, type=int)
    contamination.add_argument("--pair-distance", default=0.35, type=float)
    contamination.set_defaults(run=contaminate)
    anomaly = commands.add_parser(
        "compare-anomalies", help="Compare named-profile hints with the mixed pair rule off/on"
    )
    anomaly.add_argument("embeddings", type=Path)
    anomaly.add_argument("probes", type=Path)
    anomaly.add_argument("--split", choices=("both", *SPLIT_NAMES), default="both")
    anomaly.add_argument("--top-k", default=10, type=int)
    anomaly.set_defaults(run=compare_anomalies)
    proposals = commands.add_parser(
        "measure-proposals", help="Evaluate published suggestions for known and unknown faces"
    )
    proposals.add_argument("embeddings", type=Path)
    proposals.add_argument("probes", type=Path)
    proposals.add_argument("--split", choices=("both", *SPLIT_NAMES), default="both")
    proposals.set_defaults(run=measure_proposals)
    args = parser.parse_args()
    if getattr(args, "orders", 1) < 1:
        parser.error("--orders must be positive")
    args.run(args)


if __name__ == "__main__":
    main()
