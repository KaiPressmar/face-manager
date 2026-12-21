import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.visual_model_setup import create_visual_model_setup_router
from backend.models.visual_model import VisualModelUnavailable, load_visual_encoder, visual_model_installed


class VisualModelSetupTests(unittest.TestCase):
    def test_inference_without_weights_never_downloads(self):
        with tempfile.TemporaryDirectory() as temporary, patch("backend.models.visual_model._install_weights") as install:
            data = Path(temporary)
            self.assertFalse(visual_model_installed(data))
            with self.assertRaises(VisualModelUnavailable):
                load_visual_encoder(data)
            install.assert_not_called()
            self.assertEqual(list(data.iterdir()), [])

    def test_only_explicit_setup_starts_installation(self):
        app = FastAPI()
        wake = Mock()
        data = Path("visual-model-test")
        app.include_router(create_visual_model_setup_router(data, wake))
        client = TestClient(app)
        route = "/api/setup/visual-model"
        with patch("backend.api.visual_model_setup.visual_model_installed", return_value=False), patch(
            "backend.api.visual_model_setup.download_visual_model"
        ) as install:
            self.assertEqual(client.get(route).json(), {"installed": False})
            self.assertEqual(client.post(f"{route}/download").status_code, 400)
            install.assert_not_called()
            response = client.post(f"{route}/download", headers={"X-Model-Setup": "1"})
            self.assertEqual(response.json(), {"installed": True})
            install.assert_called_once_with(data)
            wake.assert_called_once_with()
