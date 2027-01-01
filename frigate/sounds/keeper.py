"""Makes events of the sounds that others have recognized."""

import contextlib
import logging
import threading
import time
from collections.abc import Callable, Sequence
from queue import Empty, Full, Queue
from typing import NamedTuple, cast

from frigate.comms.inter_process import InterProcessRequestor
from frigate.config import CameraConfig, FrigateConfig
from frigate.review.late import NoPicture
from frigate.sounds import save, worklist
from frigate.sounds.report import NamedSound, SoundReporter

logger = logging.getLogger(__name__)

# what could be heard until so many seconds ago is news
RECENT = 120.0
# After that many seconds, the event of a sound is there, with its first picture
TIME_TO_SAVE = 2.0
# seconds between looking for recordings that nobody has listened to in time
GIVE_UP_INTERVAL = 3600.0
# and how often there's something to do as long as there's a sound that may go on
TICK = 1.0
# there's never that much to hear at once, unless saving doesn't work
MAX_WAITING = 1000


class _Heard(NamedTuple):
    camera: str
    sound: NamedSound
    loudness: float


class SoundKeeper:
    """Takes in sounds from anywhere, and has its own thread to save them."""

    def __init__(self, get_config: Callable[[], FrigateConfig]) -> None:
        """Set up without doing anything.

        Args:
            get_config: Gets the whole config, as others may replace it
        """
        self.get_config = get_config
        # None only wakes the thread up
        self.heard: Queue[_Heard | None] = Queue(MAX_WAITING)
        # those that are news, and when their events should be there
        self.reported: list[tuple[float, _Heard]] = []
        # most of the time, there's nothing to report
        self.reporter: SoundReporter | None = None
        self.given_up_at = time.monotonic()
        self.stopping = threading.Event()
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        self.stopping.clear()
        self.thread = threading.Thread(
            target=self._run, name="sound_keeper", daemon=True
        )
        self.thread.start()

    def close(self) -> None:
        self.stopping.set()

        if self.thread is not None:
            with contextlib.suppress(Full):
                self.heard.put_nowait(None)

            self.thread.join(timeout=5)
            self.thread = None

    def take(self, camera: str, sounds: Sequence[NamedSound], loudness: float) -> None:
        """Keep sounds, which happens soon after.

        Args:
            camera: Where they could be heard
            sounds: What could be heard, in the order of their time
            loudness: dBFS of the loudest second
        """
        for sound in sounds:
            try:
                self.heard.put_nowait(_Heard(camera, sound, loudness))
            except Full:
                logger.error("Too many sounds at once, leaving out %s", sound.label)

    def _run(self) -> None:
        while not self.stopping.is_set():
            is_going_on = bool(
                self.reported or (self.reporter and self.reporter.going_on)
            )

            try:
                heard = self.heard.get(
                    timeout=TICK if is_going_on else GIVE_UP_INTERVAL
                )
            except Empty:
                heard = None

            if self.stopping.is_set():
                break

            try:
                self.work(heard)
            except Exception:
                logger.exception("Unable to keep a sound")

        if self.reporter is not None:
            self.reporter.stop()
            self.reporter.requestor.stop()
            self.reporter = None

    def work(self, heard: _Heard | None) -> None:
        """Do what's due.

        Args:
            heard: The next sound, if there's one
        """
        if heard is not None:
            self._keep(heard)

        self._show_moments()

        if self.reporter is not None:
            self.reporter.let_end(self.get_config())

        now = time.monotonic()

        if now - self.given_up_at >= GIVE_UP_INTERVAL:
            self.given_up_at = now
            worklist.give_up(self._get_measured())

    def _report(self, heard: _Heard) -> None:
        if self.reporter is None:
            # it belongs to the thread that has made it
            self.reporter = SoundReporter(InterProcessRequestor())

        self.reporter.report(heard.camera, [heard.sound], heard.loudness)

    def _get_measured(self) -> list[str]:
        """Get the cameras whose loudness the server measures by itself."""
        cameras = self.get_config().cameras
        return [name for name, camera in cameras.items() if camera.audio.enabled]

    def _keep(self, heard: _Heard) -> None:
        """Find out whether a sound is news, and save it."""
        sound = heard.sound
        config = self.get_config()
        camera_config = config.cameras.get(heard.camera)

        if camera_config is None:
            return

        known = save.find_known(camera_config, sound)
        now = time.time()

        if known is None:
            if sound.end > now - RECENT:
                self._report(heard)
                self.reported.append((now + TIME_TO_SAVE, heard))
            else:
                self._save(camera_config, sound, config)

            return

        known_start, known_end = cast(
            tuple[float, float | None], (known.start_time, known.end_time)
        )

        if known_end is None and sound.start >= known_start:
            # others are keeping track of it, and have to know that it goes on
            self._report(heard)
        else:
            save.save_longer(camera_config, sound, known)

    def _save(
        self, camera_config: CameraConfig, sound: NamedSound, config: FrigateConfig
    ) -> None:
        try:
            save.save_sound(camera_config, sound, config.ffmpeg)
        except NoPicture as e:
            # it was deleted in the meantime, so there's nothing to listen to either
            logger.debug("Leaving out %s: %s", sound.label, e)

    def _show_moments(self) -> None:
        """Give the events of what was news their own pictures."""
        now = time.time()
        due = [heard for at, heard in self.reported if at <= now]
        self.reported = [(at, heard) for at, heard in self.reported if at > now]

        for camera, sound, _ in due:
            config = self.get_config()

            if (camera_config := config.cameras.get(camera)) is None:
                continue

            try:
                save.show_moment(camera_config, sound, config.ffmpeg)
            except NoPicture as e:
                # whoever hears it live is faster than the recording
                logger.debug("No picture of %s: %s", sound.label, e)
