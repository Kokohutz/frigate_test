"""Packs pictures of somebody, so that others can describe what they look like.

The server neither decodes nor encodes anything for that. It hands out keyframes of the
recordings if there may be a face to see, and the picture that was saved of them. In a
crowd, a tracked object may go over from one person to another. Whoever is in the saved
picture is the one it's about, so that one tells whom to look at in the others.
"""

import base64
import json
import struct
from collections.abc import Collection, Sequence
from typing import Any, NamedTuple, cast

import numpy as np

from frigate.const import STREAM_TYPE_MAIN
from frigate.models import Event, Recordings
from frigate.people.store import Stage
from frigate.second_look.keyframes import (
    Keyframe,
    Video,
    read_keyframes,
    read_video,
)
from frigate.second_look.looks import Area
from frigate.util.file import get_event_snapshot_path, get_event_thumbnail_bytes
from frigate.util.image import calculate_crop
from frigate.util.mp4 import UnreadableMovie

# Somebody has to be this tall in a picture, in pixels, so that a face has about 21 from
# one side to the other. In smaller ones, hardly anybody can be recognized
MIN_HEIGHT_FOR_FACE = 250

MAX_PICTURES = 5
# for the clothes, it doesn't take as many
MAX_PICTURES_WITHOUT_FACE = 2
MAX_BYTES = 5 * 1024 * 1024
# seconds between two pictures. More of them hardly show anything else
MIN_INTERVAL = 0.9

# somebody may walk around for hours
MAX_RECORDINGS = 8

# Those pictures are the best in which somebody is close, so they are far down in the
# picture. Whoever comes closer also shows their face, which is worth this share of the
# picture's height. So is another moment, if it's a few seconds away from all others
COMING_CLOSER = 0.15
OTHER_MOMENT = 0.1
OTHER_MOMENT_AWAY = 4.0

# where to look for them, in times of their height, and at least that many pixels
LOOK_SIZE = 2.5
MIN_LOOK_SIDE = 320


class Place(NamedTuple):
    """Where somebody should be, as shares of the picture's width and height."""

    # in the middle between the feet
    x: float
    y: float
    height: float


class Portrait(NamedTuple):
    """A picture of somebody."""

    data: bytes
    # In a keyframe: which part of the picture to search for them, and where they should be
    look: Area | None
    place: Place | None
    # in the picture that was saved of them: where they are for certain
    box: Area | None


class Portraits(NamedTuple):
    """Pictures of somebody that one decoder can decode."""

    # what the keyframes are from, None if there are none
    video: Video | None
    # The one that was saved of them comes first, which any browser can open. Next to
    # keyframes, it only has to tell what they wear
    pictures: list[Portrait]
    # what's done after looking at them
    stage: Stage

    @property
    def has_saved(self) -> bool:
        """Whether the first one is the picture that was saved of them."""
        return bool(self.pictures) and self.pictures[0].box is not None

    def pack(self, id: str) -> bytes:
        """Put everything into one message, which doesn't tell who, where, and when.

        Args:
            id: What this package is called in the answer

        Returns:
            The length of the header, the header as JSON, and then all pictures
        """
        header = json.dumps(
            {
                "id": id,
                "video": self.video
                and {
                    "codec": self.video.codec,
                    "description": base64.b64encode(self.video.description).decode(),
                    "width": self.video.width,
                    "height": self.video.height,
                },
                "pictures": [
                    {
                        "size": len(picture.data),
                        "look": _rounded(picture.look),
                        "place": _rounded(picture.place),
                        "box": _rounded(picture.box),
                    }
                    for picture in self.pictures
                ],
            },
            separators=(",", ":"),
        ).encode()
        return b"".join(
            [
                struct.pack("<I", len(header)),
                header,
                *(picture.data for picture in self.pictures),
            ]
        )


def _rounded(values: Sequence[float] | None) -> list[float] | None:
    return None if values is None else [round(value, 4) for value in values]


class _Path:
    """Where somebody was at any time."""

    def __init__(self, event: Event, shift: float) -> None:
        """Read it from a tracked object.

        Args:
            event: The tracked object
            shift: How many seconds later something is in the recordings than its path
                says
        """
        data = event.data or {}
        x, y, width, height = data["box"]
        points = [
            (time + shift, *place) for place, time in data.get("path_data") or []
        ] or [(cast(float, event.start_time) + shift, x + width / 2, y + height)]
        self.height = height
        self.times, self.x, self.y = np.array(sorted(points), dtype=float).T

    def at(self, time: float) -> Place:
        return Place(
            float(np.interp(time, self.times, self.x)),
            float(np.interp(time, self.times, self.y)),
            self.height,
        )

    def rate(self, time: float) -> float:
        """Tell how much there should be to see of somebody."""
        before, now, after = (self.at(time + step).y for step in (-0.5, 0, 0.5))
        return now + (COMING_CLOSER if after > before + 0.005 else 0)


def pack_somebody(
    event: Event,
    shift: float,
    codecs: Collection[str],
    time_until_gone: float = 0,
    frame_shape: tuple[int, int] | None = None,
) -> Portraits:
    """Choose pictures of somebody, and read them.

    Args:
        event: Their tracked object, which is over
        shift: How many seconds later something is in the recordings than its path says
        codecs: The kinds of video that can be decoded, "avc1" and "hvc1"
        time_until_gone: For how many seconds nobody was seen any more in the end
        frame_shape: Height and width of the pictures in which they were found. None if
            that was in the recordings

    Returns:
        The pictures, of which there may be none
    """
    if not (event.data or {}).get("box"):
        return Portraits(None, [], Stage.EVERYTHING)

    path = _Path(event, shift)
    start = cast(float, event.start_time) + shift
    # somebody who only stands there has no new places in their path
    end = max(path.times[-1], cast(float, event.end_time) + shift - time_until_gone)
    moments = _find_moments(str(event.camera), path, start, end)
    snapshot = _read_snapshot(event)
    stage = Stage.EVERYTHING

    if moments:
        video = moments[0].video

        if path.height * video.height >= MIN_HEIGHT_FOR_FACE:
            count = MAX_PICTURES
        else:
            # their snapshot is as good, and there's less to do
            count = 0 if snapshot else MAX_PICTURES_WITHOUT_FACE

        if count and video.codec.partition(".")[0] not in codecs:
            count = 0
            stage = Stage.SNAPSHOT

        if count and (pictures := _read_pictures(_choose(moments, path, count), path)):
            saved = snapshot or _read_thumbnail(
                event, frame_shape or (video.height, video.width)
            )
            return Portraits(video, [*([saved] if saved else []), *pictures], stage)

    saved = snapshot or (_read_thumbnail(event, frame_shape) if frame_shape else None)
    return Portraits(None, [saved] if saved else [], stage)


class _Moment(NamedTuple):
    """A keyframe in which somebody should be."""

    time: float
    recording: str
    video: Video
    keyframe: Keyframe


def _find_moments(camera: str, path: _Path, start: float, end: float) -> list[_Moment]:
    """Find the keyframes of the recordings in which somebody should be."""
    recordings: list[Any] = list(
        Recordings.select(Recordings.path, Recordings.start_time, Recordings.end_time)
        .where(
            Recordings.camera == camera,
            Recordings.stream_type == STREAM_TYPE_MAIN,
            Recordings.start_time <= end,
            Recordings.end_time >= start,
        )
        .order_by(Recordings.start_time)
    )

    if len(recordings) > MAX_RECORDINGS:
        # those in which there should be the most to see
        def rate(recording: Any) -> float:
            times = path.times[
                (path.times >= recording.start_time)
                & (path.times <= recording.end_time)
            ]
            middle = (recording.start_time + recording.end_time) / 2
            return max(path.rate(time) for time in (*times, middle))

        best = sorted(recordings, key=rate, reverse=True)[:MAX_RECORDINGS]
        recordings = sorted(best, key=lambda recording: recording.start_time)

    moments: list[_Moment] = []

    for recording in recordings:
        try:
            video = read_video(recording.path)
        except (OSError, UnreadableMovie):
            continue

        # a decoder has to start anew for another kind of video
        if moments and video.description != moments[0].video.description:
            continue

        moments += [
            _Moment(
                recording.start_time + keyframe.time, recording.path, video, keyframe
            )
            for keyframe in video.keyframes
            if start <= recording.start_time + keyframe.time <= end
        ]

    return moments


def _choose(moments: list[_Moment], path: _Path, count: int) -> list[_Moment]:
    """Choose the moments in which there's the most to see, at different times."""
    chosen: list[_Moment] = []
    ratings = {moment.time: path.rate(moment.time) for moment in moments}
    size = 0

    while len(chosen) < count:

        def rate(moment: _Moment) -> float:
            away = min(
                (abs(moment.time - other.time) for other in chosen),
                default=OTHER_MOMENT_AWAY,
            )
            return ratings[moment.time] + OTHER_MOMENT * min(
                1, away / OTHER_MOMENT_AWAY
            )

        possible = [
            moment
            for moment in moments
            if all(abs(moment.time - other.time) >= MIN_INTERVAL for other in chosen)
        ]

        if not possible:
            break

        best = max(possible, key=rate)
        size += best.keyframe.size

        if chosen and size > MAX_BYTES:
            break

        chosen.append(best)

    return sorted(chosen, key=lambda moment: moment.time)


def _read_pictures(moments: list[_Moment], path: _Path) -> list[Portrait]:
    pictures = []

    for time, recording, video, keyframe in moments:
        try:
            data = read_keyframes(recording, [keyframe])[0]
        except (OSError, UnreadableMovie):
            continue

        place = path.at(time)
        look = _look_around(place, video.width, video.height)
        pictures.append(Portrait(data, look, place, None))

    return pictures


def _look_around(place: Place, width: int, height: int) -> Area:
    """Choose the part of a picture in which a model finds somebody easily."""
    side = max(MIN_LOOK_SIDE, LOOK_SIZE * place.height * height)
    w, h = min(1.0, side / width), min(1.0, side / height)
    left = min(1 - w, max(0.0, place.x - w / 2))
    top = min(1 - h, max(0.0, place.y - place.height / 2 - h / 2))
    return left, top, left + w, top + h


def _read_snapshot(event: Event) -> Portrait | None:
    """Read the picture that was saved of somebody, if there's nothing drawn on it."""
    path, _ = get_event_snapshot_path(event, clean_only=True)

    if path is None:
        return None

    try:
        with open(path, "rb") as file:
            data = file.read()
    except OSError:
        return None

    x, y, width, height = event.data["box"]
    return Portrait(data, None, None, (x, y, x + width, y + height))


def _read_thumbnail(event: Event, frame_shape: tuple[int, int]) -> Portrait | None:
    """Read the small picture that's saved of everybody.

    Args:
        event: Their tracked object
        frame_shape: Height and width of the picture that it was cut out of
    """
    data = get_event_thumbnail_bytes(event)

    if data is None:
        return None

    height, width = frame_shape
    x, y, box_width, box_height = event.data["box"]
    box = [
        round(side * size)
        for side, size in zip(
            (x, y, x + box_width, y + box_height), (width, height) * 2
        )
    ]
    left, top, right, bottom = calculate_crop(frame_shape, box)

    def share(side: int, start: int, end: int) -> float:
        return min(1.0, max(0.0, (side - start) / (end - start)))

    return Portrait(
        data,
        None,
        None,
        (
            share(box[0], left, right),
            share(box[1], top, bottom),
            share(box[2], left, right),
            share(box[3], top, bottom),
        ),
    )
