"""The unnamed pool's regroup is written in short compare-and-set chunks (#294-2).

Without interference the chunks reach exactly the grouping of the former
one-shot write. With interference every face a person, an import or another
writer touched between chunks keeps that state, and every committed chunk is
a valid grouping on its own.
"""

import random
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from backend.services import pool_regroup_writer as writer
from backend.services import reclustering, storage
from backend.services.cluster_identity import reuse_cluster_ids
from backend.services.pool_regroup_writer import PoolSnapshot, build_pool_write_plan, write_pool_plan

SCHEMA = """
CREATE TABLE person (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL);
CREATE TABLE cluster (id INTEGER PRIMARY KEY AUTOINCREMENT, label TEXT, person_id INTEGER);
CREATE TABLE image (id INTEGER PRIMARY KEY AUTOINCREMENT, path TEXT);
CREATE TABLE face (
    id INTEGER PRIMARY KEY AUTOINCREMENT, image_id INTEGER NOT NULL,
    bbox_x REAL, bbox_y REAL, bbox_w REAL, bbox_h REAL,
    cluster_id INTEGER, review_status TEXT NOT NULL DEFAULT 'active',
    embedding BLOB, embedding_space TEXT
);
CREATE INDEX idx_face_cluster ON face(cluster_id);
CREATE TABLE recluster_dirty_person (person_id INTEGER PRIMARY KEY);
CREATE TABLE app_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE face_pair_separation (
    first_face_id INTEGER NOT NULL, second_face_id INTEGER NOT NULL, PRIMARY KEY (first_face_id, second_face_id)
);
CREATE TABLE face_inbox_placement (
    face_id INTEGER PRIMARY KEY, excluded_cluster_id INTEGER, queued_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE face_action_state (
    id INTEGER PRIMARY KEY CHECK (id = 1), revision INTEGER NOT NULL DEFAULT 0, pause_watch INTEGER NOT NULL DEFAULT 0
);
INSERT INTO face_action_state(id) VALUES (1);
CREATE TABLE face_action_watch (face_id INTEGER PRIMARY KEY, revision INTEGER NOT NULL DEFAULT 0);
CREATE TRIGGER face_action_face_update AFTER UPDATE OF cluster_id, review_status ON face
WHEN OLD.cluster_id IS NOT NEW.cluster_id OR OLD.review_status IS NOT NEW.review_status
BEGIN
    UPDATE face_action_watch SET revision = revision + 1
    WHERE face_id = OLD.id AND (SELECT pause_watch FROM face_action_state WHERE id = 1) = 0;
END;
"""


def _connect(path):
    connection = sqlite3.connect(path, timeout=5)
    connection.row_factory = sqlite3.Row
    connection.isolation_level = None
    return connection


def _seed_pool(path, *, clusters=300, seed=7):
    """Old groups of 3–15 faces, one photo per face; returns ``{face: cluster}``."""
    rng = random.Random(seed)
    connection = _connect(path)
    connection.executescript(SCHEMA)
    connection.execute("BEGIN")
    source = {}
    face_id = 0
    for cluster_id in range(1, clusters + 1):
        connection.execute(
            "INSERT INTO cluster(id, label) VALUES (?, ?)", (cluster_id, "Urlaub" if cluster_id == 3 else None)
        )
        for _ in range(8 if cluster_id <= 2 else rng.randint(3, 15)):
            face_id += 1
            connection.execute("INSERT INTO image(id, path) VALUES (?, ?)", (face_id, f"/{face_id}.jpg"))
            connection.execute(
                "INSERT INTO face(id, image_id, bbox_x, bbox_y, bbox_w, bbox_h, cluster_id, embedding) "
                "VALUES (?, ?, 0, 0, 1, 1, ?, ?)",
                (face_id, face_id, cluster_id, np.zeros(4, dtype=np.float32).tobytes()),
            )
            source[face_id] = cluster_id
    connection.execute("INSERT INTO face_action_watch(face_id) SELECT id FROM face WHERE id % 5 = 0")
    connection.execute("INSERT INTO recluster_dirty_person VALUES (-1)")
    connection.execute("INSERT INTO face_inbox_placement(face_id) SELECT id FROM face WHERE id % 7 = 0")
    # Separated pairs inside old groups that the plans below keep together.
    connection.execute(
        "INSERT INTO face_pair_separation SELECT f.id, g.id FROM face f JOIN face g "
        "ON g.cluster_id = f.cluster_id AND g.id = f.id + 2 WHERE f.cluster_id % 9 = 4"
    )
    connection.execute("COMMIT")
    connection.close()
    return source


def _swap_plan(source):
    """Swap faces between kept groups: needs an evict step before reuse."""
    by_cluster = {}
    for face_id, cluster_id in source.items():
        by_cluster.setdefault(cluster_id, []).append(face_id)
    a, b = sorted(by_cluster[1]), sorted(by_cluster[2])
    labels = {face_id: 1000 + cluster_id for face_id, cluster_id in source.items()}
    # Two faces of group 1 join group 2 and one face of group 2 joins group 1; both keep their ids.
    for face_id in a[-2:]:
        labels[face_id] = 1002
    labels[b[0]] = 1001
    return labels


def _random_plan(source, seed=11):
    """Splits, merges, moves and singles; group 1/2 swap members."""
    rng = random.Random(seed)
    labels = _swap_plan(source)
    by_cluster = {}
    for face_id, cluster_id in source.items():
        by_cluster.setdefault(cluster_id, []).append(face_id)
    next_label = 5000
    for cluster_id in range(4, max(by_cluster) + 1):
        members = sorted(by_cluster[cluster_id])
        roll = rng.random()
        if roll < 0.25:  # split in halves
            for face_id in members[len(members) // 2 :]:
                labels[face_id] = next_label
            next_label += 1
        elif roll < 0.45 and cluster_id + 1 in by_cluster:  # merge into the next group
            for face_id in members:
                labels[face_id] = 1000 + cluster_id + 1
        elif roll < 0.6:  # scatter two faces to random groups
            for face_id in members[:2]:
                labels[face_id] = 1000 + rng.randint(4, max(by_cluster))
    face_ids = sorted(labels)
    without = [face_ids[-1]]  # one face without a usable vector becomes its own group
    face_ids = face_ids[:-1]
    return face_ids, [labels[face_id] for face_id in face_ids], without


def _relabelled(source, partition):
    sizes = {}
    for cluster_id in source.values():
        sizes[cluster_id] = sizes.get(cluster_id, 0) + 1
    return reuse_cluster_ids(partition, source, sizes)


def _grouping(connection):
    rows = connection.execute("SELECT id, cluster_id FROM face WHERE review_status = 'active'").fetchall()
    groups = {}
    for face_id, cluster_id in rows:
        groups.setdefault(cluster_id, set()).add(face_id)
    return {face_id: cluster_id for face_id, cluster_id in rows}, {frozenset(group) for group in groups.values()}


def _assert_valid_grouping(test, connection, source, planned, plan_faces):
    """Each unnamed group holds plan faces of one old group or of one planned group only."""
    old_groups, new_groups = {}, {}
    for face_id in plan_faces:
        old_groups.setdefault(source.get(face_id), set()).add(face_id)
        new_groups.setdefault(planned[face_id], set()).add(face_id)
    current = {}
    for face_id, cluster_id in connection.execute("""
        SELECT f.id, f.cluster_id FROM face f JOIN cluster c ON c.id = f.cluster_id
        WHERE c.person_id IS NULL AND f.review_status = 'active'
    """).fetchall():
        if face_id in plan_faces:
            current.setdefault(cluster_id, set()).add(face_id)
    for cluster_id, members in current.items():
        old = old_groups[source[next(iter(members))]]
        new = new_groups[planned[next(iter(members))]]
        test.assertTrue(members <= old or members <= new, f"group {cluster_id} mixes old and planned groups")


class PoolRegroupWriterTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def _copy(self, name):
        path = Path(self.temp.name) / name
        return path

    def _plan(self, source, partition):
        relabelled, reused = _relabelled(source, partition)
        labels = {face_id: source.get(face_id) for face_id in source}
        cluster_labels = {cluster_id: ("Urlaub" if cluster_id == 3 else None) for cluster_id in set(labels.values())}
        with _connect(self.path) as connection:
            revisions = dict(connection.execute("SELECT face_id, revision FROM face_action_watch").fetchall())
        snapshot = PoolSnapshot(source, cluster_labels, {k: v for k, v in revisions.items() if v})
        return relabelled, reused, build_pool_write_plan(relabelled, reused, snapshot)

    def _write_chunked(self, plan, *, max_faces=7, observe=lambda *_: None, **options):
        connection = _connect(self.path)
        try:
            return write_pool_plan(
                connection,
                plan,
                max_faces=max_faces,
                observe=observe,
                finish=lambda cur: reclustering._clear_dirty_recluster_person(cur, None),
                **options,
            )
        finally:
            connection.close()

    def test_chunked_write_equals_single_transaction(self):
        one_shot_path = self._copy("one-shot.sqlite")
        self.path = self._copy("chunked.sqlite")
        source = _seed_pool(one_shot_path)
        _seed_pool(self.path)
        partition = _random_plan(source)
        relabelled, reused, plan = self._plan(source, partition)
        self.assertGreater(len(reused), 100)
        self.assertIn(1, reused)
        self.assertIn(2, reused)
        steps = writer.plan_write_steps(plan, 7)
        self.assertIn("evict", {step.kind for step in steps})

        with _connect(one_shot_path) as connection:
            cur = connection.cursor()
            cur.execute("BEGIN IMMEDIATE")
            reclustering._write_recluster_group(
                cur,
                None,
                sorted(source),
                relabelled,
                history_watch_enabled=True,
                existing_cluster_ids=reused,
            )
            storage._delete_empty_clusters(cur)
            cur.execute("COMMIT")

        planned = dict(zip(plan.face_ids, plan.labels))
        commits = []

        def check_commit(phase, seconds):
            if phase == "write_transaction":
                commits.append(seconds)
                with _connect(self.path) as check:
                    _assert_valid_grouping(self, check, source, planned, set(planned))

        result = self._write_chunked(plan, observe=check_commit)
        self.assertTrue(result.completed)
        self.assertEqual(result.skipped, 0)
        self.assertEqual(result.written, len(source))
        self.assertEqual(len(commits), result.transactions)
        self.assertGreater(result.transactions, 300)
        with _connect(self.path) as connection:
            storage._delete_empty_clusters(connection.cursor())
        with _connect(one_shot_path) as expected, _connect(self.path) as actual:
            expected_faces, expected_groups = _grouping(expected)
            actual_faces, actual_groups = _grouping(actual)
            self.assertEqual(actual_groups, expected_groups)
            for face_id, cluster_id in expected_faces.items():
                if cluster_id in reused:
                    self.assertEqual(actual_faces[face_id], cluster_id)
            cluster_rows = "SELECT id, label, person_id FROM cluster WHERE id IN (SELECT value FROM json_each(?))"
            reused_json = str(sorted(reused))
            self.assertEqual(
                actual.execute(cluster_rows, (reused_json,)).fetchall(),
                expected.execute(cluster_rows, (reused_json,)).fetchall(),
            )
            count = "SELECT COUNT(*) FROM cluster"
            self.assertEqual(actual.execute(count).fetchone()[0], expected.execute(count).fetchone()[0])
            self.assertEqual(actual.execute("SELECT label FROM cluster WHERE id = 3").fetchone()[0], "Urlaub")
            for connection in (expected, actual):
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM face_inbox_placement").fetchone()[0], 0)
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM recluster_dirty_person").fetchone()[0], 0)
                # The rebuild itself is not a person's action.
                self.assertEqual(connection.execute("SELECT MAX(revision) FROM face_action_watch").fetchone()[0], 0)

    def test_interleaved_user_writes_win(self):
        self.path = self._copy("pool.sqlite")
        source = _seed_pool(self.path, clusters=40)
        with _connect(self.path) as connection:
            connection.execute("INSERT OR IGNORE INTO face_action_watch(face_id) VALUES (13)")
        relabelled, reused, plan = self._plan(source, _random_plan(source, seed=3))
        planned = dict(zip(plan.face_ids, plan.labels))
        by_cluster = {}
        for face_id, cluster_id in source.items():
            by_cluster.setdefault(cluster_id, []).append(face_id)
        # Faces of groups the plan writes late (the swap of kept groups 1 and 2).
        a, b = sorted(by_cluster[1]), sorted(by_cluster[2])
        assigned, moved, archived, separated = a[0], a[1], b[1], b[2]
        labelled_group = 2
        revised = b[4]
        user_state = {}
        steps = 0

        def interleave(phase, _seconds):
            nonlocal steps
            if phase != "write_transaction":
                return
            steps += 1
            if steps != 3:
                with _connect(self.path) as check:
                    plan_faces = set(planned) - {assigned, moved, archived, separated, revised} - user_faces(check)
                    _assert_valid_grouping(self, check, source, planned, plan_faces)
                return
            with _connect(self.path) as user:
                user.execute("BEGIN IMMEDIATE")
                user.execute("INSERT INTO person(id, name) VALUES (1, 'Anna')")
                user.execute("INSERT INTO cluster(id, person_id) VALUES (900, 1)")
                user.execute("UPDATE face SET cluster_id = 900 WHERE id = ?", (assigned,))
                user.execute("INSERT INTO cluster(id) VALUES (901)")
                user.execute("UPDATE face SET cluster_id = 901 WHERE id = ?", (moved,))
                user.execute("UPDATE face SET review_status = 'unknown_person' WHERE id = ?", (archived,))
                user.execute("INSERT INTO face_pair_separation VALUES (?, ?)", (separated, b[3]))
                user.execute("INSERT INTO cluster(id) VALUES (902)")
                user.execute("UPDATE face SET cluster_id = 902 WHERE id = ?", (separated,))
                user.execute("UPDATE cluster SET label = 'Schule' WHERE id = ?", (labelled_group,))
                # A recorded action on a face (e.g. a rejection) bumps its watch revision.
                user.execute("UPDATE face_action_watch SET revision = revision + 1 WHERE face_id = ?", (revised,))
                # An import places a new face into a kept group.
                user.execute("INSERT INTO image(id, path) VALUES (9999, '/new.jpg')")
                user.execute("INSERT INTO face(id, image_id, cluster_id) VALUES (9999, 9999, 1)")
                user.execute("COMMIT")
                user_state.update(
                    dict(
                        user.execute(
                            "SELECT id, cluster_id FROM face WHERE id IN (?, ?, ?, ?, ?, 9999)",
                            (assigned, moved, archived, separated, revised),
                        ).fetchall()
                    )
                )

        def user_faces(check):
            return {row[0] for row in check.execute("SELECT id FROM face WHERE cluster_id = ?", (labelled_group,))}

        result = self._write_chunked(plan, observe=interleave)
        self.assertTrue(result.completed)
        self.assertGreater(result.skipped, 0)
        with _connect(self.path) as check:
            faces = dict(check.execute("SELECT id, cluster_id FROM face").fetchall())
            self.assertEqual({face_id: faces[face_id] for face_id in user_state}, user_state)
            self.assertEqual(
                check.execute("SELECT review_status FROM face WHERE id = ?", (archived,)).fetchone()[0],
                "unknown_person",
            )
            self.assertEqual(
                check.execute("SELECT label FROM cluster WHERE id = ?", (labelled_group,)).fetchone()[0], "Schule"
            )
            self.assertNotEqual(faces[separated], faces[b[3]])
            # The labelled group kept the faces the plan had not moved yet.
            self.assertTrue(user_faces(check) & set(b))
            # Everything not touched by anybody else follows the plan.
            isolated = {row[0] for row in check.execute("SELECT second_face_id FROM face_pair_separation")}
            untouched = [
                face_id
                for face_id in planned
                if face_id not in user_state
                and source[face_id] != labelled_group
                and planned[face_id] != labelled_group
                and face_id not in isolated
            ]
            planned_groups = {}
            for face_id in untouched:
                planned_groups.setdefault(planned[face_id], set()).add(faces[face_id])
            self.assertTrue(all(len(clusters) == 1 for clusters in planned_groups.values()))

    def test_cancel_between_steps_keeps_marker_and_resume_finishes(self):
        self.path = self._copy("pool.sqlite")
        source = _seed_pool(self.path, clusters=30)
        _, _, plan = self._plan(source, _random_plan(source, seed=5))
        cancel = threading.Event()
        steps = []

        def stop_after_two(phase, _seconds):
            if phase == "write_transaction":
                steps.append(phase)
                if len(steps) == 2:
                    cancel.set()

        result = self._write_chunked(plan, observe=stop_after_two, cancel_token=cancel)
        self.assertFalse(result.completed)
        self.assertEqual(result.transactions, 2)
        with _connect(self.path) as check:
            self.assertEqual(check.execute("SELECT person_id FROM recluster_dirty_person").fetchall()[0][0], -1)
            # A cancelled run is a valid intermediate state.
            _assert_valid_grouping(self, check, source, dict(zip(plan.face_ids, plan.labels)), set(plan.face_ids))

        # The next run plans from the partial state and finishes it.
        with _connect(self.path) as connection:
            current = dict(connection.execute("SELECT id, cluster_id FROM face").fetchall())
            labels = dict(connection.execute("SELECT id, label FROM cluster").fetchall())
        relabelled, reused = _relabelled(current, (plan.face_ids, plan.labels, ()))
        resumed = build_pool_write_plan(relabelled, reused, PoolSnapshot(current, labels, {}))
        self.assertTrue(self._write_chunked(resumed).completed)
        with _connect(self.path) as check:
            self.assertEqual(check.execute("SELECT COUNT(*) FROM recluster_dirty_person").fetchone()[0], 0)
            faces = dict(check.execute("SELECT id, cluster_id FROM face").fetchall())
            isolated = {row[0] for row in check.execute("SELECT second_face_id FROM face_pair_separation")}
        groups = {}
        for face_id, label in zip(plan.face_ids, plan.labels):
            if face_id not in isolated:  # a separation keeps it out of the planned group
                groups.setdefault(label, set()).add(faces[face_id])
        self.assertTrue(all(len(clusters) == 1 for clusters in groups.values()))

    def test_cancel_at_writer_admission_does_not_commit_new_transaction(self):
        for cancel_during_cleanup in (False, True):
            with self.subTest(cancel_during_cleanup=cancel_during_cleanup):
                self.path = self._copy(f"admission-{cancel_during_cleanup}.sqlite")
                source = _seed_pool(self.path, clusters=30)
                _, _, plan = self._plan(source, _random_plan(source, seed=5))
                cancel = threading.Event()
                completed_chunks = 0

                def observe(phase, _seconds):
                    nonlocal completed_chunks
                    if phase == "writer_wait" and not cancel_during_cleanup:
                        cancel.set()
                    if phase == "write_transaction":
                        completed_chunks += 1

                def trace(statement):
                    if statement == "BEGIN IMMEDIATE" and cancel_during_cleanup and completed_chunks:
                        cancel.set()

                connection = _connect(self.path)
                try:
                    connection.set_trace_callback(trace)
                    result = write_pool_plan(
                        connection,
                        plan,
                        max_faces=10_000,
                        cancel_token=cancel,
                        observe=observe,
                        finish=lambda cur: reclustering._clear_dirty_recluster_person(cur, None),
                    )
                    self.assertFalse(connection.in_transaction)
                    self.assertFalse(result.completed)
                    self.assertEqual(result.transactions, int(cancel_during_cleanup))
                    self.assertEqual(
                        connection.execute("SELECT person_id FROM recluster_dirty_person").fetchone()[0], -1
                    )
                    current = dict(connection.execute("SELECT id, cluster_id FROM face").fetchall())
                    self.assertEqual(current != source, cancel_during_cleanup)
                finally:
                    connection.close()

    def test_waits_for_quiet_writer_without_counting_as_busy_and_gives_up_when_stale(self):
        self.path = self._copy("pool.sqlite")
        source = _seed_pool(self.path, clusters=10)
        _, _, plan = self._plan(source, _random_plan(source, seed=5))
        now = [0.0]
        events = []

        class Activity:
            def writing(self, active):
                events.append(("writing", active))

            def checkpoint(self, **_options):
                events.append(("checkpoint",))

        def wait(seconds):
            now[0] += seconds

        result = self._write_chunked(
            plan,
            may_write=lambda: False,
            activity=Activity(),
            clock=lambda: now[0],
            wait=wait,
        )
        self.assertTrue(result.stalled)
        self.assertFalse(result.completed)
        self.assertEqual(result.transactions, 0)
        self.assertNotIn(("writing", True), events)
        self.assertIn(("checkpoint",), events)
        self.assertGreaterEqual(now[0], writer.MAX_WRITE_STALL_SECONDS)

        events.clear()
        allowed = iter([False, False, True])
        result = self._write_chunked(
            plan,
            may_write=lambda: next(allowed, True),
            activity=Activity(),
            clock=lambda: now[0],
            wait=wait,
        )
        self.assertTrue(result.completed)
        self.assertEqual(events[:3], [("writing", False), ("checkpoint",), ("writing", False)])
        self.assertIn(("writing", True), events)
        self.assertEqual(events[-1], ("writing", False))

    def test_commit_events_are_throttled(self):
        self.path = self._copy("pool.sqlite")
        source = _seed_pool(self.path, clusters=30)
        _, _, plan = self._plan(source, _random_plan(source, seed=5))
        now = [0.0]
        events = []

        def observe(phase, _seconds):
            if phase == "write_transaction":
                now[0] += 1.0  # one second per chunk

        result = self._write_chunked(plan, observe=observe, commit_callback=events.append, clock=lambda: now[0])
        self.assertTrue(result.completed)
        self.assertLessEqual(len(events), result.transactions // 5 + 2)
        self.assertEqual(events[-1], result.written)


class PoolRegroupThroughReclusteringTest(unittest.TestCase):
    """The pool branch of ``recluster_all_active_faces`` writes in chunks."""

    @staticmethod
    def _embedding(angle):
        vector = np.zeros(512, dtype=np.float32)
        vector[0], vector[1] = np.cos(np.deg2rad(angle)), np.sin(np.deg2rad(angle))
        return vector.tobytes()

    def test_scoped_pool_run_writes_in_chunks_and_keeps_marker_when_cancelled(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "database.sqlite"
            connection = _connect(path)
            connection.executescript(SCHEMA)
            for face_id in range(1, 41):
                connection.execute("INSERT INTO cluster(id) VALUES (?)", (face_id,))
                connection.execute("INSERT INTO image(id, path) VALUES (?, ?)", (face_id, f"/{face_id}.jpg"))
                connection.execute(
                    "INSERT INTO face(id, image_id, bbox_x, bbox_y, bbox_w, bbox_h, cluster_id, embedding) "
                    "VALUES (?, ?, 0, 0, 1, 1, ?, ?)",
                    (face_id, face_id, face_id, self._embedding(face_id % 2 * 90)),
                )
            connection.execute("INSERT INTO recluster_dirty_person VALUES (-1)")
            connection.close()
            cancel = threading.Event()
            transactions = []

            def observe(phase, seconds):
                if phase == "write_transaction":
                    transactions.append(seconds)
                    if len(transactions) == 2:
                        cancel.set()

            def plan(rows, *_args, **_kwargs):
                ids = [row["id"] for row in rows]
                return ids, [face_id % 2 for face_id in ids], []

            options = dict(scoped=True, observe=observe, cancel_token=cancel)
            with (
                patch.object(storage, "get_conn", lambda: _connect(path)),
                patch.object(reclustering, "get_conn", lambda: _connect(path)),
                patch.object(reclustering, "_plan_fresh_inbox_clusters", side_effect=plan),
                patch.object(writer, "WRITE_CHUNK_FACES", 5),
            ):
                self.assertEqual(reclustering.recluster_all_active_faces(**options), 10)
                with _connect(path) as check:
                    self.assertEqual(check.execute("SELECT person_id FROM recluster_dirty_person").fetchone()[0], -1)
                cancel.clear()
                transactions.clear()
                self.assertEqual(reclustering.recluster_all_active_faces(scoped=True, observe=lambda *_: None), 40)
            with _connect(path) as check:
                self.assertEqual(check.execute("SELECT COUNT(*) FROM recluster_dirty_person").fetchone()[0], 0)
                self.assertEqual(check.execute("SELECT COUNT(DISTINCT cluster_id) FROM face").fetchone()[0], 2)
                self.assertEqual(check.execute("SELECT COUNT(*) FROM cluster").fetchone()[0], 2)


if __name__ == "__main__":
    unittest.main()
