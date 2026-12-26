"""Tests for pushing messages to browsers."""

import json
import unittest
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import requests

from frigate.comms.dispatcher import Dispatcher
from frigate.comms.webpush import MESSAGE_TTL, WebPushClient
from frigate.messages.channels import Message, NotSent, Suspended, Trouble

PHONE = "https://push.example.com/phone-secret"
TABLET = "https://push.example.com/tablet-secret"


def answer(status: int, text: str = "") -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response._content = text.encode()
    return response


def make_device(endpoint: str, result: Any = None) -> MagicMock:
    device = MagicMock(subscription_info={"endpoint": endpoint})
    device.send.side_effect = [result or answer(201)] * 5
    return device


def make_message(**facts: Any) -> Message:
    return Message(
        **{
            "title": "Someone at the door",
            "text": "Person at Front, 23:14",
            "time": 1700000000.5,
            "camera": "front",
            "page": "/moment?camera=front&time=1700000000",
            "picture_path": "/clips/messages/front/1.jpg",
            **facts,
        }
    )


class TestSendMessage(unittest.TestCase):
    def setUp(self) -> None:
        self.phone = make_device(PHONE)
        self.tablet = make_device(TABLET)
        self.client = WebPushClient.__new__(WebPushClient)
        self.client.config = SimpleNamespace(cameras={"front": None, "yard": None})
        self.client.web_pushers = {"admin": [self.phone], "guest": [self.tablet]}
        self.client.user_cameras = {"admin": {"front", "yard"}, "guest": {"yard"}}
        self.client.suspended_cameras = {}
        self.client.claim_headers = {"https://push.example.com": {"a": "b"}}
        self.client.expired_subs = {}
        self.client.expired_subs_lock = MagicMock()
        self.client._apply_config_updates = MagicMock()
        self.client.check_registrations = MagicMock()
        self.client.cleanup_registrations = MagicMock()

    def get_error(self, message: Message | None = None) -> NotSent:
        with self.assertRaises(NotSent) as raised:
            self.client.send_message(message or make_message())

        return raised.exception

    def test_what_a_phone_gets(self) -> None:
        self.client.send_message(make_message())

        sent = self.phone.send.call_args.kwargs
        # a phone that's off for a while still gets it
        self.assertEqual(sent["ttl"], MESSAGE_TTL)
        self.assertEqual(sent["headers"], {"a": "b", "urgency": "high"})
        self.assertEqual(
            json.loads(sent["data"]),
            {
                "title": "Someone at the door",
                "message": "Person at Front, 23:14",
                "direct_url": "/moment?camera=front&time=1700000000",
                "image": "/clips/messages/front/1.jpg",
                "id": "rule-1700000000.5",
                "type": "message",
            },
        )

    def test_long_texts_are_cut(self) -> None:
        """A push service takes 4 KB at most."""
        self.client.send_message(make_message(title="t" * 500, text="ü" * 5000))

        data = json.loads(self.phone.send.call_args.kwargs["data"])
        self.assertEqual(data["title"], "t" * 117 + "...")
        self.assertEqual(data["message"], "ü" * 197 + "...")

    def test_an_alert_can_be_marked_as_reviewed(self) -> None:
        self.client.send_message(make_message(kind="alert", facts={"review_id": "12"}))

        data = json.loads(self.phone.send.call_args.kwargs["data"])
        self.assertEqual((data["type"], data["id"]), ("alert", "12"))

    def test_only_who_may_see_all_cameras_gets_it(self) -> None:
        for cameras, camera, phone, tablet in (
            ((), "front", True, False),
            ((), "yard", True, True),
            (("yard",), None, True, True),
            (("yard", "front"), None, True, False),
            # it's about everything
            ((), None, True, False),
        ):
            with self.subTest(cameras=cameras, camera=camera):
                self.phone.send.reset_mock()
                self.tablet.send.reset_mock()
                self.client.send_message(make_message(cameras=cameras, camera=camera))

                self.assertEqual(self.phone.send.called, phone)
                self.assertEqual(self.tablet.send.called, tablet)

    def test_nothing_while_a_camera_is_suspended(self) -> None:
        self.client.suspended_cameras = {"front": 10**11}

        with self.assertRaises(Suspended):
            self.client.send_message(make_message())

        self.phone.send.assert_not_called()

        self.client.send_message(make_message(camera="yard"))
        self.phone.send.assert_called_once()

        # but somebody who tries it out wants to see it
        self.client.send_message(make_message(kind="test"))
        self.assertEqual(self.phone.send.call_count, 2)

    def test_nobody_has_a_device(self) -> None:
        self.client.web_pushers = {"admin": []}

        error = self.get_error()

        self.assertEqual(error.trouble, Trouble.missing)
        self.assertIsNone(error.retry_after)

    def test_one_device_is_enough(self) -> None:
        self.client.web_pushers = {"admin": [self.tablet, self.phone]}

        for trouble in (requests.ConnectionError(), ValueError(), answer(500)):
            with self.subTest(trouble=trouble):
                self.tablet.send.side_effect = [trouble]
                self.client.send_message(make_message())

    def test_it_is_tried_again_without_internet(self) -> None:
        self.phone.send.side_effect = requests.ConnectionError(PHONE)

        error = self.get_error()

        self.assertEqual(error.trouble, Trouble.unreachable)
        self.assertEqual(error.retry_after, 0)

    def test_what_the_service_says(self) -> None:
        for status, text, trouble, detail in (
            (403, "", Trouble.refused, "403"),
            (429, "", Trouble.busy, "429"),
            (503, "", Trouble.broken, "503"),
            (307, "", Trouble.refused, "307"),
            # never an address
            (400, "Bad token phone-secret", Trouble.refused, "400: Bad token ***"),
            (400, f"{PHONE} is wrong", Trouble.refused, "400: *** is wrong"),
        ):
            with self.subTest(status=status, text=text):
                self.phone.send.side_effect = [answer(status, text)]
                error = self.get_error()
                self.assertEqual((error.trouble, error.detail), (trouble, detail))

    def test_a_device_that_is_gone_is_forgotten(self) -> None:
        self.phone.send.side_effect = [answer(410)]

        self.assertEqual(self.get_error().trouble, Trouble.missing)
        self.assertEqual(self.client.expired_subs, {"admin": [PHONE]})
        self.client.cleanup_registrations.assert_called_once()

    def test_unknown_errors_name_no_address(self) -> None:
        self.phone.send.side_effect = RuntimeError(PHONE)

        with self.assertLogs("frigate.comms.webpush", "ERROR") as logs:
            error = self.get_error()

        self.assertEqual(
            (error.trouble, error.detail), (Trouble.broken, "RuntimeError")
        )
        self.assertNotIn("secret", str(logs.output))


class TestPushOnDemand(unittest.TestCase):
    """Without notifications of the cameras, there's no client at first."""

    def make_dispatcher(self, comms: list[Any], make: Any) -> Dispatcher:
        # these would open sockets
        with (
            patch("frigate.comms.dispatcher.CameraActivityManager"),
            patch("frigate.comms.dispatcher.AudioActivityManager"),
        ):
            return Dispatcher(
                MagicMock(cameras={}), MagicMock(), None, {}, comms, make_web_push=make
            )

    def test_is_made_once(self) -> None:
        other, client = MagicMock(), MagicMock()
        make = MagicMock(return_value=client)
        dispatcher = self.make_dispatcher([other], make)
        make.assert_not_called()

        self.assertIs(dispatcher.get_web_push(), client)
        self.assertIs(dispatcher.get_web_push(), client)

        make.assert_called_once()
        client.start.assert_called_once()
        # it learns about new settings and other changes like the others
        self.assertEqual(dispatcher.comms, [other, client])

        dispatcher.stop()
        client.stop.assert_called_once()

    def test_an_existing_one_is_used(self) -> None:
        client, make = MagicMock(spec=WebPushClient), MagicMock()
        dispatcher = self.make_dispatcher([client], make)

        self.assertIs(dispatcher.get_web_push(), client)
        make.assert_not_called()


if __name__ == "__main__":
    unittest.main()
