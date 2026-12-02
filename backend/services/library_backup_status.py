"""Record when Face Manager last generated a downloadable library snapshot."""

import logging
import os
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger("face_manager.library_backup_status")
_STATUS_FILE = "last-library-export.txt"
_write_lock = threading.Lock()


def last_library_export(root: Path) -> str | None:
    try:
        value = datetime.fromisoformat((root / _STATUS_FILE).read_text(encoding="utf-8").strip())
        return value.astimezone(timezone.utc).isoformat() if value.tzinfo else None
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        logger.warning("Could not read the last library export time", exc_info=True)
        return None


def record_library_export(root: Path) -> None:
    temp_path: Path | None = None
    try:
        with _write_lock:
            stamp = datetime.now(timezone.utc).isoformat()
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=root, delete=False) as handle:
                temp_path = Path(handle.name)
                handle.write(stamp + "\n")
            temp_path.replace(root / _STATUS_FILE)
            temp_path = None
    except OSError:
        # Failure to record the date must not block a completed export.
        logger.warning("Could not record the last library export time", exc_info=True)
    finally:
        if temp_path is not None:
            try:
                os.unlink(temp_path)
            except OSError:
                logger.warning("Could not remove temporary library export status", exc_info=True)
