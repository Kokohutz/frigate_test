"""Makes events of the sounds that others have recognized."""

import contextlib
import json
import logging
import threading
import time
from collections.abc import Callable, Iterable
from queue import Empty, Full, Queue
from typing import Any, NamedTuple, cast

from frigate.comms.event_metadata_updater import (
    EventMetadataPublisher,
    EventMetadataTypeEnum,
)
from frigate.comms.inter_process import InterProcessRequestor
from frigate.config import CameraConfig, FrigateConfig
from frigate.review import late
from frigate.review.late import LateFind, NoPicture
from frigate.review.severity import get_sound_severity
from frigate.sounds import save, worklist
from frigate.sounds.kinds import ALIKE, LONGER, SURER, SoundEnum
from frigate.sounds.report import NamedSound, SoundReporter, may_go_on
from frigate.sounds.save import Moment

logger = logging.getLogger(__name__)

# What could be heard until so many seconds ago is live. Only somebody who listens to the
# camera itself is that fast
LIVE = 5.0
# and until so many seconds ago, it's news for everybody
NEWS = 600.0
# After that many seconds, the event of a sound is there, with its first picture
TIME_TO_SAVE = 2.0
# and if not, it's too late after that many
MAX_TIME_TO_SAVE = 15.0
# seconds between looking for recordings that nobody has listened to in time
GIVE_UP_INTERVAL = 3600.0
# and how often there's something to do as long as there's a sound that may go on
TICK = 1.0
# there's never that much to hear at once, unless saving doesn't work
MAX_WAITING = 1000
# What goes on in the next recording starts there at most so many seconds later
CUT = 1.0


class HeardSound(NamedTuple):
    """A sound that somebody has recognized."""

    camera: str
    sound: NamedSound
    # dBFS of the loudest second
    loudness: float


class _Reported(NamedTuple):
    """A sound that somebody else makes an event of."""

    heard: HeardSound
    # when that was
    since: float
    # when to look for it
    at: float


class SoundKeeper:
    """Takes in sounds from anywhere, and has its own thread to save them."""

    def __init__(self, get_config: Callable[[], FrigateConfig]) -> None:
        """Set up without doing anything.

        Args:
            get_config: Gets the whole config, as others may replace it
        """
        self.get_config = get_config
        # None only wakes the thread up
        self.heard: Queue[HeardSound | None] = Queue(MAX_WAITING)
        # those that are news, until their events are there
        self.reported: list[_Reported] = []
        # those that belong to one of these
        self.early: list[HeardSound] = []
        # most of the time, there's nothing to report
        self.requestor: InterProcessRequestor | None = None
        self.reporter: SoundReporter | None = None
        self.teller: EventMetadataPublisher | None = None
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

    def take(self, found: Iterable[HeardSound]) -> None:
        """Keep sounds, which happens soon after.

        Args:
            found: What somebody has recognized. A sound that goes on in the next
                recording is still the same one if both are in here
        """
        joined = _join(found, self.get_config())

        for heard in joined:
            others = [each.sound for each in joined if each.camera == heard.camera]

            if _is_mistaken(heard.sound, others):
                continue

            try:
                self.heard.put_nowait(heard)
            except Full:
                logger.error(
                    "Too many sounds at once, leaving out %s", heard.sound.label
                )

    def _run(self) -> None:
        while not self.stopping.is_set():
            is_going_on = bool(
                self.reported
                or self.early
                or (self.reporter and self.reporter.going_on)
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

        for publisher in (self.reporter, self.requestor, self.teller):
            if publisher is not None:
                publisher.stop()

        self.reporter = self.requestor = self.teller = None

    def work(self, heard: HeardSound | None) -> None:
        """Do what's due.

        Args:
            heard: The next sound, if there's one
        """
        if heard is not None:
            self._keep(heard)

        # one after the other, so that the others stay if something goes wrong
        for _ in range(len(self.reported)):
            self._follow_up(self.reported.pop(0))

        for _ in range(len(self.early)):
            self._keep(self.early.pop(0))

        if self.reporter is not None:
            self.reporter.let_end(self.get_config())

        now = time.monotonic()

        if now - self.given_up_at >= GIVE_UP_INTERVAL:
            self.given_up_at = now
            worklist.give_up(self._get_measured())

    def _connect(self) -> tuple[InterProcessRequestor, SoundReporter]:
        """Get what connects to others. It belongs to the thread that has made it."""
        if self.requestor is None or self.reporter is None:
            self.requestor = InterProcessRequestor()
            self.reporter = SoundReporter(self.requestor)

        return self.requestor, self.reporter

    def _get_measured(self) -> list[str]:
        """Get the cameras whose loudness the server measures by itself."""
        cameras = self.get_config().cameras
        return [name for name, camera in cameras.items() if camera.audio.enabled]

    def _keep(self, heard: HeardSound) -> None:
        """Find out whether a sound is news, and save it."""
        config = self.get_config()
        camera_config = config.cameras.get(heard.camera)

        if camera_config is None:
            return

        sound = heard.sound
        now = time.time()

        if _is_mistaken(sound, self._get_alike(heard)):
            return

        if sound.end > now - LIVE:
            # the camera still shows what it looks like, so others can do all of it
            _, reporter = self._connect()
            reporter.report(heard.camera, [sound], heard.loudness)
            return

        known = save.find_known(camera_config, sound)

        if known is None:
            if self._is_on_its_way(camera_config, heard):
                self.early.append(heard)
            elif sound.end > now - NEWS:
                _, reporter = self._connect()
                reporter.make_events(heard.camera, [sound])
                self.reported.append(_Reported(heard, now, now + TIME_TO_SAVE))
            else:
                self._save(camera_config, heard, config)

            return

        known_start, known_end = cast(
            tuple[float, float | None], (known.start_time, known.end_time)
        )

        if known_end is None and may_go_on(camera_config, sound.end):
            # others are keeping track of it, and have to know that it goes on
            _, reporter = self._connect()
            reporter.make_events(heard.camera, [sound])

        if known_end is not None or sound.start < known_start:
            save.save_longer(camera_config, sound, known)

        self._add_to_review(camera_config, heard, str(known.id))

    def _get_alike(self, heard: HeardSound) -> list[NamedSound]:
        """Get what's known from the same time and could be mistaken for a sound."""
        camera, sound, _ = heard

        if (label := ALIKE.get(sound.label)) is None:
            return []

        # some of them aren't saved yet
        return save.find_sounds(camera, label, sound.start - CUT, sound.end + CUT) + [
            other.sound for other, _, _ in self.reported if other.camera == camera
        ]

    def _is_on_its_way(self, camera_config: CameraConfig, heard: HeardSound) -> bool:
        """Whether a sound belongs to an event that isn't there yet."""
        gap = camera_config.audio.max_not_heard
        return any(
            other.camera == heard.camera
            and other.sound.label == heard.sound.label
            and other.sound.start <= heard.sound.end + gap
            and other.sound.end >= heard.sound.start - gap
            for other, _, _ in self.reported
        )

    def _save(
        self, camera_config: CameraConfig, heard: HeardSound, config: FrigateConfig
    ) -> None:
        """Save what could be heard long ago."""
        sound = heard.sound

        try:
            id, moment = save.save_sound(camera_config, sound, config.ffmpeg)
        except NoPicture as e:
            # it was deleted in the meantime, so there's nothing to listen to either
            logger.debug("Leaving out %s: %s", sound.label, e)
            return

        self._add_to_review(camera_config, heard, id, moment)

        if self.teller is None:
            self.teller = EventMetadataPublisher()

        # there may be a rule for messages that still wants to know
        self.teller.publish(
            (heard.camera, sound.label.value, id, sound.start),
            EventMetadataTypeEnum.late_sound.value,
        )

    def _follow_up(self, reported: _Reported) -> None:
        """Give the event of what was news its own picture, and show it for review."""
        heard, since, at = reported
        now = time.time()
        config = self.get_config()
        camera_config = config.cameras.get(heard.camera)

        if camera_config is None:
            return

        event = save.find_known(camera_config, heard.sound) if now >= at else None

        if event is None:
            # a server that's busy may take longer
            if now - since < MAX_TIME_TO_SAVE:
                self.reported.append(reported)

            return

        moment = None

        # it may also belong to an older one that others were just making
        if event.start_time == heard.sound.start:
            try:
                moment = save.show_moment(
                    camera_config, heard.sound, event, config.ffmpeg
                )
            except NoPicture as e:
                logger.debug("No picture of %s: %s", heard.sound.label, e)

        self._add_to_review(camera_config, heard, str(event.id), moment)

    def _add_to_review(
        self,
        camera_config: CameraConfig,
        heard: HeardSound,
        id: str,
        moment: Moment | None = None,
    ) -> None:
        """Show a sound in the review list, next to what happened at the same time.

        Args:
            camera_config: The settings of the camera
            heard: What could be heard
            id: Its event
            moment: What that looked like, if it may have to be shown on its own
        """
        camera, sound, loudness = heard
        severity = get_sound_severity(camera_config, sound.label.value)

        if severity is None:
            return

        found = LateFind(
            id,
            sound.start,
            sound.end,
            severity,
            sounds=[sound.label.value],
            # what's one event is also one item
            gap=camera_config.audio.max_not_heard,
        )

        if not late.is_going_on(camera, found):
            if (change := late.add_to_review(camera, found)) is not None:
                self._tell("update", change.before, change.after)
                return

            if moment is not None:
                item = late.add_review_item(camera, found, moment.picture, moment.time)
                self._tell("new", item, item)
                self._tell("end", item, item)
                return

            if not may_go_on(camera_config, sound.end):
                return

        # others keep track of what goes on, and make an item if there isn't one yet
        _, reporter = self._connect()
        reporter.add_to_review(camera, sound, loudness)

    def _tell(self, kind: str, before: dict[str, Any], after: dict[str, Any]) -> None:
        """Tell others about something for review, just like frigate.review does."""
        if after["end_time"] > time.time() - NEWS:
            requestor, _ = self._connect()
            requestor.send_data(
                "reviews", json.dumps({"type": kind, "before": before, "after": after})
            )


def _join(found: Iterable[HeardSound], config: FrigateConfig) -> list[HeardSound]:
    """Make one sound of those that were only cut by the end of a recording.

    Returns:
        What could be heard in front of cameras that are still there, in the order of
        its time
    """
    joined: dict[tuple[str, SoundEnum], list[HeardSound]] = {}

    for heard in sorted(found, key=_get_start):
        if (camera := config.cameras.get(heard.camera)) is None:
            continue

        sound = heard.sound
        same = joined.setdefault((heard.camera, sound.label), [])
        last = same[-1] if same else None

        if last and sound.start <= last.sound.end + camera.audio.max_not_heard:
            same[-1] = HeardSound(
                heard.camera,
                NamedSound(
                    sound.label,
                    max(last.sound.score, sound.score),
                    last.sound.start,
                    max(last.sound.end, sound.end),
                ),
                max(last.loudness, heard.loudness),
            )
        else:
            same.append(heard)

    return sorted((heard for same in joined.values() for heard in same), key=_get_start)


def _is_mistaken(sound: NamedSound, others: Iterable[NamedSound]) -> bool:
    """Whether it was rather one of the others, which sounds nearly the same."""
    length = sound.end - sound.start
    return any(
        other.label == ALIKE.get(sound.label)
        and other.start < sound.end + CUT
        and other.end > sound.start - CUT
        and (
            other.score > sound.score + SURER
            or (
                other.score >= sound.score - SURER
                and other.end - other.start >= LONGER * length
            )
        )
        for other in others
    )


def _get_start(heard: HeardSound) -> float:
    return heard.sound.start
