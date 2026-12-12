"""The synthetic scale library generator: shapes, integrity and a few real reads.

CI fixtures hold a dozen faces, so scale and data-shape bugs only showed up
against a real library. ``scripts/scale-library.py`` builds such a library from
a seed; this test runs its small size and checks that every shape it promises
is present, that SQLite is consistent, and that the backend can serve the
main reads on it.
"""

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
GENERATOR = ROOT / "scripts" / "scale-library.py"
PROFILER = ROOT / "scripts" / "library-profile.py"


def run(*command, env=None):
    result = subprocess.run(
        [sys.executable, *map(str, command)], capture_output=True, text=True, env=env, timeout=120, check=False,
    )
    if result.returncode:
        raise AssertionError(f"{command} failed:\n{result.stdout}\n{result.stderr}")
    return result.stdout


def cosine_distance(a, b):
    return 1.0 - float(a @ b)


class ScaleLibraryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._folder.cleanup)
        cls.root = Path(cls._folder.name) / "library"
        cls.summary = json.loads(run(GENERATOR, cls.root, "--size", "small").strip().splitlines()[-1])
        cls.manifest = json.loads((cls.root / "scale-library.json").read_text(encoding="utf-8"))
        cls.conn = sqlite3.connect(cls.root / "database.sqlite")
        cls.addClassCleanup(cls.conn.close)

    def scalar(self, sql, *params):
        return self.conn.execute(sql, params).fetchone()[0]

    def test_database_is_consistent(self):
        self.assertEqual(self.conn.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
        self.assertEqual(self.conn.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_counts_match_the_summary(self):
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM face"), self.summary["faces"])
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM image"), self.summary["photos"])
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM person"), self.summary["persons"])
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM image_location"), self.summary["photo_locations"])
        self.assertGreaterEqual(self.summary["faces"], 2000)
        self.assertEqual(self.summary["unnamed_faces"] + self.summary["named_faces"]
                         + sum(self.summary["archived_faces"].values()), self.summary["faces"])

    def test_embeddings_are_stored_like_the_app_stores_them(self):
        from backend.models.embedding_space import CANONICAL_EMBEDDING_SPACE

        spaces = {row[0] for row in self.conn.execute("SELECT DISTINCT embedding_space FROM face")}
        self.assertEqual(spaces, {CANONICAL_EMBEDDING_SPACE})
        sizes = {row[0] for row in self.conn.execute("SELECT DISTINCT length(embedding) FROM face")}
        self.assertEqual(sizes, {512 * 4})
        blobs = [row[0] for row in self.conn.execute("SELECT embedding FROM face LIMIT 400")]
        vectors = np.vstack([np.frombuffer(blob, dtype=np.float32) for blob in blobs])
        np.testing.assert_allclose(np.linalg.norm(vectors, axis=1), 1.0, atol=1e-5)

    def test_unnamed_groups_have_a_heavy_tail(self):
        sizes = [row[0] for row in self.conn.execute("""
            SELECT COUNT(*) FROM face f JOIN cluster c ON c.id = f.cluster_id
            WHERE f.review_status = 'active' AND c.person_id IS NULL GROUP BY c.id""")]
        self.assertGreaterEqual(len(sizes), 300)
        self.assertGreater(sum(1 for size in sizes if size <= 3) / len(sizes), 0.85)
        self.assertGreater(max(sizes), 100)
        self.assertTrue(any(11 <= size <= 100 for size in sizes))

    def test_named_persons_are_split_into_subgroups(self):
        counts = [row[0] for row in self.conn.execute(
            "SELECT COUNT(*) FROM cluster WHERE person_id IS NOT NULL GROUP BY person_id")]
        self.assertEqual(len(counts), self.summary["persons"])
        self.assertGreaterEqual(max(counts), 10)
        self.assertEqual(self.scalar(
            "SELECT COUNT(*) FROM cluster WHERE person_id IS NOT NULL AND person_id NOT IN (SELECT id FROM person)"), 0)
        # The unnamed pool also contains faces of the named persons.
        self.assertGreater(self.scalar("SELECT COUNT(*) FROM cluster_person_suggestion"), 0)

    def test_person_names_have_ambiguous_first_names_and_name_parts(self):
        rows = self.conn.execute("SELECT first_name, COUNT(*) FROM person GROUP BY first_name HAVING COUNT(*) > 1").fetchall()
        self.assertIn(("Anna", 2), rows)
        self.assertGreater(self.scalar("SELECT COUNT(*) FROM person WHERE last_name IS NOT NULL"), 3)
        self.assertGreater(self.scalar("SELECT COUNT(*) FROM person WHERE nickname IS NOT NULL"), 0)
        self.assertGreater(self.scalar("SELECT COUNT(*) FROM person WHERE name_needs_review = 1"), 0)

    def test_embeddings_have_the_distances_of_real_faces(self):
        outlier_clusters = set(self.manifest["special"]["outlier_cluster_ids"])
        rows = self.conn.execute("""
            SELECT f.cluster_id, c.person_id, f.embedding FROM face f JOIN cluster c ON c.id = f.cluster_id
            WHERE c.person_id IS NOT NULL""").fetchall()
        by_cluster, owner = {}, {}
        for cluster_id, person_id, blob in rows:
            by_cluster.setdefault(cluster_id, []).append(np.frombuffer(blob, dtype=np.float32))
            owner[cluster_id] = person_id
        centroids = {}
        for cluster_id, vectors in by_cluster.items():
            mean = np.mean(vectors, axis=0)
            centroids[cluster_id] = mean / np.linalg.norm(mean)
        same, person_centers = [], {}
        for person_id in set(owner.values()):
            members = [c for c, p in owner.items() if p == person_id and c not in outlier_clusters and len(by_cluster[c]) >= 3]
            for i, first in enumerate(members):
                same.extend(cosine_distance(centroids[first], centroids[other]) for other in members[i + 1:])
            faces = [v for c, p in owner.items() if p == person_id and c not in outlier_clusters for v in by_cluster[c]]
            mean = np.mean(faces, axis=0)
            person_centers[person_id] = mean / np.linalg.norm(mean)
        self.assertGreater(len(same), 20)
        self.assertTrue(0.04 < float(np.median(same)) < 0.22, np.median(same))
        centers = list(person_centers.values())
        gaps = [cosine_distance(a, b) for i, a in enumerate(centers) for b in centers[i + 1:]]
        self.assertGreater(min(gaps), 0.7)
        # The outlier person: a coherent foreign group far from the person's majority.
        foreign = [v for c in outlier_clusters for v in by_cluster[c]]
        self.assertGreaterEqual(len(foreign), self.manifest["special"]["outlier_foreign_faces"])
        foreign_center = np.mean(foreign, axis=0)
        foreign_center /= np.linalg.norm(foreign_center)
        self.assertGreater(cosine_distance(foreign_center, person_centers[self.manifest["special"]["outlier_person_id"]]), 0.7)
        self.assertLess(len(foreign), sum(len(v) for c, v in by_cluster.items() if owner[c] == 1) / 2)

    def test_archive_and_decision_tables_are_filled(self):
        statuses = dict(self.conn.execute("SELECT review_status, COUNT(*) FROM face GROUP BY review_status").fetchall())
        self.assertGreater(statuses.get("not_face", 0), 0)
        self.assertGreater(statuses.get("unknown_person", 0), 0)
        self.assertGreater(self.scalar("SELECT COUNT(*) FROM face WHERE is_manual = 1"), 0)
        provenance = {row[0] for row in self.conn.execute("SELECT DISTINCT provenance FROM face_assignment_metadata")}
        self.assertEqual(provenance, {"manual", "accepted", "automatic"})
        self.assertGreater(self.scalar("SELECT COUNT(*) FROM face_assignment_metadata WHERE trusted_person_id IS NOT NULL"), 0)
        for table in ("face_person_rejection", "face_pair_separation", "face_action_history", "image_favorite"):
            self.assertGreater(self.scalar(f"SELECT COUNT(*) FROM {table}"), 0, table)

    def test_photos_have_bursts_groups_and_one_face_per_identity(self):
        self.assertGreaterEqual(self.scalar("SELECT MAX(n) FROM (SELECT COUNT(*) n FROM face GROUP BY image_id)"), 3)
        self.assertEqual(self.scalar("""
            SELECT COUNT(*) FROM (SELECT f.image_id FROM face f JOIN cluster c ON c.id = f.cluster_id
            WHERE c.person_id IS NOT NULL GROUP BY f.image_id, c.person_id HAVING COUNT(*) > 1)"""), 0)
        shots = self.conn.execute("""
            SELECT directory, captured_at FROM image WHERE captured_at IS NOT NULL
            AND id IN (SELECT image_id FROM face) ORDER BY directory, captured_at""").fetchall()
        from datetime import datetime

        close = sum(1 for (d1, t1), (d2, t2) in zip(shots, shots[1:])
                    if d1 == d2 and (datetime.fromisoformat(t2) - datetime.fromisoformat(t1)).total_seconds() <= 3)
        self.assertGreater(close, 20)
        self.assertGreater(self.scalar("SELECT COUNT(*) FROM image WHERE latitude IS NOT NULL"), 0)
        self.assertGreater(self.scalar("SELECT COUNT(*) FROM image WHERE captured_at IS NULL"), 0)

    def test_symlink_alias_registers_photos_under_both_paths(self):
        alias = self.root / "photos" / "alias"
        self.assertTrue(alias.is_symlink())
        self.assertEqual(alias.resolve(), (self.root / "photos" / "real").resolve())
        duplicated = self.conn.execute(
            "SELECT image_id FROM image_location GROUP BY image_id HAVING COUNT(*) > 1").fetchall()
        self.assertEqual(len(duplicated), self.summary["alias_photos"])
        paths = [row[0] for row in self.conn.execute(
            "SELECT path FROM image_location WHERE image_id = ? ORDER BY id", (duplicated[0][0],))]
        self.assertTrue(paths[1].startswith(str(alias)))
        self.assertTrue(os.path.samefile(paths[0], paths[1]))
        for (path,) in self.conn.execute("SELECT path FROM image_location"):
            self.assertTrue(os.path.isfile(path), path)

    def test_library_looks_finished_to_the_app(self):
        from backend.services.storage import CLUSTERING_RECIPE_VERSION

        settings = dict(self.conn.execute("SELECT key, value FROM app_settings").fetchall())
        self.assertEqual(settings["clustering_recipe"], f"{CLUSTERING_RECIPE_VERSION}:current")
        self.assertEqual(settings["last_seen_changelog_version"], (ROOT / "VERSION").read_text().strip())
        self.assertEqual(settings["automatic_update_checks"], "0")
        generation, processed = self.conn.execute(
            "SELECT generation, processed_generation FROM person_suggestion_state").fetchone()
        self.assertEqual(generation, processed)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM image WHERE metadata_scanned_at IS NULL"), 0)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM image_location WHERE search_path_key IS NULL"), 0)

    def test_legacy_recipe_flag_makes_the_app_upgrade(self):
        from backend.services.storage import CLUSTERING_RECIPE_VERSION

        legacy = Path(self._folder.name) / "legacy"
        run(GENERATOR, legacy, "--size", "small", "--legacy-recipe")
        with closing(sqlite3.connect(legacy / "database.sqlite")) as conn:
            value = conn.execute("SELECT value FROM app_settings WHERE key = 'clustering_recipe'").fetchone()
        expected = None if CLUSTERING_RECIPE_VERSION == 1 else f"{CLUSTERING_RECIPE_VERSION - 1}:current"
        self.assertEqual(value[0] if value else None, expected)

    def test_generator_refuses_to_touch_other_libraries(self):
        other = Path(self._folder.name) / "other"
        other.mkdir()
        (other / "database.sqlite").write_bytes(b"not generated here")
        result = subprocess.run([sys.executable, GENERATOR, other, "--force"], capture_output=True, text=True, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((other / "database.sqlite").read_bytes(), b"not generated here")

    def test_profile_contains_only_aggregates(self):
        text = run(PROFILER, self.root / "database.sqlite")
        profile = json.loads(text)
        self.assertEqual(profile["counts"]["faces"], self.summary["faces"])
        self.assertEqual(profile["counts"]["persons"], self.summary["persons"])
        self.assertEqual(sum(profile["unnamed_cluster_size_histogram"].values()), self.summary["unnamed_clusters"])
        for private in (*self.manifest["special"]["person_names"], str(self.root), "/", ".jpg", "IMG_"):
            self.assertNotIn(private, text)

        def numbers_only(value):
            if isinstance(value, dict):
                return all(numbers_only(item) for item in value.values())
            return isinstance(value, int)

        self.assertTrue(numbers_only({key: value for key, value in profile.items() if key != "profile_version"}))

    def test_backend_serves_the_main_reads(self):
        script = (
            "import json\n"
            "from fastapi.testclient import TestClient\n"
            "from backend import app\n"
            "client = TestClient(app.app)\n"
            "paths = ['/api/clusters-overview', '/api/persons', '/api/person-suggestions',\n"
            "         '/api/image-renames?limit=25', '/api/image-renames/count', '/api/folders']\n"
            "result = {}\n"
            "for path in paths:\n"
            "    response = client.get(path)\n"
            "    result[path] = [response.status_code, response.json() if response.status_code == 200 else response.text[:300]]\n"
            "print(json.dumps(result))\n"
        )
        env = {**os.environ, "FACE_MANAGER_DATA_DIR": str(self.root)}
        result = json.loads(run("-c", script, env=env).strip().splitlines()[-1])
        for path, (status, _) in result.items():
            self.assertEqual(status, 200, f"{path}: {result[path][1]}")
        self.assertEqual(result["/api/image-renames/count"][1]["total"], self.summary["rename_candidates"])
        self.assertEqual(len(result["/api/persons"][1]), self.summary["persons"])
        self.assertEqual(len(result["/api/image-renames?limit=25"][1]["items"]), 25)
        self.assertGreater(len(result["/api/person-suggestions"][1]), 0)
        self.assertGreater(len(result["/api/clusters-overview"][1]["clusters"]), 100)


if __name__ == "__main__":
    unittest.main()
