import runpy
import tempfile
import unittest
from pathlib import Path


MODULE = Path(__file__).resolve().parents[2] / "packaging/windows/license_files.py"


class LicenseFilesTest(unittest.TestCase):
    def setUp(self):
        self.module = runpy.run_path(str(MODULE))
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.app = Path(temp.name)

    def test_requires_license_texts_for_notices_that_name_them(self):
        validate = self.module["validate_license_bundle"]
        with self.assertRaisesRegex(RuntimeError, "frontend license texts"):
            validate(self.app)
        frontend = self.app / "_internal" / "frontend" / "dist" / "LICENSES.txt"
        frontend.parent.mkdir(parents=True)
        frontend.write_text("Frontend license texts", encoding="utf-8")
        root = self.app / "_internal" / "licenses"
        for name in ("nvidia_cudnn_cu12-9.1", "nvidia_cuda_runtime_cu12-12.9"):
            (root / name / "licenses").mkdir(parents=True)
            (root / name / "licenses" / "License.txt").touch()
        with self.assertRaisesRegex(RuntimeError, "opencv-python-headless"):
            validate(self.app)
        (root / "opencv_python_headless-5.1" ).mkdir()
        (root / "opencv_python_headless-5.1" / "LICENSE-3RD-PARTY.txt").touch()
        validate(self.app)

    def test_collects_license_files_from_installed_distributions(self):
        collected = self.module["collect_license_files"]()
        self.assertTrue(collected)
        for source, destination in collected:
            self.assertTrue(Path(source).is_file())
            self.assertTrue(destination.startswith("licenses/"))
        self.assertFalse([d for _, d in collected if d.lower().startswith("licenses/pyinstaller-")])


if __name__ == "__main__":
    unittest.main()
