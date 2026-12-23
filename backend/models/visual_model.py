"""Optional, CPU-only MobileNetV2 encoder for the visual photo index."""

import hashlib
import json
import shutil
import tempfile
import urllib.request
import zipfile
from collections.abc import Callable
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
_Progress = Callable[[str, int | None, int | None], None]


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(128 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _install_weights(destination: Path, recipe: dict, on_progress: _Progress | None = None) -> None:
    # The checkpoint is a ZIP containing individual tensor byte arrays.
    # The installed application reads the listed arrays without unpickling it.
    progress = on_progress or (lambda _phase, _received, _total: None)
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp_dir:
        archive_path = Path(temp_dir) / "checkpoint"
        deadline = monotonic() + 30
        progress("connecting", None, None)
        with urllib.request.urlopen(_CHECKPOINT_URL, timeout=8) as response, archive_path.open("wb") as stream:
            length = response.headers.get("Content-Length", "")
            size = int(length) if len(length) <= 8 and length.isascii() and length.isdecimal() else 0
            total = size if 0 < size <= _CHECKPOINT_LIMIT else None
            remaining = _CHECKPOINT_LIMIT
            progress("downloading", 0, total)
            while chunk := response.read1(min(remaining + 1, 128 * 1024)):
                if monotonic() > deadline:
                    raise TimeoutError("Visual model download exceeded its time limit")
                remaining -= len(chunk)
                if remaining < 0:
                    raise ValueError("Visual model checkpoint exceeds its download limit")
                stream.write(chunk)
                received = _CHECKPOINT_LIMIT - remaining
                if total is not None and received > total:
                    total = None
                progress("downloading", received, total)
        progress("verifying", None, None)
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
        progress("installing", None, None)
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
        box = (
            x * width / scaled_width,
            y * height / scaled_height,
            (x + 224) * width / scaled_width,
            (y + 224) * height / scaled_height,
        )
        image_crop = rgb.resize((224, 224), Image.Resampling.BILINEAR, box=box)
        pixels = np.asarray(image_crop, dtype=np.float32) / 255
        pixels = np.ascontiguousarray(((pixels - _MEAN) / _STD).transpose(2, 0, 1)[None])
        return self._session.run(["embedding"], {"pixel_values": pixels})[0][0]


def _model_files(data_root: Path) -> tuple[Path, Path, dict]:
    model_dir = data_root / "visual-model" / VISUAL_ENCODER_VERSION
    recipe = json.loads((_ASSETS / "mobilenet.json").read_text(encoding="utf-8"))
    return model_dir / "mobilenet.onnx", model_dir / "mobilenet.weights", recipe


def _weights_installed(weights: Path, recipe: dict) -> bool:
    try:
        return weights.is_file() and _file_sha256(weights) == recipe["weights_sha256"]
    except OSError:
        return False


def visual_model_installed(data_root: Path) -> bool:
    _, weights, recipe = _model_files(data_root)
    return _weights_installed(weights, recipe)


def download_visual_model(data_root: Path, on_progress: _Progress | None = None) -> None:
    """Fetch the optional checkpoint only on an explicit setup request."""
    _, weights, recipe = _model_files(data_root)
    if not _weights_installed(weights, recipe):
        weights.parent.mkdir(parents=True, exist_ok=True)
        _install_weights(weights, recipe, on_progress)


class VisualModelUnavailable(RuntimeError):
    """The optional weights must be installed before opening an encoder."""


def load_visual_encoder(data_root: Path) -> VisualEncoder:
    """Open installed, verified weights without downloading in the background."""
    graph, weights, recipe = _model_files(data_root)
    if not _weights_installed(weights, recipe):
        raise VisualModelUnavailable("Installiere das Modell für ähnliche Fotos unter „Modelle einrichten“.")

    import onnxruntime as ort

    if not graph.is_file() or graph.read_bytes() != (_ASSETS / graph.name).read_bytes():
        with tempfile.TemporaryDirectory(dir=graph.parent) as temp_dir:
            temp_graph = Path(temp_dir) / graph.name
            shutil.copyfile(_ASSETS / graph.name, temp_graph)
            temp_graph.replace(graph)

    options = ort.SessionOptions()
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    options.intra_op_num_threads = 1
    options.inter_op_num_threads = 1
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    return VisualEncoder(ort.InferenceSession(str(graph), options, providers=["CPUExecutionProvider"]))
