"""Guarantees that keep interactive work unblocked during reclustering.

Background clustering is a low-priority optimisation. These tests pin the two
properties that let us run it without any interactive lock: a background pass
never overwrites a change the user made meanwhile (compare-and-set), and it can
be stopped at a group boundary without leaving a partial state behind.
"""

from contextlib import contextmanager
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

from backend.services import reclustering
from backend.services import storage


SCHEMA = """
CREATE TABLE person (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL
);
CREATE TABLE cluster (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    label TEXT,
    person_id INTEGER
);
CREATE TABLE image (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT
);
CREATE TABLE face (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    image_id INTEGER NOT NULL,
    bbox_x REAL, bbox_y REAL, bbox_w REAL, bbox_h REAL,
    cluster_id INTEGER,
    review_status TEXT NOT NULL DEFAULT 'active',
    embedding BLOB,
    embedding_space TEXT
);
CREATE TABLE recluster_dirty_person (
    person_id INTEGER PRIMARY KEY
);
CREATE TABLE app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class _VariableLimitedCursor:
    """Emulate the conservative SQLite parameter limit used in production."""

    def __init__(self, cursor, limit=999):
        self._cursor = cursor
        self._limit = limit

    def execute(self, statement, parameters=()):
        if len(parameters) > self._limit:
            raise sqlite3.OperationalError("too many SQL variables")
        self._cursor.execute(statement, parameters)
        return self

    def executemany(self, statement, parameters):
        self._cursor.executemany(statement, parameters)
        return self

    def __getattr__(self, name):
        return getattr(self._cursor, name)


class _VariableLimitedConnection:
    def __init__(self, connection):
        self._connection = connection

    @property
    def isolation_level(self):
        return self._connection.isolation_level

    @isolation_level.setter
    def isolation_level(self, value):
        self._connection.isolation_level = value

    def cursor(self):
        return _VariableLimitedCursor(self._connection.cursor())

    def execute(self, statement, parameters=()):
        return self.cursor().execute(statement, parameters)

    def close(self):
        self._connection.close()


class ReclusterConcurrencyTest(unittest.TestCase):
    @staticmethod
    def _angle_embedding(angle_degrees: float) -> bytes:
        angle = np.deg2rad(angle_degrees)
        vector = np.zeros(512, dtype=np.float32)
        vector[0] = np.cos(angle)
        vector[1] = np.sin(angle)
        return vector.tobytes()

    def _make_connection(self, db_path):
        connection = sqlite3.connect(db_path)
        connection.row_factory = sqlite3.Row
        return connection

    def _seed(self, db_path, *, persons=(), faces=()):
        conn = self._make_connection(db_path)
        conn.executescript(SCHEMA)
        for name in persons:
            conn.execute("INSERT INTO person(name) VALUES (?)", (name,))
        for cluster_id, person_id in {(c, p) for _, c, p, _ in faces if c is not None}:
            conn.execute(
                "INSERT OR IGNORE INTO cluster(id, label, person_id) VALUES (?, NULL, ?)",
                (cluster_id, person_id),
            )
        for index, (face_id, cluster_id, _person_id, angle) in enumerate(faces, start=1):
            conn.execute("INSERT INTO image(id, path) VALUES (?, ?)", (index, f"/i{index}.jpg"))
            conn.execute(
                """
                INSERT INTO face(
                    id, image_id, bbox_x, bbox_y, bbox_w, bbox_h,
                    cluster_id, review_status, embedding
                ) VALUES (?, ?, 0, 0, 1, 1, ?, 'active', ?)
                """,
                (face_id, index, cluster_id, self._angle_embedding(angle)),
            )
        conn.commit()
        conn.close()

    def test_background_pass_does_not_overwrite_a_concurrent_assignment(self):
        """Compare-and-set: a face the user claimed meanwhile stays claimed.

        This is what replaces the old interactive lock — instead of forbidding
        the write, the background pass simply loses the race for that face.
        """
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "database.sqlite"
            self._seed(
                db_path,
                persons=["Anna"],
                faces=[(1, None, None, 0), (2, None, None, 2)],
            )

            conn = self._make_connection(db_path)
            cur = conn.cursor()
            # The user assigned face 1 to a person while the pass was computing.
            cur.execute("INSERT INTO cluster(id, label, person_id) VALUES (99, NULL, 1)")
            cur.execute("UPDATE face SET cluster_id = 99 WHERE id = 1")

            # The pass now tries to claim both faces for its own fresh cluster.
            cur.execute("INSERT INTO cluster(id, label, person_id) VALUES (50, NULL, NULL)")
            claimed = storage._assign_faces_to_cluster(cur, [1, 2], 50, only_unclaimed=True)
            conn.commit()

            rows = dict(
                (row["id"], row["cluster_id"]) for row in conn.execute("SELECT id, cluster_id FROM face").fetchall()
            )
            conn.close()

            self.assertEqual(claimed, 1, "only the still-unassigned face may be claimed")
            self.assertEqual(rows[1], 99, "the user's assignment must survive")
            self.assertEqual(rows[2], 50)

    def test_pool_planning_releases_writer_and_skips_a_manual_assignment(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "database.sqlite"
            self._seed(db_path, persons=["Anna"], faces=[(1, 10, None, 0), (2, 10, None, 2)])
            writer = self._make_connection(db_path)
            writer.execute("PRAGMA journal_mode = WAL")
            writer.execute("PRAGMA busy_timeout = 300")
            writer.execute("INSERT INTO recluster_dirty_person VALUES (-1)")
            writer.commit()
            planning = threading.Event()
            allow_plan = threading.Event()
            attempts = []
            outcome = []
            replacement = self._angle_embedding(95)
            original_plan = storage._plan_fresh_inbox_clusters

            def plan(rows, *args, **kwargs):
                attempts.append([(row["id"], row["embedding"]) for row in rows])
                if len(attempts) == 1:
                    planning.set()
                    if not allow_plan.wait(timeout=5):
                        raise RuntimeError("The test did not release the group planner")
                return original_plan(rows, *args, **kwargs)

            def run():
                try:
                    outcome.append(reclustering.recluster_all_active_faces(scoped=True))
                except BaseException as error:
                    outcome.append(error)

            with (
                patch.object(storage, "get_conn", lambda: self._make_connection(db_path)),
                patch.object(reclustering, "get_conn", lambda: self._make_connection(db_path)),
                patch.object(storage, "_plan_fresh_inbox_clusters", side_effect=plan),
                patch.object(reclustering, "_plan_fresh_inbox_clusters", side_effect=plan),
            ):
                worker = threading.Thread(target=run)
                worker.start()
                try:
                    self.assertTrue(planning.wait(timeout=5))
                    writer.execute("BEGIN IMMEDIATE")
                    writer.execute("INSERT INTO cluster(id, person_id) VALUES (99, 1)")
                    writer.execute("UPDATE face SET cluster_id = 99 WHERE id = 1")
                    writer.execute("UPDATE face SET embedding = ? WHERE id = 2", (replacement,))
                    storage.mark_persons_dirty_for_recluster(writer, [1])
                    writer.commit()
                finally:
                    allow_plan.set()
                    worker.join(timeout=5)
                    writer.close()
            self.assertFalse(worker.is_alive())
            self.assertEqual(outcome, [1])
            # The pool is planned once; the chunk skips the face the user assigned meanwhile.
            self.assertEqual([[face_id for face_id, _ in batch] for batch in attempts], [[1, 2]])
            with self._make_connection(db_path) as check:
                self.assertEqual(dict(check.execute("SELECT id, cluster_id FROM face"))[1], 99)
                self.assertEqual([row[0] for row in check.execute("SELECT person_id FROM recluster_dirty_person")], [1])

    def test_waiting_group_plans_only_once_after_five_assignments(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "database.sqlite"
            self._seed(db_path, persons=["Anna"], faces=[(face_id, None, None, 0) for face_id in range(1, 7)])
            permits = []
            in_slot = False
            planned_faces = []

            @contextmanager
            def work_slot():
                nonlocal in_slot
                writer = self._make_connection(db_path)
                try:
                    writer.execute("PRAGMA busy_timeout = 100")
                    if not permits:
                        with writer:
                            writer.execute("INSERT INTO cluster(id, person_id) VALUES (99, 1)")
                        for face_id in range(1, 6):
                            with writer:
                                writer.execute("UPDATE face SET cluster_id = 99 WHERE id = ?", (face_id,))
                                storage.mark_persons_dirty_for_recluster(writer, [1])
                    writer.execute("BEGIN IMMEDIATE")
                    writer.rollback()
                finally:
                    writer.close()
                in_slot = bool(permits)
                permits.append(in_slot)
                try:
                    yield in_slot
                finally:
                    in_slot = False

            original_plan = storage._plan_fresh_inbox_clusters

            def check_slot(rows, *args, **kwargs):
                self.assertTrue(in_slot)
                planned_faces.append([row["id"] for row in rows])
                return original_plan(rows, *args, **kwargs)

            def check_commit(*_):
                self.assertFalse(in_slot)

            with (
                patch.object(storage, "get_conn", lambda: self._make_connection(db_path)),
                patch.object(reclustering, "get_conn", lambda: self._make_connection(db_path)),
                patch.object(storage, "_plan_fresh_inbox_clusters", side_effect=check_slot),
                patch.object(reclustering, "_plan_fresh_inbox_clusters", side_effect=check_slot),
            ):
                self.assertEqual(
                    reclustering.recluster_all_active_faces(
                        work_slot=work_slot,
                        commit_callback=check_commit,
                    ),
                    1,
                )
            self.assertEqual(permits, [False, True, True])
            self.assertEqual(planned_faces, [[6]])
            with self._make_connection(db_path) as check:
                self.assertEqual(check.execute("SELECT COUNT(*) FROM face WHERE cluster_id = 99").fetchone()[0], 5)
                self.assertEqual([row[0] for row in check.execute("SELECT person_id FROM recluster_dirty_person")], [1])

    def test_review_suggestion_planning_retries_and_keeps_concurrent_dismissal(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "database.sqlite"
            self._seed(db_path, faces=[(1, 10, None, 0), (2, 10, None, 2), (3, None, None, 1)])
            with self._make_connection(db_path) as setup:
                setup.execute("PRAGMA journal_mode = WAL")
                setup.execute("UPDATE face SET review_status = 'unknown_person' WHERE id = 3")
                setup.execute("""
                    CREATE TABLE cluster_review_suggestion (
                        cluster_id INTEGER PRIMARY KEY,
                        review_status TEXT NOT NULL, confidence REAL, best_distance REAL,
                        support_count INTEGER, face_count INTEGER, support_ratio REAL,
                        status TEXT NOT NULL, updated_at TEXT DEFAULT CURRENT_TIMESTAMP
                    )
                """)

            result_counts = []
            original_plan = storage._plan_review_suggestions

            def dismiss_after_scoring(inputs, check_cancelled):
                planned = original_plan(inputs, check_cancelled)
                result_counts.append(len(planned))
                if len(result_counts) == 1:
                    self.assertEqual(len(planned), 1)
                    with self._make_connection(db_path) as writer:
                        writer.execute("PRAGMA busy_timeout = 100")
                        writer.execute("BEGIN IMMEDIATE")
                        writer.execute(
                            """
                            INSERT INTO cluster_review_suggestion (
                                cluster_id, review_status, status
                            ) VALUES (?, 'unknown_person', 'dismissed')
                        """,
                            (planned[0][0],),
                        )
                return planned

            with (
                patch.object(storage, "get_conn", lambda: self._make_connection(db_path)),
                patch.object(reclustering, "get_conn", lambda: self._make_connection(db_path)),
                patch.object(storage, "_plan_review_suggestions", side_effect=dismiss_after_scoring),
                patch.object(reclustering, "_plan_review_suggestions", side_effect=dismiss_after_scoring),
            ):
                self.assertEqual(reclustering.recluster_all_active_faces(), 2)

            self.assertEqual(result_counts, [1, 0])
            with self._make_connection(db_path) as check:
                self.assertEqual(
                    [row[0] for row in check.execute("SELECT status FROM cluster_review_suggestion")], ["dismissed"]
                )

    def test_legacy_repair_retries_after_an_inbox_candidate_is_named(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "database.sqlite"
            self._seed(db_path, persons=["Anna"], faces=[(1, None, None, 0), (2, 10, None, 2)])
            with self._make_connection(db_path) as setup:
                setup.execute("PRAGMA journal_mode = WAL")

            attempts = []
            original_plan = storage._plan_incremental_inbox_clusters

            def name_candidate_during_scoring(targets, candidates, profile, progress):
                plan, existing = original_plan(targets, candidates, profile, progress)
                attempts.append(existing)
                if len(attempts) == 1:
                    self.assertEqual(list(plan[1]), [10])
                    with self._make_connection(db_path) as writer:
                        writer.execute("PRAGMA busy_timeout = 100")
                        writer.execute("BEGIN IMMEDIATE")
                        writer.execute("UPDATE cluster SET person_id = 1 WHERE id = 10")
                return plan, existing

            with (
                patch.object(storage, "get_conn", lambda: self._make_connection(db_path)),
                patch.object(reclustering, "get_conn", lambda: self._make_connection(db_path)),
                patch.object(storage, "_plan_incremental_inbox_clusters", side_effect=name_candidate_during_scoring),
                patch.object(
                    reclustering, "_plan_incremental_inbox_clusters", side_effect=name_candidate_during_scoring
                ),
            ):
                self.assertEqual(reclustering.repair_active_inbox_faces(), 1)

            self.assertEqual(attempts, [[10], []])
            with self._make_connection(db_path) as check:
                self.assertEqual(
                    dict(
                        check.execute("""
                    SELECT f.id, c.person_id FROM face f JOIN cluster c ON c.id = f.cluster_id
                """)
                    ),
                    {1: None, 2: 1},
                )

    def test_unrelated_write_reuses_an_identical_group_plan(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "database.sqlite"
            self._seed(db_path, faces=[(1, 10, None, 0), (2, 10, None, 2)])
            attempts = 0
            original_plan = storage._plan_fresh_inbox_clusters

            def write_during_plan(rows, *args, **kwargs):
                nonlocal attempts
                attempts += 1
                with self._make_connection(db_path) as writer:
                    writer.execute("INSERT INTO app_settings(key, value) VALUES ('ui_test', 'dark')")
                return original_plan(rows, *args, **kwargs)

            with (
                patch.object(storage, "get_conn", lambda: self._make_connection(db_path)),
                patch.object(reclustering, "get_conn", lambda: self._make_connection(db_path)),
                patch.object(storage, "_plan_fresh_inbox_clusters", side_effect=write_during_plan),
                patch.object(reclustering, "_plan_fresh_inbox_clusters", side_effect=write_during_plan),
            ):
                self.assertEqual(reclustering.recluster_all_active_faces(), 2)

            self.assertEqual(attempts, 1)

    def _run_with_sustained_person_conflict(self, db_path, **options):
        attempts = 0

        def plan(rows, *_, **__):
            nonlocal attempts
            attempts += 1
            with self._make_connection(db_path) as writer:
                writer.execute("UPDATE face SET embedding = ? WHERE id = 1", (self._angle_embedding(attempts * 20),))
            return [row["id"] for row in rows], [0] * len(rows), []

        with (
            patch.object(storage, "get_conn", lambda: self._make_connection(db_path)),
            patch.object(reclustering, "get_conn", lambda: self._make_connection(db_path)),
            patch.object(storage, "_plan_fresh_inbox_clusters", side_effect=plan),
            patch.object(reclustering, "_plan_fresh_inbox_clusters", side_effect=plan),
        ):
            result = reclustering.recluster_all_active_faces(**options)
        return attempts, result

    def test_sustained_person_group_conflict_keeps_marker_and_raises_for_a_manual_run(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "database.sqlite"
            self._seed(db_path, persons=["Anna"], faces=[(1, 10, 1, 0), (2, 11, 1, 2)])
            with self.assertRaisesRegex(RuntimeError, "Starte die Gruppierung erneut"):
                self._run_with_sustained_person_conflict(db_path)
            with self._make_connection(db_path) as check:
                self.assertEqual(dict(check.execute("SELECT id, cluster_id FROM face")), {1: 10, 2: 11})
                self.assertEqual([row[0] for row in check.execute("SELECT person_id FROM recluster_dirty_person")], [1])

    def test_sustained_person_group_conflict_on_a_scoped_run_returns_and_keeps_marker(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "database.sqlite"
            self._seed(db_path, persons=["Anna"], faces=[(1, 10, 1, 0), (2, 11, 1, 2)])
            with self._make_connection(db_path) as setup:
                setup.execute("INSERT INTO recluster_dirty_person VALUES (1)")
            attempts, rebuilt = self._run_with_sustained_person_conflict(db_path, scoped=True)
            self.assertEqual((attempts, rebuilt), (3, 0))
            with self._make_connection(db_path) as check:
                self.assertEqual(dict(check.execute("SELECT id, cluster_id FROM face")), {1: 10, 2: 11})
                self.assertEqual([row[0] for row in check.execute("SELECT person_id FROM recluster_dirty_person")], [1])

    def test_concurrent_pool_writes_never_fail_or_replan_the_pool(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "database.sqlite"
            self._seed(db_path, faces=[(1, 10, None, 0), (2, 10, None, 2), (3, 12, None, 90)])
            attempts = 0

            def plan(rows, *_, **__):
                nonlocal attempts
                attempts += 1
                with self._make_connection(db_path) as writer:
                    # A review write moves face 3 inside the pool while the plan is computed.
                    writer.execute("INSERT INTO cluster(id) VALUES (30)")
                    writer.execute("UPDATE face SET cluster_id = 30 WHERE id = 3")
                return [row["id"] for row in rows], [0] * len(rows), []

            with (
                patch.object(storage, "get_conn", lambda: self._make_connection(db_path)),
                patch.object(reclustering, "get_conn", lambda: self._make_connection(db_path)),
                patch.object(storage, "_plan_fresh_inbox_clusters", side_effect=plan),
                patch.object(reclustering, "_plan_fresh_inbox_clusters", side_effect=plan),
            ):
                self.assertEqual(reclustering.recluster_all_active_faces(), 2)

            self.assertEqual(attempts, 1)
            with self._make_connection(db_path) as check:
                self.assertEqual(dict(check.execute("SELECT id, cluster_id FROM face")), {1: 10, 2: 10, 3: 30})
                self.assertEqual(check.execute("SELECT COUNT(*) FROM recluster_dirty_person").fetchone()[0], 0)

    def test_large_group_stays_below_sqlite_variable_limit(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "database.sqlite"
            faces = [(face_id, 10, None, float(face_id % 3)) for face_id in range(1, 1201)]
            self._seed(db_path, faces=faces)

            def limited_connection():
                return _VariableLimitedConnection(self._make_connection(db_path))

            clusterer = Mock()
            clusterer.add_and_assign.return_value = (np.array([0]), None)
            with (
                patch("backend.services.storage.get_conn", limited_connection),
                patch("backend.services.reclustering.get_conn", limited_connection),
                patch("backend.services.storage.FaceClustering", return_value=clusterer),
                patch(
                    "backend.services.storage.consolidate_small_clusters",
                    side_effect=lambda _embeddings, cluster_ids, *_args, **_kwargs: cluster_ids,
                ),
                patch(
                    "backend.services.storage.split_heterogeneous_clusters",
                    side_effect=lambda _embeddings, cluster_ids, *_args, **_kwargs: cluster_ids,
                ),
                patch(
                    "backend.services.storage.get_cluster_distance_threshold",
                    return_value=0.15,
                ),
            ):
                rebuilt = reclustering.recluster_all_active_faces()

            check = self._make_connection(db_path)
            assigned = check.execute("SELECT COUNT(*) FROM face WHERE cluster_id IS NOT NULL").fetchone()[0]
            check.close()

            self.assertEqual(rebuilt, 1200)
            self.assertEqual(assigned, 1200)

    def test_cancelling_between_groups_keeps_state_consistent(self):
        """A cancelled pass leaves finished groups done and the rest untouched."""
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "database.sqlite"
            self._seed(
                db_path,
                persons=["Anna", "Bob"],
                faces=[
                    (1, 10, 1, 0),
                    (2, 10, 1, 3),
                    (3, 11, 2, 90),
                    (4, 11, 2, 93),
                ],
            )

            cancel = threading.Event()
            cancel.set()  # already cancelled: stop before the first group

            with (
                patch(
                    "backend.services.storage.get_conn",
                    lambda: self._make_connection(db_path),
                ),
                patch(
                    "backend.services.reclustering.get_conn",
                    lambda: self._make_connection(db_path),
                ),
                patch(
                    "backend.services.storage.get_cluster_distance_threshold",
                    return_value=0.15,
                ),
            ):
                rebuilt = reclustering.recluster_all_active_faces(cancel_token=cancel)

            check = self._make_connection(db_path)
            clusters = dict(
                (row["id"], row["cluster_id"]) for row in check.execute("SELECT id, cluster_id FROM face").fetchall()
            )
            check.close()

            self.assertEqual(rebuilt, 0)
            # Nothing was touched, so no face is left dangling without a cluster.
            self.assertEqual(clusters, {1: 10, 2: 10, 3: 11, 4: 11})

    def test_scoped_rebuild_only_touches_dirty_persons(self):
        """An untouched person keeps its cluster ids across a scoped rebuild."""
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "database.sqlite"
            self._seed(
                db_path,
                persons=["Anna", "Bob"],
                faces=[
                    # Anna's faces are far apart, so a rebuild would re-split them.
                    (1, 10, 1, 0),
                    (2, 10, 1, 120),
                    (3, 11, 2, 40),
                    (4, 11, 2, 160),
                ],
            )
            conn = self._make_connection(db_path)
            conn.execute("INSERT INTO recluster_dirty_person(person_id) VALUES (1)")
            conn.commit()
            conn.close()

            committed_checkpoints = []

            def after_commit(processed, total):
                checkpoint_conn = self._make_connection(db_path)
                visible = checkpoint_conn.execute("SELECT COUNT(*) FROM face WHERE cluster_id IS NOT NULL").fetchone()[
                    0
                ]
                checkpoint_conn.close()
                committed_checkpoints.append((processed, total, visible))

            with (
                patch(
                    "backend.services.storage.get_conn",
                    lambda: self._make_connection(db_path),
                ),
                patch(
                    "backend.services.reclustering.get_conn",
                    lambda: self._make_connection(db_path),
                ),
                patch(
                    "backend.services.storage.get_cluster_distance_threshold",
                    return_value=0.15,
                ),
            ):
                reclustering.recluster_all_active_faces(
                    scoped=True,
                    commit_callback=after_commit,
                )

            check = self._make_connection(db_path)
            faces = dict(
                (row["id"], row["cluster_id"]) for row in check.execute("SELECT id, cluster_id FROM face").fetchall()
            )
            remaining_dirty = [
                row["person_id"] for row in check.execute("SELECT person_id FROM recluster_dirty_person").fetchall()
            ]
            check.close()

            self.assertEqual(faces[3], 11, "Bob was not dirty and must stay untouched")
            self.assertEqual(faces[4], 11, "Bob was not dirty and must stay untouched")
            self.assertNotEqual(faces[1], faces[2], "Anna was dirty, so her faces get re-split")
            self.assertNotIn(1, remaining_dirty, "a rebuilt person is no longer dirty")
            self.assertEqual(committed_checkpoints, [(2, 2, 4)])

    def test_recipe_resumes_only_uncommitted_groups_and_finishes_after_restart(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "database.sqlite"
            self._seed(
                db_path,
                persons=["Anna", "Bob"],
                faces=[
                    (1, 10, 1, 0),
                    (2, 10, 1, 120),
                    (3, 11, 2, 40),
                    (4, 12, None, 160),
                ],
            )
            cancel = threading.Event()
            first_group = []

            def stop_after_first_group(processed, total):
                first_group.append((processed, total))
                cancel.set()

            with (
                patch.object(storage, "get_conn", lambda: self._make_connection(db_path)),
                patch.object(reclustering, "get_conn", lambda: self._make_connection(db_path)),
            ):
                self.assertEqual(storage.get_clustering_recipe_state(), "needed")
                storage.prepare_clustering_recipe()
                self.assertEqual(reclustering.count_scoped_reclusterable_faces(), 4)
                self.assertEqual(
                    reclustering.recluster_all_active_faces(
                        scoped=True,
                        finalize_pending=True,
                        commit_callback=stop_after_first_group,
                        cancel_token=cancel,
                    ),
                    2,
                )
                self.assertEqual(first_group, [(2, 4)])
                with self._make_connection(db_path) as check:
                    committed_ids = check.execute(
                        "SELECT cluster_id FROM face WHERE id IN (1, 2) ORDER BY id"
                    ).fetchall()
                self.assertEqual(storage.get_clustering_recipe_state(), "pending")
                self.assertFalse(storage.complete_clustering_recipe())
                self.assertEqual(reclustering.count_scoped_reclusterable_faces(), 2)

                cancel.clear()
                storage.prepare_clustering_recipe()
                stages = []

                def stop_after_last_group(processed, total):
                    if processed == total:
                        cancel.set()

                self.assertEqual(
                    reclustering.recluster_all_active_faces(
                        scoped=True,
                        finalize_pending=True,
                        commit_callback=stop_after_last_group,
                        cancel_token=cancel,
                        stage_callback=stages.append,
                    ),
                    2,
                )
                self.assertIn("refining", stages)
                self.assertIn("saving", stages)
                self.assertNotIn("finalizing", stages)
                self.assertEqual(reclustering.count_scoped_reclusterable_faces(), 0)
                self.assertFalse(storage.complete_clustering_recipe())
                self.assertEqual(storage.get_clustering_recipe_state(), "pending")

                stages.clear()
                with patch.object(reclustering, "_read_review_suggestion_inputs", return_value=None) as suggestions:
                    self.assertEqual(
                        reclustering.recluster_all_active_faces(
                            scoped=True,
                            finalize_pending=True,
                            stage_callback=stages.append,
                        ),
                        0,
                    )
                    suggestions.assert_called_once()
                self.assertEqual(stages, ["finalizing"])
                self.assertEqual(storage.get_clustering_recipe_state(), "current")
                self.assertTrue(storage.complete_clustering_recipe())
                with self._make_connection(db_path) as check:
                    self.assertEqual(
                        check.execute("SELECT cluster_id FROM face WHERE id IN (1, 2) ORDER BY id").fetchall(),
                        committed_ids,
                    )

    def test_recipe_rebuilds_older_recipes_once_and_ignores_empty_libraries(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "database.sqlite"
            self._seed(db_path)
            with self._make_connection(db_path) as conn:
                conn.execute("INSERT INTO app_settings VALUES ('applied_clustering_version', '0.25.0')")
            with (
                patch.object(storage, "get_conn", lambda: self._make_connection(db_path)),
                patch.object(reclustering, "get_conn", lambda: self._make_connection(db_path)),
            ):
                # Recipe 2 merges fragments, so libraries grouped by recipe 1 rebuild once.
                self.assertEqual(storage.get_clustering_recipe_state(), "needed")
                with self._make_connection(db_path) as conn:
                    conn.execute("INSERT INTO app_settings VALUES ('clustering_recipe', '1:current')")
                self.assertEqual(storage.get_clustering_recipe_state(), "needed")
                with self._make_connection(db_path) as conn:
                    conn.execute(
                        "UPDATE app_settings SET value = ? WHERE key = 'clustering_recipe'",
                        (f"{storage.CLUSTERING_RECIPE_VERSION + 1}:current",),
                    )
                self.assertEqual(storage.get_clustering_recipe_state(), "current")
                with self._make_connection(db_path) as conn:
                    conn.execute("DELETE FROM app_settings WHERE key = 'clustering_recipe'")
                self.assertEqual(storage.get_clustering_recipe_state(), "needed")
                storage.prepare_clustering_recipe()
                self.assertEqual(reclustering.count_scoped_reclusterable_faces(), 0)
                self.assertTrue(storage.complete_clustering_recipe())
                self.assertEqual(storage.get_clustering_recipe_state(), "current")


if __name__ == "__main__":
    unittest.main()
