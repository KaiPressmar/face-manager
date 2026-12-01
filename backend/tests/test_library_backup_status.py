import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from backend.services.library_backup_status import last_library_export, record_library_export


class LibraryBackupStatusTest(unittest.TestCase):
    def test_untracked_install_then_status_survives_subsequent_reads(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.assertIsNone(last_library_export(root))
            record_library_export(root)
            saved = last_library_export(root)
            self.assertIsNotNone(datetime.fromisoformat(saved).tzinfo)
            self.assertEqual(last_library_export(root), saved)
            self.assertEqual(len(list(root.iterdir())), 1)
