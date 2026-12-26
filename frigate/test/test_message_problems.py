"""Tests for telling people when something is wrong with Frigate itself."""

import json
import tempfile
import threading
import time
import unittest
from contextlib import AbstractContextManager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

from peewee import SqliteDatabase

from frigate.config.messages import ChannelEnum
from frigate.messages import problems as problems_module
from frigate.messages.channels import Message
from frigate.messages.problems import NAMES, TEXTS, Problems, tell_problem
from frigate.messages.rules import HOUR, MINUTE
from frigate.messages.state import KnownProblem, State
from frigate.models import Notice, NoticeStats
from frigate.notices.registry import NoticeRegistry
from frigate.notices.types import NOTICE_KINDS, NoticeSeverity
from frigate.stats.emitter import OFFLINE_HOLD_S
from frigate.test.message_home import NOON, make_config

LOCALE = Path(__file__).parents[2] / "web/public/locales/en/views/system.json"


class ProblemsTest(unittest.TestCase):
    def setUp(self) -> None:
        # a file, so that every thread sees the same
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        db = SqliteDatabase(f"{folder.name}/test.db")
        self.addCleanup(db.close)
        self.enterContext(db.bind_ctx([Notice, NoticeStats]))
        db.create_tables([Notice, NoticeStats])

        self.now = NOON
        self.registry = NoticeRegistry()
        self.messenger = MagicMock()
        self.messenger.state = State()
        self.messenger.keep_problems.side_effect = self.keep
        self.messenger.outboxes = {
            channel: SimpleNamespace(problem=None) for channel in ChannelEnum
        }
        self.set()
        self.problems = self.start()

    def start(self) -> Problems:
        return Problems(lambda: self.config, self.registry, self.messenger)

    def set(self, *channels: str, **settings: Any) -> None:
        problems = {"enabled": True, "channels": channels or ["push"], **settings}
        self.config = make_config(messages={"problems": problems})

    def keep(self, problems: dict[str, KnownProblem] | None) -> None:
        self.messenger.state.problems = problems

    def clock(self) -> AbstractContextManager[Any]:
        clock = MagicMock()
        clock.now.return_value.timestamp.return_value = self.now
        return patch("frigate.notices.registry.datetime", clock)

    def happen(self, kind: str, scope: str | None = None, **params: Any) -> None:
        with self.clock():
            self.registry.raise_notice(kind, scope=scope, params=params)

    def look(self, after: float = 0) -> list[Message]:
        """Get the messages that are sent some seconds later."""
        self.now += after
        self.messenger.send.reset_mock()
        self.wait = self.problems.check(self.now)
        return [call.args[0] for call in self.messenger.send.call_args_list]


class TestProblems(ProblemsTest):
    def setUp(self) -> None:
        super().setUp()
        self.assertEqual(self.look(), [])

    def test_a_new_one(self) -> None:
        self.happen("camera_offline", "front", camera="front")

        [message] = self.look(after=3)
        self.assertEqual(message.title, "Front: problem")
        self.assertEqual(
            message.text,
            "This camera is offline. Check its power and its connection.",
        )
        self.assertEqual(
            (message.kind, message.camera, message.cameras, message.page),
            ("problem", "front", ("front",), "/system#health"),
        )
        self.assertEqual(
            message.facts["problems"],
            [
                {
                    "kind": "camera_offline",
                    "about": "front",
                    "text": message.text,
                    "is_solved": False,
                }
            ],
        )
        self.assertEqual(
            self.messenger.send.call_args.args[1],
            self.config.messages.problems.channels,
        )

        # once is enough
        self.assertEqual(self.look(after=5 * HOUR), [])
        self.assertIsNone(self.wait)

    def test_several_at_once(self) -> None:
        self.happen("camera_offline", "front", camera="front")
        self.happen("camera_offline", "yard", camera="yard")
        self.happen("process_killed", "recording", part="recording")

        [message] = self.look()
        self.assertEqual(message.title, "Frigate: 3 problems")
        self.assertCountEqual(
            message.text.split("\n"),
            [
                "Front: This camera is offline. Check its power and its connection.",
                "Yard: This camera is offline. Check its power and its connection.",
                "The system ended the process for recordings, probably because the "
                "server ran out of memory. Frigate started it again.",
            ],
        )
        self.assertIsNone(message.camera)
        # only who may see all of them gets it
        self.assertEqual(message.cameras, ("front", "yard"))

    def test_two_of_the_same_camera(self) -> None:
        self.happen("camera_offline", "yard", camera="yard")
        self.happen("ffmpeg_high_cpu", "yard", cpu=80)

        [message] = self.look()
        self.assertEqual(message.title, "Yard: 2 problems")
        self.assertIn("\nFFmpeg CPU usage is high (80% average).", message.text)

    def test_it_is_solved(self) -> None:
        self.happen("camera_offline", "front", camera="front")
        self.look()
        self.now += 10 * MINUTE - OFFLINE_HOLD_S
        self.registry.resolve("camera_offline", "front")

        [message] = self.look()
        self.assertEqual(message.title, "Front: solved")
        self.assertEqual(
            message.text, "The camera is back. It was offline for 10 minutes."
        )
        self.assertTrue(message.facts["problems"][0]["is_solved"])
        self.assertEqual(self.look(after=HOUR), [])

    def test_others_are_solved(self) -> None:
        self.happen("second_disk_problem")
        self.look()
        self.registry.resolve("second_disk_problem")

        [message] = self.look(after=60)
        self.assertEqual(message.title, "Frigate: solved")
        # it's about all of Frigate
        self.assertEqual(message.cameras, ("front", "yard"))
        self.assertEqual(
            message.text,
            "This is solved: There's a problem with the second disk, so older "
            "recordings stay on the first one.",
        )

    def test_it_comes_and_goes(self) -> None:
        """A bad connection isn't worth a message each time."""
        self.happen("camera_offline", "front", camera="front")
        self.assertEqual(len(self.look()), 1)
        self.registry.resolve("camera_offline", "front")
        self.assertEqual(len(self.look(after=300)), 1)

        for _ in range(3):
            self.now += 300
            self.happen("camera_offline", "front", camera="front")
            self.assertEqual(self.look(after=5), [])
            self.registry.resolve("camera_offline", "front")
            self.assertEqual(self.look(after=300), [])

        # but if it's still gone after an hour, it is
        self.happen("camera_offline", "front", camera="front")
        self.assertEqual(self.look(), [])
        self.assertEqual(self.wait, NOON + HOUR - self.now)
        self.assertEqual(len(self.look(after=self.wait or 0)), 1)

    def test_it_happens_again(self) -> None:
        """Some are never solved, they just happen."""
        self.happen("detector_crashed", "cpu", detector="cpu")
        self.assertEqual(len(self.look()), 1)

        self.now += 600
        self.happen("detector_crashed", "cpu", detector="cpu")
        self.assertEqual(self.look(), [])
        self.assertEqual(self.wait, HOUR - 600)
        self.assertEqual(len(self.look(after=HOUR - 600)), 1)
        self.assertEqual(self.look(after=2 * HOUR), [])

    def test_somebody_has_seen_it(self) -> None:
        self.happen("skipped_detections", "front", pct=10)
        self.happen("skipped_detections", "yard", pct=10)

        with self.clock():
            self.registry.acknowledge("skipped_detections:front")
            self.registry.mute("skipped_detections:yard")

        self.assertEqual(self.look(), [])

        # it's worth a message if it happens again, unless nobody ever wants to know
        self.now += 2 * HOUR
        self.happen("skipped_detections", "front", pct=20)
        self.happen("skipped_detections", "yard", pct=20)
        [message] = self.look()
        self.assertEqual(message.title, "Front: problem")

        self.registry.resolve_kind("skipped_detections")
        [message] = self.look()
        self.assertEqual(message.title, "Front: solved")

    def test_news_that_are_no_problem(self) -> None:
        self.happen("update_available", "1.2", version="1.2")
        self.assertEqual(self.look(), [])

    def test_a_way_that_does_not_work(self) -> None:
        self.set("telegram", "push", "ntfy")
        self.messenger.outboxes[ChannelEnum.ntfy].problem = "something"
        self.happen("messages_not_sent", "telegram", channel="telegram")

        [message] = self.look()
        self.assertEqual(message.text, "Messages can't be sent through Telegram.")
        self.assertEqual(self.messenger.send.call_args.args[1], [ChannelEnum.push])

        # people see that it works again
        self.registry.resolve("messages_not_sent", "telegram")
        self.assertEqual(self.look(after=60), [])

    def test_the_only_way_does_not_work(self) -> None:
        self.happen("messages_not_sent", "push", channel="push")
        self.assertEqual(self.look(), [])

    def test_a_deleted_camera(self) -> None:
        self.happen("camera_offline", "old", camera="old")
        self.look()
        self.registry.resolve_camera("old")
        self.assertEqual(self.look(after=60), [])

    def test_a_restart(self) -> None:
        self.happen("camera_offline", "front", camera="front")
        self.look()
        state = self.messenger.state.model_dump_json()
        self.messenger.state = State.model_validate_json(state)
        self.problems = self.start()
        self.assertEqual(self.look(after=60), [])

        self.registry.resolve("camera_offline", "front")
        self.assertEqual(len(self.look()), 1)

    def test_it_is_switched_off(self) -> None:
        self.happen("camera_offline", "front", camera="front")
        self.look()
        self.set(enabled=False)
        self.registry.resolve("camera_offline", "front")
        self.assertEqual(self.look(), [])
        self.assertIsNone(self.messenger.state.problems)

        self.happen("camera_offline", "yard", camera="yard")
        self.assertEqual(self.look(), [])
        self.set()
        # what's there already isn't news
        self.assertEqual(self.look(), [])
        self.registry.resolve("camera_offline", "yard")
        self.assertEqual(self.look(), [])


class TestFirstTime(ProblemsTest):
    def test_old_problems_are_not_news(self) -> None:
        self.happen("camera_offline", "front", camera="front")
        self.assertEqual(self.look(after=60), [])
        self.assertEqual(self.look(after=2 * HOUR), [])

        self.registry.resolve("camera_offline", "front")
        self.assertEqual(self.look(), [])

        self.happen("camera_offline", "front", camera="front")
        self.assertEqual(len(self.look()), 1)


class TestThread(ProblemsTest):
    def test_problems_are_gathered(self) -> None:
        self.keep({})
        has_looked, have_happened = threading.Event(), threading.Event()
        clock = MagicMock(time=time.time, sleep=lambda _: have_happened.wait(5))
        self.enterContext(patch.object(problems_module, "time", clock))
        check = self.problems.check

        def look(now: float) -> float | None:
            wait = check(now)
            has_looked.set()
            return wait

        self.enterContext(patch.object(self.problems, "check", look))
        self.problems.start()
        self.assertTrue(has_looked.wait(5))

        for camera in ("front", "yard"):
            self.happen("camera_offline", camera, camera=camera)

        have_happened.set()
        end = time.monotonic() + 5

        while not self.messenger.send.called and time.monotonic() < end:
            time.sleep(0.01)

        self.problems.stop()
        self.problems.join(5)
        self.assertFalse(self.problems.is_alive())
        [message] = [call.args[0] for call in self.messenger.send.call_args_list]
        self.assertEqual(message.title, "Frigate: 2 problems")

    def test_an_error_is_not_the_end(self) -> None:
        self.enterContext(patch.object(problems_module, "GATHER", 0))
        self.keep({})
        done: list[int] = []

        def check(now: float) -> None:
            done.append(1)

            if len(done) == 1:
                raise ValueError

        self.enterContext(patch.object(self.problems, "check", check))

        with self.assertLogs("frigate.messages", "ERROR"):
            self.problems.start()
            end = time.monotonic() + 5

            while not done and time.monotonic() < end:
                time.sleep(0.01)

            while len(done) < 2 and time.monotonic() < end:
                self.problems.wake()
                time.sleep(0.01)

        self.problems.stop()
        self.problems.join(5)
        self.assertGreaterEqual(len(done), 2)


class TestTexts(unittest.TestCase):
    def setUp(self) -> None:
        self.web = json.loads(LOCALE.read_text())["health"]["notices"]

    def test_the_web_app_says_the_same(self) -> None:
        kinds = [
            key
            for key, kind in NOTICE_KINDS.items()
            if kind.severity != NoticeSeverity.info
        ]
        shown = self.web["kinds"]
        self.assertEqual(
            TEXTS, {key: shown.get(key) or shown[f"{key}_other"] for key in kinds}
        )

    def test_names(self) -> None:
        self.assertEqual(NAMES["part"], self.web["parts"])
        self.assertEqual(NAMES["channel"], self.web["channels"])
        self.assertEqual(
            set(NAMES["channel"]), {channel.value for channel in ChannelEnum}
        )

    def test_what_is_not_known(self) -> None:
        self.assertEqual(
            tell_problem("process_crashed", {"part": "new_thing"}),
            "The process for new_thing crashed. Frigate started it again.",
        )
        self.assertEqual(tell_problem("new_kind", {}), "New kind.")
        self.assertIn("(? MB)", tell_problem("shm_too_low", {"min": 9}))


if __name__ == "__main__":
    unittest.main()
