import unittest
from unittest.mock import Mock

import numpy as np
from PIL import Image, ImageOps

from backend.services.face_geometry import detect_upright_faces


class UprightFaceDetectionTest(unittest.TestCase):
    def test_detector_receives_upright_pixels_and_boxes_return_to_raw_coordinates(self):
        raw_box = (2, 1, 4, 3)
        raw = np.zeros((7, 13, 3), dtype=np.uint8)
        raw[1:4, 2:6] = (111, 130, 255)
        raw[5, 12] = (1, 0, 0)
        embedding = object()

        for orientation in range(1, 9):
            with self.subTest(orientation=orientation), Image.fromarray(raw) as image:
                image.getexif()[274] = orientation
                with ImageOps.exif_transpose(image) as reference_image:
                    reference = np.asarray(reference_image)
                rows, columns = np.nonzero(reference[:, :, 2])
                detected_box = (
                    columns.min(),
                    rows.min(),
                    columns.max() - columns.min() + 1,
                    rows.max() - rows.min() + 1,
                )
                model = Mock()
                model.detect_and_embed.return_value = [{"bbox": detected_box, "embedding": embedding}]

                faces = detect_upright_faces(model, raw, (orientation, 13, 7))

                model.detect_and_embed.assert_called_once()
                detected_pixels = model.detect_and_embed.call_args.args[0]
                np.testing.assert_array_equal(detected_pixels, reference)
                self.assertTrue(detected_pixels.flags.c_contiguous)
                self.assertTrue(all(stride > 0 for stride in detected_pixels.strides))
                self.assertEqual(faces[0]["bbox"], raw_box)
                self.assertIs(faces[0]["embedding"], embedding)
                self.assertEqual(model.detect_and_embed.return_value[0]["bbox"], detected_box)

    def test_identity_and_unknown_orientation_pass_the_original_array(self):
        raw = np.zeros((7, 13, 3), dtype=np.uint8)
        model = Mock()
        result = model.detect_and_embed.return_value
        for geometry in (None, (1, 13, 7), (0, 13, 7), (None, 13, 7)):
            with self.subTest(geometry=geometry):
                self.assertIs(detect_upright_faces(model, raw, geometry), result)
                self.assertIs(model.detect_and_embed.call_args.args[0], raw)
