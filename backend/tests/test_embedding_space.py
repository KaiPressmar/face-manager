"""Pinned face model weights and the recorded embedding space."""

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
    CANONICAL_EMBEDDING_SPACE,
    PINNED_WEIGHT_SHA256,
    PREPROCESSING_VERSION,
    embedding_space_for,
)
from backend.services.pipeline import ImportProcessor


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
        self.assertEqual(
            PINNED_WEIGHT_SHA256,
            {
                "detection": "5838f7fe053675b1c7a08b633df49e7af5495cee0493c7dcf6697200b85b5b91",
                "recognition": "4c06341c33c2ca1f86781dab0e829f88ad5b64be9fba56e56bc9ebdefc619e43",
            },
        )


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
        self.assertEqual(
            details,
            {
                "embedding_space": CANONICAL_EMBEDDING_SPACE,
                "embedding_space_mismatch_count": 1,
            },
        )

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
