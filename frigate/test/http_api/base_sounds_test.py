"""What tests need that are about the sound of recordings in the database."""

import os
import tempfile
import time
from typing import Any
from unittest.mock import patch

from frigate.config import FrigateConfig
from frigate.models import Event, Recordings, ReviewSegment, Timeline
from frigate.sounds import live, recognizer
from frigate.test.http_api.base_http_test import AuthTestClient, BaseTestHttp
from frigate.test.recordings import make_recording

MODEL = {
    "file": "sounds.onnx?v=abc",
    "size": 7,
    "id": "abc",
    "rate": 16000,
    "classes": 527,
}
PAGE = {"page": "phone"}


class SoundsTestCase(BaseTestHttp):
    def setUp(self) -> None:
        super().setUp([Event, Recordings, ReviewSegment, Timeline])
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.now = time.time()
        self.model = self.replace(recognizer, "get_sound_model")
        self.model.return_value = MODEL
        self.replace(live, "get_sound_model", self.model)

        for name in ("garden", "flo"):
            self.minimal_config["cameras"][name] = self.minimal_config["cameras"][
                "front_door"
            ]

    def replace(self, *what: Any) -> Any:
        """Use something else instead as long as the test takes."""
        patcher = patch.object(*what)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def configure(self, **sounds: Any) -> FrigateConfig:
        """Make a config with these settings for the sounds of all cameras."""
        return FrigateConfig(**self.minimal_config, sounds=sounds)

    def add_recording(
        self,
        id: str,
        age: float,
        rating: float | None = 1.0,
        camera: str = "front_door",
        sound_rate: int | None = 16000,
        level: int = 0,
    ) -> str:
        """Add a recording of ten seconds that has started so many seconds ago.

        Returns:
            Where it is
        """
        path = os.path.join(self.directory, f"{id}.mp4")
        make_recording(
            path,
            [b"picture"] * 10,
            range(0, 10, 2),
            duration=1,
            size=(640, 360),
            sound_rate=sound_rate,
        )
        Recordings.insert(
            id=id,
            camera=camera,
            path=path,
            start_time=self.now - age,
            end_time=self.now - age + 10,
            duration=10,
            motion=0,
            objects=0,
            dBFS=level,
            sound=rating,
            stream_type="main",
            has_audio=sound_rate is not None,
        ).execute()
        return path

    def add_event(
        self,
        id: str,
        label: str,
        age: float,
        end_age: float | None,
        camera: str = "front_door",
        **data: Any,
    ) -> None:
        """Add an event, by default one of a sound."""
        Event.insert(
            id=id,
            label=label,
            camera=camera,
            start_time=self.now - age,
            end_time=None if end_age is None else self.now - end_age,
            zones=[],
            has_clip=True,
            has_snapshot=True,
            data={"type": "audio", "score": 0.7, "top_score": 0.7, **data},
        ).execute()

    def get_levels(self) -> dict[str, tuple[float | None, int]]:
        """Get how much each recording stands out, and how loud it is."""
        return {
            str(recording.id): (recording.sound, recording.dBFS)
            for recording in Recordings.select()
        }

    def open_app(self, **sounds: Any) -> AuthTestClient:
        """Make the whole app. Nothing that it keeps gets saved, as its thread is off."""
        self.app = self.create_app()
        self.app.frigate_config = self.configure(**sounds)
        self.kept: list[Any] = []
        self.app.sound_recognizer.keep = self.kept.append
        return AuthTestClient(self.app)
