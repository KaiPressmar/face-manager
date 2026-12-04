import json
import shutil
import sys
import sysconfig
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from backend.services import photo_source_probe, shared_sync_io
from backend.services.source_availability import SourceExpectation


class PhotoSourceProbeTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "linux", "Ubuntu package layout")
    def test_installed_ubuntu_probe_can_use_vendored_dependencies(self):
        project = Path(__file__).resolve().parents[2]
        interpreter = str(Path(sys.executable).resolve())
        with tempfile.TemporaryDirectory() as directory:
            installed = Path(directory) / "face manager"
            installed.mkdir()
            (installed / "backend").symlink_to(project / "backend", target_is_directory=True)
            (installed / "vendor").symlink_to(sysconfig.get_path("purelib"), target_is_directory=True)
            shutil.copyfile(project / "packaging/linux/launch.py", installed / "launch.py")
            root = Path(directory) / "photos"
            expected = SourceExpectation()

            with (
                patch.object(shared_sync_io, "_PROJECT_ROOT", installed),
                patch.object(shared_sync_io, "_UBUNTU_APP_ROOT", installed),
                patch.object(sys, "executable", interpreter),
            ):
                check = photo_source_probe.probe_photo_source_isolated
                unavailable = check(root, expected=expected)
                self.assertFalse(unavailable.available)
                self.assertEqual(unavailable.reason, "Der Bilderordner ist nicht erreichbar")
                root.mkdir()
                self.assertTrue(check(root, expected=expected).available)

    def test_hung_worker_times_out_while_another_source_can_reconnect(self):
        with tempfile.TemporaryDirectory() as directory:
            healthy = Path(directory) / "healthy"
            healthy.mkdir()
            hung = Path(directory) / "hung"
            ready = threading.Event()
            worker_command = shared_sync_io._worker_command

            def command(args, result_path):
                request = json.loads(Path(args[0]).read_text())
                if request["path"] == str(hung):
                    ready.set()
                    return [sys.executable, "-c", "import time; time.sleep(60)"], {}
                return worker_command(args, result_path)

            with (
                patch.object(shared_sync_io, "_worker_command", side_effect=command),
                patch.object(photo_source_probe, "_PROBE_SECONDS", 1.5),
                ThreadPoolExecutor(max_workers=2) as workers,
            ):
                check = photo_source_probe.probe_photo_source_isolated
                pending = workers.submit(check, hung, expected=SourceExpectation())
                self.assertTrue(ready.wait(1))
                reachable = workers.submit(check, healthy, expected=SourceExpectation()).result(timeout=2)
                self.assertTrue(reachable.available)
                self.assertFalse(pending.result(timeout=3).available)
            self.assertTrue(check(healthy, expected=SourceExpectation()).available)
