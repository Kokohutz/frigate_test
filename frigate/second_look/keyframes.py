"""Reads pictures out of recordings, without decoding anything.

A keyframe is a whole picture, while all others only hold what has changed since. So
these can be handed out as they are, to be decoded where the time is. The others can't do
without all pictures since the last keyframe.
"""

import os
import struct
from collections.abc import Sequence
from typing import NamedTuple

from frigate.util.mp4 import (
    DAMAGE,
    VISUAL_ENTRY_SIZE,
    UnreadableMovie,
    boxes_in,
    need,
    read_edits,
    read_index,
    read_offsets,
    read_scale,
    read_sizes,
    read_sync,
    read_times,
    tracks_in,
)

PARAMETER_BOXES = {b"avcC": "avc1", b"hvcC": "hvc1"}


class Keyframe(NamedTuple):
    """Where a picture is in a file."""

    # seconds since the start of the recording
    time: float
    offset: int
    size: int


class Video(NamedTuple):
    """What a decoder has to know about a recording."""

    # like browsers call it, such as avc1.640028
    codec: str
    # the parameter sets for the decoder
    description: bytes
    width: int
    height: int
    keyframes: list[Keyframe]


class Picture(NamedTuple):
    """Where any picture is in a file."""

    # seconds since the start of the recording
    time: float
    offset: int
    size: int
    is_keyframe: bool


def read_video(path: str) -> Video:
    """Find the keyframes of a recording.

    Args:
        path: An MP4 file with H.264 or H.265

    Returns:
        The keyframes, and what's needed to decode them

    Raises:
        UnreadableMovie: The file is incomplete, or has an unknown kind of video
        OSError: The file can't be read
    """
    return read_pictures(path)[0]


def read_pictures(path: str) -> tuple[Video, list[Picture]]:
    """Find all pictures of a recording.

    Args:
        path: An MP4 file with H.264 or H.265

    Returns:
        What's needed to decode them, and the pictures in the order in which a decoder
        needs them

    Raises:
        UnreadableMovie: The file is incomplete, or has an unknown kind of video
        OSError: The file can't be read
    """
    with open(path, "rb") as file:
        index = read_index(file)

    try:
        return _read_video_track(index)
    except DAMAGE as e:
        raise UnreadableMovie(f"{path} is damaged: {e!r}") from e


def read_keyframes(path: str, keyframes: Sequence[Keyframe | Picture]) -> list[bytes]:
    """Read the encoded pictures.

    Args:
        path: The recording
        keyframes: Which pictures to read

    Returns:
        Each picture, with the length of every part in front of it like in the file

    Raises:
        UnreadableMovie: The file is shorter than it should be
        OSError: The file can't be read
    """
    pictures = []

    with open(path, "rb") as file:
        for keyframe in keyframes:
            picture = os.pread(file.fileno(), keyframe.size, keyframe.offset)

            if len(picture) != keyframe.size:
                raise UnreadableMovie(f"{path} is cut off")

            pictures.append(picture)

    return pictures


def _read_video_track(index: memoryview) -> tuple[Video, list[Picture]]:
    track = next((track for kind, track in tracks_in(index) if kind == b"vide"), None)

    if track is None:
        raise UnreadableMovie("There's no video in it")

    media = need(track, b"mdia")
    table = need(media, b"minf", b"stbl")
    codec, description, width, height = _read_format(need(table, b"stsd"))

    sizes = read_sizes(table)
    offsets = read_offsets(table, sizes)
    times = read_times(table, len(sizes))
    scale = read_scale(need(media, b"mdhd"))
    wait, first, _ = read_edits(track, scale, read_scale(need(index, b"mvhd")))
    keyframes = set(read_sync(table, len(sizes)))
    pictures = [
        Picture((time - first + wait) / scale, offset, size, i in keyframes)
        for i, (time, offset, size) in enumerate(zip(times, offsets, sizes))
    ]
    video = Video(
        codec,
        description,
        width,
        height,
        [Keyframe(*picture[:3]) for picture in pictures if picture.is_keyframe],
    )
    return video, pictures


def _read_format(descriptions: memoryview) -> tuple[str, bytes, int, int]:
    """Get the codec, its parameter sets, and the size of the pictures."""
    kind, entry = next(boxes_in(descriptions[8:]))

    for name, content in boxes_in(entry[VISUAL_ENTRY_SIZE:]):
        if name in PARAMETER_BOXES:
            parameters = bytes(content)
            width, height = struct.unpack_from(">HH", entry, 24)
            suffix = (
                parameters[1:4].hex() if name == b"avcC" else _describe_hevc(parameters)
            )
            return f"{PARAMETER_BOXES[name]}.{suffix}", parameters, width, height

    raise UnreadableMovie(f"Can't handle {kind.decode('latin-1')} video")


def _describe_hevc(parameters: bytes) -> str:
    """Name the variant of H.265 like RFC 6381 wants it."""
    profile, compatible, constraints, level = struct.unpack_from(
        ">BI6sB", parameters, 1
    )
    space = ("", "A", "B", "C")[profile >> 6]
    tier = "H" if profile & 0x20 else "L"
    reversed_flags = int(f"{compatible:032b}"[::-1], 2)

    return ".".join(
        [
            f"{space}{profile & 0x1F}",
            f"{reversed_flags:X}",
            f"{tier}{level}",
            *(f"{byte:X}" for byte in constraints.rstrip(b"\0")),
        ]
    )
