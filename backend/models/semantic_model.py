"""Install and run the pinned local SigLIP 2 image and text encoders."""

from __future__ import annotations

import hashlib
from http.client import HTTPException as HTTPResponseError
import logging
import os
import re
import shutil
import stat
import tempfile
import threading
import time
from pathlib import Path
from typing import BinaryIO
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

import numpy as np
from PIL import Image


SEMANTIC_ENCODER_VERSION = "siglip2-base-patch16-224-block-int8-124a5ea25819"
SEMANTIC_ARCHIVE_BYTES = 377_366_538
SEMANTIC_ARCHIVE_SHA256 = "124a5ea25819f276ac9cd1cfe43a82a73e5c14f7f171b5841378a8e2014e320d"
SEMANTIC_ARCHIVE_FILENAME = f"siglip2-base-224-block-int8-{SEMANTIC_ARCHIVE_SHA256[:12]}.zip"
_DOWNLOAD_URL = (
    "https://media.githubusercontent.com/media/KaiPressmar/face-manager/develop/model-assets/"
    + SEMANTIC_ARCHIVE_FILENAME
)
_DOWNLOAD_TIMEOUT = 300
_IMAGE = "models/image.onnx"
_TEXT = "models/text.onnx"
_TOKENIZER = "tokenizer/tokenizer.json"
_ASSETS = {
    _IMAGE: (105_611_223, "f7d87cfa15e33bdc9bc3fe164532c5533d23be6731a37ba63956b02362168b51"),
    _TEXT: (291_126_706, "e5ed2f70fa29427c955be0e513d2b8955eb5a19f5b94b0ef83ab7d0046eb00d9"),
    _TOKENIZER: (34_363_136, "1de36bea24b2b16b25cc27a4b5ea9c86e2e2ecc3c018cb7d5338f0030d84e4bb"),
}
_NOTICES = ("LICENSE", "quantization.json")
_BUNDLE_NAME = re.compile(r"bundle-[a-f0-9]{32}")
_MARKER_BYTES = len("bundle-") + 32 + 1
_CHUNK = 1024 * 1024
_BUNDLE_LOCK = threading.RLock()
# Hash each file once per on-disk identity. Status polling must not keep reading
# hundreds of megabytes, and runtime still verifies the exact bytes it loads.
_HEALTH_CHECKS: dict[Path, tuple[tuple, bool]] = {}
logger = logging.getLogger(__name__)


class SemanticModelError(ValueError):
    """The local model is missing or does not match the supported model pack."""


class SemanticModelDownloadError(RuntimeError):
    """The pinned model could not be downloaded."""


class _ModelRedirects(HTTPRedirectHandler):
    max_redirections = 2
    max_repeats = 1

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            destination = urlsplit(newurl)
            trusted = (destination.scheme == "https" and destination.hostname == "media.githubusercontent.com"
                       and destination.port in (None, 443) and destination.username is None)
        except ValueError:
            trusted = False
        if not trusted:
            raise SemanticModelDownloadError("Die Modellquelle hat auf eine unerwartete Adresse weitergeleitet.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download_semantic_model(data_root: Path) -> None:
    """Fetch only the advertised first-party archive and run the local installer."""
    data_root.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + _DOWNLOAD_TIMEOUT
    request = Request(_DOWNLOAD_URL, headers={
        "User-Agent": "Face Manager model download",
        "Accept-Encoding": "identity",
    })
    opener = build_opener(_ModelRedirects())
    with tempfile.TemporaryFile(dir=data_root) as archive:
        try:
            response = opener.open(request, timeout=15)
        except (OSError, HTTPResponseError) as exc:
            raise SemanticModelDownloadError("Das Modellpaket ist gerade nicht erreichbar.") from exc
        with response:
            advertised = response.headers.get("Content-Length")
            if advertised and advertised != str(SEMANTIC_ARCHIVE_BYTES):
                raise SemanticModelDownloadError("Die Modellquelle liefert eine Datei mit unerwarteter Größe.")
            if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                raise SemanticModelDownloadError("Die Modellquelle liefert ein unerwartetes Dateiformat.")
            received = 0
            read_chunk = getattr(response, "read1", response.read)
            while True:
                try:
                    chunk = read_chunk(min(_CHUNK, SEMANTIC_ARCHIVE_BYTES + 1 - received))
                except (OSError, HTTPResponseError) as exc:
                    raise SemanticModelDownloadError("Der Download des Modellpakets wurde unterbrochen.") from exc
                if time.monotonic() >= deadline:
                    raise SemanticModelDownloadError("Das Herunterladen des Modellpakets dauerte zu lange.")
                if not chunk:
                    break
                received += len(chunk)
                if received > SEMANTIC_ARCHIVE_BYTES:
                    raise SemanticModelDownloadError("Die heruntergeladene Datei ist zu groß.")
                archive.write(chunk)
        install_semantic_model(data_root, archive)


def _model_root(data_root: Path) -> Path:
    return Path(data_root) / "semantic-models" / SEMANTIC_ENCODER_VERSION


def _regular_size(path: Path) -> int:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise OSError("Model file is not a regular file")
    return info.st_size


def _active_bundle(root: Path) -> Path | None:
    marker = root / "active"
    try:
        if root.is_symlink() or root.parent.is_symlink() or _regular_size(marker) != _MARKER_BYTES:
            return None
        name = marker.read_text(encoding="ascii").strip()
        if _BUNDLE_NAME.fullmatch(name):
            candidate = root / name
            if candidate.is_dir() and not candidate.is_symlink():
                return candidate
    except (OSError, UnicodeError):
        return None
    return None


def _asset_path(bundle: Path, name: str) -> Path:
    path = bundle / name
    if path.parent.is_symlink() or _regular_size(path) != _ASSETS[name][0]:
        raise OSError("Model asset does not have the expected file size")
    return path


def semantic_model_installed(data_root: Path) -> bool:
    bundle = _active_bundle(_model_root(data_root))
    if bundle is None:
        return False
    try:
        for name in _ASSETS:
            _asset_path(bundle, name)
    except OSError:
        return False
    return True


def _file_identity(path: Path) -> tuple:
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def semantic_model_health(data_root: Path) -> str:
    bundle = _active_bundle(_model_root(data_root))
    if bundle is None:
        return "missing"
    with _BUNDLE_LOCK:
        # A concurrent installer may have replaced the active bundle.
        bundle = _active_bundle(_model_root(data_root))
        if bundle is None:
            return "missing"
        try:
            for name, (size, expected) in _ASSETS.items():
                path = _asset_path(bundle, name)
                identity = _file_identity(path)
                cached = _HEALTH_CHECKS.get(path)
                if cached is None or cached[0] != identity:
                    digest = hashlib.sha256()
                    remaining = size
                    with path.open("rb") as file:
                        for chunk in iter(lambda: file.read(_CHUNK), b""):
                            remaining -= len(chunk)
                            if remaining < 0:
                                return "damaged"
                            digest.update(chunk)
                    if identity != _file_identity(path):
                        return "damaged"
                    if len(_HEALTH_CHECKS) >= 24 and path not in _HEALTH_CHECKS:
                        _HEALTH_CHECKS.clear()
                    cached = identity, remaining == 0 and digest.hexdigest() == expected
                    _HEALTH_CHECKS[path] = cached
                if not cached[1]:
                    return "damaged"
        except OSError:
            return "damaged"
    return "ready"


def _verified_archive(archive: BinaryIO) -> None:
    archive.seek(0, os.SEEK_END)
    if archive.tell() != SEMANTIC_ARCHIVE_BYTES:
        raise SemanticModelError("Die ZIP-Datei hat nicht die erwartete Größe.")
    archive.seek(0)
    digest = hashlib.sha256()
    for chunk in iter(lambda: archive.read(_CHUNK), b""):
        digest.update(chunk)
    if digest.hexdigest() != SEMANTIC_ARCHIVE_SHA256:
        raise SemanticModelError("Die ZIP-Datei stimmt nicht mit dem unterstützten Suchmodell überein.")
    archive.seek(0)


def _sync_directory(path: Path) -> bool:
    if not hasattr(os, "O_DIRECTORY"):
        return False
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        return False
    return True


def install_semantic_model(data_root: Path, archive: BinaryIO) -> None:
    """Verify the exact ZIP and publish only complete immutable model bundles."""
    _verified_archive(archive)
    root = _model_root(data_root)
    if root.is_symlink() or root.parent.is_symlink():
        raise OSError("Model directory is a symbolic link")
    root.mkdir(exist_ok=True, parents=True)
    bundle = root / ("bundle-" + uuid4().hex)
    bundle.mkdir(mode=0o700)
    marker_path = None
    installed = False
    try:
        with ZipFile(archive) as source:
            for name in (*_ASSETS, *_NOTICES):
                info = source.getinfo(name)
                limit = _ASSETS[name][0] if name in _ASSETS else 64 * 1024
                if (name in _ASSETS and info.file_size != limit) or not 0 < info.file_size <= limit:
                    raise SemanticModelError("Das Suchmodell enthält eine Datei mit unerwarteter Größe.")
                destination = bundle / name
                destination.parent.mkdir(exist_ok=True)
                with source.open(info) as member, destination.open("xb") as file:
                    digest = hashlib.sha256()
                    remaining = info.file_size
                    for chunk in iter(lambda: member.read(_CHUNK), b""):
                        remaining -= len(chunk)
                        if remaining < 0:
                            raise SemanticModelError("Das Suchmodell enthält eine Datei mit unerwarteter Größe.")
                        digest.update(chunk)
                        file.write(chunk)
                    if remaining or (name in _ASSETS and digest.hexdigest() != _ASSETS[name][1]):
                        raise SemanticModelError("Eine Datei des Suchmodells ist beschädigt.")
                    file.flush()
                    os.fsync(file.fileno())
        with tempfile.NamedTemporaryFile(mode="wb", dir=root, delete=False) as marker:
            marker_path = Path(marker.name)
            marker.write((bundle.name + "\n").encode("ascii"))
            marker.flush()
            os.fsync(marker.fileno())
        directories = (bundle / "models", bundle / "tokenizer", bundle, root, root.parent, root.parent.parent)
        synced = all([_sync_directory(directory) for directory in directories])
        with _BUNDLE_LOCK:
            previous = _active_bundle(root)
            marker_path.replace(root / "active")
            installed = True
            synced = _sync_directory(root) and synced
            # Keep the previously active bundle when the filesystem cannot
            # confirm the rename is durable, including on Windows.
            if synced and previous is not None and previous != bundle:
                try:
                    shutil.rmtree(previous)
                except OSError:
                    logger.warning("Could not remove the previous semantic model bundle", exc_info=True)
    except (BadZipFile, KeyError) as error:
        raise SemanticModelError("Die ZIP-Datei des Suchmodells ist beschädigt.") from error
    finally:
        if marker_path is not None:
            marker_path.unlink(missing_ok=True)
        if not installed:
            shutil.rmtree(bundle, ignore_errors=True)


def _verified_asset(data_root: Path, name: str) -> bytes:
    # Read the bytes used by the runtime, so the hash also covers changes to
    # a path between validation and opening the ONNX session.
    size, expected = _ASSETS[name]
    with _BUNDLE_LOCK:
        bundle = _active_bundle(_model_root(data_root))
        if bundle is None:
            raise SemanticModelError("Installiere zuerst das Suchmodell.")
        try:
            with _asset_path(bundle, name).open("rb") as file:
                content = file.read(size + 1)
        except OSError as error:
            raise SemanticModelError("Das Suchmodell fehlt oder ist beschädigt. Installiere es erneut.") from error
    if len(content) != size or hashlib.sha256(content).hexdigest() != expected:
        raise SemanticModelError("Das Suchmodell ist beschädigt. Installiere es erneut.")
    return content


def _create_session(asset: bytes):
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    options.intra_op_num_threads = 1
    options.inter_op_num_threads = 1
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    return ort.InferenceSession(asset, options, providers=["CPUExecutionProvider"])


class SemanticEncoder:
    """Load each CPU tower only when that kind of inference first runs."""

    version = SEMANTIC_ENCODER_VERSION

    def __init__(self, data_root: Path):
        self._data_root = data_root
        self._image_lock = threading.Lock()
        self._text_lock = threading.Lock()
        self._image = self._text = self._tokenizer = None

    def encode(self, image: Image.Image) -> np.ndarray:
        with self._image_lock:
            if self._image is None:
                self._image = _create_session(_verified_asset(self._data_root, _IMAGE))
        with image.resize((224, 224), Image.Resampling.BILINEAR) as resized:
            pixels = np.asarray(resized, dtype=np.float32)
        pixels = (pixels * np.float32(1 / 255) - np.float32(0.5)) / np.float32(0.5)
        batch = np.ascontiguousarray(pixels.transpose(2, 0, 1)[None])
        return self._image.run(["image_embeds"], {"pixel_values": batch})[0][0]

    def encode_text(self, texts: list[str]) -> np.ndarray:
        from tokenizers import Tokenizer

        if not texts:
            return np.empty((0, 768), dtype=np.float32)
        with self._text_lock:
            if self._text is None:
                tokenizer = Tokenizer.from_str(_verified_asset(self._data_root, _TOKENIZER).decode("utf-8"))
                pad_id = tokenizer.token_to_id("<pad>")
                if pad_id is None:
                    raise SemanticModelError("Dem Suchmodell fehlt der Eintrag für die Textauffüllung.")
                tokenizer.enable_truncation(max_length=64)
                tokenizer.enable_padding(length=64, direction="right", pad_id=pad_id, pad_token="<pad>")
                self._text = _create_session(_verified_asset(self._data_root, _TEXT))
                self._tokenizer = tokenizer
        tokens = self._tokenizer.encode_batch([text.lower() for text in texts])
        inputs = np.asarray([token.ids for token in tokens], dtype=np.int64)
        if self._text.get_inputs()[0].shape[0] == 1:
            return np.concatenate([self._text.run(["text_embeds"], {"input_ids": row[None]})[0] for row in inputs])
        return self._text.run(["text_embeds"], {"input_ids": inputs})[0]


def load_semantic_encoder(data_root: Path) -> SemanticEncoder:
    if not semantic_model_installed(data_root):
        raise SemanticModelError("Installiere zuerst das Suchmodell.")
    return SemanticEncoder(Path(data_root))
