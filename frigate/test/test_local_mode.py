"""Tests that local mode counts in every process, as soon as somebody turns it on."""

import sys
import tempfile
import threading
import time
import unittest
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import numpy as np

# Mock TFLite before importing the maintainer / classification modules
for module in (
    "tflite_runtime",
    "tflite_runtime.interpreter",
    "ai_edge_litert",
    "ai_edge_litert.interpreter",
):
    if module not in sys.modules:
        sys.modules[module] = MagicMock()

from frigate.api.config_util import swap_runtime_config  # noqa: E402
from frigate.comms.config_updater import (  # noqa: E402
    ConfigPublisher,
    ConfigSubscriber,
)
from frigate.comms.embeddings_updater import EmbeddingsRequestEnum  # noqa: E402
from frigate.config import FrigateConfig  # noqa: E402
from frigate.config.classification import TriggerConfig  # noqa: E402
from frigate.data_processing.post.audio_transcription import (  # noqa: E402
    AudioTranscriptionPostProcessor,
)
from frigate.data_processing.post.object_descriptions import (  # noqa: E402
    ObjectDescriptionProcessor,
)
from frigate.data_processing.post.semantic_trigger import (  # noqa: E402
    SemanticTriggerProcessor,
)
from frigate.data_processing.real_time.audio_transcription import (  # noqa: E402
    AudioTranscriptionRealTimeProcessor,
)
from frigate.data_processing.types import PostProcessDataEnum  # noqa: E402
from frigate.embeddings.embeddings import Embeddings  # noqa: E402
from frigate.embeddings.genai_embedding import GenAIEmbedding  # noqa: E402
from frigate.embeddings.maintainer import EmbeddingMaintainer  # noqa: E402
from frigate.events.audio import AudioProcessor  # noqa: E402
from frigate.genai import GenAIClientManager  # noqa: E402
from frigate.jobs.vlm_watch import VLMWatchJob, VLMWatchRunner  # noqa: E402
from frigate.types import JobStatusTypesEnum  # noqa: E402

CAMERA = {
    "ffmpeg": {
        "inputs": [{"path": "rtsp://10.0.0.1:554/video", "roles": ["detect", "audio"]}]
    },
    "audio": {"enabled": True},
    "audio_transcription": {"enabled": True},
}


def make_config(local_mode: bool = False) -> FrigateConfig:
    """Make settings with an AI in the cloud that does everything it can."""
    return FrigateConfig(
        mqtt={"enabled": False},
        cameras={"front": CAMERA},
        audio_transcription={"enabled": True, "model": "cloud"},
        semantic_search={"enabled": True, "model": "cloud"},
        genai={
            "cloud": {
                "provider": "gemini",
                "model": "m",
                "api_key": "k",
                "roles": ["chat", "descriptions", "embeddings", "transcribe"],
            }
        },
        local_mode=local_mode,
    )


class LocalModeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.config = make_config()
        self.client = MagicMock()
        patcher = patch("frigate.genai.get_provider", lambda key: lambda _: self.client)
        patcher.start()
        self.addCleanup(patcher.stop)

    def wait_for(self, is_done: Callable[[], bool]) -> None:
        end = time.monotonic() + 10

        while not is_done():
            self.assertLess(time.monotonic(), end, "This takes too long")
            time.sleep(0.01)


class TestOtherProcesses(LocalModeTest):
    """They have settings of their own, so somebody has to tell them."""

    def setUp(self) -> None:
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patcher = patch(
            "frigate.comms.config_updater.SOCKET_PUB_SUB", f"ipc://{folder.name}/config"
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        self.publisher = ConfigPublisher()
        self.addCleanup(self.publisher.stop)
        self.app = MagicMock(
            frigate_config=self.config,
            config_publisher=SimpleNamespace(publisher=self.publisher),
        )
        self.app.dispatcher.comms = []

    def connect(self) -> None:
        # a subscriber only gets what's sent after its connection is there
        listener = ConfigSubscriber("test/")
        self.addCleanup(listener.stop)

        def has_arrived() -> bool:
            self.publisher.publish("test/", None)
            return listener.check_for_update()[0] is not None

        self.wait_for(has_arrived)
        time.sleep(0.1)

    def check_switch(self, get_client: Callable[[], Any]) -> None:
        self.connect()
        self.assertIs(get_client(), self.client)

        swap_runtime_config(self.app, make_config(local_mode=True))
        self.wait_for(lambda: get_client() is None)

        swap_runtime_config(self.app, make_config())
        self.wait_for(lambda: get_client() is self.client)

    def test_the_enrichments(self) -> None:
        maintainer = EmbeddingMaintainer.__new__(EmbeddingMaintainer)
        maintainer.config = make_config()
        maintainer.genai_manager = GenAIClientManager(maintainer.config)
        maintainer.realtime_processors = []
        maintainer.post_processors = []
        maintainer.enrichment_config_subscriber = ConfigSubscriber("config/")
        self.addCleanup(maintainer.enrichment_config_subscriber.stop)

        def get_client() -> Any:
            maintainer._check_enrichment_config_updates()
            return maintainer.genai_manager.description_client

        self.check_switch(get_client)

    def test_what_listens(self) -> None:
        stop_event = threading.Event()
        processor = AudioProcessor(
            make_config(), {"front": MagicMock()}, MagicMock(), stop_event
        )
        processor.logger = MagicMock()
        # it looks once a second otherwise
        wait = stop_event.wait
        stop_event.wait = lambda timeout: wait(0.01)
        name = threading.current_thread().name

        with (
            patch.object(processor, "pre_run_setup"),
            patch("frigate.events.audio.AudioEventMaintainer") as maintainer,
        ):
            maintainer.return_value.is_alive.return_value = False
            thread = threading.Thread(target=processor.run)
            thread.start()

            try:
                self.wait_for(lambda: maintainer.called)
                manager = processor.genai_manager
                self.assertIn(manager, maintainer.call_args.args)
                self.check_switch(lambda: manager.transcribe_client)
            finally:
                stop_event.set()
                thread.join(10)
                threading.current_thread().name = name

        self.assertFalse(thread.is_alive())

    def test_only_a_change_is_sent(self) -> None:
        with patch.object(self.publisher, "publish") as publish:
            swap_runtime_config(self.app, make_config())
            publish.assert_not_called()

            swap_runtime_config(self.app, make_config(local_mode=True))
            publish.assert_called_once_with("config/local_mode", True)

            swap_runtime_config(self.app, make_config(local_mode=True))
            publish.assert_called_once()


class TestEmbeddings(LocalModeTest):
    def setUp(self) -> None:
        super().setUp()
        self.client.embed.return_value = [np.ones(768, np.float32)]
        self.manager = GenAIClientManager(self.config)
        self.embeddings = Embeddings.__new__(Embeddings)
        self.embeddings.config = self.config
        self.embeddings.db = MagicMock()
        self.embeddings.requestor = MagicMock()
        self.embeddings.genai_embedding = GenAIEmbedding(self.manager)
        self.embeddings.text_embedding = lambda texts: self.embeddings.genai_embedding(
            texts, embedding_type="text"
        )

        for name in ("text_inference_speed", "text_eps"):
            setattr(self.embeddings, name, MagicMock())

    def switch(self, local_mode: bool) -> None:
        self.config.local_mode = local_mode
        self.manager.update_config(self.config)

    def test_asks_again_when_it_may(self) -> None:
        self.assertTrue(self.embeddings.is_ready())
        self.embeddings.embed_description("a", "a red car")
        self.client.embed.assert_called_once()

        self.switch(True)
        self.assertFalse(self.embeddings.is_ready())

        with self.assertRaises(ValueError):
            self.embeddings.embed_description("a", "a red car")

        self.client.embed.assert_called_once()

        self.switch(False)
        self.embeddings.embed_description("a", "a red car")
        self.assertEqual(self.client.embed.call_count, 2)

    def test_a_model_on_this_server_is_always_ready(self) -> None:
        self.embeddings.genai_embedding = None
        self.switch(True)
        self.assertTrue(self.embeddings.is_ready())

    def test_keeps_the_index_if_there_cannot_be_a_new_one(self) -> None:
        """It took somebody hours to build, and nobody could fill it again."""
        self.switch(True)

        with self.assertLogs("frigate.embeddings", "ERROR"):
            self.embeddings.reindex()

        self.embeddings.db.drop_embeddings_tables.assert_not_called()
        self.assertEqual(
            self.embeddings.requestor.send_data.call_args.args[1]["status"], "failed"
        )

    def test_a_trigger_without_an_embedding_waits(self) -> None:
        self.switch(True)
        trigger = SimpleNamespace(type="description", data="a red car")

        with self.assertLogs("frigate.embeddings", "WARNING") as logs:
            embedding = self.embeddings._calculate_trigger_embedding(
                trigger, "red", "front"
            )

        self.assertEqual(embedding, b"")
        self.assertIn("red", logs.output[0])

        # comparing something with nothing would fail for each object
        self.config.cameras["front"].semantic_search.triggers = {
            "red": TriggerConfig(type="description", data="a red car")
        }
        processor = SemanticTriggerProcessor.__new__(SemanticTriggerProcessor)
        processor.config = self.config
        processor.desc_stats = MagicMock(normalize=lambda values, save_stats: values)
        processor.db = MagicMock()
        processor.db.execute_sql.return_value.fetchone.return_value = (
            np.ones(768, np.float32).tobytes(),
        )

        with patch("frigate.data_processing.post.semantic_trigger.Trigger") as model:
            query = model.select.return_value.where.return_value.dicts.return_value
            query.iterator.return_value = [
                {
                    "camera": "front",
                    "name": "red",
                    "type": "description",
                    "data": "a red car",
                    "threshold": 0.5,
                    "embedding": embedding,
                }
            ]
            processor.process_data(
                {"event_id": "a", "camera": "front", "type": "text"},
                PostProcessDataEnum.tracked_object,
            )

    def test_a_text_from_a_model_at_home_is_kept(self) -> None:
        self.switch(True)
        nearby = MagicMock()
        nearby.description_client.generate_object_description.return_value = "a car"
        nearby.transcribe_client.transcribe.return_value = "hello"

        described = ObjectDescriptionProcessor.__new__(ObjectDescriptionProcessor)
        described.object_desc_speed = described.object_desc_dps = MagicMock()
        heard = AudioTranscriptionPostProcessor.__new__(AudioTranscriptionPostProcessor)
        heard._use_genai = True

        for processor in (described, heard):
            processor.config = self.config
            processor.requestor = MagicMock()
            processor.embeddings = self.embeddings
            processor.genai_manager = nearby

        event = {"id": "a", "camera": "front", "start_time": 1.0, "data": {}}
        request = {"event_id": "a", "camera": "front", "event": event}

        with (
            self.assertNoLogs("frigate", "WARNING"),
            patch(
                "frigate.data_processing.post.audio_transcription."
                "get_audio_from_recording",
                return_value=b"sound",
            ),
        ):
            described._genai_embed_description(
                SimpleNamespace(id="a", camera="front"), []
            )
            heard.process_data(request, PostProcessDataEnum.tracked_object)

        for processor, text in ((described, "a car"), (heard, "hello")):
            [call] = processor.requestor.send_data.call_args_list
            self.assertEqual(call.args[1]["description"], text)

        # it can't be found by its meaning until somebody builds the index again
        self.client.embed.assert_not_called()

    def test_requests_get_no_answer_and_no_noise(self) -> None:
        self.switch(True)
        maintainer = EmbeddingMaintainer.__new__(EmbeddingMaintainer)
        maintainer.config = self.config
        maintainer.embeddings = self.embeddings
        maintainer.realtime_processors = []
        maintainer.post_processors = []
        maintainer.embeddings_responder = MagicMock()
        maintainer._process_requests()
        handle = maintainer.embeddings_responder.check_for_request.call_args.args[0]

        with self.assertNoLogs("frigate.embeddings", "WARNING"):
            for topic, data in (
                (EmbeddingsRequestEnum.generate_search, "a red car"),
                (EmbeddingsRequestEnum.embed_description, {}),
                (EmbeddingsRequestEnum.embed_thumbnail, {}),
                (EmbeddingsRequestEnum.reindex, {}),
            ):
                self.assertIsNone(handle(topic.value, data))

            # neither do the ones that come from the cameras
            maintainer._embed_thumbnail("a", b"picture")

        self.client.embed.assert_not_called()


class TestWatch(LocalModeTest):
    def test_ends_with_a_reason(self) -> None:
        """Nobody would know otherwise that nobody is looking any more."""
        manager = GenAIClientManager(self.config)
        frames = MagicMock()
        frames.get_current_frame.return_value = np.zeros((8, 8, 3), np.uint8)
        job = VLMWatchJob(camera="front", condition="a parcel", max_duration_minutes=5)

        with (
            patch("frigate.jobs.vlm_watch.InterProcessRequestor"),
            patch("frigate.jobs.vlm_watch.DetectionSubscriber") as subscriber,
        ):
            watch = VLMWatchRunner(
                job, self.config, threading.Event(), frames, manager, MagicMock()
            )

        def switch(timeout: float) -> None:
            self.config.local_mode = True
            manager.update_config(self.config)

        subscriber.return_value.check_for_update = switch
        self.client.chat_with_tools.return_value = {
            "content": '{"condition_met": false, "next_run_in": 1, "reasoning": "-"}'
        }

        with self.assertLogs("frigate.jobs.vlm_watch", "WARNING"):
            watch.start()
            watch.join(10)

        self.assertFalse(watch.is_alive())
        self.assertEqual(job.status, JobStatusTypesEnum.failed)
        self.assertIn("Local mode is on", job.error_message)
        self.client.chat_with_tools.assert_called_once()


class TestSpeech(LocalModeTest):
    def test_quiet_while_nobody_may_be_asked(self) -> None:
        manager = GenAIClientManager(self.config)
        self.client.transcribe.return_value = "hello"
        processor = AudioTranscriptionRealTimeProcessor(
            config=self.config,
            camera_config=self.config.cameras["front"],
            requestor=MagicMock(),
            model_runner=None,
            metrics=MagicMock(),
            stop_event=threading.Event(),
            genai_manager=manager,
        )
        hear = processor._AudioTranscriptionRealTimeProcessor__process_audio_genai
        sound = np.full(15600, 9000, np.int16)

        while not self.client.transcribe.called:
            hear(sound)

        self.config.local_mode = True
        manager.update_config(self.config)
        self.client.transcribe.reset_mock()

        with self.assertNoLogs("frigate.data_processing", "WARNING"):
            # what somebody said before stays, and is over
            self.assertEqual(hear(sound), ("hello", True))
            processor.reset()

            for _ in range(20):
                self.assertIsNone(hear(sound))

        self.client.transcribe.assert_not_called()

        recorded = AudioTranscriptionPostProcessor.__new__(
            AudioTranscriptionPostProcessor
        )
        recorded.config = self.config
        recorded.genai_manager = manager
        transcribe = recorded._AudioTranscriptionPostProcessor__transcribe_audio_genai

        with self.assertNoLogs("frigate.data_processing", "WARNING"):
            self.assertIsNone(transcribe(b"sound"))


if __name__ == "__main__":
    unittest.main()
