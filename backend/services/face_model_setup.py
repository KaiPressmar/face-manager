"""Install and resolve locally supplied, verified face recognition weights."""

import hashlib
import json
import logging
import os
import re
import shutil
import stat
import tempfile
import zlib
from collections.abc import Callable
from pathlib import Path
from threading import Lock
from typing import BinaryIO
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

from ..config import get_data_root
from ..models.embedding_space import PINNED_WEIGHT_SHA256

logger = logging.getLogger("face_manager.face_model")
FACE_MODEL_ARCHIVE_MAX_BYTES = 350 * 1024 * 1024
BUFFALO_WEIGHTS = {"detection": "det_10g.onnx", "recognition": "w600k_r50.onnx"}
_BUFFALO_UNUSED = {"1k3d68.onnx", "2d106det.onnx", "genderage.onnx"}
_WEIGHT_BYTES = {"detection": 16_923_827, "recognition": 174_383_860}
_CHUNK = 1024 * 1024
_BUNDLE_NAME = re.compile(r"bundle-[a-f0-9]{32}")
_hash_lock = Lock()
_install_lock = Lock()


class FaceModelUnavailable(RuntimeError):
    """No supported local face model is available."""

    def __init__(
        self, message: str = "Richte die Gesichtserkennung unter „Einstellungen → Daten und Wartung → Modelle“ ein."
    ):
        super().__init__(message)


class ModelWeightsInvalid(FaceModelUnavailable):
    """Local files were present but did not pass verification."""


class FaceModelImportError(ValueError):
    """The supplied archive is not the supported model package."""


class FaceModelImportBusy(RuntimeError):
    """An import is already publishing a model."""


def weight_identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _hash_weight_file(path: Path) -> tuple[str, tuple]:
    with path.open("rb") as source:
        identity = weight_identity(os.fstat(source.fileno()))
        digest = hashlib.sha256()
        while block := source.read(_CHUNK):
            digest.update(block)
        if weight_identity(os.fstat(source.fileno())) != identity or weight_identity(path.stat()) != identity:
            raise OSError("Model weights changed while fingerprinting")
    return digest.hexdigest(), identity


def weight_sha256(path: Path) -> str:
    """Reuse the checksum only while the same local file is unchanged."""
    key = str(path.resolve())
    cache_file = get_data_root() / "model-weight-hashes.json"
    with _hash_lock:
        try:
            cache = json.loads(cache_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cache = {}
        if not isinstance(cache, dict):
            cache = {}
        entry = cache.get(key)
        identity = list(weight_identity(path.stat()))
        if (
            isinstance(entry, dict)
            and entry.get("identity") == identity
            and isinstance(entry.get("sha256"), str)
            and re.fullmatch(r"[a-f0-9]{64}", entry["sha256"])
        ):
            return entry["sha256"]
        digest, hashed_identity = _hash_weight_file(path)
        # Keep the cache small and never rely on it for incoming ZIP bytes.
        cache = {name: value for name, value in cache.items() if isinstance(name, str) and Path(name).is_file()}
        cache[key] = {"identity": list(hashed_identity), "sha256": digest}
        try:
            _write_marker(cache_file, json.dumps(cache).encode("utf-8"))
        except OSError:
            logger.warning("Could not save the face model checksum cache")
        return digest


def _model_root() -> Path:
    return get_data_root() / "models" / "buffalo_l"


def _legacy_pack() -> Path:
    return Path.home() / ".insightface" / "models" / "buffalo_l"


def _published_pack(root: Path) -> Path | None:
    marker = root / "active"
    if root.is_symlink() or root.parent.is_symlink() or marker.is_symlink():
        return None
    try:
        if not marker.is_file():
            return None
        with marker.open("rb") as source:
            name = source.read(40).decode("ascii").strip()
    except (OSError, UnicodeError):
        return None
    if not _BUNDLE_NAME.fullmatch(name):
        return None
    bundle = root / name
    return bundle if bundle.is_dir() and not bundle.is_symlink() else None


def _validate_standard_weight(task: str, path: Path) -> None:
    try:
        if path.stat().st_size != _WEIGHT_BYTES[task] or weight_sha256(path) != PINNED_WEIGHT_SHA256[task]:
            raise ModelWeightsInvalid(
                "Die Dateien für die Gesichtserkennung sind nicht gültig. "
                "Installiere das Modell unter „Einstellungen → Daten und Wartung → Modelle“ erneut."
            )
    except OSError as error:
        raise ModelWeightsInvalid("Die Dateien für die Gesichtserkennung sind nicht lesbar.") from error


def _verified_pack(directory: Path) -> dict[str, Path] | None:
    weights = {task: directory / file for task, file in BUFFALO_WEIGHTS.items()}
    if not all(path.is_file() for path in weights.values()):
        return None
    for task, path in weights.items():
        _validate_standard_weight(task, path)
    return weights


def _legacy_custom_files(directory: Path) -> tuple[Path, ...]:
    # Keep discovery for pre-existing user-supplied packs only. A ZIP never
    # enters this location, and the known auxiliary models cannot serve either
    # of the two supported tasks.
    try:
        return tuple(
            sorted(path for path in directory.glob("*.onnx") if path.is_file() and path.name not in _BUFFALO_UNUSED)
        )
    except OSError:
        return ()


def resolve_face_model_weights() -> dict[str, Path] | tuple[Path, ...]:
    """Resolve a verified official pair, or discover an existing local custom pack."""
    published = _published_pack(_model_root())
    legacy = _legacy_pack()
    invalid = None
    for directory in (published, legacy):
        if directory is not None:
            try:
                weights = _verified_pack(directory)
            except ModelWeightsInvalid as error:
                invalid = error
            else:
                if weights is not None:
                    if directory == legacy and published is None:
                        candidates = _legacy_custom_files(legacy)
                        if any(path not in weights.values() for path in candidates):
                            return candidates
                    return weights
    if invalid is not None:
        raise invalid
    if published is None:
        candidates = _legacy_custom_files(legacy)
        if len(candidates) >= 2:
            for task, name in BUFFALO_WEIGHTS.items():
                standard_file = legacy / name
                if standard_file in candidates:
                    _validate_standard_weight(task, standard_file)
            return candidates
    raise FaceModelUnavailable()


def face_model_status() -> dict[str, bool]:
    try:
        resolve_face_model_weights()
    except FaceModelUnavailable:
        return {"installed": False}
    return {"installed": True}


def _write_marker(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _sync_directory(path: Path) -> None:
    if not hasattr(os, "O_DIRECTORY"):
        return
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        logger.debug("The face model directory could not be synced", exc_info=True)


def _copy_verified_weights(archive: BinaryIO, destination: Path) -> None:
    archive.seek(0, os.SEEK_END)
    if not 0 < archive.tell() <= FACE_MODEL_ARCHIVE_MAX_BYTES:
        raise FaceModelImportError("Die ZIP-Datei des Gesichtsmodells hat eine unerwartete Größe.")
    try:
        with ZipFile(archive) as source:
            members = source.infolist()
            if len(members) > 1024:
                raise FaceModelImportError("Die ZIP-Datei enthält zu viele Einträge.")
            for task, name in BUFFALO_WEIGHTS.items():
                candidates = [info for info in members if info.filename in {name, f"buffalo_l/{name}"}]
                if len(candidates) != 1:
                    raise FaceModelImportError(
                        "Die ZIP-Datei muss beide unterstützten Modelldateien genau einmal enthalten."
                    )
                (info,) = candidates
                expected = _WEIGHT_BYTES[task]
                if (
                    info.file_size != expected
                    or info.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                    or stat.S_IFMT(info.external_attr >> 16) not in (0, stat.S_IFREG)
                ):
                    raise FaceModelImportError("Die ZIP-Datei enthält eine unerwartete Modelldatei.")
                digest = hashlib.sha256()
                remaining = expected
                with source.open(info) as member, (destination / name).open("xb") as file:
                    while block := member.read(min(_CHUNK, remaining + 1)):
                        remaining -= len(block)
                        if remaining < 0:
                            raise FaceModelImportError("Die ZIP-Datei enthält eine unerwartete Modelldatei.")
                        file.write(block)
                        digest.update(block)
                    if remaining or digest.hexdigest() != PINNED_WEIGHT_SHA256[task]:
                        raise FaceModelImportError(
                            "Die Dateien für die Gesichtserkennung stimmen nicht mit dem unterstützten Modell überein."
                        )
                    file.flush()
                    os.fsync(file.fileno())
    except (BadZipFile, EOFError, NotImplementedError, RuntimeError, zlib.error) as error:
        raise FaceModelImportError("Die ZIP-Datei des Gesichtsmodells konnte nicht gelesen werden.") from error


def install_face_model(archive: BinaryIO, on_publish: Callable[[], None] | None = None) -> None:
    """Copy only the pinned weights, then publish the complete bundle at once."""
    if not _install_lock.acquire(blocking=False):
        raise FaceModelImportBusy("Das Gesichtsmodell wird bereits installiert.")
    try:
        root = _model_root()
        if root.is_symlink() or root.parent.is_symlink():
            raise OSError("Face model directory is a symbolic link")
        root.mkdir(parents=True, exist_ok=True)
        bundle = root / f"bundle-{uuid4().hex}"
        bundle.mkdir(mode=0o700)
        published = False
        try:
            _copy_verified_weights(archive, bundle)
            previous = _published_pack(root)
            if previous is not None:
                try:
                    if _verified_pack(previous) is not None:
                        return
                except ModelWeightsInvalid:
                    pass
            if on_publish is not None:
                on_publish()
            _sync_directory(bundle)
            _sync_directory(root)
            _write_marker(root / "active", bundle.name.encode("ascii"))
            published = True
            _sync_directory(root)
        finally:
            if not published:
                shutil.rmtree(bundle, ignore_errors=True)
    finally:
        _install_lock.release()
