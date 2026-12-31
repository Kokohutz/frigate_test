"""Knows what would save CPU time, how much, and what the price of it is."""

from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any

from frigate.camera.resting import late_after, rest_limit
from frigate.config import CameraConfig
from frigate.config.camera.camera import CameraTypeEnum
from frigate.const import REPLAY_CAMERA_PREFIX

# share of the time for detection that the CPU saver avoids with a model that takes
# pictures of any size, and with others
SAVED_ELASTIC = 0.6
SAVED_FIXED = 0.25

# pictures per second that are enough for detection, and how much of the time for
# looking at them depends on their number. The rest depends on what moves
GOOD_FPS = 5
LOOKS_PER_PICTURE = 0.5

# percent of a core that a resting camera takes, no matter how large its picture is, and
# the share of what decoding all pictures takes for one complete picture per second
RESTING_COST = 0.25
RESTING_SHARE = 0.3

# percent of a core that decoding takes on a small CPU: for each camera, and for every
# million pixels per second. Mostly, only the relation between two of them matters
STREAM_COST = 0.6
PIXEL_COST = 0.33
# reading one more stream from the camera
CONNECTION_COST = 0.3

# the longest time between two complete pictures that a camera can be told to wait for,
# seconds. More than that is too long to notice somebody
MAX_DELAY = 4.0

# a stream is too large for detection if it has this many times the pixels that are
# looked at, or takes this many percent of a core to decode
TOO_LARGE = 2.0
HEAVY_VIDEO = 3.0
# what cameras usually offer as the small stream: width, height, and rate
SMALL_STREAM = (640, 360, 15.0)

# pictures per second that the camera has to send for a lower rate to be worth it, and
# the one to recommend
HIGH_FPS = 16
CAMERA_FPS = 10


class Kind(StrEnum):
    """What can be done to save CPU time."""

    SAVER = "saver"
    REST = "rest"
    DELAY = "delay"
    KEYFRAMES = "keyframes"
    STREAM = "stream"
    DETECT_FPS = "detect_fps"
    CAMERA_FPS = "camera_fps"
    MODEL = "model"


@dataclass
class CameraFacts:
    """What is known about a camera. Costs are in percent of a core."""

    config: CameraConfig
    # whether detection takes CPU time, and whether the model takes any size of picture
    on_cpu: bool
    is_elastic: bool
    # what it takes to get pictures out of the video, to find objects in them, and to
    # follow these
    video: float
    look: float
    follow: float
    # why it can't rest, see get_rest_stats
    obstacle: str | None = None
    # seconds between two complete pictures, 0 if that isn't known
    keyframe_interval: float = 0.0
    # percent of a core that the video takes while the camera is awake, 0 if unknown
    awake_cost: float = 0.0
    # share of the time without anything new to see, None if that isn't known
    quiet: float | None = None
    # the stream that detection gets, 0 for what isn't known
    width: int = 0
    height: int = 0
    fps: float = 0.0
    # a smaller stream that the camera offers, and whether somebody has looked for one
    smaller: tuple[int, int, float] | None = None
    has_looked: bool = False


@dataclass(frozen=True)
class Advice:
    """Something that would save CPU time."""

    kind: Kind
    camera: str | None
    # about how many percent of a core it would save
    saves: float
    # numbers for the explanation
    params: dict[str, float] = field(default_factory=dict)
    # what to change in the camera's settings, None if Frigate can't do it by itself
    settings: dict[str, Any] | None = None
    needs_restart: bool = False

    @property
    def id(self) -> str:
        """What this is called in requests."""
        return f"{self.kind}:{self.camera}" if self.camera else str(self.kind)


def advise(cameras: list[CameraFacts], min_saving: float = 0.5) -> list[Advice]:
    """Get everything that would save CPU time, what saves most first.

    Args:
        cameras: What is known about the cameras
        min_saving: Leave out what saves less than this many percent of a core
    """
    advice = [
        item
        for facts in cameras
        if facts.config.enabled
        and not (facts.config.name or "").startswith(REPLAY_CAMERA_PREFIX)
        for item in _for_camera(facts)
    ]

    # models are for all cameras, so there is one place to change them
    fixed = [f for f in cameras if f.on_cpu and not f.is_elastic]
    saves = SAVED_ELASTIC * sum(facts.look for facts in fixed)
    advice.append(Advice(Kind.MODEL, None, saves))

    advice = [item for item in advice if item.saves >= min_saving]
    return sorted(advice, key=lambda item: -item.saves)


def _for_camera(facts: CameraFacts) -> Iterator[Advice]:
    config = facts.config
    detect = config.detect
    name = config.name

    if not detect.enabled:
        return

    if facts.on_cpu and not detect.cpu_saver.enabled:
        yield Advice(
            Kind.SAVER,
            name,
            (SAVED_ELASTIC if facts.is_elastic else SAVED_FIXED) * facts.look,
            settings={"detect": {"cpu_saver": {"enabled": True}}},
        )

    yield from _for_resting(facts)

    # cars can be gone before anybody could read their plates
    needs_more = config.onvif.autotracking.enabled_in_config or _reads_plates(config)

    if detect.fps > GOOD_FPS and not needs_more:
        share = 1 - GOOD_FPS / detect.fps
        yield Advice(
            Kind.DETECT_FPS,
            name,
            share * (facts.follow + LOOKS_PER_PICTURE * facts.look),
            {"fps": detect.fps, "new_fps": GOOD_FPS},
            {"detect": {"fps": GOOD_FPS}},
            needs_restart=True,
        )

    yield from _for_stream(facts)


def _reads_plates(config: CameraConfig) -> bool:
    return config.lpr.enabled or config.type == CameraTypeEnum.lpr


def _could_rest(facts: CameraFacts) -> bool:
    """Whether a camera would rest if it was allowed to, as far as anybody knows."""
    if facts.config.rest_obstacle is not None:
        return False

    # as long as it may not, ffmpeg decodes the stream, which doesn't tell
    interval = facts.keyframe_interval
    return not interval or interval <= late_after(
        facts.config.detect.cpu_saver.max_delay
    )


def _for_resting(facts: CameraFacts) -> Iterator[Advice]:
    """Get what would let a camera rest while nothing moves."""
    saver = facts.config.detect.cpu_saver
    interval = facts.keyframe_interval

    if not saver.rest:
        if _could_rest(facts):
            yield Advice(
                Kind.REST,
                facts.config.name,
                _rest_saves(facts),
                {"delay": saver.max_delay},
                {"detect": {"cpu_saver": {"rest": True}}},
            )
    # this may have been changed since the statistics were collected
    elif facts.obstacle == "keyframes" and interval > late_after(
        rest_limit(facts.config)
    ):
        delay = _delay_for(interval)

        if delay <= MAX_DELAY:
            yield Advice(
                Kind.DELAY,
                facts.config.name,
                _rest_saves(facts),
                {
                    "interval": round(interval, 1),
                    "delay": saver.max_delay,
                    "new_delay": delay,
                },
                {"detect": {"cpu_saver": {"max_delay": delay}}},
            )
        else:
            yield Advice(
                Kind.KEYFRAMES,
                facts.config.name,
                _rest_saves(facts, 1.0),
                {"interval": round(interval, 1), "fps": round(facts.fps)},
            )


def _delay_for(interval: float) -> float:
    """Get the longest delay to set so that a camera can rest, in half seconds."""
    delay = 0.5

    # some of them are a bit late now and then
    while delay < interval - 0.1:
        delay += 0.5

    return delay


def _rest_saves(facts: CameraFacts, interval: float | None = None) -> float:
    """Estimate what a camera saves by resting.

    Args:
        facts: What is known about the camera
        interval: Seconds between two complete pictures, if that is to change
    """
    interval = interval or facts.keyframe_interval or 1.0
    # the first one is how much it was some time ago if it may not rest anymore
    awake = max(facts.awake_cost, facts.video)
    resting = min(awake, RESTING_COST + RESTING_SHARE * awake / interval)
    looks = min(1.0, 1 / (interval * facts.config.detect.fps))
    return (facts.quiet or 0.0) * (awake - resting + facts.follow * (1 - looks))


def _for_stream(facts: CameraFacts) -> Iterator[Advice]:
    """Get what would make the video itself take less time."""
    config = facts.config
    width, height = config.detect.width or 0, config.detect.height or 0
    pixels = facts.width * facts.height
    small_pixels = SMALL_STREAM[0] * SMALL_STREAM[1]

    if pixels:
        wanted = min(max(small_pixels, width * height), 2 * small_pixels)
        is_large = pixels >= TOO_LARGE * wanted
    else:
        # it's decoded by ffmpeg, which doesn't tell
        is_large = facts.video >= HEAVY_VIDEO

    smaller = facts.smaller or SMALL_STREAM
    # faces and plates are read from the pictures for detection
    needs_detail = _reads_plates(config) or config.face_recognition.enabled

    if is_large and not (needs_detail and smaller[0] < width):
        after = _decoding_cost(smaller[0] * smaller[1], smaller[2] or 15.0)

        if facts.obstacle == "hardware":
            # what it takes to get pictures from a graphics chip doesn't depend on how
            # large they were. A small stream needs no chip, and the camera can rest
            small = replace(facts, video=after, awake_cost=0.0, keyframe_interval=0.0)
            saves = facts.video - after + _rest_saves(small)
        else:
            before = _decoding_cost(pixels or 3 * small_pixels, facts.fps or 20.0)
            saves = facts.video * max(0.0, 1 - after / before)

        params: dict[str, float] = {
            "width": facts.width,
            "height": facts.height,
            "detect_width": width,
            "detect_height": height,
            "has_looked": facts.has_looked,
        }

        if facts.smaller is not None:
            params |= {"new_width": smaller[0], "new_height": smaller[1]}

        yield Advice(
            Kind.STREAM,
            config.name,
            saves - CONNECTION_COST,
            params,
            # which address it is stays on the server
            {} if facts.smaller is not None else None,
            needs_restart=True,
        )

        if facts.smaller is not None or not facts.has_looked:
            return

    new_fps = max(CAMERA_FPS, config.detect.fps)

    if facts.obstacle == "hardware":
        # how many pictures it goes through makes little difference to the CPU
        return

    if facts.fps >= HIGH_FPS and facts.fps > new_fps:
        rests = config.can_rest and facts.obstacle is None
        awake = 1 - (facts.quiet or 0.0) if rests else 1.0
        detect_input = next(i for i in config.ffmpeg.inputs if "detect" in i.roles)
        yield Advice(
            Kind.CAMERA_FPS,
            config.name,
            awake * max(facts.awake_cost, facts.video) * (1 - new_fps / facts.fps),
            {
                "fps": round(facts.fps),
                "new_fps": new_fps,
                "is_recorded": config.record.enabled and "record" in detect_input.roles,
            },
        )


def _decoding_cost(pixels: int, fps: float) -> float:
    """Estimate how many percent of a core it takes to decode a stream."""
    return STREAM_COST + PIXEL_COST * pixels * fps / 1e6
