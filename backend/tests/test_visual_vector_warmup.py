import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.semantic_search import create_semantic_search_router
from backend.services import visual_search
from backend.services.visual_vector_cache import MatrixTooLarge
from backend.tests.test_text_search_cache import CountingTextEncoder, TextSearchCacheTest


class VectorWarmupTest(TextSearchCacheTest):
    def indexed(self, count=3):
        for index in range(count):
            self.photo(f"w{index}", (200 - index * 40, 10, 10))
        self.service.set_enabled(True)
        self.index_all()
        # Finish the worker's post-index warm-up before testing warm-up by hand.
        self.assertTrue(self.service.stop())
        self.service._vector_cache.clear()
        self.service._warm_key = None

    def resume(self):
        self.service._paused = False

    def test_warm_primes_the_matrix_once_and_search_reuses_it(self):
        self.indexed()
        self.resume()
        loads = self.service._vector_cache.loads
        self.service._warm_vectors()
        self.service._warm_vectors()
        self.assertEqual(self.service._vector_cache.loads, loads + 1)
        self.service.search_text("Rot")
        self.assertEqual(self.service._vector_cache.loads, loads + 1)

    def test_changed_index_or_library_is_loaded_again(self):
        self.indexed()
        self.resume()
        self.service._warm_vectors()
        loads = self.service._vector_cache.loads
        self.photo("late", (250, 10, 10))
        self.service._warm_vectors()
        self.assertEqual(self.service._vector_cache.loads, loads + 1)
        # A search never ranks on the matrix of the older state.
        self.assertEqual(self.service.search_text("Rot")["coverage"]["total"], 4)

    def test_skipped_when_paused_disabled_or_without_index(self):
        self.indexed()
        service = self.service
        with patch.object(service, "_cached_matrix") as load:
            service._warm_vectors()  # paused
            service._paused = False
            service._enabled = False
            service._warm_vectors()
            service._enabled = True
            service._warm_text = False  # a service without description search
            service._warm_vectors()
            service._warm_text = True
            service._indexed = 0
            service._warm_vectors()
            load.assert_not_called()
            service._indexed = 3
            service._warm_vectors()
            self.assertEqual(load.call_count, 1)
            service._index_path.unlink()
            service._warm_key = None
            service._warm_vectors()
            self.assertEqual(load.call_count, 1)

    def test_never_raises_and_too_large_is_not_retried(self):
        self.indexed()
        self.resume()
        with patch.object(self.service, "_cached_matrix", side_effect=RuntimeError("boom")):
            self.service._warm_vectors()
        with patch.object(visual_search, "build_matrix", side_effect=MatrixTooLarge) as build:
            self.service._warm_vectors()
            self.service._warm_vectors()
            self.service.search_text("Rot")
            self.assertEqual(build.call_count, 1)
        self.assertEqual(self.service.search_text("Rot")["coverage"]["total"], 3)

    def test_worker_primes_after_the_wave(self):
        for index in range(3):
            self.photo(f"x{index}", (200 - index * 40, 10, 10))
        self.service.set_enabled(True)
        self.idle.set()
        self.service.wake()
        self.assertTrue(self.wait_for(lambda: self.service.status()["state"] == "ready"))
        self.assertTrue(
            self.wait_for(
                lambda: (
                    self.service._warm_key is not None and self.service._warm_key == self.service._current_matrix_key()
                )
            )
        )
        loads = self.service._vector_cache.loads
        self.service.search_text("Rot")
        self.assertEqual(self.service._vector_cache.loads, loads)

    def wait_for(self, condition, seconds=10):
        done = threading.Event()
        for _ in range(int(seconds / 0.025)):
            if condition():
                return True
            done.wait(0.025)
        return False

    def test_warm_is_idempotent_and_reports_state(self):
        self.indexed()
        self.assertEqual(self.service.warm(), "skipped")  # paused
        self.resume()
        self.assertIn(self.service.warm(), {"warming", "warm"})
        self.assertTrue(self.wait_for(lambda: self.service.warm() == "warm"))
        self.assertEqual(CountingTextEncoder.prepare_calls, 1)


class WarmEndpointTest(unittest.TestCase):
    def test_endpoint_skips_without_model_and_starts_the_warm_up_otherwise(self):
        class Service:
            enabled = True
            calls = 0

            def warm(self):
                type(self).calls += 1
                return "warming"

        app = FastAPI()
        app.include_router(create_semantic_search_router(Service(), Path(tempfile.gettempdir())))
        client = TestClient(app)
        with patch("backend.api.semantic_search.semantic_model_health", return_value="missing"):
            self.assertEqual(client.post("/api/semantic-search/warm").json(), {"state": "skipped"})
        with patch("backend.api.semantic_search.semantic_model_health", return_value="ready"):
            self.assertEqual(client.post("/api/semantic-search/warm").json(), {"state": "warming"})
        self.assertEqual(Service.calls, 1)


# Reuse the fixture helpers only; the inherited tests run in their own module.
for _name in [n for n in dir(TextSearchCacheTest) if n.startswith("test_")]:
    setattr(VectorWarmupTest, _name, None)


if __name__ == "__main__":
    unittest.main()
