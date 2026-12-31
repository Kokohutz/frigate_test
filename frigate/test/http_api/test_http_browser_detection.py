"""Tests for the parts of the API that browsers need to detect objects themselves."""

import json
import os
import tempfile
import unittest
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

from starlette.websockets import WebSocketDisconnect

from frigate.api import browser_detection as api
from frigate.browser_detection import models
from frigate.browser_detection.trial import ServerTrial, get_picture, make_input
from frigate.camera.resting import RestNotes
from frigate.config import FrigateConfig
from frigate.config.browser_detection import BrowserDetectionConfig
from frigate.detectors.detector_config import ModelConfig
from frigate.models import Event, Recordings, ReviewSegment
from frigate.test.http_api.base_http_test import AuthTestClient, BaseTestHttp

MANIFEST = {
    "gpu": {
        "id": "abc",
        "sizes": [
            {"file": "large.onnx", "half_file": "large-half.onnx"},
            {"file": "small.onnx", "half_file": "small-half.onnx"},
        ],
    },
    "cpu": {"id": "def", "file": "cpu.tflite"},
}


class BrowserModelsTest(BaseTestHttp):
    def setUp(self) -> None:
        super().setUp([Event, Recordings, ReviewSegment])
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        labelmap = os.path.join(self.directory, "labelmap.txt")

        with open(labelmap, "w") as f:
            f.write("0  person\n1  bicycle\n2  car\n12  stop sign\n")

        for name, value in (
            ("BROWSER_MODELS_DIR", self.directory),
            ("LABELMAP_PATH", labelmap),
        ):
            patcher = patch.object(models, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

        models.get_browser_models.cache_clear()
        self.addCleanup(models.get_browser_models.cache_clear)

    def add_models(self, manifest=MANIFEST) -> None:
        with open(os.path.join(self.directory, "manifest.json"), "w") as f:
            json.dump(manifest, f)


class TestModels(BrowserModelsTest):
    def get(self, **headers: str):
        with AuthTestClient(self.create_app()) as client:
            return client.get("/browser_detection/models", headers=headers)

    def test_describes_the_models(self) -> None:
        self.add_models()

        response = self.get(**{"remote-user": "guest", "remote-role": "viewer"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["cpu"],
            {
                "id": "def",
                "file": "cpu.tflite?v=def",
                "labels": {
                    "0": "person",
                    "1": "bicycle",
                    "2": "car",
                    "12": "stop sign",
                },
            },
        )
        gpu = response.json()["gpu"]
        self.assertEqual(
            gpu["sizes"],
            [
                {"file": "large.onnx?v=abc", "half_file": "large-half.onnx?v=abc"},
                {"file": "small.onnx?v=abc", "half_file": "small-half.onnx?v=abc"},
            ],
        )
        # it doesn't count the ids that nothing has
        self.assertEqual(
            gpu["labels"],
            {"0": "person", "1": "bicycle", "2": "car", "11": "stop sign"},
        )

    def test_installation_without_models(self) -> None:
        with self.assertLogs(models.logger, "WARNING"):
            self.assertEqual(self.get().status_code, 404)

    def test_turned_off(self) -> None:
        self.add_models()
        self.minimal_config["browser_detection"] = {"enabled": False}

        self.assertEqual(self.get().status_code, 404)


class TestModelsForCamera(BrowserModelsTest):
    def for_camera(
        self, device: str = "cpu", elastic: bool = True
    ) -> dict[str, set[str]] | None:
        config = FrigateConfig(**self.minimal_config, models=[{"devices": [device]}])

        with patch.object(ModelConfig, "elastic", elastic):
            return models.models_for_camera(config, "front_door")

    def test_only_gpus_can_replace_a_model_that_was_chosen(self) -> None:
        self.add_models()

        self.assertEqual(set(self.for_camera(elastic=True)), {"gpu", "cpu"})
        self.assertEqual(set(self.for_camera(elastic=False)), {"gpu"})
        self.assertIn("stop sign", self.for_camera()["gpu"])

    def test_modal_helps_without_models_for_browsers(self) -> None:
        self.minimal_config["browser_detection"] = {"on_server": False}
        # those of a GPU at Modal
        self.assertEqual(set(self.for_camera()), {"gpu"})
        self.assertIn("person", self.for_camera()["gpu"])

    def test_every_device_helps_if_the_server_does_not_detect(self) -> None:
        self.minimal_config["browser_detection"] = {"on_server": False}
        self.add_models()

        for device in ("cpu", "edgetpu:usb"):
            found = self.for_camera(device, elastic=False)
            self.assertEqual(set(found), {"gpu", "cpu"})

    def test_nothing_to_save_with_another_detector(self) -> None:
        self.add_models()

        self.assertEqual(self.for_camera("edgetpu:usb"), {})

    def test_without_models(self) -> None:
        with self.assertLogs(models.logger, "WARNING"):
            self.assertIsNone(self.for_camera())


class TestDevices(BrowserModelsTest):
    """The overview of who looks at the pictures."""

    def setUp(self) -> None:
        super().setUp()
        self.history: list[dict[str, Any]] = [
            {
                "service": {"last_updated": 1000},
                "server_load": {"cores": 4},
                "cameras": {
                    "front_door": {
                        "cost": {"video": 1.0, "look": 5.0, "follow": 0.5},
                        "left_out_pct": 40.0,
                        "awake_cost": 9.0,
                    }
                },
            }
        ]

    def get(self, role: str = "admin"):
        def camera(fps: float) -> Mock:
            return Mock(detection_fps=Mock(value=fps))

        app = self.create_app()
        app.stats_emitter = Mock(
            stats_tracking={
                "camera_metrics": {"yard": camera(1.25), "attic": camera(2.0)}
            },
            get_stats_history=lambda: self.history,
        )
        app.device_hub.describe = Mock(return_value=[{"id": 1}])

        with (
            # a camera that has just started, whatever else runs on this machine
            patch.object(RestNotes, "open", return_value=None),
            AuthTestClient(app) as client,
        ):
            return client.get(
                "/browser_detection/devices",
                headers={"remote-user": "ann", "remote-role": role},
            )

    def test_tells_who_looks(self) -> None:
        response = self.get()

        self.assertEqual(response.status_code, 200)
        answer = response.json()
        self.assertEqual(answer["server_rate"], 3.25)
        self.assertEqual(answer["devices"], [{"id": 1}])

    def test_tells_how_each_camera_is_watched(self) -> None:
        answer = self.get().json()

        self.assertEqual(answer["cores"], 4)
        self.assertEqual(
            answer["cameras"],
            {
                "front_door": {
                    "state": "awake",
                    "device": None,
                    "interval": None,
                    "reason": None,
                    "cost": 6.5,
                    "awake_cost": 9.0,
                    "saves": 2.5,
                }
            },
        )

    def test_before_there_are_any_statistics(self) -> None:
        self.history = [{"service": {"last_updated": 1000}, "cameras": {}}]

        answer = self.get().json()

        self.assertIsNone(answer["cores"])
        self.assertIsNone(answer["cameras"]["front_door"]["cost"])

    def test_is_not_for_viewers(self) -> None:
        self.assertEqual(self.get("viewer").status_code, 403)


class TestWho(BrowserModelsTest):
    """Who can find objects, shown with the same picture."""

    def setUp(self) -> None:
        super().setUp()
        self.app = self.create_app()
        self.client = AuthTestClient(self.app)
        self.client.headers.update({"remote-user": "ann", "remote-role": "admin"})

    def test_tells_who_goes_first(self) -> None:
        with (
            patch.object(api.os, "sched_getaffinity", lambda _: {0, 1}),
            patch.object(api, "missing_instructions", lambda: ["avx"]),
            patch.object(api, "find_config_file", lambda: self.write_config("{}")),
        ):
            answer = self.client.get("/browser_detection/who").json()

        self.assertEqual(answer["order"], ["modal", "device", "server"])
        self.assertEqual(len(answer["people"]), 2)
        self.assertEqual(
            answer["server"],
            {
                "is_on": True,
                "will_be_on": True,
                "cores": 2,
                "missing": ["avx"],
                "trial": None,
            },
        )
        self.assertEqual(answer["modal"], {"trial": None})

    def write_config(self, text: str) -> str:
        path = os.path.join(self.directory, "config.yml")

        with open(path, "w") as file:
            file.write(text)

        return path

    def test_knows_what_a_restart_changes(self) -> None:
        for text, expected in (
            ("browser_detection:\n  on_server: false\n", False),
            ("browser_detection:\n", True),
            ("", True),
        ):
            path = self.write_config(text)

            with patch.object(api, "find_config_file", lambda: path):
                server = self.client.get("/browser_detection/who").json()["server"]

            self.assertEqual((server["is_on"], server["will_be_on"]), (True, expected))

    def test_picture_is_the_one_that_is_described(self) -> None:
        response = self.client.get("/browser_detection/test_picture")
        self.assertEqual(response.headers["content-type"], "image/jpeg")
        self.assertEqual(response.content, get_picture())
        self.assertEqual(make_input(ModelConfig()).shape, (1, 320, 320, 3))

    def test_starts_a_test(self) -> None:
        with patch.object(ServerTrial, "start") as start:
            self.client.post("/browser_detection/test/server")

        start.assert_called_once_with()

        with patch.object(self.app.modal, "try_out") as try_out:
            self.client.post("/browser_detection/test/modal")

        try_out.assert_called_once_with()
        response = self.client.post("/browser_detection/test/device")
        self.assertEqual(response.status_code, 422)

    def test_is_only_for_admins(self) -> None:
        guest = {"remote-user": "guest", "remote-role": "viewer"}

        for method, path in (
            ("GET", "who"),
            ("GET", "test_picture"),
            ("POST", "test/server"),
        ):
            response = self.client.request(
                method, f"/browser_detection/{path}", headers=guest
            )
            self.assertEqual(response.status_code, 403, path)

    def test_order_names_everybody_once(self) -> None:
        for order, expected in (
            (["device"], ["device", "modal", "server"]),
            (["server", "device", "server"], ["server", "device", "modal"]),
            ([], ["modal", "device", "server"]),
        ):
            config = BrowserDetectionConfig(order=order)
            self.assertEqual(config.order, expected)


class TestWork(BrowserModelsTest):
    """Who may look at the server's pictures."""

    def connect(self, **headers: str) -> AsyncMock:
        app = self.create_app()

        async def serve(websocket, user) -> None:
            await websocket.accept()
            await websocket.close()

        app.device_hub.serve = AsyncMock(side_effect=serve)

        with AuthTestClient(app) as client:
            with client.websocket_connect(
                "/browser_detection/work", headers={"host": "nvr.example", **headers}
            ):
                pass

        return app.device_hub.serve

    def assert_refused(self, **headers: str) -> None:
        with self.assertRaises(WebSocketDisconnect):
            self.connect(**headers)

    def test_admins(self) -> None:
        serve = self.connect(**{"remote-user": "ann", "remote-role": "admin"})

        serve.assert_awaited_once()
        self.assertEqual(serve.await_args.args[1], "ann")

    def test_nobody_else(self) -> None:
        for headers in (
            {"remote-user": "guest", "remote-role": "viewer"},
            {"remote-user": "guest"},
            {},
        ):
            with self.subTest(headers=headers):
                self.assert_refused(**headers)

    def test_no_other_website(self) -> None:
        admin = {"remote-user": "ann", "remote-role": "admin"}

        self.connect(**admin, origin="https://nvr.example")
        self.assert_refused(**admin, origin="https://elsewhere.example")


if __name__ == "__main__":
    unittest.main()
