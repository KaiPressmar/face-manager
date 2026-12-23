"""Save a displayed video or GIF frame via the native PNG picker."""

import base64
import logging
import os
from io import BytesIO
from pathlib import Path
from threading import Lock

from PIL import Image

from .export_file import destination_identity, export_filename, write_export_file
from .filesystem_paths import filesystem_path

logger = logging.getLogger("face_manager.motion_export")
_MAX_PNG_BYTES = 96 * 1024 * 1024
_MAX_BASE64_LENGTH = ((_MAX_PNG_BYTES + 2) // 3) * 4
_MAX_PIXELS = 64_000_000


def _validate_png(encoded):
    if not isinstance(encoded, str) or not 0 < len(encoded) <= _MAX_BASE64_LENGTH:
        raise ValueError("Das Einzelbild ist leer oder zu groß.")
    try:
        data = base64.b64decode(encoded, validate=True)
        if len(data) > _MAX_PNG_BYTES:
            raise ValueError("The PNG exceeds the export size limit")
        with Image.open(BytesIO(data), formats=("PNG",)) as image:
            if image.width * image.height > _MAX_PIXELS or getattr(image, "n_frames", 1) != 1:
                raise ValueError("The PNG must contain one supported frame")
            image.verify()
        return data
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as error:
        raise ValueError("Das Einzelbild ist keine gültige PNG-Datei in einer unterstützten Größe.") from error


def create_motion_export(choose_destination, confirm_overwrite):
    lock = Lock()

    def save_motion_png(filename, encoded):
        if not lock.acquire(blocking=False):
            return {"status": "error", "message": "Ein Einzelbild wird bereits gespeichert."}
        try:
            data = _validate_png(encoded)
            name = export_filename(filename, ".png", "Face-Manager-Einzelbild")
            destination = choose_destination(name, "PNG (*.png)")
            if destination is None:
                return {"status": "cancelled"}
            if not os.path.isabs(destination) or Path(destination).suffix.lower() != ".png":
                raise ValueError("Wähle einen gültigen Speicherort mit der Endung .png.")
            path = Path(filesystem_path(destination))
            approved = destination_identity(path)
            if approved is not None and not confirm_overwrite(path.name):
                return {"status": "cancelled"}
            with BytesIO(data) as source:
                write_export_file(path, source, approved, expected_size=len(data))
            return {"status": "saved"}
        except ValueError as error:
            return {"status": "error", "message": str(error)}
        except Exception:
            logger.exception("Could not save an exported media frame")
            return {"status": "error", "message": "Das Einzelbild konnte nicht gespeichert werden."}
        finally:
            lock.release()

    return save_motion_png
