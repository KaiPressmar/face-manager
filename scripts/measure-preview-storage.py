#!/usr/bin/env python3
"""Measure preview cache storage and speed with synthetic photos.

Builds gallery previews and face crops through the production writers in a
temporary data directory. Measurement only; nothing here gates a build.
"""

from __future__ import annotations

import argparse
from collections import Counter
import ctypes
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from time import perf_counter

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]


def cluster_size(directory: Path) -> int:
    if os.name == "nt":
        sectors, bytes_per_sector = ctypes.c_ulong(), ctypes.c_ulong()
        free, total = ctypes.c_ulong(), ctypes.c_ulong()
        ok = ctypes.windll.kernel32.GetDiskFreeSpaceW(
            ctypes.c_wchar_p(str(directory.drive + "\\")),
            ctypes.byref(sectors),
            ctypes.byref(bytes_per_sector),
            ctypes.byref(free),
            ctypes.byref(total),
        )
        if ok:
            return sectors.value * bytes_per_sector.value
        return 4096
    return os.statvfs(directory).f_frsize or 4096


def size_on_disk(path: Path, cluster: int, size: int) -> int:
    if os.name == "nt":
        high = ctypes.c_ulong()
        kernel = ctypes.windll.kernel32
        kernel.GetCompressedFileSizeW.restype = ctypes.c_ulong
        low = kernel.GetCompressedFileSizeW(ctypes.c_wchar_p(str(path)), ctypes.byref(high))
        allocated = (high.value << 32) | low
        if low != 0xFFFFFFFF or ctypes.GetLastError() == 0:
            return -(-allocated // cluster) * cluster
    else:
        blocks = getattr(os.stat(path), "st_blocks", None)
        if blocks is not None:
            return blocks * 512
    return -(-size // cluster) * cluster


def defender_state() -> str:
    if os.name != "nt":
        return "unknown (not Windows)"
    shell = shutil.which("powershell") or shutil.which("pwsh")
    if not shell:
        return "unknown"
    try:
        result = subprocess.run(
            [shell, "-NoProfile", "-Command", "(Get-MpComputerStatus).RealTimeProtectionEnabled"],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    value = result.stdout.strip().lower()
    return {"true": "on", "false": "off"}.get(value, "unknown")


def synthetic_photo(random: np.random.Generator, width: int, height: int) -> Image.Image:
    # Smooth structure plus noise gives JPEG sizes in the range of real photos.
    base = random.integers(0, 256, (height // 40, width // 40, 3), dtype=np.uint8)
    image = Image.fromarray(base).resize((width, height), Image.Resampling.BICUBIC)
    noise = random.normal(0, 12, (height, width, 1))
    pixels = np.clip(np.asarray(image, dtype=np.float32) + noise, 0, 255).astype(np.uint8)
    return Image.fromarray(pixels)


def tree_stats(root: Path) -> dict:
    cluster = cluster_size(root)
    files = [path for path in root.rglob("*.jpg")]
    sizes = [path.stat().st_size for path in files]
    per_directory = Counter(path.parent for path in files)
    counts = list(per_directory.values()) or [0]
    return {
        "file_count": len(files),
        "total_bytes": sum(sizes),
        "size_on_disk_bytes": sum(size_on_disk(p, cluster, s) for p, s in zip(files, sizes)),
        "cluster_size_bytes": cluster,
        "directories": len(per_directory),
        "files_per_directory": {"max": max(counts), "mean": round(sum(counts) / len(counts), 1)},
        "mean_file_bytes": round(sum(sizes) / len(sizes)) if sizes else 0,
        "paths": files,
    }


def measure(count: int, faces_per_photo: int, seed: int, directory: Path) -> dict:
    os.environ["FACE_MANAGER_DATA_DIR"] = str(directory)
    sys.path.insert(0, str(ROOT))
    from backend.services.face_thumbnails import write_face_thumbnails
    from backend.services.image_thumbnails import write_image_thumbnail
    from backend.services.preview_cache_budget import read_preview_bytes

    random = np.random.default_rng(seed)
    pool = [synthetic_photo(random, 1600, 1200) for _ in range(8)]
    # Reusing a few rasters keeps generation cheap; hashes and ids still differ per photo.
    started = perf_counter()
    face_id = 0
    for photo_id in range(1, count + 1):
        image = pool[photo_id % len(pool)]
        content_hash = f"{seed:08x}{photo_id:056x}"
        write_image_thumbnail(photo_id, content_hash, image, 1)
        faces = []
        for _ in range(faces_per_photo):
            face_id += 1
            x, y = int(random.integers(0, 1200)), int(random.integers(0, 800))
            side = int(random.integers(90, 320))
            faces.append((face_id, (x, y, side, side)))
        write_face_thumbnails(content_hash, faces, image, 1)
    write_seconds = perf_counter() - started

    stats = tree_stats(directory / "thumbnails")
    paths = stats.pop("paths")
    for path in paths:
        if hasattr(os, "posix_fadvise"):
            fd = os.open(path, os.O_RDONLY)
            try:
                os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
            finally:
                os.close(fd)
    started = perf_counter()
    for path in paths:
        read_preview_bytes(path, 64 * 1024 * 1024)
    read_seconds = perf_counter() - started
    return {
        "platform": sys.platform,
        "photos": count,
        "faces_per_photo": faces_per_photo,
        **stats,
        "write_seconds": round(write_seconds, 2),
        "write_files_per_second": round(stats["file_count"] / write_seconds, 1),
        "write_mib_per_second": round(stats["total_bytes"] / 1048576 / write_seconds, 2),
        "cold_read_seconds": round(read_seconds, 2),
        "cold_read_files_per_second": round(len(paths) / read_seconds, 1),
        "cold_read_note": "page cache dropped per file where posix_fadvise exists; otherwise OS cache is not flushed",
        "defender_realtime_protection": defender_state(),
    }


def summary(result: dict) -> str:
    rows = [
        ("Photos / faces per photo", f"{result['photos']} / {result['faces_per_photo']}"),
        ("Files", result["file_count"]),
        ("Total bytes", f"{result['total_bytes']:,}"),
        ("Size on disk", f"{result['size_on_disk_bytes']:,} (cluster {result['cluster_size_bytes']})"),
        ("Mean file size", f"{result['mean_file_bytes']:,}"),
        ("Directories / max files per directory", f"{result['directories']} / {result['files_per_directory']['max']}"),
        ("Write throughput", f"{result['write_files_per_second']} files/s, {result['write_mib_per_second']} MiB/s"),
        ("Cold read", f"{result['cold_read_seconds']} s ({result['cold_read_files_per_second']} files/s)"),
        ("Defender real-time protection", result["defender_realtime_protection"]),
    ]
    lines = ["### Preview storage measurement", "", "| Metric | Value |", "| --- | --- |"]
    lines += [f"| {name} | {value} |" for name, value in rows]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--photos", type=int, default=2000)
    parser.add_argument("--faces-per-photo", type=int, default=3)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()
    # Windows cannot delete the app's open error log, so close it before cleanup.
    with tempfile.TemporaryDirectory(prefix="fm-preview-storage-", ignore_cleanup_errors=True) as temporary:
        result = measure(args.photos, args.faces_per_photo, args.seed, Path(temporary))
        logging.shutdown()
    print(json.dumps(result, indent=2))
    target = os.environ.get("GITHUB_STEP_SUMMARY")
    if target:
        with open(target, "a", encoding="utf-8") as stream:
            stream.write(summary(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
