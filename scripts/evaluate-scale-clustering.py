#!/usr/bin/env python3
"""Measure grouping, suggestions and outlier ranking of a generated library against its ground truth.

    python scripts/evaluate-scale-clustering.py DATA_DIR [--json OUT] [--no-regroup] [--keep WORK_DIR]

DATA_DIR is a library from ``scripts/scale-library.py --difficulty hard`` or ``--shapes`` (it holds
``truth.npz``, every face's real identity). The library itself is never changed: the database is copied
to a work folder, and the app's own code runs there in this process:

1. A full regroup (as „Jetzt neu ordnen“): person subgroups and the unnamed pool are rebuilt. Named
   faces must keep their person (an algorithm never overrides a human decision).
2. The „Pro Person“ scoring pass: which unnamed faces are proposed for which person.
3. The group suggestions of „Vorschläge“ („Einzelne Gruppen“).
4. „Unsicherste zuerst“: how high a person's wrongly confirmed faces rank among their outliers.

Every number compares with the truth: BCubed precision/recall of the unnamed groups, merges of
look-alikes, relatives and twins, proposal precision by cause of error, and outlier precision. The
synthetic vectors carry no personal data; the numbers guard behaviour, they do not predict accuracy on
real faces.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
from time import monotonic, perf_counter

import numpy as np

ROOT = Path(__file__).resolve().parents[1]


def bcubed(truth, labels):
    """BCubed precision, recall and F1 plus the share of faces outside their group's majority identity."""
    n = len(truth)
    if n == 0:
        return {"faces": 0}
    joint = Counter(zip(truth.tolist(), labels.tolist()))
    per_truth, per_label = Counter(truth.tolist()), Counter(labels.tolist())
    precision = sum(c * c / per_label[label] for (_, label), c in joint.items()) / n
    recall = sum(c * c / per_truth[ident] for (ident, _), c in joint.items()) / n
    majority = {}
    for (ident, label), count in joint.items():
        if count > majority.get(label, (0, None))[0]:
            majority[label] = (count, ident)
    false = sum(1 for ident, label in zip(truth.tolist(), labels.tolist()) if majority[label][1] != ident)
    return {
        "faces": n,
        "identities": len(per_truth),
        "groups": len(per_label),
        "singleton_groups": sum(1 for count in per_label.values() if count == 1),
        "bcubed_precision": round(precision, 4),
        "bcubed_recall": round(recall, 4),
        "bcubed_f1": round(2 * precision * recall / (precision + recall), 4) if precision + recall else 0.0,
        "false_assignment_rate": round(false / n, 4),
    }


class Truth:
    def __init__(self, path: Path):
        data = np.load(path)
        self.ident_of = dict(zip(data["face_id"].tolist(), data["ident"].tolist()))
        self.low_quality = set(data["face_id"][data["low_quality"]].tolist())
        self.mixed = set(data["face_id"][data["mixed"]].tolist())
        self.ident_person = data["ident_person"]  # identity -> person id (0 = stranger)
        self.lookalike_person = data["lookalike_person"]  # identity -> person it resembles (-1 = none)
        self.relatives = {}
        for first, second, _gap, twin in data["relatives"].tolist():
            kind = "twin" if twin else "relative"
            self.relatives[(int(first), int(second))] = self.relatives[(int(second), int(first))] = kind
        self.drift = set(data["drift_person"].tolist())
        self.duplicate_of = {}
        for first, second in data["duplicates"].tolist():
            self.duplicate_of[int(first)] = int(second)
            self.duplicate_of[int(second)] = int(first)
        self.merged = {(int(a), int(b)) for a, b in data["merged"].tolist()}

    def person(self, face_id: int) -> int:
        return int(self.ident_person[self.ident_of[face_id]])

    def is_person(self, face_id: int, person_id: int) -> bool:
        """Whether the face really shows the person (one identity under two names counts for both)."""
        truth = self.person(face_id)
        return truth == person_id or (truth > 0 and self.duplicate_of.get(truth) == person_id)

    def error_cause(self, face_id: int, person_id: int) -> str:
        """Why a face may be confused with a person it does not show."""
        ident = self.ident_of[face_id]
        truth = int(self.ident_person[ident])
        if truth > 0 and (truth, person_id) in self.relatives:
            return self.relatives[(truth, person_id)]
        if any(holder == person_id and other == truth for holder, other in self.merged):
            return "merged_into_person"
        if int(self.lookalike_person[ident]) == person_id:
            return "lookalike"
        if face_id in self.low_quality:
            return "low_quality"
        return "other_person" if truth > 0 else "stranger"


def copy_library(source: Path, work: Path) -> None:
    work.mkdir(parents=True, exist_ok=True)
    with (
        sqlite3.connect(f"file:{source / 'database.sqlite'}?mode=ro", uri=True) as src,
        sqlite3.connect(work / "database.sqlite") as dst,
    ):
        src.backup(dst)
    for name in ("ui-preferences.sqlite",):
        if (source / name).exists():
            shutil.copy2(source / name, work / name)


def face_rows(conn):
    return conn.execute(
        """SELECT face.id, face.cluster_id, cluster.person_id, face.review_status
           FROM face LEFT JOIN cluster ON cluster.id = face.cluster_id ORDER BY face.id"""
    ).fetchall()


def evaluate_pool(rows, truth: Truth) -> dict:
    pool = [
        (face_id, cluster_id)
        for face_id, cluster_id, person_id, status in rows
        if status == "active" and person_id is None and face_id in truth.ident_of
    ]
    if not pool:
        return {"faces": 0}
    ids = np.array([truth.ident_of[face_id] for face_id, _ in pool])
    labels = np.array([cluster_id if cluster_id is not None else -face_id for face_id, cluster_id in pool])
    result = bcubed(ids, labels)
    members = defaultdict(Counter)
    for (face_id, _), ident, label in zip(pool, ids.tolist(), labels.tolist()):
        members[label][ident] += 1
    # Merges that matter: a group holding two identities with at least two faces each, by cause.
    merges = Counter()
    for counts in members.values():
        strong = [ident for ident, count in counts.items() if count >= 2]
        for index, first in enumerate(strong):
            for second in strong[index + 1 :]:
                persons = (int(truth.ident_person[first]), int(truth.ident_person[second]))
                if persons[0] > 0 and persons[1] > 0 and persons in truth.relatives:
                    merges[truth.relatives[persons]] += 1
                elif int(truth.lookalike_person[first]) in persons or int(truth.lookalike_person[second]) in persons:
                    merges["lookalike"] += 1
                else:
                    merges["unrelated"] += 1
    largest = sorted(members.values(), key=lambda counts: -sum(counts.values()))[:5]
    result["merged_identity_pairs"] = dict(merges)
    result["largest_groups"] = [
        {"faces": sum(c.values()), "purity": round(max(c.values()) / sum(c.values()), 3)} for c in largest
    ]
    low = [index for index, (face_id, _) in enumerate(pool) if face_id in truth.low_quality]
    if low:
        purity = [members[labels[i]][ids[i]] / sum(members[labels[i]].values()) for i in low]
        result["low_quality_faces"] = len(low)
        result["low_quality_mean_group_purity"] = round(float(np.mean(purity)), 4)
    return result


def evaluate_proposals(snapshot, truth: Truth, rows, named_by_person) -> dict:
    proposals = [(person_id, proposal.face_id) for person_id, items in snapshot.proposals.items() for proposal in items]
    wrong = Counter()
    correct = 0
    for person_id, face_id in proposals:
        if truth.is_person(face_id, person_id):
            correct += 1
        else:
            wrong[truth.error_cause(face_id, person_id)] += 1
    # Recall: unnamed faces of a person who has named faces, proposed for that person.
    reachable = Counter()
    for face_id, _cluster, person_id, status in rows:
        if status == "active" and person_id is None and face_id in truth.ident_of:
            person = truth.person(face_id)
            if person > 0 and (
                named_by_person.get(person, 0) or named_by_person.get(truth.duplicate_of.get(person, -1), 0)
            ):
                reachable[person] += 1
    found = Counter(person_id for person_id, face_id in proposals if truth.is_person(face_id, person_id))
    # By how many named faces a person has: few references are the hard case.
    buckets = defaultdict(lambda: [0, 0])
    for person, count in reachable.items():
        named = named_by_person.get(person, 0)
        label = "1-3" if named <= 3 else "4-20" if named <= 20 else "21-200" if named <= 200 else ">200"
        buckets[label][0] += count
        buckets[label][1] += min(count, found.get(person, 0))
    return {
        "proposals": len(proposals),
        "correct": correct,
        "precision": round(correct / len(proposals), 4) if proposals else None,
        "wrong_by_cause": dict(wrong.most_common()),
        "reachable_faces": sum(reachable.values()),
        "recall": round(sum(min(c, found.get(p, 0)) for p, c in reachable.items()) / sum(reachable.values()), 4)
        if reachable
        else None,
        "recall_by_named_faces": {
            label: round(hit / total, 4) if total else None for label, (total, hit) in sorted(buckets.items())
        },
    }


def evaluate_outliers(snapshot, truth: Truth, rows) -> dict:
    """Wrongly confirmed faces per person and how many of them lead that person's outlier list."""
    wrong_faces = defaultdict(set)
    named_faces = Counter()
    for face_id, _cluster, person_id, status in rows:
        if status == "active" and person_id is not None and face_id in truth.ident_of:
            named_faces[person_id] += 1
            if not truth.is_person(face_id, person_id):
                wrong_faces[person_id].add(face_id)
    per_person, hits, total = [], 0, 0
    flagged_in_groups = 0
    merged_holders = {holder for holder, _other in truth.merged}
    split_found = 0
    for person_id, faces in sorted(wrong_faces.items()):
        if person_id in merged_holders:
            # Two people under one name: neither side is "the wrong one" for the app. It succeeds when a
            # flagged group holds mostly one of the two identities, whichever side that is.
            flagged = [
                [truth.ident_of[face] for face, _image in group.faces if face in truth.ident_of]
                for group in snapshot.foreign_groups.get(person_id, [])
            ]
            pure = any(len(ids) >= 3 and Counter(ids).most_common(1)[0][1] >= 0.8 * len(ids) for ids in flagged)
            split_found += pure
            per_person.append(
                {
                    "person_id": person_id,
                    "two_people_under_one_name": True,
                    "named_faces": named_faces[person_id],
                    "other_identity_faces": len(faces),
                    "split_flagged": bool(pure),
                    "flagged_groups": len(flagged),
                }
            )
            continue
        ranked = [item.face_id for item in (snapshot.outliers or {}).get(person_id, [])]
        top = ranked[: len(faces)]
        hit = sum(1 for face_id in top if face_id in faces)
        foreign = {face for group in snapshot.foreign_groups.get(person_id, []) for face, _image in group.faces}
        flagged_in_groups += len(foreign & faces)
        hits += hit
        total += len(faces)
        per_person.append(
            {
                "person_id": person_id,
                "named_faces": named_faces[person_id],
                "wrong_faces": len(faces),
                "wrong_in_top": hit,
                "precision_at_wrong": round(hit / len(faces), 3),
                "found_as_foreign_group": len(foreign & faces),
                "foreign_group_false_faces": len(foreign - faces),
            }
        )
    merged_total = sum(1 for person_id in wrong_faces if person_id in merged_holders)
    return {
        "persons_with_wrong_faces": len(wrong_faces) - merged_total,
        "wrong_faces": total,
        "two_people_under_one_name": merged_total,
        "two_people_split_flagged": split_found,
        "precision_at_wrong": round(hits / total, 4) if total else None,
        "wrong_faces_in_foreign_groups": flagged_in_groups,
        "persons": per_person,
    }


def evaluate_group_suggestions(conn, truth: Truth) -> dict:
    """The faces a group suggestion offers (its eligible faces, not the whole group) against the truth."""
    rows = conn.execute(
        """SELECT cluster_id, person_id, eligible_face_ids, proposal_kind FROM cluster_person_suggestion
           WHERE status = 'pending' AND eligible_face_ids IS NOT NULL"""
    ).fetchall()
    groups = {}
    for cluster_id, person_id, eligible, _kind in rows:
        faces = [face_id for face_id in json.loads(eligible) if face_id in truth.ident_of]
        if faces:
            groups[(cluster_id, person_id)] = [truth.is_person(face_id, person_id) for face_id in faces]
    if not groups:
        return {"suggested_groups": 0}
    faces = sum(len(v) for v in groups.values())
    return {
        "suggested_groups": len(groups),
        "groups_mostly_right": sum(1 for v in groups.values() if sum(v) * 2 > len(v)),
        "face_precision": round(sum(sum(v) for v in groups.values()) / faces, 4),
        "faces": faces,
    }


def evaluate_import(conn, truth: Truth, share: float, seed: int) -> dict:
    """New photos arriving: faces of held-back photos join the pool as an import assigns them.

    The faces of ``share`` of the photos with unnamed faces are held back; the rest is loaded into the
    same incremental index an import uses (``FaceClustering``), then the held-back faces are added photo
    by photo. A face that joins an existing group is right when that group's majority identity is its own.
    """
    from backend.db.schema import FACE_REVIEW_STATUS_ACTIVE
    from backend.models.clustering import FaceClustering
    from backend.services.capture_evidence import capture_evidence
    from backend.services.comparable_embeddings import comparable_embedding_condition
    from backend.services.face_geometry import face_boxes_overlap
    from backend.services.storage import get_clustering_profile

    rows = conn.execute(
        f"""
        SELECT f.id, f.embedding, f.cluster_id, f.image_id, f.bbox_x, f.bbox_y, f.bbox_w, f.bbox_h,
               i.content_hash, i.visual_hash, i.directory, i.captured_at, i.captured_at_utc, i.capture_time_source
        FROM face f JOIN cluster c ON c.id = f.cluster_id JOIN image i ON i.id = f.image_id
        WHERE c.person_id IS NULL AND f.review_status = ? AND length(f.embedding) = 2048
          AND {comparable_embedding_condition()}
        ORDER BY f.id""",
        (FACE_REVIEW_STATUS_ACTIVE,),
    ).fetchall()
    rows = [row for row in rows if row["id"] in truth.ident_of]
    images = sorted({row["image_id"] for row in rows})
    rng = np.random.default_rng(seed)
    held = set(rng.choice(images, size=max(1, int(len(images) * share)), replace=False).tolist())
    loaded = [row for row in rows if row["image_id"] not in held]
    arriving = sorted((row for row in rows if row["image_id"] in held), key=lambda row: (row["image_id"], row["id"]))

    def metadata(items):
        boxes = [tuple(row[key] for key in ("bbox_x", "bbox_y", "bbox_w", "bbox_h")) for row in items]
        return dict(
            capture_ids=[capture_evidence(row) for row in items],
            photo_ids=[row["image_id"] if face_boxes_overlap(box, box) else None for row, box in zip(items, boxes)],
            boxes=boxes,
        )

    clusterer = FaceClustering(capacity=len(rows) + 16)
    clusterer.load_existing(
        np.vstack([np.frombuffer(row["embedding"], dtype=np.float32) for row in loaded]),
        np.array([row["cluster_id"] for row in loaded]),
        **metadata(loaded),
    )
    majority = defaultdict(Counter)
    for row in loaded:
        majority[row["cluster_id"]][truth.ident_of[row["id"]]] += 1
    present = {truth.ident_of[row["id"]] for row in loaded}
    threshold = get_clustering_profile(conn)["neighbor_threshold"]
    started = perf_counter()
    outcome, wrong = Counter(), Counter()
    for image_id in sorted({row["image_id"] for row in arriving}):
        faces = [row for row in arriving if row["image_id"] == image_id]
        for row in faces:
            ids, _ = clusterer.add_and_assign(
                np.frombuffer(row["embedding"], dtype=np.float32)[None, :],
                threshold,
                allow_person_matches=False,
                **metadata([row]),
            )
            cluster_id, ident = int(ids[0]), truth.ident_of[row["id"]]
            if cluster_id in majority:
                if majority[cluster_id].most_common(1)[0][0] == ident:
                    outcome["joined_right_group"] += 1
                else:
                    outcome["joined_wrong_group"] += 1
                    other = majority[cluster_id].most_common(1)[0][0]
                    persons = (int(truth.ident_person[ident]), int(truth.ident_person[other]))
                    if persons[0] > 0 and persons[1] > 0 and persons in truth.relatives:
                        wrong[truth.relatives[persons]] += 1
                    elif int(truth.lookalike_person[ident]) in persons or int(truth.lookalike_person[other]) in persons:
                        wrong["lookalike"] += 1
                    elif row["id"] in truth.low_quality:
                        wrong["low_quality"] += 1
                    else:
                        wrong["unrelated"] += 1
            else:
                outcome["new_group_identity_known" if ident in present else "new_group_new_identity"] += 1
    total = sum(outcome.values())
    joined = outcome["joined_right_group"] + outcome["joined_wrong_group"]
    return {
        "held_back_photos": len(held),
        "arriving_faces": total,
        **dict(outcome),
        "join_precision": round(outcome["joined_right_group"] / joined, 4) if joined else None,
        "wrong_by_cause": dict(wrong.most_common()),
        "seconds": round(perf_counter() - started, 1),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("data_dir", type=Path)
    parser.add_argument("--json", type=Path, help="also write the result here")
    parser.add_argument("--no-regroup", action="store_true", help="score the stored grouping without regrouping first")
    parser.add_argument(
        "--import-share",
        type=float,
        default=0.1,
        help="share of photos held back and added like an import (0 skips that part)",
    )
    parser.add_argument("--keep", type=Path, help="work in this folder and keep it (default: a temporary folder)")
    args = parser.parse_args()
    source = args.data_dir.expanduser().resolve()
    if not (source / "truth.npz").is_file():
        raise SystemExit(f"{source} has no truth.npz; generate it with --difficulty hard or --shapes.")
    truth = Truth(source / "truth.npz")
    work = args.keep.expanduser().resolve() if args.keep else Path(tempfile.mkdtemp(prefix="evaluate-clustering-"))
    copy_library(source, work)
    os.environ["FACE_MANAGER_DATA_DIR"] = str(work)
    sys.path.insert(0, str(ROOT))
    from contextlib import closing
    from backend.db import schema

    schema.init_db(scan_sources=False)
    from backend.services import person_face_scoring as scoring
    from backend.services import person_suggestions
    from backend.services.library_epoch import get_library_epoch, invalidate_library_epoch
    from backend.services.reclustering import recluster_all_active_faces

    result = {"library": source.name, "manifest": json.loads((source / "scale-library.json").read_text())}
    result["manifest"].pop("special", None)
    timings = {}
    with closing(schema.get_conn()) as conn:
        before = {face_id: person_id for face_id, _c, person_id, status in face_rows(conn) if status == "active"}
    if not args.no_regroup:
        started = perf_counter()
        recluster_all_active_faces(scoped=False)
        timings["regroup_seconds"] = round(perf_counter() - started, 1)
    with closing(schema.get_conn()) as conn:
        rows = face_rows(conn)
    after = {face_id: person_id for face_id, _c, person_id, status in rows if status == "active"}
    changed = sum(
        1 for face_id, person_id in before.items() if person_id is not None and after.get(face_id) != person_id
    )
    result["named_faces_moved_by_regroup"] = changed
    result["pool"] = evaluate_pool(rows, truth)
    if args.import_share > 0:
        with closing(schema.get_conn()) as conn:
            result["import"] = evaluate_import(conn, truth, args.import_share, int(result["manifest"].get("seed", 0)))
    named_by_person = Counter(person_id for person_id in after.values() if person_id is not None)

    started = perf_counter()
    invalidate_library_epoch()
    with closing(schema.get_conn()) as conn:
        conn.execute("BEGIN")
        snapshot = scoring._compute(conn, lambda: True, scoring._generation(conn), get_library_epoch(), monotonic)
    scoring._complete(snapshot, lambda: True)
    timings["scoring_seconds"] = round(perf_counter() - started, 1)
    result["pro_person"] = evaluate_proposals(snapshot, truth, rows, named_by_person)
    result["outliers"] = evaluate_outliers(snapshot, truth, rows)

    started = perf_counter()
    person_suggestions.refresh_pending_person_suggestions()
    timings["group_suggestions_seconds"] = round(perf_counter() - started, 1)
    with closing(schema.get_conn()) as conn:
        result["group_suggestions"] = evaluate_group_suggestions(conn, truth)
    result["timings"] = timings
    text = json.dumps(result, indent=2, ensure_ascii=False)
    print(text)
    if args.json:
        args.json.write_text(text + "\n", encoding="utf-8")
    if not args.keep:
        shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
