import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from backend.services.update_manager import UpdateError, UpdateManager
from backend.services.ubuntu_update import (
    _INSTALL_SCRIPT,
    launch_ubuntu_installer,
    read_ubuntu_install_result,
    terminal_command,
)


@unittest.skipUnless(sys.platform == "linux", "Ubuntu terminal handoff")
class UbuntuUpdateTest(unittest.TestCase):
    def test_terminal_selection_requires_system_tools(self):
        with patch("backend.services.ubuntu_update.os.access", side_effect=lambda path, _: path != "/usr/bin/ptyxis"):
            self.assertEqual(terminal_command(), ("/usr/bin/gnome-terminal", "--"))
        with patch("backend.services.ubuntu_update.os.access", side_effect=lambda path, _: path != "/usr/bin/sudo"):
            self.assertIsNone(terminal_command())

    def test_handoff_uses_literal_arguments_and_waits_for_terminal(self):
        run_terminal = subprocess.Popen
        terminal_process = None

        def terminal(args, **options):
            nonlocal terminal_process
            self.assertEqual(args[:3], ["/usr/bin/ptyxis", "--new-window", "--"])
            script = Path(args[-1])
            self.assertEqual(args[3:], ["/bin/sh", str(script)])
            self.assertNotIn("$", str(script))
            self.assertNotIn("LD_LIBRARY_PATH", options["env"])
            script.write_bytes(
                script.read_bytes().replace(
                    b"/usr/bin/sudo -- /usr/bin/apt install --",
                    b"printf 'APT package: %s\\n'",
                )
            )
            terminal_process = run_terminal(
                args[3:],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
                errors="surrogateescape",
                **options,
            )
            return terminal_process

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "Fotos & Bilder '${HOME} \udcff"
            path.mkdir()
            package = path / "example.deb"
            package.write_bytes(b"verified")
            checksum = hashlib.sha256(package.read_bytes()).hexdigest()
            with run_terminal(["/usr/bin/sleep", "10"]) as application:
                with (
                    patch.dict(os.environ, {"LD_LIBRARY_PATH": "/opt/face-manager/vendor"}),
                    patch("backend.services.ubuntu_update.os.getpid", return_value=application.pid),
                    patch("backend.services.ubuntu_update.subprocess.Popen", side_effect=terminal),
                ):
                    command = ("/usr/bin/ptyxis", "--new-window", "--")
                    launch_ubuntu_installer(command, package, checksum, "1.2.0")
                # The shell must finish even after Face Manager removes the temporary script.
                application.terminate()
                application.wait(timeout=5)
            self.assertIsNotNone(terminal_process)
            with terminal_process:
                stdout, _ = terminal_process.communicate(input="\n", timeout=5)
            self.assertEqual(terminal_process.returncode, 0)
            self.assertIn(f"APT package: {package}\n", stdout)
            self.assertEqual(
                read_ubuntu_install_result(path),
                {
                    "version": "1.2.0",
                    "status": "installed",
                    "exit_code": 0,
                },
            )

    def test_failed_terminal_launch_raises_before_app_shutdown(self):
        with patch("backend.services.ubuntu_update.subprocess.Popen") as terminal:
            terminal.return_value.poll.return_value = 1

            with self.assertRaisesRegex(OSError, "Terminal"):
                launch_ubuntu_installer(
                    ("/usr/bin/ptyxis", "--new-window", "--"), Path("/tmp/example.deb"), "checksum", "1.2.0"
                )

    def test_terminal_failure_falls_back_and_invalidates_previous_claim(self):
        primary = ("/usr/bin/ptyxis", "--new-window", "--")
        alternate = ("/usr/bin/gnome-terminal", "--")
        first_claim = None

        def terminal(args, **options):
            nonlocal first_claim
            claim = Path(args[-1]).parent / "claim"
            if args[0] == primary[0]:
                first_claim = claim
                options["stderr"].write(b"Terminal did not start")
                return Mock(poll=Mock(return_value=1))
            self.assertEqual(args[:2], list(alternate))
            self.assertIsNotNone(first_claim)
            self.assertFalse(first_claim.parent.exists())
            claim.mkdir()
            return Mock()

        with (
            patch("backend.services.ubuntu_update._terminal_commands", return_value=(primary, alternate)),
            patch("backend.services.ubuntu_update.subprocess.Popen", side_effect=terminal) as launch,
            self.assertLogs("face_manager.updates", level="WARNING") as logs,
        ):
            launch_ubuntu_installer(primary, Path("/tmp/example.deb"), "checksum", "1.2.0")
        self.assertEqual(launch.call_count, 2)
        self.assertIn("Terminal did not start", logs.output[0])

    def test_packaged_desktop_hands_off_only_once(self):
        command = ("/usr/bin/ptyxis", "--new-window", "--")
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory) / "face-manager_1.2.0_amd64.deb"
            package.write_bytes(b"verified")
            checksum = hashlib.sha256(b"verified").hexdigest()
            manager = UpdateManager()
            manager._cached_result = {"update_available": True}
            manager._candidate = {
                "version": "1.2.0",
                "installer_name": package.name,
                "installer_digest": f"sha256:{checksum}",
            }
            manager._set_download_ready(manager._candidate, package, 8, checksum)

            with (
                patch("backend.services.update_manager.get_project_root", return_value=Path("/opt/face-manager")),
                patch("backend.services.update_manager.get_build_variant", return_value="linux"),
                patch("backend.services.update_manager.terminal_command", return_value=command),
                patch("backend.services.update_signing.UPDATE_SIGNING_PUBLIC_KEYS", ()),
                patch("backend.services.update_manager.launch_ubuntu_installer") as handoff,
            ):
                with patch("backend.services.update_manager._shutdown_callback", None):
                    self.assertFalse(manager.can_install())
                with patch("backend.services.update_manager._shutdown_callback"):
                    self.assertTrue(manager.can_install())
                    manager.launch_downloaded_installer("1.2.0")
                    with self.assertRaisesRegex(UpdateError, "bereits gestartet"):
                        manager.launch_downloaded_installer("1.2.0")
                handoff.assert_called_once_with(command, package, checksum, "1.2.0")

    def test_terminal_waits_for_app_exit_then_refuses_corrupt_package(self):
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory) / "example package.deb"
            package.write_bytes(b"changed")
            claim = Path(directory) / "claim"
            result = Path(directory) / "ubuntu-update-result"

            with subprocess.Popen(["/usr/bin/sleep", "10"]) as application:
                with subprocess.Popen(
                    [
                        "/bin/sh",
                        "-c",
                        _INSTALL_SCRIPT,
                        "face-manager-update",
                        str(application.pid),
                        str(package),
                        "bad",
                        str(claim),
                        str(result),
                        "1.2.0",
                    ],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    text=True,
                ) as terminal:
                    try:
                        with self.assertRaises(subprocess.TimeoutExpired):
                            terminal.wait(timeout=0.2)
                    finally:
                        application.terminate()
                        application.wait(timeout=5)
                    stdout, _ = terminal.communicate(input="\n", timeout=5)

            self.assertTrue(claim.is_dir())
            self.assertEqual(terminal.returncode, 1)
            self.assertIn("nicht verifiziert", stdout)
            self.assertEqual(
                read_ubuntu_install_result(Path(directory)),
                {
                    "version": "1.2.0",
                    "status": "checksum_failed",
                    "exit_code": 1,
                },
            )

    def test_apt_failure_retains_the_exit_code_for_the_next_application_start(self):
        script = _INSTALL_SCRIPT.replace("/usr/bin/sudo -- /usr/bin/apt install --", "/bin/sh -c 'exit 100' --")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            package = path / "example.deb"
            package.write_bytes(b"verified")
            checksum = hashlib.sha256(package.read_bytes()).hexdigest()
            # There is no process with this PID on Linux, so the script may continue.
            nonexistent_pid = str(1 << 30)
            terminal = subprocess.run(
                [
                    "/bin/sh",
                    "-c",
                    script,
                    "face-manager-update",
                    nonexistent_pid,
                    str(package),
                    checksum,
                    str(path / "claim"),
                    str(path / "ubuntu-update-result"),
                    "1.2.0",
                ],
                input="\n",
                capture_output=True,
                text=True,
                timeout=5,
            )
            self.assertEqual(terminal.returncode, 1)
            self.assertEqual(
                read_ubuntu_install_result(path),
                {
                    "version": "1.2.0",
                    "status": "apt_failed",
                    "exit_code": 100,
                },
            )

    def test_install_result_rejects_symlink_and_invalid_content(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            result = path / "ubuntu-update-result"
            other = path / "other"
            other.write_text("1.2.0\ninstalled\n0\n", encoding="ascii")
            result.symlink_to(other)
            self.assertIsNone(read_ubuntu_install_result(path))
            result.unlink()
            result.write_text("invalid\n", encoding="ascii")
            self.assertIsNone(read_ubuntu_install_result(path))


if __name__ == "__main__":
    unittest.main()
