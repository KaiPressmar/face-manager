import asyncio
from contextlib import ExitStack, contextmanager
import hashlib
from io import BytesIO
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from fastapi import HTTPException

from backend.api import semantic_search
from backend.models import semantic_model


_ASSETS = {
    "models/image.onnx": b"image",
    "models/text.onnx": b"text",
    "tokenizer/tokenizer.json": b"tokenizer",
}
_ALBUM_ID = "a" * 32


class RawUpload:
    def __init__(self, chunks, *, mime="application/zip", size=None):
        self.chunks = chunks
        self.headers = {"content-type": mime}
        if size is not None:
            self.headers["content-length"] = str(size)

    async def stream(self):
        for chunk in self.chunks:
            yield chunk


class SearchService:
    def __init__(self):
        self.enabled = False
        self.last_query = None
        self.generation = 1
        self.replace_during_query = False
        self.conn = sqlite3.connect(":memory:", check_same_thread=False)
        self.conn.executescript(f"""
            CREATE TABLE image(id INTEGER PRIMARY KEY, path TEXT, captured_at TEXT);
            INSERT INTO image VALUES
              (1, '/photos/a.jpg', '2025-01-03T23:59:59'),
              (2, '/photos/b.jpg', '2025-01-04T00:00:00'),
              (3, '/photos/c.jpg', '2025-01-03T12:00:00');
            CREATE TABLE album_photo(album_id TEXT, image_id INTEGER);
            INSERT INTO album_photo VALUES ('{_ALBUM_ID}', 1), ('{_ALBUM_ID}', 2);
        """)

    def get_generation(self, expected=None):
        if expected is not None and expected != self.generation:
            raise HTTPException(409, "Bibliothekswechsel")
        return self.generation

    @contextmanager
    def library_read(self, generation):
        self.get_generation(generation)
        yield self.conn

    def status(self):
        return {"enabled": self.enabled}

    def set_enabled(self, enabled):
        self.enabled = enabled
        return self.status()

    def set_paused(self, paused):
        return {**self.status(), "paused": paused}

    def clear_index(self):
        return {**self.status(), "indexed": 0}

    def wake(self):
        pass

    def search_text(self, text, *, eligible_ids):
        if eligible_ids is not None:
            where, params = eligible_ids.sql()
            eligible_ids = {row[0] for row in self.conn.execute(f"SELECT id FROM image WHERE {where}", params)}
        self.last_query = text, eligible_ids
        if self.replace_during_query:
            self.generation += 1
        return {"items": [{"id": 1, "score": .5}], "status": self.status(), "coverage": {"indexed": 1, "total": 1}}


class SemanticModelTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        zipped = BytesIO()
        with ZipFile(zipped, "w") as archive:
            for name, contents in _ASSETS.items():
                archive.writestr(name, contents)
            archive.writestr("LICENSE", b"license")
            archive.writestr("quantization.json", b"{}")
        self.zipped = zipped.getvalue()
        self.limits = {
            "SEMANTIC_ARCHIVE_BYTES": len(self.zipped),
            "SEMANTIC_ARCHIVE_SHA256": hashlib.sha256(self.zipped).hexdigest(),
            "_ASSETS": {name: (len(data), hashlib.sha256(data).hexdigest()) for name, data in _ASSETS.items()},
        }
        self.patches = ExitStack()
        self.addCleanup(self.patches.close)
        self.patches.enter_context(patch.multiple(semantic_model, **self.limits))

    def test_exact_bundle_install_and_same_size_corruption_repair(self):
        with self.assertRaises(semantic_model.SemanticModelError):
            semantic_model.install_semantic_model(self.root, BytesIO(b"0" * len(self.zipped)))
        self.assertFalse(semantic_model.semantic_model_installed(self.root))
        semantic_model.install_semantic_model(self.root, BytesIO(self.zipped))
        self.assertTrue(semantic_model.semantic_model_installed(self.root))
        expected_encoder = semantic_model.load_semantic_encoder(self.root)
        self.assertEqual(expected_encoder.version, semantic_model.SEMANTIC_ENCODER_VERSION)
        self.assertIsNone(expected_encoder._image)
        self.assertIsNone(expected_encoder._text)
        corrupted = next(self.root.rglob("image.onnx"))
        corrupted.write_bytes(b"other")
        self.assertEqual(semantic_model.semantic_model_health(self.root), "damaged")
        with self.assertRaises(semantic_model.SemanticModelError):
            semantic_model._verified_asset(self.root, "models/image.onnx")
        semantic_model.install_semantic_model(self.root, BytesIO(self.zipped))
        self.assertEqual(semantic_model._verified_asset(self.root, "models/image.onnx"), _ASSETS["models/image.onnx"])
        self.assertNotEqual(corrupted.parent.parent, semantic_model._active_bundle(semantic_model._model_root(self.root)))

    def test_previous_bundle_is_retained_when_directory_sync_is_unavailable(self):
        semantic_model.install_semantic_model(self.root, BytesIO(self.zipped))
        original = next(self.root.rglob("image.onnx"))
        with patch.object(semantic_model, "_sync_directory", return_value=False):
            semantic_model.install_semantic_model(self.root, BytesIO(self.zipped))
        self.assertTrue(original.is_file())
        self.assertEqual(semantic_model.semantic_model_health(self.root), "ready")

    def test_pinned_download_checks_length_digest_and_preserves_a_valid_model(self):
        class FakeResponse(BytesIO):
            def __init__(self, content, length=None):
                super().__init__(content)
                self.headers = {"Content-Length": str(length)} if length is not None else {}

        with patch.object(semantic_model, "build_opener") as opener:
            open_response = opener.return_value.open
            open_response.side_effect = [
                FakeResponse(self.zipped, len(self.zipped)),
                FakeResponse(self.zipped[:-1]),
                FakeResponse(b"x" * len(self.zipped), len(self.zipped)),
                FakeResponse(self.zipped + b"x"),
            ]
            semantic_model.download_semantic_model(self.root)
            installed = next(self.root.rglob("image.onnx"))
            self.assertEqual(open_response.call_args.args[0].full_url, semantic_model._DOWNLOAD_URL)
            self.assertEqual(semantic_model.semantic_model_health(self.root), "ready")
            for error in (semantic_model.SemanticModelError, semantic_model.SemanticModelError,
                          semantic_model.SemanticModelDownloadError):
                with self.assertRaises(error):
                    semantic_model.download_semantic_model(self.root)
                self.assertEqual(list(self.root.rglob("image.onnx")), [installed])

    def test_redirect_to_another_model_host_is_rejected(self):
        with self.assertRaises(semantic_model.SemanticModelDownloadError):
            semantic_model._ModelRedirects().redirect_request(
                None, None, 302, "", {}, "https://example.com/model.zip",
            )

    def test_failed_publication_keeps_previous_model(self):
        semantic_model.install_semantic_model(self.root, BytesIO(self.zipped))
        original = next(self.root.rglob("image.onnx"))
        with patch.object(Path, "replace", side_effect=OSError("test")):
            with self.assertRaises(OSError):
                semantic_model.install_semantic_model(self.root, BytesIO(self.zipped))
        self.assertTrue(semantic_model.semantic_model_installed(self.root))
        self.assertEqual(list(self.root.rglob("image.onnx")), [original])

    def test_api_size_validation_album_date_scope_and_generation_fence(self):
        service = SearchService()
        self.addCleanup(service.conn.close)
        self.patches.enter_context(patch.object(semantic_search, "SEMANTIC_ARCHIVE_BYTES", len(self.zipped)))
        self.patches.enter_context(patch.object(semantic_search.library, "get_generation", service.get_generation))
        async def run_disk_operation(operation, *args):
            return operation(*args)

        self.patches.enter_context(patch.object(semantic_search, "run_in_threadpool", run_disk_operation))
        router = semantic_search.create_semantic_search_router(service, self.root)
        routes = {(method, route.path.removeprefix("/api/semantic-search")): route.endpoint
                  for route in router.routes for method in route.methods}
        status = routes["GET", "/status"]
        change = routes["PATCH", "/status"]
        query = routes["POST", "/query"]
        upload = routes["POST", "/model"]

        self.assertFalse(status()["model_installed"])
        with self.assertRaises(HTTPException) as error:
            change(semantic_search.VisualSearchOptions(enabled=True))
        self.assertEqual(error.exception.status_code, 409)
        for request, expected in (
            (RawUpload([self.zipped], mime="text/plain"), 415),
            (RawUpload([self.zipped[:-1]], size=len(self.zipped) - 1), 422),
            (RawUpload([self.zipped, b"extra"]), 413),
        ):
            with self.assertRaises(HTTPException) as error:
                asyncio.run(upload(request))
            self.assertEqual(error.exception.status_code, expected)
        response = asyncio.run(upload(RawUpload([self.zipped[:23], self.zipped[23:]])))
        self.assertEqual(response, {
            "enabled": False, "model_installed": True, "model_health": "ready", "model_bytes": len(self.zipped),
        })
        next(self.root.rglob("image.onnx")).write_bytes(b"other")
        self.assertEqual(status()["model_health"], "damaged")
        with patch.object(semantic_search, "download_semantic_model", side_effect=lambda root:
                          semantic_model.install_semantic_model(root, BytesIO(self.zipped))):
            self.assertEqual(asyncio.run(routes["POST", "/model/download"]())["model_health"], "ready")
        self.assertTrue(change(semantic_search.VisualSearchOptions(enabled=True))["enabled"])
        for invalid in (
            semantic_search.SemanticQuery(text="  "),
            semantic_search.SemanticQuery(text="x", album_id="bad"),
        ):
            with self.assertRaises(HTTPException) as error:
                query(invalid)
            self.assertEqual(error.exception.status_code, 422)
        scoped = semantic_search.SemanticQuery(text="  roter Kreis  ", album_id=_ALBUM_ID,
                                               from_date="2025-01-03", to_date="2025-01-03")
        result = query(scoped)
        self.assertEqual(service.last_query, ("roter Kreis", {1}))
        self.assertEqual(result["coverage"], {"indexed": 1, "total": 1})
        self.assertEqual(result["items"], [{"id": 1, "score": .5, "filename": "a.jpg"}])
        service.replace_during_query = True
        with self.assertRaises(HTTPException) as error:
            query(scoped)
        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(routes["DELETE", "/index"]()["indexed"], 0)
