from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from backend.db import schema
from backend.services import face_calibration as calibration
from backend.services.assignment_review_metadata import record_person_rejection, set_trusted_person
from backend.services.library_epoch import invalidate_library_epoch
from backend.services.storage import get_clustering_profile


class FaceCalibrationTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        database = patch.object(schema, "DB_PATH", str(Path(folder.name) / "library.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        schema.init_db(scan_sources=False)
        self.conn = schema.get_conn()
        self.addCleanup(self.conn.close)
        self.conn.execute("UPDATE face_calibration_state SET last_evaluated_at = 1")
        self.conn.commit()

    def person(self, name):
        person = self.conn.execute("INSERT INTO person(name) VALUES (?)", (name,)).lastrowid
        cluster = self.conn.execute("INSERT INTO cluster(person_id) VALUES (?)", (person,)).lastrowid
        return person, cluster

    def photo(self, label, *, timestamp=None, visual=None):
        return self.conn.execute(
            """
            INSERT INTO image(path, directory, filename, captured_at, visual_hash)
            VALUES (?, '/events', ?, ?, ?)
        """,
            (f"/events/{label}.jpg", f"{label}.jpg", timestamp, visual),
        ).lastrowid

    def face(self, owner, photo, *, x=0, trusted=True, axis=0):
        person, cluster = owner
        embedding = np.zeros(512, dtype=np.float32)
        embedding[axis] = 1.0
        face = self.conn.execute(
            """
            INSERT INTO face(image_id, cluster_id, embedding, bbox_x, bbox_y, bbox_w, bbox_h)
            VALUES (?, ?, ?, ?, 0, 40, 40)
        """,
            (photo, cluster, embedding.tobytes(), x),
        ).lastrowid
        if trusted:
            set_trusted_person(self.conn, [face], person, True)
        return face

    def state(self):
        return tuple(self.conn.execute("SELECT last_evaluated_at, measurement FROM face_calibration_state").fetchone())

    def test_schedule_requires_elapsed_days_and_thirty_independent_changed_captures(self):
        owner = self.person("Person 1")
        for index in range(31):
            self.face(owner, self.photo(f"burst-{index}", timestamp="2025-01-01T08:00:01"))
        for index in range(28):
            self.face(owner, self.photo(f"distinct-{index}"))
        self.face(owner, self.photo("unconfirmed"), trusted=False)
        self.conn.commit()
        due = calibration._INTERVAL_SECONDS + 1
        self.assertFalse(calibration.refresh_face_calibration(lambda: True, now=due))
        self.assertEqual(self.state(), (1, None))

        self.face(owner, self.photo("last-independent"))
        self.conn.commit()
        self.assertFalse(calibration.refresh_face_calibration(lambda: True, now=due - 1))
        self.assertTrue(calibration.refresh_face_calibration(lambda: True, now=due))
        self.assertFalse(calibration.refresh_face_calibration(lambda: True, now=2 * due))
        last, measurement = self.state()
        self.assertEqual(last, due)
        result = json.loads(measurement)
        self.assertEqual(result["changed_captures"], 30)
        self.assertEqual(result["evaluation_complete"], 0)
        self.assertTrue(all(type(value) in (int, float) for value in result.values()))

    def test_withdrawn_confirmation_does_not_count_as_current_capture_evidence(self):
        owner = self.person("Person 1")
        face = self.face(owner, self.photo("withdrawn"))
        set_trusted_person(self.conn, [face], owner[0], False)
        self.assertEqual(calibration._changed_captures(self.conn), 0)

    def test_folds_do_not_share_identities_or_copies_and_only_verified_negatives_count(self):
        owners = [self.person(f"Person {i}") for i in range(8)]
        people = sorted(owners, key=lambda owner: sha256(str(owner[0]).encode("ascii")).digest())
        calibration_people, holdout_people = people[::2], people[1::2]

        for i, group in enumerate((calibration_people, holdout_people)):
            shared = self.photo(f"shared-{i}")
            self.face(group[0], shared)
            self.face(group[1], shared, x=100, axis=1)
            other = self.photo(f"rejected-source-{i}")
            first = self.face(group[2], other, axis=2)
            self.face(group[3], self.photo(f"rejected-target-{i}"), axis=3)
            record_person_rejection(self.conn, [first], group[3][0])
            uncertain = self.face(group[2], self.photo(f"untrusted-{i}"), trusted=False, axis=1)
            record_person_rejection(self.conn, [uncertain], group[1][0])

        first, second = calibration_people[0], holdout_people[0]
        self.face(first, self.photo("copy-first", visual="same pixels"))
        self.face(second, self.photo("copy-second", visual="same pixels"))
        self.face(first, self.photo("known-positive-first"))
        self.face(second, self.photo("known-positive-second"))
        result = calibration._measure(self.conn)
        self.assertEqual(result["calibration_positive"], 1)
        self.assertEqual(result["holdout_positive"], 1)
        self.assertEqual(result["calibration_negative"], 2)
        self.assertEqual(result["holdout_negative"], 2)
        self.assertEqual(result["evaluation_complete"], 0)

        with patch.object(calibration, "_MIN_FOLD_PAIRS", 1):
            completed = calibration._measure(self.conn)
        self.assertEqual(completed["evaluation_complete"], 1)
        self.assertEqual(completed["holdout_false_matches"], 0)
        self.assertEqual(completed["holdout_true_matches"], 1)
        self.assertEqual(completed["holdout_signal"], 0)

    def test_holdout_must_confirm_a_threshold_chosen_on_calibration_evidence(self):
        current = get_clustering_profile(self.conn)["person_anchor_threshold"]
        training = (np.full(8, current + 0.01), np.full(8, current + 0.03))
        for accepted, negative_distance in ((1, current + 0.03), (0, current + 0.01)):
            with self.subTest(accepted=accepted):
                holdout = (np.full(8, current + 0.01), np.full(8, negative_distance))
                with patch.object(calibration, "_fold_distances", side_effect=(training, holdout)):
                    result = calibration._measure(self.conn)
                self.assertAlmostEqual(result["tested_threshold"], current + 0.02)
                self.assertEqual(result["holdout_signal"], accepted)

    def test_interrupt_invalidates_measurement_without_consuming_pending_captures(self):
        owner = self.person("Person 1")
        self.face(owner, self.photo("first"))
        self.conn.commit()
        due = calibration._INTERVAL_SECONDS + 1

        def measure_then_change_generation(_):
            with closing(schema.get_conn()) as conn, conn:
                conn.execute("UPDATE person_suggestion_state SET generation = generation + 1")
            return {"evaluation_complete": 0}

        with (
            patch.object(calibration, "_MIN_CHANGED_CAPTURES", 1),
            patch.object(calibration, "_measure", side_effect=measure_then_change_generation),
        ):
            self.assertFalse(calibration.refresh_face_calibration(lambda: True, now=due))
        self.assertEqual(self.state(), (1, None))
        self.assertEqual(calibration._changed_captures(self.conn), 1)

    def test_switching_libraries_invalidates_an_in_flight_measurement(self):
        owner = self.person("Person 1")
        self.face(owner, self.photo("first"))
        self.conn.commit()

        def measure_then_switch(_):
            invalidate_library_epoch()
            return {"evaluation_complete": 0}

        with (
            patch.object(calibration, "_MIN_CHANGED_CAPTURES", 1),
            patch.object(calibration, "_measure", side_effect=measure_then_switch),
        ):
            self.assertFalse(calibration.refresh_face_calibration(lambda: True, now=calibration._INTERVAL_SECONDS + 1))
        self.assertEqual(self.state(), (1, None))
        self.assertEqual(calibration._changed_captures(self.conn), 1)

    def test_shadow_measurement_does_not_mutate_profile_or_library_assignments(self):
        owner = self.person("Person 1")
        self.face(owner, self.photo("first"))
        self.conn.commit()
        rows_before = self.conn.execute("SELECT id, cluster_id, review_status FROM face").fetchall()
        settings = self.conn.execute("SELECT * FROM app_settings ORDER BY key").fetchall()
        generation = self.conn.execute("SELECT generation FROM person_suggestion_state").fetchone()[0]
        with patch.object(calibration, "_MIN_CHANGED_CAPTURES", 1):
            self.assertTrue(calibration.refresh_face_calibration(lambda: True, now=calibration._INTERVAL_SECONDS + 1))
        self.assertEqual(self.conn.execute("SELECT id, cluster_id, review_status FROM face").fetchall(), rows_before)
        self.assertEqual(self.conn.execute("SELECT * FROM app_settings ORDER BY key").fetchall(), settings)
        self.assertEqual(self.conn.execute("SELECT generation FROM person_suggestion_state").fetchone()[0], generation)
