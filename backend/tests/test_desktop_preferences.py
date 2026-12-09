import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.services import desktop_preferences as prefs


class DesktopPreferencesTest(unittest.TestCase):
    def test_sizes_and_zoom_survive_a_new_read(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(prefs, "get_data_root", return_value=Path(folder)):
            self.assertEqual(prefs.load_window_preferences(), prefs.WindowPreferences())
            prefs.save_window_preferences(prefs.WindowPreferences(1430, 870, True))
            self.assertTrue(prefs.save_desktop_zoom(1.25))
            self.assertFalse(prefs.save_desktop_zoom(True))
            self.assertFalse(prefs.save_desktop_zoom(100))
            self.assertEqual(prefs.load_window_preferences(), prefs.WindowPreferences(1430, 870, True))
            self.assertEqual(prefs.load_desktop_zoom(), 1.25)
