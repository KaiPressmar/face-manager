import re
import tempfile
import unittest
from contextlib import closing
from datetime import date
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

    def test_candidate_scope_reaches_ranking_on_all_search_routes(self):
        visual = self.client(create_visual_search_router(self.service))
        semantic = self.client(create_semantic_search_router(self.service, self.root))
        filters = {
            "album_id": "a" * 32,
            "from_date": "2025-03-01",
            "to_date": "2025-03-31",
            "person_names": ["Jill", "Unbekannt"],
            "favorites_only": True,
        }
        buffer = BytesIO()
        Image.new("RGB", (4, 4)).save(buffer, "PNG")
        response = visual.post("/api/visual-search/query", json={"image_id": 1, **filters})
        self.assertEqual(response.status_code, 200, response.text)
        expected = self.service.similar.call_args.kwargs["eligible_ids"]
        self.assertEqual(expected.selection.from_date, date(2025, 3, 1))
        self.assertEqual(expected.selection.to_date, date(2025, 3, 31))
        self.assertEqual(expected.selection.album_id, filters["album_id"])
        self.assertTrue(expected.selection.favorites_only)
        self.assertEqual(expected.person_names, ("Jill", "Unbekannt"))

        response = visual.post("/api/visual-search/example", content=buffer.getvalue(), params=filters)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.service.search_image.call_args.kwargs["eligible_ids"], expected)
        with patch("backend.api.semantic_search.semantic_model_health", return_value="ready"):
            response = semantic.post("/api/semantic-search/query", json={"text": "Strand", **filters})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.service.search_text.call_args.kwargs["eligible_ids"], expected)

        self.service.similar.reset_mock()
        rejected = visual.post("/api/visual-search/query", json={"image_id": 1, "person_names": [" "]})
        self.assertEqual(rejected.status_code, 422)
        self.service.similar.assert_not_called()

    def test_result_labels_never_use_a_hidden_location(self):
        root = str(self.root / "managed")
        hidden = str(self.root / "managed" / "private")
        public = str(self.root / "managed" / "public")
        with closing(schema.get_conn()) as conn, conn:
            conn.execute("INSERT INTO import_source (id, folder_path) VALUES ('managed', ?)", (root,))
            conn.execute("INSERT INTO catalog_hidden_branch VALUES ('managed', 'private', 'private')")
            conn.executemany(
                "INSERT INTO image (id, path, directory, filename) VALUES (?, ?, ?, ?)",
                (
                    (1, f"{hidden}/secret-name.jpg", hidden, "secret-name.jpg"),
                    (2, f"{hidden}/now-hidden.jpg", hidden, "now-hidden.jpg"),
                    (3, f"{public}/legacy.jpg", public, "legacy.jpg"),
                ),
            )
            conn.executemany(
                "INSERT INTO image_location (image_id, path, directory, filename) VALUES (?, ?, ?, ?)",
                (
                    (1, f"{hidden}/secret-name.jpg", hidden, "secret-name.jpg"),
                    (1, f"{public}/visible-copy.jpg", public, "visible-copy.jpg"),
                    (2, f"{hidden}/now-hidden.jpg", hidden, "now-hidden.jpg"),
                ),
            )
        self.service.library_read.side_effect = lambda _generation: closing(schema.get_conn())
        self.service.similar.return_value = {
            **RESULT,
            "items": [{"id": image_id, "score": 1} for image_id in (1, 2, 3)],
        }
        response = self.client(create_visual_search_router(self.service)).post(
            "/api/visual-search/query", json={"image_id": 4}
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            [(item["id"], item["filename"]) for item in response.json()["items"]],
            [(1, "visible-copy.jpg"), (3, "legacy.jpg")],
        )


if __name__ == "__main__":
    unittest.main()
