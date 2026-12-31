"""Tests for the line between cameras and the devices that show the UI."""

import asyncio
import base64
import contextlib
import json
import os
import tempfile
import threading
import time
import unittest
from collections.abc import AsyncIterator, Callable
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import anyio
import cv2
import numpy as np
from starlette.applications import Starlette
from starlette.routing import WebSocketRoute
from starlette.testclient import TestClient
from starlette.websockets import WebSocket, WebSocketDisconnect

from frigate.browser_detection import hub, looks
from frigate.browser_detection.clock import HEIGHT, WIDTH
from frigate.browser_detection.hub import LOOK_HEADER, Device, DeviceHub, Hello
from frigate.browser_detection.looks import (
    DeviceLooks,
    LookState,
    SeenObject,
    TrackedLooks,
)
from frigate.config.browser_detection import DEFAULT_ORDER, DetectionSourceEnum
from frigate.detectors.detector_config import PixelFormatEnum

REGION = (100, 50, 420, 370)
LABELS = {"person", "car"}

# what a device finds, and the same as the server's detector puts it
FOUND = ["person", 0.9, [0.1, 0.2, 0.3, 0.6]]
DETECTION = ("person", 0.9, (0.2, 0.1, 0.6, 0.3))
# what it follows in the live view without being sure of it
PERSON = [7, "person", 0.8, [0.1, 0.2, 0.3, 0.6], True, False]


def picture(color: tuple[int, int, int] = (200, 40, 40)) -> np.ndarray:
    return np.full((1, 192, 160, 3), color, np.uint8)


def tracked(camera: str, looks: list[Any] | None = None) -> dict[str, Any]:
    """What a device sends about the live view of a camera."""
    return {
        "type": "tracked",
        "camera": camera,
        "stream": 3,
        "looks": [[1.5, [PERSON]]] if looks is None else looks,
    }


class FakeDevice:
    """A browser that answers every picture the same way."""

    def __init__(
        self,
        client: TestClient,
        found: list[Any] | None = None,
        kind: str = "cpu",
        delay: float = 0.0,
        batch: int = 1,
        **about: Any,
    ) -> None:
        self.found = [FOUND] if found is None else found
        self.delay = delay
        # how many pictures to wait for before answering, the last one first
        self.batch = batch
        self.pictures: list[bytes] = []
        # what else it was told
        self.messages: list[dict[str, Any]] = []
        self.close_code: int | None = None
        self.has_left = False
        self.session = client.websocket_connect("/work")
        self.socket = self.session.__enter__()
        self.socket.send_json({"type": "hello", "kind": kind, **about})
        self.thread = threading.Thread(target=self._work, daemon=True)
        self.thread.start()

    def receive_question(self) -> bytes:
        """Wait for the next picture, and remember what else it's told meanwhile."""
        while True:
            received = self.socket.receive()

            if received["type"] == "websocket.close":
                raise WebSocketDisconnect(received["code"])

            if received.get("text") is None:
                return received["bytes"]

            self.messages.append(json.loads(received["text"]))

    def _work(self) -> None:
        numbers: list[int] = []

        try:
            while True:
                message = self.receive_question()
                self.pictures.append(message[LOOK_HEADER.size :])
                numbers.append(LOOK_HEADER.unpack_from(message)[0])

                if len(numbers) < self.batch:
                    continue

                time.sleep(self.delay)

                while numbers:
                    self.answer(numbers.pop())
        except WebSocketDisconnect as e:
            self.close_code = e.code
        except (anyio.EndOfStream, anyio.ClosedResourceError):
            # it has left itself
            pass

    def answer(self, number: int, took: float = 5.0) -> None:
        self.socket.send_json(
            {"type": "found", "id": number, "took": took, "objects": self.found}
        )

    def leave(self) -> None:
        if not self.has_left:
            self.has_left = True
            self.session.__exit__(None, None, None)
            self.thread.join(5)


class DeviceTest(unittest.TestCase):
    """Runs a hub like the API does, with a camera at the other end."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        address = f"ipc://{os.path.join(directory.name, 'looks')}"
        self.replace(looks, "HUB_SOCKET", address)
        self.replace(hub, "REFRESH_INTERVAL", 0.02)
        # computers that run tests can be slow
        self.replace(looks, "MAX_WAIT", 5.0)
        self.replace(looks, "MAX_CREDIT", 5.0)
        self.replace(looks, "WAIT_SHARE", 1000.0)

        self.is_enabled = True
        self.order = list(DEFAULT_ORDER)
        self.hub = DeviceHub(lambda: self.is_enabled, get_order=lambda: self.order)
        self.client = self.start_hub()
        self.camera = self.add_camera("yard")

    def replace(self, module: Any, name: str, value: Any) -> None:
        patcher = patch.object(module, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def start_hub(self) -> TestClient:
        @contextlib.asynccontextmanager
        async def lifespan(_: Starlette) -> AsyncIterator[None]:
            task = asyncio.create_task(self.hub.run())
            yield
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

        async def work(websocket: WebSocket) -> None:
            await self.hub.serve(websocket, "me")

        client = TestClient(
            Starlette(routes=[WebSocketRoute("/work", work)], lifespan=lifespan)
        )
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        return client

    def add_camera(
        self, name: str, models: dict[str, set[str]] | None = None
    ) -> DeviceLooks:
        camera = DeviceLooks(name, PixelFormatEnum.rgb, models or {"cpu": LABELS})
        self.addCleanup(camera.close)
        camera.set_labels({"person"})
        return camera

    def add_device(self, **about: Any) -> FakeDevice:
        device = FakeDevice(self.client, **about)
        self.addCleanup(device.leave)
        return device

    def wait_for(
        self, condition: Callable[[], bool], camera: DeviceLooks | None = None
    ) -> None:
        end = time.monotonic() + 10
        camera = camera or self.camera

        while not condition():
            self.assertLess(time.monotonic(), end, "This takes too long")
            camera.reports.extend(camera.take_reports())
            time.sleep(0.005)

    def make_ready(self, camera: DeviceLooks | None = None) -> None:
        """Let the camera know that the devices are quick."""
        camera = camera or self.camera

        def is_ready() -> bool:
            for device in list(self.hub.devices.values()):
                self.measure(device)

            return camera.state == LookState.ready

        self.wait_for(is_ready, camera)

    def measure(self, device: Device) -> None:
        while not device.is_measured:
            device.answer_times.append(0.01)

    def look(self, count: int = 1, min_score: float = 0.4) -> dict[int, Any]:
        return dict(self.camera.look([picture()] * count, min_score))

    def only_device(self) -> Device:
        (device,) = self.hub.devices.values()
        return device


class TestLooks(DeviceTest):
    def test_without_devices_the_own_detector_looks(self) -> None:
        self.assertEqual(self.look(2), {0: None, 1: None})
        self.assertEqual(self.camera.state, LookState.none)

    def test_device_looks_instead_once_it_is_measured(self) -> None:
        self.add_device()
        self.wait_for(lambda: self.camera.state == LookState.trial)
        self.assertEqual(self.look(), {0: None})

        def is_ready() -> bool:
            # there may be nothing to compare
            self.camera.check_at = 0.0
            self.camera.check(picture(), REGION, [])
            return self.camera.state == LookState.ready

        self.wait_for(is_ready)
        self.assertEqual(self.look(), {0: [DETECTION]})

    def test_objects_come_in_order_and_only_if_they_are_sure_enough(self) -> None:
        box = [0.1, 0.2, 0.3, 0.6]
        self.add_device(
            found=[["car", 0.5, box], ["person", 0.8, box], ["car", 0.3, box]]
        )
        self.make_ready()

        found = self.look(min_score=0.4)[0]

        self.assertEqual([(d[0], d[1]) for d in found], [("person", 0.8), ("car", 0.5)])

    def test_device_gets_the_picture_as_it_is(self) -> None:
        for pixel_format, color in (
            (PixelFormatEnum.rgb, (200, 40, 40)),
            (PixelFormatEnum.bgr, (40, 40, 200)),
            (PixelFormatEnum.yuv, (91, 104, 198)),
        ):
            with self.subTest(pixel_format=pixel_format):
                self.camera.pixel_format = pixel_format
                image = cv2.imdecode(
                    np.frombuffer(self.camera._encode(picture(color)), np.uint8),
                    cv2.IMREAD_COLOR,
                )

                self.assertEqual(image.shape, (192, 160, 3))
                np.testing.assert_allclose(image.mean((0, 1)), (40, 40, 200), atol=8)

    def test_asks_for_all_looks_of_a_frame_at_once(self) -> None:
        # answers none before it has all of them
        device = self.add_device(batch=3)
        self.make_ready()

        self.assertEqual(self.look(3), {0: [DETECTION], 1: [DETECTION], 2: [DETECTION]})
        self.assertEqual(len(device.pictures), 3)

    def test_own_detector_starts_before_the_answers_are_there(self) -> None:
        self.add_device()
        self.make_ready()
        self.camera.check_every = 3

        order = [index for index, _ in self.camera.look([picture()] * 3, 0.4)]

        # the third is the one to compare
        self.assertEqual(order, [2, 0, 1])

    def test_devices_that_do_not_know_the_labels_stay_out(self) -> None:
        self.add_device()
        self.make_ready()

        self.camera.set_labels({"person", "bear"})

        self.wait_for(lambda: self.camera.state != LookState.ready)
        self.assertEqual(self.look(), {0: None})

    def test_device_of_another_kind_stays_out(self) -> None:
        camera = self.add_camera("street", {"gpu": LABELS})
        self.add_device(kind="cpu")
        self.make_ready()

        # it can still show whether it sees the same
        self.wait_for(lambda: camera.state == LookState.trial, camera)
        self.add_device(kind="gpu")
        self.make_ready(camera)

    def test_gpu_goes_first(self) -> None:
        self.camera.models = {"cpu": LABELS, "gpu": LABELS}
        self.camera.set_labels({"car"})
        cpu, gpu = self.add_device(kind="cpu"), self.add_device(kind="gpu")
        self.wait_for(lambda: len(self.hub.devices) == 2)
        self.make_ready()

        self.look()

        self.assertEqual((len(cpu.pictures), len(gpu.pictures)), (0, 1))

    def test_devices_after_the_server_are_not_asked(self) -> None:
        device = self.add_device()
        self.make_ready()
        self.look()
        self.assertEqual(len(device.pictures), 1)

        self.order.sort(reverse=True)
        self.assertEqual(self.order[0], "server")
        self.wait_for(lambda: self.camera.state != LookState.ready)
        self.assertEqual(self.look(), {0: None})
        self.assertEqual(len(device.pictures), 1)
        self.assertFalse(self.hub.can_devices_look())

        # without the server's detector, they are needed nevertheless
        self.hub.is_alone = True
        self.assertTrue(self.hub.can_devices_look())

    def test_restarted_camera_goes_on(self) -> None:
        self.add_device()
        self.make_ready()

        camera = self.add_camera("yard")

        self.wait_for(lambda: camera.state == LookState.ready, camera)
        self.camera = camera
        self.assertEqual(self.look(), {0: [DETECTION]})


class TestWithoutOwnDetector(DeviceTest):
    """The server isn't meant to detect."""

    def setUp(self) -> None:
        super().setUp()
        self.replace(looks, "MAX_LONE_WAIT", 5.0)
        self.replace(hub, "RENTED_CHECK_INTERVAL", 0.0)
        self.hub.is_alone = self.camera.is_alone = True

    def test_nothing_has_to_be_compared(self) -> None:
        self.add_device()
        self.make_ready()
        self.camera.check_every = 1

        self.assertEqual(self.look(3), {i: [DETECTION] for i in range(3)})

    def test_does_not_run_out_of_time_to_wait(self) -> None:
        self.replace(looks, "WAIT_SHARE", 0.0)
        self.add_device()
        self.make_ready()
        self.camera.credit = 0.0

        self.assertEqual(self.look(), {0: [DETECTION]})

    def test_busy_hub_is_not_left_alone(self) -> None:
        """It answers late when other programs use the CPU."""
        self.replace(looks, "MAX_LONE_WAIT", 0.2)
        self.add_device(delay=10)
        self.make_ready()
        tell = self.hub._tell

        def tell_late(name: str, message: dict[str, Any]) -> None:
            time.sleep(0.1)
            tell(name, message)

        self.replace(self.hub, "_tell", tell_late)
        # a hub that hangs would be left alone for a second
        self.assertEqual(self.look(), {0: None})
        self.assertEqual(self.camera.silence, 0)
        self.assertTrue(self.camera.can_look)

    def test_many_pictures_take_a_moment_to_get_ready(self) -> None:
        self.replace(looks, "MAX_LONE_WAIT", 0.3)
        self.replace(looks, "LONE_GRACE", 0.1)
        self.add_device(delay=10)
        self.make_ready()
        encode = self.camera._encode

        def encode_slowly(image: np.ndarray) -> bytes:
            time.sleep(0.05)
            return encode(image)

        self.replace(self.camera, "_encode", encode_slowly)
        self.assertEqual(self.look(4), dict.fromkeys(range(4)))
        self.assertTrue(self.camera.can_look)

    def test_slower_devices_are_welcome(self) -> None:
        self.replace(looks, "MAX_WAIT", 0.1)
        self.add_device()
        self.wait_for(lambda: len(self.hub.devices) == 1)

        for _ in range(hub.MIN_MEASURED):
            self.only_device()._learn(0.4)

        self.assertFalse(self.only_device().is_resting)

    def test_somebody_who_knows_some_labels_is_better_than_nobody(self) -> None:
        self.add_device()
        self.camera.set_labels({"person", "bear"})
        self.make_ready()

        self.assertEqual(self.look(), {0: [DETECTION]})

    def test_wish_reaches_the_hub(self) -> None:
        self.assertFalse(self.hub.is_wanted)
        self.camera.want()
        self.wait_for(lambda: self.hub.is_wanted)

        self.replace(hub, "WANTED_FOR", 0.0)
        self.assertFalse(self.hub.is_wanted)

    def check_against_rented(self, **about: Any) -> Device:
        self.camera.models = {"cpu": LABELS, "gpu": LABELS}
        self.camera.set_labels({"car"})
        self.add_device(kind="gpu")
        self.wait_for(lambda: len(self.hub.devices) == 1)
        self.only_device().is_rented = True
        self.add_device(kind="cpu", **about)
        self.wait_for(lambda: len(self.hub.devices) == 2)
        self.make_ready()
        return list(self.hub.devices.values())[1]

    def test_rented_gpu_shows_that_a_device_is_wrong(self) -> None:
        device = self.check_against_rented(found=[["car", 0.99, [0.5, 0.5, 0.9, 0.9]]])

        with self.assertLogs(hub.logger, "WARNING") as logs:
            self.wait_for(lambda: bool(self.look()) and device.is_paused)

        self.assertIn("the GPU at Modal", logs.output[0])

    def test_rented_gpu_shows_that_a_device_is_right(self) -> None:
        device = self.check_against_rented()

        self.wait_for(lambda: bool(self.look()) and device.is_proven)
        self.assertFalse(device.is_paused)


class TestTrouble(DeviceTest):
    def test_device_that_leaves_holds_nothing_up(self) -> None:
        device = self.add_device(batch=100)
        self.make_ready()
        threading.Timer(0.2, device.leave).start()
        started = time.monotonic()

        self.assertEqual(self.look(), {0: None})
        self.assertLess(time.monotonic() - started, 3)
        self.wait_for(lambda: self.camera.state == LookState.none)

    def test_late_device_is_left_alone_until_it_answers(self) -> None:
        self.replace(looks, "MAX_WAIT", 0.3)
        device = self.add_device(delay=0.8)
        self.make_ready()
        slow = self.only_device()

        self.assertEqual(self.look(), {0: None})
        self.assertFalse(slow.is_free)
        # nobody waits for it again
        started = time.monotonic()
        self.assertEqual(self.look(), {0: None})
        self.assertLess(time.monotonic() - started, 0.2)
        self.assertEqual(len(device.pictures), 1)

        self.wait_for(lambda: slow.is_free)
        # late answers count as well
        self.assertGreater(slow.answer_times[-1], 0.7)
        self.assertEqual((slow.answers, slow.misses), (0, 1))

    def test_slow_device_is_not_asked_in_vain(self) -> None:
        self.replace(looks, "MAX_WAIT", 0.1)
        device = self.add_device()
        self.make_ready()
        self.assertEqual(self.look(), {0: [DETECTION]})

        slow = self.only_device()
        slow.rest = 0.3

        for _ in range(3):
            slow._learn(0.4)

        self.wait_for(lambda: self.camera.state == LookState.none)
        self.assertEqual(self.look(), {0: None})
        self.assertEqual(len(device.pictures), 1)

        # after a while, it can show that it has become quicker
        self.wait_for(lambda: self.camera.state == LookState.trial)

    def test_hub_that_says_nothing_is_left_alone(self) -> None:
        self.replace(looks, "HUB_SOCKET", looks.HUB_SOCKET + "-nobody")
        self.replace(looks, "MAX_WAIT", 0.1)
        camera = self.add_camera("street")
        camera.state = LookState.ready
        camera.check_every = 100

        self.assertEqual(dict(camera.look([picture()], 0.4)), {0: None})
        sent = camera.last_id
        self.assertEqual(dict(camera.look([picture()], 0.4)), {0: None})
        self.assertEqual(camera.last_id, sent)

    def test_waits_only_for_a_share_of_the_time(self) -> None:
        self.replace(looks, "HUB_SOCKET", looks.HUB_SOCKET + "-nobody")
        self.replace(looks, "WAIT_SHARE", 0.5)
        self.replace(looks, "MAX_WAIT", 0.15)
        self.replace(looks, "MAX_CREDIT", 0.2)
        camera = self.add_camera("street")
        camera.credit = 0.2
        started = time.monotonic()

        for _ in range(20):
            camera.state = LookState.ready
            camera.silent_until = 0.0
            camera.check_every = 100
            dict(camera.look([picture()], 0.4))

        # 20 times the longest wait would be 3 seconds
        self.assertLess(time.monotonic() - started, 2)

    def test_device_that_sees_something_else_is_left_alone(self) -> None:
        self.add_device(found=[])

        with self.assertLogs(hub.logger, "WARNING"):
            for i in range(200):
                self.camera.check_at = 0.0
                left = 100 * (i % 6)
                self.camera.check(picture(), (left, 0, left + 320, 320), [DETECTION])
                self.camera.take_reports()
                time.sleep(0.01)

                if self.hub.devices and self.only_device().is_paused:
                    break

        self.assertTrue(self.only_device().is_paused)
        self.wait_for(lambda: self.camera.state == LookState.none)

    def test_disagreement_about_one_place_is_no_proof(self) -> None:
        self.add_device(found=[])

        def is_measured() -> bool:
            self.camera.check_at = 0.0
            self.camera.check(picture(), REGION, [DETECTION])
            return bool(self.hub.devices) and self.only_device().answers >= 8

        self.wait_for(is_measured)

        self.assertFalse(self.only_device().is_paused)
        self.assertEqual(len(self.only_device().compared), 1)

    def test_device_has_to_agree_at_several_places_to_be_proven(self) -> None:
        self.add_device()

        def compare(place: int) -> Callable[[], bool]:
            left = place * 200

            def is_known() -> bool:
                self.camera.check_at = 0.0
                self.camera.check(picture(), (left, 0, left + 320, 320), [DETECTION])
                return (
                    bool(self.hub.devices)
                    and len(self.only_device().compared) == place + 1
                )

            return is_known

        for place in range(3):
            self.assertFalse(self.hub.devices and self.only_device().is_proven)
            self.wait_for(compare(place))

        self.assertTrue(self.only_device().is_proven)


class TestStart(unittest.IsolatedAsyncioTestCase):
    async def test_goes_on_without_a_place_for_its_socket(self) -> None:
        with (
            patch.object(looks, "HUB_SOCKET", "ipc:///dev/null/looks"),
            self.assertLogs(hub.logger, "ERROR"),
        ):
            await DeviceHub(lambda: True).run()


class TestConnection(DeviceTest):
    def assert_closed(self, device: FakeDevice, code: int) -> None:
        device.thread.join(5)
        self.assertEqual(device.close_code, code)
        self.assertEqual(self.hub.devices, {})

    def test_unexpected_messages_end_the_connection(self) -> None:
        for message in (
            "nonsense",
            '{"type": "seen"}',
            '{"type": "found", "id": 1, "took": -1, "objects": []}',
            '{"type": "found", "id": 1, "took": 1, "objects": [["a", 2, [0, 0, 1, 1]]]}',
            '{"type": "hello", "kind": "abacus"}',
            json.dumps({**tracked("yard"), "looks": [[float("nan"), []]]}),
            json.dumps({**tracked("yard"), "tiny_copy": [1.5, "too short"]}),
            json.dumps(tracked("yard", [[1.5, [PERSON] * 51]])),
            " " * 70_000,
        ):
            with self.subTest(message=message[:60]):
                device = self.add_device()

                with self.assertLogs(hub.logger, "WARNING"):
                    device.socket.send_text(message)
                    self.assert_closed(device, 1008)

    def test_names_the_field_that_is_wrong(self) -> None:
        long_text = "x" * 2000

        for message, mistake in (
            ({"type": "seen", "camera": "yard"}, "(seen.objects: Field required)"),
            (
                {"type": "found", "id": 1, "took": 1, "objects": [["a", None, 1]]},
                "(found.objects.0.1: Input should be a valid number, and 1 more)",
            ),
            ({"type": long_text}, "(message: Input tag"),
        ):
            with self.subTest(mistake=mistake):
                device = self.add_device()

                with self.assertLogs(hub.logger, "WARNING") as logs:
                    device.socket.send_json(message)
                    self.assert_closed(device, 1008)

                self.assertIn(mistake, logs.output[0])
                self.assertIn("reload it there", logs.output[0])
                self.assertLess(len(logs.output[0]), 600)

    def test_phone_that_fell_asleep_during_a_look_may_stay(self) -> None:
        device = self.add_device()
        device.socket.send_json(
            {"type": "found", "id": 1, "took": 900_000, "objects": []}
        )
        device.socket.send_json({"type": "seen", "camera": "yard", "objects": []})
        time.sleep(0.2)
        self.assertEqual(len(self.hub.devices), 1)

    def test_has_to_say_hello(self) -> None:
        with self.client.websocket_connect("/work") as socket:
            socket.send_json({"type": "found", "id": 1, "took": 1, "objects": []})

            with self.assertRaises(WebSocketDisconnect):
                socket.receive_bytes()

        self.assertEqual(self.hub.devices, {})

    def test_comes_back_after_a_while_so_that_its_session_gets_checked(self) -> None:
        self.replace(hub, "MAX_CONNECTION_AGE", 0.2)

        self.assert_closed(self.add_device(), 1012)

    def test_nobody_may_help_when_it_is_turned_off(self) -> None:
        self.is_enabled = False

        self.assert_closed(self.add_device(), 1013)

    def test_only_so_many_devices(self) -> None:
        self.replace(hub, "MAX_DEVICES", 1)
        self.add_device()
        self.wait_for(lambda: len(self.hub.devices) == 1)

        device = self.add_device()

        device.thread.join(5)
        self.assertEqual(device.close_code, 1013)
        self.assertEqual(len(self.hub.devices), 1)

    def test_describes_the_devices(self) -> None:
        self.add_device(
            kind="gpu",
            vendor="apple",
            browser="Safari",
            system="Mac OS",
            page="p1",
        )
        self.wait_for(lambda: self.hub.cameras and self.hub.devices)

        (description,) = self.hub.describe()

        self.assertEqual(
            {**description, "id": None, "connected_at": None},
            {
                "id": None,
                "page": "p1",
                "is_rented": False,
                "user": "me",
                "kind": "gpu",
                "vendor": "apple",
                "browser": "Safari",
                "system": "Mac OS",
                "tracks": [],
                "connected_at": None,
                # the camera runs on a model that only a CPU can stand in for
                "status": "watching",
                "rate": 0,
                "library_rate": 0,
                "answers": 0,
                "misses": 0,
                "work_time": None,
                "answer_time": None,
            },
        )

    def test_tells_how_a_device_is_doing(self) -> None:
        self.add_device()
        self.wait_for(lambda: len(self.hub.devices) == 1)
        (device,) = self.hub.devices.values()

        def status() -> str:
            return self.hub.describe()[0]["status"]

        self.assertEqual(status(), "measuring")

        device.answer_times.extend([0.03] * 3)
        self.assertEqual(status(), "ready")

        device.rests_until = time.monotonic() + 60
        self.assertEqual(status(), "slow")

        device.doubt()
        self.assertEqual(status(), "doubted")


class TestReports(DeviceTest):
    def setUp(self) -> None:
        super().setUp()
        # until then, what devices see there doesn't reach anybody
        self.wait_for(lambda: "yard" in self.hub.cameras)

    def send(self, device: FakeDevice, camera: str, label: str) -> None:
        box = [0.1, 0.2, 0.3, 0.6]
        device.socket.send_json(
            {"type": "seen", "camera": camera, "objects": [[7, label, 0.8, box, True]]}
        )

    def test_camera_hears_what_a_device_sees(self) -> None:
        device = self.add_device()
        self.send(device, "attic", "person")
        self.send(device, "yard", "person")

        self.wait_for(lambda: len(self.camera.reports) > 0)

        (report,) = self.camera.take_reports()
        self.assertEqual(
            report.objects, [SeenObject(7, "person", 0.8, (0.1, 0.2, 0.3, 0.6), True)]
        )
        self.assertFalse(report.is_proven)

    def test_too_many_reports_are_dropped(self) -> None:
        device = self.add_device()

        for _ in range(20):
            self.send(device, "yard", "person")

        self.send(device, "attic", "person")
        self.wait_for(lambda: len(self.camera.reports) > 0)
        time.sleep(0.1)

        self.assertLessEqual(len(self.camera.take_reports()), 2)


class TestTracks(DeviceTest):
    """Devices tell everything that they track, if a camera would rest then."""

    def setUp(self) -> None:
        super().setUp()
        self.wait_for(lambda: "yard" in self.hub.cameras)

    def add_watcher(self, **about: Any) -> FakeDevice:
        """Add a device that has heard what the camera wants to know."""
        device = self.add_device(tracks=True, **about)
        self.camera.want_tracks(True)
        self.wait_for(lambda: len(device.messages) > 0)
        return device

    def hear(self, count: int = 1) -> list[TrackedLooks]:
        """Wait until so many messages have reached the camera."""
        end = time.monotonic() + 10
        heard: list[TrackedLooks] = []

        while len(heard) < count and time.monotonic() < end:
            heard += self.camera.take_tracked(0.1)

        self.assertEqual(len(heard), count)
        return heard

    def test_asks_only_devices_that_can_tell(self) -> None:
        device = self.add_watcher()
        older = self.add_device()
        self.wait_for(lambda: len(self.hub.devices) == 2)

        self.camera.want_tracks(False)
        self.wait_for(lambda: len(device.messages) == 2)

        self.assertEqual(
            device.messages,
            [
                {"type": "track", "cameras": ["yard"]},
                {"type": "track", "cameras": []},
            ],
        )
        self.assertEqual(older.messages, [])

    def test_overview_names_the_cameras(self) -> None:
        device = self.add_watcher()

        def tracks() -> list[str]:
            return self.hub.describe()[0]["tracks"]

        # it may not show it
        self.assertEqual(tracks(), [])

        device.socket.send_json(tracked("yard", [[12.25, []]]))
        self.hear()
        self.assertEqual(tracks(), ["yard"])

        with patch.object(hub, "TRACKING_FOR", 0.0):
            self.assertEqual(tracks(), [])

        self.camera.want_tracks(False)
        self.wait_for(lambda: tracks() == [])

    def test_asks_only_devices_that_go_before_the_server(self) -> None:
        self.order = [
            DetectionSourceEnum.server,
            DetectionSourceEnum.device,
            DetectionSourceEnum.modal,
        ]
        device = self.add_device(tracks=True)
        self.camera.want_tracks(True)
        self.wait_for(lambda: self.hub.cameras["yard"].wants_tracks)
        self.assertEqual(device.messages, [])

        self.order.reverse()

        self.wait_for(lambda: len(device.messages) == 1)

    def test_camera_hears_everything_look_by_look(self) -> None:
        device = self.add_watcher()
        copy = np.arange(WIDTH * HEIGHT, dtype=np.uint16).clip(0, 255).astype(np.uint8)
        device.socket.send_json(
            {
                **tracked("yard", [[12.25, [PERSON]], [12.5, []]]),
                "tiny_copy": [12.25, base64.b64encode(copy.tobytes()).decode()],
            }
        )

        (heard,) = self.hear()

        self.assertEqual((heard.device, heard.stream), (self.only_device().number, 3))
        self.assertAlmostEqual(heard.at, time.time(), delta=5)
        self.assertEqual(
            heard.looks,
            [
                (
                    12.25,
                    [SeenObject(7, "person", 0.8, (0.1, 0.2, 0.3, 0.6), True, False)],
                ),
                (12.5, []),
            ],
        )
        self.assertFalse(heard.is_over)
        assert heard.tiny_copy is not None
        shown_at, pixels = heard.tiny_copy
        self.assertEqual(shown_at, 12.25)
        np.testing.assert_allclose(pixels, copy - copy.mean(), atol=1e-3)

    def test_camera_hears_what_kind_of_device_it_is(self) -> None:
        """What one of them has shown to be able to do counts for the next as well."""
        phone = {"vendor": "apple", "browser": "Safari 26", "system": "iOS"}
        makes = []

        for about in (phone, {**phone, "page": "abc", "share": 0.2}, {}):
            device = self.add_watcher(**about)
            device.socket.send_json(tracked("yard"))
            makes += [heard.make for heard in self.hear()]
            device.leave()
            self.hear()

        self.assertEqual(makes[0], "cpu, apple, Safari 26, iOS")
        self.assertEqual(makes[1], makes[0])
        self.assertNotEqual(makes[2], makes[0])

    def test_camera_hears_when_a_device_stops(self) -> None:
        device = self.add_watcher()
        device.socket.send_json(tracked("yard"))
        device.socket.send_json({**tracked("yard", []), "is_over": True})

        first, last = self.hear(2)

        self.assertFalse(first.is_over)
        self.assertEqual((last.stream, last.is_over), (3, True))

    def test_camera_hears_when_a_device_is_gone(self) -> None:
        device = self.add_watcher()
        device.socket.send_json(tracked("yard"))
        self.hear()

        device.leave()

        (heard,) = self.hear()
        self.assertEqual((heard.device, heard.stream, heard.is_over), (1, None, True))

    def test_camera_hears_when_a_device_is_not_to_be_trusted(self) -> None:
        device = self.add_watcher()
        device.socket.send_json(tracked("yard"))
        self.hear()

        self.only_device().doubt()

        (heard,) = self.hear()
        self.assertEqual((heard.stream, heard.is_over), (None, True))
        self.wait_for(lambda: len(device.messages) == 2)
        self.assertEqual(device.messages[-1], {"type": "track", "cameras": []})

    def test_nobody_hears_what_nobody_wants_to_know(self) -> None:
        device = self.add_watcher()
        self.camera.want_tracks(False)
        self.wait_for(lambda: len(device.messages) == 2)

        # it was on its way already
        device.socket.send_json(tracked("yard"))
        device.socket.send_json(tracked("attic"))

        self.assertEqual(self.camera.take_tracked(0.3), [])
        self.assertEqual(len(self.hub.devices), 1)

    def test_messages_may_pile_up_but_not_go_on_like_that(self) -> None:
        device = self.add_watcher()

        for _ in range(hub.MAX_TRACKED + 5):
            device.socket.send_json(tracked("yard"))

        self.hear(hub.MAX_TRACKED)
        self.assertEqual(self.camera.take_tracked(0.3), [])

    def test_restarted_camera_has_to_ask_again(self) -> None:
        device = self.add_watcher()

        self.camera.close()
        self.camera = self.add_camera("yard")

        self.wait_for(lambda: len(device.messages) == 2)
        self.assertEqual(device.messages[-1]["cameras"], [])


class TestDevice(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.device = Device(1, "me", Hello(type="hello", kind="cpu", share=0.3))
        self.now = 1000.0
        # only the hub's clock, the event loop needs the real one
        clock = SimpleNamespace(monotonic=lambda: self.now, time=time.time)
        patcher = patch.object(hub, "time", clock)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.numbers = iter(range(1, 1000))

    def ask(self) -> tuple[int, list[Any]]:
        number, answers = next(self.numbers), []
        self.device.ask(number, b"", 0.4, 5.0, answers.append)
        return number, answers

    def answer(self, number: int, after: float, took: float = 10.0) -> None:
        self.now += after
        self.device.answer(
            hub.Answer(type="found", id=number, took=took, objects=[tuple(FOUND)])
        )

    def take(self, *seconds: float, took: float = 10.0) -> None:
        """Let it answer after so many seconds each time."""
        for after in seconds:
            self.answer(self.ask()[0], after, took)

    async def test_first_answer_does_not_count_for_long(self) -> None:
        # it had to get ready
        self.take(0.9)
        self.assertFalse(self.device.is_measured)

        self.take(0.03, 0.03)
        self.assertTrue(self.device.is_measured)
        self.assertAlmostEqual(self.device.expected_time, 0.03)

    async def test_is_careful_if_the_time_varies(self) -> None:
        self.take(*[0.03] * 12)
        self.assertAlmostEqual(self.device.expected_time, 0.03)

        self.take(*[0.01, 0.05] * 6)
        self.assertAlmostEqual(self.device.expected_time, 0.05)

    async def test_is_measured_again_and_again_if_it_is_slow(self) -> None:
        for rest in (1, 2, 4):
            self.assertTrue(self.device.is_free)
            self.take(0.5, 0.5, 0.5)
            self.assertFalse(self.device.is_measured)
            self.assertFalse(self.device.is_free)

            self.now += rest - 0.1
            self.assertFalse(self.device.is_free)
            self.now += 0.2

        # once it has been quick for some time, that's forgotten
        self.take(*[0.03] * 11)
        self.assertTrue(self.device.is_measured)
        self.take(*[0.5] * 4)
        self.now += 1.1
        self.assertTrue(self.device.is_free)

    async def test_some_late_answers_do_not_matter(self) -> None:
        self.take(*[0.03, 0.03, 0.03, 0.5] * 6)

        self.assertTrue(self.device.is_measured)
        self.assertAlmostEqual(self.device.expected_time, 0.03)

    async def test_knows_that_pictures_have_to_queue(self) -> None:
        self.take(0.05, 0.05, 0.05, took=20)

        first, _ = self.ask()
        second, _ = self.ask()

        self.assertAlmostEqual(self.device.expected_time, 0.05 + 2 * 0.02)
        # the second one had to wait, which says nothing about the connection
        self.answer(first, 0.05, took=20)
        self.answer(second, 0.5, took=20)
        self.assertAlmostEqual(max(self.device.answer_times), 0.05)

    async def test_load_counts_the_last_moments(self) -> None:
        self.take(0.1, 0.1, 0.1, 0.1, took=150)

        self.assertAlmostEqual(self.device.load, 0.3)

        # that's more than it's willing to give
        self.take(0.1, took=150)
        self.assertFalse(self.device.is_free)

        self.now += 5

        self.assertAlmostEqual(self.device.load, 0)
        self.assertTrue(self.device.is_free)

    async def test_pictures_nobody_waits_for_are_not_even_sent(self) -> None:
        sent: list[bytes] = []

        async def send(message: bytes) -> None:
            sent.append(message)

        number, answers = self.ask()
        self.device._miss(number)
        other, _ = self.ask()
        sender = asyncio.create_task(self.device.send_questions(send))
        await asyncio.sleep(0.05)
        sender.cancel()

        self.assertEqual(answers, [None])
        self.assertEqual(
            [LOOK_HEADER.unpack_from(message)[0] for message in sent], [other]
        )
        self.assertTrue(self.device.is_free)

    async def test_is_lost_if_it_stays_silent(self) -> None:
        number, _ = self.ask()
        self.device._miss(number)
        self.assertFalse(self.device.is_lost)

        self.now += 5
        self.assertTrue(self.device.is_lost)

        self.answer(number, 0.0)
        self.assertFalse(self.device.is_lost)

    async def test_leaving_answers_everything_that_is_open(self) -> None:
        open_answers = [self.ask()[1] for _ in range(3)]

        self.device.leave()

        self.assertEqual(open_answers, [[None], [None], [None]])

    async def test_starts_over_with_another_kind_of_model(self) -> None:
        self.take(0.05, 0.05, 0.05)
        self.device.compared[("yard", "a")] = True

        self.device.introduce(Hello(type="hello", kind="cpu", share=0.3))
        self.assertTrue(self.device.is_measured)

        self.device.introduce(Hello(type="hello", kind="gpu", share=0.3))
        self.assertFalse(self.device.is_measured)
        self.assertEqual(self.device.compared, {})


if __name__ == "__main__":
    unittest.main()
