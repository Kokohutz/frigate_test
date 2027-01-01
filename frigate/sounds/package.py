"""Packs the sound of recordings, so that others can tell what's to be heard.

The server neither decodes nor encodes anything for that.
"""

import json
import struct
from collections.abc import Mapping, Sequence
from typing import NamedTuple

from frigate.sounds.kinds import KINDS, SoundEnum
from frigate.sounds.track import Sound


class Wanted(NamedTuple):
    """A recording that somebody has to listen to."""

    # its id in the database
    recording: str
    camera: str
    # seconds since the epoch
    start: float
    sound: Sound
    # what to listen for, and from which likelihood on it counts
    limits: Mapping[SoundEnum, float]


def pack(id: str, recordings: Sequence[Wanted]) -> bytes:
    """Put everything into one message, which doesn't tell where and when that was.

    Args:
        id: What this package is called in the answer
        recordings: What to listen to

    Returns:
        The length of the header, the header as JSON, and then the sound of each
        recording as AAC in frames of ADTS
    """
    labels = dict.fromkeys(
        label for recording in recordings for label in recording.limits
    )
    header = json.dumps(
        {
            "id": id,
            "classes": {label: KINDS[label].classes for label in labels},
            "recordings": [
                {"size": len(recording.sound.data), "limits": dict(recording.limits)}
                for recording in recordings
            ],
        },
        separators=(",", ":"),
    ).encode()
    return b"".join(
        [
            struct.pack("<I", len(header)),
            header,
            *(recording.sound.data for recording in recordings),
        ]
    )
