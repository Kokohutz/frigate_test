"""A home with two cameras for the tests of messages."""

import unittest
from datetime import datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import numpy as np

from frigate.config import FrigateConfig
from frigate.messages.findings import Absence, Finding
from frigate.messages.watcher import Watcher

BERLIN = ZoneInfo("Europe/Berlin")

# a wide area in the right half of the picture
RIGHT_HALF = "0.5,0.1,1,0.1,1,0.9,0.5,0.9"
# from the top of the picture to its bottom
MIDDLE = "0.5,0,0.5,1"


def at(text: str, timezone: ZoneInfo = BERLIN) -> float:
    return datetime.fromisoformat(text).replace(tzinfo=timezone).timestamp()


NOON = at("2026-12-23 12:00")


def make_config(**settings: Any) -> FrigateConfig:
    """Make the settings of two cameras, one with a zone on each side."""
    camera = {
        "ffmpeg": {"inputs": [{"path": "rtsp://127.0.0.1/x", "roles": ["detect"]}]},
        "detect": {"enabled": True, "width": 1280, "height": 720, "fps": 5},
    }
    return FrigateConfig(
        mqtt={"enabled": False},
        cameras={
            "front": {
                **camera,
                "zones": {
                    "gate": {"coordinates": RIGHT_HALF},
                    "path": {"coordinates": "0,0.1,0.2,0.1,0.2,0.9,0,0.9"},
                },
            },
            "yard": camera,
        },
        **settings,
    )


def walk(
    *places: tuple[float, float], start: float = NOON, pace: float = 1.0
) -> list[tuple[float, tuple[float, float]]]:
    """Somebody who's at one place after the other, each time so many seconds later."""
    return [(start + i * pace, place) for i, place in enumerate(places)]


def across(
    y: float = 0.5, start: float = NOON
) -> list[tuple[float, tuple[float, float]]]:
    """Somebody who walks from the left to the right in ten seconds."""
    return walk(*[(x / 10, y) for x in range(11)], start=start)


class Clock:
    """The time only goes on when a test says so."""

    def __init__(self, now: float) -> None:
        self.now = now

    def time(self) -> float:
        return self.now

    def monotonic(self) -> float:
        return self.now


class WatcherTest(unittest.TestCase):
    """Watches the cameras while somebody walks around in front of them."""

    def setUp(self) -> None:
        self.start_at(NOON)

    def start_at(self, now: float, watched_until: float | None = None) -> None:
        self.clock = Clock(now)
        self.enterContext(patch("frigate.messages.watcher.time", self.clock))
        self.teller = MagicMock()
        self.teller.is_paused.return_value = False
        self.teller.get_watched.return_value = watched_until
        self.config = make_config()
        self.states = {
            name: SimpleNamespace(
                name=name, newest_frame=np.full(6, i), newest_places={}
            )
            for i, name in enumerate(self.config.cameras)
        }
        self.present: list[Any] = []
        self.watcher = Watcher(lambda: self.config, self.teller)

    def set_rules(self, *rules: dict[str, Any], **settings: Any) -> None:
        self.config = make_config(
            messages={
                "timezone": "Europe/Berlin",
                "rules": [
                    {"name": f"Rule {i}", "picture": False, **rule}
                    for i, rule in enumerate(rules, 1)
                ],
                **settings,
            }
        )
        # so that they are known before anything happens
        self.watcher.next_look = 0
        self.watcher.tick()

    def enter(self, camera: str = "front", label: str = "person", **facts: Any) -> Any:
        """Somebody comes into view, but nobody knows where they go yet."""
        now = self.clock.now
        obj = SimpleNamespace(
            camera=camera,
            obj_data={
                "id": f"{now}-{len(self.present)}",
                "label": label,
                "start_time": now,
                "frame_time": now,
                "box": (1, 2, 3, 4),
                "position_changes": 1,
            },
            path_data=[],
            current_zones=[],
            false_positive=False,
            unusual=None,
            thumbnail_data=None,
            frame_cache={},
            camera_config=self.config.cameras[camera],
        )

        for key, value in facts.items():
            setattr(obj, key, value)

        self.present.append(obj)
        self.states[camera].newest_places[obj.obj_data["id"]] = (now, (1, 2, 3, 4))
        return obj

    def pass_time(self, seconds: float, step: float = 1.0) -> None:
        """Nothing moves, but the cameras go on."""
        end = self.clock.now + seconds

        while self.clock.now < end:
            self.clock.now = min(end, self.clock.now + step)

            for obj in self.present:
                obj.obj_data["frame_time"] = self.clock.now

            for state in self.states.values():
                self.watcher.watch(state, self.clock.now)

            self.watcher.tick()

    def go(self, obj: Any, *places: tuple[float, float], zones: Any = ()) -> None:
        """Somebody goes to one place after the other, each a second later."""
        for place in places:
            self.pass_time(1)
            obj.path_data.append((place, self.clock.now))
            obj.current_zones = list(zones)
            self.watcher.check(self.states[obj.camera], obj)

    def leave(self, obj: Any) -> None:
        obj.obj_data["end_time"] = self.clock.now
        self.watcher.leave(self.states[obj.camera], obj)
        self.present.remove(obj)

    @property
    def told(self) -> list[Finding | Absence]:
        return [call.args[0] for call in self.teller.tell.call_args_list]
