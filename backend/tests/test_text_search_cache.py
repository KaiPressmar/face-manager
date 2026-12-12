import hashlib
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

from backend.db import schema
from backend.services.geo_query import GeoPhotoSelection
from backend.services.visual_search import PhotoSearchScope, VisualSearchService


class CountingTextEncoder:
    version = "test-text-cache-v1"
    text_calls = 0

    def encode(self, image):
        result = np.zeros(1280, dtype=np.float32)
        result[:3] = np.asarray(image).mean(axis=(0, 1))
        return result

    def encode_text(self, texts):
        type(self).text_calls += 1
        vector = np.zeros(1280, dtype=np.float32)
        vector[0] = 3
        return [vector]


class TextSearchCacheTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        database = patch.object(schema, "DB_PATH", str(self.root / "library.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        schema.init_db(scan_sources=False)
        CountingTextEncoder.text_calls = 0
        self.idle = threading.Event()
        self.service = VisualSearchService(
            self.root / "visual", is_idle=self.idle.is_set, generation=lambda: 1,
            model_loader=CountingTextEncoder, encoder_version=CountingTextEncoder.version,
            index_name="semantic-test", fingerprints=False,
        )
        self.addCleanup(self.service.stop)

    def photo(self, name, colour):
        path = self.root / f"{name}.png"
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
        return image_id

    def index_all(self):
        self.idle.set()
        self.service.wake()
        deadline = time.monotonic() + 10
        while self.service.status()["state"] != "ready" and time.monotonic() < deadline:
            time.sleep(.025)
        self.assertEqual(self.service.status()["state"], "ready")
        self.service.set_paused(True)

    def test_cache_hit_keeps_truncated_and_candidates(self):
        for index in range(3):
            self.photo(f"p{index}", (200 - index * 50, 10, 10))
        self.service.set_enabled(True)
        self.index_all()
        with patch.object(self.service, "_rank", wraps=self.service._rank) as rank:
            first = self.service.search_text("Rot", limit=2)
            again = self.service.search_text("Rot", limit=2)
            self.assertEqual(rank.call_count, 1)
        self.assertEqual((len(first["items"]), first["truncated"], first["candidates"]), (2, True, 3))
        self.assertEqual(again, first)
        whole = self.service.search_text("Rot", limit=3)
        self.assertEqual((whole["truncated"], whole["candidates"]), (False, 3))
        empty = self.service.search_text("Rot", eligible_ids=[])
        self.assertEqual((empty["items"], empty["truncated"], empty["candidates"]), ([], False, 0))

    def test_repeated_query_neither_encodes_nor_ranks_again_until_the_index_changes(self):
        first = self.photo("one", (200, 10, 10))
        self.photo("two", (20, 10, 10))
        self.service.set_enabled(True)
        self.index_all()

        with patch.object(self.service, "_rank", wraps=self.service._rank) as rank:
            result = self.service.search_text("Rot")
            self.assertEqual(result["items"][0]["id"], first)
            self.assertEqual(self.service.search_text("Rot"), result)
            self.assertEqual((CountingTextEncoder.text_calls, rank.call_count), (1, 1))

            # The returned page belongs to the caller and must not corrupt the cache.
            result["items"].clear()
            self.assertEqual(self.service.search_text("Rot")["items"][0]["id"], first)
            self.assertEqual(rank.call_count, 1)

            scope = PhotoSearchScope(GeoPhotoSelection(favorites_only=True))
            self.service.search_text("Rot", eligible_ids=scope)
            self.assertEqual((CountingTextEncoder.text_calls, rank.call_count), (1, 2))

            # A library change must be ranked again, but the query vector stays cached.
            self.photo("three", (250, 10, 10))
            changed = self.service.search_text("Rot")
            self.assertEqual((CountingTextEncoder.text_calls, rank.call_count), (1, 3))
            self.assertEqual(changed["coverage"]["total"], 3)


if __name__ == "__main__":
    unittest.main()
