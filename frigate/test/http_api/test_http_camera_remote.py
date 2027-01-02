"""Asking what a camera can do and turning that on, through the web server."""

import json
import os
import tempfile
from unittest.mock import MagicMock, patch

import requests
import ruamel.yaml

from frigate.api.camera_remote import GO2RTC
from frigate.camera_remote.voice import get_voice_model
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

        # what go2rtc says about the way to the speaker
        self.medias = ["audio, sendonly, PCMA/8000"]

        really_get = requests.get

        def get(url, **options):
            if url != GO2RTC:
                return really_get(url, **options)

            answer = {"producers": [{}, {"medias": self.medias}]}
            return type("Response", (), {"json": lambda _: answer})()

        for target, value in {
            "frigate.api.camera_remote.requests.get": get,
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
        self.assertTrue(answer.json()["talk_works"])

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

    def _use_app(self) -> None:
        """Replace the camera with one that only lets its app talk."""
        self.camera.speaker = False
        self.camera = RemoteCamera(HOST, app_password="my app")
        self.addCleanup(self.camera.stop)

        for target, value in {
            "frigate.camera_remote.ONVIF_PORTS": (self.camera.onvif_port,),
            "frigate.camera_remote.TAPO_PORT": self.camera.app_port,
            "frigate.camera_remote.app_talk.TAPO_PORT": self.camera.app_port,
        }.items():
            change = patch(target, value)
            change.start()
            self.addCleanup(change.stop)

    def test_only_saves_a_password_that_works(self) -> None:
        self._use_app()
        before = self._saved()
        answer = self._ask("set_up", {"talk": True, "app_password": "wrong"})
        self.assertEqual(answer.status_code, 422)
        self.assertEqual(answer.json()["code"], "refused")
        self.assertEqual(self._saved(), before)
        self.assertEqual(self.told, [])

        answer = self._ask("set_up", {"talk": True, "app_password": "my app"})
        self.assertEqual(answer.status_code, 200, answer.text)
        streams = self._saved()["go2rtc"]["streams"]["front_door"]
        self.assertEqual(streams[-1], f"tapo://my%20app@{HOST}")
        self.assertNotIn("my app", answer.text)

    def test_notices_if_the_saved_password_does_not_work(self) -> None:
        self._use_app()
        config = self._saved()
        config["go2rtc"]["streams"]["front_door"].append(f"tapo://old@{HOST}")

        with open(self.path, "w") as file:
            ruamel.yaml.YAML().dump(config, file)

        answer = self._ask("find", {}).json()
        self.assertEqual(answer["talk_trouble"], "refused")
        self.assertFalse(answer["can_talk"])

        # the new one takes its place
        self._ask("set_up", {"talk": True, "app_password": "my app"})
        streams = self._saved()["go2rtc"]["streams"]["front_door"]
        self.assertEqual(streams[1:], [f"tapo://my%20app@{HOST}"])
        answer = self._ask("find", {}).json()
        self.assertIsNone(answer["talk_trouble"])
        self.assertTrue(answer["can_talk"])

    def test_tells_if_go2rtc_does_not_get_through(self) -> None:
        self.medias = ["video, recvonly, H264"]
        answer = self._ask("set_up", {"talk": True}).json()
        self.assertTrue(answer["success"])
        self.assertFalse(answer["talk_works"])

    def _connect_directly(self) -> dict:
        config = self._saved()
        config["cameras"]["front_door"]["ffmpeg"]["inputs"][0]["path"] = self.source

        with open(self.path, "w") as file:
            ruamel.yaml.YAML().dump(config, file)

        return config

    def _share(self):
        with (
            patch("frigate.api.camera_remote.VIDEO_PAUSE", 0),
            AuthTestClient(self.app) as client,
        ):
            return client.post("/front_door/one_connection")

    def test_shares_one_connection(self) -> None:
        [before] = self._connect_directly()["cameras"]["front_door"]["ffmpeg"]["inputs"]
        self.medias = ["video, recvonly, H264"]
        answer = self._share()
        self.assertEqual(answer.status_code, 200, answer.text)
        saved = self._saved()
        self.assertEqual(
            saved["cameras"]["front_door"]["ffmpeg"]["inputs"],
            [
                {
                    "path": "rtsp://127.0.0.1:8554/front_door",
                    "roles": before["roles"],
                    "input_args": "preset-rtsp-restream",
                }
            ],
        )
        topic = self.app.config_publisher.publish_update.call_args[0][0]
        self.assertEqual(topic.update_type.name, "ffmpeg")
        # and there's nothing left to do
        self.assertEqual(self._share().status_code, 422)

    def test_goes_back_if_no_video_arrives(self) -> None:
        before = self._connect_directly()
        self.medias = []
        answer = self._share()
        self.assertEqual(answer.status_code, 502)
        self.assertEqual(answer.json()["code"], "no_video")
        self.assertEqual(self._saved(), before)
        # the camera was told both times
        self.assertEqual(self.app.config_publisher.publish_update.call_count, 2)

    def test_measures_the_sound(self) -> None:
        used = []

        async def measure(ffmpeg, source):
            used.append(source)
            yield '{"level": -20.0}\n'
            yield '{"state": "done"}\n'

        with (
            patch("frigate.api.camera_remote.measure", measure),
            AuthTestClient(self.app) as client,
        ):
            answer = client.get("/front_door/sound")
            self.assertEqual(client.get("/nowhere/sound").status_code, 404)

        self.assertEqual(answer.text.count("\n"), 2)
        # through go2rtc, so the camera has no more connections than before
        self.assertEqual(used, ["rtsp://127.0.0.1:8554/front_door"])

    def test_tells_where_the_voice_is(self) -> None:
        viewer = {"remote-user": "viewer", "remote-role": "viewer"}
        model = {
            "id": "abc",
            "voice": "voice.onnx",
            "speller": "speller.onnx",
            "words": "words.txt",
            "rate": 24000,
            "voices": [{"name": "iris", "kind": "woman", "file": "iris.bin"}],
        }

        with tempfile.TemporaryDirectory() as directory:
            with open(os.path.join(directory, "voice.json"), "w") as file:
                json.dump(model, file)

            for place, status in ((directory, 200), ("/nowhere/at/all", 404)):
                get_voice_model.cache_clear()
                self.addCleanup(get_voice_model.cache_clear)

                with (
                    patch("frigate.camera_remote.voice.BROWSER_MODELS_DIR", place),
                    AuthTestClient(self.app) as client,
                ):
                    answer = client.get("/speaking/model", headers=viewer)

                self.assertEqual(answer.status_code, status)

                if status == 200:
                    # browsers keep the files for a year
                    found = answer.json()
                    self.assertEqual(found["voice"], "voice.onnx?v=abc")
                    self.assertEqual(found["words"], "words.txt?v=abc")
                    self.assertEqual(found["voices"][0]["file"], "iris.bin?v=abc")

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
