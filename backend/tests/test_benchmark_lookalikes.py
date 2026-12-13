import importlib.util
import json
import sys
from pathlib import Path
import sqlite3
import tempfile
import unittest

import numpy as np

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "benchmark-face-lookalikes.py"
spec = importlib.util.spec_from_file_location("benchmark_face_lookalikes", SCRIPT)
bench = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = bench
spec.loader.exec_module(bench)

NAMES = ("Zeno Quirin", "Ysolde Marchetti")


def person(rng, center, count):
    return center + 0.03 * rng.standard_normal((count, 512)).astype(np.float32)


def synthetic(seed=1):
    """Two relatives 0.55 apart (cosine distance) and twelve unrelated persons."""
    rng = np.random.default_rng(seed)
    centers = np.linalg.qr(rng.standard_normal((512, 16)))[0].T.astype(np.float32)
    a = centers[0]
    b = 0.45 * a + np.sqrt(1 - 0.45 ** 2) * centers[1]
    return person(rng, a, 30), person(rng, b, 30), [person(rng, centers[2 + i], 12) for i in range(12)]


class PairParsingTest(unittest.TestCase):
    def test_parses_pairs_with_spaces(self):
        self.assertEqual(bench.parse_pairs(" Anna Maria : Bernd ,Clara:Dora"),
                         [("Anna Maria", "Bernd"), ("Clara", "Dora")])

    def test_rejects_malformed_pairs(self):
        for text in ("", "A", "A:", ":B", "A:B:C", "A:a", "A:B,", ",".join(f"a{i}:b{i}" for i in range(21))):
            with self.assertRaises(ValueError, msg=text):
                bench.parse_pairs(text)


class AggregationTest(unittest.TestCase):
    def test_aggregate_and_shares(self):
        total = bench.aggregate([{"none": 3, "relative": 1}, {"none": 1}])
        self.assertEqual(total, {"none": 4, "relative": 1})
        self.assertEqual(bench.shares(total), {"none": 80.0, "relative": 20.0})
        self.assertEqual(bench.shares({}), {})

    def test_family_file_lists_only_identity_labels(self):
        families = bench.load_families()
        self.assertIn("bush", families)
        for members in families.values():
            self.assertGreaterEqual(len(members), 2)
            self.assertTrue(all(name.replace("_", "").replace("-", "").isalnum() for name in members))


class EvaluateTest(unittest.TestCase):
    def test_mixed_groups_are_measured_with_and_without_the_split(self):
        first, second, others = synthetic()
        vectors = np.vstack([first, second, *others])
        labels = np.repeat(np.arange(2 + len(others)), [len(first), len(second), *map(len, others)])
        names = ["Rel_A", "Rel_B", *[f"Other_{i}" for i in range(len(others))]]
        corpus = bench.Corpus(vectors, labels, names, {"family": ["Rel_A", "Rel_B"]})
        report = bench.evaluate(corpus, seeds=1, with_grouping=False)
        baseline, split = report["mixed_group_baseline"], report["mixed_group_with_split"]
        self.assertEqual(baseline["stranger_k3_cases"], split["stranger_k3_cases"])
        self.assertGreater(split["stranger_k3_cases"], 0)
        self.assertEqual(baseline.get("stranger_k3_flagged_injected", 0), 0)
        self.assertEqual(split["stranger_k3_flagged_injected"], split["stranger_k3_injected"])
        self.assertEqual(split.get("stranger_k3_flagged_own", 0), 0)
        self.assertEqual(report["mixed_group_false_splits"],
                         {"single_person_groups": 2 + len(others), "faces": len(vectors), "false_splits": 0})


class PrivateReportTest(unittest.TestCase):
    def test_report_has_counts_only(self):
        report = bench.private_report([synthetic()], seeds=1)
        text = json.dumps(report)
        pair = report["pairs"][0]
        self.assertEqual((pair["faces_first"], pair["faces_second"]), (30, 30))
        self.assertAlmostEqual(pair["pair_centre_distance"], 0.55, delta=0.08)
        self.assertEqual(sum(pair["batch_suggestions"]["both_named"].values()), 30)
        for forbidden in ("/", "\\", ".sqlite", "George"):
            self.assertNotIn(forbidden, text)
        self.assertEqual(set(report["totals"]), {"both_named", "one_unknown"})

    def test_library_reader_never_leaks_names(self):
        first, second, others = synthetic()
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "database.sqlite"
            conn = sqlite3.connect(database)
            conn.executescript("""
                CREATE TABLE person (id INTEGER PRIMARY KEY, name TEXT);
                CREATE TABLE cluster (id INTEGER PRIMARY KEY, person_id INTEGER);
                CREATE TABLE face (id INTEGER PRIMARY KEY, cluster_id INTEGER, review_status TEXT,
                                   embedding_space TEXT, embedding BLOB);""")
            for index, (name, vectors) in enumerate([(NAMES[0], first), (NAMES[1], second),
                                                     *[(f"Other {i}", v) for i, v in enumerate(others)]], 1):
                conn.execute("INSERT INTO person VALUES (?, ?)", (index, name))
                conn.execute("INSERT INTO cluster VALUES (?, ?)", (index, index))
                conn.executemany("INSERT INTO face (cluster_id, review_status, embedding_space, embedding)"
                                 " VALUES (?, 'active', 'space', ?)",
                                 [(index, vector.astype(np.float32).tobytes()) for vector in vectors])
            conn.commit()
            conn.close()
            pairs = bench.parse_pairs(f"{NAMES[0].lower()}:{NAMES[1]},Nobody:Else")
            report = bench.private_report(bench.read_private_pairs(Path(directory), pairs), seeds=1)
            text = json.dumps(report)
        self.assertEqual(report["pairs"][0]["faces_first"], 30)
        self.assertEqual(report["pairs"][1]["error"], "a person has no usable faces")
        for forbidden in (*NAMES, "Other", "Nobody", directory, "database"):
            self.assertNotIn(forbidden, text)


if __name__ == "__main__":
    unittest.main()
