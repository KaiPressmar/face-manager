import hashlib
import io
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from backend.services import update_signing
from backend.services.update_manager import (
    UpdateError,
    UpdateManager,
    _UpdateRedirectHandler,
    parse_latest_release,
    parse_semver,
)


def release_payload(version="1.2.0", variant="cpu", content=b"installer", ubuntu_suffix=""):
    suffix = "-GPU" if variant == "gpu" else ""
    installer = (
        f"face-manager_{version}{ubuntu_suffix}_amd64.deb"
        if variant == "linux"
        else f"FaceManager-Setup{suffix}-{version}.exe"
    )
    checksum = hashlib.sha256(content).hexdigest()
    base = f"https://github.com/KaiPressmar/face-manager/releases/download/v{version}"
    return {
        "tag_name": f"v{version}",
        "html_url": f"https://github.com/KaiPressmar/face-manager/releases/tag/v{version}",
        "published_at": "2026-07-20T12:00:00Z",
        "draft": False,
        "prerelease": False,
        "body": "# Face Manager\n\n## Neu\n\n- Ein sichtbares Update.\n",
        "assets": [
            {
                "name": installer,
                "browser_download_url": f"{base}/{installer}",
                "digest": f"sha256:{checksum}",
            },
            {
                "name": f"{installer}.sha256",
                "browser_download_url": f"{base}/{installer}.sha256",
            },
            {
                "name": f"{installer}.sig",
                "browser_download_url": f"{base}/{installer}.sig",
            },
        ],
    }


class FakeResponse(io.BytesIO):
    def __init__(self, content: bytes, url: str, content_length: bool = True):
        super().__init__(content)
        self._url = url
        self.headers = {"Content-Length": str(len(content))} if content_length else {}

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


class UpdateMetadataTest(unittest.TestCase):
    def test_semver_comparison_is_numeric(self):
        self.assertGreater(parse_semver("v1.10.0"), parse_semver("1.9.9"))

    def test_release_selects_exact_gpu_installer_and_high_level_notes(self):
        result, candidate = parse_latest_release(release_payload(variant="gpu"), "1.1.9", "gpu")

        self.assertTrue(result["update_available"])
        self.assertTrue(result["download_available"])
        self.assertEqual(result["installer_name"], "FaceManager-Setup-GPU-1.2.0.exe")
        self.assertEqual(
            result["sections"],
            [{"title": "Neu", "items": ["Ein sichtbares Update."]}],
        )
        self.assertEqual(candidate["version"], "1.2.0")

    def test_release_without_matching_checksum_is_not_downloadable(self):
        payload = release_payload()
        payload["assets"] = [payload["assets"][0], payload["assets"][2]]

        result, candidate = parse_latest_release(payload, "1.1.0", "cpu")

        self.assertTrue(result["update_available"])
        self.assertFalse(result["download_available"])
        self.assertIsNone(candidate)

    def test_desktop_channels_select_the_packages_for_each_os(self):
        combined = release_payload(variant="windows")
        for suffix in ("", "_ubuntu-22.04", "_ubuntu-24.04"):
            combined["assets"].extend(release_payload(variant="linux", ubuntu_suffix=suffix)["assets"])

        for variant, abi, filename in (
            ("windows", (3, 12), "FaceManager-Setup-1.2.0.exe"),
            ("linux", (3, 10), "face-manager_1.2.0_ubuntu-22.04_amd64.deb"),
            ("linux", (3, 12), "face-manager_1.2.0_ubuntu-24.04_amd64.deb"),
            ("linux", (3, 14), "face-manager_1.2.0_amd64.deb"),
        ):
            with (
                self.subTest(variant=variant, abi=abi),
                patch("backend.services.update_manager.platform.freedesktop_os_release", return_value={"ID": "ubuntu"}),
                patch("backend.services.update_manager.sys.version_info", abi),
            ):
                result, candidate = parse_latest_release(combined, "1.1.0", variant)
                self.assertEqual(result["installer_name"], filename)
                self.assertTrue(candidate["checksum_url"].endswith(f"/{filename}.sha256"))

    def test_linux_update_never_falls_back_to_an_incompatible_package(self):
        payload = release_payload(variant="linux")
        for os_id, abi in (("ubuntu", (3, 10)), ("ubuntu", (3, 13)), ("debian", (3, 14))):
            with (
                self.subTest(os_id=os_id, abi=abi),
                patch("backend.services.update_manager.platform.freedesktop_os_release", return_value={"ID": os_id}),
                patch("backend.services.update_manager.sys.version_info", abi),
            ):
                result, candidate = parse_latest_release(payload, "1.1.0", "linux")
                self.assertTrue(result["update_available"])
                self.assertFalse(result["download_available"])
                self.assertIsNone(candidate)

    def test_prerelease_is_rejected(self):
        payload = release_payload()
        payload["prerelease"] = True

        with self.assertRaises(UpdateError):
            parse_latest_release(payload, "1.1.0", "cpu")

    def test_release_asset_is_bound_to_the_release_tag(self):
        payload = release_payload()
        asset = payload["assets"][0]
        asset["browser_download_url"] = asset["browser_download_url"].replace("/v1.2.0/", "/v1.3.0/")
        with self.assertRaises(UpdateError):
            parse_latest_release(payload, "1.1.0", "cpu")

    def test_untrusted_redirect_is_rejected_before_the_request(self):
        request = urllib.request.Request("https://github.com/")
        handler = _UpdateRedirectHandler()
        with self.assertRaises(UpdateError):
            handler.redirect_request(request, None, 302, "", {}, "https://example.invalid/")
        cdn = "https://release-assets.githubusercontent.com/update"
        self.assertEqual(handler.redirect_request(request, None, 302, "", {}, cdn).full_url, cdn)

    def test_release_request_is_cached_for_one_hour(self):
        manager = UpdateManager()
        response = FakeResponse(
            json.dumps(release_payload()).encode("utf-8"),
            "https://api.github.com/repos/KaiPressmar/face-manager/releases/latest",
        )
        with (
            patch.object(manager, "_request", return_value=response) as request,
            patch(
                "backend.services.update_manager.time.monotonic",
                side_effect=[100.0, 3699.0],
            ),
        ):
            first = manager.check("1.1.0", "cpu")
            second = manager.check("1.1.0", "cpu")

        request.assert_called_once()
        self.assertEqual(first, second)

    def test_slow_release_check_leaves_verified_cache_readable(self):
        manager = UpdateManager()
        manager._cached_result, manager._candidate = parse_latest_release(release_payload(), "1.1.0", "cpu")
        manager._last_checked = time.monotonic()
        started = threading.Event()
        finish = threading.Event()

        def delayed_request(url):
            started.set()
            if not finish.wait(5):
                raise TimeoutError("Test did not finish the release fetch")
            return FakeResponse(json.dumps(release_payload("1.3.0")).encode(), url)

        with (
            patch.object(manager, "_request", side_effect=delayed_request) as request,
            ThreadPoolExecutor(2) as workers,
        ):
            refresh = workers.submit(manager.check, "1.1.0", "cpu", force=True)
            try:
                self.assertTrue(started.wait(5))
                read = workers.submit(manager.get_cached_release, "1.2.0")
                self.assertEqual(read.result(timeout=2)["latest_version"], "1.2.0")
                cache_hit = workers.submit(manager.check, "1.1.0", "cpu")
                self.assertEqual(cache_hit.result(timeout=2)["latest_version"], "1.2.0")
            finally:
                finish.set()
            self.assertEqual(refresh.result(timeout=5)["latest_version"], "1.3.0")
            request.assert_called_once()

    def test_overlapping_forced_checks_share_matching_release(self):
        manager = UpdateManager()
        started = threading.Event()
        waiter = threading.Event()
        finish = threading.Event()
        fetch_lock = manager._release_fetch_lock

        class ObservedFetchLock:
            def __enter__(self):
                if started.is_set():
                    waiter.set()
                return fetch_lock.__enter__()

            def __exit__(self, *args):
                return fetch_lock.__exit__(*args)

        def delayed_request(url):
            started.set()
            if not finish.wait(5):
                raise TimeoutError("Test did not finish the release fetch")
            return FakeResponse(json.dumps(release_payload()).encode(), url)

        with (
            patch.object(manager, "_release_fetch_lock", ObservedFetchLock()),
            patch.object(manager, "_request", side_effect=delayed_request) as request,
            ThreadPoolExecutor(2) as workers,
        ):
            first = workers.submit(manager.check, "1.1.0", "cpu", force=True)
            try:
                self.assertTrue(started.wait(5))
                second = workers.submit(manager.check, "1.1.0", "cpu", force=True)
                self.assertTrue(waiter.wait(5))
            finally:
                finish.set()
            self.assertEqual(first.result(timeout=5), second.result(timeout=5))
            request.assert_called_once()


@patch.object(update_signing, "UPDATE_SIGNING_PUBLIC_KEYS", ())
class UpdateDownloadTest(unittest.TestCase):
    def test_activity_reports_bounded_progress_and_verified_completion(self):
        snapshots = []
        manager = UpdateManager(snapshots.append)
        content = b"a" * (2 * 1024 * 1024)
        manager._cached_result, manager._candidate = parse_latest_release(
            release_payload(content=content), "1.1.0", "cpu"
        )
        checksum = hashlib.sha256(content).hexdigest()

        def immediate_worker(*, target, args, **_options):
            class Worker:
                def start(self):
                    target(*args)

            return Worker()

        with (
            tempfile.TemporaryDirectory() as folder,
            patch("backend.services.update_manager.threading.Thread", side_effect=immediate_worker),
            patch.object(manager, "_fetch_checksum", return_value=checksum),
            patch.object(
                manager,
                "_request",
                return_value=FakeResponse(content, "https://objects.githubusercontent.com/installer"),
            ),
            patch("backend.services.update_manager.time.monotonic", side_effect=[10.0, 10.1, 10.8, 10.9, 11.0]),
        ):
            self.assertEqual(manager.start_download("1.2.0", Path(folder))["status"], "ready")

        self.assertEqual(
            [snapshot["status"] for snapshot in snapshots], ["downloading", "downloading", "downloading", "ready"]
        )
        self.assertEqual(
            [snapshot["downloaded_bytes"] for snapshot in snapshots], [0, 0, len(content) // 2, len(content)]
        )
        self.assertEqual(snapshots[-1]["total_bytes"], len(content))
        self.assertNotIn("path", snapshots[-1])
        self.assertNotIn("sha256", snapshots[-1])

    def test_activity_error_hides_private_download_error_details(self):
        snapshots = []
        manager = UpdateManager(snapshots.append)
        _, candidate = parse_latest_release(release_payload(), "1.1.0", "cpu")
        manager._set_download_error(candidate, OSError("private folder name"))

        self.assertEqual(snapshots, [{"status": "error", "version": "1.2.0"}])
        self.assertIn("private folder name", manager.download_state()["error"])

    def test_directory_failure_leaves_a_retryable_error(self):
        manager = UpdateManager()
        _, candidate = parse_latest_release(release_payload(), "1.1.0", "cpu")

        with tempfile.TemporaryDirectory() as temporary_directory:
            blocked = Path(temporary_directory) / "updates"
            blocked.write_text("not a directory", encoding="utf-8")
            manager._download_state = {"status": "downloading"}
            manager._download(candidate, blocked, "1.1.0")

        self.assertEqual(manager.download_state()["status"], "error")

    def test_cleanup_failure_preserves_the_download_error(self):
        manager = UpdateManager()
        _, candidate = parse_latest_release(release_payload(), "1.1.0", "cpu")
        response = FakeResponse(b"installer", "https://objects.githubusercontent.com/installer")
        response.read = unittest.mock.Mock(side_effect=OSError("Connection interrupted"))

        with (
            tempfile.TemporaryDirectory() as temporary_directory,
            patch.object(manager, "_fetch_checksum", return_value="unused"),
            patch.object(manager, "_request", return_value=response),
            patch.object(Path, "unlink", side_effect=PermissionError("Partial file locked")),
        ):
            manager._download_state = {"status": "downloading"}
            manager._download(candidate, Path(temporary_directory), "1.1.0")

        self.assertEqual(manager.download_state()["status"], "error")
        self.assertEqual(manager.download_state()["error"], "Connection interrupted")

    def test_thread_start_failure_allows_retry(self):
        manager = UpdateManager()
        manager._cached_result, manager._candidate = parse_latest_release(release_payload(), "1.1.0", "cpu")
        version = str(manager._cached_result["latest_version"])

        with (
            tempfile.TemporaryDirectory() as temporary_directory,
            patch("backend.services.update_manager.threading.Thread") as worker,
        ):
            worker.return_value.start.side_effect = [RuntimeError("Cannot start worker"), None]
            target = Path(temporary_directory)
            failed = manager.start_download(version, target)
            retried = manager.start_download(version, target)

        self.assertEqual(failed["status"], "error")
        self.assertEqual(retried["status"], "downloading")
        self.assertEqual(worker.return_value.start.call_count, 2)

    def test_download_is_written_only_after_matching_checksum(self):
        content = b"verified installer bytes"
        payload = release_payload(content=content)
        result, candidate = parse_latest_release(payload, "1.1.0", "cpu")
        manager = UpdateManager()
        manager._cached_result = result
        manager._candidate = candidate
        checksum = hashlib.sha256(content).hexdigest()

        responses = [
            FakeResponse(
                f"{checksum}  {candidate['installer_name']}\n".encode("ascii"),
                "https://objects.githubusercontent.com/checksum",
            ),
            FakeResponse(
                content,
                "https://objects.githubusercontent.com/installer",
            ),
        ]
        with (
            tempfile.TemporaryDirectory() as temporary_directory,
            patch.object(manager, "_request", side_effect=responses),
        ):
            manager._download_state = {"status": "downloading"}
            manager._download(candidate, Path(temporary_directory), "1.1.0")
            state = manager.download_state()

            self.assertEqual(state["status"], "ready")
            self.assertEqual(state["sha256"], checksum)
            self.assertEqual(
                (Path(temporary_directory) / candidate["installer_name"]).read_bytes(),
                content,
            )

    def test_checksum_mismatch_never_publishes_installer(self):
        content = b"tampered installer"
        payload = release_payload(content=b"expected installer")
        result, candidate = parse_latest_release(payload, "1.1.0", "cpu")
        manager = UpdateManager()
        manager._cached_result = result
        manager._candidate = candidate
        expected = hashlib.sha256(b"expected installer").hexdigest()
        responses = [
            FakeResponse(
                f"{expected}  {candidate['installer_name']}\n".encode("ascii"),
                "https://objects.githubusercontent.com/checksum",
            ),
            FakeResponse(content, "https://objects.githubusercontent.com/installer"),
        ]

        with (
            tempfile.TemporaryDirectory() as temporary_directory,
            patch.object(manager, "_request", side_effect=responses),
        ):
            manager._download_state = {"status": "downloading"}
            manager._download(candidate, Path(temporary_directory), "1.1.0")

            self.assertEqual(manager.download_state()["status"], "error")
            self.assertFalse((Path(temporary_directory) / candidate["installer_name"]).exists())

    def test_cached_installer_is_reused_only_if_it_matches_the_published_hash(self):
        manager = UpdateManager()
        content = b"installer"
        _, candidate = parse_latest_release(release_payload(content=content), "1.1.0", "cpu")
        expected = hashlib.sha256(content).hexdigest()
        with (
            tempfile.TemporaryDirectory() as temporary_directory,
            patch.object(
                manager,
                "_fetch_checksum",
                return_value=expected,
            ),
            patch.object(manager, "_request") as request,
        ):
            directory = Path(temporary_directory)
            installer = directory / candidate["installer_name"]
            installer.write_bytes(content)
            manager._download(candidate, directory, "1.1.0")
            request.assert_not_called()
            self.assertEqual(manager.download_state()["status"], "ready")
            installer.write_bytes(b"corrupt")
            request.return_value = FakeResponse(content, "https://release-assets.githubusercontent.com/installer")
            manager._download(candidate, directory, "1.1.0")
            request.assert_called_once()
            self.assertEqual(installer.read_bytes(), content)
            self.assertEqual(manager.download_state()["status"], "ready")

    def test_checksum_must_apply_to_exactly_the_expected_installer(self):
        manager = UpdateManager()
        _, candidate = parse_latest_release(release_payload(), "1.1.0", "cpu")
        digest = candidate["installer_digest"].removeprefix("sha256:")
        contents = f"{digest}  another.exe\n{digest}  {candidate['installer_name']}\n"
        response = FakeResponse(contents.encode("ascii"), "https://objects.githubusercontent.com/checksum")
        with patch.object(manager, "_request", return_value=response), self.assertRaises(UpdateError):
            manager._fetch_checksum(candidate)

    def test_installing_changed_file_clears_ready_state_and_allows_retry(self):
        manager = UpdateManager()
        content = b"installer"
        manager._cached_result, candidate = parse_latest_release(
            release_payload(content=content),
            "1.1.0",
            "cpu",
        )
        manager._candidate = candidate
        expected = hashlib.sha256(content).hexdigest()
        with (
            tempfile.TemporaryDirectory() as temporary_directory,
            patch.object(
                manager,
                "can_install",
                return_value=True,
            ),
            patch("backend.services.update_manager.subprocess.Popen") as launch,
        ):
            installer = Path(temporary_directory) / candidate["installer_name"]
            installer.write_bytes(b"tampered!")
            manager._set_download_ready(candidate, installer, len(content), expected)
            with self.assertRaisesRegex(UpdateError, "verändert"):
                manager.launch_downloaded_installer(candidate["version"])
            launch.assert_not_called()
            self.assertEqual(manager.download_state()["status"], "error")


class UpdateSignatureTest(unittest.TestCase):
    def setUp(self):
        self.private_key = update_signing.generate_private_key()
        self.public_key = update_signing.public_key_for(self.private_key)
        keys = patch.object(update_signing, "UPDATE_SIGNING_PUBLIC_KEYS", (self.public_key,))
        keys.start()
        self.addCleanup(keys.stop)
        self.content = b"signed installer"
        self.checksum = hashlib.sha256(self.content).hexdigest()
        self.manager = UpdateManager()
        self.manager._cached_result, self.candidate = parse_latest_release(
            release_payload(content=self.content), "1.1.0", "cpu"
        )
        self.manager._candidate = self.candidate

    def responses(self, signature):
        name = self.candidate["installer_name"]
        return [
            FakeResponse(
                f"{self.checksum}  {name}\n".encode("ascii"), "https://objects.githubusercontent.com/checksum"
            ),
            FakeResponse(f"{signature}\n".encode("ascii"), "https://objects.githubusercontent.com/signature"),
            FakeResponse(self.content, "https://objects.githubusercontent.com/installer"),
        ]

    def download(self, signature, directory):
        with patch.object(self.manager, "_request", side_effect=self.responses(signature)):
            self.manager._download_state = {"status": "downloading"}
            self.manager._download(self.candidate, directory, "1.1.0")
        return self.manager.download_state()

    def test_valid_signature_is_downloaded_and_launched(self):
        signature = update_signing.sign_update(self.private_key, self.candidate["installer_name"], self.checksum)
        self.assertTrue(self.candidate["signature_url"].endswith(f"/v1.2.0/{self.candidate['installer_name']}.sig"))
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(
                self.manager,
                "can_install",
                return_value=True,
            ),
            patch("backend.services.update_manager.sys.platform", "win32"),
            patch("backend.services.update_manager.subprocess.Popen") as launch,
        ):
            state = self.download(signature, Path(folder))
            self.assertEqual(state["status"], "ready")
            self.assertNotIn("signature", state)
            self.manager.launch_downloaded_installer("1.2.0")
            launch.assert_called_once()

    def test_signature_must_match_digest_asset_name_and_trusted_key(self):
        name = self.candidate["installer_name"]
        other_key = update_signing.generate_private_key()
        for label, signature in (
            ("tampered digest", update_signing.sign_update(self.private_key, name, "0" * 64)),
            (
                "older asset name",
                update_signing.sign_update(self.private_key, "FaceManager-Setup-1.1.0.exe", self.checksum),
            ),
            ("untrusted key", update_signing.sign_update(other_key, name, self.checksum)),
            ("malformed", "not base64"),
        ):
            with self.subTest(label), tempfile.TemporaryDirectory() as folder:
                state = self.download(signature, Path(folder))
                self.assertEqual(state["status"], "error")
                self.assertIn("Signatur", state["error"])
                self.assertFalse((Path(folder) / name).exists())

    def test_release_without_signature_is_not_downloadable_when_keys_are_configured(self):
        payload = release_payload(content=self.content)
        payload["assets"] = payload["assets"][:2]

        result, candidate = parse_latest_release(payload, "1.1.0", "cpu")

        self.assertTrue(result["update_available"])
        self.assertFalse(result["download_available"])
        self.assertIsNone(candidate)

    def test_signature_asset_is_bound_to_the_release_tag(self):
        payload = release_payload(content=self.content)
        signature = payload["assets"][2]
        signature["browser_download_url"] = signature["browser_download_url"].replace("/v1.2.0/", "/v1.1.0/")
        with self.assertRaises(UpdateError):
            parse_latest_release(payload, "1.1.0", "cpu")

    def test_launch_rechecks_the_signature_of_the_ready_installer(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(
                self.manager,
                "can_install",
                return_value=True,
            ),
            patch("backend.services.update_manager.subprocess.Popen") as launch,
        ):
            installer = Path(folder) / self.candidate["installer_name"]
            installer.write_bytes(self.content)
            forged = update_signing.sign_update(update_signing.generate_private_key(), installer.name, self.checksum)
            self.manager._set_download_ready(self.candidate, installer, len(self.content), self.checksum, forged)
            with self.assertRaisesRegex(UpdateError, "Signatur"):
                self.manager.launch_downloaded_installer("1.2.0")
            launch.assert_not_called()
            self.assertEqual(self.manager.download_state()["status"], "error")

    def test_without_keys_signatures_are_neither_required_nor_fetched(self):
        payload = release_payload(content=self.content)
        payload["assets"] = payload["assets"][:2]
        with patch.object(update_signing, "UPDATE_SIGNING_PUBLIC_KEYS", ()):
            result, candidate = parse_latest_release(payload, "1.1.0", "cpu")
            self.assertTrue(result["download_available"])
            self.assertNotIn("signature_url", candidate)
            responses = self.responses("unused")
            del responses[1]
            with (
                tempfile.TemporaryDirectory() as folder,
                patch.object(self.manager, "_request", side_effect=responses) as request,
            ):
                self.manager._download_state = {"status": "downloading"}
                self.manager._download(candidate, Path(folder), "1.1.0")
            self.assertEqual(self.manager.download_state()["status"], "ready")
            self.assertEqual(request.call_count, 2)


class UpdateCacheTest(unittest.TestCase):
    def test_cleanup_keeps_latest_pending_per_build_and_protects_recent_files(self):
        manager = UpdateManager()
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            names_to_remove = {
                "FaceManager-Setup-1.0.0.exe",
                "FaceManager-Setup-1.2.0.exe",
                "FaceManager-Setup-GPU-1.1.0.exe",
                "face-manager_1.1.0_amd64.deb",
                "face-manager_1.2.0_ubuntu-22.04_amd64.deb",
                "face-manager_1.1.0_ubuntu-24.04_amd64.deb.part",
                "FaceManager-Setup-1.0.0.exe.part",
                "FaceManager-Setup-1.3.0.exe.abc_1234.part",
            }
            names_to_keep = {
                "FaceManager-Setup-1.3.0.exe",
                "FaceManager-Setup-GPU-1.2.0.exe",
                "face-manager_1.2.0_amd64.deb",
                "face-manager_1.3.0_ubuntu-22.04_amd64.deb",
                "face-manager_1.2.0_ubuntu-24.04_amd64.deb",
                "OtherApp-Setup-1.0.0.exe",
                "FaceManager-Setup-1.0.0.exe.bak",
            }
            recent_files = {"FaceManager-Setup-1.1.0.exe", "FaceManager-Setup-1.4.0.exe.abc_1234.part"}
            old = time.time() - 48 * 60 * 60
            for name in names_to_keep | names_to_remove | recent_files:
                path = directory / name
                path.write_bytes(b"file")
                if name not in recent_files:
                    os.utime(path, (old, old))
            unrelated_directory = directory / "FaceManager-Setup-GPU-1.0.0.exe"
            unrelated_directory.mkdir()
            manager.cleanup_cache(directory, "1.1.0")
            self.assertEqual(
                {path.name for path in directory.iterdir()},
                names_to_keep | recent_files | {unrelated_directory.name},
            )

    def test_cleanup_ignores_linked_cache_directory_and_linked_installers(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            directory = root / "regular"
            directory.mkdir()
            installer = directory / "FaceManager-Setup-1.0.0.exe"
            installer.write_bytes(b"outside")
            old = time.time() - 48 * 60 * 60
            os.utime(installer, (old, old))
            linked_cache = root / "updates"
            try:
                linked_cache.symlink_to(directory, target_is_directory=True)
                linked_file = directory / "FaceManager-Setup-0.5.0.exe"
                linked_file.symlink_to(installer)
            except OSError as exc:
                self.skipTest(f"Symbolic links unavailable: {exc}")
            manager = UpdateManager()
            manager.cleanup_cache(linked_cache, "1.1.0")
            self.assertTrue(installer.is_file())
            manager.cleanup_cache(directory, "1.1.0")
            self.assertTrue(linked_file.is_symlink())


if __name__ == "__main__":
    unittest.main()
