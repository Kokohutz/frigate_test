"""Tells the rest of Frigate about sounds that could be heard a moment ago.

They take the same way as those that the server detects live, see frigate.events.audio. So
they become events, and show up in the review list, in Home Assistant and in messages.
"""

import time
from collections.abc import Sequence
from typing import NamedTuple

from frigate.comms.detections_updater import DetectionPublisher, DetectionTypeEnum
from frigate.comms.inter_process import InterProcessRequestor
from frigate.config import FrigateConfig
from frigate.const import UPDATE_AUDIO_ACTIVITY
from frigate.sounds.kinds import SoundEnum


class NamedSound(NamedTuple):
    """A sound that was recognized."""

    label: SoundEnum
    # from 0 to 1, see frigate.sounds.kinds.get_score
    score: float
    # when it could be heard, in seconds since the epoch
    start: float
    end: float


class SoundReporter:
    """Passes sounds on. Each thread needs its own."""

    def __init__(self, requestor: InterProcessRequestor) -> None:
        self.requestor = requestor
        self.publisher = DetectionPublisher(DetectionTypeEnum.audio.value)
        # when each sound of each camera that may go on could be heard the last time
        self.going_on: dict[tuple[str, SoundEnum], float] = {}

    def report(
        self, camera: str, sounds: Sequence[NamedSound], loudness: float
    ) -> None:
        """Tell about sounds.

        Args:
            camera: Where they were recorded
            sounds: What could be heard. One that goes on is still the same if it's
                reported again in time
            loudness: dBFS of the loudest moment
        """
        for sound in sounds:
            for moment in (sound.start, sound.end):
                self.publisher.publish((camera, moment, loudness, [sound.label.value]))

            key = camera, sound.label
            self.going_on[key] = max(sound.end, self.going_on.get(key, 0))

        self.requestor.send_data(
            UPDATE_AUDIO_ACTIVITY,
            {camera: {"detections": [list(sound) for sound in sounds]}},
        )

    def let_end(self, config: FrigateConfig) -> None:
        """Let those end that haven't been heard for a while.

        Nobody else looks after them, so this has to be called every few seconds.

        Args:
            config: The whole config, as it is now
        """
        now = time.time()
        over = [
            (camera, label)
            for (camera, label), heard_at in self.going_on.items()
            if camera not in config.cameras
            or now - heard_at > config.cameras[camera].audio.max_not_heard
        ]

        if not over:
            return

        self.requestor.send_data(
            UPDATE_AUDIO_ACTIVITY, {camera: {"detections": []} for camera, _ in over}
        )

        for key in over:
            del self.going_on[key]

    def stop(self) -> None:
        self.publisher.stop()
