#!/usr/bin/env python3

import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree


PROJECT_ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("linux_bundle", PROJECT_ROOT / "packaging/linux/bundle.py")
bundle = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bundle)
ENCODER_DIR = Path("backend/models/visual-assets")


@unittest.skipUnless(shutil.which("dpkg-deb"), "Requires dpkg-deb")
class LinuxBundleTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.package = Path(scratch.name) / "package"
        self.artifact = Path(scratch.name) / "face-manager.deb"
        wheel_metadata = {
            f"{bundle.PREFIX}/vendor/{name.replace('-', '_')}-{version}.dist-info/METADATA"
            for name, version in bundle.EXPECTED_DISTRIBUTIONS.items()
        }
        for path in bundle.REQUIRED_FILES | wheel_metadata:
            self.write(path, "")
        self.write(f"{bundle.PREFIX}/vendor/onnxruntime_ep_openvino/provider.so", "")
        self.write(bundle.DESKTOP_FILE, "[Desktop Entry]\nName=Face Manager\nIcon=face-manager\nStartupWMClass=face-manager\n")
        shutil.copyfile(bundle.DESKTOP_ICON_SOURCE, self.package / bundle.DESKTOP_ICON)
        changelog = patch.object(bundle, "load_changelog", return_value={"releases": [
            {"version": "1.2.3", "date": "2026-03-20", "sections": []},
        ]})
        self.addCleanup(changelog.stop)
        changelog.start()
        bundle.metainfo(self.package, "1.2.3")
        self.write(f"{bundle.PREFIX}/BUILD_VARIANT", "linux\n")
        self.write(f"{bundle.PREFIX}/VERSION", "1.2.3\n")
        self.write(bundle.MANIFEST, json.dumps({
            "version": "1.2.3", "target": bundle.TARGET, "python_abi": "3.14",
            "distributions": bundle.EXPECTED_DISTRIBUTIONS,
        }))
        self.write("DEBIAN/control", "Package: face-manager\nVersion: 1.2.3\nArchitecture: amd64\n"
                   "Maintainer: Test <test@example.com>\nDescription: Face Manager package inspection fixture\n"
                   f"Depends: {', '.join(bundle.RUNTIME_DEPENDENCIES)}\n")
        (self.package / "DEBIAN").chmod(0o755)
        (self.package / "usr/bin/face-manager").chmod(0o755)
        self.encoder_dir = self.package / bundle.PREFIX / ENCODER_DIR
        self.encoder_dir.mkdir(parents=True, exist_ok=True)
        for filename in ("mobilenet.onnx", "mobilenet.json", "LICENSE"):
            shutil.copyfile(PROJECT_ROOT / ENCODER_DIR / filename, self.encoder_dir / filename)

    def write(self, name, content):
        path = self.package / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def check_package(self):
        build = subprocess.run(["dpkg-deb", "--build", "--root-owner-group", self.package, self.artifact],
                               capture_output=True, text=True)
        self.assertEqual(build.returncode, 0, build.stderr)
        bundle.check(self.artifact, "1.2.3")

    def test_package_accepts_the_visual_encoder_graph_and_recipe(self):
        self.check_package()

    def test_package_requires_appstream_metainfo(self):
        (self.package / bundle.APPSTREAM_FILE).unlink()
        with self.assertRaisesRegex(SystemExit, "Missing package files: .*metainfo.xml"):
            self.check_package()

    def test_package_rejects_an_appstream_icon_mismatch(self):
        path = self.package / bundle.APPSTREAM_FILE
        path.write_text(path.read_text(encoding="utf-8").replace(
            '<icon type="stock">face-manager</icon>', '<icon type="stock">other</icon>',
        ), encoding="utf-8")
        with self.assertRaisesRegex(SystemExit, "AppStream metainfo does not match"):
            self.check_package()

    def test_package_rejects_an_appstream_release_mismatch(self):
        path = self.package / bundle.APPSTREAM_FILE
        path.write_text(path.read_text(encoding="utf-8").replace('version="1.2.3"', 'version="1.2.4"'),
                        encoding="utf-8")
        with self.assertRaisesRegex(SystemExit, "AppStream release does not match"):
            self.check_package()

    def test_package_omits_undated_appstream_releases(self):
        with patch.object(bundle, "load_changelog", return_value={"releases": []}):
            bundle.metainfo(self.package, "1.2.3")
            metadata = ElementTree.parse(self.package / bundle.APPSTREAM_FILE)
            self.assertIsNone(metadata.find("releases"))
            self.check_package()

    def test_package_rejects_a_modified_desktop_icon(self):
        self.write(bundle.DESKTOP_ICON, '<svg viewBox="0 0 1 1"/>')
        with self.assertRaisesRegex(SystemExit, "official Face Manager icon"):
            self.check_package()

    def test_package_requires_the_recipe(self):
        (self.encoder_dir / "mobilenet.json").unlink()
        with self.assertRaisesRegex(SystemExit, "Missing package files: .*mobilenet.json"):
            self.check_package()

    def test_package_rejects_a_modified_graph(self):
        (self.encoder_dir / "mobilenet.onnx").write_bytes(b"not the pinned graph")
        with self.assertRaisesRegex(SystemExit, "visual encoder asset differs"):
            self.check_package()

    def test_package_rejects_additional_models(self):
        self.write(f"{bundle.PREFIX}/vendor/unexpected.onnx", "")
        with self.assertRaisesRegex(SystemExit, "An ONNX model was bundled"):
            self.check_package()


if __name__ == "__main__":
    unittest.main()
