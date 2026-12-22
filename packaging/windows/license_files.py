"""Collect and verify third-party license texts in the Windows installer."""

import argparse
from importlib import metadata
from pathlib import Path
import re


LICENSES_DIRECTORY = "licenses"
LICENSE_NAME = re.compile(r"(licen[cs]e|copying|notice)", re.IGNORECASE)
# Build tooling is not part of the installed application.
BUILD_TOOLS = {
    "altgraph",
    "pefile",
    "pip",
    "pyinstaller",
    "pyinstaller-hooks-contrib",
    "pywin32-ctypes",
    "setuptools",
    "wheel",
}
# Packages whose license texts the notices file points to by path.
REQUIRED = ("nvidia-cudnn-cu12", "nvidia-cuda-runtime-cu12", "opencv-python-headless")


def _normalize(name: str) -> str:
    return name.lower().replace("_", "-")


def _license_entries(dist):
    for entry in dist.files or ():
        if entry.parts[0].endswith(".dist-info") and LICENSE_NAME.search(entry.name):
            yield entry


def collect_license_files() -> list[tuple[str, str]]:
    """Return (source, destination directory) pairs for every installed distribution."""
    files = []
    for dist in metadata.distributions():
        name = dist.metadata["Name"]
        if not name or _normalize(name) in BUILD_TOOLS:
            continue
        for entry in _license_entries(dist):
            source = Path(dist.locate_file(entry))
            if source.is_file():
                relative = Path(*entry.parts[1:]).parent
                destination = Path(LICENSES_DIRECTORY, f"{name}-{dist.version}", relative)
                files.append((str(source), destination.as_posix()))
    return files


def validate_license_bundle(app_dir: Path, contents_directory: str = "_internal") -> None:
    internal = app_dir / contents_directory
    frontend = internal / "frontend" / "dist" / "LICENSES.txt"
    if not frontend.is_file() or frontend.stat().st_size == 0:
        raise RuntimeError("Missing frontend license texts in the Windows bundle")
    root = internal / LICENSES_DIRECTORY
    for name in REQUIRED:
        folders = [folder for folder in root.glob("*") if _normalize(folder.name).rsplit("-", 1)[0] == name]
        if not any(
            path.is_file() and LICENSE_NAME.search(path.name) for folder in folders for path in folder.rglob("*")
        ):
            raise RuntimeError(f"Missing license text for {name} in the Windows bundle")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app_dir", type=Path)
    parser.add_argument("--contents-directory", default="_internal")
    args = parser.parse_args()
    validate_license_bundle(args.app_dir, args.contents_directory)
    print("Verified third-party license texts in the Windows bundle")
