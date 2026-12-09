"""Pinned face model weights and the recorded embedding space."""

import hashlib
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

from backend.db import schema
from backend.db.migrations import LEGACY_EMBEDDING_SPACE
from backend.models import face_model
from backend.models.embedding_space import (
    CANONICAL_EMBEDDING_SPACE, PINNED_WEIGHT_SHA256, PREPROCESSING_VERSION, embedding_space_for,
)
from backend.services.pipeline import ImportProcessor

GOOD = {"detection": b"standard detector", "recognition": b"standard recognizer"}
GOOD_PINS = {task: hashlib.sha256(data).hexdigest() for task, data in GOOD.items()}


def write_pack(directory: Path, contents: dict[str, bytes], extra: tuple[str, ...] = ()) -> None:
    directory.mkdir(parents=True)
    for task, data in contents.items():
        (directory / face_model._BUFFALO_WEIGHTS[task]).write_bytes(data)
    for name in extra:
        (directory / name).write_bytes(b"unused")


class EmbeddingSpaceConstantTest(unittest.TestCase):
    def test_canonical_space_is_derived_from_pins_and_preprocessing(self):
        # Changing preprocessing or weights changes every embedding. Update this
        # literal only together with a migration or re-embedding of the library.
        expected = "det-5838f7fe0536+rec-4c06341c33c2+exif-upright-pillow-rgb-insightface-l2-f32le-512-v3"
        self.assertEqual(CANONICAL_EMBEDDING_SPACE, expected)
        self.assertEqual(LEGACY_EMBEDDING_SPACE, expected)
        self.assertEqual(
            CANONICAL_EMBEDDING_SPACE,
            embedding_space_for(PINNED_WEIGHT_SHA256["detection"], PINNED_WEIGHT_SHA256["recognition"]),
        )
        self.assertEqual(face_model._SHARED_PREPROCESSING_VERSION, PREPROCESSING_VERSION)
        self.assertEqual(PINNED_WEIGHT_SHA256, {
            "detection": "5838f7fe053675b1c7a08b633df49e7af5495cee0493c7dcf6697200b85b5b91",
            "recognition": "4c06341c33c2ca1f86781dab0e829f88ad5b64be9fba56e56bc9ebdefc619e43",
        })


class PinnedWeightsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.pack = self.root / "models" / "buffalo_l"
        for target, value in (
            ("get_data_root", Mock(return_value=self.root / "data")),
            ("PINNED_WEIGHT_SHA256", GOOD_PINS),
        ):
            override = patch.object(face_model, target, value)
            override.start()
            self.addCleanup(override.stop)

    def download(self, contents):
        def ensure_available(*_args):
            if not self.pack.exists():
                write_pack(self.pack, contents)
            return str(self.pack)
        return Mock(side_effect=ensure_available)

    def test_changed_standard_pack_is_set_aside_and_downloaded_again(self):
        write_pack(self.pack, {**GOOD, "recognition": b"tampered"}, extra=("genderage.onnx",))
        ensure = self.download(GOOD)

        with patch.object(face_model, "ensure_available", ensure), self.assertLogs("face_manager.face_model", "WARNING"):
            weights = face_model._verified_model_weights(self.pack, repair=True)

        ensure.assert_called_once_with("models", "buffalo_l")
        self.assertEqual(weights["recognition"].read_bytes(), GOOD["recognition"])
        rejected = list(self.pack.parent.glob("buffalo_l.invalid-*"))
        self.assertEqual(len(rejected), 1)
        self.assertEqual((rejected[0] / "w600k_r50.onnx").read_bytes(), b"tampered")
        self.assertTrue((rejected[0] / "genderage.onnx").exists())

    def test_only_the_newest_rejected_copy_is_kept(self):
        older = [self.pack.parent / f"buffalo_l.invalid-2020010{day}-000000" for day in (1, 2)]
        for path in older:
            write_pack(path, GOOD)
        unrelated = self.pack.parent / "buffalo_l.invalid-notes"
        unrelated.mkdir()
        write_pack(self.pack, {**GOOD, "detection": b"tampered"})

        newest = face_model._set_aside_model_pack(self.pack)

        self.assertEqual(sorted(self.pack.parent.glob("buffalo_l.invalid-2*")), [newest])
        self.assertEqual((newest / "det_10g.onnx").read_bytes(), b"tampered")
        self.assertTrue(unrelated.exists())
        self.assertFalse(self.pack.exists())

    def test_repeated_mismatch_fails_model_start_with_reason(self):
        write_pack(self.pack, {**GOOD, "detection": b"tampered"})
        ensure = self.download({**GOOD, "detection": b"still tampered"})

        with (
            patch.object(face_model, "ensure_available", ensure),
            patch.object(face_model, "_active_model", None),
            patch.object(face_model, "_last_provider_error", None),
            patch.object(face_model, "get_model") as load,
            self.assertLogs("face_manager.face_model", "WARNING"),
        ):
            with self.assertRaises(face_model.ModelWeightsInvalid):
                face_model.FaceModel()
            details = face_model.get_runtime_provider_details()

        load.assert_not_called()
        self.assertEqual((details["provider_state"], details["provider_reason"]), ("error", "model_weights_invalid"))
        self.assertEqual(ensure.call_count, 2)
        self.assertEqual(len(list(self.pack.parent.glob("buffalo_l.invalid-*"))), 1)

    def test_diagnostic_check_reports_mismatch_without_downloading(self):
        write_pack(self.pack, {**GOOD, "detection": b"tampered"})
        ensure = Mock()

        with (
            patch.object(face_model, "ensure_available", ensure),
            self.assertLogs("face_manager.face_model", "ERROR"),
            self.assertRaises(face_model.ModelWeightsInvalid),
        ):
            face_model._verified_model_weights(self.pack, repair=False)

        ensure.assert_not_called()
        self.assertTrue(self.pack.exists())

    def test_custom_pack_is_not_checked_against_pins(self):
        write_pack(self.pack, {"detection": b"custom", "recognition": b"custom"}, extra=("custom_extra.onnx",))

        with patch.object(face_model, "_pinned_weights_match") as verify:
            self.assertIsNone(face_model._verified_model_weights(self.pack, repair=True))

        verify.assert_not_called()

    def test_verified_hash_is_reused_until_the_file_changes(self):
        write_pack(self.pack, GOOD)
        weights = face_model._canonical_buffalo_weights(self.pack)

        with patch.object(face_model, "_hash_weight_file", wraps=face_model._hash_weight_file) as hashed:
            self.assertTrue(face_model._pinned_weights_match(weights))
            self.assertTrue(face_model._pinned_weights_match(weights))
            self.assertEqual(hashed.call_count, 2)
            self.assertTrue((self.root / "data" / "model-weight-hashes.json").is_file())

            weights["detection"].write_bytes(b"replaced later")
            with self.assertLogs("face_manager.face_model", "ERROR"):
                self.assertFalse(face_model._pinned_weights_match(weights))
            self.assertEqual(hashed.call_count, 3)

    def test_custom_pack_space_comes_from_its_weight_hashes(self):
        write_pack(self.pack, {"detection": b"custom det", "recognition": b"custom rec"})
        model = face_model.FaceModel.__new__(face_model.FaceModel)
        model._weights = None
        model._custom_embedding_space = None
        app = Mock(_face_manager_weight_assets=tuple(
            (task, self.pack / name, None) for task, name in face_model._BUFFALO_WEIGHTS.items()
        ))
        model._active = (app, face_model.CPU_PROVIDER)

        expected = embedding_space_for(
            hashlib.sha256(b"custom det").hexdigest(), hashlib.sha256(b"custom rec").hexdigest(),
        )
        self.assertEqual(model.embedding_space, expected)
        self.assertNotEqual(model.embedding_space, CANONICAL_EMBEDDING_SPACE)
        model._weights = {"detection": Path("x"), "recognition": Path("y")}
        self.assertEqual(model.embedding_space, CANONICAL_EMBEDDING_SPACE)


class StoredEmbeddingSpaceTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        override = patch.object(schema, "DB_PATH", str(Path(temporary.name) / "database.sqlite"))
        override.start()
        self.addCleanup(override.stop)
        schema.init_db(scan_sources=False)
        with closing(schema.get_conn()) as conn, conn:
            conn.executescript("""
                INSERT INTO image(id, path, directory, filename) VALUES (1, 'photo.jpg', '', 'photo.jpg');
                INSERT INTO cluster(id, label) VALUES (1, 'Cluster 1');
            """)

    def test_import_records_the_active_model_space(self):
        clusterer = Mock()
        clusterer.add_and_assign.return_value = ([1], None)
        model = Mock(embedding_space="det-a+rec-b+test")
        model.detect_and_embed.return_value = [{"bbox": (5, 5, 40, 40), "embedding": np.ones(4)}]
        with closing(schema.get_conn()) as conn, patch("backend.services.pipeline.delete_face_thumbnail"):
            ImportProcessor(Mock())._process_image(conn.cursor(), conn, 1, None, model, clusterer, Mock())
            rows = conn.execute("SELECT embedding_space FROM face").fetchall()
        self.assertEqual([row[0] for row in rows], ["det-a+rec-b+test"])

    def test_mismatch_count_covers_other_and_unknown_spaces(self):
        with closing(schema.get_conn()) as conn, conn:
            conn.executemany(
                "INSERT INTO face(image_id, bbox_x, bbox_y, bbox_w, bbox_h, embedding, embedding_space)"
                " VALUES (1, ?, 0, 10, 10, ?, ?)",
                [
                    (0, b"v", CANONICAL_EMBEDDING_SPACE),
                    (20, b"v", "det-other+rec-other+v9"),
                    (40, b"v", None),
                    (60, None, None),
                ],
            )
            self.assertEqual(schema.count_embedding_space_mismatches(conn, CANONICAL_EMBEDDING_SPACE), 2)
            self.assertEqual(schema.count_embedding_space_mismatches(conn, "det-other+rec-other+v9"), 2)

    def test_runtime_status_reports_mismatches_for_the_active_space(self):
        from backend import app

        with closing(schema.get_conn()) as conn, conn:
            conn.execute(
                "INSERT INTO face(image_id, bbox_x, bbox_y, bbox_w, bbox_h, embedding, embedding_space)"
                " VALUES (1, 0, 0, 10, 10, X'00', 'det-old+rec-old+v1')"
            )
        with (
            patch.object(app, "get_conn", schema.get_conn),
            patch.object(app, "_embedding_space_status", None),
            patch.object(app, "get_active_embedding_space", return_value=None),
            self.assertLogs("face_manager.api", "WARNING"),
        ):
            details = app._embedding_space_details()
        self.assertEqual(details, {
            "embedding_space": CANONICAL_EMBEDDING_SPACE, "embedding_space_mismatch_count": 1,
        })

    def test_merged_duplicate_keeps_the_space_of_its_embedding(self):
        with closing(schema.get_conn()) as conn, conn:
            conn.executescript("""
                DROP INDEX idx_image_content_hash;
                INSERT INTO image(id, path, directory, filename) VALUES (2, 'alias.jpg', '', 'alias.jpg');
                UPDATE image SET content_hash = 'same-content';
                INSERT INTO face(id, image_id, bbox_x, bbox_y, bbox_w, bbox_h, cluster_id, embedding, embedding_space)
                VALUES (10, 1, 10, 10, 40, 40, 1, NULL, NULL),
                       (11, 2, 10, 10, 40, 40, 1, X'00000000', 'det-x+rec-y+v1');
            """)
        schema.init_db(scan_sources=False)
        with closing(schema.get_conn()) as conn:
            rows = conn.execute("SELECT embedding, embedding_space FROM face").fetchall()
        self.assertEqual([tuple(row) for row in rows], [(b"\x00" * 4, "det-x+rec-y+v1")])


if __name__ == "__main__":
    unittest.main()
