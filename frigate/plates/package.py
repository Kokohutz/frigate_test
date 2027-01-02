"""Packs pieces of recordings in which the license plate of a vehicle may be seen.

A vehicle that passes by is only there for a few seconds, and cameras don't send a whole
picture more often than every few seconds. So whoever reads the plate gets short pieces of
the recording as they are, and what to look at in them. The server decodes nothing.
"""

import base64
import json
import struct
from collections.abc import Collection, Sequence
from typing import NamedTuple, cast

from frigate.models import Event
from frigate.second_look.keyframes import Picture, Video, read_keyframes, read_pictures
from frigate.second_look.looks import Area
from frigate.second_look.moments import Path, Place, find_recordings, look_around
from frigate.util.mp4 import UnreadableMovie

# A plate takes up 13 to 19 % of the width of a car. If that has fewer pixels than this in
# the recording, hardly any can be read
MIN_VEHICLE_WIDTH = 200

# So many pictures are enough to be sure
MAX_LOOKS = 6
MAX_BYTES = 4 * 1024 * 1024
# seconds between two of them. The same moment twice tells nothing new
MIN_INTERVAL = 0.3
# a parked one may be there for hours
MAX_RECORDINGS = 4

# Those pictures are the best in which the vehicle is close, so its wheels are far down in
# the picture. It counts that much against one if a part of the vehicle is outside
CUT_OFF = 1.0
# nothing is missing below the lower edge until then
LOWEST_PLACE = 0.97
# another moment is worth this share of the picture's height, if it's so many seconds away
OTHER_MOMENT = 0.1
OTHER_MOMENT_AWAY = 1.0
# A picture needs all others since the last whole one. This many megabytes more are worth
# as much as the whole height of the picture
EXPENSIVE = 50.0

# where to look for it, in times of its size, and at least that many pixels
LOOK_SIZE = 2.5
MIN_LOOK_SIDE = 640


class Look(NamedTuple):
    """A picture that somebody has to look at."""

    # which one it is of those that belong together
    number: int
    # which part of it to search for the vehicle, and where that should be
    area: Area
    place: Place


class Run(NamedTuple):
    """Pictures that follow each other, the first of which is a whole one."""

    pictures: list[bytes]
    looks: list[Look]


class Runs(NamedTuple):
    """Everything there is to see of a vehicle."""

    video: Video
    runs: list[Run]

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
                "runs": [
                    {
                        "sizes": [len(picture) for picture in run.pictures],
                        "looks": [
                            {
                                "number": look.number,
                                "area": _round(look.area),
                                "place": _round(look.place[:2]),
                            }
                            for look in run.looks
                        ],
                    }
                    for run in self.runs
                ],
            },
            separators=(",", ":"),
        ).encode()
        return b"".join(
            [
                struct.pack("<I", len(header)),
                header,
                *(picture for run in self.runs for picture in run.pictures),
            ]
        )


def _round(values: Sequence[float]) -> list[float]:
    return [round(value, 4) for value in values]


class UnknownCodec(Exception):
    """Whoever wants to read the plate can't decode the recordings."""


class _Group(NamedTuple):
    """A whole picture of a recording, and those that only tell what changes after it."""

    path: str
    # when the recording starts
    start: float
    video: Video
    pictures: list[Picture]
    # how many bytes it takes to get to each of them
    bytes: list[int]


def pack_vehicle(
    event: Event, shift: float, codecs: Collection[str], time_until_gone: float = 0
) -> Runs | None:
    """Choose what somebody has to look at to read the plate of a vehicle, and read it.

    Args:
        event: The tracked object, which is over
        shift: How many seconds later something is in the recordings than its path says
        codecs: The kinds of video that can be decoded, "avc1" and "hvc1"
        time_until_gone: For how many seconds it wasn't seen any more in the end

    Returns:
        The pictures, or None if there are none in which it's large enough

    Raises:
        UnknownCodec: There are some, but they can't be decoded
    """
    if not (event.data or {}).get("box"):
        return None

    path = Path(event, shift)
    start = cast(float, event.start_time) + shift
    # a parked one has no new places in its path
    end = max(path.times[-1], cast(float, event.end_time) + shift - time_until_gone)
    groups = _find_groups(str(event.camera), path, start, end)

    if not groups:
        return None

    video = groups[0].video

    if path.width * video.width < MIN_VEHICLE_WIDTH:
        return None

    if video.codec.partition(".")[0] not in codecs:
        raise UnknownCodec(video.codec)

    size = max(path.width * video.width, path.height * video.height)
    side = max(MIN_LOOK_SIDE, LOOK_SIZE * size)
    runs = []

    for group, numbers in _choose(groups, path, start, end):
        try:
            pictures = read_keyframes(group.path, group.pictures[: numbers[-1] + 1])
        except (OSError, UnreadableMovie):
            continue

        places = [
            path.at(group.start + group.pictures[number].time) for number in numbers
        ]
        runs.append(
            Run(
                pictures,
                [
                    Look(
                        number,
                        look_around(place, side, video.width, video.height),
                        place,
                    )
                    for number, place in zip(numbers, places)
                ],
            )
        )

    return Runs(video, runs) if runs else None


def _find_groups(camera: str, path: Path, start: float, end: float) -> list[_Group]:
    """Find everything in the recordings that may show a vehicle."""
    groups: list[_Group] = []

    for recording in find_recordings(
        camera, path, start, end, lambda time: _rate(path, time), MAX_RECORDINGS
    ):
        try:
            video, pictures = read_pictures(recording.path)
        except (OSError, UnreadableMovie):
            continue

        # a decoder has to start anew for another kind of video
        if groups and video.description != groups[0].video.description:
            continue

        firsts = [i for i, picture in enumerate(pictures) if picture.is_keyframe]

        for first, after in zip(firsts, [*firsts[1:], len(pictures)]):
            those = pictures[first:after]
            times = [recording.start_time + picture.time for picture in those]

            if max(times) < start or min(times) > end:
                continue

            total = 0
            sizes = [total := total + picture.size for picture in those]
            groups.append(
                _Group(recording.path, recording.start_time, video, those, sizes)
            )

    return groups


def _rate(path: Path, time: float) -> float:
    """Tell how well the plate should be seen at a time."""
    place = path.at(time)
    half = path.width / 2
    beside = max(0.0, half - place.x, place.x + half - 1)
    below = max(0.0, place.y - LOWEST_PLACE)
    return float(place.y - below - CUT_OFF * (beside + below))


def _choose(
    groups: list[_Group], path: Path, start: float, end: float
) -> list[tuple[_Group, list[int]]]:
    """Choose the pictures in which there should be the most to see.

    Returns:
        The groups that they are in, each with the numbers of these pictures
    """
    # more would only be closer to each other than it's of use
    candidates = [
        (time, i, number)
        for i, group in enumerate(groups)
        for number, time in _thin_out(group)
        if start <= time <= end
    ]
    ratings = {time: _rate(path, time) for time, _, _ in candidates}
    chosen: list[tuple[float, int, int]] = []
    # how many bytes of each group have to be sent anyway
    needed = [0] * len(groups)

    while len(chosen) < MAX_LOOKS:
        total = sum(needed)
        options = []

        for time, i, number in candidates:
            more = max(0, groups[i].bytes[number] - needed[i])
            away = min(
                (abs(time - other) for other, _, _ in chosen),
                default=OTHER_MOMENT_AWAY,
            )

            # without any picture, there's nothing to read
            if away >= MIN_INTERVAL and (not chosen or total + more <= MAX_BYTES):
                rating = (
                    ratings[time]
                    + OTHER_MOMENT * min(1, away / OTHER_MOMENT_AWAY)
                    - more / 1024 / 1024 / EXPENSIVE
                )
                options.append((rating, time, i, number))

        if not options:
            break

        _, time, i, number = max(options)
        chosen.append((time, i, number))
        needed[i] = max(needed[i], groups[i].bytes[number])

    numbers: dict[int, list[int]] = {}

    for _, i, number in sorted(chosen):
        numbers.setdefault(i, []).append(number)

    return [(groups[i], sorted(those)) for i, those in numbers.items()]


def _thin_out(group: _Group) -> list[tuple[int, float]]:
    """Get the numbers and times of some pictures that are spread over a group."""
    found: list[tuple[int, float]] = []

    for number, picture in enumerate(group.pictures):
        time = group.start + picture.time

        if not found or time - found[-1][1] >= MIN_INTERVAL / 2:
            found.append((number, time))

    return found
