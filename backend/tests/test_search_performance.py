"""Latency of the photo filename and folder search on a large library.

The test seeds 200,000 synthetic photo locations and measures the same
``list_images_page`` call the API uses. It reports p50 and p95 and only
asserts a generous bound, because CI machines vary widely.
"""

import os
import random
import statistics
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from backend.db import schema
from backend.services import image_listing
from backend.services import storage
from backend.services.search_keys import location_search_keys

LOCATION_COUNT = 200_000
ITERATIONS = 3
# Generous: the target is 150 ms, CI machines can be several times slower.
P95_BOUND_MS = 1500

_FAMILY_NAMES = (
    "Müller",
    "Mu\u0308ller",
    "Straße",
    "STRASSE",
    "Schröder",
    "Scho\u0308n",
    "Nguyen",
    "Smith",
    "Łukasz",
    "Çelik",
    "Åberg",
    "Brown",
)
_EVENTS = ("Urlaub", "Geburtstag", "Weihnachten", "Hochzeit", "Ausflug", "Familie")


def _rows(count):
    """Yield (image path, directory, filename) of realistic synthetic photos."""
    rng = random.Random(20260101)
    for number in range(count):
        year = rng.randrange(2005, 2025)
        event = rng.choice(_EVENTS)
        family = rng.choice(_FAMILY_NAMES)
        if rng.random() < 0.2:
            directory = f"C:\\Users\\Anna\\Pictures\\{year}\\{event} {family}"
            path = f"{directory}\\IMG_{number:06d}.jpg"
        else:
            directory = f"/media/photos/{year}/{event} {family}/Tag {rng.randrange(7)}"
            suffix = f" {family}" if rng.random() < 0.3 else ""
            path = f"{directory}/IMG_{number:06d}{suffix}.jpg"
        yield path, directory, path.replace("\\", "/").rsplit("/", 1)[1]


def seed_library(conn, count=LOCATION_COUNT, *, with_keys=True):
    """Insert ``count`` images with faces and locations, as an import would."""
    rows = list(_rows(count))
    conn.executemany(
        "INSERT INTO image(path, directory, filename) VALUES (?, ?, ?)",
        rows,
    )
    conn.execute("INSERT INTO face(image_id) SELECT id FROM image")
    if with_keys:
        conn.executemany(
            """INSERT INTO image_location(image_id, path, directory, filename, created_at,
                                          search_filename_key, search_path_key)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            [
                (
                    number + 1,
                    path,
                    directory,
                    filename,
                    f"2020-01-01T00:00:{number % 60:02d}",
                    *location_search_keys(path, filename),
                )
                for number, (path, directory, filename) in enumerate(rows)
            ],
        )
    else:
        conn.executemany(
            "INSERT INTO image_location(image_id, path, directory, filename, created_at) VALUES (?, ?, ?, ?, ?)",
            [
                (number + 1, path, directory, filename, f"2020-01-01T00:00:{number % 60:02d}")
                for number, (path, directory, filename) in enumerate(rows)
            ],
        )
    conn.commit()
    return rows


SCENARIOS = {
    "substring": {"search": "müller"},
    "substring_casefold": {"search": "STRASSE"},
    "rare_filename": {"search": "IMG_123456"},
    "folder_path": {"search": "2015/Urlaub"},
    "windows_folder_path": {"search": "Pictures\\2010\\Urlaub"},
    "combined": {"search": "müller", "folders": ["/media/photos/2012"]},
}


def percentile(samples, fraction):
    ordered = sorted(samples)
    return ordered[min(len(ordered) - 1, int(round(fraction * (len(ordered) - 1))))]


def measure(scenario, iterations=ITERATIONS):
    """Return the per-call latencies in milliseconds and the result total."""
    samples, total = [], None
    for _ in range(iterations):
        storage.app_cache.clear()
        started = time.perf_counter()
        _, total = image_listing.list_images_page(limit=40, **scenario)
        samples.append((time.perf_counter() - started) * 1000)
    return samples, total


class SearchPerformanceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._directory.cleanup)
        database = patch.object(schema, "DB_PATH", str(Path(cls._directory.name) / "database.sqlite"))
        database.start()
        cls.addClassCleanup(database.stop)
        schema.init_db(scan_sources=False)
        with closing(schema.get_conn()) as conn:
            seed_library(conn)

    def setUp(self):
        storage.app_cache.clear()
        self.addCleanup(storage.app_cache.clear)

    def test_search_latency_at_200k_locations(self):
        report = []
        for name, scenario in SCENARIOS.items():
            samples, total = measure(scenario)
            p50, p95 = statistics.median(samples), percentile(samples, 0.95)
            report.append(f"{name:22} total={total:6} p50={p50:7.1f} ms p95={p95:7.1f} ms")
            with self.subTest(scenario=name):
                self.assertGreater(total, 0)
                self.assertLess(p95, P95_BOUND_MS)
        print("\nsearch latency, %d locations (os=%s)\n  %s" % (LOCATION_COUNT, os.name, "\n  ".join(report)))


if __name__ == "__main__":
    unittest.main()
