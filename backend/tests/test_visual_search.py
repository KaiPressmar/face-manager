import hashlib
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

from backend.db import schema
from backend.services.visual_search import VisualSearchError, VisualSearchService


class ColourEncoder:
    """Synthetic colour vectors make ranking deterministic without model weights."""

    version = "test-colour-v1"

    def encode(self, image):
        result = np.zeros(1280, dtype=np.float32)
        result[:3] = np.asarray(image).mean(axis=(0, 1))
        return result


class VisualSearchTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data_root = self.root / "visual"
        database = patch.object(schema, "DB_PATH", str(self.root / "library.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        schema.init_db(scan_sources=False)
        self.generation = 1

    def service(self, loader=ColourEncoder, idle=lambda: True):
        service = VisualSearchService(
            self.data_root, is_idle=idle, generation=lambda: self.generation,
            model_loader=loader, encoder_version=ColourEncoder.version,
        )
        self.addCleanup(service.stop)
        return service

    def photo(self, name, colour):
        path = self.root / (name + ".png")
        with Image.new("RGB", (22, 16), colour) as image:
            image.save(path)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        with closing(schema.get_conn()) as conn, conn:
            image_id = conn.execute(
                "INSERT INTO image(path, directory, filename, content_hash, processed_at) VALUES (?, ?, ?, ?, 'now')",
                (str(path), str(self.root), path.name, digest),
            ).lastrowid
            conn.execute(
                "INSERT INTO image_location(image_id, path, directory, filename) VALUES (?, ?, ?, ?)",
                (image_id, str(path), str(self.root), path.name),
            )
        return image_id, path

    def wait(self, service, predicate):
        deadline = time.monotonic() + 5
        while not predicate(service.status()) and time.monotonic() < deadline:
            time.sleep(.025)
        self.assertTrue(predicate(service.status()), service.status())

    @staticmethod
    def ids(result):
        return [item["id"] for item in result["items"]]

    def test_disabled_does_not_create_index_or_prepare_model(self):
        loader = Mock(side_effect=AssertionError("Model should not be loaded"))
        service = self.service(loader)
        with patch("backend.services.visual_search.sqlite3.connect", side_effect=AssertionError("Unexpected database access")):
            service.wake()
            self.assertFalse(service.enabled)
            self.assertEqual(service.status()["state"], "disabled")
            with self.assertRaises(VisualSearchError) as error:
                service.similar(1)
            self.assertEqual(error.exception.status_code, 409)
        self.assertFalse(self.data_root.exists())
        loader.assert_not_called()

    def test_ranking_only_uses_verified_photos_and_survives_paused_restart(self):
        source, _ = self.photo("source", (255, 0, 0))
        near, _ = self.photo("near", (245, 10, 0))
        far, _ = self.photo("far", (0, 0, 255))
        changed, path = self.photo("changed", (10, 200, 8))
        with Image.new("RGB", (22, 16), (255, 30, 0)) as replacement:
            replacement.save(path)
        service = self.service()
        service.set_enabled(True)
        self.wait(service, lambda status: status["state"] == "partial" and status["indexed"] == 3)
        self.assertEqual(service.status()["unavailable"], 1)
        self.assertEqual(self.ids(service.similar(source)), [near, far])
        self.assertEqual(self.ids(service.similar(source, eligible_ids=[far, changed])), [far])
        with Image.new("RGB", (45, 37), (248, 8, 0)) as example:
            self.assertEqual(self.ids(service.search_image(example, limit=2)), [near, source])

        service.set_paused(True)
        service.stop()
        unavailable_loader = Mock(side_effect=AssertionError("Stored search does not need the encoder"))
        restarted = self.service(unavailable_loader)
        self.assertEqual(restarted.status()["state"], "paused")
        self.assertEqual(restarted.status()["indexed"], 3)
        self.assertEqual(self.ids(restarted.similar(source)), [near, far])
        unavailable_loader.assert_not_called()

        # Restore may reuse an ID with different content. Stored similarities
        # only match present IDs with the same fingerprint.
        self.generation += 1
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("UPDATE image SET content_hash = 'new-content' WHERE id = ?", (near,))
        self.assertEqual(restarted.status()["indexed"], 2)
        self.assertEqual(self.ids(restarted.similar(source)), [far])
        self.assertEqual(restarted.clear_index()["indexed"], 0)
        self.assertFalse((self.data_root / "visual-search.sqlite").exists())

    def test_scoped_ranking_preserves_ties_and_excludes_the_source(self):
        source, _ = self.photo("source", (255, 0, 0))
        first, _ = self.photo("first", (240, 0, 0))
        second, _ = self.photo("second", (120, 0, 0))
        excluded, _ = self.photo("excluded", (253, 4, 0))
        service = self.service()
        service.set_enabled(True)
        self.wait(service, lambda status: status["state"] == "ready")

        unscoped = service.similar(source)["items"]
        self.assertEqual([item["id"] for item in unscoped], [first, second, excluded])
        eligible = [second, first, second, source, 9999]
        self.assertEqual(service.similar(source, eligible_ids=eligible)["items"], unscoped[:2])
        self.assertEqual(service.similar(source, eligible_ids=eligible, limit=1)["items"], unscoped[:1])
        self.assertEqual(service.similar(source, eligible_ids=[])["items"], [])
        self.assertEqual(service.similar(source, eligible_ids=[source, 9999])["items"], [])
        with Image.new("RGB", (22, 16), (247, 0, 0)) as example:
            self.assertEqual(self.ids(service.search_image(example, eligible_ids=eligible)), [source, first, second])

    def test_worker_stops_at_cap_and_drops_inflight_work_on_disabling(self):
        source, _ = self.photo("one", (240, 20, 0))
        second, _ = self.photo("two", (55, 180, 0))
        third, _ = self.photo("three", (160, 10, 1))
        entered = threading.Event()
        release = threading.Event()

        class DeferredEncoder(ColourEncoder):
            def encode(self, image):
                entered.set()
                if not release.wait(5):
                    raise AssertionError("In-flight encode was not released")
                return super().encode(image)

        service = self.service(DeferredEncoder)
        self.addCleanup(release.set)
        with patch("backend.services.visual_search.MAX_INDEX_IMAGES", 2):
            service.set_enabled(True)
            self.assertTrue(entered.wait(5))
            self.assertTrue(service.drain_library_reads(.1))
            self.assertEqual(service.set_enabled(False)["state"], "disabled")
            release.set()
            service.stop()
            self.assertEqual(service.status()["indexed"], 0)
            service.set_enabled(True)
            self.wait(service, lambda status: status["state"] == "partial" and status["indexed"] == 2)
            self.assertEqual(service.status()["total"], 3)
            self.assertEqual(self.ids(service.similar(source)), [second])
            with self.assertRaises(VisualSearchError) as error:
                service.similar(third)
            self.assertEqual(error.exception.status_code, 409)
            self.assertIn("Indexgrenze", error.exception.detail)
            service.stop()

    def test_reads_use_a_readonly_connection_and_drain_for_library_restore(self):
        service = self.service(idle=lambda: False)
        service.set_enabled(True)
        old_generation = self.generation
        with service.library_read(old_generation) as conn:
            with self.assertRaisesRegex(sqlite3.OperationalError, "readonly"):
                conn.execute("DELETE FROM image")
            self.assertFalse(service.drain_library_reads(.01))
        self.assertTrue(service.drain_library_reads(.1))

        self.generation += 1
        with patch("backend.services.visual_search.sqlite3.connect", side_effect=AssertionError("Unexpected database access")):
            with self.assertRaises(VisualSearchError) as error, service.library_read(old_generation):
                self.fail("An expired library lease opened a connection")
            self.assertEqual(error.exception.status_code, 409)

    def test_interrupted_index_cycle_retries_when_foreground_clears(self):
        self.photo("one", (240, 20, 0))
        self.photo("two", (55, 180, 0))
        foreground_cleared = threading.Event()
        foreground_cleared.set()

        class InterruptedEncoder(ColourEncoder):
            def encode(self, image):
                foreground_cleared.clear()
                return super().encode(image)

        service = self.service(InterruptedEncoder, idle=foreground_cleared.is_set)
        with patch.object(service, "_start_scan", wraps=service._start_scan) as start_scan:
            service.set_enabled(True)
            self.wait(service, lambda status: status["state"] == "pending" and status["indexed"] == 1)
            foreground_cleared.set()
            self.wait(service, lambda status: status["indexed"] == 2)
            self.assertEqual(start_scan.call_count, 1)
