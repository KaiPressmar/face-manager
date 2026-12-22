from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from backend.db import schema
from backend.services import assignment_review as review
from backend.services.assignment_review_metadata import (
    dismiss_evidence,
    record_assignment_provenance,
    record_person_rejection,
    set_trusted_person,
)
from backend.services.face_image_quality import LIMITED_COMPARISON_QUALITY


class AssignmentReviewTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        db = patch.object(schema, "DB_PATH", str(self.root / "library.sqlite"))
        db.start()
        self.addCleanup(db.stop)
        schema.init_db(scan_sources=False)
        self.conn = schema.get_conn()
        self.addCleanup(self.conn.close)

    def person(self, name):
        return self.conn.execute("INSERT INTO person(name) VALUES (?)", (name,)).lastrowid

    def cluster(self, person):
        return self.conn.execute("INSERT INTO cluster(person_id) VALUES (?)", (person,)).lastrowid

    def image(self, label, *, time=None, visual=None, content=None):
        filename = f"{label}.jpg"
        return self.conn.execute(
            "INSERT INTO image(path, directory, filename, captured_at, visual_hash, content_hash) VALUES (?, ?, ?, ?, ?, ?)",
            (str(self.root / filename), str(self.root), filename, time, visual, content),
        ).lastrowid

    def face(self, cluster, photo, axis=None, *, box=(0, 0, 40, 40), status="active", trusted=None):
        vector = None
        if axis is not None:
            value = np.zeros(512, dtype=np.float32)
            value[axis] = 1.0
            vector = value.tobytes()
        face_id = self.conn.execute(
            """INSERT INTO face(cluster_id, image_id, embedding, bbox_x, bbox_y, bbox_w, bbox_h, review_status)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (cluster, photo, vector, *box, status),
        ).lastrowid
        if trusted is not None:
            record_assignment_provenance(self.conn, [face_id], "accepted")
            set_trusted_person(self.conn, [face_id], trusted, True)
        return face_id

    def issue(self, kind, **scope):
        self.conn.commit()
        return [item for item in review.list_assignment_review(**scope)["items"] if item["kind"] == kind]

    def test_same_photo_excludes_overlapping_boxes_and_different_people(self):
        person = self.person("Lena")
        same, other = self.cluster(person), self.cluster(self.person("Mina"))
        photo = self.image("fest")
        first = self.face(same, photo)
        duplicate = self.face(same, photo, box=(5, 5, 34, 34), trusted=person)
        second = self.face(same, photo, box=(90, 15, 34, 34))
        self.face(other, photo, box=(160, 15, 35, 36))
        self.face(same, photo, box=(220, 15, 35, 36), status="unknown_person")

        items = self.issue("same_photo")
        self.assertEqual(len(items), 1)
        self.assertEqual([face["face_id"] for face in items[0]["faces"]], [duplicate, second])
        self.assertEqual(items[0]["id"], self.issue("same_photo", face_id=first)[0]["id"])
        self.assertEqual(items[0]["faces"][0]["assignment_origin"], "confirmed")

    def test_exact_photo_copy_conflicts_deduplicate_overlaps_and_keep_face_scope(self):
        person = self.person("Lena")
        group = self.cluster(person)
        original = self.image("original", visual="verified pixels", time="2026-01-01T12:00:00")
        copy = self.image("different-file", visual="verified pixels")
        different = self.image("nearby-burst", time="2026-01-01T12:00:02")
        first = self.face(group, original, box=(0, 0, 35, 35), trusted=person)
        overlap = self.face(group, copy, box=(2, 2, 34, 34))
        other = self.face(group, copy, box=(90, 15, 34, 34))
        self.face(group, different, box=(150, 15, 34, 34))

        [hint] = self.issue("same_photo")
        self.assertEqual(hint["reason_code"], "distinct_faces_exact_photo_copies")
        self.assertEqual([face["face_id"] for face in hint["faces"]], [first, other])
        for face_id in (first, overlap, other):
            self.assertEqual(self.issue("same_photo", face_id=face_id)[0]["id"], hint["id"])

    def test_similar_names_require_independent_support_and_margin(self):
        person = self.person("Aline")
        alternate = self.person("Alnie")
        source, alternative = self.cluster(person), self.cluster(alternate)
        subject = self.face(source, self.image("subject", time="2024-01-01T12:00:00"), 0)
        self.face(source, self.image("source reference"), 1)
        first = self.face(alternative, self.image("target ref 1", time="2025-01-01T12:00:00"), 0, trusted=alternate)
        self.face(alternative, self.image("target same burst", time="2025-01-01T12:00:02"), 0, trusted=alternate)
        self.assertEqual(self.issue("similar_name", face_id=subject), [])

        independent = self.face(alternative, self.image("target ref 2", time="2025-01-02T12:00:00"), 0)
        [item] = self.issue("similar_name", face_id=subject)
        self.assertEqual(item["target_person_id"], alternate)
        self.assertEqual(item["reference_face_ids"], [first, independent])
        self.assertEqual(item["support_count"], 2)
        self.conn.execute("UPDATE face SET cluster_id = ? WHERE id = ?", (self.cluster(alternate), first))
        self.assertEqual(self.issue("similar_name", face_id=subject)[0]["id"], item["id"])

        self.assertTrue(dismiss_evidence(item["id"]))
        self.conn.execute("UPDATE face SET embedding = NULL WHERE id = ?", (independent,))
        replacement = self.face(alternative, self.image("replacement reference", time="2025-02-02T12:00:00"), 0)
        [changed] = self.issue("similar_name", face_id=subject)
        self.assertNotEqual(changed["id"], item["id"])
        self.assertEqual(changed["reference_face_ids"], [first, replacement])

        competing = self.cluster(self.person("Alina"))
        self.face(competing, self.image("equally similar third identity"), 0)
        self.assertEqual(self.issue("similar_name", face_id=subject), [])

    def test_same_photo_copies_and_negative_examples_are_not_references(self):
        person = self.person("Leon")
        alternate = self.person("Leno")
        original, alternative = self.cluster(person), self.cluster(alternate)
        image = self.image("subject", visual="same photograph", content="a" * 64)
        subject = self.face(original, image, 0)
        self.face(original, self.image("own reference"), 1)
        self.face(alternative, image, 0)
        self.face(alternative, self.image("another copy", visual="same photograph"), 0)
        # A legacy duplicate may lack any trustworthy timestamp or visual hash.
        self.conn.execute("DROP INDEX idx_image_content_hash")
        self.face(alternative, self.image("duplicate by content", content="a" * 64), 0)
        rejected = self.face(alternative, self.image("explicitly rejected"), 0)
        record_person_rejection(self.conn, [rejected], alternate)
        self.face(alternative, self.image("one genuine alternative example"), 0)
        self.assertEqual(self.issue("similar_name", face_id=subject), [])

    def test_previously_rejected_name_does_not_return_or_promote_runner_up(self):
        source = self.cluster(self.person("Nora"))
        alternative_person = self.person("Nola")
        alternative = self.cluster(alternative_person)
        runner_up = self.cluster(self.person("Nona"))
        probe = self.face(source, self.image("subject"), 0)
        self.face(source, self.image("own"), 1)
        for number in range(2):
            self.face(alternative, self.image(f"alternative-{number}"), 0, trusted=alternative_person)
            example = self.face(runner_up, self.image(f"runner-up-{number}"))
            vector = np.zeros(512, dtype=np.float32)
            vector[0], vector[2] = 0.8, 0.6
            self.conn.execute("UPDATE face SET embedding = ? WHERE id = ?", (vector.tobytes(), example))
        self.assertEqual(self.issue("similar_name", face_id=probe)[0]["target_person_id"], alternative_person)
        record_person_rejection(self.conn, [probe], alternative_person)
        self.assertEqual(self.issue("similar_name", face_id=probe), [])

    def test_similar_name_is_withheld_when_person_already_appears_elsewhere_in_photo(self):
        source = self.cluster(self.person("Leni"))
        alternative_person = self.person("Lena")
        alternative = self.cluster(alternative_person)
        photo = self.image("shared-photo", visual="same pixels")
        probe = self.face(source, photo, 0)
        self.face(source, self.image("own"), 1)
        for number in range(2):
            self.face(alternative, self.image(f"alternative-{number}"), 0, trusted=alternative_person)
        self.assertEqual(self.issue("similar_name", face_id=probe)[0]["target_person_id"], alternative_person)
        other = self.face(alternative, photo, 0, box=(100, 0, 40, 40), trusted=alternative_person)
        self.assertEqual(self.issue("similar_name", face_id=probe), [])
        self.conn.execute("DELETE FROM face WHERE id = ?", (other,))
        copy = self.image("shared-photo-copy", visual="same pixels")
        self.face(alternative, copy, 0, box=(100, 0, 40, 40), trusted=alternative_person)
        self.assertEqual(self.issue("similar_name", face_id=probe), [])

    def test_trusted_duplicate_is_counterevidence_without_counting_as_a_new_capture(self):
        person = self.person("Andrea")
        cluster = self.cluster(person)
        for number in range(3):
            self.face(cluster, self.image(f"verified-{number}"), 0, trusted=person)
        base = self.image("verified-new-appearance", visual="copy")
        duplicate = self.image("duplicate", visual="copy")
        self.face(cluster, base, 1, trusted=person)
        overlapping = self.face(cluster, duplicate, 1, box=(2, 2, 38, 38))
        other = self.face(cluster, base, 2, box=(90, 0, 40, 40))
        self.assertEqual(self.issue("outlier", face_id=overlapping), [])
        self.assertEqual(self.issue("outlier", face_id=other)[0]["reason_code"], "isolated_face")
        self.assertEqual(len(self.issue("same_photo", face_id=other)), 1)

    def test_outliers_use_independent_coherent_own_person_and_group_off_pattern_faces(self):
        person = self.person("Mina")
        ordinary, unusual = self.cluster(person), self.cluster(person)
        refs = [self.face(ordinary, self.image(f"own-{i}"), 0, trusted=person) for i in range(4)]
        isolated = self.face(ordinary, self.image("isolated"), 2)
        group = [self.face(unusual, self.image(f"unusual-{i}"), 1) for i in range(2)]
        blank = self.face(ordinary, self.image("no embedding"))
        hints = self.issue("outlier")
        self.assertEqual({item["reason_code"] for item in hints}, {"isolated_face", "unusual_cluster"})
        self.assertEqual([face["face_id"] for face in hints[0]["faces"]], [isolated])
        self.assertEqual([face["face_id"] for face in hints[1]["faces"]], group)
        self.assertEqual(hints[1]["reference_face_ids"], refs[:3])
        self.assertEqual(hints[1]["id"], self.issue("outlier", face_id=group[1])[0]["id"])
        self.assertEqual(self.issue("outlier", face_id=blank), [])

        set_trusted_person(self.conn, [group[0]], person, True)
        self.assertEqual(self.issue("outlier", face_id=group[1]), [])

    def test_late_profile_reference_can_explain_an_isolated_face_or_group(self):
        person = self.person("Andrea")
        main, unusual, alternative = [self.cluster(person) for _ in range(3)]
        for number in range(4):
            self.face(main, self.image(f"early-{number}"), 0, trusted=person)
        isolated = self.face(main, self.image("single-new-appearance"), 1)
        first = self.face(unusual, self.image("small-group-a"), 2)
        second = self.face(unusual, self.image("small-group-b"), 2)
        with patch.object(review, "_MAX_REFS", 4):
            self.assertEqual(self.issue("outlier", face_id=isolated)[0]["reason_code"], "isolated_face")
            self.assertEqual(
                [face["face_id"] for face in self.issue("outlier", face_id=first)[0]["faces"]], [first, second]
            )
            self.face(alternative, self.image("same-appearance-as-single"), 1, trusted=person)
            self.face(alternative, self.image("same-appearance-as-group"), 2, trusted=person)

            self.assertEqual(self.issue("outlier", face_id=isolated), [])
            self.assertEqual(self.issue("outlier", face_id=first), [])

    def test_late_same_person_support_vetoes_similar_name_warning(self):
        person = self.person("Mira")
        other = self.person("Myra")
        main, other_cluster = self.cluster(person), self.cluster(other)
        for number in range(3):
            self.face(main, self.image(f"reference-{number}"), 0, trusted=person)
        probe = self.face(main, self.image("new-appearance"), 1)
        self.face(other_cluster, self.image("lookalike-one"), 1, trusted=other)
        self.face(other_cluster, self.image("lookalike-two"), 1, trusted=other)
        with patch.object(review, "_MAX_REFS", 3):
            self.assertEqual(self.issue("similar_name", face_id=probe)[0]["target_person_id"], other)
            self.face(main, self.image("confirmed-new-appearance"), 1, trusted=person)
            self.assertEqual(self.issue("similar_name", face_id=probe), [])

    def test_incomplete_name_universe_or_shortlist_cannot_choose_a_runner_up(self):
        owner = self.person("Leni")
        stronger_target = self.person("Lenu")
        weaker_target = self.person("Lena")
        # Move the best name behind two unrelated rows by assigning it a later ID.
        self.conn.execute("DELETE FROM person WHERE id = ?", (stronger_target,))
        self.person("Unrelated Person")
        stronger_target = self.person("Lenu")
        source = self.cluster(owner)
        probe = self.face(source, self.image("probe"), 0)
        self.face(source, self.image("source-reference"), 1, trusted=owner)
        preferred, weak = self.cluster(stronger_target), self.cluster(weaker_target)
        for index in range(2):
            self.face(preferred, self.image(f"preferred-{index}"), 0, trusted=stronger_target)
            face = self.face(weak, self.image(f"weaker-{index}"), trusted=weaker_target)
            vector = np.zeros(512, dtype=np.float32)
            vector[[0, 2]] = [0.8, 0.6]
            self.conn.execute("UPDATE face SET embedding = ? WHERE id = ?", (vector.tobytes(), face))
        self.conn.commit()
        self.assertEqual(self.issue("similar_name", face_id=probe)[0]["target_person_id"], stronger_target)
        for setting, cap in (("_MAX_NAMES", 3), ("_MAX_SIMILAR_NAMES", 1)):
            with self.subTest(setting=setting), patch.object(review, setting, cap):
                result = review.list_assignment_review(face_id=probe)
                self.assertTrue(result["comparison_limited"])
                self.assertEqual(result["items"], [])

    def test_legacy_majority_only_appears_in_neutral_opt_in_comparison(self):
        owner = self.person("Andrea")
        original, contaminant = self.cluster(owner), self.cluster(owner)
        good = self.face(original, self.image("actual-person"), 0)
        wrong = [self.face(contaminant, self.image(f"incorrect-person-{i}"), 1) for i in range(6)]
        self.assertEqual(self.issue("outlier"), [])
        [hint] = review.list_profile_comparisons(person_id=owner)["items"]
        self.assertEqual(hint["kind"], "profile_comparison")
        self.assertNotIn("target_person_id", hint)
        samples = {face["face_id"] for key in ("faces", "comparison_faces") for face in hint[key]}
        self.assertEqual(samples, {good, *wrong})

    def test_profile_comparison_is_bounded_and_fingerprints_members_beyond_previews(self):
        owner = self.person("Andrea")
        group = self.cluster(owner)
        confirmed = [self.face(group, self.image(f"trusted-{i}"), 0, trusted=owner) for i in range(10)]
        wrong = [self.face(group, self.image(f"contradiction-{i}"), 1) for i in range(20)]
        self.conn.commit()
        [hint] = review.list_profile_comparisons(person_id=owner)["items"]
        self.assertEqual(hint["cohort_face_count"], len(wrong))
        self.assertEqual(hint["comparison_face_count"], len(confirmed))
        self.assertEqual(len(hint["faces"]), review._COMPARISON_EXAMPLES)
        [scoped] = review.list_profile_comparisons(face_id=wrong[-1])["items"]
        self.assertEqual(scoped["id"], hint["id"])
        self.assertIn(wrong[-1], {face["face_id"] for face in scoped["faces"]})
        self.assertEqual(scoped["comparison_faces"], hint["comparison_faces"])
        self.assertTrue(dismiss_evidence(hint["id"]))
        regrouped = self.cluster(owner)
        self.conn.execute("UPDATE face SET cluster_id = ? WHERE id = ?", (regrouped, wrong[-1]))
        self.conn.commit()
        self.assertEqual(review.list_profile_comparisons(person_id=owner)["items"], [])
        self.conn.execute("UPDATE face SET bbox_x = 18 WHERE id = ?", (wrong[-1],))
        self.conn.commit()
        [changed] = review.list_profile_comparisons(person_id=owner)["items"]
        self.assertNotEqual(hint["id"], changed["id"])
        with patch.object(review, "_MAX_COMPARISON_REFS", 29):
            result = review.list_profile_comparisons(person_id=owner)
        self.assertEqual(result["items"], [])
        self.assertTrue(result["comparison_limited"])

    def test_image_quality_only_withholds_isolated_visual_warning(self):
        owner = self.person("Andrea")
        group = self.cluster(owner)
        for index in range(3):
            self.face(group, self.image(f"verified-{index}"), 0, trusted=owner)
        photo = self.image("reduced-comparison-quality")
        probe = self.face(group, photo, 1)
        self.assertEqual(self.issue("outlier", face_id=probe)[0]["reason_code"], "isolated_face")
        self.conn.execute("UPDATE face SET comparison_quality = ? WHERE id = ?", (LIMITED_COMPARISON_QUALITY, probe))
        self.assertEqual(self.issue("outlier", face_id=probe), [])
        [neutral] = review.list_profile_comparisons(person_id=owner)["items"]
        self.assertTrue(neutral["has_limited_quality"])
        self.assertEqual(neutral["faces"][0]["face_id"], probe)
        self.face(group, photo, box=(100, 5, 40, 40))
        record_person_rejection(self.conn, [probe], owner)
        self.assertEqual(len(self.issue("same_photo", face_id=probe)), 1)
        self.assertEqual(len(self.issue("recurrence", face_id=probe)), 1)

    def test_review_and_grouping_use_same_capture_rules_for_utc_and_conflicts(self):
        owner = self.person("Mina")
        group = self.cluster(owner)
        first = self.image("one", time="2026-01-01T12:00:00")
        second = self.image("two", time="2026-01-01T12:00:02")
        self.face(group, first, 0)
        self.face(group, second, 0)
        query = review._face_query(review._table_names(self.conn))

        def compare():
            pair = [review._Face(row) for row in self.conn.execute(query + " ORDER BY f.id")]
            return review._same_capture(*pair)

        self.assertTrue(compare())
        self.conn.execute("UPDATE image SET capture_time_source = 'conflict' WHERE id = ?", (second,))
        self.assertFalse(compare())
        self.conn.execute("UPDATE image SET visual_hash = 'exact same pixels' WHERE id IN (?, ?)", (first, second))
        self.assertTrue(compare())

    def test_limited_profile_withholds_appearance_warnings_but_retains_rejection(self):
        person = self.person("Ben")
        main = self.cluster(person)
        for number in range(4):
            self.face(main, self.image(f"reference-{number}"), 0, trusted=person)
        probe = self.face(main, self.image("probe"), 1)
        self.conn.commit()
        with patch.object(review, "_MAX_REFS", 3), patch.object(review, "_MAX_PROFILE_REFS", 4):
            result = review.list_assignment_review(face_id=probe)
            self.assertEqual(result["items"], [])
            self.assertFalse(result["complete"])
            self.assertTrue(result["comparison_limited"])
            record_person_rejection(self.conn, [probe], person)
            self.assertEqual(len(self.issue("recurrence", face_id=probe)), 1)

    def test_mixed_pair_requires_three_trusted_captures_and_no_other_support(self):
        person = self.person("Andrea")
        cluster = self.cluster(person)
        for number in range(2):
            self.face(cluster, self.image(f"reference-{number}"), 0, trusted=person)
        first = self.face(cluster, self.image("unusual-first"), 1)
        second = self.face(cluster, self.image("unusual-second", visual="image copy"), 1)
        self.assertEqual(self.issue("outlier"), [])

        self.face(cluster, self.image("reference-third"), 0, trusted=person)
        [hint] = self.issue("outlier")
        self.assertEqual(hint["reason_code"], "mixed_cluster_pair")
        self.assertEqual([face["face_id"] for face in hint["faces"]], [first, second])
        self.assertEqual(self.issue("outlier", face_id=second)[0]["id"], hint["id"])

        self.face(cluster, self.image("valid alternative mode"), 1)
        self.assertEqual(self.issue("outlier"), [])

    def test_mixed_pair_appearing_after_the_reference_shortlist_is_reviewable(self):
        person = self.person("Andrea")
        cluster = self.cluster(person)
        for number in range(5):
            self.face(cluster, self.image(f"early-{number}"), 0, trusted=person)
        first = self.face(cluster, self.image("later-a"), 1)
        second = self.face(cluster, self.image("later-b"), 1)
        with patch.object(review, "_MAX_REFS", 4):
            [hint] = self.issue("outlier")
            self.assertEqual(hint["reason_code"], "mixed_cluster_pair")
            self.assertEqual([face["face_id"] for face in hint["faces"]], [first, second])
            self.assertEqual(self.issue("outlier", face_id=first)[0]["id"], hint["id"])
            self.face(cluster, self.image("later-confirmed-example"), 1, trusted=person)
            self.assertEqual(self.issue("outlier"), [])

    def test_group_warning_requires_more_than_a_single_common_neighbor(self):
        person = self.person("Mira")
        main, group = self.cluster(person), self.cluster(person)
        for number in range(4):
            self.face(main, self.image(f"main-{number}"), 2, trusted=person)
        for number, angle in enumerate((0, 48, -48)):
            vector = np.zeros(512, dtype=np.float32)
            vector[:2] = (np.cos(np.deg2rad(angle)), np.sin(np.deg2rad(angle)))
            face_id = self.face(group, self.image(f"group-{number}"))
            self.conn.execute("UPDATE face SET embedding = ? WHERE id = ?", (vector.tobytes(), face_id))
        self.assertEqual(self.issue("outlier"), [])

    def test_recurrence_and_exact_dismissal_are_read_only_for_the_detector(self):
        person = self.person("Ruth")
        cluster = self.cluster(person)
        recurrence = self.face(cluster, self.image("a"))
        clean = self.face(cluster, self.image("b"))
        record_person_rejection(self.conn, [recurrence], person)
        [old] = self.issue("recurrence")
        self.assertEqual(old["faces"][0]["face_id"], recurrence)
        self.assertTrue(dismiss_evidence(old["id"]))
        self.assertEqual(self.issue("recurrence"), [])
        self.assertEqual(self.issue("recurrence", include_dismissed=True)[0]["id"], old["id"])
        self.conn.execute("UPDATE face SET bbox_x = 13 WHERE id = ?", (recurrence,))
        [changed] = self.issue("recurrence")
        self.assertNotEqual(old["id"], changed["id"])
        self.assertEqual(review.get_assignment_review_face(clean)["assignment_origin"], "unknown")
        with closing(schema.get_conn()) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM face_person_rejection").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM assignment_review_dismissal").fetchone()[0], 1)

    def test_dismissals_survive_reclustering_under_the_same_person(self):
        person = self.person("Ruth")
        original, regrouped = self.cluster(person), self.cluster(person)
        photo = self.image("same photograph")
        first = self.face(original, photo)
        self.face(original, photo, box=(75, 4, 40, 40))
        record_person_rejection(self.conn, [first], person)
        self.conn.commit()
        first_page = review.list_assignment_review(person_id=person)
        self.assertEqual({item["kind"] for item in first_page["items"]}, {"recurrence", "same_photo"})
        for item in first_page["items"]:
            self.assertTrue(dismiss_evidence(item["id"]))

        self.conn.execute("UPDATE face SET cluster_id = ? WHERE id = ?", (regrouped, first))
        self.conn.commit()
        self.assertEqual(review.get_assignment_review_face(first)["cluster_id"], regrouped)
        self.assertEqual(review.list_assignment_review(person_id=person)["items"], [])
        same_items = review.list_assignment_review(person_id=person, include_dismissed=True)["items"]
        self.assertEqual([item["id"] for item in same_items], [item["id"] for item in first_page["items"]])

    def test_paginated_hints_and_reference_picker_stay_scoped(self):
        person = self.person("Eva")
        cluster = self.cluster(person)
        first, second, third = [self.face(cluster, self.image(label)) for label in ("first", "second", "third")]
        archived = self.face(cluster, self.image("retired"), status="not_face")
        record_person_rejection(self.conn, [first, second, third], person)
        self.conn.commit()
        with patch.object(review, "_MAX_SCAN", 2):
            result = review.list_assignment_review(limit=1)
            self.assertEqual(result["scanned_count"], 2)
            self.assertFalse(result["complete"])
            self.assertTrue(result["has_more"])
            self.assertEqual(result["total"], 2)
            self.assertEqual(result["next_scan_after"], second)
            self.assertEqual(result["items"][0]["faces"][0]["face_id"], first)
            self.assertEqual(review.list_assignment_review(offset=1)["items"][0]["faces"][0]["face_id"], second)
            last = review.list_assignment_review(person_id=person, scan_after=result["next_scan_after"])
            self.assertTrue(last["complete"])
            self.assertIsNone(last["next_scan_after"])
            self.assertEqual(last["items"][0]["faces"][0]["face_id"], third)
            self.assertEqual(self.issue("recurrence", face_id=third)[0]["faces"][0]["face_id"], third)
        self.assertIsNone(review.get_assignment_review_face(archived))
        set_trusted_person(self.conn, [third], person, True)
        self.conn.commit()
        references = review.list_assignment_review_references(person_id=person, limit=1)
        self.assertTrue(references["has_more"])
        self.assertEqual(references["total"], 3)
        self.assertEqual(references["items"][0]["face_id"], third)
        self.assertTrue(references["items"][0]["is_trusted"])


if __name__ == "__main__":
    unittest.main()
