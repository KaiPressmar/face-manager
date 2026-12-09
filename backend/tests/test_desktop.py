import base64
import os
import signal
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, call, mock_open, patch

from backend.services import desktop


class OpenFileLocationTest(unittest.TestCase):
    @patch("backend.services.desktop.subprocess.run")
    @patch.dict("os.environ", {"WSL_DISTRO_NAME": "Ubuntu"})
    def test_wsl_opens_windows_explorer_and_selects_file(self, run):
        windows_path = r"D:\Photos & Familie\O'Brien $(1) 100%.jpg"
        translated = MagicMock(stdout=f"{windows_path}\n")
        revealed = MagicMock(stdout="")
        run.side_effect = [translated, revealed]

        desktop.open_file_location("/mnt/d/Photos/image.jpg")

        self.assertEqual(run.call_count, 2)
        self.assertEqual(
            run.call_args_list[0],
            call(
                ["wslpath", "-w", "/mnt/d/Photos/image.jpg"],
                check=True,
                capture_output=True,
                text=True,
            ),
        )
        reveal_command = run.call_args_list[1].args[0]
        self.assertEqual(reveal_command[:4], [
            "powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand"
        ])
        decoded_script = base64.b64decode(reveal_command[4]).decode("utf-16-le")
        self.assertNotIn(windows_path, decoded_script)
        path_payload = base64.b64encode(windows_path.encode("utf-8")).decode(
            "ascii"
        )
        self.assertIn(path_payload, decoded_script)
        self.assertEqual(
            run.call_args_list[1].kwargs,
            {"check": True, "capture_output": True, "text": True},
        )

    @patch("backend.services.desktop.subprocess.Popen")
    @patch("backend.services.desktop.sys.platform", "linux")
    @patch.dict("os.environ", {}, clear=True)
    @patch("builtins.open", mock_open(read_data="Linux version"))
    def test_linux_opens_containing_directory(self, popen):
        desktop.open_file_location("/home/user/photos/image.jpg")

        popen.assert_called_once_with(["xdg-open", "/home/user/photos"])

    @patch("backend.services.desktop._reveal_with_windows_shell")
    @patch("backend.services.desktop.sys.platform", "win32")
    @patch("backend.services.desktop._is_wsl", return_value=False)
    def test_windows_reveals_file_with_spaces_and_special_characters(
        self, _is_wsl, reveal
    ):
        desktop.open_file_location(
            r"C:\Users\Test\My Photos & 100%\März_[1] # Urlaub.jpg"
        )

        reveal.assert_called_once_with(
            r"C:\Users\Test\My Photos & 100%\März_[1] # Urlaub.jpg"
        )

    @patch("backend.services.desktop._reveal_with_windows_shell")
    @patch("backend.services.desktop.sys.platform", "win32")
    @patch("backend.services.desktop._is_wsl", return_value=False)
    def test_windows_preserves_unc_path(self, _is_wsl, reveal):
        desktop.open_file_location(
            r"\\server name\Family Photos\Sommer & Meer\Bild 01.jpg"
        )

        reveal.assert_called_once_with(
            r"\\server name\Family Photos\Sommer & Meer\Bild 01.jpg"
        )

    @patch("backend.services.desktop.subprocess.Popen")
    @patch("backend.services.desktop.sys.platform", "darwin")
    @patch("backend.services.desktop._is_wsl", return_value=False)
    def test_macos_reveals_exact_file(self, _is_wsl, popen):
        desktop.open_file_location("/Users/test/My Photos/image.jpg")

        popen.assert_called_once_with(
            ["open", "-R", "/Users/test/My Photos/image.jpg"]
        )

    @patch("backend.services.desktop.subprocess.run")
    @patch("backend.services.desktop._is_wsl", return_value=True)
    def test_wsl_rejects_empty_path_translation(self, _is_wsl, run):
        run.return_value.stdout = "\n"

        with self.assertRaises(OSError):
            desktop.open_file_location("/mnt/d/missing.jpg")


@patch("backend.services.desktop.sys.platform", "linux")
@patch("backend.services.desktop.is_windows_host", return_value=os.name == "nt")
@patch("backend.services.desktop._is_wsl", return_value=False)
@patch("backend.services.desktop.subprocess.Popen")
class OpenPathFolderTest(unittest.TestCase):
    def test_file_can_be_absent_and_directory_opens_itself(self, popen, _is_wsl, _windows_host):
        popen.return_value.wait.return_value = 0
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary) / "Meine Fotos & Sicherungen"
            folder.mkdir()
            desktop.open_path_folder(str(folder))
            desktop.open_path_folder(str(folder / "error.log"), is_file=True)
            self.assertEqual(popen.call_args_list, [call(["xdg-open", str(folder)])] * 2)

    def test_missing_and_relative_folders_do_not_launch_file_manager(self, popen, _is_wsl, _windows_host):
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaisesRegex(ValueError, "nicht erreichbar"):
                desktop.open_path_folder(str(Path(temporary) / "missing"))
        with self.assertRaisesRegex(ValueError, "vollständigen Pfad"):
            desktop.open_path_folder("relative/path")
        popen.assert_not_called()

    def test_file_manager_error_is_reported(self, popen, _is_wsl, _windows_host):
        popen.return_value.wait.return_value = 3
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaises(subprocess.CalledProcessError):
                desktop.open_path_folder(temporary)

    @patch("backend.services.desktop.os.startfile", create=True)
    def test_windows_opens_the_directory_in_explorer(self, startfile, _popen, _is_wsl, _windows_host):
        with tempfile.TemporaryDirectory() as temporary, patch.object(desktop.sys, "platform", "win32"):
            desktop.open_path_folder(str(Path(temporary) / "backup.sqlite"), is_file=True)
        startfile.assert_called_once_with(temporary, "explore")


class ImportFolderPathTest(unittest.TestCase):
    @patch("backend.services.desktop.sys.platform", "win32")
    def test_windows_host_keeps_windows_path(self):
        normalized = desktop.normalize_import_folder_path(
            r"D:\Photos\Library\2025"
        )

        self.assertEqual(normalized, r"D:\Photos\Library\2025")

    @patch("backend.services.desktop.sys.platform", "linux")
    def test_linux_host_translates_windows_drive_path(self):
        normalized = desktop.normalize_import_folder_path(
            r"D:\Photos\Library\2025"
        )

        self.assertEqual(normalized, "/mnt/d/Photos/Library/2025")

    @patch("backend.services.desktop.sys.platform", "linux")
    def test_linux_host_leaves_linux_path_unchanged(self):
        normalized = desktop.normalize_import_folder_path("/photos/library ")

        self.assertEqual(normalized, "/photos/library ")

    @patch("backend.services.desktop._is_wsl", return_value=True)
    def test_wsl_display_path_is_converted_back_to_windows(self, _):
        display_path = desktop.to_display_path("/mnt/d/Photos/Library/2025 ")

        self.assertEqual(display_path, r"D:\Photos\Library\2025 ")

    @patch("backend.services.desktop._is_wsl", return_value=False)
    def test_non_wsl_display_path_is_left_unchanged(self, _):
        display_path = desktop.to_display_path("/photos/library")

        self.assertEqual(display_path, "/photos/library")

    @patch("backend.services.desktop.subprocess.run")
    @patch("backend.services.desktop._is_wsl", return_value=True)
    def test_wsl_folder_picker_uses_windows_dialog(self, _, run):
        run.return_value.stdout = "D:\\Photos\\Library \r\n"

        selected = desktop.pick_folder(prefer_windows_dialog=True)

        self.assertEqual(selected, r"D:\Photos\Library ")
        run.assert_called_once()


@patch("backend.services.desktop.sys.platform", "linux")
@patch("backend.services.desktop.is_wsl_host", return_value=False)
@patch("backend.services.desktop.subprocess.Popen")
class LinuxFolderPickerTest(unittest.TestCase):
    def setUp(self):
        desktop.start_native_folder_picker()
        self.addCleanup(desktop.start_native_folder_picker)

    def test_preserves_unicode_path_and_native_cancellation(self, popen, _is_wsl):
        process = popen.return_value
        process.returncode = 0
        process.communicate.side_effect = [(r'"/media/Familie/M\u00e4rz"', ""), ("null\n", "")]

        self.assertEqual(desktop.pick_folder(), "/media/Familie/März")
        self.assertIsNone(desktop.pick_folder())
        command = popen.call_args.args[0]
        self.assertEqual(command[:2], [desktop.sys.executable, "-I"])
        self.assertTrue(command[2].endswith("/linux_folder_picker.py"))
        process.communicate.assert_called_with(timeout=desktop.LINUX_PICKER_TIMEOUT_SECONDS)

    def test_child_signal_is_reported_and_next_picker_can_open(self, popen, _is_wsl):
        process = popen.return_value
        process.communicate.return_value = ("", "epoll_ctl: Invalid argument")
        process.returncode = -signal.SIGILL

        with self.assertRaises(subprocess.CalledProcessError) as error:
            desktop.pick_folder()
        self.assertEqual(error.exception.returncode, -signal.SIGILL)

        process.returncode = 0
        process.communicate.return_value = ('"/photos"', "")
        self.assertEqual(desktop.pick_folder(), "/photos")

    def test_timeout_kills_and_reaps_child(self, popen, _is_wsl):
        process = popen.return_value
        process.communicate.side_effect = [subprocess.TimeoutExpired("chooser", 180), ("", "")]

        with self.assertRaises(subprocess.TimeoutExpired):
            desktop.pick_folder()

        process.kill.assert_called_once_with()
        self.assertEqual(process.communicate.call_args_list, [call(timeout=180), call()])

    def test_open_chooser_blocks_another_and_shutdown_kills_it(self, popen, _is_wsl):
        process = popen.return_value
        process.poll.return_value = None
        process.returncode = -signal.SIGKILL

        def wait_for_dialog(*, timeout):
            with self.assertRaises(OSError):
                desktop.pick_folder()
            desktop.stop_native_folder_picker()
            return "", ""

        process.communicate.side_effect = wait_for_dialog
        with self.assertRaises(subprocess.CalledProcessError):
            desktop.pick_folder()
        with self.assertRaises(OSError):
            desktop.pick_folder()

        popen.assert_called_once()
        process.kill.assert_called_once_with()
