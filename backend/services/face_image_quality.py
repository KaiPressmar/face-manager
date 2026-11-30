"""Conservative local evidence that a detected face is hard to compare."""

import math
from numbers import Real

import numpy as np
from PIL import Image


LIMITED_COMPARISON_QUALITY = "limited_v1"


def face_comparison_quality(pixels, box):
    """Return a versioned reason to abstain from a distance-only warning.

    A missing result covers unmeasured and ordinary crops. This is neither an
    identity feature nor a classification of an accessory or a pose.
    """
    if not isinstance(pixels, np.ndarray) or pixels.dtype != np.uint8 or pixels.ndim != 3 or pixels.shape[2] != 3:
        return None
    if len(box) != 4 or not all(isinstance(value, Real) and math.isfinite(value) for value in box):
        return None
    x, y, width, height = box
    if min(width, height) <= 0:
        return None
    image_height, image_width = pixels.shape[:2]
    left, top = max(0, round(x + 0.16 * width)), max(0, round(y + 0.17 * height))
    right = min(image_width, round(x + 0.84 * width))
    bottom = min(image_height, round(y + 0.88 * height))
    if left >= right or top >= bottom:
        return None
    if min(width, height) < 24:
        return LIMITED_COMPARISON_QUALITY

    step_y = max(1, (bottom - top) // 128)
    step_x = max(1, (right - left) // 128)
    gray = Image.fromarray(pixels[top:bottom:step_y, left:right:step_x]).convert("L")
    samples = np.asarray(gray.resize((48, 48), Image.Resampling.BILINEAR), dtype=np.float32)
    contrast = float(np.percentile(samples, 90) - np.percentile(samples, 10))
    if contrast <= 38:
        return None
    across = float(np.abs(samples[2:-2, 4:] - samples[2:-2, :-4]).mean())
    down = float(np.abs(samples[4:, 2:-2] - samples[:-4, 2:-2]).mean())
    weak, strong = sorted((across, down))
    if weak < 12 and weak < 0.42 * strong:
        return LIMITED_COMPARISON_QUALITY
    return None
