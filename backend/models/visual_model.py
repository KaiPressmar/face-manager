"""Optional, CPU-only MobileNetV2 encoder for the visual photo index."""

import hashlib
import json
import shutil
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from time import monotonic

import numpy as np
from PIL import Image


_ASSETS = Path(__file__).with_name("visual-assets")
_CHECKPOINT_URL = "https://download.pytorch.org/models/mobilenet_v2-7ebf99e0.pth"
_CHECKPOINT_LIMIT = 16 * 1024 * 1024
VISUAL_ENCODER_VERSION = "mobilenet-v2-imagenet1k-v1-v1"
_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(128 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _install_weights(destination: Path, recipe: dict) -> None:
    # The checkpoint is a ZIP containing individual tensor byte arrays.
    # The installed application reads the listed arrays without unpickling it.
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp_dir:
        archive_path = Path(temp_dir) / "checkpoint"
        deadline = monotonic() + 30
        with urllib.request.urlopen(_CHECKPOINT_URL, timeout=8) as response, archive_path.open("wb") as stream:
            remaining = _CHECKPOINT_LIMIT
            while chunk := response.read1(min(remaining + 1, 128 * 1024)):
                if monotonic() > deadline:
                    raise TimeoutError("Visual model download exceeded its time limit")
                remaining -= len(chunk)
                if remaining < 0:
                    raise ValueError("Visual model checkpoint exceeds its download limit")
                stream.write(chunk)
        if _file_sha256(archive_path) != recipe["checkpoint_sha256"]:
            raise ValueError("Visual model checkpoint checksum differs from the pinned checksum")

        weights_path = Path(temp_dir) / destination.name
        with zipfile.ZipFile(archive_path) as archive, weights_path.open("wb") as stream:
            for name, length in recipe["chunks"]:
                entry = archive.getinfo(name)
                if entry.file_size != length:
                    raise ValueError("Visual model tensor size differs from the pinned size")
                with archive.open(entry) as tensor:
                    shutil.copyfileobj(tensor, stream)
        if _file_sha256(weights_path) != recipe["weights_sha256"]:
            raise ValueError("Visual model weights checksum differs from the pinned checksum")
        weights_path.replace(destination)


class VisualEncoder:
    version = VISUAL_ENCODER_VERSION

    def __init__(self, session):
        self._session = session

    def encode(self, image: Image.Image) -> np.ndarray:
        rgb = image.convert("RGB")
        width, height = rgb.size
        shortest = min(width, height)
        scaled_width, scaled_height = width * 256 // shortest, height * 256 // shortest
        x = round((scaled_width - 224) / 2)
        y = round((scaled_height - 224) / 2)
        # Resize only the central region, especially for very wide panoramas.
        box = (x * width / scaled_width, y * height / scaled_height,
               (x + 224) * width / scaled_width, (y + 224) * height / scaled_height)
        image_crop = rgb.resize((224, 224), Image.Resampling.BILINEAR, box=box)
        pixels = np.asarray(image_crop, dtype=np.float32) / 255
        pixels = np.ascontiguousarray(((pixels - _MEAN) / _STD).transpose(2, 0, 1)[None])
        return self._session.run(["embedding"], {"pixel_values": pixels})[0][0]


def load_visual_encoder(data_root: Path) -> VisualEncoder:
    """Prepare the verified model only after the optional index is enabled."""
    import onnxruntime as ort

    model_dir = data_root / "visual-model" / VISUAL_ENCODER_VERSION
    model_dir.mkdir(parents=True, exist_ok=True)
    graph = model_dir / "mobilenet.onnx"
    weights = model_dir / "mobilenet.weights"
    recipe = json.loads((_ASSETS / "mobilenet.json").read_text(encoding="utf-8"))
    if not weights.is_file() or _file_sha256(weights) != recipe["weights_sha256"]:
        _install_weights(weights, recipe)
    if not graph.is_file() or graph.read_bytes() != (_ASSETS / graph.name).read_bytes():
        with tempfile.TemporaryDirectory(dir=model_dir) as temp_dir:
            temp_graph = Path(temp_dir) / graph.name
            shutil.copyfile(_ASSETS / graph.name, temp_graph)
            temp_graph.replace(graph)

    options = ort.SessionOptions()
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    options.intra_op_num_threads = 1
    options.inter_op_num_threads = 1
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    return VisualEncoder(ort.InferenceSession(str(graph), options, providers=["CPUExecutionProvider"]))
