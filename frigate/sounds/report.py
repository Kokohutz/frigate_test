"""Tells the rest of Frigate about sounds that could be heard a moment ago.

They take the same way as those that the server detects live, see frigate.events.audio. So
they become events, and show up in the review list, in Home Assistant and in messages.
"""

from collections.abc import Sequence
from typing import NamedTuple

from frigate.comms.detections_updater import DetectionPublisher, DetectionTypeEnum
from frigate.comms.inter_process import InterProcessRequestor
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

        self.requestor.send_data(
            UPDATE_AUDIO_ACTIVITY,
            {camera: {"detections": [list(sound) for sound in sounds]}},
        )

    def let_end(self, cameras: Sequence[str]) -> None:
        """Let those end that haven't been heard for a while."""
        self.requestor.send_data(
            UPDATE_AUDIO_ACTIVITY, {camera: {"detections": []} for camera in cameras}
        )

    def stop(self) -> None:
        self.publisher.stop()
