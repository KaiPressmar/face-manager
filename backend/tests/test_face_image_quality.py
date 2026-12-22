from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import numpy as np

from backend.db import schema
from backend.services.face_image_quality import LIMITED_COMPARISON_QUALITY, face_comparison_quality
from backend.services.pipeline import ImportProcessor, ImportResources


class FaceImageQualityTest(unittest.TestCase):
    def test_only_specific_low_information_crops_are_flagged(self):
        y, x = np.indices((96, 96))
        striped = 120 + 60 * np.sin(y / 4)
        balanced = 120 + 55 * (np.sin(x / 4) + np.sin(y / 4))
        stripe_rgb = np.repeat(striped.astype(np.uint8)[..., None], 3, axis=2)
        balanced_rgb = np.repeat(balanced.astype(np.uint8)[..., None], 3, axis=2)
        self.assertEqual(face_comparison_quality(stripe_rgb, (0, 0, 96, 96)), LIMITED_COMPARISON_QUALITY)
        self.assertEqual(
            face_comparison_quality(stripe_rgb.transpose(1, 0, 2), (0, 0, 96, 96)), LIMITED_COMPARISON_QUALITY
        )
        self.assertIsNone(face_comparison_quality(balanced_rgb, (0, 0, 96, 96)))
        self.assertIsNone(face_comparison_quality(np.zeros((96, 96, 3), np.uint8), (0, 0, 96, 96)))
        self.assertEqual(face_comparison_quality(balanced_rgb, (0, 0, 20, 20)), LIMITED_COMPARISON_QUALITY)
        self.assertIsNone(face_comparison_quality(balanced_rgb, (-80, -80, 20, 20)))
        self.assertIsNone(face_comparison_quality(balanced_rgb, (float("nan"), 0, 96, 96)))

    def test_import_records_local_evidence_and_leaves_shared_result_unknown(self):
        with TemporaryDirectory() as folder, patch.object(schema, "DB_PATH", str(Path(folder) / "library.sqlite")):
            schema.init_db(scan_sources=False)
            with closing(schema.get_conn()) as conn:
                cursor = conn.cursor()
                photos = [
                    cursor.execute(
                        "INSERT INTO image(path, directory, filename) VALUES (?, ?, ?)",
                        (str(Path(folder) / name), folder, name),
                    ).lastrowid
                    for name in ("local.png", "shared.png")
                ]
                conn.commit()
                vector = np.eye(1, 512, dtype=np.float32)[0]
                detections = [{"bbox": (10, 10, 20, 20), "embedding": vector}]
                model = Mock()
                model.detect_and_embed.return_value = detections
                processor = ImportProcessor(ImportResources())
                processor._process_image(
                    cursor, conn, photos[0], np.zeros((60, 60, 3), dtype=np.uint8), model, None, lambda event: None
                )
                processor._process_image(
                    cursor, conn, photos[1], None, model, None, lambda event: None, shared_faces=detections
                )
                results = [row[0] for row in conn.execute("SELECT comparison_quality FROM face ORDER BY image_id")]
                self.assertEqual(results, [LIMITED_COMPARISON_QUALITY, None])
                self.assertEqual(model.detect_and_embed.call_count, 1)
