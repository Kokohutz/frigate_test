"""What the devices that show the UI do for one camera."""

import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from multiprocessing.synchronize import Event as MpEvent
from typing import Any

import numpy as np

from frigate.browser_detection.cover import Cover
from frigate.browser_detection.looks import Detection, DeviceLooks
from frigate.browser_detection.seen import SeenObjects
from frigate.camera.resting import MAX_COVERED_AGE, RestNotes, rest_limit
from frigate.config import CameraConfig
from frigate.detectors.detector_config import ModelConfig
from frigate.model_library.camera import LibraryLooks
from frigate.track import Claim, ObjectTracker, Sight
from frigate.util.builtin import EventsPerSecond
from frigate.util.matching import Box

# what a camera's own detector returns at least
MIN_SCORE = 0.4

# marks the events of objects that the server couldn't find itself
FOUND_BY_DEVICE = "device"

# Without an own detector, tracked objects are expected to go on as before while nobody
# answers, but only for so many seconds
MAX_UNANSWERED = 10.0

# seconds to wait for the next message until checking whether the device is still there
LISTEN_TIME = 0.1


class DeviceHelp:
    """Lets devices look for a camera and uses what they see in the live view."""

    def __init__(
        self,
        name: str,
        camera_config: CameraConfig,
        model_config: ModelConfig,
        device_models: dict[str, set[str]],
        is_alone: bool = False,
    ) -> None:
        """Set up in the process that detects for the camera.

        Args:
            name: The camera's name
            camera_config: Its config, which may change
            model_config: The model that the camera runs on
            device_models: The kinds of devices that can stand in for that model,
                with the labels that they know
            is_alone: Whether the server doesn't detect at all, so that only devices do
        """
        self.is_alone = is_alone
        # since when no look was answered
        self.unanswered_since: float | None = None
        self.camera_config = camera_config
        self.model_config = model_config
        self.looks = DeviceLooks(
            name, model_config.input_pixel_format, device_models, is_alone
        )
        self.seen = SeenObjects(camera_config)
        # models that find further kinds of things
        self.library = LibraryLooks(camera_config, self.looks)
        # looks that devices did instead of the camera's own detector
        self.fps = EventsPerSecond()
        self.fps.start()
        self.now = 0.0
        # labels and boxes of tracked objects that are only known from devices
        self.added: set[tuple[str, Box]] = set()
        # what the server's own detector has found in the current frame
        self.found: list[tuple[Any, ...]] = []

        # what devices follow in the live view. Whether that's enough for the camera to
        # rest, and whether the frame is one of a camera that does, so that a device has
        # to say what was in between
        self.cover = Cover(camera_config)
        self.is_covered = False
        self.fills_gap = False

    def _hear(self, notes: RestNotes, wait: float = 0.0) -> None:
        """Take in what devices tell, and note whether the camera gets by with that."""
        self.cover.hear(self.looks.take_tracked(wait))
        notes.is_covered = self._can_be_covered(notes) and self.cover.is_on(time.time())
        notes.followed_at = self.cover.followed_at if notes.is_covered else 0

    def listen(self, notes: RestNotes) -> None:
        """Hear what devices tell while there is no frame, and wake the camera for it.

        Args:
            notes: The camera's notes
        """
        was_covered = bool(notes.is_covered)
        self._hear(notes)

        if not notes.resting:
            return

        if notes.is_covered:
            came_at = self.cover.call(time.time())

            if came_at is not None:
                notes.busy_at = max(notes.busy_at, came_at)
        elif was_covered and notes.moving_at >= notes.looked_at:
            # nobody else follows it any more
            notes.busy_at = time.time()

    def settle(
        self,
        has_news: bool,
        frame: np.ndarray,
        frame_time: float,
        notes: RestNotes,
        stop_event: MpEvent,
    ) -> bool:
        """Find out whether the camera needs all pictures, with the help of devices.

        If it rests, this waits until they have told everything up to the frame.

        Args:
            has_news: Whether there's something in the frame that the server didn't know
            frame: The I420 frame
            frame_time: The frame's time
            notes: The camera's notes
            stop_event: Set when the camera is to stop

        Returns:
            Whether there's something that no device follows, or that was gone again
            before this frame
        """
        is_resting = frame_time == notes.looked_at
        self.looks.want_tracks(self._can_be_covered(notes))
        self.cover.see(frame_time, frame)
        self._hear(notes)

        # it's only news that something moves if no device follows anything
        while (
            is_resting
            and notes.is_covered
            and (not has_news or self.cover.is_following)
            and not self.cover.reaches(frame_time)
            and not stop_event.is_set()
        ):
            if time.time() - frame_time > MAX_COVERED_AGE:
                self.cover.fail(time.time())

            self._hear(notes, LISTEN_TIME)
            has_news |= bool(notes.is_alarmed)

        self.is_covered = bool(notes.is_covered) and (
            not is_resting or self.cover.has_told(frame_time)
        )
        self.fills_gap = self.is_covered and is_resting

        if self.fills_gap and self.cover.is_anyone_missing(frame_time):
            return True

        return has_news and not (self.is_covered and self.cover.is_following)

    def _can_be_covered(self, notes: RestNotes) -> bool:
        """Whether it would help the camera if a device follows everything."""
        config = self.camera_config
        return (
            notes.decodes > 0
            and rest_limit(config) > 0
            and config.detect.cpu_saver.rest_while_watched
            and config.detect.enabled
            # any of the pictures might be the one where these can be read
            and not config.face_recognition.enabled
            and not config.lpr.enabled
        )

    def start_frame(self, frame_time: float) -> None:
        """Catch up with the devices before a frame."""
        self.looks.set_labels(self._labels())
        reports = self.looks.take_reports()

        if self.fills_gap:
            # these say what was when, so it doesn't have to be found out
            self.now = frame_time
            self.cover.catch_up(frame_time)
        else:
            self.now = time.monotonic()
            self.seen.note(reports, self.now)

    @property
    def _seen(self) -> SeenObjects:
        """What devices see at the time of the current frame."""
        return self.cover.seen if self.fills_gap else self.seen

    def follow(self, tracker: ObjectTracker, notes: RestNotes | None = None) -> None:
        """Tell a tracker where its objects were in the frames that were left out.

        Args:
            tracker: What knows the objects as they were in the last frame
            notes: The camera's notes if there is no new frame yet, to tell as much as
                devices know already. Otherwise everything until the current one
        """
        if notes is None:
            is_known, until = self.fills_gap, self.now
        else:
            is_known, until = bool(notes.resting and notes.is_covered), None

        if is_known:
            for moment, boxes in self.cover.steps(until, tracker.tracked_objects):
                tracker.follow(moment, boxes)

    def places(self, tracked_objects: Mapping[str, dict[str, Any]]) -> dict[str, Sight]:
        """Tell where objects have got to while the camera rested.

        Args:
            tracked_objects: What the server tracks, as it was in the last frame

        Returns:
            Where devices have seen them last, by their IDs
        """
        return self.cover.places(self.now, tracked_objects) if self.fills_gap else {}

    def claims(self, detections: Sequence[tuple[Any, ...]]) -> dict[Box, Claim]:
        """Tell who is who after the camera rested.

        Args:
            detections: Everything that is in the frame

        Returns:
            What devices know about them, by their boxes
        """
        return self.cover.claims(self.now, detections) if self.fills_gap else {}

    @property
    def is_nobody_there(self) -> bool:
        """Whether nobody at all can look at pictures of the camera right now."""
        return self.is_alone and not self.looks.can_look

    @property
    def has_given_up(self) -> bool:
        """Whether there was no answer for too long to know what's still there."""
        return (
            self.unanswered_since is not None
            and time.monotonic() - self.unanswered_since > MAX_UNANSWERED
        )

    def skip(self) -> None:
        """Note that nobody can look where it would be necessary."""
        self.looks.want()

        if self.unanswered_since is None:
            self.unanswered_since = time.monotonic()

    def detect(
        self,
        pictures: Sequence[np.ndarray],
        regions: Sequence[Box],
        detect_here: Callable[[np.ndarray], list[Detection]],
    ) -> list[list[Detection] | None]:
        """Find the objects in regions of the frame.

        Args:
            pictures: The regions as input for the camera's own detector
            regions: Where they are in the frame
            detect_here: Runs the camera's own detector

        Returns:
            Labels, scores and boxes relative to the region, for each of them, or None
            if nobody has looked there
        """
        results: list[list[Detection] | None] = [None for _ in pictures]

        for index, found in self.looks.look(pictures, MIN_SCORE):
            if found is None and self.is_alone:
                self.skip()
                # this only shows how quick a device is
                self.looks.check(pictures[index], regions[index], [])
                continue

            if found is None:
                found = detect_here(pictures[index])
                self.looks.check(pictures[index], regions[index], found)
            else:
                self.fps.update()
                self.unanswered_since = None

            results[index] = self._with_agreed_scores(found, regions[index])

        return results

    def _with_agreed_scores(
        self, found: list[Detection], region: Box
    ) -> list[Detection]:
        left, top, right, bottom = region
        width, height = right - left, bottom - top
        scores = self._seen.agreed_scores(
            [
                (
                    label,
                    score,
                    (
                        round(left + box[1] * width),
                        round(top + box[0] * height),
                        round(left + box[3] * width),
                        round(top + box[2] * height),
                    ),
                )
                for label, score, box in found
            ],
            self.now,
        )
        return [(label, score, box) for (label, _, box), score in zip(found, scores)]

    def where_to_look(
        self, tracked_objects: Iterable[dict[str, Any]]
    ) -> list[tuple[str, Box]]:
        """Return labels and boxes of what devices see and the server doesn't track.

        Args:
            tracked_objects: What the server tracks already
        """
        return self._seen.where_to_look(tracked_objects, self.now)

    def missed(
        self,
        detections: Sequence[tuple[Any, ...]],
        tracked_objects: Mapping[str, dict[str, Any]],
    ) -> list[tuple[Any, ...]]:
        """Return detections of what the server can't find, but devices see for certain.

        Args:
            detections: Everything that the server knows to be in the frame
            tracked_objects: What it tracks
        """
        known = (
            self.cover.vouch(self.now, detections, tracked_objects)
            if self.fills_gap
            else []
        )
        return known + self._seen.missed([*detections, *known], self.now, self.added)

    def mark(
        self,
        tracked_objects: Iterable[dict[str, Any]],
        found: Iterable[tuple[Any, ...]],
        missed: Iterable[tuple[Any, ...]],
    ) -> None:
        """Remember which objects are only known from devices.

        Args:
            tracked_objects: What the server tracks, where this is noted
            found: What its own detector has just found
            missed: What was added on the word of devices
        """
        self.found = list(found)
        own = {(detection[0], detection[2]) for detection in self.found}
        added = {(detection[0], detection[2]) for detection in missed}
        self.added = set()

        for obj in tracked_objects:
            key = (obj["label"], obj["box"])

            if key in own:
                obj["found_by"] = None
            elif key in added:
                # unless the server has found it before
                obj.setdefault("found_by", FOUND_BY_DEVICE)

            if obj.get("found_by") == FOUND_BY_DEVICE:
                self.added.add(key)

    def note(
        self,
        frame_time: float,
        tracked_objects: Mapping[str, dict[str, Any]],
        others: Sequence[tuple[str | None, Box]],
        notes: RestNotes,
    ) -> None:
        """Compare what the server knows after a frame with what devices follow.

        Args:
            frame_time: The frame's time
            tracked_objects: Everything that the server tracks now
            others: What doesn't just stand around there, with IDs or None if the server
                isn't sure of it yet
            notes: The camera's notes, where it says if anything is going on that needs
                all pictures
        """
        self.cover.note(frame_time, tracked_objects, self.found, others, self.fills_gap)
        self.found = []

        if self.is_covered:
            notes.busy_at = max(notes.busy_at, self.cover.alone_at)
        elif others:
            notes.busy_at = frame_time

    def _labels(self) -> set[str]:
        """What the camera's own detector looks for."""
        tracked = self.camera_config.objects.track
        attributes = {
            attribute
            for label in tracked
            for attribute in self.model_config.attributes_map.get(label, [])
        }
        return {*tracked, *attributes} & set(self.model_config.merged_labelmap.values())
