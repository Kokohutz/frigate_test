"""Tests for telling phones what could be heard."""

import unittest
from collections import defaultdict
from typing import Any
from unittest.mock import MagicMock

from frigate.comms.webpush import WebPushClient
from frigate.config import FrigateConfig


class TestSounds(unittest.TestCase):
    def setUp(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.client = WebPushClient.__new__(WebPushClient)
        self.client.config = FrigateConfig(
            mqtt={"enabled": False},
            notifications={
                "enabled": True,
                "email": "admin@example.invalid",
                "cooldown": 60,
            },
            cameras={
                name: {
                    "ffmpeg": {
                        "inputs": [
                            {"path": "rtsp://10.0.0.1/video", "roles": ["detect"]}
                        ]
                    },
                    "detect": {"width": 640, "height": 360, "fps": 5},
                }
                for name in ("front_door", "garden")
            },
        )
        self.client.habits = MagicMock()
        self.client.told_alarms = {}
        self.client.last_notification_time = float("-inf")
        self.client.last_camera_notification_time = defaultdict(lambda: float("-inf"))
        self.client.suspended_cameras = {}
        self.client.web_pushers = {"somebody": []}
        self.client.user_cameras = {"somebody": {"front_door", "garden"}}
        self.client.check_registrations = MagicMock()
        self.client.cleanup_registrations = MagicMock()
        self.client.send_push_notification = lambda **what: self.sent.append(what)

    def review(
        self,
        *sounds: str,
        id: str = "1",
        end_time: float | None = None,
        camera: str = "front_door",
        objects: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        return {
            "id": id,
            "camera": camera,
            "start_time": 10.5,
            "end_time": end_time,
            "severity": "alert",
            "thumb_path": "/media/frigate/clips/review/thumb.webp",
            "data": {
                "objects": list(objects),
                "sub_labels": [],
                "zones": [],
                "audio": list(sounds),
                "metadata": None,
            },
        }

    def tell(
        self, kind: str, after: dict[str, Any], before: dict[str, Any] | None = None
    ) -> str | None:
        """Something happens. Returns the title of what is sent."""
        self.sent.clear()
        self.client.send_alert(
            {"type": kind, "before": before or after, "after": after}
        )
        return self.sent[0]["title"] if self.sent else None

    def test_sounds_have_a_name(self) -> None:
        self.assertEqual(
            self.tell("new", self.review("fire_alarm")), "Smoke Alarm detected"
        )

    def test_also_those_that_only_the_server_knows(self) -> None:
        self.assertEqual(
            self.tell("new", self.review("fireworks")), "Fireworks detected"
        )

    def test_what_was_recognized_later_is_told_once(self) -> None:
        review = self.review("shatter", end_time=15.5)
        self.assertIsNone(self.tell("new", review))
        self.assertEqual(self.tell("end", review), "Breaking Glass was detected")

    def test_alarms_dont_wait(self) -> None:
        self.assertIsNotNone(self.tell("new", self.review(objects=("person",))))
        self.assertIsNone(self.tell("new", self.review("bark", id="2")))
        self.assertIsNotNone(self.tell("new", self.review("fire_alarm", id="3")))
        # only once
        self.assertIsNone(self.tell("end", self.review("fire_alarm", id="3")))
        self.assertIsNotNone(self.tell("new", self.review("fire_alarm", id="4")))

    def test_alarm_during_something_else(self) -> None:
        before = self.review(objects=("person",))
        self.assertIsNotNone(self.tell("new", before))
        after = self.review("co_alarm", objects=("person",))
        self.assertEqual(
            self.tell("update", after, before), "CO Alarm, Person detected"
        )
        # nothing has changed
        self.assertIsNone(self.tell("update", after, after))
        both = self.review("co_alarm", "shatter", objects=("person",))
        self.assertIsNotNone(self.tell("update", both, after))

    def test_cameras_dont_matter_to_each_other(self) -> None:
        self.assertIsNotNone(self.tell("new", self.review("fire_alarm")))
        self.assertIsNotNone(
            self.tell("new", self.review("fire_alarm", id="2", camera="garden"))
        )
        self.assertIsNone(self.tell("end", self.review("fire_alarm")))


if __name__ == "__main__":
    unittest.main()
