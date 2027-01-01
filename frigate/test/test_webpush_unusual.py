"""Tests for telling phones what's unusual, and only about that if they like."""

import unittest
from collections import defaultdict
from typing import Any
from unittest.mock import MagicMock

from frigate.comms.webpush import WebPushClient
from frigate.config import FrigateConfig

UNUSUAL = {
    "id": "1",
    "label": "person",
    "reason": "time",
    "time": 5.0,
    "days": 28,
    "seen": 0,
    "usual": None,
}


class TestUnusual(unittest.TestCase):
    def setUp(self) -> None:
        self.known = {"person", "car"}
        self.sent: list[dict[str, Any]] = []
        self.client = self.make_client(only_unusual=True)

    def make_client(self, **notifications: Any) -> WebPushClient:
        client = WebPushClient.__new__(WebPushClient)
        client.config = FrigateConfig(
            mqtt={"enabled": False},
            notifications={"enabled": True, "email": "admin@example.invalid"},
            cameras={
                "front_door": {
                    "ffmpeg": {
                        "inputs": [
                            {"path": "rtsp://10.0.0.1/video", "roles": ["detect"]}
                        ]
                    },
                    "detect": {"width": 640, "height": 360, "fps": 5},
                    "objects": {"track": ["person", "car", "cat"]},
                    "notifications": {"enabled": True, **notifications},
                }
            },
        )
        client.habits = MagicMock(can_tell=lambda camera, kind, now: kind in self.known)
        client.told_alarms = {}
        client.last_notification_time = 0
        client.last_camera_notification_time = defaultdict(float)
        client.web_pushers = {"somebody": []}
        client.user_cameras = {"somebody": {"front_door"}}
        client.check_registrations = MagicMock()
        client.cleanup_registrations = MagicMock()
        client.send_push_notification = lambda **what: self.sent.append(what)
        return client

    def review(self, *unusual: dict[str, Any], **data: Any) -> dict[str, Any]:
        return {
            "id": "review",
            "camera": "front_door",
            "severity": "alert",
            "thumb_path": "/media/frigate/clips/review/thumb.webp",
            "data": {
                "objects": ["person"],
                "sub_labels": [],
                "zones": [],
                "audio": [],
                "unusual": list(unusual),
                "metadata": None,
                **data,
            },
        }

    def tell(
        self,
        after: dict[str, Any],
        before: dict[str, Any] | None = None,
        state: str | None = None,
    ) -> str | None:
        """Something happens. Returns the message that is sent."""
        self.sent.clear()
        self.client.send_alert(
            {
                "type": state or ("update" if before else "new"),
                "before": before or after,
                "after": after,
            }
        )
        return self.sent[0]["message"] if self.sent else None

    def test_says_what_is_unusual(self) -> None:
        self.client = self.make_client()

        self.assertEqual(self.tell(self.review()), "Detected on Front Door")
        self.assertEqual(
            self.tell(self.review(UNUSUAL)),
            "Detected on Front Door. There's hardly ever a person here at this time",
        )
        summary = {"title": "A visitor", "shortSummary": "Somebody rings the bell."}
        self.assertEqual(
            self.tell(self.review(UNUSUAL, metadata=summary), state="genai"),
            "Somebody rings the bell. There's hardly ever a person here at this time",
        )

    def test_only_tells_what_is_unusual(self) -> None:
        self.assertIsNone(self.tell(self.review()))
        self.assertIsNone(self.tell(self.review(), state="end"))
        self.assertIsNotNone(self.tell(self.review(UNUSUAL)))
        self.assertIsNotNone(self.tell(self.review(UNUSUAL), state="end"))

    def test_is_found_out_later(self) -> None:
        found = self.review(UNUSUAL)

        self.assertIsNotNone(self.tell(found, before=self.review()))
        # only once
        self.assertIsNone(self.tell(found, before=found))
        # not when somebody is recognized
        self.assertIsNone(self.tell(self.review(), before=found))

        self.client = self.make_client()
        self.assertIsNotNone(self.tell(found, before=self.review()))
        self.assertIsNone(self.tell(self.review(), before=found))

    def test_tells_everything_until_it_knows_enough(self) -> None:
        self.known.clear()
        self.assertIsNotNone(self.tell(self.review()))

        self.known.add("person")
        self.assertIsNone(self.tell(self.review()))
        self.assertIsNotNone(self.tell(self.review(objects=["person", "cat"])))

    def test_knows_nothing_about_sounds(self) -> None:
        self.assertIsNotNone(
            self.tell(self.review(objects=[], audio=["glass_breaking"]))
        )

    def test_somebody_with_a_name(self) -> None:
        self.assertIsNone(
            self.tell(self.review(objects=["person-verified"], sub_labels=["Sam"]))
        )

    def test_a_car_with_a_logo(self) -> None:
        self.assertIsNone(self.tell(self.review(objects=["amazon"])))

        self.known.remove("car")
        self.assertIsNotNone(self.tell(self.review(objects=["amazon"])))

    def test_a_review_item_from_an_older_version(self) -> None:
        after = self.review()
        del after["data"]["unusual"]

        self.assertIsNone(self.tell(after))
        self.client = self.make_client()
        self.assertEqual(self.tell(after), "Detected on Front Door")
        self.assertIsNone(self.tell(after, before=after))


if __name__ == "__main__":
    unittest.main()
