"""Name the vector space in which stored face embeddings can be compared.

This module stays free of model runtime imports so that database setup can use
the constants without loading ONNX Runtime or InsightFace.
"""

# Changing how photos become model input changes every embedding. Such a
# change needs a library migration or re-embedding, never only a new value.
PREPROCESSING_VERSION = "exif-upright-pillow-rgb-insightface-l2-f32le-512-v3"

# SHA-256 of the files in the official InsightFace v0.7 buffalo_l.zip that
# Face Manager runs. The pack's other files (1k3d68, 2d106det, genderage) are
# not loaded and therefore not pinned.
PINNED_WEIGHT_SHA256 = {
    "detection": "5838f7fe053675b1c7a08b633df49e7af5495cee0493c7dcf6697200b85b5b91",
    "recognition": "4c06341c33c2ca1f86781dab0e829f88ad5b64be9fba56e56bc9ebdefc619e43",
}
_HASH_PREFIX_LENGTH = 12


def embedding_space_for(detection_sha256: str, recognition_sha256: str) -> str:
    """Return a readable space name for the given weight hashes.

    Library versions are left out on purpose: dependency updates must not
    mark existing embeddings as incompatible.
    """
    return (
        f"det-{detection_sha256[:_HASH_PREFIX_LENGTH]}"
        f"+rec-{recognition_sha256[:_HASH_PREFIX_LENGTH]}"
        f"+{PREPROCESSING_VERSION}"
    )


CANONICAL_EMBEDDING_SPACE = embedding_space_for(
    PINNED_WEIGHT_SHA256["detection"],
    PINNED_WEIGHT_SHA256["recognition"],
)
