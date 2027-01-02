"""Packs pictures of a place from just before somebody came, and after they had left.

Whoever compares them gets a few whole pictures out of the recordings as they are. The
server decodes nothing.
"""

import base64
import json
import math
import struct
from collections.abc import Collection, Sequence
from typing import NamedTuple, cast

from frigate.const import STREAM_TYPE_MAIN, STREAM_TYPE_SUB
from frigate.models import Event, Recordings
from frigate.second_look.keyframes import Keyframe, Video, read_keyframes, read_video
from frigate.second_look.looks import Area
from frigate.second_look.moments import Path
from frigate.util.mp4 import UnreadableMovie

# So many pictures of each time are enough to tell what stays in its place. With fewer,
# what moves could be taken for that
MAX_PICTURES = 5
MIN_PICTURES = 3
# seconds between two of them at least. What moves is hardly anywhere else before that
MIN_INTERVAL = 0.9
# how far from the visit they may be, in seconds
BEFORE = 60.0
AFTER = 60.0
# Somebody may be half in the picture before they are noticed, and after they are lost
MARGIN = 0.5
MAX_BYTES = 8 * 1024 * 1024
# more pixels than this don't help
ENOUGH_WIDTH = 640

# How far somebody can reach to all sides, in times of their height
REACH = 0.25
# the places along their way are at most so many of their heights away from each other
STEP = 0.25
MAX_AREAS = 200


class Side(NamedTuple):
    """Pictures from before or after a visit, with the closest one to it first."""

    pictures: list[bytes]
    # when they were taken, in the time of the recordings
    times: list[float]


class Comparison(NamedTuple):
    """Everything one needs to tell what has changed."""

    video: Video
    before: Side
    after: Side
    # where somebody could have put something, or taken it from
    areas: list[Area]
    # how high they are, as a share of the picture's height
    height: float

    def pack(self, id: str) -> bytes:
        """Put everything into one message, which doesn't tell where and when it was.

        Args:
            id: What this package is called in the answer

        Returns:
            The length of the header, the header as JSON, and then all pictures
        """
        header = json.dumps(
            {
                "id": id,
                "video": {
                    "codec": self.video.codec,
                    "description": base64.b64encode(self.video.description).decode(),
                    "width": self.video.width,
                    "height": self.video.height,
                },
                "before": [len(picture) for picture in self.before.pictures],
                "after": [len(picture) for picture in self.after.pictures],
                "areas": [[round(side, 4) for side in area] for area in self.areas],
                "height": round(self.height, 4),
            },
            separators=(",", ":"),
        ).encode()
        return b"".join(
            [
                struct.pack("<I", len(header)),
                header,
                *self.before.pictures,
                *self.after.pictures,
            ]
        )


class UnknownCodec(Exception):
    """Whoever wants to compare the pictures can't decode them."""


class _Shot(NamedTuple):
    """A whole picture in a recording."""

    path: str
    time: float
    keyframe: Keyframe


def pack_visit(
    event: Event,
    others: Sequence[Event],
    shift: float,
    codecs: Collection[str],
    time_until_gone: float = 0,
) -> Comparison | None:
    """Read pictures from before and after a visit.

    Args:
        event: The tracked person
        others: Everybody else who was there at the same time
        shift: How many seconds later something is in the recordings than in paths
        codecs: The kinds of video that can be decoded, "avc1" and "hvc1"
        time_until_gone: For how many seconds somebody wasn't seen any more in the end

    Returns:
        The pictures, or None if there aren't enough

    Raises:
        UnknownCodec: There are some, but they can't be decoded
    """
    start = cast(float, event.start_time) + shift - MARGIN
    path = Path(event, shift)
    end = max(
        path.times[-1], cast(float, event.end_time) + shift - time_until_gone + MARGIN
    )

    # the small stream is enough, if there is one
    for stream in (STREAM_TYPE_SUB, STREAM_TYPE_MAIN):
        found = _find_shots(str(event.camera), stream, start, end)

        if found is not None:
            break
    else:
        return None

    video, before, after = found

    if video.codec.partition(".")[0] not in codecs:
        raise UnknownCodec(video.codec)

    people = [path, *(Path(other, shift) for other in others)]
    areas = [
        area for person in people for area in _find_reach(person, video, start, end)
    ]

    try:
        return Comparison(
            video, _read(before), _read(after), _thin_out(areas), path.height
        )
    except (OSError, UnreadableMovie):
        return None


def _find_shots(
    camera: str, stream: str, start: float, end: float
) -> tuple[Video, list[_Shot], list[_Shot]] | None:
    """Choose the whole pictures that are the closest to a visit.

    Returns:
        What they are like, those before it and those after it, or None if there aren't
        enough of them or they are too small
    """
    known: dict[str, Video | None] = {}
    after = _choose(camera, stream, end, end + AFTER, known)
    before = _choose(camera, stream, start - BEFORE, start, known, is_backwards=True)

    if min(len(before), len(after)) < MIN_PICTURES:
        return None

    video = known[before[0].path]
    assert video is not None

    if stream == STREAM_TYPE_SUB and video.width < ENOUGH_WIDTH:
        return None

    others = {shot.path for shot in (*before, *after)}

    if any(_differs(video, known[path]) for path in others):
        # somebody has changed the settings of the camera meanwhile
        return None

    return video, before, after


def _differs(video: Video, other: Video | None) -> bool:
    return other is None or video.description != other.description


def _choose(
    camera: str,
    stream: str,
    start: float,
    end: float,
    known: dict[str, Video | None],
    is_backwards: bool = False,
) -> list[_Shot]:
    """Choose some whole pictures, from one end of a time on.

    Args:
        camera: Where they are from
        stream: Which of its streams
        start: When the time starts
        end: When it ends
        known: The recordings that were read, which get more
        is_backwards: Whether to begin at the end

    Returns:
        The pictures in the order in which they were chosen
    """
    recordings = (
        Recordings.select(Recordings.path, Recordings.start_time)
        .where(
            Recordings.camera == camera,
            Recordings.stream_type == stream,
            Recordings.start_time < end,
            Recordings.end_time > start,
        )
        .order_by(
            Recordings.start_time.desc() if is_backwards else Recordings.start_time
        )
    )
    shots: list[_Shot] = []
    total = 0

    for recording in recordings:
        path = str(recording.path)

        if path not in known:
            try:
                known[path] = read_video(path)
            except (OSError, UnreadableMovie):
                known[path] = None

        if (video := known[path]) is None:
            continue

        for keyframe in video.keyframes[:: -1 if is_backwards else 1]:
            time = cast(float, recording.start_time) + keyframe.time

            if not start <= time <= end or (
                shots and abs(time - shots[-1].time) < MIN_INTERVAL
            ):
                continue

            total += keyframe.size

            if len(shots) >= MIN_PICTURES and total > MAX_BYTES / 2:
                return shots

            shots.append(_Shot(path, time, keyframe))

            if len(shots) == MAX_PICTURES:
                return shots

    return shots


def _read(shots: list[_Shot]) -> Side:
    return Side(
        [read_keyframes(shot.path, [shot.keyframe])[0] for shot in shots],
        [shot.time for shot in shots],
    )


def _find_reach(path: Path, video: Video, start: float, end: float) -> list[Area]:
    """Tell where somebody could reach to between two times, as shares of the picture."""
    ratio = video.width / video.height
    beside, below = REACH * path.height / ratio, REACH * path.height
    places = [
        (x, y) for time, x, y in zip(path.times, path.x, path.y) if start <= time <= end
    ] or [(path.x[0], path.y[0])]
    areas = []

    for (x, y), (next_x, next_y) in zip(places, [*places[1:], places[-1]]):
        way = math.hypot((next_x - x) * ratio, next_y - y)
        steps = max(1, math.ceil(way / max(0.01, STEP * path.height)))

        for step in range(steps):
            middle = x + (next_x - x) * step / steps
            bottom = y + (next_y - y) * step / steps
            areas.append(
                (
                    max(0.0, float(middle - path.width / 2 - beside)),
                    max(0.0, float(bottom - path.height)),
                    min(1.0, float(middle + path.width / 2 + beside)),
                    min(1.0, float(bottom + below)),
                )
            )

    return areas


def _thin_out(areas: list[Area]) -> list[Area]:
    """Leave out some if there are too many, which hardly makes a difference."""
    return areas[:: math.ceil(len(areas) / MAX_AREAS) or 1]
