"""Tests that a detector on the internet gets no pictures while local mode is on."""

import multiprocessing
import tempfile
import time
import unittest
from collections.abc import Callable
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

import numpy as np
import zmq

from frigate import app as frigate_app
from frigate.comms.config_updater import ConfigPublisher, ConfigSubscriber
from frigate.config import FrigateConfig
from frigate.config.holder import ConfigHolder
from frigate.notices.types import NOTICE_KINDS
from frigate.object_detection import base, gate
from frigate.stats import emitter
from frigate.util.network import Place

AWAY = "tcp://gpu.example.com:5555"
NEARBY = "tcp://192.168.1.20:5555"


def find_place(address: str) -> Place:
    return Place.internet if address == AWAY else Place.home


def make_config(*devices: str, local_mode: bool = False) -> FrigateConfig:
    return FrigateConfig(
        mqtt={"enabled": False},
        cameras={
            "front": {
                "ffmpeg": {
                    "inputs": [
                        {"path": "rtsp://10.0.0.1:554/video", "roles": ["detect"]}
                    ]
                }
            }
        },
        models=[{"devices": list(devices)}],
        local_mode=local_mode,
    )


class TestAddresses(unittest.TestCase):
    def test_only_other_computers_have_one(self) -> None:
        config = make_config("zmq", f"zmq:{AWAY}", f"zmq:{NEARBY}")
        self.assertEqual(
            config.find_detector_addresses(),
            {f"zmq:{AWAY}": AWAY, f"zmq:{NEARBY}": NEARBY},
        )
        self.assertEqual(make_config("cpu").find_detector_addresses(), {})

    def test_each_one_has_the_name_of_its_process(self) -> None:
        config = make_config(f"zmq:{AWAY}", f"zmq:{AWAY}")
        self.assertEqual(
            config.find_detector_addresses(),
            {f"zmq:{AWAY}": AWAY, f"zmq:{AWAY}#2": AWAY},
        )


class GateTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        socket = "frigate.comms.config_updater.SOCKET_PUB_SUB"

        for patcher in (
            patch(socket, f"ipc://{folder.name}/config"),
            patch.object(gate, "find_place", find_place),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

        self.publisher = ConfigPublisher()
        self.addCleanup(self.publisher.stop)

    def wait_for(self, is_done: Callable[[], bool]) -> None:
        end = time.monotonic() + 10

        while not is_done():
            self.assertLess(time.monotonic(), end, "This takes too long")
            time.sleep(0.01)

    def connect(self) -> None:
        # a subscriber only gets what's sent after its connection is there
        listener = ConfigSubscriber("test/")
        self.addCleanup(listener.stop)

        def has_arrived() -> bool:
            self.publisher.publish("test/", None)
            return listener.check_for_update()[0] is not None

        self.wait_for(has_arrived)
        time.sleep(0.1)

    def switch(self, is_on: bool) -> None:
        self.publisher.publish("config/local_mode", is_on)


class TestPictureGate(GateTest):
    def make_gate(self, address: str | None, local_mode: bool) -> gate.PictureGate:
        picture_gate = gate.PictureGate(address, local_mode)
        self.addCleanup(picture_gate.stop)
        return picture_gate

    def test_who_gets_pictures(self) -> None:
        for address, local_mode, is_open in (
            (None, True, True),
            (NEARBY, True, True),
            (AWAY, True, False),
            (AWAY, False, True),
        ):
            with self.subTest(address=address, local_mode=local_mode):
                self.assertEqual(self.make_gate(address, local_mode).is_open(), is_open)

    def test_the_log_says_so_once(self) -> None:
        picture_gate = self.make_gate(AWAY, True)

        with self.assertLogs(gate.logger, "WARNING") as log:
            for _ in range(3):
                picture_gate.is_open()

        self.assertEqual(len(log.output), 1)
        self.assertIn(AWAY, log.output[0])

    def test_nobody_knows_where_it_is(self) -> None:
        with patch.object(gate, "find_place", lambda _: Place.unknown):
            self.assertFalse(self.make_gate(AWAY, True).is_open())

    def test_the_switch_counts_at_once(self) -> None:
        picture_gate = self.make_gate(AWAY, False)
        self.connect()
        self.switch(True)
        self.wait_for(lambda: not picture_gate.is_open())
        self.switch(False)
        self.wait_for(picture_gate.is_open)

    def test_only_the_last_change_counts(self) -> None:
        picture_gate = self.make_gate(AWAY, False)
        self.connect()

        for is_on in (False, True, False, True):
            self.switch(is_on)

        time.sleep(0.2)
        self.assertFalse(picture_gate.is_open())


class TestDetector(GateTest):
    """The process that asks the detector."""

    def setUp(self) -> None:
        super().setUp()
        self.detector = MagicMock()
        self.detector.detect_raw.return_value = np.full((20, 6), 1.0)

        self.make_detector = self.patch("LocalObjectDetector")
        self.make_detector.return_value = self.detector
        self.publish = self.patch("ObjectDetectorPublisher").return_value.publish
        frames = self.patch("SharedMemoryFrameManager").return_value
        frames.write.return_value = bytearray(320 * 320 * 3)

        self.runner = base.DetectorRunner.__new__(base.DetectorRunner)
        self.runner.pre_run_setup = MagicMock()
        self.runner.cameras = []
        self.runner.start_time = SimpleNamespace(value=0.0)
        self.runner.avg_speed = MagicMock()
        self.output = np.full((20, 6), 9.0, np.float32)
        self.runner.outputs = {"front": {"np": self.output}}
        self.runner.detection_queue = multiprocessing.Queue()
        self.addCleanup(self.runner.detection_queue.close)

    def patch(self, name: str) -> MagicMock:
        patcher = patch.object(base, name)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def run_steps(self, address: str | None, local_mode: bool, steps: list) -> None:
        """Let it look at a picture after each step."""
        self.runner.config = MagicMock(local_mode=local_mode)
        self.runner.detector_config = SimpleNamespace(
            model=SimpleNamespace(height=320, width=320),
            find_address=lambda: address,
        )
        remaining = iter(steps)

        def is_over() -> bool:
            step = next(remaining, None)

            if step is None:
                return True

            step()
            self.runner.detection_queue.put("front")
            return False

        self.runner.stop_event = MagicMock(is_set=is_over)
        self.runner.run()

    def look(self, value: float) -> Callable[[], None]:
        """Check what the last picture has led to, before there's a new one."""

        def check() -> None:
            self.assertTrue((self.output == value).all())

        return check

    def test_blocked_from_the_start(self) -> None:
        self.run_steps(AWAY, True, [lambda: None, self.look(base.NOBODY_LOOKED)])

        # not even the connection is there, and no camera waits for an answer
        self.make_detector.assert_not_called()
        self.assertEqual(self.publish.call_count, 2)
        self.runner.avg_speed.update.assert_not_called()

    def test_a_camera_that_is_new(self) -> None:
        self.runner.outputs = {}
        self.runner.create_output_shm = lambda name: self.runner.outputs.setdefault(
            name, {"np": self.output}
        )
        self.run_steps(AWAY, True, [lambda: None])

        self.look(base.NOBODY_LOOKED)()
        self.publish.assert_called_once_with("front")

    def test_the_switch_while_it_runs(self) -> None:
        def turn(is_on: bool) -> None:
            self.switch(is_on)
            time.sleep(0.2)

        def turn_on() -> None:
            self.connect()
            self.assertEqual(self.detector.detect_raw.call_count, 1)
            self.look(1)()
            turn(True)

        def turn_off() -> None:
            self.assertEqual(self.detector.detect_raw.call_count, 1)
            self.look(base.NOBODY_LOOKED)()
            turn(False)

        self.run_steps(AWAY, False, [lambda: None, turn_on, lambda: None, turn_off])

        self.look(1)()
        self.assertEqual(self.detector.detect_raw.call_count, 2)
        self.assertEqual(self.make_detector.call_count, 2)
        self.assertEqual(self.publish.call_count, 4)

    def test_others_do_not_care(self) -> None:
        for address in (None, NEARBY):
            with self.subTest(address=address):
                self.make_detector.reset_mock()
                self.output[:] = 9
                self.run_steps(address, True, [lambda: None])
                self.look(1)()
                self.make_detector.assert_called_once()


class TestCamera(unittest.TestCase):
    """The process that waits for what the detector has found."""

    def test_only_real_looks_count(self) -> None:
        camera = base.RemoteObjectDetector.__new__(base.RemoteObjectDetector)
        camera.name = "front"
        camera.labels = {0: "person"}
        camera.stop_event = MagicMock(is_set=lambda: False)
        camera.np_shm = np.zeros((1, 320, 320, 3), np.uint8)
        camera.out_np_shm = np.zeros((20, 6), np.float32)
        camera.detection_queue = MagicMock()
        camera.detector_subscriber = MagicMock()
        camera.detector_subscriber.socket.recv_string.side_effect = zmq.Again()

        for answer, looks in ((0.0, 1), (base.NOBODY_LOOKED, 0)):
            with self.subTest(answer=answer):
                camera.fps = MagicMock()
                camera.out_np_shm[:] = answer

                self.assertEqual(camera.detect(camera.np_shm), [])
                self.assertEqual(camera.fps.update.call_count, looks)


class TestNotice(unittest.TestCase):
    """What the user hears about it, as the cameras don't find anything."""

    KIND = "detector_blocked"
    FIRST = f"zmq:{AWAY}"
    SECOND = f"zmq:{AWAY}#2"

    def setUp(self) -> None:
        self.log = MagicMock()

        for patcher in (
            patch.object(gate, "find_place", find_place),
            patch.object(emitter, "InterProcessRequestor"),
            patch.object(emitter, "HardwareStats"),
            patch.object(emitter, "LoadStats"),
            *(
                patch.object(emitter, name, getattr(self.log, name))
                for name in ("raise_notice", "resolve_notice", "resolve_kind")
            ),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

        self.emitter = emitter.StatsEmitter(MagicMock(), MagicMock(), MagicMock())

    def update(self, *devices: str, local_mode: bool = True) -> list:
        """Get what changes when these settings count."""
        self.log.reset_mock()
        self.emitter.config = make_config(*devices, local_mode=local_mode)
        self.emitter._update_detector_notices()
        self.emitter._update_detector_notices()
        return self.log.mock_calls

    def raised(self, name: str) -> object:
        params = {"detector": name}
        return call.raise_notice(self.KIND, scope=name, params=params)

    def test_there_is_one_as_long_as_it_is_blocked(self) -> None:
        self.assertEqual(self.update(self.FIRST), [self.raised(self.FIRST)])
        self.assertEqual(
            self.update(self.FIRST, local_mode=False),
            [
                call.resolve_notice(self.KIND, self.FIRST),
                call.resolve_kind(self.KIND),
            ],
        )
        self.assertEqual(self.update(self.FIRST), [self.raised(self.FIRST)])

    def test_each_one_for_itself(self) -> None:
        self.update(self.FIRST, f"zmq:{NEARBY}")
        self.assertEqual(
            self.update(self.FIRST, self.FIRST), [self.raised(self.SECOND)]
        )
        self.assertEqual(
            self.update(self.FIRST), [call.resolve_notice(self.KIND, self.SECOND)]
        )

    def test_it_is_a_part_of_the_regular_check(self) -> None:
        self.emitter.config = make_config(self.FIRST, local_mode=True)
        service = {"uptime": 0, "mqtt_connected": None, "storage": {"/dev/shm": {}}}
        self.emitter._update_notices({"cameras": {}, "service": service}, 0)

        self.assertIn(self.raised(self.FIRST), self.log.mock_calls)

    def test_one_from_the_last_run_goes(self) -> None:
        self.assertEqual(self.update("cpu"), [call.resolve_kind(self.KIND)])

    def test_the_kind_is_registered(self) -> None:
        self.assertIn(self.KIND, NOTICE_KINDS)


class TestRestart(unittest.TestCase):
    """One that has ended gets the settings that count now."""

    def test_it_knows_about_the_switch(self) -> None:
        config = make_config("cpu")
        app = frigate_app.FrigateApp.__new__(frigate_app.FrigateApp)
        app.config_holder = ConfigHolder(config)
        app.detectors = {}
        app.detection_shms = []
        app.detection_queues = MagicMock()
        app.stop_event = MagicMock()

        with (
            patch.object(frigate_app, "create_detection_input_shm"),
            patch.object(frigate_app, "UntrackedSharedMemory"),
            patch.object(frigate_app, "ObjectDetectProcess") as process,
        ):
            app.start_detectors()

        self.assertIs(process.call_args.args[3], config)

        changed = make_config("cpu", local_mode=True)
        app.config_holder.set(changed)
        self.assertIs(app.detectors["cpu"].config, changed)


if __name__ == "__main__":
    unittest.main()
