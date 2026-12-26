"""Tests for sending messages and remembering what became of them."""

import json
import os
import tempfile
import time
import unittest
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import numpy as np
from peewee import SqliteDatabase

from frigate.config.messages import ChannelEnum, ChannelsConfig, MessageRuleConfig
from frigate.messages import messenger as messenger_module
from frigate.messages import outbox
from frigate.messages.channels import Message, NotSent, Trouble
from frigate.messages.findings import Absence, Finding
from frigate.messages.messenger import MOST_KEPT, Messenger, write
from frigate.messages.outbox import DeliveryState
from frigate.messages.picture import Shot
from frigate.messages.state import Entry, State, load, save
from frigate.models import User
from frigate.test.message_home import NOON, make_config
from frigate.util.network import Place

TELEGRAM = {"telegram": {"bot_token": "123:abc", "chat_id": "7"}}
WEBHOOK = {"webhook": {"url": "http://192.168.1.5/hook"}}


class MessengerTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.file = str(self.folder / "messages.json")

        db = SqliteDatabase(":memory:")
        self.addCleanup(db.close)
        self.enterContext(db.bind_ctx([User]))
        db.create_tables([User])

        self.patch("MESSAGES_DIR", str(self.folder / "pictures"))
        # what each message comes to, None means that it's sent
        self.results: list[NotSent | None] = []
        self.sent: list[tuple[ChannelEnum, Message]] = []
        self.patch("send", self.deliver)
        self.raise_notice = self.patch("raise_notice", MagicMock())
        self.resolve_notice = self.patch("resolve_notice", MagicMock())
        self.push = MagicMock()
        self.set(**TELEGRAM, **WEBHOOK)
        self.messenger = self.start()

    def patch(self, name: str, new: Any) -> Any:
        return self.enterContext(patch.object(messenger_module, name, new))

    def set(self, config: dict[str, Any] | None = None, **channels: Any) -> None:
        rule = {"name": "Rule", "channels": ["telegram", "webhook"]}
        self.config = make_config(
            messages={
                "timezone": "Europe/Berlin",
                "rules": [rule],
                "channels": channels,
            },
            **(config or {}),
        )

    def start(self) -> Messenger:
        messenger = Messenger(lambda: self.config, lambda: self.push, self.file)
        self.addCleanup(messenger.stop)
        messenger.start()
        return messenger

    def deliver(
        self,
        session: Any,
        channels: ChannelsConfig,
        channel: ChannelEnum,
        message: Message,
        address: str,
    ) -> None:
        result = self.results.pop(0) if self.results else None

        if result:
            raise result

        self.sent.append((channel, message))

    def add_devices(self, *endpoints: str) -> None:
        """Let somebody get push messages."""
        User.insert(
            username="somebody",
            role="admin",
            password_hash="",
            notification_tokens=[{"endpoint": endpoint} for endpoint in endpoints],
        ).execute()

    def message(self, title: str = "Hello", **facts: Any) -> Message:
        return Message(title, "Somebody is there.", time.time(), **facts)

    def wait(self, is_done: Callable[[], bool]) -> None:
        end = time.monotonic() + 5

        while not is_done():
            self.assertLess(time.monotonic(), end, "that takes too long")
            time.sleep(0.005)

    def wait_for_all(self, messenger: Messenger | None = None) -> None:
        outboxes = (messenger or self.messenger).outboxes.values()
        self.wait(lambda: not any(outbox.letters for outbox in outboxes))

    def states(self, messenger: Messenger | None = None) -> list[list[str]]:
        """What became of each message, the newest first."""
        return [
            [one["state"] for one in message["deliveries"]]
            for message in (messenger or self.messenger).describe()["messages"]
        ]


class TestSending(MessengerTest):
    def test_a_message_goes_each_way_once(self) -> None:
        message = self.message(camera="front", picture=b"a picture", page="/review")
        ways = [ChannelEnum.telegram, ChannelEnum.webhook, ChannelEnum.telegram]
        self.messenger.send(message, ways)
        self.wait_for_all()
        self.wait(lambda: self.states() == [["sent", "sent"]])

        self.assertCountEqual(
            [channel for channel, _ in self.sent],
            [ChannelEnum.telegram, ChannelEnum.webhook],
        )
        self.assertEqual({one.picture for _, one in self.sent}, {b"a picture"})

        [shown] = self.messenger.describe()["messages"]
        self.assertEqual(shown["title"], "Hello")
        self.assertEqual(shown["page"], "/review")
        self.assertEqual(shown["picture"], f"/clips/messages/front/{shown['id']}.jpg")
        picture = self.folder / "pictures" / "front" / f"{shown['id']}.jpg"
        self.assertEqual(picture.read_bytes(), b"a picture")

    def test_the_file_is_private(self) -> None:
        self.messenger.send(self.message(), [ChannelEnum.telegram])
        self.wait_for_all()
        self.assertEqual(os.stat(self.file).st_mode & 0o777, 0o600)

    def test_what_waits_is_sent_after_a_restart(self) -> None:
        self.results = [NotSent(Trouble.unreachable, retry_after=0)]
        self.messenger.send(
            self.message("a", camera="front", picture=b"a picture"),
            [ChannelEnum.telegram],
        )
        self.wait(lambda: not self.results)
        self.messenger.send(self.message("b"), [ChannelEnum.webhook])
        self.wait(lambda: self.states() == [["sent"], ["waiting"]])
        self.messenger.stop()
        self.assertEqual([one.title for _, one in self.sent], ["b"])

        again = self.start()
        self.wait_for_all(again)
        self.wait(lambda: self.states(again) == [["sent"], ["sent"]])
        self.assertEqual([one.title for _, one in self.sent], ["b", "a"])
        self.assertEqual(self.sent[1][1].picture, b"a picture")
        status = again.describe()["channels"]
        self.assertAlmostEqual(status["webhook"]["last_sent"], time.time(), delta=5)

    def test_an_old_one_is_not_sent_after_a_restart(self) -> None:
        self.results = [NotSent(Trouble.unreachable, retry_after=0)]
        self.messenger.send(self.message(), [ChannelEnum.telegram])
        self.wait(lambda: not self.results)
        self.messenger.stop()

        state = load(self.file)
        state.entries[0].deliveries[0].since -= outbox.TOO_OLD
        save(self.file, state)

        again = self.start()
        self.wait_for_all(again)
        self.assertEqual(self.states(again), [["failed"]])
        self.assertEqual(self.sent, [])

    def test_only_the_last_ones_are_kept(self) -> None:
        for i in range(MOST_KEPT + 2):
            self.messenger.send(
                self.message(str(i), camera="yard", picture=b"x"), [ChannelEnum.webhook]
            )

        self.wait_for_all()
        kept = self.messenger.describe()["messages"]
        self.assertEqual(
            [one["title"] for one in kept],
            [str(i) for i in reversed(range(2, MOST_KEPT + 2))],
        )
        pictures = self.folder / "pictures" / "yard"
        self.assertCountEqual(
            [file.stem for file in pictures.iterdir()], [one["id"] for one in kept]
        )
        self.assertEqual(len(self.sent), MOST_KEPT + 2)

        # and what was forgotten to remove goes at the next start
        (pictures / "old.jpg").write_bytes(b"x")
        self.messenger.stop()
        self.start()
        self.assertEqual(len(list(pictures.iterdir())), MOST_KEPT)

    def test_a_picture_that_cannot_be_kept(self) -> None:
        """The message is sent all the same."""
        (self.folder / "pictures").write_text("not a folder")

        with self.assertLogs("frigate.messages", "ERROR"):
            self.messenger.send(
                self.message(camera="front", picture=b"x"), [ChannelEnum.webhook]
            )

        self.wait_for_all()
        self.assertEqual(self.sent[0][1].picture, b"x")
        self.assertEqual(self.messenger.describe()["messages"][0]["picture"], "")

    def test_the_camera_is_gone(self) -> None:
        self.messenger.send(
            self.message(camera="old", picture=b"x"), [ChannelEnum.webhook]
        )
        self.assertEqual(self.messenger.describe()["messages"][0]["picture"], "")

    def test_local_mode(self) -> None:
        self.set(
            {"local_mode": True, "notifications": {"email": "test@example.invalid"}},
            **TELEGRAM,
            **WEBHOOK,
            ntfy={"url": "http://93.184.216.34/topic"},
        )

        with self.assertLogs("frigate.messages", "WARNING"):
            self.messenger.send(
                self.message(),
                [
                    ChannelEnum.webhook,
                    ChannelEnum.push,
                    ChannelEnum.telegram,
                    ChannelEnum.ntfy,
                ],
            )
            self.wait_for_all()

        self.assertEqual([one for one, _ in self.sent], [ChannelEnum.webhook])
        # nobody on the way can read these
        self.push.send_message.assert_called_once()
        deliveries = self.messenger.describe()["messages"][0]["deliveries"]
        self.assertEqual(
            [(one["channel"], one["trouble"]) for one in deliveries],
            [
                ("webhook", None),
                ("push", None),
                ("telegram", "offline"),
                ("ntfy", "offline"),
            ],
        )
        # that's what somebody wanted
        self.raise_notice.assert_not_called()
        self.assertIsNone(self.messenger.describe()["channels"]["telegram"]["problem"])

    def test_which_ones_local_mode_blocks(self) -> None:
        def blocked() -> list[str]:
            channels = self.messenger.describe()["channels"]
            return [name for name, one in channels.items() if one["is_blocked"]]

        ntfy = {"url": "http://93.184.216.34", "topic": "home"}
        self.set(**TELEGRAM, **WEBHOOK, ntfy=ntfy)
        self.assertEqual(blocked(), [])

        # before anything is sent, and only what's set up
        self.set({"local_mode": True}, **TELEGRAM, **WEBHOOK, ntfy=ntfy)
        self.assertEqual(blocked(), ["telegram", "ntfy"])

        self.set({"local_mode": True}, ntfy={"url": "http://93.184.216.34"})
        self.assertEqual(blocked(), [])

        # it could be anywhere
        self.patch("find_place", lambda _: Place.unknown)
        self.set({"local_mode": True}, **WEBHOOK)
        self.assertEqual(blocked(), ["webhook"])

    def test_push_is_private_wherever_the_webhook_is(self) -> None:
        self.add_devices("a")
        self.set(
            {"local_mode": True, "notifications": {"email": "test@example.invalid"}},
            webhook={"url": "http://93.184.216.34/hook"},
        )
        channels = self.messenger.describe()["channels"]
        self.assertTrue(channels["webhook"]["is_blocked"])
        self.assertTrue(channels["push"]["is_ready"])
        self.assertFalse(channels["push"]["is_blocked"])

        self.messenger.send(self.message(), [ChannelEnum.push])
        self.wait_for_all()
        self.push.send_message.assert_called_once()

    def test_push(self) -> None:
        with self.assertLogs("frigate.messages", "WARNING"):
            self.messenger.send(self.message(), [ChannelEnum.push])
            self.wait_for_all()

        self.assertEqual(self.states(), [["failed"]])
        self.push.send_message.assert_not_called()

        self.set({"notifications": {"email": "test@example.invalid"}})
        self.messenger.send(self.message("b"), [ChannelEnum.push])
        self.wait_for_all()
        self.assertEqual(self.push.send_message.call_args.args[0].title, "b")
        self.assertFalse(self.messenger.is_ready(ChannelEnum.push))

        self.add_devices("a", "b")
        self.assertTrue(self.messenger.is_ready(ChannelEnum.push))
        self.assertEqual(self.messenger.describe()["devices"], 2)


class TestNotices(MessengerTest):
    def setUp(self) -> None:
        super().setUp()
        self.enterContext(patch.object(outbox, "PAUSES", (0.01,)))
        # what's shown now
        self.notices: set[str] = set()
        self.raise_notice.side_effect = lambda _, scope, params: self.notices.add(scope)
        self.resolve_notice.side_effect = lambda _, scope: self.notices.discard(scope)

    def send(self, *results: NotSent | None) -> None:
        self.results = list(results)
        self.messenger.send(self.message(), [ChannelEnum.telegram])
        self.wait_for_all()

    def test_somebody_has_to_do_something(self) -> None:
        with self.assertLogs("frigate.messages", "WARNING"):
            self.send(NotSent(Trouble.refused, "401: Unauthorized"))

        self.wait(lambda: self.notices == {"telegram"})
        problem = self.messenger.describe()["channels"]["telegram"]["problem"]
        self.assertEqual(
            (problem["trouble"], problem["detail"], problem["is_final"]),
            ("refused", "401: Unauthorized", True),
        )

        self.send(None)
        self.wait(lambda: not self.notices)
        self.assertIsNone(self.messenger.describe()["channels"]["telegram"]["problem"])

    def test_it_may_solve_itself(self) -> None:
        unreachable = NotSent(Trouble.unreachable, retry_after=0)

        with self.assertLogs("frigate.messages", "WARNING"):
            self.send(unreachable, unreachable, None)
            self.assertEqual(self.sent[-1][0], ChannelEnum.telegram)
            self.raise_notice.assert_not_called()

            # but not if it takes this long
            self.enterContext(patch.object(messenger_module, "LONG_TROUBLE", 0))
            self.send(unreachable, unreachable, None)

        self.raise_notice.assert_called()
        self.wait(lambda: not self.notices)

    def test_nobody_uses_it_any_more(self) -> None:
        with self.assertLogs("frigate.messages", "WARNING"):
            self.send(NotSent(Trouble.refused))

        self.wait(lambda: self.notices == {"telegram"})
        self.messenger.wake()
        self.assertEqual(self.notices, {"telegram"})

        self.config = make_config(messages={"channels": TELEGRAM})
        self.messenger.wake()
        self.assertEqual(self.notices, set())
        self.assertIsNone(self.messenger.describe()["channels"]["telegram"]["problem"])

        # the assistants use it as well
        with self.assertLogs("frigate.messages", "WARNING"):
            self.send(NotSent(Trouble.refused))

        self.wait(lambda: self.notices == {"telegram"})
        self.config = make_config(
            messages={"channels": TELEGRAM},
            assistants={"enabled": True, "channels": ["telegram"]},
        )
        self.messenger.wake()
        self.assertEqual(self.notices, {"telegram"})

    def test_one_from_before_the_restart(self) -> None:
        """A notice outlives a restart, but nothing else knows of it."""
        self.notices = {"telegram", "webhook"}
        self.messenger.stop()
        self.set(**TELEGRAM)
        self.config.messages.rules[0].channels = [ChannelEnum.telegram]
        self.messenger = self.start()
        self.assertEqual(self.notices, {"telegram"})

        self.send(None)
        self.wait(lambda: not self.notices)

    def test_it_goes_on_once_the_settings_are_right(self) -> None:
        self.enterContext(patch.object(outbox, "PAUSES", (1000,)))
        self.results = [NotSent(Trouble.unreachable, retry_after=0)]

        with self.assertLogs("frigate.messages", "WARNING"):
            self.messenger.send(self.message(), [ChannelEnum.telegram])
            self.wait(lambda: self.messenger.outboxes[ChannelEnum.telegram].problem)

        self.assertEqual(self.sent, [])
        self.messenger.wake()
        self.wait_for_all()
        self.assertEqual(len(self.sent), 1)


class TestTryingOut(MessengerTest):
    def test_settings_that_are_not_saved(self) -> None:
        send = self.patch("send", MagicMock())
        channels = ChannelsConfig(telegram={"bot_token": "new", "chat_id": "8"})
        message = self.message()
        self.messenger.try_out(channels, ChannelEnum.telegram, message)

        self.assertEqual(
            send.call_args.args[1:4], (channels, ChannelEnum.telegram, message)
        )
        # it isn't one of the messages that people want to look at again
        self.assertEqual(self.messenger.describe()["messages"], [])

    def test_it_does_not_work(self) -> None:
        self.results = [NotSent(Trouble.refused, "401")]

        with self.assertRaises(NotSent):
            self.messenger.try_out(
                self.config.messages.channels, ChannelEnum.telegram, self.message()
            )

        self.raise_notice.assert_not_called()

    def test_the_others_follow(self) -> None:
        """If a test works, what's waiting doesn't have to wait any longer."""
        self.results = [NotSent(Trouble.unreachable, retry_after=0)]

        with self.assertLogs("frigate.messages", "WARNING"):
            self.messenger.send(self.message("a"), [ChannelEnum.telegram])
            self.wait(lambda: self.messenger.outboxes[ChannelEnum.telegram].problem)

        self.messenger.try_out(
            self.config.messages.channels, ChannelEnum.telegram, self.message("test")
        )
        self.wait_for_all()
        self.assertEqual([one.title for _, one in self.sent], ["test", "a"])

    def test_browsers_get_the_picture_from_here(self) -> None:
        self.set({"notifications": {"email": "test@example.invalid"}})

        def send(**facts: Any) -> str:
            message = replace(self.message(**facts), time=NOON)
            channels = self.config.messages.channels
            self.messenger.try_out(channels, ChannelEnum.push, message)
            return self.push.send_message.call_args.args[0].picture_path

        self.assertEqual(send(), "")
        self.assertEqual(
            send(camera="front", picture=b"x"),
            f"/clips/messages/front/test.jpg?{NOON:.0f}",
        )


class TestFindings(MessengerTest):
    def finding(self, **facts: Any) -> Finding:
        [rule] = self.config.messages.rules
        return Finding(rule, "front", "1", "person", None, None, NOON, **facts)

    def test_they_are_told(self) -> None:
        frame = np.full((1080, 1280), 128, np.uint8)
        shot = Shot(frame, (100, 100, 200, 300))
        self.messenger.tell(self.finding(shot=shot))
        self.wait(lambda: len(self.sent) == 2)

        message = self.sent[0][1]
        self.assertEqual(
            (message.title, message.text, message.time),
            ("Rule", "Person at Front, 12:00", NOON),
        )
        assert message.picture is not None
        self.assertTrue(message.picture.startswith(b"\xff\xd8"))
        self.assertEqual(message.page, f"/moment?camera=front&time={NOON:.0f}&id=1")

    def test_one_that_does_not_work_is_not_the_end(self) -> None:
        with (
            patch.object(messenger_module, "write", side_effect=ValueError),
            self.assertLogs("frigate.messages", "ERROR"),
        ):
            self.messenger.tell(self.finding())
            self.messenger.writer.submit(lambda: None).result(5)

        self.messenger.tell(self.finding())
        self.wait(lambda: len(self.sent) == 2)

    def test_what_was_found_right_before_the_end(self) -> None:
        """It may only be sent after the next start, but it isn't lost."""
        for _ in range(20):
            self.messenger.tell(self.finding())

        self.messenger.stop()
        again = self.start()
        self.wait_for_all(again)
        self.assertEqual(self.states(again), [["sent", "sent"]] * 20)
        self.assertEqual(len(self.sent), 40)

    def test_there_are_none_after_the_end(self) -> None:
        self.messenger.stop()
        self.messenger.tell(self.finding())
        self.assertEqual(self.sent, [])

    def test_what_programs_get(self) -> None:
        finding = self.finding(
            zones=("gate",), unusual={"reason": "time", "days": 3, "seen": 0}, more=2
        )
        self.assertEqual(
            dict(write(self.config, finding).facts),
            {
                "rule": "Rule",
                "object_id": "1",
                "label": "person",
                "name": None,
                "plate": None,
                "zones": ["gate"],
                "unusual": "time",
                "more": 2,
            },
        )

    def test_nobody(self) -> None:
        def tell(*cameras: str) -> Message:
            rule = MessageRuleConfig(
                name="Nobody", nobody=True, start="06:00", end="10:00", cameras=cameras
            )
            return write(self.config, Absence(rule, NOON - 100, NOON))

        one = tell("yard", "old")
        self.assertEqual((one.camera, one.cameras), ("yard", ("yard",)))
        self.assertEqual(one.page, f"/moment?camera=yard&time={NOON - 100:.0f}")
        self.assertEqual(one.time, NOON)

        both = tell()
        self.assertEqual((both.camera, both.cameras), (None, ("front", "yard")))
        self.assertEqual(both.page, "/review")


class TestPause(MessengerTest):
    def test_until_somebody_goes_on(self) -> None:
        self.assertFalse(self.messenger.is_paused())
        self.messenger.pause(True)
        self.assertTrue(self.messenger.is_paused())
        self.assertTrue(self.start().is_paused())

        self.messenger.pause(False, time.time() + 100)
        self.assertFalse(self.messenger.is_paused())
        self.assertIsNone(self.messenger.describe()["paused_until"])

    def test_for_a_while(self) -> None:
        self.messenger.pause(True, time.time() + 100)
        self.assertTrue(self.messenger.describe()["is_paused"])

        self.messenger.pause(True, time.time() - 1)
        self.assertFalse(self.messenger.describe()["is_paused"])


class TestState(MessengerTest):
    def test_until_when_the_cameras_were_watched(self) -> None:
        """That's only of interest if a rule asks for it."""
        self.messenger.stop()
        again = self.start()
        self.assertIsNone(again.get_watched())

        again.set_watched(NOON)
        self.assertEqual(self.start().get_watched(), NOON)

        again.stop()
        self.assertAlmostEqual(self.start().get_watched() or 0, time.time(), delta=5)

    def test_everything_comes_back(self) -> None:
        self.messenger.send(
            self.message(facts={"a": [1, None]}, cameras=("front",)),
            [ChannelEnum.webhook],
        )
        self.wait(lambda: self.states() == [["sent"]])
        self.messenger.keep_problems({})
        state = self.messenger.state
        self.assertEqual(load(self.file), state)
        self.assertIsInstance(state.entries[0], Entry)
        self.assertEqual(state.entries[0].deliveries[0].state, DeliveryState.sent)

    def test_a_damaged_file(self) -> None:
        for text in ("", "{", "[]", json.dumps({"entries": [{"id": "x"}]}), "\0" * 9):
            with self.subTest(text), self.assertLogs("frigate.messages", "WARNING"):
                Path(self.file).write_text(text)
                self.assertEqual(load(self.file), State())

    def test_it_cannot_be_written(self) -> None:
        with self.assertLogs("frigate.messages", "ERROR"):
            save(str(self.folder / "missing" / "x.json"), State())


if __name__ == "__main__":
    unittest.main()
