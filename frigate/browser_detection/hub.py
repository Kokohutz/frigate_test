"""Shares out looks to the devices that show the UI.

Browsers connect with a WebSocket and offer their GPU or CPU. Cameras ask through the
other end, see looks.py, whether one of them can look at a picture right now. If not,
or if the answer takes too long, the camera's own detector does it, so that a device
may leave at any time.

Devices have to show that they are quick, and are left alone if they see something
else than the server's detector. Everything runs in the event loop of the API.

They also detect in the live view that they show, whether or not anybody asks. A camera
that wants to rest can hear all of that, see cover.py.
"""

import asyncio
import json
import logging
import statistics
import struct
import time
from collections import deque
from collections.abc import Awaitable, Callable, Collection, Sequence
from dataclasses import dataclass
from enum import StrEnum
from itertools import count
from typing import Annotated, Any, Literal, NamedTuple

import zmq
from pydantic import AfterValidator, BaseModel, Field, TypeAdapter, ValidationError
from starlette.websockets import WebSocket, WebSocketDisconnect, WebSocketState

from frigate.browser_detection import looks
from frigate.browser_detection.clock import HEIGHT, WIDTH
from frigate.config.browser_detection import DEFAULT_ORDER, DetectionSourceEnum
from frigate.util.builtin import EventsPerSecond

logger = logging.getLogger(__name__)

# goes before every picture: its number, how many milliseconds the device has, the
# lowest score to report as a share of 255, and how long the name of the model is that
# comes next, if it's one from the library
LOOK_HEADER = struct.Struct("<IHBB")

MAX_DEVICES = 20
MAX_MESSAGE_LENGTH = 64_000
HELLO_TIMEOUT = 10.0
# after this, a device has to connect again, which checks its session
MAX_CONNECTION_AGE = 3600.0
REFRESH_INTERVAL = 1.0

# WebSocket close codes
CLOSE_POLICY = 1008
CLOSE_SERVICE_RESTART = 1012
CLOSE_TRY_LATER = 1013

# over how many seconds to measure what a device does for the server
LOAD_TIME = 2.0
# A look that was asked for in vain costs little, so a device may help if this share of
# its last answers, of which there have to be some, came in time
SAFE_SHARE = 0.7
MIN_MEASURED = 3
MAX_MEASURED = 11
# Otherwise it's measured again after so many seconds, which double if it's still too
# slow. That's normal in the beginning, when the page has to load
MIN_REST = 1.0
MAX_REST = 30.0
# how much a new look counts when it comes to how much work they usually are
LEARNING_RATE = 0.1
# a device that owes an answer isn't asked anything else. After so many seconds it's
# probably gone, asleep for example, so that cameras needn't try
LOST_AFTER = 1.0

# Devices are compared with the server's detector at places where that is sure of an
# object. Not all have to match, since the better model of a GPU may be right not to
# see something
MAX_COMPARED = 24
SAME_OBJECT_IOU = 0.4
COMPARED_MIN_SCORE = 0.3
COMPARISON_TIME = 2.0
# what a device needs to be relied on even if the server can't see an object itself
MIN_PROVEN = 3
PROVEN_SHARE = 0.5
# what shows that something is wrong with a device, and how long it's left alone then
MIN_DOUBTED = 4
DOUBTED_SHARE = 0.25
DOUBT_PAUSE = 300.0
# cameras compare one in so many looks, more often until a device is proven
LOOKS_PER_CHECK = 50
LOOKS_PER_FIRST_CHECK = 10

# seconds for which a camera's wish for somebody to look at its pictures counts
WANTED_FOR = 3.0
# How often a device is compared with a GPU at Modal if the server doesn't detect
RENTED_CHECK_INTERVAL = 5.0

# Models from the library come on top, so they only get what devices have left
LIBRARY_SHARE = 0.3
# a model that a device can't run may work after a while, or another version of it
UNFIT_PAUSE = 600.0

# how often a device may tell what it sees on one camera
SEEN_INTERVAL = 0.3
# How many messages with everything that it has tracked there may come within so many
# seconds. It sends two per second, but they can pile up on their way
MAX_TRACKED = 20
TRACKED_TIME = 5.0
# seconds since its last one in which it counts as following what moves there
TRACKING_FOR = 3.0

Share = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Label = Annotated[str, Field(max_length=64)]
# left, top, right and bottom
Box = tuple[Share, Share, Share, Share]
Found = tuple[Label, Share, Box]
# seconds in the video that a device shows, which start anywhere
VideoTime = Annotated[float, Field(allow_inf_nan=False)]
# the device's own number for what it follows, whether that has moved, and whether the
# device is sure that it's really there
Followed = tuple[int, Label, Share, Box, bool, bool]
# in base64, which takes four characters for three numbers
TINY_COPY_LENGTH = WIDTH * HEIGHT // 3 * 4
TinyCopy = Annotated[str, Field(pattern=rf"^[A-Za-z0-9+/]{{{TINY_COPY_LENGTH}}}$")]


# Milliseconds of work. A phone that goes to sleep halfway needs minutes for a look, and
# from a minute on it doesn't matter how many
MAX_TOOK = 60_000.0
Took = Annotated[
    float,
    Field(ge=0, allow_inf_nan=False),
    AfterValidator(lambda took: min(took, MAX_TOOK)),
]


class Hello(BaseModel):
    """What a device detects with, also when that changes."""

    type: Literal["hello"]
    kind: Literal["gpu", "cpu"]
    vendor: str | None = Field(None, max_length=40)
    browser: str = Field("", max_length=40)
    system: str = Field("", max_length=40)
    # how much of its time it gives to the server, the rest is for its owner
    share: Annotated[float, Field(gt=0, le=1)] = 0.35
    # lets people find the page that they're looking at in the overview
    page: str = Field("", max_length=40)
    # whether it can also run models from the library
    library: bool = False
    # whether it can tell everything that it tracks in the live view
    tracks: bool = False

    @property
    def make(self) -> str:
        """What devices have in common that can be expected to see the same."""
        return f"{self.kind}, {self.vendor}, {self.browser}, {self.system}"


class Answer(BaseModel):
    """What a device has found in a picture of the server."""

    type: Literal["found"]
    id: int
    took: Took
    # None if it was too late to look at all
    objects: Annotated[list[Found], Field(max_length=100)] | None
    # the device can't run the model from the library that it was asked for
    is_unfit: bool = False


class Seen(BaseModel):
    """What a device sees in the live view of a camera."""

    type: Literal["seen"]
    camera: str = Field(max_length=100)
    # the device's own number for the object, and whether it has moved
    objects: list[tuple[int, Label, Share, Box, bool]] = Field(max_length=20)


class Tracked(BaseModel):
    """What a device has tracked in the live view of a camera, look by look."""

    type: Literal["tracked"]
    camera: str = Field(max_length=100)
    # changes whenever the video starts anew, and its time with it
    stream: int
    # when each picture is shown in the video, and what was there
    looks: list[tuple[VideoTime, Annotated[list[Followed], Field(max_length=50)]]] = (
        Field(max_length=20)
    )
    # a picture from that time, so small that only its bright and dark parts are left,
    # and when it's shown. It lets the server find out which of its own is the same
    tiny_copy: tuple[VideoTime, TinyCopy] | None = None
    # the device doesn't show the camera anymore
    is_over: bool = False


Message = Hello | Answer | Seen | Tracked
MESSAGE: TypeAdapter[Message] = TypeAdapter(
    Annotated[Message, Field(discriminator="type")]
)


class DeviceStatus(StrEnum):
    """How things are going with a device."""

    # it has yet to show how quick it is
    measuring = "measuring"
    ready = "ready"
    # it only tells what it sees in the live view, as the cameras need another model
    watching = "watching"
    # it's left alone for being too slow, wrong or silent
    slow = "slow"
    doubted = "doubted"
    lost = "lost"


def _describe_mistake(error: ValidationError) -> str:
    """Name the first wrong field of a message, but not what's in it.

    That could be long, and it comes from outside.
    """
    first, *others = error.errors(include_url=False, include_input=False)
    # a field that doesn't exist is named by the message, too
    field = ".".join(str(part) for part in first["loc"])[:80]
    description = f"{field or 'message'}: {first['msg'][:200]}"
    return f"{description}, and {len(others)} more" if others else description


def _overlap(a: Box, b: Box) -> float:
    """Intersection over union."""
    width = min(a[2], b[2]) - max(a[0], b[0])
    height = min(a[3], b[3]) - max(a[1], b[1])

    if width <= 0 or height <= 0:
        return 0.0

    shared = width * height
    areas = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1])
    return shared / (areas - shared)


@dataclass
class _Question:
    """A picture that a device has to look at."""

    message: bytes
    # called once, with what it found or None if that took too long
    on_answer: Callable[[list[Found] | None], None]
    asked_at: float
    # when nobody is interested anymore
    timer: asyncio.TimerHandle
    # whether the device had nothing else to do for the server
    was_first: bool
    is_late: bool = False
    # which model from the library has to look, if it's one of those
    library: str | None = None


class LibraryModel(NamedTuple):
    """A model from the library, as far as the hub has to know it."""

    id: str
    # changes whenever the file does
    version: str
    min_score: float
    # what to look for, by the number that the model has for it
    labels: dict[int, str]

    @property
    def key(self) -> str:
        """What devices know it by."""
        return f"{self.id}@{self.version}"

    def name_all(self, found: list[Found]) -> list[Found]:
        """Replace the numbers of what it has found, and leave out what nobody wants."""
        labels = {str(number): label for number, label in self.labels.items()}
        return [
            (labels[number], score, box)
            for number, score, box in found
            if number in labels
        ]


class Device:
    """A browser that offers its GPU or CPU."""

    # whether it's a GPU at Modal instead
    is_rented = False
    source = DetectionSourceEnum.device
    # the longest time in seconds that cameras wait for it
    max_wait = looks.MAX_WAIT

    def __init__(self, number: int, user: str, about: Hello) -> None:
        """Remember a device that has just connected.

        Args:
            number: Tells it from others
            user: Who has opened the page there
            about: What it says about itself
        """
        self.number = number
        self.user = user
        self.about = about
        self.connected_at = time.time()
        self.questions: dict[int, _Question] = {}
        # the numbers of those that haven't been sent yet, and other messages
        self.outbox: asyncio.Queue[int | str] = asyncio.Queue()

        # the last times from asking to the answer in seconds
        self.answer_times: deque[float] = deque(maxlen=MAX_MEASURED)
        self.rest = MIN_REST
        self.rests_until = 0.0
        # usual seconds of work for a look
        self.work_time = 0.0
        # when it has worked lately and for how many seconds, and the sum of those
        self.work: deque[tuple[float, float]] = deque()
        self.worked = 0.0
        self.looks = EventsPerSecond()
        self.looks.start()
        self.answers = 0
        self.misses = 0
        self.paused_until = 0.0

        # those from the library count on their own
        self.library_work: deque[tuple[float, float]] = deque()
        self.library_looks = EventsPerSecond()
        self.library_looks.start()
        # which ones it can't run, and until when that counts
        self.unfit: dict[str, float] = {}

        self.is_being_compared = False
        # whether it saw what the server's detector saw at a place
        self.compared: dict[tuple[str, str], bool] = {}
        self.seen_at: dict[str, float] = {}

        # the cameras for which it's meant to tell everything that it tracks, and when
        # it has done so lately
        self.tracks: list[str] = []
        self.tracked_at: dict[str, deque[float]] = {}

    def get_name(self) -> str:
        """Tell which device it is, as people know it."""
        browser = self.about.browser or "A browser"
        return f"{browser} on {self.about.system}" if self.about.system else browser

    @property
    def is_paused(self) -> bool:
        """Whether it's left alone for being wrong."""
        return time.monotonic() < self.paused_until

    @property
    def is_resting(self) -> bool:
        """Whether it's left alone for being too slow."""
        return time.monotonic() < self.rests_until

    @property
    def is_free(self) -> bool:
        """Whether it can be asked right now."""
        return (
            not self.is_paused
            and not self.is_resting
            and self.load <= self.about.share
            and not any(
                question.is_late
                for question in self.questions.values()
                if question.library is None
            )
        )

    def can_run(self, model: LibraryModel) -> bool:
        """Whether it's able to run a model from the library."""
        return (
            self.about.library
            and not self.is_lost
            and time.monotonic() >= self.unfit.get(model.key, 0)
        )

    @property
    def is_free_for_library(self) -> bool:
        """Whether it has time for a model from the library, one picture at once."""
        now = time.monotonic()

        while self.library_work and now - self.library_work[0][0] > LOAD_TIME:
            self.library_work.popleft()

        return (
            sum(seconds for _, seconds in self.library_work)
            <= LIBRARY_SHARE * LOAD_TIME
        ) and all(question.library is None for question in self.questions.values())

    @property
    def is_lost(self) -> bool:
        """Whether it has been silent for too long."""
        now = time.monotonic()
        return any(
            question.is_late and now - question.asked_at > LOST_AFTER
            for question in self.questions.values()
            # it may have to download the model first
            if question.library is None
        )

    @property
    def is_measured(self) -> bool:
        """Whether it's known to be quick enough."""
        return len(self.answer_times) >= MIN_MEASURED

    @property
    def is_proven(self) -> bool:
        """Whether it has recognized enough of what the server's detector did."""
        agreed = sum(self.compared.values())
        return agreed >= max(MIN_PROVEN, PROVEN_SHARE * len(self.compared))

    @property
    def load(self) -> float:
        """The share of its time that it has worked for the server lately."""
        self._forget_old_work()
        return self.worked / LOAD_TIME

    @property
    def answer_time(self) -> float | None:
        """Usual seconds from asking to the answer."""
        return statistics.median(self.answer_times) if self.answer_times else None

    @property
    def expected_time(self) -> float:
        """Seconds until the answer to another question, if things don't go too badly."""
        if not self.is_measured:
            return float("inf")

        times = sorted(self.answer_times)
        usual_time = times[int(SAFE_SHARE * (len(times) - 1))]
        return usual_time + self.work_time * self.waiting

    @property
    def waiting(self) -> int:
        """How many pictures its usual model still has to look at."""
        return sum(question.library is None for question in self.questions.values())

    def introduce(self, about: Hello) -> None:
        """Take in that it now detects with something else."""
        if about != self.about:
            self.about = about
            self.compared.clear()
            self.answer_times.clear()
            self.work_time = 0.0

    def ask(
        self,
        number: int,
        picture: bytes,
        min_score: float,
        within: float,
        on_answer: Callable[[list[Found] | None], None],
        library: str | None = None,
    ) -> None:
        """Ask for a look at a picture.

        Args:
            number: Tells its answer from others
            picture: The JPEG
            min_score: The lowest score to report
            within: Seconds until nobody is interested anymore
            on_answer: Called with what it found, or None if there was no answer in time
            library: Which model from the library has to look, instead of the usual one
        """
        name = (library or "").encode()
        header = LOOK_HEADER.pack(
            number, round(within * 1000), round(min_score * 255), len(name)
        )
        self.questions[number] = _Question(
            header + name + picture,
            on_answer,
            time.monotonic(),
            asyncio.get_running_loop().call_later(within, self._miss, number),
            not self.waiting,
            library=library,
        )
        self.outbox.put_nowait(number)

    def ask_to_track(self, cameras: list[str]) -> None:
        """Ask it to tell everything that it tracks on these cameras, if it can.

        Args:
            cameras: Their names, whether or not it shows them at the moment
        """
        if self.about.tracks and cameras != self.tracks:
            self.tracks = cameras
            self.outbox.put_nowait(json.dumps({"type": "track", "cameras": cameras}))

    async def send_questions(
        self, send: Callable[[bytes | str], Awaitable[None]]
    ) -> None:
        """Send what it's asked until cancelled."""
        while True:
            number = await self.outbox.get()

            if isinstance(number, str):
                await send(number)
                continue

            question = self.questions.get(number)

            if question is None:
                continue

            if question.is_late:
                # the ones before took too long to send
                del self.questions[number]
            else:
                await send(question.message)

    def answer(self, answer: Answer) -> None:
        """Take in an answer, even a late one."""
        question = self.questions.pop(answer.id, None)

        if question is None:
            return

        now = time.monotonic()

        if question.library is not None:
            self._note_library(question, answer, now)
            return

        # otherwise it had to finish others before
        if question.was_first:
            self._learn(now - question.asked_at)

        if answer.objects is not None:
            seconds = answer.took / 1000
            self.work.append((now, seconds))
            self.worked += seconds
            self.looks.update()
            self.work_time += (seconds - self.work_time) * (
                LEARNING_RATE if self.work_time else 1
            )

        if not question.is_late:
            question.timer.cancel()

            if answer.objects is None:
                self.misses += 1
            else:
                self.answers += 1

            question.on_answer(answer.objects)

    def _note_library(self, question: _Question, answer: Answer, now: float) -> None:
        """Take in the answer of a model from the library."""
        if answer.is_unfit and question.library is not None:
            self.unfit[question.library] = now + UNFIT_PAUSE

        if answer.objects is not None:
            self.library_work.append((now, answer.took / 1000))
            self.library_looks.update()

        if not question.is_late:
            question.timer.cancel()
            question.on_answer(answer.objects)

    def _learn(self, answer_time: float) -> None:
        self.answer_times.append(answer_time)

        if self.is_measured and self.expected_time > self.max_wait:
            self.answer_times.clear()
            self.rests_until = time.monotonic() + self.rest
            self.rest = min(MAX_REST, self.rest * 2)
        elif len(self.answer_times) == MAX_MEASURED:
            self.rest = MIN_REST

    def _miss(self, number: int) -> None:
        """Go on without an answer, which may still come."""
        question = self.questions[number]
        question.is_late = True
        self.misses += question.library is None
        question.on_answer(None)

    def compare(self, camera: str, sure: list[Any], found: list[Found]) -> bool:
        """Take in how an answer compares with the server's detector.

        Args:
            camera: The name of the camera
            sure: Labels, places in the camera's picture and boxes of the objects that
                the server's detector is sure about
            found: What this device has found in the same picture

        Returns:
            Whether something is wrong with the device
        """
        for label, place, box in sure:
            key = (camera, place)
            self.compared.pop(key, None)
            self.compared[key] = any(
                label == other and _overlap(box, area) >= SAME_OBJECT_IOU
                for other, _, area in found
            )

        while len(self.compared) > MAX_COMPARED:
            del self.compared[next(iter(self.compared))]

        return len(self.compared) >= MIN_DOUBTED and sum(
            self.compared.values()
        ) < DOUBTED_SHARE * len(self.compared)

    def doubt(self) -> None:
        """Leave it alone for a while."""
        self.compared.clear()
        self.paused_until = time.monotonic() + DOUBT_PAUSE

    def leave(self) -> None:
        """Let nobody wait for it any longer."""
        for question in self.questions.values():
            question.timer.cancel()

            if not question.is_late:
                question.on_answer(None)

        self.questions.clear()

    def _forget_old_work(self) -> None:
        now = time.monotonic()

        while self.work and now - self.work[0][0] > LOAD_TIME:
            self.worked -= self.work.popleft()[1]


class _Prospect(NamedTuple):
    """What a camera can expect."""

    state: looks.LookState
    # how many looks go by between comparisons
    check_every: int = 0
    # whether a GPU that is far away helps, for which it's worth to wait longer
    is_far: bool = False


class _Camera:
    """A camera that asks for looks."""

    def __init__(self) -> None:
        self.kinds: list[str] = []
        # what it was told last
        self.state = _Prospect(looks.LookState.none)
        # when it last had something to look at, but nobody to do it
        self.wanted_at = float("-inf")
        # the models from the library that it was told about last
        self.library: list[str] = []
        # whether it would rest if somebody else tracks what's going on
        self.wants_tracks = False


class DeviceHub:
    """Knows the devices that show the UI and the cameras that ask for them."""

    def __init__(
        self,
        is_enabled: Callable[[], bool],
        is_alone: bool = False,
        get_order: Callable[[], Sequence[DetectionSourceEnum]] = lambda: DEFAULT_ORDER,
        get_library: Callable[[str], Sequence[LibraryModel]] = lambda camera: (),
    ) -> None:
        """Set up without starting.

        Args:
            is_enabled: Tells whether devices may help at the moment
            is_alone: Whether the server has no detector of its own
            get_order: Tells who goes first at the moment
            get_library: Tells which models from the library look at a camera
        """
        self.is_alone = is_alone
        self.get_library = get_library
        self.get_order = get_order
        self.rented_check_at = float("-inf")
        self.is_enabled = is_enabled
        self.devices: dict[int, Device] = {}
        self.cameras: dict[str, _Camera] = {}
        self.socket: zmq.Socket[bytes] | None = None
        # where all of this happens, once it runs
        self.loop: asyncio.AbstractEventLoop | None = None
        self.device_numbers = count(1)
        self.look_numbers = count(1)

    @property
    def is_wanted(self) -> bool:
        """Whether a camera has something to look at, but nobody to do it."""
        now = time.monotonic()
        return any(
            now - camera.wanted_at < WANTED_FOR
            for camera in list(self.cameras.values())
        )

    def may_look(self, source: DetectionSourceEnum) -> bool:
        """Whether somebody comes before the server, which can always do it."""
        order = self.get_order()
        return self.is_alone or order.index(source) < order.index(
            DetectionSourceEnum.server
        )

    def are_devices_first(self) -> bool:
        """Whether a GPU at Modal is only for what devices can't do."""
        order = self.get_order()
        return (
            self.is_enabled()
            and self.may_look(DetectionSourceEnum.device)
            and order.index(DetectionSourceEnum.device)
            < order.index(DetectionSourceEnum.modal)
        )

    def can_devices_look(self) -> bool:
        """Whether a browser is there that is quick enough for some camera."""
        return any(
            not device.is_rented and device.is_measured and not device.is_resting
            for camera in list(self.cameras.values())
            for device in self._helpers(camera)
        )

    # the cameras

    async def run(self) -> None:
        """Serve the cameras until cancelled."""
        loop = asyncio.get_running_loop()
        context = zmq.Context()
        socket = context.socket(zmq.ROUTER)
        socket.setsockopt(zmq.LINGER, 0)
        # a camera that was restarted takes over its name
        socket.setsockopt(zmq.ROUTER_HANDOVER, 1)

        try:
            socket.bind(looks.HUB_SOCKET)
        except zmq.ZMQError as e:
            logger.error("Devices that show the UI can't help with detection: %s", e)
            socket.close()
            context.term()
            return

        self.socket = socket
        self.loop = loop
        events = int(socket.getsockopt(zmq.FD))
        # much lighter than zmq.asyncio, which matters with so many small messages
        loop.add_reader(events, self._take_messages)

        try:
            while True:
                self._take_messages()
                # devices get lost, and pauses end
                self._update_cameras()
                await asyncio.sleep(REFRESH_INTERVAL)
        finally:
            loop.remove_reader(events)
            self.socket = self.loop = None
            socket.close()
            context.term()

    def _take_messages(self) -> None:
        """Handle everything that cameras have sent."""
        while self.socket is not None:
            try:
                camera, message, *picture = self.socket.recv_multipart(zmq.NOBLOCK)
            except zmq.Again:
                return

            try:
                self._hear(camera.decode(), json.loads(message), b"".join(picture))
            except Exception:
                logger.exception("Can't handle what a camera asks for")

    def _hear(self, name: str, message: dict[str, Any], picture: bytes) -> None:
        camera = self.cameras.setdefault(name, _Camera())

        if "kinds" in message:
            camera.kinds = message["kinds"]
            camera.wants_tracks = message["wants_tracks"]
            # it may have been restarted, so tell it in any case
            self._tell_state(name, camera)
            self._tell_library(name, camera)
            self._update_cameras()
        elif "library" in message:
            self._look_with_library(name, message, picture)
        elif "sure" in message:
            self._compare(name, picture, message["sure"])
        elif "is_wanted" in message:
            camera.wanted_at = time.monotonic()
        elif "wants_tracks" in message:
            camera.wants_tracks = message["wants_tracks"]
            self._update_cameras()
        else:
            self._look(name, camera, message, picture)

    def _look(
        self, name: str, camera: _Camera, request: dict[str, Any], picture: bytes
    ) -> None:
        """Let a device look at a picture, if one has the time."""
        min_score = request["min_score"]

        def pass_on(found: list[Found] | None) -> None:
            if found is not None:
                if device is not None and device.is_rented:
                    self._compare_with_rented(name, picture, found)

                found = sorted(
                    (detection for detection in found if detection[1] >= min_score),
                    key=lambda detection: detection[1],
                    reverse=True,
                )

            self._tell(name, {"id": request["id"], "found": found})

        device = self._choose(camera, request["within"])

        if device is None:
            pass_on(None)
            # perhaps it's no use to ask at the moment
            self._update_cameras()
        else:
            device.ask(
                self._next_look(), picture, min_score, request["within"], pass_on
            )

    def _look_with_library(
        self, name: str, request: dict[str, Any], picture: bytes
    ) -> None:
        """Let a model from the library look at a picture, if somebody has the time."""
        id = request["library"]
        model = next((m for m in self.get_library(name) if m.id == id), None)
        order = self.get_order()
        device = min(
            (
                device
                for device in self.devices.values()
                if model is not None
                and device.can_run(model)
                and device.is_free_for_library
            ),
            key=lambda device: (
                order.index(device.source),
                device.about.kind != "gpu",
                device.load,
            ),
            default=None,
        )

        def pass_on(found: list[Found] | None) -> None:
            if model is not None and found is not None:
                found = model.name_all(found)

            self._tell(
                name,
                {"library_answer": id, "number": request["number"], "found": found},
            )

        if model is None or device is None:
            pass_on(None)
            return

        device.ask(
            self._next_look(),
            picture,
            model.min_score,
            request["within"],
            pass_on,
            library=model.key,
        )

    def _choose(self, camera: _Camera, within: float) -> Device | None:
        """Find the best device that is likely to answer in time."""
        order = self.get_order()
        return min(
            (
                device
                for device in self._helpers(camera)
                if device.is_free and device.expected_time <= within
            ),
            # others with a GPU see more, and several share the pictures of a frame
            key=lambda device: (
                order.index(device.source),
                device.about.kind != "gpu",
                device.waiting,
                device.load,
            ),
            default=None,
        )

    def _helpers(self, camera: _Camera) -> list[Device]:
        """The devices that may look instead of a camera's own detector."""
        return [
            device
            for device in list(self.devices.values())
            if device.about.kind in camera.kinds
            and self.may_look(device.source)
            and not device.is_paused
            and not device.is_lost
        ]

    def _compare_with_rented(
        self, name: str, picture: bytes, found: list[Found]
    ) -> None:
        """Compare a device with the GPU at Modal, if there's nothing else to do so."""
        now = time.monotonic()

        if not self.is_alone or now - self.rented_check_at < RENTED_CHECK_INTERVAL:
            return

        sure = [
            # nobody knows where the picture is from, but it's a new one each time
            (label, f"{label} {now} {index}", box)
            for index, (label, score, box) in enumerate(found)
            if score >= looks.SURE_SCORE
        ]

        if sure:
            self.rented_check_at = now
            self._compare(name, picture, sure)

    def _compare(self, name: str, picture: bytes, sure: list[Any]) -> None:
        """Find out how quick a device is, and whether it sees the same."""
        device = min(
            (
                device
                for device in self.devices.values()
                if not device.is_being_compared
                # without a detector, that's what others are compared with
                and not (self.is_alone and device.is_rented)
                and device.is_free
                # otherwise it would only show how quick it is
                and (sure or not device.is_measured)
            ),
            # the one that is known the least
            key=lambda device: (device.is_measured, len(device.compared)),
            default=None,
        )

        if device is None:
            return

        def judge(found: list[Found] | None) -> None:
            device.is_being_compared = False

            if found is not None and device.compare(name, sure, found):
                logger.warning(
                    "%s doesn't see the same as %s, so it isn't used for now",
                    "The GPU at Modal"
                    if device.is_rented
                    else f"A {device.about.kind.upper()} of {device.user}",
                    "the GPU at Modal" if self.is_alone else "the server's detector",
                )
                device.doubt()

            self._update_cameras()

        device.is_being_compared = True
        device.ask(
            self._next_look(), picture, COMPARED_MIN_SCORE, COMPARISON_TIME, judge
        )

    def _state_for(self, camera: _Camera) -> _Prospect:
        """Find out what a camera can expect."""
        ready = [device for device in self._helpers(camera) if device.is_measured]

        if ready:
            is_proven = all(device.is_proven for device in ready)
            return _Prospect(
                looks.LookState.ready,
                LOOKS_PER_CHECK if is_proven else LOOKS_PER_FIRST_CHECK,
                any(device.is_rented and not device.is_resting for device in ready),
            )

        if any(
            not (device.is_measured and device.is_proven)
            and not device.is_paused
            and not device.is_resting
            and not device.is_lost
            for device in self.devices.values()
        ):
            return _Prospect(looks.LookState.trial)

        return _Prospect(looks.LookState.none)

    def _update_cameras(self) -> None:
        """Tell the cameras what they can expect, if that has changed."""
        tracks: dict[int, list[str]] = {number: [] for number in self.devices}

        for name, camera in self.cameras.items():
            if self._state_for(camera) != camera.state:
                self._tell_state(name, camera)

            if self._library_for(name) != camera.library:
                self._tell_library(name, camera)

            if camera.wants_tracks:
                for device in self._helpers(camera):
                    tracks[device.number].append(name)

        for number, cameras in tracks.items():
            device = self.devices[number]
            # it won't say so itself when it's no longer asked about a camera
            self._end_tracks(device, set(device.tracks) - set(cameras))
            device.ask_to_track(cameras)

    def _end_tracks(self, device: Device, cameras: Collection[str]) -> None:
        """Tell cameras that they won't hear anything more from a device."""
        for name in cameras:
            if device.tracked_at.pop(name, None) is not None:
                self._tell(name, {"untracked": device.number})

    def _library_for(self, name: str) -> list[str]:
        """Find the models from the library that somebody can run for a camera."""
        return [
            model.id
            for model in self.get_library(name)
            if any(device.can_run(model) for device in self.devices.values())
        ]

    def count_library_helpers(self, camera: str) -> dict[str, int]:
        """Tell how many devices can run each model from the library for a camera."""
        devices = list(self.devices.values())
        return {
            model.id: sum(device.can_run(model) for device in devices)
            for model in self.get_library(camera)
        }

    def _tell_library(self, name: str, camera: _Camera) -> None:
        camera.library = self._library_for(name)
        self._tell(name, {"library": camera.library})

    def _tell_state(self, name: str, camera: _Camera) -> None:
        camera.state = self._state_for(camera)
        self._tell(name, camera.state._asdict())

    def _tell(self, name: str, message: dict[str, Any]) -> None:
        """Send a camera a message, which is dropped if it's gone."""
        if self.socket is not None:
            self.socket.send_multipart([name.encode(), json.dumps(message).encode()])

            # ZeroMQ doesn't announce what has arrived just now
            if int(self.socket.getsockopt(zmq.EVENTS)) & zmq.POLLIN:
                asyncio.get_running_loop().call_soon(self._take_messages)

    def _next_look(self) -> int:
        return next(self.look_numbers) & 0xFFFFFFFF

    # the devices

    async def serve(self, websocket: WebSocket, user: str) -> None:
        """Talk to a device until it leaves.

        Args:
            websocket: Its connection, which isn't accepted yet
            user: Who has opened the page there
        """
        await websocket.accept()

        if not self.is_enabled() or len(self.devices) >= MAX_DEVICES:
            await websocket.close(CLOSE_TRY_LATER)
            return

        device: Device | None = None
        sender: asyncio.Task[None] | None = None
        code = CLOSE_POLICY

        try:
            async with asyncio.timeout(HELLO_TIMEOUT):
                about = await self._receive(websocket)

            if isinstance(about, Hello):
                device = Device(next(self.device_numbers), user, about)

                async def send(message: bytes | str) -> None:
                    if isinstance(message, str):
                        await websocket.send_text(message)
                    else:
                        await websocket.send_bytes(message)

                sender = asyncio.create_task(device.send_questions(send))
                self.join(device)

                async with asyncio.timeout(MAX_CONNECTION_AGE):
                    while self.is_enabled():
                        self._listen(device, await self._receive(websocket))

                code = CLOSE_TRY_LATER
        except TimeoutError:
            code = CLOSE_SERVICE_RESTART
        except (WebSocketDisconnect, RuntimeError):
            pass
        except ValueError as e:
            logger.warning(
                "%s of %s sent something that Frigate doesn't understand (%s). If its "
                "page was already open before an update, reload it there",
                device.get_name() if device else "A device",
                user,
                e,
            )
        finally:
            if sender is not None:
                sender.cancel()

            if device is not None:
                self.part(device)

        if (
            websocket.client_state == WebSocketState.CONNECTED
            and websocket.application_state == WebSocketState.CONNECTED
        ):
            await websocket.close(code)

    def join(self, device: Device) -> None:
        """Let a device help from now on."""
        if self.is_alone:
            device.max_wait = looks.MAX_LONE_WAIT

        self.devices[device.number] = device
        self._update_cameras()

    def part(self, device: Device) -> None:
        """Do without such a device from now on."""
        if self.devices.pop(device.number, None) is not None:
            device.leave()
            self._end_tracks(device, list(device.tracked_at))
            self._update_cameras()

    @staticmethod
    async def _receive(websocket: WebSocket) -> Message:
        """Wait for a message, and raise a ValueError if it isn't one."""
        message = await websocket.receive()

        if message["type"] == "websocket.disconnect":
            raise WebSocketDisconnect(message.get("code") or 1000)

        text = message.get("text")

        if text is None or len(text) > MAX_MESSAGE_LENGTH:
            raise ValueError("a message of the wrong kind or size")

        try:
            return MESSAGE.validate_json(text)
        except ValidationError as e:
            raise ValueError(_describe_mistake(e)) from e

    def _listen(self, device: Device, message: Message) -> None:
        if isinstance(message, Hello):
            device.introduce(message)
            self._update_cameras()
        elif isinstance(message, Answer):
            device.answer(message)
        elif isinstance(message, Tracked):
            self._pass_on_tracks(device, message)
        elif message.camera in self.cameras:
            now = time.monotonic()

            if now - device.seen_at.get(message.camera, 0.0) >= SEEN_INTERVAL:
                device.seen_at[message.camera] = now
                self._tell(
                    message.camera,
                    {
                        "seen": message.objects,
                        "device": device.number,
                        "is_proven": (
                            not device.is_paused if self.is_alone else device.is_proven
                        ),
                    },
                )

    def _pass_on_tracks(self, device: Device, tracked: Tracked) -> None:
        """Let a camera hear what a device has tracked there."""
        if tracked.camera not in device.tracks:
            # it hasn't heard yet that nobody needs this anymore
            return

        now = time.monotonic()
        times = device.tracked_at.setdefault(tracked.camera, deque(maxlen=MAX_TRACKED))

        if len(times) == MAX_TRACKED and now - times[0] < TRACKED_TIME:
            return

        times.append(now)
        self._tell(
            tracked.camera,
            {
                "tracked": tracked.looks,
                "device": device.number,
                "make": device.about.make,
                "stream": tracked.stream,
                # the camera may be busy, and only read it later
                "at": time.time(),
                "tiny_copy": tracked.tiny_copy,
                "is_over": tracked.is_over,
            },
        )

    def describe(self) -> list[dict[str, Any]]:
        """Tell about the devices, for the overview."""
        return [
            {
                "id": device.number,
                "page": device.about.page,
                "user": device.user,
                "is_rented": device.is_rented,
                "kind": device.about.kind,
                "vendor": device.about.vendor,
                "browser": device.about.browser,
                "system": device.about.system,
                # the cameras that it shows, and where it tells everything that it tracks
                "tracks": sorted(
                    name
                    for name, times in device.tracked_at.items()
                    if time.monotonic() - times[-1] < TRACKING_FOR
                ),
                "connected_at": device.connected_at,
                "status": self._status_of(device),
                # looks per second, and how many so far
                "rate": round(device.looks.eps(), 2),
                "library_rate": round(device.library_looks.eps(), 2),
                "answers": device.answers,
                "misses": device.misses,
                # milliseconds for a look, and from asking to the answer
                "work_time": round(device.work_time * 1000, 1) or None,
                "answer_time": (
                    None
                    if device.answer_time is None
                    else round(device.answer_time * 1000, 1)
                ),
            }
            for device in self.devices.values()
        ]

    def _status_of(self, device: Device) -> DeviceStatus:
        if device.is_paused:
            return DeviceStatus.doubted

        if device.is_lost:
            return DeviceStatus.lost

        if self.cameras and not any(
            device.about.kind in camera.kinds for camera in self.cameras.values()
        ):
            return DeviceStatus.watching

        if device.is_resting:
            return DeviceStatus.slow

        return DeviceStatus.ready if device.is_measured else DeviceStatus.measuring
