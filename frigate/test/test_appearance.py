"""Test that people who pass each other keep their names."""

import unittest
from unittest.mock import MagicMock

import numpy as np

from frigate.camera import PTZMetrics
from frigate.config import FrigateConfig
from frigate.track import norfair_tracker
from frigate.track.appearance import get_difference, get_look
from frigate.track.norfair_tracker import NorfairTracker

WIDTH, HEIGHT = 640, 480
RED, BLUE = (90, 90, 220), (90, 220, 90)
SIZE = (40, 100)


class TestAppearance(unittest.TestCase):
    def setUp(self) -> None:
        config = FrigateConfig(
            mqtt={"enabled": False},
            cameras={
                "street": {
                    "ffmpeg": {
                        "inputs": [{"path": "rtsp://10.0.0.1/", "roles": ["detect"]}]
                    },
                    "detect": {"width": WIDTH, "height": HEIGHT, "fps": 5},
                }
            },
        )
        self.tracker = NorfairTracker(config.cameras["street"], PTZMetrics())
        self.tracker.frame_manager = MagicMock()
        self.now = 1000.0

    def draw(self, people, light: float = 1.0) -> np.ndarray:
        """Draw people in clothes of some color, the first ones are further away."""
        frame = np.full((HEIGHT * 3 // 2, WIDTH), 128, np.uint8)
        frame[:HEIGHT] = 110 * light
        colors = frame[HEIGHT:].reshape(2, HEIGHT // 2, WIDTH // 2)

        for x, y, (brightness, u, v) in people:
            right, bottom = x + SIZE[0], y + SIZE[1]
            frame[y:bottom, x:right] = brightness * light
            frame[y + SIZE[1] // 2 : bottom, x:right] = 30 * light
            area = slice(y // 2, bottom // 2), slice(x // 2, right // 2)
            colors[0][area] = u if light == 1 else 128
            colors[1][area] = v if light == 1 else 128

        return frame

    def see(self, *people, light: float = 1.0) -> dict[str, str]:
        """Let the tracker see people, and tell which color each of them has."""
        self.tracker.frame_manager.get.return_value = self.draw(people, light)
        boxes = {(x, y, x + SIZE[0], y + SIZE[1]): color for x, y, color in people}
        self.tracker.match_and_update(
            "frame",
            self.now,
            [
                ("person", 0.8, box, SIZE[0] * SIZE[1], 0.4, (0, 0, WIDTH, HEIGHT))
                for box in boxes
            ],
        )
        self.now += 0.2
        return {
            id: boxes[obj["box"]]
            for id, obj in self.tracker.tracked_objects.items()
            if obj["box"] in boxes
        }

    def test_the_same_clothes_look_the_same(self) -> None:
        looks = [
            get_look(self.draw([(x, 200, color)]), (x, 200, x + 40, 300))
            for x, color in ((100, RED), (300, RED), (300, BLUE))
        ]
        self.assertLess(get_difference(looks[0], looks[1]), 0.05)
        self.assertGreater(get_difference(looks[0], looks[2]), 0.3)

    def test_nothing_is_told_apart_in_the_dark(self) -> None:
        frame = self.draw([(100, 200, RED)], light=0.1)
        self.assertIsNone(get_look(frame, (100, 200, 140, 300)))

    def test_a_box_may_reach_the_edge(self) -> None:
        frame = self.draw([(0, HEIGHT - SIZE[1], RED), (WIDTH - SIZE[0], 0, BLUE)])
        self.assertIsNotNone(get_look(frame, (0, 380, 40, HEIGHT)))
        self.assertIsNotNone(get_look(frame, (600, 0, WIDTH, 100)))

    def meet(self) -> tuple[dict[str, str], dict[str, str]]:
        """Two people meet, stop for a moment while one can't be seen, and turn back."""
        before = {}

        for i in range(12):
            before = self.see((200 + 5 * i, 200, RED), (340 - 5 * i, 200, BLUE))

        for _ in range(3):
            self.see((272, 200, BLUE))

        after = {}

        for i in range(4):
            after = self.see((255 - 5 * i, 200, RED), (285 + 5 * i, 200, BLUE))

        return before, after

    def test_two_who_meet_stay_who_they_are(self) -> None:
        before, after = self.meet()
        self.assertEqual(len(before), 2)
        self.assertEqual(before, after)

    def test_a_picture_that_nobody_looked_at_changes_nothing(self) -> None:
        for _ in range(4):
            self.see((200, 200, RED))

        obj = self.tracker.get_tracker("person").tracked_objects[0]
        look = obj.look
        self.tracker.frame_manager.get.return_value = self.draw([(200, 200, BLUE)])
        self.tracker.update_frame_times("frame", self.now)
        self.assertIs(obj.look, look)

    def test_it_works_without_the_picture(self) -> None:
        self.tracker.frame_manager.get.return_value = None

        for i in range(4):
            self.tracker.match_and_update(
                "frame",
                self.now + i / 5,
                [("person", 0.8, (200, 200, 240, 300), 4000, 0.4, (0, 0, 320, 320))],
            )

        self.assertEqual(len(self.tracker.tracked_objects), 1)

    def test_only_people_are_told_apart(self) -> None:
        self.assertEqual(norfair_tracker.KNOWN_BY_LOOK, {"person"})
