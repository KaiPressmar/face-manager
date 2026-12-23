import hashlib
import sqlite3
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
from backend.services.visual_search import PhotoSearchScope, VisualSearchService, _normalized_vector


class CountingTextEncoder:
    version = "test-text-cache-v1"
    text_calls = 0
    prepare_calls = 0
    prepare_error = None

    def prepare_text(self):
        type(self).prepare_calls += 1
        if type(self).prepare_error is not None:
            raise type(self).prepare_error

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
        CountingTextEncoder.prepare_calls = 0
        CountingTextEncoder.prepare_error = None
        self.idle = threading.Event()
        self.service = VisualSearchService(
            self.root / "visual",
            is_idle=self.idle.is_set,
            generation=lambda: 1,
            model_loader=CountingTextEncoder,
            encoder_version=CountingTextEncoder.version,
            index_name="semantic-test",
            fingerprints=False,
        )
        self.addCleanup(self.service.stop)

    def photo(self, name, colour, width=22):
        path = self.root / f"{name}.png"
        with Image.new("RGB", (width, 16), colour) as image:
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
            time.sleep(0.025)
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

    def rank_both(self, query, limit, scope, source_id=None):
        request = self.service._request_state()
        with self.service._read_index(request) as conn:
            conn.execute("BEGIN")
            with self.service._ranking_budget(conn) as deadline:
                options = dict(fingerprint=None, request=request, deadline=deadline)
                matrix = self.service._rank_in_memory(
                    conn, query, CountingTextEncoder.version, limit, scope, source_id, **options
                )
                sql = self.service._rank_batches(
                    conn, query, CountingTextEncoder.version, limit, scope, source_id, **options
                )
        return matrix, sql

    def scoped_library(self):
        # Equal colours tie on the score: the lowest photo id must come first on both paths.
        colours = [
            (200, 10, 10),
            (200, 10, 10),
            (20, 180, 10),
            (100, 100, 100),
            (10, 10, 200),
            (200, 10, 10),
            (90, 30, 30),
        ]
        ids = [self.photo(f"scope{index}", colour, 22 + index) for index, colour in enumerate(colours)]
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("INSERT INTO album(id, name, created_at, updated_at) VALUES ('a', 'One', 'now', 'now')")
            for position, image_id in enumerate(ids[::2]):
                conn.execute(
                    "INSERT INTO album_photo(album_id, image_id, position) VALUES ('a', ?, ?)", (image_id, position)
                )
            conn.executemany(
                "INSERT INTO image_favorite(image_id, favorited_at) VALUES (?, 'now')",
                [(ids[1],), (ids[5],), (ids[6],)],
            )
            person = conn.execute("INSERT INTO person(name) VALUES ('Kai')").lastrowid
            cluster = conn.execute("INSERT INTO cluster(person_id) VALUES (?)", (person,)).lastrowid
            for image_id in (ids[0], ids[3], ids[4]):
                conn.execute("INSERT INTO face(image_id, cluster_id) VALUES (?, ?)", (image_id, cluster))
        self.service.set_enabled(True)
        self.index_all()
        return ids, person

    def test_matrix_ranking_equals_the_sql_ranking_for_every_scope(self):
        ids, person = self.scoped_library()
        queries = [np.eye(1280, dtype=np.float32)[axis] for axis in (0, 1, 2)]
        queries.append(_normalized_vector(np.array([3, 1, 2] + [0] * 1277, dtype=np.float32)))
        scopes = {
            "all": None,
            "ids": [ids[5], ids[1], ids[3], 99999],
            "favorites": PhotoSearchScope(GeoPhotoSelection(favorites_only=True)),
            "album": PhotoSearchScope(GeoPhotoSelection(album_id="a")),
            "album favorites": PhotoSearchScope(GeoPhotoSelection(album_id="a", favorites_only=True)),
            "person": PhotoSearchScope(GeoPhotoSelection(), person_id=person),
            "person favorites": PhotoSearchScope(GeoPhotoSelection(favorites_only=True), person_id=person),
        }
        for name, scope in scopes.items():
            for limit in (1, 2, 3, 50):
                for number, query in enumerate(queries):
                    with self.subTest(scope=name, limit=limit, query=number):
                        matrix, sql = self.rank_both(query, limit, scope)
                        self.assertIsNotNone(matrix)
                        self.assertEqual(matrix, sql)
        self.assertEqual(self.service._vector_cache.loads, 1)
        matrix, sql = self.rank_both(queries[0], 3, None, source_id=ids[0])
        self.assertEqual(matrix, sql)
        self.assertNotIn(ids[0], [item["id"] for item in matrix.items])
        items = self.rank_both(queries[0], 50, None)[0].items
        tied = [item["id"] for item in items if item["score"] == items[0]["score"]]
        self.assertEqual(tied, sorted([ids[0], ids[1], ids[5]]))

    def test_second_distinct_query_reuses_the_matrix_and_index_writes_reload_it(self):
        ids, _ = self.scoped_library()
        with patch.object(self.service, "_rank_batches", wraps=self.service._rank_batches) as sql:
            first = self.service.search_text("Rot")
            second = self.service.search_text("Rot und mehr", limit=3)
            favorites = self.service.search_text(
                "Rot", eligible_ids=PhotoSearchScope(GeoPhotoSelection(favorites_only=True))
            )
            sql.assert_not_called()
        self.assertEqual(self.service._vector_cache.loads, 1)
        self.assertEqual(first["candidates"], len(ids))
        self.assertEqual(len(second["items"]), 3)
        self.assertEqual({item["id"] for item in favorites["items"]}, {ids[1], ids[5], ids[6]})

        # An index or library write changes the signature: the next search ranks the new state.
        self.service.set_paused(False)
        added = self.photo("added", (255, 0, 0))
        self.idle.set()
        self.service.wake()
        deadline = time.monotonic() + 10
        while self.service.status()["indexed"] != len(ids) + 1 and time.monotonic() < deadline:
            time.sleep(0.025)
        self.assertEqual(self.service.status()["indexed"], len(ids) + 1)
        again = self.service.search_text("Rot und mehr")
        self.assertGreater(self.service._vector_cache.loads, 1)  # reloaded, possibly also by the worker's re-prime
        self.assertEqual(again["candidates"], len(ids) + 1)
        self.assertIn(added, [item["id"] for item in again["items"]])
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("DELETE FROM image WHERE id = ?", (added,))
        after_delete = self.service.search_text("Rot und mehr")
        self.assertEqual(after_delete["candidates"], len(ids))
        self.assertNotIn(added, [item["id"] for item in after_delete["items"]])

    def test_matrix_too_large_for_the_budget_falls_back_to_the_sql_ranking(self):
        self.scoped_library()
        self.service._vector_cache.max_bytes = 1024
        self.service._vector_cache.clear()  # the worker may have primed it under the old budget
        loads = self.service._vector_cache.loads
        with patch.object(self.service, "_rank_batches", wraps=self.service._rank_batches) as sql:
            result = self.service.search_text("Rot", limit=3)
            self.service.search_text("Blau", limit=3)
        self.assertEqual(sql.call_count, 2)
        self.assertEqual(self.service._vector_cache.loads, loads + 1)  # The refusal is remembered.
        self.assertEqual(len(result["items"]), 3)

    def test_ranking_with_photo_fingerprints_keeps_using_sql(self):
        self.scoped_library()
        request = self.service._request_state()
        with self.service._read_index(request) as conn:
            conn.execute("BEGIN")
            with (
                patch.object(self.service, "_has_fingerprints", return_value=True),
                self.service._ranking_budget(conn) as deadline,
            ):
                from backend.services import visual_search

                skipped = self.service._rank_in_memory(
                    conn,
                    np.eye(1280, dtype=np.float32)[0],
                    CountingTextEncoder.version,
                    5,
                    None,
                    None,
                    fingerprint=bytes(visual_search._FINGERPRINT_DTYPE.itemsize),
                    request=request,
                    deadline=deadline,
                )
        self.assertIsNone(skipped)

    def test_unusable_vectors_are_skipped_like_the_sql_path_and_schedule_an_audit(self):
        ids, _ = self.scoped_library()
        with closing(sqlite3.connect(self.root / "visual" / "semantic-test.sqlite")) as conn, conn:
            conn.execute("UPDATE photo_vector SET vector = zeroblob(7) WHERE image_id = ?", (ids[2],))
            conn.execute("UPDATE photo_vector SET vector = zeroblob(2560) WHERE image_id = ?", (ids[3],))
        self.service._next_vector_audit = 1e12
        query = np.eye(1280, dtype=np.float32)[0]
        matrix, sql = self.rank_both(query, 50, None)
        self.assertEqual(matrix, sql)
        self.assertEqual(matrix.candidates, len(ids) - 2)
        self.assertEqual(self.service._next_vector_audit, 0.0)

    def test_text_encoder_is_prepared_once_in_the_background_and_failures_are_retried(self):
        self.service.set_enabled(True)
        CountingTextEncoder.prepare_error = RuntimeError("model memory")
        self.service._warm_text_model()
        self.assertEqual((CountingTextEncoder.prepare_calls, self.service._text_prepared), (1, False))
        CountingTextEncoder.prepare_error = None
        self.service._warm_text_model()
        self.service._warm_text_model()
        self.assertEqual((CountingTextEncoder.prepare_calls, self.service._text_prepared), (2, True))
        self.assertEqual(CountingTextEncoder.text_calls, 0)

    def test_worker_prepares_the_text_encoder_when_the_service_is_enabled_and_idle(self):
        self.photo("one", (200, 10, 10))
        self.service.set_enabled(True)
        self.index_all()
        self.assertTrue(self.service._text_prepared)
        self.assertEqual(CountingTextEncoder.prepare_calls, 1)

    def test_services_with_fingerprints_do_not_prepare_a_text_encoder(self):
        service = VisualSearchService(
            self.root / "visual-image",
            is_idle=lambda: True,
            generation=lambda: 1,
            model_loader=CountingTextEncoder,
            encoder_version=CountingTextEncoder.version,
            index_name="image-test",
        )
        self.addCleanup(service.stop)
        service.set_enabled(True)
        service._warm_text_model()
        self.assertEqual(CountingTextEncoder.prepare_calls, 0)


if __name__ == "__main__":
    unittest.main()
