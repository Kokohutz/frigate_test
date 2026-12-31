"""Tests that the enrichment process sleeps until there is something to do."""

import sys
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

import zmq

# Mock TFLite before importing the maintainer / classification modules
for module in (
    "tflite_runtime",
    "tflite_runtime.interpreter",
    "ai_edge_litert",
    "ai_edge_litert.interpreter",
):
    if module not in sys.modules:
        sys.modules[module] = MagicMock()

from frigate.config.camera.camera import CameraTypeEnum  # noqa: E402
from frigate.data_processing.post.review_descriptions import (  # noqa: E402
    ReviewDescriptionProcessor,
)
from frigate.data_processing.real_time.custom_classification import (  # noqa: E402
    CustomObjectClassificationProcessor,
    CustomStateClassificationProcessor,
)
from frigate.data_processing.real_time.license_plate import (  # noqa: E402
    LicensePlateRealTimeProcessor,
)
from frigate.embeddings.maintainer import (  # noqa: E402
    CHECK_INTERVAL,
    EmbeddingMaintainer,
)
from frigate.events.types import EventStateEnum, EventTypeEnum  # noqa: E402

# where messages come from, and what reads them
SOURCES = {
    "config_updater": "_check_camera_config_updates",
    "enrichment_config_subscriber": "_check_enrichment_config_updates",
    "embeddings_responder": "_process_requests",
    "event_subscriber": "_process_updates",
    "recordings_subscriber": "_process_recordings_updates",
    "review_subscriber": "_process_review_updates",
    "detection_subscriber": "_process_frame_updates",
    "event_end_subscriber": "_process_finalized",
    "event_metadata_subscriber": "_process_event_metadata",
}


class TestLoop(unittest.TestCase):
    def setUp(self) -> None:
        self.context = zmq.Context()
        self.addCleanup(self.context.term)
        self.senders = {}
        # when each source was last read with a message in it
        self.read_at: dict[str, float] = {}
        self.rounds = 0
        self.maintainer = EmbeddingMaintainer.__new__(EmbeddingMaintainer)
        self.maintainer.stop_event = threading.Event()
        self.maintainer.realtime_processors = []

        for name in ("requestor", "detection_publisher", "event_metadata_publisher"):
            setattr(self.maintainer, name, MagicMock())

        for name, method in SOURCES.items():
            receiver, sender = (self.context.socket(zmq.PAIR) for _ in range(2))
            receiver.bind(f"inproc://{name}")
            sender.connect(f"inproc://{name}")
            self.addCleanup(receiver.close, 0)
            self.addCleanup(sender.close, 0)
            self.senders[name] = sender
            source = SimpleNamespace(socket=receiver, stop=MagicMock())

            if name == "config_updater":
                source = SimpleNamespace(subscriber=source, stop=MagicMock())

            setattr(self.maintainer, name, source)
            setattr(self.maintainer, method, self.reader(name, receiver))

        for method in (
            "_choose_messages",
            "_process_deferred_results",
            "_expire_dedicated_lpr",
            "_publish_runtime_devices",
        ):
            setattr(self.maintainer, method, MagicMock())

    def reader(self, name: str, receiver: zmq.Socket):
        def read() -> None:
            self.rounds += name == "config_updater"

            while receiver.poll(0):
                receiver.recv()
                self.read_at[name] = time.monotonic()

        return read

    def run_for(self, seconds: float, during=lambda: None) -> None:
        thread = threading.Thread(target=self.maintainer.run)
        thread.start()
        during()
        time.sleep(seconds)
        self.maintainer.stop_event.set()
        thread.join(5)
        self.assertFalse(thread.is_alive())

    def test_sleeps_while_there_is_nothing_to_do(self) -> None:
        self.run_for(4 * CHECK_INTERVAL)

        self.assertLessEqual(self.rounds, 7)
        self.assertGreaterEqual(self.rounds, 2)

    def test_every_message_wakes_it(self) -> None:
        sent_at = {}

        def send() -> None:
            for name, sender in self.senders.items():
                time.sleep(0.02)
                sent_at[name] = time.monotonic()
                sender.send(b"")

        self.run_for(CHECK_INTERVAL, send)

        self.assertEqual(self.read_at.keys(), SOURCES.keys())
        waited = [self.read_at[name] - sent_at[name] for name in SOURCES]
        # one of them may be slow on a busy machine, but not all of them
        self.assertLess(sorted(waited)[len(waited) // 2], CHECK_INTERVAL / 4)


class TestUpdates(unittest.TestCase):
    def test_only_looks_at_objects_in_frames_that_exist(self) -> None:
        """There are also updates about frames that were left out."""
        maintainer = EmbeddingMaintainer.__new__(EmbeddingMaintainer)
        maintainer.config = MagicMock(cameras={"front": MagicMock()})
        maintainer.embeddings = MagicMock()
        maintainer.frame_manager = MagicMock()
        maintainer.event_subscriber = MagicMock()
        processor = MagicMock()
        maintainer.realtime_processors = [processor]
        maintainer.post_processors = []

        for name, looks in (("", 0), ("front_7", 1)):
            with self.subTest(name=name):
                maintainer.event_subscriber.check_for_update.return_value = (
                    EventTypeEnum.tracked_object,
                    EventStateEnum.update,
                    "front",
                    name,
                    {"id": "a", "label": "person"},
                    7.0,
                )

                maintainer._process_updates()

                self.assertEqual(maintainer.frame_manager.get.call_count, looks)
                self.assertEqual(processor.process_frame.call_count, looks)


class TestChosenMessages(unittest.TestCase):
    def check(
        self,
        frames: bool,
        objects: bool,
        real_time: type | None = None,
        post: type | None = None,
        has_lpr_camera: bool = False,
    ) -> None:
        maintainer = EmbeddingMaintainer.__new__(EmbeddingMaintainer)
        maintainer.detection_subscriber = MagicMock()
        maintainer.event_subscriber = MagicMock()
        maintainer.realtime_processors = [MagicMock(real_time)] if real_time else []
        maintainer.post_processors = [MagicMock(post)] if post else []
        kinds = [CameraTypeEnum.generic] + [CameraTypeEnum.lpr] * has_lpr_camera
        maintainer.config = MagicMock()
        maintainer.config.cameras = {
            f"camera {index}": SimpleNamespace(type=kind)
            for index, kind in enumerate(kinds)
        }

        maintainer._choose_messages()

        maintainer.detection_subscriber.listen.assert_called_once_with(frames)
        maintainer.event_subscriber.listen.assert_called_once_with(objects)

    def test_none_if_nothing_uses_them(self) -> None:
        self.check(frames=False, objects=False)
        # plates are only looked for if that's switched on
        self.check(frames=False, objects=False, has_lpr_camera=True)

    def test_objects_for_what_looks_at_objects(self) -> None:
        for kind in (
            {"real_time": CustomObjectClassificationProcessor},
            {"real_time": LicensePlateRealTimeProcessor},
            {"post": ReviewDescriptionProcessor},
        ):
            with self.subTest(**kind):
                self.check(frames=False, objects=True, **kind)

    def test_frames_for_what_looks_at_whole_frames(self) -> None:
        self.check(True, True, CustomStateClassificationProcessor)
        self.check(True, True, LicensePlateRealTimeProcessor, has_lpr_camera=True)


if __name__ == "__main__":
    unittest.main()
