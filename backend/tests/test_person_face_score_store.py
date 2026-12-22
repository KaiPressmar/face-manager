"""The stored copy of the face scores: exact round trip, strict keys and safe failure."""

import gzip
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import numpy as np

from backend.db import schema
from backend.services import person_face_score_store as store
from backend.services import person_face_scoring as scoring
from backend.services import suggestion_inputs

ROOT = Path(__file__).resolve().parents[2]


def _snapshot(epoch="old-epoch", inputs=123456789012345678901234567890):
    proposal = scoring._Proposal(
        face_id=7,
        image_id=3,
        cluster_id=None,
        person_id=2,
        confidence=np.float32(0.75),
        distance=0.1234,
        votes=np.int64(8),
        neighbours=9,
        margin=0.21,
        kth_similarity=0.66,
        box=(10, 12.5, 50, 50.25),
    )
    outlier = scoring._Outlier(
        face_id=4,
        image_id=1,
        cluster_id=5,
        score=0.91,
        mode_distance=0.5,
        agreement=0.2,
        margin=-0.1,
        reason_code="foreign_group",
        related_person_id=3,
        suggested_person_id=None,
        group_id=5,
        distance_to_core=0.75,
    )
    group = scoring._ForeignGroup(
        group_id=5,
        faces=[(4, 1), (6, 2)],
        distance_to_core=0.75,
        core_face_count=12,
        nearest_other_person_id=3,
        nearest_other_distance=0.8,
    )
    return scoring._Snapshot(
        epoch,
        41,
        {2: [proposal]},
        {2: scoring._digest(2, [7])},
        {2: [outlier], 3: []},
        {"named_faces": 2, "scored_faces": 1, "seconds": 1.5},
        foreign_groups={2: [group]},
        named={4: (2, True, 10, 10.5, 50, 50, "space"), 9: (3, False, 1.0, 2.0, 3.0, 4.0, None)},
        inputs=inputs,
        cores={2: scoring._Core(face_count=12, confirmed=False, preview=[(8, 4), (9, 5)])},
    )


class PersonFaceScoreStoreTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        database = patch.object(schema, "DB_PATH", str(self.directory / "database.sqlite"))
        database.start()
        self.addCleanup(database.stop)

    def _rewrite(self, transform):
        path = store.store_path()
        path.write_bytes(transform(path.read_bytes()))

    def test_round_trip_keeps_the_content_and_takes_the_current_epoch(self):
        original = _snapshot()
        self.assertTrue(store.save_snapshot(original))
        self.assertEqual(store.store_path(), self.directory / "cache" / store.FILE_NAME)
        self.assertEqual([path.name for path in store.store_path().parent.iterdir()], [store.FILE_NAME])
        loaded = store.load_snapshot("new-epoch", 44, original.inputs)
        self.assertEqual((loaded.epoch, loaded.generation, loaded.inputs), ("new-epoch", 44, original.inputs))
        for name in ("proposals", "digests", "outliers", "foreign_groups", "named", "stats", "cores"):
            self.assertEqual(getattr(loaded, name), getattr(original, name), name)
        self.assertEqual(loaded.cores[2].preview, [(8, 4), (9, 5)])
        self.assertIsInstance(loaded.proposals[2][0].box, tuple)
        self.assertEqual(loaded.foreign_groups[2][0].faces, [(4, 1), (6, 2)])
        self.assertIsInstance(loaded.named[4], tuple)
        self.assertIs(loaded.proposal(2, 7), loaded.proposals[2][0])

    def test_a_snapshot_with_pending_outliers_is_not_stored(self):
        pending = _snapshot()
        pending.outliers = None
        self.assertFalse(store.save_snapshot(pending))
        self.assertFalse(store.store_path().exists())

    def test_the_in_memory_index_is_not_stored_and_format_1_still_loads(self):
        original = _snapshot()
        original.index = object()  # Incremental-scoring state stays in memory (person_face_score_index).
        self.assertTrue(store.save_snapshot(original))
        with gzip.open(store.store_path(), "rt") as handle:
            header = json.loads(handle.readline())
        self.assertEqual((store.FORMAT, header["format"]), (2, 2))
        loaded = store.load_snapshot("e", 1, original.inputs)
        self.assertIsNone(loaded.index)
        self.assertEqual(loaded.proposals, original.proposals)
        # Files from before the candidate order by face id were scored with another tie rule.
        self.assertIn("_CANDIDATE_ORDER", store.algorithm_version())

    def test_other_inputs_algorithm_or_library_are_not_used(self):
        original = _snapshot()
        store.save_snapshot(original)
        self.assertIsNone(store.load_snapshot("e", 1, original.inputs + 1))
        with patch.object(store, "APP_VERSION", "0.0.0-other"):
            self.assertIsNone(store.load_snapshot("e", 1, original.inputs))
        with patch.object(scoring, "MAX_DISTANCE", scoring.MAX_DISTANCE + 0.01):
            self.assertIsNone(store.load_snapshot("e", 1, original.inputs))
        with patch.object(schema, "DB_PATH", str(self.directory / "other.sqlite")):
            self.assertIsNone(store.load_snapshot("e", 1, original.inputs))
        # A mismatch is no damage: the file stays until the next pass replaces it.
        self.assertIsNotNone(store.load_snapshot("e", 1, original.inputs))
        self.assertFalse(store.save_snapshot(_snapshot(inputs=None)))

    def test_damaged_files_are_ignored_and_removed(self):
        original = _snapshot()
        damages = [
            lambda data: b"not gzip at all",
            lambda data: data[:-12],  # Cut off.
            lambda data: data[:20] + bytes(byte ^ 0xFF for byte in data[20:40]) + data[40:],
            lambda data: gzip.compress(gzip.decompress(data).rsplit(b"\n", 2)[0] + b"\n"),  # No end marker.
            lambda data: gzip.compress(gzip.decompress(data).replace(b'["proposals",2,[[7', b'["proposals",2,[[')),
            lambda data: gzip.compress(gzip.decompress(data).replace(b'["named"', b'["mystery"')),
            lambda data: gzip.compress(gzip.decompress(data).replace(b'["outliers",3,[]]\n', b"")),  # A lost record.
        ]
        for damage in damages:
            store.save_snapshot(original)
            self._rewrite(damage)
            with self.assertLogs(store.logger, "WARNING"):
                self.assertIsNone(store.load_snapshot("e", 1, original.inputs))
            self.assertFalse(store.store_path().exists())

    def test_oversized_files_are_neither_written_nor_read(self):
        original = _snapshot()
        with patch.object(store, "MAX_FILE_BYTES", 64), self.assertLogs(store.logger, "WARNING"):
            self.assertFalse(store.save_snapshot(original))
        self.assertFalse(store.store_path().exists())
        store.save_snapshot(original)
        with patch.object(store, "MAX_FILE_BYTES", 64), self.assertLogs(store.logger, "WARNING"):
            self.assertIsNone(store.load_snapshot("e", 1, original.inputs))
        store.save_snapshot(original)
        with patch.object(store, "MAX_DATA_BYTES", 300), self.assertLogs(store.logger, "WARNING"):
            self.assertIsNone(store.load_snapshot("e", 1, original.inputs))

    def test_a_failed_write_keeps_the_previous_file_and_leaves_no_partial_file(self):
        store.save_snapshot(_snapshot())
        with patch.object(store.os, "replace", side_effect=OSError("disk full")), self.assertLogs(store.logger):
            self.assertFalse(store.save_snapshot(_snapshot(inputs=5)))
        self.assertEqual([path.name for path in store.store_path().parent.iterdir()], [store.FILE_NAME])
        self.assertIsNotNone(store.load_snapshot("e", 1, _snapshot().inputs))
        store.discard_snapshot()
        self.assertFalse(store.store_path().exists())
        store.discard_snapshot()


_DIGEST_SCRIPT = """
from contextlib import closing
from backend.db import schema
from backend.services.suggestion_inputs import read_suggestion_inputs
with closing(schema.get_conn()) as conn:
    conn.execute("BEGIN")
    print(read_suggestion_inputs(conn, "epoch", 1).digest, hash("text"))
"""


class StableInputsDigestTest(unittest.TestCase):
    def test_the_inputs_digest_is_the_same_in_every_process(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(schema, "DB_PATH", str(Path(directory) / "database.sqlite")):
                schema.init_db()
                with closing(schema.get_conn()) as conn, conn:
                    person = conn.execute("INSERT INTO person(name) VALUES ('Anna')").lastrowid
                    named = conn.execute("INSERT INTO cluster(person_id) VALUES (?)", (person,)).lastrowid
                    unnamed = conn.execute("INSERT INTO cluster(person_id) VALUES (NULL)").lastrowid
                    for number, cluster in enumerate((named, named, unnamed)):
                        image = conn.execute(
                            "INSERT INTO image(path, directory, filename, content_hash, captured_at)"
                            " VALUES (?, '/Bilder/Sommer ä', ?, ?, '2024-05-01T12:00:00')",
                            (f"/Bilder/Sommer ä/{number}.jpg", f"{number}.jpg", f"hash-{number}"),
                        ).lastrowid
                        conn.execute(
                            "INSERT INTO face(image_id, cluster_id, embedding, bbox_x, bbox_y, bbox_w, bbox_h)"
                            " VALUES (?, ?, ?, 10, 10.5, 50, 50)",
                            (image, cluster, np.full(512, number + 1, dtype=np.float32).tobytes()),
                        )
                    conn.execute("INSERT INTO face_person_rejection(face_id, person_id) VALUES (3, ?)", (person,))
                suggestion_inputs._cache = None
                with closing(schema.get_conn()) as conn:
                    conn.execute("BEGIN")
                    here = suggestion_inputs.read_suggestion_inputs(conn, "x", 1).digest
                suggestion_inputs._cache = None
            outputs = []
            for seed in ("1", "2"):
                environment = dict(
                    os.environ, PYTHONHASHSEED=seed, FACE_MANAGER_DATA_DIR=directory, PYTHONPATH=str(ROOT)
                )
                result = subprocess.run(
                    [sys.executable, "-c", _DIGEST_SCRIPT],
                    cwd=ROOT,
                    env=environment,
                    capture_output=True,
                    text=True,
                    timeout=120,
                    check=True,
                )
                outputs.append(result.stdout.split())
        (first, first_hash), (second, second_hash) = outputs
        self.assertNotEqual(first_hash, second_hash)  # The seeds do change hash().
        self.assertEqual(first, second)
        self.assertEqual(int(first), here)


if __name__ == "__main__":
    unittest.main()
