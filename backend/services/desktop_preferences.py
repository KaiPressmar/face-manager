"""Per-device preferences for the packaged desktop window."""

import json
import logging
import os
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

from ..config import get_data_root

logger = logging.getLogger("face_manager.desktop")
MIN_WINDOW_SIZE = (320, 400)
ZOOM_LEVELS = (0.8, 0.9, 1, 1.1, 1.25, 1.5, 1.75, 2)


@dataclass
class WindowPreferences:
    width: int = 1100
    height: int = 700
    maximized: bool = False

    def fit_screen(self, width: int, height: int) -> None:
        self.width = min(self.width, max(width, MIN_WINDOW_SIZE[0]))
        self.height = min(self.height, max(height - 64, MIN_WINDOW_SIZE[1]))


def _read(name: str):
    try:
        return json.loads((get_data_root() / name).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        logger.warning("Could not read desktop preference %s", name, exc_info=True)
        return None


def _write(name: str, value: object) -> bool:
    root = get_data_root()
    temp: Path | None = None
    try:
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", dir=root, prefix=f".{name}-", encoding="utf-8", delete=False) as file:
            temp = Path(file.name)
            json.dump(value, file)
        os.replace(temp, root / name)
        return True
    except OSError:
        logger.warning("Could not save desktop preference %s", name, exc_info=True)
        return False
    finally:
        if temp is not None:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                logger.warning("Could not remove temporary desktop preference %s", temp, exc_info=True)


def load_window_preferences() -> WindowPreferences:
    saved = _read("desktop-window.json")
    if not isinstance(saved, dict):
        return WindowPreferences()
    width, height, maximized = (saved.get(key) for key in ("width", "height", "maximized"))
    if (
        type(width) is int
        and MIN_WINDOW_SIZE[0] <= width <= 32768
        and type(height) is int
        and MIN_WINDOW_SIZE[1] <= height <= 32768
        and type(maximized) is bool
    ):
        return WindowPreferences(width, height, maximized)
    return WindowPreferences()


def save_window_preferences(state: WindowPreferences) -> None:
    _write("desktop-window.json", asdict(state))


def _valid_zoom(value: object) -> bool:
    return type(value) in (float, int) and value in ZOOM_LEVELS


def load_desktop_zoom() -> float | None:
    zoom = _read("desktop-zoom.json")
    return zoom if _valid_zoom(zoom) else None


def save_desktop_zoom(zoom: object) -> bool:
    return _valid_zoom(zoom) and _write("desktop-zoom.json", zoom)
