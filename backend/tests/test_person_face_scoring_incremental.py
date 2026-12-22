"""Incremental face scoring must equal a full pass after any change (person_face_score_index)."""

import json
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from time import monotonic
from unittest.mock import patch

import numpy as np

from backend.db import schema
from backend.services import face_action_history as history
from backend.services import person_face_score_index as score_index
from backend.services import person_face_scoring as scoring
from backend.services.library_epoch import get_library_epoch, invalidate_library_epoch

PERSONS = 6
START = datetime(2024, 5, 1, 12, 0, 0)


def _unit(vector):
    return (vector / np.linalg.norm(vector)).astype(np.float32)


class IncrementalLibrary:
    """A seeded library: people with several groups, an unnamed pool, copies and bursts."""

    def __init__(self, rng):
        self.rng = rng
        self.image_number = 0
        self.centres = [_unit(rng.standard_normal(512)) for _ in range(PERSONS + 4)]

    def sql(self, statement, parameters=()):
        with closing(schema.get_conn()) as conn, conn:
            return [tuple(row) for row in conn.execute(statement, parameters).fetchall()]

    def near(self, centre, noise):
        return _unit(centre + noise * self.rng.standard_normal(512).astype(np.float32))

    def group(self, person_id=None):
        return self.sql("INSERT INTO cluster(person_id) VALUES (?) RETURNING id", (person_id,))[0][0]

    def faces(self, cluster_id, vectors, *, directory="/pictures", moment=None, step=10.0, visual_hash=None):
        ids = []
        with closing(schema.get_conn()) as conn, conn:
            for number, vector in enumerate(vectors):
                self.image_number += 1
                captured = None if moment is None else (moment + timedelta(seconds=step * number)).isoformat()
                image_id = conn.execute(
                    "INSERT INTO image(path, directory, filename, captured_at, visual_hash) VALUES (?, ?, ?, ?, ?)",
                    (
                        f"{directory}/{self.image_number}.jpg",
                        directory,
                        f"{self.image_number}.jpg",
                        captured,
                        visual_hash,
                    ),
                ).lastrowid
                ids.append(
                    conn.execute(
                        "INSERT INTO face(image_id, cluster_id, embedding, bbox_x, bbox_y, bbox_w, bbox_h)"
                        " VALUES (?, ?, ?, 10, 10, 50, 50)",
                        (image_id, cluster_id, vector.astype(np.float32).tobytes()),
                    ).lastrowid
                )
        return ids

    def build(self, named_per_person=70, unnamed=900):
        self.persons = []
        for index in range(PERSONS):
            person = self.sql("INSERT INTO person(name) VALUES (?) RETURNING id", (f"P{index}",))[0][0]
            self.persons.append(person)
            per_group = named_per_person // 3
            for part in range(3):
                cluster = self.group(person)
                # Bursts: faces two seconds apart in one folder form one capture.
                self.faces(
                    cluster,
                    [self.near(self.centres[index], 0.035) for _ in range(per_group)],
                    directory=f"/pictures/p{index}-{part}",
                    moment=START + timedelta(days=index * 10 + part),
                    step=2.0 if part == 0 else 10.0,
                )
        # Unnamed: near a person, between two, or far away; groups of a few faces.
        remaining = unnamed
        while remaining > 0:
            size = int(min(remaining, self.rng.integers(3, 12)))
            kind = self.rng.random()
            first, second = self.rng.choice(len(self.centres), 2, replace=False)
            if kind < 0.7:
                centre = self.centres[first % PERSONS]
            elif kind < 0.85:
                centre = _unit(self.centres[first % PERSONS] + 0.9 * self.centres[second % PERSONS])
            else:
                centre = self.centres[PERSONS + int(first) % 4]
            cluster = self.group()
            self.faces(cluster, [self.near(centre, float(self.rng.uniform(0.03, 0.05))) for _ in range(size)])
            remaining -= size
        # Copies of one photo vote once.
        cluster = self.group(self.persons[0])
        copy = self.near(self.centres[0], 0.03)
        self.faces(cluster, [copy, copy, copy], visual_hash="same-photo")


class IncrementalScoringTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        database = patch.object(schema, "DB_PATH", str(Path(directory.name) / "database.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        schema.init_db()
        scoring.reset_person_face_scores()
        self.addCleanup(scoring.reset_person_face_scores)

    def _full(self):
        """A full pass on the current library, as the reference."""
        with closing(schema.get_conn()) as conn:
            conn.execute("BEGIN")
            generation = scoring._generation(conn)
            snapshot = scoring._compute(conn, lambda: True, generation, get_library_epoch(), monotonic)
        self.assertTrue(scoring._complete(snapshot, lambda: True))
        return snapshot

    def _assert_equal_to_full(self, label=""):
        published = scoring._current_snapshot()
        reference = self._full()
        if published.outliers is None:  # Published before its outliers: the rest must match already.
            reference = replace(reference, outliers=None)
        self.assertEqual(score_index.snapshot_differences(published, reference), [], label)
        return published

    def _proposals(self):
        snapshot = scoring._current_snapshot()
        return {person_id: [item.face_id for item in items] for person_id, items in snapshot.proposals.items()}

    # --- the randomized sequence -------------------------------------------------------------

    def test_random_changes_match_a_full_pass(self):
        rng = np.random.default_rng(294)
        library = IncrementalLibrary(rng)
        library.build()
        self.assertTrue(scoring.refresh_person_face_scores())
        self._assert_equal_to_full("initial")
        self.assertEqual(scoring._current_snapshot().stats["mode"], "full")
        self.assertGreater(scoring._current_snapshot().stats["proposed_faces"], 50)
        accepted = []
        steps = [
            self._accept,
            self._undo,
            self._move_between_persons,
            self._unassign,
            self._reject,
            self._dismiss,
            self._separate,
            self._archive,
            self._delete_named,
            self._reembed,
            self._import,
            self._core_flip,
            self._merge_persons,
            self._burst_bridge,
            self._regroup_person,
            self._regroup_pool,
        ]
        weights = np.asarray([4, 2, 2, 2, 1, 1, 1, 1, 1, 1, 2, 0.5, 0.5, 1, 1, 2], dtype=float)
        modes, rescored, scored, names = [], 0, 0, []
        for number in range(60):
            step = steps[int(rng.choice(len(steps), p=weights / weights.sum()))]
            step(library, rng, accepted)
            names.append(step.__name__)
            # Decisions apply to listings at once and do not bump the generation; the next pass takes them up.
            library.sql("UPDATE person_suggestion_state SET generation = generation + 1 WHERE id = 1")
            if scoring.refresh_person_face_scores():
                stats = scoring._current_snapshot().stats
                modes.append(stats["mode"])
                if stats["mode"] == "incremental":
                    rescored += stats["rescored_faces"]
                    scored += stats["scored_faces"]
            self._assert_equal_to_full(f"step {number}: {step.__name__}")
        incremental = modes.count("incremental")
        self.assertGreaterEqual(incremental, 0.4 * 60, (modes, names))
        self.assertLess(rescored, 0.5 * scored, (rescored, scored))

    def test_mixed_groups_confirmations_and_pending_outliers_match_a_full_pass(self):
        rng = np.random.default_rng(2946)
        library = IncrementalLibrary(rng)
        library.build(named_per_person=60, unnamed=500)
        self.assertTrue(scoring.refresh_person_face_scores())
        steps = [
            self._accept,
            self._undo,
            self._mix_group,
            self._confirm,
            self._unmix_group,
            self._import,
            self._move_between_persons,
            self._regroup_person,
            self._reject,
            self._reembed,
        ]
        weights = np.asarray([3, 1, 3, 2, 1, 1, 1, 1, 1, 1], dtype=float)
        accepted, modes, pending, splits = [], [], 0, 0
        for number in range(40):
            step = steps[int(rng.choice(len(steps), p=weights / weights.sum()))]
            step(library, rng, accepted)
            library.sql("UPDATE person_suggestion_state SET generation = generation + 1 WHERE id = 1")
            if rng.random() < 0.3:
                # The ranking stops after the proposals were published; they must already be right.
                with patch.object(scoring, "_rank_outliers", return_value=None):
                    published = scoring.refresh_person_face_scores()
                if published and scoring._current_snapshot().outliers is None:
                    pending += 1
                    self._assert_equal_to_full(f"step {number}: {step.__name__}, outliers pending")
                    if rng.random() < 0.5:
                        # Another change before the ranking resumes: the next pass ranks from scratch.
                        self._import(library, rng, accepted)
                        library.sql("UPDATE person_suggestion_state SET generation = generation + 1 WHERE id = 1")
            if scoring.refresh_person_face_scores():
                modes.append(scoring._current_snapshot().stats["mode"])
            snapshot = self._assert_equal_to_full(f"step {number}: {step.__name__}")
            self.assertIsNotNone(snapshot.outliers)
            splits += sum(group.group_id < -1 for groups in snapshot.foreign_groups.values() for group in groups)
        self.assertGreaterEqual(pending, 5)
        self.assertGreaterEqual(modes.count("incremental"), 10, modes)
        self.assertGreater(splits, 0)

    def test_a_mixed_group_found_by_an_incremental_pass(self):
        library = self._small_library(np.random.default_rng(23), named_per_person=60, unnamed=300)
        person_id = library.persons[1]
        cluster = library.sql("SELECT id FROM cluster WHERE person_id = ? ORDER BY id LIMIT 1", (person_id,))[0][0]
        intruders = library.faces(cluster, [library.near(library.centres[PERSONS + 1], 0.03) for _ in range(4)])
        self.assertTrue(scoring.refresh_person_face_scores())
        snapshot = self._assert_equal_to_full()
        self.assertEqual(snapshot.stats["mode"], "incremental")
        [group] = snapshot.foreign_groups[person_id]
        self.assertEqual((sorted(face for face, _ in group.faces), group.group_id), (intruders, -(intruders[0] + 1)))
        self.assertFalse(snapshot.cores[person_id].confirmed)

    def _mix_group(self, library, rng, accepted):
        """Faces of someone else join one of a person's groups, as after naming a mixed group."""
        persons = self._living_persons(library)
        person_id = int(rng.choice(persons))
        cluster = library.sql("SELECT id FROM cluster WHERE person_id = ? ORDER BY id LIMIT 1", (person_id,))[0][0]
        centre = library.centres[PERSONS + int(rng.integers(4))]
        library.faces(
            cluster, [library.near(centre, 0.03) for _ in range(int(rng.integers(3, 6)))], directory=f"/mixed/{cluster}"
        )

    def _unmix_group(self, library, rng, accepted):
        rows = library.sql("""
            SELECT f.id FROM face f JOIN image i ON i.id = f.image_id
            WHERE i.directory LIKE '/mixed/%' AND f.review_status = 'active' ORDER BY f.id
        """)
        if rows:
            library.sql(
                "UPDATE face SET cluster_id = ? WHERE id = ?", (library.group(), rows[int(rng.integers(len(rows)))][0])
            )

    def _confirm(self, library, rng, accepted):
        """Confirm references, sometimes among faces of someone else in the person's group."""
        if rng.random() < 0.5:
            rows = library.sql("""
                SELECT f.id, c.person_id FROM face f JOIN cluster c ON c.id = f.cluster_id JOIN image i ON i.id = f.image_id
                WHERE i.directory LIKE '/mixed/%' AND f.review_status = 'active' ORDER BY f.id
            """)
            if rows:
                face_id, person_id = rows[int(rng.integers(len(rows)))]
                library.sql(
                    "INSERT OR REPLACE INTO face_assignment_metadata(face_id, trusted_person_id) VALUES (?, ?)",
                    (face_id, person_id),
                )
                return
        person_id, faces = self._named_sample(library, rng, 2)
        for face_id in faces:
            library.sql(
                "INSERT OR REPLACE INTO face_assignment_metadata(face_id, trusted_person_id) VALUES (?, ?)",
                (face_id, person_id),
            )

    def _person_faces(self, library, person_id):
        return [
            row[0]
            for row in library.sql(
                """
            SELECT f.id FROM face f JOIN cluster c ON c.id = f.cluster_id
            WHERE c.person_id = ? AND f.review_status = 'active' ORDER BY f.id
        """,
                (person_id,),
            )
        ]

    def _living_persons(self, library):
        return [
            row[0]
            for row in library.sql("""
            SELECT DISTINCT c.person_id FROM cluster c JOIN face f ON f.cluster_id = c.id
            WHERE c.person_id IS NOT NULL AND f.review_status = 'active' ORDER BY c.person_id
        """)
        ]

    def _pick_proposal(self, rng):
        listing = scoring.get_person_batch_suggestions(limit=100, group_limit=1000)
        if not listing["items"]:
            return None, None, []
        entry = listing["items"][int(rng.integers(len(listing["items"])))]
        faces = [face for group in entry["groups"] for face in group["face_ids"]]
        return entry["person_id"], entry["token"], faces

    def _accept(self, library, rng, accepted):
        person_id, token, faces = self._pick_proposal(rng)
        if not faces:
            return
        chosen = sorted(rng.choice(faces, max(1, len(faces) // 2), replace=False).tolist())
        try:
            _count, _created, entry = scoring.accept_person_batch(person_id, token, chosen, record_history=True)
        except scoring.StalePersonBatchError:
            return
        accepted.append(entry["id"])

    def _undo(self, library, rng, accepted):
        if not accepted:
            return self._accept(library, rng, accepted)
        epoch = get_library_epoch()
        snapshot = history.face_action_history(epoch)
        try:
            history.replay_face_action(accepted.pop(), snapshot["revision"], epoch)
        except Exception:  # A later change may block the undo; that is fine here.
            pass

    def _named_sample(self, library, rng, count):
        persons = self._living_persons(library)
        person_id = int(rng.choice(persons))
        faces = self._person_faces(library, person_id)
        return person_id, sorted(rng.choice(faces, min(count, len(faces)), replace=False).tolist())

    def _move_between_persons(self, library, rng, accepted):
        persons = self._living_persons(library)
        if len(persons) < 2:
            return
        source, target = rng.choice(persons, 2, replace=False)
        faces = self._person_faces(library, int(source))
        moved = rng.choice(faces, min(3, len(faces)), replace=False).tolist()
        cluster = library.sql("SELECT id FROM cluster WHERE person_id = ? LIMIT 1", (int(target),))[0][0]
        library.sql(
            "UPDATE face SET cluster_id = ? WHERE id IN (SELECT value FROM json_each(?))", (cluster, json.dumps(moved))
        )

    def _unassign(self, library, rng, accepted):
        _person, faces = self._named_sample(library, rng, 4)
        cluster = library.group()
        library.sql(
            "UPDATE face SET cluster_id = ? WHERE id IN (SELECT value FROM json_each(?))", (cluster, json.dumps(faces))
        )

    def _reject(self, library, rng, accepted):
        if rng.random() < 0.5:
            person_id, faces = self._named_sample(library, rng, 1)
        else:
            person_id, _token, faces = self._pick_proposal(rng)
            faces = faces[:1]
        if faces:
            library.sql(
                "INSERT OR IGNORE INTO face_person_rejection(face_id, person_id) VALUES (?, ?)", (faces[0], person_id)
            )

    def _dismiss(self, library, rng, accepted):
        person_id, _token, faces = self._pick_proposal(rng)
        if faces:
            scoring.dismiss_person_batch(person_id, faces[:2])

    def _separate(self, library, rng, accepted):
        person_id, _token, faces = self._pick_proposal(rng)
        if faces:
            named = self._person_faces(library, person_id)
            library.sql("INSERT OR IGNORE INTO face_pair_separation VALUES (?, ?)", tuple(sorted((faces[0], named[0]))))

    def _archive(self, library, rng, accepted):
        if rng.random() < 0.5:
            _person, faces = self._named_sample(library, rng, 2)
        else:
            faces = [
                row[0]
                for row in library.sql(
                    """
                SELECT f.id FROM face f JOIN cluster c ON c.id = f.cluster_id
                WHERE c.person_id IS NULL AND f.review_status = 'active' ORDER BY f.id LIMIT 2 OFFSET ?
            """,
                    (int(rng.integers(300)),),
                )
            ]
        library.sql(
            "UPDATE face SET review_status = 'unknown_person' WHERE id IN (SELECT value FROM json_each(?))",
            (json.dumps(faces),),
        )

    def _delete_named(self, library, rng, accepted):
        _person, faces = self._named_sample(library, rng, 1)
        library.sql("DELETE FROM face WHERE id = ?", (faces[0],))

    def _reembed(self, library, rng, accepted):
        faces = [row[0] for row in library.sql("SELECT id FROM face WHERE review_status = 'active' ORDER BY id")]
        face_id = int(rng.choice(faces))
        centre = library.centres[int(rng.integers(PERSONS))]
        library.sql(
            "UPDATE face SET bbox_x = bbox_x + 1, embedding = ? WHERE id = ?",
            (library.near(centre, 0.04).tobytes(), face_id),
        )

    def _import(self, library, rng, accepted):
        cluster = library.group()
        centre = library.centres[int(rng.integers(len(library.centres)))]
        library.faces(cluster, [library.near(centre, 0.04) for _ in range(int(rng.integers(3, 15)))])

    def _core_flip(self, library, rng, accepted):
        persons = self._living_persons(library)
        person_id = int(rng.choice(persons))
        size = len(self._person_faces(library, person_id)) + 5
        centre = library.centres[PERSONS + int(rng.integers(4))]
        cluster = library.group(person_id)
        library.faces(cluster, [library.near(centre, 0.03) for _ in range(size)], directory=f"/far/{cluster}")

    def _merge_persons(self, library, rng, accepted):
        persons = self._living_persons(library)
        if len(persons) < 3:
            return
        source, target = (int(value) for value in rng.choice(persons, 2, replace=False))
        library.sql("UPDATE cluster SET person_id = ? WHERE person_id = ?", (target, source))

    def _burst_bridge(self, library, rng, accepted):
        index = int(rng.integers(PERSONS))
        person_id = library.persons[index]
        if person_id not in self._living_persons(library):
            return
        # Between two faces ten seconds apart: joins both captures into one.
        cluster = library.sql("SELECT id FROM cluster WHERE person_id = ? LIMIT 1", (person_id,))[0][0]
        part = int(rng.integers(1, 3))
        moment = START + timedelta(days=index * 10 + part, seconds=10 * int(rng.integers(5)) + 5)
        library.faces(
            cluster,
            [library.near(library.centres[index], 0.035)],
            directory=f"/pictures/p{index}-{part}",
            moment=moment,
        )

    def _regroup_person(self, library, rng, accepted):
        person_id, faces = self._named_sample(library, rng, 10)
        clusters = [row[0] for row in library.sql("SELECT id FROM cluster WHERE person_id = ?", (person_id,))]
        clusters.append(library.group(person_id))
        for face_id in faces:
            library.sql("UPDATE face SET cluster_id = ? WHERE id = ?", (int(rng.choice(clusters)), face_id))

    def _regroup_pool(self, library, rng, accepted):
        rows = library.sql("""
            SELECT f.id FROM face f JOIN cluster c ON c.id = f.cluster_id
            WHERE c.person_id IS NULL AND f.review_status = 'active' ORDER BY f.id
        """)
        moved = rng.choice([row[0] for row in rows], 60, replace=False).tolist()
        clusters = [library.group() for _ in range(4)]
        for face_id in moved:
            library.sql("UPDATE face SET cluster_id = ? WHERE id = ?", (int(rng.choice(clusters)), face_id))

    # --- targeted cases ------------------------------------------------------------------------

    def _small_library(self, rng, **sizes):
        library = IncrementalLibrary(rng)
        library.build(**sizes)
        self.assertTrue(scoring.refresh_person_face_scores())
        return library

    def test_a_pool_regroup_rescores_nothing_and_clears_pending(self):
        library = self._small_library(np.random.default_rng(5), named_per_person=60, unnamed=400)
        before = scoring._current_snapshot()
        self._regroup_pool(library, np.random.default_rng(6), [])
        self.assertTrue(scoring.get_person_batch_suggestions()["pending"])
        self.assertTrue(scoring.refresh_person_face_scores())
        after = self._assert_equal_to_full()
        self.assertEqual((after.stats["mode"], after.stats["rescored_faces"]), ("incremental", 0))
        self.assertFalse(scoring.get_person_batch_suggestions()["pending"])
        # Only groups changed: the same faces with the same votes, some in their new group.
        strip = {
            person_id: [(item.face_id, item.votes, item.confidence) for item in items]
            for person_id, items in before.proposals.items()
        }
        self.assertEqual(
            strip,
            {
                person_id: [(item.face_id, item.votes, item.confidence) for item in items]
                for person_id, items in after.proposals.items()
            },
        )
        self.assertIs(after.outliers, before.outliers)
        self.assertEqual(after.digests, before.digests)

    def test_an_accept_rescores_only_faces_near_the_person(self):
        library = self._small_library(np.random.default_rng(8), named_per_person=60, unnamed=600)
        person_id, token, faces = self._pick_proposal(np.random.default_rng(9))
        scoring.accept_person_batch(person_id, token, faces[:3])
        self.assertTrue(scoring.refresh_person_face_scores())
        after = self._assert_equal_to_full()
        self.assertEqual(after.stats["mode"], "incremental")
        self.assertLess(after.stats["rescored_faces"], 0.4 * after.stats["scored_faces"])
        self.assertGreater(after.stats["rescored_faces"], 0)
        del library

    def test_equal_references_at_the_candidate_boundary_are_taken_by_face_id(self):
        rng = np.random.default_rng(11)
        library = IncrementalLibrary(rng)
        centre = library.centres[0]
        first, second = library.persons = [
            library.sql("INSERT INTO person(name) VALUES (?) RETURNING id", (name,))[0][0] for name in ("A", "B")
        ]
        # 30 distinct faces each, plus identical vectors in both persons around the 40th place.
        twin = library.near(centre, 0.045)
        for person_id in (first, second):
            cluster = library.group(person_id)
            library.faces(cluster, [library.near(centre, 0.03) for _ in range(30)])
            library.faces(cluster, [twin] * 15)
        pool = library.group()
        library.faces(pool, [library.near(centre, 0.03) for _ in range(40)])
        self.assertTrue(scoring.refresh_person_face_scores())
        self._assert_equal_to_full()
        # Adding one more twin before the others moves columns but not the chosen candidates.
        extra = library.group(second)
        library.faces(extra, [twin])
        library.sql(
            "UPDATE face SET cluster_id = ? WHERE id = (SELECT MIN(id) FROM face WHERE cluster_id = ?)", (extra, pool)
        )
        self.assertTrue(scoring.refresh_person_face_scores())
        self._assert_equal_to_full()
        votes = scoring._vote(
            np.vstack([twin, twin]),
            scoring._References.build(
                np.vstack([twin] * 50),
                np.asarray([1] * 25 + [2] * 25),
                np.arange(50),
                np.full(50, -1),
                np.arange(50)[::-1].copy(),
            ),
        )
        # Ties at the boundary keep the lowest face ids: the last 40 columns.
        self.assertEqual(int(votes.votes[0].sum()), scoring.NEIGHBOURS)

    def test_fewer_references_than_candidates_score_in_full(self):
        library = IncrementalLibrary(np.random.default_rng(12))
        person_id = library.sql("INSERT INTO person(name) VALUES ('A') RETURNING id")[0][0]
        library.faces(library.group(person_id), [library.near(library.centres[0], 0.03) for _ in range(30)])
        library.faces(library.group(), [library.near(library.centres[0], 0.03) for _ in range(20)])
        self.assertTrue(scoring.refresh_person_face_scores())
        library.faces(library.group(), [library.near(library.centres[0], 0.03)])
        self.assertTrue(scoring.refresh_person_face_scores())
        self.assertEqual(self._assert_equal_to_full().stats["mode"], "full")

    def test_a_settings_change_scores_in_full(self):
        library = self._small_library(np.random.default_rng(13), named_per_person=45, unnamed=200)
        library.sql("INSERT INTO app_settings(key, value) VALUES ('cluster_cohesion_threshold', '0.31')")
        self.assertTrue(scoring.refresh_person_face_scores())
        self.assertEqual(self._assert_equal_to_full().stats["mode"], "full")
        self.assertTrue(scoring.next_pass_is_incremental())

    def test_a_single_row_chunk_votes_like_a_batch(self):
        library = IncrementalLibrary(np.random.default_rng(14))
        person_id = library.sql("INSERT INTO person(name) VALUES ('A') RETURNING id")[0][0]
        other_id = library.sql("INSERT INTO person(name) VALUES ('B') RETURNING id")[0][0]
        library.faces(library.group(person_id), [library.near(library.centres[0], 0.03) for _ in range(30)])
        library.faces(library.group(other_id), [library.near(library.centres[1], 0.03) for _ in range(30)])
        library.faces(library.group(), [library.near(library.centres[0], 0.03) for _ in range(101)])
        batch = self._full()
        with patch.object(scoring, "_QUERY_CHUNK", 100):
            chunked = self._full()
        # Same votes, ids and order; floats agree within the tolerance (last bits may differ by kernel).
        self.assertEqual(score_index.snapshot_differences(chunked, batch), [])
        self.assertTrue(np.allclose(chunked.index.queries.tau, batch.index.queries.tau, rtol=0.0, atol=1e-6))
        vectors = np.vstack([library.near(library.centres[0], 0.03) for _ in range(5)])
        references = np.vstack([library.near(library.centres[0], 0.03) for _ in range(7)])
        together = score_index.similarities(vectors, references)
        self.assertTrue(
            np.allclose(score_index.similarities(vectors[2:3], references), together[2:3], rtol=0.0, atol=1e-6)
        )
        self.assertTrue(
            np.allclose(score_index.similarities(vectors, references[4:5]), together[:, 4:5], rtol=0.0, atol=1e-6)
        )

    def test_without_an_index_the_next_pass_is_full(self):
        library = self._small_library(np.random.default_rng(15), named_per_person=45, unnamed=200)
        stored = scoring._current_snapshot()
        scoring.reset_person_face_scores()
        invalidate_library_epoch()
        self.assertFalse(scoring.next_pass_is_incremental())
        with patch.object(scoring, "_score", side_effect=AssertionError):
            self.assertTrue(scoring.refresh_person_face_scores())  # Loaded from the store, without an index.
        self.assertIsNone(scoring._current_snapshot().index)
        self.assertEqual(scoring._current_snapshot().proposals, stored.proposals)
        self._import(library, np.random.default_rng(16), [])
        self.assertTrue(scoring.refresh_person_face_scores())
        self.assertEqual(self._assert_equal_to_full().stats["mode"], "full")

    def test_reads_pause_an_incremental_pass_only_briefly(self):
        library = self._small_library(np.random.default_rng(20), named_per_person=45, unnamed=200)
        self._import(library, np.random.default_rng(21), [])
        with patch.object(scoring, "YieldingPass", wraps=scoring.YieldingPass) as gate:
            self.assertTrue(scoring.refresh_person_face_scores())
        self.assertEqual(gate.call_args.kwargs["max_pause_seconds"], scoring.INCREMENTAL_MAX_PAUSE_SECONDS)
        scoring.reset_person_face_scores()
        self._import(library, np.random.default_rng(22), [])
        with patch.object(scoring, "YieldingPass", wraps=scoring.YieldingPass) as gate:
            self.assertTrue(scoring.refresh_person_face_scores())
        self.assertIsNone(gate.call_args.kwargs["max_pause_seconds"])

    def test_verify_mode_logs_a_mismatch(self):
        library = self._small_library(np.random.default_rng(17), named_per_person=45, unnamed=200)
        self._import(library, np.random.default_rng(18), [])
        with (
            patch.dict("os.environ", {score_index.VERIFY_ENVIRONMENT: "1"}),
            self.assertLogs("face_manager.person_face_scoring", "INFO") as logs,
        ):
            self.assertTrue(scoring.refresh_person_face_scores())
        self.assertTrue(any("verified" in line for line in logs.output), logs.output)
        self._import(library, np.random.default_rng(19), [])
        compute = scoring._compute

        def tampered(*args):
            snapshot = compute(*args)
            snapshot.stats["proposed_faces"] += 1
            return snapshot

        with (
            patch.dict("os.environ", {score_index.VERIFY_ENVIRONMENT: "1"}),
            patch.object(scoring, "_compute", side_effect=tampered),
            self.assertLogs("face_manager.person_face_scoring", "ERROR") as logs,
        ):
            self.assertTrue(scoring.refresh_person_face_scores())
        self.assertIn("differ from a full pass", logs.output[0])


if __name__ == "__main__":
    unittest.main()
