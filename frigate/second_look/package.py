"""Packs pictures from recordings, for somebody else to look at.

The server hands out the recordings' own keyframes. It neither decodes nor encodes
anything, so that this costs it next to nothing.
"""

import base64
import json
import struct
from typing import NamedTuple, cast

from frigate.second_look.keyframes import (
    Keyframe,
    Video,
    read_keyframes,
    read_video,
)
from frigate.second_look.looks import GRID, Area, choose_looks
from frigate.second_look.worklist import Stretch
from frigate.util.mp4 import UnreadableMovie

# seconds between two pictures. More of them hardly show anything else
MIN_INTERVAL = 0.95
MAX_BYTES = 6 * 1024 * 1024


class PackedPicture(NamedTuple):
    """A picture and what's to do with it."""

    # the id of the recording that it's from
    recording: str
    time: float
    data: bytes
    # which parts to look at
    looks: list[Area]
    # where something moved around that time, None if nobody knows
    motion: dict[str, int] | None

    def shows_motion_at(self, box: Area) -> bool:
        """Whether something moved in the middle of a box."""
        if self.motion is None:
            return True

        x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        column, row = (min(GRID - 1, max(0, int(v * GRID))) for v in (x, y))
        return str(row * GRID + column) in self.motion


class Package(NamedTuple):
    """Pictures of one camera, which one decoder can decode one after the other."""

    camera: str
    recordings: list[str]
    video: Video
    pictures: list[PackedPicture]

    def without_pictures(self) -> "Package":
        """Leave out the pictures themselves, which can be several megabytes."""
        return self._replace(
            pictures=[picture._replace(data=b"") for picture in self.pictures]
        )

    def pack(self, id: str, min_score: float, is_anonymous: bool = False) -> bytes:
        """Put everything into one message.

        Args:
            id: What this package is called in the answer
            min_score: How sure a detection has to be to matter
            is_anonymous: Don't tell which camera it was, and when

        Returns:
            The length of the header, the header as JSON, and then all pictures
        """
        header = json.dumps(
            {
                "id": id,
                **({} if is_anonymous else {"camera": self.camera}),
                "min_score": min_score,
                "codec": self.video.codec,
                "description": base64.b64encode(self.video.description).decode(),
                "width": self.video.width,
                "height": self.video.height,
                "recordings": len(self.recordings),
                "pictures": [
                    {
                        **({} if is_anonymous else {"time": round(picture.time, 3)}),
                        "size": len(picture.data),
                        "looks": [
                            [round(v, 4) for v in look] for look in picture.looks
                        ],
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


class Unusable(NamedTuple):
    """Recordings without pictures, by their ids."""

    # nobody will ever be able to read these
    damaged: list[str]
    # they don't exist, or only for the moment
    missing: list[str]


def pack_stretch(stretch: Stretch) -> tuple[Package | None, Unusable]:
    """Read the pictures of recordings.

    Args:
        stretch: The recordings

    Returns:
        As many of the latest pictures as fit into a package, or None if there are
        none, and what couldn't be used
    """
    video: Video | None = None
    recordings: list[str] = []
    pictures: list[PackedPicture] = []
    unusable = Unusable([], [])
    size = 0

    for recording in reversed(stretch.recordings):
        try:
            current = read_video(recording.path)
            keyframes = _choose(current.keyframes)
            size += sum(keyframe.size for keyframe in keyframes)

            # a decoder has to start anew for another kind of video
            if video and (size > MAX_BYTES or current.description != video.description):
                break

            data = read_keyframes(recording.path, keyframes)
        except (OSError, UnreadableMovie) as e:
            kind = unusable.missing if isinstance(e, OSError) else unusable.damaged
            kind.append(recording.id)

            if video:
                break

            continue

        video = video or current
        looks = choose_looks(recording.motion_heatmap, video.width, video.height)
        recordings.insert(0, recording.id)
        pictures = [
            PackedPicture(
                recording.id,
                cast(float, recording.start_time) + keyframe.time,
                picture,
                looks,
                recording.motion_heatmap,
            )
            for keyframe, picture in zip(keyframes, data, strict=True)
        ] + pictures

    if video is None:
        return None, unusable

    return Package(stretch.camera, recordings, video, pictures), unusable


def _choose(keyframes: list[Keyframe]) -> list[Keyframe]:
    """Leave out pictures that come soon after another one."""
    chosen: list[Keyframe] = []

    for keyframe in keyframes:
        if not chosen or keyframe.time - chosen[-1].time >= MIN_INTERVAL:
            chosen.append(keyframe)

    return chosen
