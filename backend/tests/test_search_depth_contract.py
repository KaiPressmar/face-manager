import re
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from backend.api.semantic_search import create_semantic_search_router
from backend.api.visual_search import create_visual_search_router
from backend.db import schema
from backend.services.visual_search import RESULT_DEPTH

NAVIGATION = Path(__file__).resolve().parents[2] / "frontend" / "src" / "utils" / "navigation.ts"
RESULT = {"items": [], "status": {"state": "ready"}, "truncated": False, "candidates": 0}


class SearchDepthContractTest(unittest.TestCase):
    def test_depth_fits_the_frontend_history_limit(self):
        match = re.search(r"MAX_HISTORY_PHOTO_IDS = (\d+)", NAVIGATION.read_text(encoding="utf-8"))
        self.assertIsNotNone(match)
        self.assertLessEqual(RESULT_DEPTH, int(match.group(1)))


class SearchRouteDepthTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        database = patch.object(schema, "DB_PATH", str(self.root / "library.sqlite"))
        database.start()
        self.addCleanup(database.stop)
        schema.init_db(scan_sources=False)
        self.service = Mock(enabled=True)
        for name in ("similar", "search_image", "search_text"):
            getattr(self.service, name).return_value = dict(RESULT)

    def client(self, router):
        app = FastAPI()
        app.include_router(router)
        return TestClient(app)

    def test_visual_routes_request_the_full_depth(self):
        client = self.client(create_visual_search_router(self.service))
        response = client.post("/api/visual-search/query", json={"image_id": 1})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.service.similar.call_args.kwargs["limit"], RESULT_DEPTH)
        self.assertEqual((response.json()["truncated"], response.json()["candidates"]), (False, 0))

        buffer = BytesIO()
        Image.new("RGB", (4, 4)).save(buffer, "PNG")
        response = client.post("/api/visual-search/example", content=buffer.getvalue())
        if response.status_code == 200:
            self.assertEqual(self.service.search_image.call_args.kwargs["limit"], RESULT_DEPTH)
            self.assertIn("truncated", response.json())
        else:
            self.fail(response.text)

    def test_semantic_route_requests_the_full_depth(self):
        router = create_semantic_search_router(self.service, self.root)
        with patch("backend.api.semantic_search.semantic_model_health", return_value="ready"):
            response = self.client(router).post("/api/semantic-search/query", json={"text": "Strand"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.service.search_text.call_args.kwargs["limit"], RESULT_DEPTH)
        self.assertEqual((response.json()["truncated"], response.json()["candidates"]), (False, 0))


if __name__ == "__main__":
    unittest.main()
