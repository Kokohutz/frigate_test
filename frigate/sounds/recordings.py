"""Listens to new recordings, in the process that saves them.

That's the only place where every recording is touched once, and while it's still in
memory. It takes a few milliseconds for each.
"""

import asyncio
import logging
import os
from concurrent.futures import ThreadPoolExecutor

from frigate.comms.inter_process import InterProcessRequestor
from frigate.config import FrigateConfig
from frigate.const import CACHE_DIR
from frigate.sounds.ear import REMARKABLE, Ear, Heard
from frigate.sounds.kinds import KINDS, SoundEnum
from frigate.sounds.report import NamedSound, SoundReporter
from frigate.sounds.rhythm import RATE
from frigate.sounds.track import OtherSound, read_sound

logger = logging.getLogger(__name__)

# is there while a recording is decoded
MARK = "listening"
# How sure it is that a rhythm is the one of an alarm. Others could imitate it
RHYTHM_SCORE = 0.9


class RecordingListener:
    """Rates how recordings sound, and tells others about alarms."""

    def __init__(self, config: FrigateConfig, requestor: InterProcessRequestor) -> None:
        self.config = config
        self.ear = Ear()
        self.reporter = SoundReporter(requestor)
        # one recording after the other, or there would be less time for saving them
        self.executor = ThreadPoolExecutor(1, "recording_listener")
        self.mark = os.path.join(CACHE_DIR, MARK)
        self.has_failed = False
        self.is_off = self._was_interrupted()

    def _was_interrupted(self) -> bool:
        """Find out whether this process has ended because of a recording's sound."""
        try:
            os.remove(self.mark)
        except OSError:
            return False

        logger.error(
            "Recording has stopped while listening to a recording. "
            "Sounds won't be recognized until Frigate starts again"
        )
        return True

    async def listen(self, camera: str, path: str, start: float) -> Heard | None:
        """Find out what a recording sounds like, and tell others about an alarm in it.

        Args:
            camera: Whose recording it is. They have to come in their order
            path: The file
            start: When it starts, in seconds since the epoch

        Returns:
            None if it has no sound, or if nobody wants to know
        """
        sounds = self.config.cameras[camera].sounds

        if self.is_off or not sounds.enabled or not sounds.listen:
            self.ear.forget(camera)
            return None

        loop = asyncio.get_running_loop()

        try:
            heard = await loop.run_in_executor(
                self.executor, self._listen, camera, path, start
            )

            if heard.alarm and heard.alarm.label in sounds.listen:
                self._report(camera, heard)
        except OtherSound as e:
            logger.debug(f"Unable to listen to {path}: {e}")
            return None
        except Exception as e:
            # no sound is worth losing a recording
            logger.log(
                logging.DEBUG if self.has_failed else logging.WARNING,
                f"Unable to listen to {path}: {e!r}",
            )
            self.has_failed = True
            return None

        return heard

    def _listen(self, camera: str, path: str, start: float) -> Heard:
        # takes a lot of memory, so only if there's something to listen to
        from frigate.sounds.decode import decode

        sound = read_sound(path)

        # It's C code that reads what a camera has sent. If that ends this process, the
        # recording would still be there, and the same would happen again and again
        with open(self.mark, "w"):
            pass

        try:
            samples = decode(sound.data, RATE)
        finally:
            os.remove(self.mark)

        return self.ear.listen(camera, start, samples)

    def _report(self, camera: str, heard: Heard) -> None:
        if heard.alarm is None:
            return

        label, start, end = heard.alarm
        logger.info(f"The rhythm of a {label} can be heard on {camera}")
        sound = NamedSound(SoundEnum(label), RHYTHM_SCORE, start, end)
        self.reporter.report(camera, [sound], heard.loudness)

    def let_end(self) -> None:
        """Let alarms end that have stopped. This has to be called every few seconds."""
        self.reporter.let_end(self.config)

    def get_rating(self, camera: str, heard: Heard | None) -> float | None:
        """Tell how important it is that somebody names what's in a recording.

        Returns:
            None if there's nothing to do
        """
        if heard is None or heard.rating <= 0:
            return None

        # the others don't need a model
        has_names = any(
            KINDS[label].classes for label in self.config.cameras[camera].sounds.listen
        )
        return round(heard.rating, 3) if has_names else None

    def stop(self) -> None:
        self.executor.shutdown()
        self.reporter.stop()


def get_level(heard: Heard | None) -> int:
    """Get the loudness of a recording if it has to be kept because of its sound.

    Returns:
        dBFS as a whole number, or 0
    """
    if heard is None or heard.alarm is None and heard.rating < REMARKABLE:
        return 0

    return min(-1, round(heard.loudness))
