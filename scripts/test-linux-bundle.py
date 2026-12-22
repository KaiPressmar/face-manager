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
        for path in bundle.REQUIRED_FILES:
            self.write(path, "")
        for path, source in bundle.LICENSE_FILES.items():
            self.write(path, (PROJECT_ROOT / source).read_text(encoding="utf-8"))
        self.write(f"{bundle.PREFIX}/vendor/onnxruntime_ep_openvino/provider.so", "")
        for name, filename in bundle.REQUIRED_THIRD_PARTY_LICENSES:
            self.write(f"{bundle.THIRD_PARTY_DIR}/{name}-1.0/{filename}", "license")
        self.write(
            bundle.DESKTOP_FILE, "[Desktop Entry]\nName=Face Manager\nIcon=face-manager\nStartupWMClass=face-manager\n"
        )
        shutil.copyfile(bundle.DESKTOP_ICON_SOURCE, self.package / bundle.DESKTOP_ICON)
        changelog = patch.object(
            bundle,
            "load_changelog",
            return_value={
                "releases": [
                    {"version": "1.2.3", "date": "2026-03-20", "sections": []},
                ]
            },
        )
        self.addCleanup(changelog.stop)
        changelog.start()
        bundle.metainfo(self.package, "1.2.3")
        self.write(f"{bundle.PREFIX}/BUILD_VARIANT", "linux\n")
        self.write(f"{bundle.PREFIX}/VERSION", "1.2.3\n")
        self.write_target(bundle.TARGETS["26.04"])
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

    def write_target(self, target):
        self.write(
            bundle.MANIFEST,
            json.dumps(
                {
                    "format": bundle.MANIFEST_FORMAT,
                    "version": "1.2.3",
                    "target": target.label,
                    "python_abi": target.python_abi,
                    "distributions": target.distributions,
                }
            ),
        )
        for name, version in target.distributions.items():
            self.write(f"{bundle.PREFIX}/vendor/{name.replace('-', '_')}-{version}.dist-info/METADATA", "")
        self.write(target.onnxruntime_extension, "")
        self.write(
            "DEBIAN/control",
            "Package: face-manager\nVersion: 1.2.3\nArchitecture: amd64\n"
            "Maintainer: Test <test@example.com>\nDescription: Face Manager package inspection fixture\n"
            f"Depends: {', '.join(target.runtime_dependencies)}\n",
        )

    def check_package(self):
        build = subprocess.run(
            ["dpkg-deb", "--build", "--root-owner-group", self.package, self.artifact], capture_output=True, text=True
        )
        self.assertEqual(build.returncode, 0, build.stderr)
        bundle.check(self.artifact, "1.2.3")

    def test_package_accepts_the_visual_encoder_graph_and_recipe(self):
        self.check_package()

    def test_package_accepts_each_release_and_preserves_asset_names(self):
        names = {
            "22.04": "face-manager_1.2.3_ubuntu-22.04_amd64.deb",
            "24.04": "face-manager_1.2.3_ubuntu-24.04_amd64.deb",
            "26.04": "face-manager_1.2.3_amd64.deb",
        }
        for release, name in names.items():
            with self.subTest(release=release):
                target = bundle.TARGETS[release]
                self.assertEqual(target.artifact_name("1.2.3"), name)
                self.write_target(target)
                self.check_package()

    def test_package_rejects_control_dependencies_for_another_release(self):
        target = bundle.TARGETS["24.04"]
        self.write_target(target)
        control = self.package / "DEBIAN/control"
        control.write_text(control.read_text(encoding="utf-8").replace("3.12~", "3.10~"), encoding="utf-8")
        with self.assertRaisesRegex(SystemExit, "Missing Ubuntu runtime dependencies for the declared target"):
            self.check_package()

    def test_package_accepts_the_previously_released_ubuntu_26_04_manifest(self):
        manifest = self.package / bundle.MANIFEST
        data = json.loads(manifest.read_text(encoding="utf-8"))
        del data["format"]
        manifest.write_text(json.dumps(data), encoding="utf-8")
        control = self.package / "DEBIAN/control"
        old_fields = "python3 (>= 3.14~), python3 (<< 3.15~)"
        control.write_text(control.read_text(encoding="utf-8").replace(old_fields, "python3.14"), encoding="utf-8")
        self.check_package()

    def test_package_requires_onnxruntime_for_the_declared_python_abi(self):
        (self.package / bundle.TARGETS["26.04"].onnxruntime_extension).unlink()
        with self.assertRaisesRegex(SystemExit, "ONNX Runtime extension does not match the declared Python ABI"):
            self.check_package()

    def test_package_requires_appstream_metainfo(self):
        (self.package / bundle.APPSTREAM_FILE).unlink()
        with self.assertRaisesRegex(SystemExit, "Missing package files: .*metainfo.xml"):
            self.check_package()

    def test_package_rejects_an_appstream_icon_mismatch(self):
        path = self.package / bundle.APPSTREAM_FILE
        path.write_text(
            path.read_text(encoding="utf-8").replace(
                '<icon type="stock">face-manager</icon>',
                '<icon type="stock">other</icon>',
            ),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(SystemExit, "AppStream metainfo does not match"):
            self.check_package()

    def test_package_rejects_an_appstream_release_mismatch(self):
        path = self.package / bundle.APPSTREAM_FILE
        path.write_text(
            path.read_text(encoding="utf-8").replace('version="1.2.3"', 'version="1.2.4"'), encoding="utf-8"
        )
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

    def test_package_requires_third_party_license_texts(self):
        (self.package / bundle.THIRD_PARTY_DIR / "nvidia_cudnn_cu12-1.0/License.txt").unlink()
        with self.assertRaisesRegex(SystemExit, "Missing third-party license text: nvidia_cudnn_cu12"):
            self.check_package()

    def test_licenses_copies_distribution_license_files(self):
        vendor = self.package / "wheels"
        output = self.package / "out"
        for name, filename in bundle.REQUIRED_THIRD_PARTY_LICENSES:
            nested = "licenses/" if name.startswith("nvidia") else ""
            self.write(f"wheels/{name}-1.0.dist-info/{nested}{filename}", "license")
            self.write(f"wheels/{name}-1.0.dist-info/METADATA", "")
        bundle.licenses(vendor, output)
        self.assertTrue((output / "nvidia_cudnn_cu12-1.0/licenses/License.txt").is_file())
        self.assertFalse((output / "nvidia_cudnn_cu12-1.0/METADATA").exists())
        (output / "opencv_python_headless-1.0/LICENSE.txt").unlink()
        (vendor / "opencv_python_headless-1.0.dist-info/LICENSE.txt").unlink()
        with self.assertRaisesRegex(SystemExit, "opencv_python_headless/LICENSE.txt"):
            bundle.licenses(vendor, self.package / "out2")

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
