"""Tests for the API of the messages."""

import os
import tempfile
import time
from typing import Any
from unittest.mock import MagicMock, patch

import cv2
import numpy as np
import ruamel.yaml

from frigate.api import messages as api
from frigate.config import FrigateConfig
from frigate.config.messages import ChannelEnum
from frigate.const import REDACTED_CREDENTIAL_SENTINEL
from frigate.messages import set_messenger
from frigate.messages.channels import NotSent, Trouble
from frigate.messages.messenger import Messenger
from frigate.messages.telegram import Bot, Chat
from frigate.models import Event, User
from frigate.test.http_api.base_http_test import AuthTestClient, BaseTestHttp

ADMIN = {"remote-user": "admin", "remote-role": "admin"}
VIEWER = {"remote-user": "viewer", "remote-role": "viewer"}

CHANNELS = {
    "telegram": {"bot_token": "123:SECRET", "chat_id": "7"},
    "discord": {"webhook_url": "https://discord.example.invalid/SECRET"},
    "slack": {"webhook_url": "https://slack.example.invalid/SECRET"},
    "ntfy": {"topic": "SECRET", "token": "SECRET"},
    "webhook": {"url": "http://192.168.1.5/SECRET"},
}


class MessagesTest(BaseTestHttp):
    def setUp(self) -> None:
        super().setUp(models=[Event, User])
        self.minimal_config["messages"] = {"channels": CHANNELS}
        camera = self.minimal_config["cameras"]["front_door"]
        self.minimal_config["cameras"]["garden"] = camera
        self.make_app()
        self.messenger = Messenger(lambda: self.app.frigate_config, MagicMock())
        self.addCleanup(self.messenger.stop)
        self.addCleanup(set_messenger, None)
        set_messenger(self.messenger)

    def make_app(self, **settings: Any) -> None:
        self.minimal_config |= settings
        self.app = self.create_app(enforce_default_admin=True)
        self.app.detected_frames_processor = MagicMock()
        self.app.detected_frames_processor.get_current_frame.return_value = None
        self.client = AuthTestClient(self.app)

    def post(self, path: str, **body: Any) -> dict[str, Any]:
        response = self.client.post(path, json=body)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()


class TestAccess(MessagesTest):
    def test_viewers_have_no_say(self) -> None:
        for method, path in (
            ("GET", "/messages"),
            ("POST", "/messages/preview"),
            ("POST", "/messages/test"),
            ("POST", "/messages/telegram/chats"),
            ("POST", "/messages/pause"),
        ):
            with self.subTest(path):
                response = self.client.request(method, path, json={}, headers=VIEWER)
                self.assertEqual(response.status_code, 403)

    def test_frigate_is_starting(self) -> None:
        set_messenger(None)
        self.assertEqual(self.client.get("/messages").status_code, 503)


class TestStatus(MessagesTest):
    def test_status(self) -> None:
        status = self.client.get("/messages").json()
        self.assertEqual(
            {name: one["is_ready"] for name, one in status["channels"].items()},
            {
                "push": False,
                "telegram": True,
                "discord": True,
                "slack": True,
                "ntfy": True,
                "webhook": True,
            },
        )
        self.assertEqual((status["messages"], status["devices"]), ([], 0))
        self.assertNotIn("SECRET", str(status))

    def test_pause(self) -> None:
        until = time.time() + 3600
        status = self.post("/messages/pause", is_paused=True, until=until)
        self.assertEqual((status["is_paused"], status["paused_until"]), (True, until))
        self.assertTrue(self.messenger.is_paused())

        self.assertFalse(self.post("/messages/pause", is_paused=False)["is_paused"])


class TestPreview(MessagesTest):
    def setUp(self) -> None:
        super().setUp()
        start = time.time() - 600
        path = [[[x / 10, 0.5], start + x] for x in range(10)]
        self.insert_mock_event(
            "1", start, start + 20, data={"type": "object", "path_data": path}
        )

    def test_a_rule_that_is_not_saved(self) -> None:
        found = self.post("/messages/preview", rule={"name": "New"})
        self.assertEqual(found["count"], 1)
        self.assertEqual(found["messages"][0]["id"], "1")
        self.assertEqual(len(found["days"]), 7)

        rule = {"name": "New", "cameras": ["garden"]}
        self.assertEqual(self.post("/messages/preview", rule=rule)["count"], 0)

    def test_strangers(self) -> None:
        rule = {"name": "New", "strangers": True}
        self.assertEqual(self.post("/messages/preview", rule=rule)["count"], 0)

        with patch.object(self.app.recognizer, "find_strangers", return_value={"1"}):
            self.assertEqual(self.post("/messages/preview", rule=rule)["count"], 1)

    def test_strangers_are_told_to_who_sends_messages(self) -> None:
        self.app.event_metadata_updater = MagicMock()
        self.app.recognizer.tell_stranger("1", True)
        self.app.event_metadata_updater.publish.assert_called_once_with(
            ("1", True), "stranger"
        )

    def test_the_time_zone(self) -> None:
        """It comes with a new rule if nobody has set one before."""

        def get_day(timezone: str) -> float:
            found = self.post(
                "/messages/preview", rule={"name": "New"}, timezone=timezone
            )
            return found["since"]

        # their days begin at different times
        there, here = get_day("Pacific/Kiritimati"), get_day("Pacific/Pago_Pago")
        self.assertNotEqual(there % 86400, here % 86400)
        self.assertEqual(self.app.frigate_config.messages.timezone, "")

    def test_what_is_not_valid(self) -> None:
        for body in (
            {},
            {"rule": {"name": ""}},
            {"rule": {"name": "x", "start": "25:00"}},
            {"rule": {"name": "x"}, "timezone": "Nowhere"},
        ):
            with self.subTest(body):
                response = self.client.post("/messages/preview", json=body)
                self.assertEqual(response.status_code, 422)


class TestTest(MessagesTest):
    def setUp(self) -> None:
        super().setUp()
        self.try_out = MagicMock()
        self.enterContext(patch.object(self.messenger, "try_out", self.try_out))

    def test_with_the_saved_settings(self) -> None:
        self.assertEqual(
            self.post("/messages/test", channel="telegram"), {"success": True}
        )
        channels, channel, message = self.try_out.call_args.args
        self.assertEqual(channels, self.app.frigate_config.messages.channels)
        self.assertEqual(channel, ChannelEnum.telegram)
        self.assertEqual(message.kind, "test")
        # no camera has a picture yet
        self.assertEqual((message.camera, message.picture), (None, None))

    def test_with_other_settings(self) -> None:
        self.post(
            "/messages/test",
            channel="telegram",
            settings={"bot_token": REDACTED_CREDENTIAL_SENTINEL, "chat_id": "8"},
        )
        telegram = self.try_out.call_args.args[0].telegram
        # what's masked is what's saved
        self.assertEqual((telegram.bot_token, telegram.chat_id), ("123:SECRET", "8"))
        saved = self.app.frigate_config.messages.channels.telegram
        self.assertEqual(saved.chat_id, "7")

        # push has none
        self.post("/messages/test", channel="push", settings={"x": 1})

    def test_settings_that_are_not_valid(self) -> None:
        for channel, settings in (
            ("webhook", {"url": {"SECRET": 1}}),
            ("discord", {"webhook_url": ["SECRET"]}),
            ("ntfy", {"topic": "SECRET", "surprise": "SECRET"}),
        ):
            with self.subTest(channel):
                response = self.client.post(
                    "/messages/test", json={"channel": channel, "settings": settings}
                )
                self.assertEqual(response.status_code, 422)
                self.assertNotIn("SECRET", response.text)

        self.try_out.assert_not_called()

    def test_it_does_not_work(self) -> None:
        self.try_out.side_effect = NotSent(Trouble.refused, "401: Unauthorized")
        self.assertEqual(
            self.post("/messages/test", channel="telegram"),
            {"success": False, "trouble": "refused", "detail": "401: Unauthorized"},
        )

    def test_the_wanted_camera(self) -> None:
        processor = self.app.detected_frames_processor
        processor.get_current_frame.return_value = np.full((90, 160, 3), 200, np.uint8)

        for wanted in ("garden", "front_door"):
            self.post("/messages/test", channel="telegram", camera=wanted)
            self.assertEqual(self.try_out.call_args.args[2].camera, wanted)

        # one that's gone meanwhile is no reason not to send anything
        self.post("/messages/test", channel="telegram", camera="gone")
        self.assertEqual(self.try_out.call_args.args[2].camera, "front_door")

    def test_the_picture(self) -> None:
        frames = {
            "front_door": np.zeros((1080, 1920, 3), np.uint8),
            "garden": np.full((1080, 1920, 3), 200, np.uint8),
        }
        processor = self.app.detected_frames_processor
        processor.get_current_frame.side_effect = lambda name, _: frames[name]
        self.post("/messages/test", channel="telegram")

        message = self.try_out.call_args.args[2]
        # the other camera has only shown black so far
        self.assertEqual(message.camera, "garden")
        picture = cv2.imdecode(
            np.frombuffer(message.picture, np.uint8), cv2.IMREAD_COLOR
        )
        self.assertEqual(picture.shape, (720, 1280, 3))
        self.assertAlmostEqual(picture.mean(), 200, delta=3)


class TestTelegram(MessagesTest):
    def setUp(self) -> None:
        super().setUp()
        bot = Bot("home_bot", [Chat("7", "Anna"), Chat("-1", "Family")])
        self.find = self.enterContext(
            patch.object(api, "find_chats", MagicMock(return_value=bot))
        )

    def ask(self, token: str) -> dict[str, Any]:
        return self.post("/messages/telegram/chats", bot_token=token)

    def test_chats(self) -> None:
        self.assertEqual(
            self.ask("new"),
            {
                "success": True,
                "bot": "home_bot",
                "chats": [{"id": "7", "name": "Anna"}, {"id": "-1", "name": "Family"}],
            },
        )
        self.assertEqual(self.find.call_args.args[1], "new")

        # the web app doesn't know the one that's saved
        self.ask(REDACTED_CREDENTIAL_SENTINEL)
        self.assertEqual(self.find.call_args.args[1], "123:SECRET")

    def test_trouble(self) -> None:
        self.assertEqual(self.ask("")["trouble"], "missing")
        self.find.assert_not_called()

        self.find.side_effect = NotSent(Trouble.refused, "401: Unauthorized")
        self.assertEqual(self.ask("new")["trouble"], "refused")

        self.find.reset_mock()
        self.make_app(local_mode=True)
        self.assertEqual(self.ask("new")["trouble"], "offline")
        self.find.assert_not_called()


class TestConfig(MessagesTest):
    def test_who_sees_what(self) -> None:
        response = self.client.get("/config", headers=ADMIN)
        channels = response.json()["messages"]["channels"]
        self.assertNotIn("SECRET", response.text)
        self.assertEqual(
            channels["telegram"],
            {"bot_token": REDACTED_CREDENTIAL_SENTINEL, "chat_id": "7"},
        )
        self.assertEqual(channels["ntfy"]["topic"], REDACTED_CREDENTIAL_SENTINEL)
        self.assertEqual(channels["ntfy"]["url"], "https://ntfy.sh")

        response = self.client.get("/config", headers=VIEWER)
        self.assertNotIn("messages", response.json())
        self.assertNotIn("SECRET", response.text)

    def test_what_is_not_set(self) -> None:
        self.make_app(messages={})
        channels = self.client.get("/config").json()["messages"]["channels"]
        self.assertNotIn("bot_token", channels["telegram"])
        self.assertNotIn("url", channels["webhook"])

    def test_saving_keeps_the_secrets(self) -> None:
        yaml = ruamel.yaml.YAML()

        with tempfile.TemporaryDirectory() as folder:
            file = os.path.join(folder, "config.yml")

            with open(file, "w") as handle:
                yaml.dump(self.minimal_config, handle)

            self.app.frigate_config = FrigateConfig(**self.minimal_config)

            with patch("frigate.api.app.find_config_file", return_value=file):
                response = self.client.put(
                    "/config/set",
                    json={
                        "requires_restart": 1,
                        "config_data": {
                            "messages": {
                                "rules": [{"name": "Door", "cameras": ["front_door"]}],
                                "channels": {
                                    "telegram": {
                                        "bot_token": REDACTED_CREDENTIAL_SENTINEL,
                                        "chat_id": "8",
                                    }
                                },
                            }
                        },
                    },
                )

            self.assertEqual(response.status_code, 200, response.text)

            with open(file) as handle:
                saved = yaml.load(handle)["messages"]

        self.assertEqual(
            saved["channels"]["telegram"], {"bot_token": "123:SECRET", "chat_id": "8"}
        )
        self.assertEqual(saved["channels"]["slack"], CHANNELS["slack"])
        self.assertEqual(saved["rules"][0]["name"], "Door")


if __name__ == "__main__":
    import unittest

    unittest.main()
