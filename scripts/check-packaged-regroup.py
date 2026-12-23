#!/usr/bin/env python3
"""Exercise Ubuntu package startup, review, cancellation and restart on a disposable library."""

import argparse
from contextlib import closing, contextmanager
import json
import math
import os
from pathlib import Path
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time
from urllib.request import ProxyHandler, Request, build_opener


TESTED_FACE = 2
PRESERVED_ASSIGNMENTS = [(1, "Testperson A", "active"), (TESTED_FACE, "Testperson B", "active")]
LOOPBACK = build_opener(ProxyHandler({}))


def seed_library(data_dir):
    from PIL import Image

    from backend.db.schema import init_db
    from backend.models.embedding_space import CANONICAL_EMBEDDING_SPACE
    from backend.services.storage import CLUSTERING_RECIPE_VERSION

    init_db(recover=False, scan_sources=False)
    with closing(sqlite3.connect(data_dir / "database.sqlite")) as db, db:
        db.execute("INSERT INTO person(id, name) VALUES (1, 'Testperson A'), (2, 'Testperson B')")
        db.execute("INSERT INTO cluster(id, person_id) VALUES (1, 1), (2, NULL)")
        for face_id, degrees in enumerate((0, 30, 60, 61), start=1):
            photo = data_dir / f"synthetic-{face_id}.jpg"
            Image.new("RGB", (64, 64), (face_id * 45, 80, 120)).save(photo)
            location = (str(photo), str(data_dir), photo.name)
            db.execute(
                """INSERT INTO image(id, path, directory, filename, processed_at, raw_width, raw_height, exif_orientation)
                   VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP, 64, 64, 1)""",
                (face_id, *location),
            )
            db.execute(
                "INSERT INTO image_location(image_id, path, directory, filename) VALUES (?, ?, ?, ?)",
                (face_id, *location),
            )
            angle = math.radians(degrees)
            vector = struct.pack("<512f", math.cos(angle), math.sin(angle), *([0] * 510))
            db.execute(
                """INSERT INTO face(id, image_id, bbox_x, bbox_y, bbox_w, bbox_h, cluster_id,
                                    review_status, embedding, embedding_space)
                   VALUES (?, ?, 8, 8, 40, 40, ?, 'active', ?, ?)""",
                (face_id, face_id, 1 if face_id == 1 else 2, vector, CANONICAL_EMBEDDING_SPACE),
            )
        db.execute(
            "INSERT INTO face_assignment_metadata(face_id, provenance, trusted_person_id) VALUES (1, 'manual', 1)"
        )
        db.execute("INSERT INTO face_person_rejection(face_id, person_id) VALUES (3, 1)")
        db.execute("INSERT INTO face_pair_separation(first_face_id, second_face_id) VALUES (3, 4)")
        db.executemany(
            "INSERT OR REPLACE INTO app_settings(key, value) VALUES (?, ?)",
            [
                ("clustering_recipe", f"{CLUSTERING_RECIPE_VERSION - 1}:current"),
                ("automatic_update_checks", "0"),
            ],
        )
        version = db.execute("PRAGMA user_version").fetchone()[0]
    print(f"Synthetic older library seeded (schema {version}).", flush=True)


@contextmanager
def packaged_server():
    from backend.desktop_main import _start_server

    server, thread, port = _start_server("127.0.0.1")
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=20)
        if thread.is_alive():
            raise RuntimeError("The packaged backend did not shut down cleanly.")


def api(base, path, payload=None):
    if payload is None:
        request = Request(f"{base}/api/{path}")
    else:
        request = Request(
            f"{base}/api/{path}", json.dumps(payload).encode(), headers={"Content-Type": "application/json"}
        )
    with LOOPBACK.open(request, timeout=8) as response:
        return json.load(response)


def wait_for_recipe_task(base, expected_status):
    deadline = time.monotonic() + 60
    task = None
    while time.monotonic() < deadline:
        task = api(base, "autocluster-tasks")["task"]
        if task and task["reason"].startswith("clustering_recipe:"):
            if task["status"] == expected_status:
                return
            if task["status"] in {"completed", "failed", "cancelled"}:
                break
        time.sleep(0.1)
    raise RuntimeError(f"Expected recipe task to be {expected_status}; last task: {task}")


def verify_library(data_dir, phase):
    from backend.db.migrations import SCHEMA_VERSION
    from backend.services.storage import CLUSTERING_RECIPE_VERSION

    with closing(sqlite3.connect(data_dir / "database.sqlite")) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (SCHEMA_VERSION,), "Schema upgrade incomplete"
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",), "Library integrity check failed"
        assert not db.execute("PRAGMA foreign_key_check").fetchall(), "Foreign-key integrity check failed"
        marker = db.execute("SELECT value FROM app_settings WHERE key = 'clustering_recipe'").fetchone()
        assert marker == (f"{CLUSTERING_RECIPE_VERSION}:{phase}",), f"Unexpected recipe marker: {marker}"
        assignments = db.execute(
            """SELECT f.id, p.name, f.review_status FROM face f
               JOIN cluster c ON c.id = f.cluster_id JOIN person p ON p.id = c.person_id
               WHERE f.id IN (1, ?) ORDER BY f.id""",
            (TESTED_FACE,),
        ).fetchall()
        assert assignments == PRESERVED_ASSIGNMENTS, "A manual assignment was lost or changed"
        manual_references = db.execute(
            """SELECT face_id, provenance, trusted_person_id FROM face_assignment_metadata
               WHERE face_id IN (1, ?) ORDER BY face_id""",
            (TESTED_FACE,),
        ).fetchall()
        # A manual assignment does not mark the face as a trusted reference.
        assert manual_references == [(1, "manual", 1), (TESTED_FACE, "manual", None)], (
            f"The original or newly reviewed manual reference was changed: {manual_references}"
        )
        assert db.execute("SELECT face_id, person_id FROM face_person_rejection").fetchall() == [(3, 1)], (
            "The rejection was changed"
        )
        assert db.execute("SELECT first_face_id, second_face_id FROM face_pair_separation").fetchall() == [(3, 4)], (
            "The separation was changed"
        )
        assert db.execute("SELECT id FROM image ORDER BY id").fetchall() == [(1,), (2,), (3,), (4,)], (
            "The photo list was changed"
        )
        if phase == "current":
            groups = db.execute("SELECT cluster_id FROM face WHERE id IN (3, 4) ORDER BY id").fetchall()
            assert len(groups) == 2 and all(row[0] is not None for row in groups) and groups[0] != groups[1], (
                "The resumed regroup did not honor the separation"
            )
    return SCHEMA_VERSION


def cancel_during_review(data_dir):
    from backend.services import reclustering

    entered = threading.Event()
    proceed = threading.Event()
    plan = reclustering._plan_fresh_inbox_clusters

    def hold_pool_plan(target_rows, *args, **kwargs):
        # The real planner is called after reading the group snapshot, outside
        # the writer transaction. Park the snapshot containing the review face.
        if threading.current_thread().name.startswith("autocluster-repair-") and any(
            row["id"] == TESTED_FACE for row in target_rows
        ):
            entered.set()
            if not proceed.wait(timeout=30):
                raise TimeoutError("The test did not release the regroup planner.")
        return plan(target_rows, *args, **kwargs)

    reclustering._plan_fresh_inbox_clusters = hold_pool_plan
    try:
        with packaged_server() as base:
            try:
                assert entered.wait(timeout=30), "The packaged startup never reached regroup planning"
                task = api(base, "autocluster-tasks")["task"]
                assert task["reason"].startswith("clustering_recipe:") and task["status"] == "running", task
                assert task["processed_faces"] > 0, "Cancellation must happen after regroup has made progress"
                identity = api(base, "library-identity")["library_id"]
                result = api(
                    base,
                    "faces/batch",
                    {
                        "action": "assign_person",
                        "face_ids": [TESTED_FACE],
                        "person_name": "Testperson B",
                        "expected_library_id": identity,
                        "expected_faces": [
                            {
                                "id": TESTED_FACE,
                                "cluster_id": 2,
                                "review_status": "active",
                                "person_name": None,
                            }
                        ],
                    },
                )
                assert result["status"] == "ok", result
                after_review = api(base, "autocluster-tasks")["task"]
                assert after_review["id"] == task["id"] and after_review["status"] == "running", after_review
                cancelled = api(base, f"autocluster-tasks/{task['id']}/cancel", {})
                assert cancelled["task"]["status"] == "cancelling", cancelled
            finally:
                proceed.set()
            wait_for_recipe_task(base, "cancelled")
    finally:
        reclustering._plan_fresh_inbox_clusters = plan
    verify_library(data_dir, "pending")
    print("Review succeeded while regrouping; cancellation preserved the pending recipe and decisions.", flush=True)


def resume_library(data_dir):
    with packaged_server() as base:
        wait_for_recipe_task(base, "completed")
    version = verify_library(data_dir, "current")
    print(
        f"Fresh packaged process completed the regroup (schema {version}); "
        "assignments, rejections and separations survived.",
        flush=True,
    )


def run_phase(bundle, data_dir, function):
    env = {
        **os.environ,
        "FACE_MANAGER_DATA_DIR": str(data_dir),
        "FACE_MANAGER_PROJECT_ROOT": str(bundle),
        "PYWEBVIEW_GUI": "gtk",
    }
    # Match the installed launcher: the native loader needs these before
    # Python starts, including when a package is extracted instead of installed.
    libraries = sorted(str(path) for path in (bundle / "vendor/nvidia").glob("*/lib") if path.is_dir())
    if libraries:
        env["LD_LIBRARY_PATH"] = os.pathsep.join([*libraries, *filter(None, [env.get("LD_LIBRARY_PATH")])])
    bootstrap = """
from pathlib import Path
import runpy
import sys
script, bundle, data_dir, function = sys.argv[1:]
runpy.run_path(str(Path(bundle) / "launch.py"), run_name="face_manager_packaged_launch")
import backend
from backend.config import get_data_root
assert Path(backend.__file__).resolve().parent.parent == Path(bundle), "Backend came from outside the bundle"
assert get_data_root().resolve() == Path(data_dir).resolve(), "Backend did not select the synthetic library"
runpy.run_path(script)[function](Path(data_dir))
"""
    subprocess.run(
        [sys.executable, "-IB", "-c", bootstrap, str(Path(__file__).resolve()), str(bundle), str(data_dir), function],
        env=env,
        check=True,
        timeout=120,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--bundle",
        type=Path,
        default=Path("/opt/face-manager"),
        help="installed or extracted candidate package's opt/face-manager directory",
    )
    parser.add_argument(
        "--legacy-bundle",
        type=Path,
        help="previous package to create the schema; defaults to the candidate (recipe upgrade only)",
    )
    args = parser.parse_args()
    candidate = args.bundle.resolve()
    legacy = (args.legacy_bundle or candidate).resolve()
    for bundle in {legacy, candidate}:
        if not (bundle / "launch.py").is_file() or not (bundle / "vendor").is_dir():
            parser.error(f"{bundle} is not an Ubuntu Face Manager bundle")
    with tempfile.TemporaryDirectory(prefix="face-manager-packaged-regroup-") as directory:
        fixture = Path(directory)
        run_phase(legacy, fixture, "seed_library")
        run_phase(candidate, fixture, "cancel_during_review")
        run_phase(candidate, fixture, "resume_library")


if __name__ == "__main__":
    main()
