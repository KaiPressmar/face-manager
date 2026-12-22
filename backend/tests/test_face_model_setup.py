"""Model setup uses only explicitly supplied and verified local weights."""

import hashlib
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from zipfile import ZipFile

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api import face_model_setup as api
from backend.models import face_model
from backend.models.embedding_space import CANONICAL_EMBEDDING_SPACE, embedding_space_for
from backend.services import face_model_setup as setup

_WEIGHTS = {"detection": b"standard detector", "recognition": b"standard recognizer"}


class FaceModelSetupTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "data"
        self.pack = Path(temporary.name) / "insightface-cache"
        for module, attribute, value in (
            (setup, "PINNED_WEIGHT_SHA256", {k: hashlib.sha256(v).hexdigest() for k, v in _WEIGHTS.items()}),
            (setup, "_WEIGHT_BYTES", {k: len(v) for k, v in _WEIGHTS.items()}),
            (setup, "get_data_root", lambda: self.root),
            (setup, "_legacy_pack", lambda: self.pack),
            (api, "get_data_root", lambda: self.root),
        ):
            override = patch.object(module, attribute, value)
            override.start()
            self.addCleanup(override.stop)
        app = FastAPI()
        app.include_router(api.create_face_model_setup_router())
        self.client = TestClient(app)
        self.headers = {"Content-Type": "application/zip", "X-Face-Model-Authorized": "true"}

    def archive(self, contents=None, *, duplicate=False, nested=False):
        result = BytesIO()
        with ZipFile(result, "w") as archive:
            for task, body in (contents if contents is not None else _WEIGHTS).items():
                name = setup.BUFFALO_WEIGHTS[task]
                archive.writestr(f"buffalo_l/{name}" if nested else name, body)
            archive.writestr("../outside", b"never extracted")
            if duplicate:
                archive.writestr("buffalo_l/det_10g.onnx", _WEIGHTS["detection"])
        return result

    def test_setup_imports_only_the_verified_pair_and_is_repeatable(self):
        self.assertEqual(self.client.get("/api/setup/face-model").json(), {"installed": False})
        body = self.archive(nested=True).getvalue()
        response = self.client.post("/api/setup/face-model/import", content=body, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"installed": True})
        paths = setup.resolve_face_model_weights()
        self.assertEqual({key: value.read_bytes() for key, value in paths.items()}, _WEIGHTS)
        self.assertEqual(
            sorted(path.name for path in paths["detection"].parent.iterdir()), sorted(setup.BUFFALO_WEIGHTS.values())
        )
        self.assertFalse((paths["detection"].parent.parent / "outside").exists())
        status = self.client.get("/api/setup/face-model")
        self.assertEqual(status.headers["Cache-Control"], "no-store")
        self.assertTrue(status.json()["installed"])
        operation = status.json()["operation"]
        self.assertEqual((operation["state"], operation["method"]), ("completed", "file"))
        self.assertTrue(operation["finished_at"])
        self.assertEqual(
            self.client.post("/api/setup/face-model/import", content=body, headers=self.headers).status_code, 200
        )
        self.assertNotEqual(self.client.get("/api/setup/face-model").json()["operation"]["id"], operation["id"])
        self.assertEqual(setup.resolve_face_model_weights(), paths)
        self.assertEqual(len(list(setup._model_root().glob("bundle-*"))), 1)

    def test_active_import_reports_its_phase_and_rejects_a_second_request(self):
        url = "/api/setup/face-model"
        body = self.archive().getvalue()
        request_id = "1" * 32
        observed = []

        def capture_phase(phase):
            state = self.client.get(url).json()
            self.assertFalse(state["installed"])
            self.assertEqual(state["operation"]["state"], "running")
            self.assertEqual(state["operation"]["phase"], phase)
            self.assertEqual(state["operation"]["request_id"], request_id)
            observed.append(state["operation"]["id"])

        def install(archive, on_publish):
            capture_phase("verifying")
            duplicate = self.client.post(f"{url}/import", content=body, headers=self.headers)
            self.assertEqual(duplicate.status_code, 409)

            def publish():
                on_publish()
                capture_phase("installing")

            setup.install_face_model(archive, publish)

        with patch.object(api, "install_face_model", side_effect=install):
            response = self.client.post(
                f"{url}/import",
                content=body,
                headers={
                    **self.headers,
                    "X-Model-Setup-Request-Id": request_id,
                },
            )
            self.assertEqual(response.status_code, 200)
        operation = self.client.get(url).json()["operation"]
        self.assertEqual(observed, [operation["id"], operation["id"]])
        self.assertEqual(operation["state"], "completed")
        self.assertEqual(operation["request_id"], request_id)

    def test_requires_acknowledgement_and_limits_upload_during_streaming(self):
        url = "/api/setup/face-model/import"
        response = self.client.post(url, content=self.archive().getvalue(), headers={"Content-Type": "application/zip"})
        self.assertEqual(response.status_code, 422)
        self.assertFalse(self.root.exists())
        with patch.object(api, "FACE_MODEL_ARCHIVE_MAX_BYTES", 32):
            response = self.client.post(
                url,
                content=iter([b"0" * 22, b"0" * 22]),
                headers={
                    **self.headers,
                    "X-Model-Setup-Request-Id": "not-a-correlation-id",
                },
            )
        self.assertEqual(response.status_code, 413)
        self.assertEqual(setup.face_model_status(), {"installed": False})
        failed = self.client.get("/api/setup/face-model").json()["operation"]
        self.assertEqual(failed["state"], "failed")
        self.assertEqual(failed["error"], response.json()["detail"])
        self.assertNotIn("request_id", failed)

    def test_invalid_archive_cannot_change_active_model(self):
        setup.install_face_model(self.archive())
        before = setup.resolve_face_model_weights()
        for pack in (
            self.archive({**_WEIGHTS, "detection": b"x" * len(_WEIGHTS["detection"])}),
            self.archive({"detection": _WEIGHTS["detection"]}),
            self.archive(duplicate=True),
            BytesIO(b"not a zip"),
        ):
            with self.subTest(pack=pack):
                response = self.client.post(
                    "/api/setup/face-model/import", content=pack.getvalue(), headers=self.headers
                )
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(setup.resolve_face_model_weights(), before)
        self.assertEqual(len(list(setup._model_root().glob("bundle-*"))), 1)

    def test_local_legacy_weights_are_reused_but_never_repaired_implicitly(self):
        self.pack.mkdir()
        for task, name in setup.BUFFALO_WEIGHTS.items():
            (self.pack / name).write_bytes(_WEIGHTS[task])
        (self.pack / "genderage.onnx").write_bytes(b"not a model")
        with patch.object(setup, "_hash_weight_file", wraps=setup._hash_weight_file) as hashed:
            paths = setup.resolve_face_model_weights()
            self.assertEqual(paths["detection"].parent, self.pack)
            self.assertEqual(setup.face_model_status(), {"installed": True})
            self.assertEqual(hashed.call_count, 2)
            altered = b"x" * len(_WEIGHTS["detection"])
            paths["detection"].write_bytes(altered)
            (self.pack / "aaa-custom-detector.onnx").write_bytes(b"does not make the canonical pair custom")
            with (
                patch.object(face_model, "_active_model", None),
                patch.object(face_model, "_last_provider_error", None),
                patch.object(face_model, "get_model") as load,
                self.assertRaises(setup.ModelWeightsInvalid),
            ):
                face_model.FaceModel()
            load.assert_not_called()
            self.assertEqual(hashed.call_count, 3)
        self.assertEqual(paths["detection"].read_bytes(), altered)
        self.assertEqual(setup.face_model_status(), {"installed": False})
        setup.install_face_model(self.archive())
        self.assertEqual(setup.face_model_status(), {"installed": True})
        self.assertEqual(paths["detection"].read_bytes(), altered)

    def test_existing_custom_pack_uses_local_discovery_and_its_own_embedding_space(self):
        self.pack.mkdir()
        detector = self.pack / "aaa-detector.onnx"
        recognizer = self.pack / "bbb-recognizer.onnx"
        detector.write_bytes(b"custom detector")
        recognizer.write_bytes(b"custom recognizer")
        self.assertEqual(setup.resolve_face_model_weights(), (detector, recognizer))
        self.assertEqual(setup.face_model_status(), {"installed": True})

        with (
            patch.dict("os.environ", {"FACE_MANAGER_CPU_ONLY": "1"}),
            patch.object(face_model, "_active_model", None),
            patch.object(face_model, "_last_provider_error", None),
            patch.object(face_model.FaceAnalysis, "__init__", side_effect=AssertionError("network constructor")),
            patch.object(
                face_model,
                "get_model",
                side_effect=[
                    Mock(taskname="detection", model_file=str(detector)),
                    Mock(taskname="recognition", model_file=str(recognizer)),
                ],
            ) as load,
        ):
            model = face_model.FaceModel()
            expected_space = embedding_space_for(
                hashlib.sha256(detector.read_bytes()).hexdigest(),
                hashlib.sha256(recognizer.read_bytes()).hexdigest(),
            )
            self.assertEqual(model.embedding_space, expected_space)
            self.assertNotEqual(model.embedding_space, CANONICAL_EMBEDDING_SPACE)
            self.assertEqual([call.args[0] for call in load.call_args_list], [str(detector), str(recognizer)])

    def test_interrupted_publication_keeps_model_missing_and_cleans_stage(self):
        with patch.object(setup, "_write_marker", side_effect=OSError("interrupted")), self.assertRaises(OSError):
            setup.install_face_model(self.archive())
        self.assertEqual(list(setup._model_root().iterdir()), [])
        self.assertEqual(setup.face_model_status(), {"installed": False})
        setup.install_face_model(self.archive())
        self.assertEqual(setup.face_model_status(), {"installed": True})
