"""Tests for models from the library at work: what they look at, and what comes of it."""

import json
import time
import unittest
from collections.abc import Sequence
from typing import Any
from unittest.mock import patch

import cv2
import numpy as np

from frigate.browser_detection import hub
from frigate.browser_detection.hub import LOOK_HEADER, LibraryModel
from frigate.model_library import camera
from frigate.model_library.camera import LibraryLooks
from frigate.model_library.tracking import LibraryObjects, Look
from frigate.test.test_device_looks import DeviceTest, FakeDevice
from frigate.test.test_model_library import make_config

WHOLE = (0, 0, 1280, 720)
FIRE = (100, 100, 200, 300)
MODEL = LibraryModel("fire", "v1", 0.4, {0: "fire", 2: "smoke"})


def yard() -> Any:
    model = {
        "things": [{"number": 0, "label": "fire"}, {"number": 2, "label": "smoke"}],
        "min_score": 0.4,
    }
    return make_config(models={"fire": model}).cameras["yard"]


class TestTracking(unittest.TestCase):
    def setUp(self) -> None:
        self.objects = LibraryObjects(yard())
        self.now = 1000.0

    def look(
        self,
        *boxes: tuple[int, int, int, int],
        area: tuple[int, int, int, int] = WHOLE,
        detail: float = 0.5,
        label: str = "fire",
        score: float = 0.8,
        model: str = "fire",
    ) -> list[dict[str, Any]]:
        self.now += 1
        self.objects.note(
            model, Look(area, detail, self.now), [(label, score, box) for box in boxes]
        )
        return self.objects.update(self.now, 5)

    def test_believes_it_the_second_time(self) -> None:
        self.assertEqual(self.look(FIRE), [])
        (fire,) = self.look(FIRE)
        self.assertEqual((fire["label"], fire["box"]), ("fire", FIRE))
        self.assertEqual(fire["area"], 100 * 200)
        # it's news
        self.assertEqual(fire["position_changes"], 1)
        (again,) = self.look(FIRE)
        self.assertEqual(again["id"], fire["id"])

    def test_stands_still_or_moves(self) -> None:
        for _ in range(5):
            (fire,) = self.look(FIRE) or [{}]

        self.assertEqual(fire["motionless_count"], 20)
        self.assertTrue(self.objects.is_sure("fire"))
        (moved,) = self.look((150, 100, 250, 300))
        self.assertEqual(moved["id"], fire["id"])
        self.assertEqual((moved["position_changes"], moved["motionless_count"]), (2, 5))
        self.assertFalse(self.objects.is_sure("fire"))

    def test_leaves_after_several_misses(self) -> None:
        self.look(FIRE)
        self.look(FIRE)
        seen = self.now
        self.assertEqual(len(self.look()), 1)
        # it hasn't been seen since then
        self.assertEqual(self.look()[0]["frame_time"], seen)
        self.assertEqual(self.look(), [])

    def test_only_counts_looks_that_would_have_shown_it(self) -> None:
        self.look(FIRE, detail=1.0)
        self.look(FIRE, detail=1.0)

        for _ in range(5):
            # somewhere else, and from too far away
            self.assertEqual(len(self.look(area=(400, 0, 1000, 600), detail=1.0)), 1)
            self.assertEqual(len(self.look(detail=0.5)), 1)
            self.assertEqual(len(self.look(model="other")), 1)

    def test_forgets_what_nobody_can_look_for(self) -> None:
        self.look(FIRE)
        self.look(FIRE)
        self.assertEqual(len(self.objects.update(self.now + 59)), 1)
        self.objects.keep(self.now + 59)
        self.assertEqual(len(self.objects.update(self.now + 100)), 1)
        self.assertEqual(self.objects.update(self.now + 120), [])

    def test_knows_again_what_was_overlooked(self) -> None:
        def appear() -> dict[str, Any]:
            self.look(FIRE)
            return self.look(FIRE)[0]

        self.assertEqual(appear()["position_changes"], 1)

        for _ in range(3):
            self.look()

        # so nobody gets the same news again
        self.assertEqual(appear()["position_changes"], 0)

    def test_leaves_out_what_does_not_count(self) -> None:
        self.objects.camera_config.objects.filters["fire"].min_area = 1000
        self.look((0, 0, 10, 10))
        self.look(FIRE, score=0.3)
        self.look(FIRE, label="unknown")
        self.look((5, 5, 5, 50))
        self.assertEqual(self.objects.tracks, [])

    def test_two_models_that_find_the_same(self) -> None:
        self.look(FIRE)
        self.look(FIRE)
        self.look((102, 100, 202, 300), model="other")
        self.assertEqual(len(self.look((102, 100, 202, 300), model="other")), 1)
        # another thing at the same place is another thing
        self.look(FIRE, label="smoke")
        self.assertEqual(len(self.look(FIRE, label="smoke")), 2)

    def test_label_that_is_not_wanted_anymore(self) -> None:
        self.look(FIRE)
        self.assertEqual(len(self.look(FIRE)), 1)
        self.objects.camera_config.objects.track.remove("fire")
        self.assertEqual(self.objects.update(self.now), [])


class FakeLine:
    """The line to the devices, whose answers are up to the test."""

    def __init__(self) -> None:
        self.library = ["fire"]
        self.library_answers: list[Any] = PopLeft()
        self.asked: list[tuple[str, int, np.ndarray]] = []

    def ask_library(self, model: str, number: int, within: float, jpeg: bytes) -> bool:
        picture = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        self.asked.append((model, number, picture))
        return True


class PopLeft(list):
    """A list that can do the only thing of a deque that's needed."""

    def popleft(self) -> Any:
        return self.pop(0)


class TestSchedule(unittest.TestCase):
    def setUp(self) -> None:
        self.now = 100.0
        patcher = patch.object(camera.time, "monotonic", lambda: self.now)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.line = FakeLine()
        self.looks = LibraryLooks(yard(), self.line)
        self.frame = np.full((1080, 1280), 128, np.uint8)
        # brighter where the fire is
        self.frame[100:300, 100:200] = 250

    def step(
        self, seconds: float = 0.2, busy: Sequence[Any] = (FIRE,)
    ) -> list[dict[str, Any]]:
        self.now += seconds
        return self.looks.update(self.frame, self.now, busy, 1)

    def answer(self, found: Any) -> None:
        model, number, _ = self.line.asked[-1]
        self.line.library_answers.append((model, number, found))

    def test_looks_when_something_moves(self) -> None:
        self.step(busy=())
        self.assertEqual(self.line.asked, [])
        self.step()
        self.assertEqual(len(self.line.asked), 1)
        self.assertEqual(self.line.asked[0][2].shape, (360, 640, 3))

        # waits for the answer, but not forever
        for _ in range(14):
            self.step()

        self.assertEqual(len(self.line.asked), 1)
        self.step()
        self.assertEqual(len(self.line.asked), 2)

    def test_alternates_between_all_of_it_and_close_ups(self) -> None:
        self.step()
        self.answer([])
        self.step(1.0)
        self.answer([["fire", 0.9, [0.5, 0.5, 0.75, 1.0]]])
        # a square around it, with nothing lost
        height, width = self.line.asked[1][2].shape[:2]
        self.assertEqual((height, width), (320, 320))
        self.assertGreater(self.line.asked[1][2].max(), 200)
        # soon, since it's not sure yet
        self.step(0.2)
        self.assertEqual(len(self.line.asked), 2)
        self.step(0.2)
        self.assertEqual(self.line.asked[2][2].shape, (360, 640, 3))
        # places are those in the whole frame
        (track,) = self.looks.objects.tracks
        area = self.looks.asked
        self.assertEqual(len(area), 1)
        left, top, right, bottom = track.data["box"]
        self.assertEqual((right - left, bottom - top), (80, 159))

    def test_finds_things(self) -> None:
        for _ in range(4):
            found = self.step(1.0)
            # a tenth of the width and more than a quarter of the height
            whole = self.line.asked[-1][2].shape[1] == 640
            self.answer([["fire", 0.9, [0.1, 0.1, 0.2, 0.4]]] if whole else None)

        self.assertEqual([track["label"] for track in found], ["fire"])
        self.assertEqual(found[0]["box"], (128, 72, 256, 288))

    def test_rarely_looks_at_what_stands_still(self) -> None:
        self.looks._find_part = lambda boxes: None

        for _ in range(3):
            self.step(1.0)
            self.answer([["fire", 0.9, [0.1, 0.1, 0.2, 0.4]]])

        self.looks.objects.tracks[0].data["motionless_count"] = 100
        self.step(1.0, busy=())
        self.answer(None)
        count = len(self.line.asked)
        self.assertEqual(len(self.step(15, busy=())), 1)
        self.assertEqual(len(self.line.asked), count)
        self.step(6, busy=())
        self.assertEqual(len(self.line.asked), count + 1)

    def test_nobody_there(self) -> None:
        self.line.library = []
        self.assertEqual(self.step(), [])
        self.assertEqual(self.line.asked, [])


class LibraryDevice(FakeDevice):
    """A browser that also runs a model from the library."""

    def __init__(self, *args: Any, **about: Any) -> None:
        self.library_found: list[Any] | None = [["2", 0.8, [0, 0, 0.5, 0.5]]]
        self.names: list[str] = []
        super().__init__(*args, **{"library": True, **about})

    def _work(self) -> None:
        receive = self.socket.receive_bytes

        def receive_usual() -> bytes:
            while True:
                message = receive()
                number, _, _, length = LOOK_HEADER.unpack_from(message)

                if not length:
                    return message

                name = message[LOOK_HEADER.size : LOOK_HEADER.size + length]
                self.names.append(name.decode())
                self.socket.send_text(
                    json.dumps(
                        {
                            "type": "found",
                            "id": number,
                            "took": 40,
                            "objects": self.library_found,
                            "is_unfit": self.library_found is None,
                        }
                    )
                )

        self.socket.receive_bytes = receive_usual
        super()._work()


class TestHub(DeviceTest):
    def setUp(self) -> None:
        self.lent = {"yard": [MODEL]}
        super().setUp()
        self.hub.get_library = lambda name: self.lent.get(name, [])

    def add_library_device(self, **about: Any) -> LibraryDevice:
        device = LibraryDevice(self.client, **about)
        self.addCleanup(device.leave)
        return device

    def is_told(self, *ids: str) -> None:
        self.wait_for(lambda: self.camera.library == list(ids))

    def ask(self, number: int) -> Any:
        self.assertTrue(self.camera.ask_library("fire", number, 2.0, b"jpeg"))
        self.wait_for(lambda: bool(self.camera.library_answers))
        return self.camera.library_answers.popleft()

    def test_cameras_know_which_models_can_be_run(self) -> None:
        self.add_device()
        time.sleep(0.1)
        self.is_told()
        device = self.add_library_device()
        self.is_told("fire")
        self.lent = {}
        self.is_told()
        self.lent = {"yard": [MODEL]}
        self.is_told("fire")
        device.leave()
        self.is_told()

    def test_finds_something(self) -> None:
        device = self.add_library_device()
        self.is_told("fire")
        self.assertEqual(
            self.ask(7), ("fire", 7, [["smoke", 0.8, [0.0, 0.0, 0.5, 0.5]]])
        )
        self.assertEqual(device.names, ["fire@v1"])
        # what nobody has asked for is left out
        device.library_found = [["1", 0.8, [0, 0, 1, 1]]]
        self.assertEqual(self.ask(8), ("fire", 8, []))
        (description,) = self.hub.describe()
        self.assertGreater(description["library_rate"], 0)
        # that says nothing about how quick it's with its usual model
        self.assertEqual((description["answers"], description["work_time"]), (0, None))

    def test_device_that_can_not_run_it(self) -> None:
        device = self.add_library_device()
        self.is_told("fire")
        device.library_found = None
        self.assertEqual(self.ask(1), ("fire", 1, None))
        self.is_told()
        # another version may work
        self.lent = {"yard": [MODEL._replace(version="v2")]}
        self.is_told("fire")

        for unfit in self.hub.devices.values():
            unfit.unfit.clear()

        device.library_found = []
        self.assertEqual(self.ask(2), ("fire", 2, []))

    def test_leaves_time_for_the_usual_model(self) -> None:
        self.add_library_device()
        self.is_told("fire")
        self.ask(1)

        with patch.object(hub, "LIBRARY_SHARE", 0.0):
            self.assertEqual(self.ask(2), ("fire", 2, None))

        self.assertEqual(self.ask(3)[1], 3)

    def test_model_that_is_gone(self) -> None:
        self.add_library_device()
        self.is_told("fire")
        self.lent = {}
        self.assertEqual(self.ask(1), ("fire", 1, None))


if __name__ == "__main__":
    unittest.main()
