"""Tests for the part of the API that tells browsers how to make videos smooth."""

import json
import os
import tempfile
from unittest.mock import patch

from frigate.models import Event, Recordings, ReviewSegment
from frigate.smooth_video import model
from frigate.test.http_api.base_http_test import AuthTestClient, BaseTestHttp

MANIFEST = {
    "id": "abc",
    "file": "motion.onnx",
    "half_file": "motion_half.onnx",
    "sizes": [{"width": 256, "height": 160, "check": [0.5, 1]}],
}
VIEWER = {"remote-user": "guest", "remote-role": "viewer"}


class TestMotionModel(BaseTestHttp):
    def setUp(self) -> None:
        super().setUp([Event, Recordings, ReviewSegment])
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = os.path.join(directory.name, "motion.json")
        patcher = patch.object(model, "BROWSER_MODELS_DIR", directory.name)
        patcher.start()
        self.addCleanup(patcher.stop)
        model.get_motion_model.cache_clear()
        self.addCleanup(model.get_motion_model.cache_clear)

    def get(self):
        with AuthTestClient(self.create_app()) as client:
            return client.get("/smooth_video/model", headers=VIEWER)

    def test_describes_the_model(self) -> None:
        with open(self.path, "w") as f:
            json.dump(MANIFEST, f)

        response = self.get()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            MANIFEST
            | {"file": "motion.onnx?v=abc", "half_file": "motion_half.onnx?v=abc"},
        )

    def test_nothing_without_a_model(self) -> None:
        self.assertEqual(self.get().status_code, 404)

    def test_nothing_when_turned_off(self) -> None:
        with open(self.path, "w") as f:
            json.dump(MANIFEST, f)

        self.minimal_config["smooth_video"] = {"enabled": False}
        self.assertEqual(self.get().status_code, 404)
