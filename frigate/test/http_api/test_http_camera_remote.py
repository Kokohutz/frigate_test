"""Asking what a camera can do and turning that on, through the web server."""

import os
import tempfile
from unittest.mock import MagicMock, patch

import ruamel.yaml

from frigate.models import Event, Recordings, ReviewSegment
from frigate.test.fake_remote_camera import RemoteCamera
from frigate.test.http_api.base_http_test import AuthTestClient, BaseTestHttp

HOST = "127.0.0.2"


class TestHttpCameraRemote(BaseTestHttp):
    def setUp(self) -> None:
        super().setUp([Event, Recordings, ReviewSegment])
        self.camera = RemoteCamera(HOST)
        self.addCleanup(self.camera.stop)
        self.source = f"rtsp://admin:pass%20word@{HOST}:{self.camera.rtsp_port}/live"
        self.minimal_config = {
            "mqtt": {"host": "mqtt"},
            "go2rtc": {"streams": {"front_door": [f"{self.source}#backchannel=0"]}},
            "cameras": {
                "front_door": {
                    "ffmpeg": {
                        "inputs": [
                            {
                                "path": "rtsp://127.0.0.1:8554/front_door",
                                "roles": ["detect"],
                            }
                        ]
                    },
                    "detect": {"height": 1080, "width": 1920, "fps": 5},
                }
            },
        }
        self.app = super().create_app()
        self.app.config_publisher = MagicMock()
        handle, self.path = tempfile.mkstemp(suffix=".yml")
        self.addCleanup(os.unlink, self.path)

        with os.fdopen(handle, "w") as file:
            ruamel.yaml.YAML().dump(self.minimal_config, file)

        self.told = []

        def put(url, params, timeout):
            self.told.append(params)
            return type("Response", (), {"ok": True})

        for target, value in {
            "frigate.api.app.find_config_file": lambda: self.path,
            "frigate.tune_up.overview.find_config_file": lambda: self.path,
            "frigate.camera_remote.ONVIF_PORTS": (self.camera.onvif_port,),
            "frigate.api.camera_remote.requests.put": put,
        }.items():
            change = patch(target, value)
            change.start()
            self.addCleanup(change.stop)

    def _ask(self, what: str, body: dict, camera: str = "front_door", **headers):
        with AuthTestClient(self.app) as client:
            return client.post(f"/{camera}/remote/{what}", json=body, headers=headers)

    def _saved(self) -> dict:
        with open(self.path) as file:
            return ruamel.yaml.YAML(typ="safe").load(file)

    def test_finds_out_and_remembers(self) -> None:
        answer = self._ask("find", {}).json()
        self.assertEqual(answer["state"], "found")
        self.assertTrue(answer["abilities"]["turns"])
        self.assertEqual(answer["talk"], "rtsp")
        self.assertFalse(answer["can_move"])
        self.assertFalse(answer["can_talk"])
        self.assertNotIn("pass", str(answer))

        self.camera.stop()
        self.assertEqual(self._ask("find", {}).json(), answer)
        self.assertEqual(self._ask("find", {"is_new": True}).json()["state"], "silent")

    def test_does_not_repeat_a_wrong_password_by_itself(self) -> None:
        login = {"user": "admin", "password": "wrong"}
        self.assertEqual(self._ask("find", {"login": login}).json()["state"], "login")
        refused = self.camera.refused
        self._ask("find", {"login": login})
        self.assertEqual(self.camera.refused, refused)

    def test_turns_everything_on(self) -> None:
        answer = self._ask("set_up", {"move": True, "talk": True})
        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertFalse(answer.json()["needs_restart"])

        saved = self._saved()
        self.assertEqual(
            saved["cameras"]["front_door"]["onvif"],
            {
                "host": HOST,
                "port": self.camera.onvif_port,
                "user": "admin",
                "password": "pass word",
            },
        )
        streams = [f"{self.source}#backchannel=0", self.source]
        self.assertEqual(saved["go2rtc"]["streams"]["front_door"], streams)
        # and the running Frigate knows at once
        topic = self.app.config_publisher.publish_update.call_args[0][0]
        self.assertEqual(topic.update_type.name, "onvif")
        self.assertEqual(self.told, [{"name": "front_door", "src": streams}])

    def test_refuses_what_the_camera_can_not_do(self) -> None:
        self.camera.turns = self.camera.zooms = self.camera.speaker = False
        before = self._saved()

        for body in ({"move": True}, {"talk": True}, {}):
            with self.subTest(body):
                self.assertEqual(self._ask("set_up", body).status_code, 422)

        self.assertEqual(self._saved(), before)
        self.assertEqual(self._ask("set_up", {}, "nowhere").status_code, 404)

    def test_only_admins(self) -> None:
        viewer = {"remote-user": "viewer", "remote-role": "viewer"}
        for what in ("find", "set_up"):
            answer = self._ask(what, {"move": True}, **viewer)
            self.assertEqual(answer.status_code, 403)
