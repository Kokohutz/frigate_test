"""A camera's line to the devices that show the UI.

Those offer their GPU or CPU to the DeviceHub, which runs in the API process. Here a
camera asks for looks at its pictures, lets the answers be compared with those of its
own detector, and hears what the devices see in the live view.

A camera has to keep up with its frames. So it never waits long, and its own detector
does whatever nobody else does in time. Unless the server isn't meant to detect at
all: then it's worth to wait longer, and what nobody looks at has to wait.
"""

import base64
import json
import logging
import time
from collections import deque
from collections.abc import Iterator, Sequence
from enum import StrEnum
from typing import Any, NamedTuple

import cv2
import numpy as np
import zmq

from frigate.browser_detection.clock import center
from frigate.detectors.detector_config import PixelFormatEnum

logger = logging.getLogger(__name__)

HUB_SOCKET = "ipc:///tmp/cache/device_looks"

# the longest time in seconds that a camera waits for a look, and the shortest that
# is worth a try
MAX_WAIT = 0.15
MIN_WAIT = 0.02
# the same for a rented GPU, which is far away. Waiting for it needs no CPU
MAX_FAR_WAIT = 0.25
# the same if there's no own detector that could do it instead
MAX_LONE_WAIT = 0.6
# answers may take this much longer on their way from the hub
GRACE = 0.02
# the same if there's no own detector. Then a hub that is only late, because other
# programs use the CPU, must not be left alone, as nobody would look at anything
LONE_GRACE = 0.3
# the share of its time that a camera may spend waiting, and how much of it can be
# saved up for a busy frame
WAIT_SHARE = 0.5
MAX_CREDIT = 0.2
FAR_WAIT_SHARE = 0.75
MAX_FAR_CREDIT = 0.4
# how long to leave a hub alone that says nothing at all
MIN_SILENCE = 1.0
MAX_SILENCE = 60.0

# answers are compared where the own detector is sure of an object
SURE_SCORE = 0.7
TRIAL_INTERVAL = 0.5
# without an own detector, nothing is found until a device is known to be quick enough
LONE_TRIAL_INTERVAL = 0.1
# how often to tell that somebody should look, in seconds
WANT_INTERVAL = 1.0
# objects closer together than this many pixels may be the same one again
PLACE_SIZE = 64

# a compromise between detail and the time that Wi-Fi needs for it
JPEG_QUALITY = 80

# what blue, green and red are made of in video, whose luma goes from 16 to 235
YUV_TO_BGR = np.array(
    [
        [1.164, 2.018, 0.0, -276.9],
        [1.164, -0.391, -0.813, 135.5],
        [1.164, 0.0, 1.596, -222.9],
    ]
)

# label, score and box from 0 to 1 as top, left, bottom, right, like detectors give it
Detection = tuple[str, float, tuple[float, float, float, float]]


class LookState(StrEnum):
    """What a camera can expect from the devices."""

    none = "none"
    # they have yet to show how quick they are and whether they are right
    trial = "trial"
    ready = "ready"


class SeenObject(NamedTuple):
    """An object that a device sees in the live view."""

    # the device's own number for it, which stays the same
    number: int
    label: str
    score: float
    # left, top, right and bottom from 0 to 1
    box: tuple[float, float, float, float]
    has_moved: bool
    # whether the device believes that it's really there
    is_sure: bool = True


class SeenReport(NamedTuple):
    """Everything that a device sees on a camera at one time."""

    device: int
    objects: list[SeenObject]
    # the device has shown that it recognizes what the server does
    is_proven: bool


class TrackedLooks(NamedTuple):
    """What a device has tracked in the live view of a camera, look by look."""

    device: int
    # changes whenever the video on the device starts anew, None if the device has left
    stream: int | None
    # when the hub heard of it, by the clock of the server
    at: float
    # when each picture is shown in the video, and what was there
    looks: list[tuple[float, list[SeenObject]]]
    # a picture from that time, tiny, for a PictureClock, and when it's shown
    tiny_copy: tuple[float, np.ndarray] | None
    # the device doesn't show the camera anymore
    is_over: bool
    # what kind of device it is. Those of the same kind see the same
    make: str = ""


class DeviceLooks:
    """Lets the devices that show the UI look at pictures of a camera."""

    def __init__(
        self,
        camera: str,
        pixel_format: PixelFormatEnum,
        models: dict[str, set[str]],
        is_alone: bool = False,
    ) -> None:
        """Set up the line.

        Args:
            camera: The camera's name
            pixel_format: How the pictures for the own detector store their colors
            models: The kinds of devices, "gpu" and "cpu", that can take over looks
                from the own detector, with the labels that they know
            is_alone: Whether there is no own detector
        """
        self.is_alone = is_alone
        self.wanted_at = -WANT_INTERVAL
        self.pixel_format = pixel_format
        self.models = models
        self.kinds: list[str] | None = None
        self.state = LookState.none
        # every so many looks, the own detector shows what it would have found
        self.check_every = 1
        # whether a GPU that is far away helps
        self.is_far = False
        self.last_id = 0

        now = time.monotonic()
        self.credit = MAX_CREDIT
        self.credited_at = now
        self.silence = 0.0
        self.silent_until = now
        self.unchecked_looks = 0
        self.check_at: float | None = None
        self.reports: deque[SeenReport] = deque(maxlen=10)
        # whether devices are to tell everything that they track, and what they told
        self.wants_tracks = False
        self.tracked: deque[TrackedLooks] = deque(maxlen=100)
        # the models from the library that somebody can run for this camera, and what
        # they have found: which one, the number of the picture, and None or a list
        self.library: list[str] = []
        self.library_answers: deque[tuple[str, int, list[Any] | None]] = deque(
            maxlen=50
        )

        self.socket: zmq.Socket[bytes] = zmq.Context.instance().socket(zmq.DEALER)
        self.socket.setsockopt(zmq.IDENTITY, camera.encode())
        self.socket.setsockopt(zmq.LINGER, 0)
        # there may be no hub, which shouldn't fill the memory
        self.socket.setsockopt(zmq.SNDHWM, 10)
        self.socket.connect(HUB_SOCKET)

    def set_labels(self, labels: set[str]) -> None:
        """Set what the own detector looks for on this camera.

        Args:
            labels: Its labels that matter. Only devices that know them all get to
                look instead of it
        """
        kinds = [
            kind
            for kind, known in self.models.items()
            # without an own detector, some of them are better than none
            if labels <= known or (self.is_alone and labels & known)
        ]

        if kinds != self.kinds:
            self.kinds = kinds
            # the hub may still know another wish from before a restart
            self._send({"kinds": kinds, "wants_tracks": self.wants_tracks})

    @property
    def can_look(self) -> bool:
        """Whether it's any use to show pictures to devices."""
        return self.state != LookState.none and time.monotonic() >= self.silent_until

    def want(self) -> None:
        """Tell that there's something to look at, which may wake up a GPU."""
        now = time.monotonic()

        if now - self.wanted_at >= WANT_INTERVAL:
            self.wanted_at = now
            self._send({"is_wanted": True})

    def look(
        self, pictures: Sequence[np.ndarray], min_score: float
    ) -> Iterator[tuple[int, list[Detection] | None]]:
        """Let devices look at pictures of the same frame, all at once.

        Args:
            pictures: The input for the own detector, each of shape [1, height, width, 3]
            min_score: The lowest score to return

        Yields:
            The index of every picture, with what was found there from the surest on or
            None if the own detector has to look, in the order in which that turns out
        """
        now = time.monotonic()
        wait = self._affordable_wait(now)
        asked: dict[int, int] = {}
        sent_at = now

        for index, picture in enumerate(pictures):
            if wait >= MIN_WAIT and self._is_for_devices(now):
                self.last_id += 1
                request = {"id": self.last_id, "min_score": min_score, "within": wait}

                if self._send(request, self._encode(picture)):
                    asked[self.last_id] = index
                    sent_at = time.monotonic()

        # devices look at theirs in the meantime
        for index in range(len(pictures)):
            if index not in asked.values():
                yield index, None

        # it takes a moment to get many pictures ready
        deadline = sent_at + wait + (LONE_GRACE if self.is_alone else GRACE)

        while asked:
            waiting_since = time.monotonic()
            # what is there already counts, even if the own detector took long
            message = self._receive(deadline - waiting_since)
            self.credit -= time.monotonic() - waiting_since

            if message is not None:
                answered = asked.pop(message.get("id", 0), None)

                if answered is None:
                    self._handle(message)
                else:
                    self.silence = 0.0
                    yield answered, self._read_answer(message["found"])
            elif time.monotonic() >= deadline:
                # the hub always answers, unless its whole process hangs
                self.silence = min(MAX_SILENCE, max(MIN_SILENCE, self.silence * 2))
                self.silent_until = time.monotonic() + self.silence
                break

        for index in asked.values():
            yield index, None

    def check(
        self,
        picture: np.ndarray,
        region: tuple[int, int, int, int],
        found: list[Detection],
    ) -> None:
        """Let a device show whether it sees the same as the own detector.

        Args:
            picture: The picture that the own detector has looked at
            region: Where the picture is in the frame
            found: What it has found there
        """
        now = time.monotonic()

        if self.check_at is None or now < self.check_at:
            return

        # a trial also is about how quick a device is
        if self.state == LookState.trial:
            self.check_at = now + (
                LONE_TRIAL_INTERVAL if self.is_alone else TRIAL_INTERVAL
            )
        elif any(score >= SURE_SCORE for _, score, _ in found):
            self.check_at = None
        else:
            return

        left, top, right, bottom = region
        sure = []

        for label, score, box in found:
            if score >= SURE_SCORE:
                x = left + (box[1] + box[3]) / 2 * (right - left)
                y = top + (box[0] + box[2]) / 2 * (bottom - top)
                place = f"{label} {x // PLACE_SIZE:.0f} {y // PLACE_SIZE:.0f}"
                sure.append(
                    (label, place, [float(box[i]) for i in (1, 0, 3, 2)]),
                )

        self._send({"sure": sure}, self._encode(picture))

    def ask_library(
        self, model: str, number: int, within: float, picture: bytes
    ) -> bool:
        """Let a model from the library look at a picture.

        Args:
            model: Which one, out of those that somebody can run
            number: Tells its answer from others, which will be in library_answers
            within: Seconds until nobody is interested anymore
            picture: The JPEG

        Returns:
            Whether that was possible
        """
        return self._send(
            {"library": model, "number": number, "within": within}, picture
        )

    def want_tracks(self, is_wanted: bool) -> None:
        """Ask devices that show the camera to tell everything that they track there.

        Args:
            is_wanted: Whether that's of any use at the moment
        """
        if is_wanted != self.wants_tracks and self._send({"wants_tracks": is_wanted}):
            self.wants_tracks = is_wanted

    def take_reports(self) -> list[SeenReport]:
        """Catch up with the hub.

        Returns:
            What devices have seen in the live view since the last call
        """
        self._catch_up()
        reports = list(self.reports)
        self.reports.clear()
        return reports

    def take_tracked(self, wait: float = 0.0) -> list[TrackedLooks]:
        """Catch up with the hub, and wait for a while if there's nothing new.

        Args:
            wait: Up to how many seconds

        Returns:
            What devices have tracked in the live view since the last call
        """
        self._catch_up()

        if not self.tracked and wait > 0:
            message = self._receive(wait)

            if message is not None:
                self._handle(message)
                self._catch_up()

        tracked = list(self.tracked)
        self.tracked.clear()
        return tracked

    def _catch_up(self) -> None:
        while (message := self._receive(0)) is not None:
            self._handle(message)

    def close(self) -> None:
        """Hang up."""
        self.socket.close()

    def _encode(self, picture: np.ndarray) -> bytes:
        image = picture[0]

        if self.pixel_format == PixelFormatEnum.rgb:
            image = cv2.cvtColor(image, cv2.COLOR_RGB2BGR)
        elif self.pixel_format == PixelFormatEnum.yuv:
            image = cv2.transform(image, YUV_TO_BGR)

        _, jpeg = cv2.imencode(
            ".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), JPEG_QUALITY]
        )
        return jpeg.tobytes()

    def _send(self, message: dict[str, Any], picture: bytes | None = None) -> bool:
        parts = [json.dumps(message).encode()]

        if picture is not None:
            parts.append(picture)

        try:
            self.socket.send_multipart(parts, flags=zmq.NOBLOCK)
        except zmq.ZMQError as e:
            logger.debug("Can't reach the devices that show the UI: %s", e)
            return False

        return True

    def _receive(self, wait: float) -> dict[str, Any] | None:
        """Wait up to so many seconds for a message."""
        try:
            if wait > 0:
                self.socket.setsockopt(zmq.RCVTIMEO, max(1, round(wait * 1000)))
                text = self.socket.recv()
            else:
                text = self.socket.recv(zmq.NOBLOCK)
        except zmq.Again:
            return None

        message: dict[str, Any] = json.loads(text)
        return message

    def _handle(self, message: dict[str, Any]) -> None:
        # what has none of these is an answer that came too late
        if "library_answer" in message:
            self.library_answers.append(
                (message["library_answer"], message["number"], message["found"])
            )
        elif "library" in message:
            self.library = message["library"]
        elif "state" in message:
            self.state = LookState(message["state"])
            self.check_every = message["check_every"]
            self.is_far = message["is_far"]
            self.unchecked_looks = 0
            self.check_at = time.monotonic() if self.state == LookState.trial else None
        elif "tracked" in message:
            self.tracked.append(
                TrackedLooks(
                    message["device"],
                    message["stream"],
                    message["at"],
                    [
                        (
                            time,
                            [
                                SeenObject(number, label, score, tuple(box), *rest)
                                for number, label, score, box, *rest in objects
                            ],
                        )
                        for time, objects in message["tracked"]
                    ],
                    self._read_copy(message["tiny_copy"]),
                    message["is_over"],
                    message["make"],
                )
            )
        elif "untracked" in message:
            self.tracked.append(
                TrackedLooks(message["untracked"], None, time.time(), [], None, True)
            )
        elif "seen" in message:
            self.reports.append(
                SeenReport(
                    message["device"],
                    [
                        SeenObject(number, label, score, tuple(box), has_moved)
                        for number, label, score, box, has_moved in message["seen"]
                    ],
                    message["is_proven"],
                )
            )

    def _affordable_wait(self, now: float) -> float:
        """How many seconds this frame may wait for answers."""
        if self.is_alone:
            # nothing else could be done in the meantime
            return MAX_LONE_WAIT

        max_wait, share, max_credit = (
            (MAX_FAR_WAIT, FAR_WAIT_SHARE, MAX_FAR_CREDIT)
            if self.is_far
            else (MAX_WAIT, WAIT_SHARE, MAX_CREDIT)
        )
        self.credit = min(max_credit, self.credit + (now - self.credited_at) * share)
        self.credited_at = now
        return min(max_wait, self.credit)

    def _is_for_devices(self, now: float) -> bool:
        """Whether to hand over the next look."""
        if self.state != LookState.ready or now < self.silent_until:
            return False

        if self.is_alone:
            return True

        self.unchecked_looks += 1

        if self.unchecked_looks >= self.check_every:
            self.unchecked_looks = 0
            self.check_at = now
            return False

        return True

    @staticmethod
    def _read_copy(copy: list[Any] | None) -> tuple[float, np.ndarray] | None:
        if copy is None:
            return None

        time, pixels = copy
        return time, center(np.frombuffer(base64.b64decode(pixels), np.uint8))

    @staticmethod
    def _read_answer(found: list[Any] | None) -> list[Detection] | None:
        if found is None:
            # nobody had the time, or not in time
            return None

        return [
            (label, score, (top, left, bottom, right))
            for label, score, (left, top, right, bottom) in found
        ]
