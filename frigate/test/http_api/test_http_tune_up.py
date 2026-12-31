"""Tests for showing what takes CPU time, and for saving some of it."""

import os
import tempfile
import time
from typing import Any
from unittest.mock import MagicMock, patch

import ruamel.yaml

from frigate.models import Event, Recordings, ReviewSegment
from frigate.test.http_api.base_http_test import AuthTestClient, BaseTestHttp
from frigate.tune_up import changes, overview
from frigate.tune_up.streams import Stream
from frigate.util import env

LARGE = "rtsp://{FRIGATE_RTSP_USER}:secret@10.0.0.7:554/Streaming/Channels/101"
SMALL = LARGE.replace("101", "102")

CAMERA: dict[str, Any] = {
    "cost": {"video": 16.0, "look": 6.0, "follow": 2.0},
    "stream": {
        "width": 1920,
        "height": 1080,
        "fps": 15.0,
        "keyframe_interval": 2.0,
        "awake_cpu": 20.0,
        "quiet_pct": 80.0,
        "is_short": False,
    },
    "rest": {"obstacle": "keyframes", "rested_pct": 0.0},
}


class TuneUpTest(BaseTestHttp):
    def setUp(self) -> None:
        super().setUp(models=[Event, Recordings, ReviewSegment])
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.config_file = os.path.join(folder, "config.yml")
        self.addCleanup(env.reload_sources)
        self.enterContext(patch.dict(env._CONTAINER_ENV, FRIGATE_RTSP_USER="me"))
        env.reload_sources()

        for module, name, value in (
            (changes, "STATE_FILE", os.path.join(folder, "tune_up.json")),
            (overview, "find_config_file", lambda: self.config_file),
        ):
            self.enterContext(patch.object(module, name, value))

        self.enterContext(
            patch("frigate.api.app.find_config_file", lambda: self.config_file)
        )
        self.enterContext(
            patch("frigate.config.config.auto_detect_hwaccel", return_value="")
        )
        self.minimal_config = {
            "mqtt": {"enabled": False},
            "cameras": {
                "yard": {
                    "ffmpeg": {
                        "inputs": [{"path": LARGE, "roles": ["record", "detect"]}]
                    },
                    "detect": {
                        "enabled": True,
                        "width": 640,
                        "height": 360,
                        "fps": 10,
                        "cpu_saver": {"enabled": True},
                    },
                }
            },
        }

        with open(self.config_file, "w") as file:
            ruamel.yaml.YAML().dump(self.minimal_config, file)

        self.now = time.time()
        self.emitter = MagicMock()
        self.start(self.now - 1200)
        self.app = self.create_app(self.emitter)
        self.app.config_publisher = MagicMock()

    def start(self, started_at: float) -> None:
        """Pretend that Frigate was started some time ago."""
        self.emitter.stats_tracking = {"started": started_at}
        self.emitter.stats_history = []

    def add_stats(
        self, count: int = 8, server: dict[str, Any] | None = None, **camera: Any
    ) -> None:
        """Pretend that some time has passed."""
        for _ in range(count):
            self.now += 15
            self.emitter.stats_history.append(
                {
                    "service": {"last_updated": self.now},
                    "cameras": {"yard": {**CAMERA, **camera}},
                    "server_load": {
                        "cores": 2,
                        "limit": 2,
                        "held_back": 0.0,
                        "total": 90.0,
                        "frigate": 40.0,
                        "parts": {"recording": 1.0},
                        **(server or {}),
                    },
                }
            )

    def ask(
        self, method: str, path: str, status: int = 200, **body: Any
    ) -> dict[str, Any]:
        with (
            AuthTestClient(self.app) as client,
            patch.object(overview.time, "time", lambda: self.now),
        ):
            response = client.request(method, path, json=body or None)

        self.assertEqual(response.status_code, status, response.text)
        # an address can have a password in it
        self.assertNotIn("secret", response.text)
        self.assertNotIn("10.0.0.7", response.text)
        answer: dict[str, Any] = response.json()
        return answer

    def camera(self) -> dict[str, Any]:
        """Get the camera's settings from the file."""
        with open(self.config_file) as file:
            camera: dict[str, Any] = ruamel.yaml.YAML(typ="safe").load(file)["cameras"][
                "yard"
            ]
            return camera

    def advice(self) -> dict[str, dict[str, Any]]:
        return {
            advice["kind"]: advice
            for advice in self.ask("GET", "/tune_up")["advice"]
            if not advice["is_hidden"]
        }


class TestTuneUpOverview(TuneUpTest):
    def test_before_anything_is_known(self) -> None:
        self.emitter.stats_history = [{"cameras": {"yard": {}}}]

        self.assertEqual(
            self.ask("GET", "/tune_up"),
            {
                "updated_at": None,
                "minutes": 0.0,
                "server": None,
                "cameras": {},
                "advice": [],
                "changes": [],
            },
        )

    def test_where_the_time_went(self) -> None:
        self.add_stats(4, {"total": 70.0, "parts": {"recording": 2.0, "vpn": 1.0}})
        self.add_stats(4, rest={"obstacle": None, "rested_pct": 75.0})
        answer = self.ask("GET", "/tune_up")

        self.assertEqual(answer["minutes"], 2.0)
        self.assertEqual(answer["updated_at"], self.now)
        self.assertEqual(
            answer["server"],
            {
                "cores": 2,
                "limit": 2,
                "held_back": 0.0,
                "total": 80.0,
                "frigate": 40.0,
                "short_pct": 0.0,
                "parts": {"recording": 1.5, "vpn": 0.5},
            },
        )
        self.assertEqual(
            answer["cameras"],
            {
                "yard": {
                    "video": 16.0,
                    "look": 6.0,
                    "follow": 2.0,
                    "rested_pct": 75.0,
                    "width": 1920,
                    "height": 1080,
                    "fps": 15.0,
                }
            },
        )

    def test_too_little_time_for_all_pictures(self) -> None:
        self.add_stats(6)
        self.add_stats(2, stream={**CAMERA["stream"], "is_short": True})
        # a camera that's offline
        self.add_stats(2, stream=None, cost=None)

        self.assertEqual(self.ask("GET", "/tune_up")["server"]["short_pct"], 20.0)

    def test_what_is_usual_counts(self) -> None:
        """A camera that sends complete pictures as it sees fit does so now and then."""
        self.add_stats(7)
        self.add_stats(1, stream={**CAMERA["stream"], "keyframe_interval": 9.0})

        self.assertEqual(self.advice()["delay"]["params"]["interval"], 2.0)

    def test_a_large_server_has_other_worries(self) -> None:
        self.add_stats(8, {"cores": 64, "limit": 32.0})

        # a few percent of one core are a lot for a small server, but not for this one
        self.assertEqual(list(self.advice()), ["delay", "stream"])

        self.add_stats(80, {"cores": 64, "limit": 64})
        self.assertEqual(self.advice(), {})

    def test_nobody_else_may_see_or_change_it(self) -> None:
        self.app = self.create_app(self.emitter, enforce_default_admin=True)

        with AuthTestClient(self.app) as client:
            for method, path in (
                ("GET", "/tune_up"),
                ("POST", "/tune_up/find_stream"),
                ("POST", "/tune_up/apply"),
                ("POST", "/tune_up/undo"),
                ("PUT", "/tune_up/hidden"),
            ):
                with self.subTest(path=path):
                    response = client.request(
                        method,
                        path,
                        json={"id": "delay:yard", "camera": "yard", "is_hidden": True},
                        headers={"remote-user": "guest", "remote-role": "viewer"},
                    )
                    self.assertEqual(response.status_code, 403)


class TestApply(TuneUpTest):
    def test_there_and_back(self) -> None:
        self.add_stats(30)
        delay = self.advice()["delay"]

        self.assertEqual(delay["camera"], "yard")
        self.assertTrue(delay["can_apply"])
        self.assertFalse(delay["needs_restart"])

        self.ask("POST", "/tune_up/apply", id=delay["id"])

        self.assertEqual(self.camera()["detect"]["cpu_saver"]["max_delay"], 2.0)
        self.assertEqual(
            self.app.frigate_config.cameras["yard"].detect.cpu_saver.max_delay, 2.0
        )
        topic = self.app.config_publisher.publish_update.call_args[0][0]
        self.assertEqual(topic.topic, "config/cameras/yard/detect")
        # it's done at once, not only when there are new statistics
        self.assertNotIn("delay", self.advice())

        # it isn't known yet what came of it
        self.add_stats(2, cost={"video": 9.0, "look": 9.0, "follow": 9.0})
        answer = self.ask("GET", "/tune_up")
        change = answer["changes"][0]
        self.assertEqual(
            (change["id"], change["cost_before"], change["cost_now"]),
            ("delay:yard", 24.0, None),
        )
        self.assertFalse(change["is_pending"])

        self.add_stats(
            5,
            cost={"video": 5.0, "look": 5.0, "follow": 1.0},
            rest={"obstacle": None, "rested_pct": 70.0},
        )
        answer = self.ask("GET", "/tune_up")
        self.assertEqual(answer["changes"][0]["cost_now"], 11.0)
        # what was before that doesn't count anymore
        self.assertEqual(answer["cameras"]["yard"]["video"], 5.0)
        self.assertEqual(answer["minutes"], 1.2)

        self.ask("POST", "/tune_up/undo", id=delay["id"])

        self.assertNotIn("max_delay", self.camera()["detect"]["cpu_saver"])
        self.assertEqual(
            self.app.frigate_config.cameras["yard"].detect.cpu_saver.max_delay, 1.0
        )
        self.assertEqual(self.ask("GET", "/tune_up")["changes"], [])

    # while a device follows what moves there, a camera takes next to nothing
    FOLLOWED: dict[str, Any] = {
        "cost": {"video": 2.0, "look": 0.5, "follow": 0.5},
        "stream": {**CAMERA["stream"], "is_followed": True},
    }

    def test_what_a_device_saves_says_nothing_about_settings(self) -> None:
        self.add_stats()
        saves = self.advice()["delay"]["saves"]
        self.add_stats(8, **self.FOLLOWED)

        answer = self.ask("GET", "/tune_up")

        self.assertEqual(self.advice()["delay"]["saves"], saves)
        # but that's where the time went
        self.assertEqual(answer["cameras"]["yard"]["video"], 9.0)

        self.ask("POST", "/tune_up/apply", id="delay:yard")
        self.add_stats(10, **self.FOLLOWED)
        change = self.ask("GET", "/tune_up")["changes"][0]
        self.assertEqual((change["cost_before"], change["cost_now"]), (24, None))

        # the first of these has a part of the time in which the device was there
        self.add_stats(1, cost={"video": 6.0, "look": 5.0, "follow": 1.0})
        change = self.ask("GET", "/tune_up")["changes"][0]
        self.assertIsNone(change["cost_now"])

        self.add_stats(1, cost={"video": 5.0, "look": 5.0, "follow": 1.0})
        change = self.ask("GET", "/tune_up")["changes"][0]
        self.assertEqual(change["cost_now"], 11)

    def test_a_device_that_is_always_there(self) -> None:
        self.add_stats(9, **self.FOLLOWED)

        self.ask("POST", "/tune_up/apply", id="delay:yard")
        self.add_stats(
            9, **{**self.FOLLOWED, "cost": {"video": 1.0, "look": 0.5, "follow": 0.5}}
        )

        change = self.ask("GET", "/tune_up")["changes"][0]
        self.assertEqual((change["cost_before"], change["cost_now"]), (3, 2))

        # the next step in the same direction still compares with the time before both
        sparse = {**self.FOLLOWED["stream"], "keyframe_interval": 4.0}
        self.add_stats(9, **{**self.FOLLOWED, "stream": sparse})
        self.ask("POST", "/tune_up/apply", id="delay:yard")
        self.add_stats(9, **self.FOLLOWED)

        change = self.ask("GET", "/tune_up")["changes"][0]
        self.assertEqual((change["cost_before"], change["cost_now"]), (3, 3))

    def test_what_takes_a_restart(self) -> None:
        self.add_stats()
        self.ask("POST", "/tune_up/apply", id="detect_fps:yard")

        self.assertEqual(self.camera()["detect"]["fps"], 5)
        # until then, it's neither recommended again nor in use
        self.app.config_publisher.publish_update.assert_not_called()
        self.assertEqual(self.app.frigate_config.cameras["yard"].detect.fps, 10)
        self.assertNotIn("detect_fps", self.advice())
        change = self.ask("GET", "/tune_up")["changes"][0]
        self.assertTrue(change["needs_restart"])
        self.assertTrue(change["is_pending"])

        self.start(self.now + 60)
        self.now += 100
        self.add_stats(4)
        change = self.ask("GET", "/tune_up")["changes"][0]
        self.assertFalse(change["is_pending"])
        self.assertEqual(change["cost_now"], 24.0)

        self.ask("POST", "/tune_up/undo", id="detect_fps:yard")
        self.assertEqual(self.camera()["detect"]["fps"], 10)

    def test_somebody_else_changed_it_since(self) -> None:
        self.add_stats()
        self.ask("POST", "/tune_up/apply", id="delay:yard")

        config = self.minimal_config
        config["cameras"]["yard"]["detect"]["cpu_saver"]["max_delay"] = 3.0
        with open(self.config_file, "w") as file:
            ruamel.yaml.YAML().dump(config, file)

        self.assertEqual(self.ask("GET", "/tune_up")["changes"], [])
        self.ask("POST", "/tune_up/undo", 409, id="delay:yard")
        self.assertEqual(self.camera()["detect"]["cpu_saver"]["max_delay"], 3.0)

    def test_further_than_last_time(self) -> None:
        self.add_stats()
        self.ask("POST", "/tune_up/apply", id="delay:yard")
        self.add_stats(8, stream={**CAMERA["stream"], "keyframe_interval": 4.0})
        self.ask("POST", "/tune_up/apply", id="delay:yard")

        self.assertEqual(self.camera()["detect"]["cpu_saver"]["max_delay"], 4.0)
        self.assertEqual(len(self.ask("GET", "/tune_up")["changes"]), 1)

        # back means all the way
        self.ask("POST", "/tune_up/undo", id="delay:yard")
        self.assertNotIn("max_delay", self.camera()["detect"]["cpu_saver"])

    def test_what_cant_be_done(self) -> None:
        self.add_stats(8, stream={**CAMERA["stream"], "keyframe_interval": 9.0})

        self.assertFalse(self.advice()["keyframes"]["can_apply"])
        self.ask("POST", "/tune_up/apply", 422, id="keyframes:yard")
        self.ask("POST", "/tune_up/apply", 404, id="delay:yard")
        self.ask("POST", "/tune_up/apply", 404, id="rest:gate")
        self.ask("POST", "/tune_up/undo", 409, id="rest:yard")

    def test_settings_that_frigate_refuses(self) -> None:
        self.add_stats()
        before = self.camera()

        with patch(
            "frigate.api.app.FrigateConfig.parse",
            side_effect=lambda text: self.app.frigate_config.model_validate({}),
        ):
            answer = self.ask("POST", "/tune_up/apply", 400, id="delay:yard")

        self.assertIn("Error saving config", answer["message"])
        self.assertEqual(self.camera(), before)
        self.assertEqual(self.ask("GET", "/tune_up")["changes"], [])

    def test_what_nobody_wants_to_see(self) -> None:
        self.add_stats()

        self.ask("PUT", "/tune_up/hidden", id="delay:yard", is_hidden=True)
        self.assertNotIn("delay", self.advice())

        self.ask("PUT", "/tune_up/hidden", id="delay:yard", is_hidden=False)
        self.assertIn("delay", self.advice())


class TestStreams(TuneUpTest):
    def look(self, *found: Stream | None, status: int = 200) -> dict[str, Any]:
        with patch.object(overview, "find_smaller_stream", return_value=found):
            return self.ask("POST", "/tune_up/find_stream", status, camera="yard")

    def test_there_is_a_smaller_one(self) -> None:
        self.add_stats()
        self.assertFalse(self.advice()["stream"]["can_apply"])

        self.look(
            Stream("a", 0, 1920, 1080, 15.0, "h264"),
            Stream("b", 0, 640, 360, 15.0, "h264"),
        )
        advice = self.advice()["stream"]
        self.assertTrue(advice["can_apply"])
        self.assertTrue(advice["needs_restart"])
        self.assertEqual(advice["params"]["new_width"], 640)

        self.ask("POST", "/tune_up/apply", id="stream:yard")
        self.assertEqual(
            self.camera()["ffmpeg"]["inputs"],
            [
                {"path": LARGE, "roles": ["record"]},
                {"path": SMALL, "roles": ["detect"]},
            ],
        )
        self.assertNotIn("stream", self.advice())

        self.ask("POST", "/tune_up/undo", id="stream:yard")
        self.assertEqual(
            self.camera()["ffmpeg"]["inputs"],
            [{"path": LARGE, "roles": ["record", "detect"]}],
        )

    def test_there_is_none(self) -> None:
        self.add_stats()
        self.look(Stream("a", 0, 1920, 1080, 15.0, "h264"), None)

        advice = self.advice()["stream"]
        self.assertFalse(advice["can_apply"])
        self.assertTrue(advice["params"]["has_looked"])
        self.ask("POST", "/tune_up/apply", 422, id="stream:yard")

    def test_the_camera_is_off(self) -> None:
        self.add_stats()
        self.look(None, None, status=502)
        self.assertFalse(self.advice()["stream"]["params"]["has_looked"])
        self.ask("POST", "/tune_up/find_stream", 404, camera="gate")
