"""Takes the sound out of recordings just as it is, without decoding anything.

Most recordings have AAC. In a file, a decoder has to know some things about it that are
in the index. With a short header in front of every frame, it can be played by itself.
"""

import os
import struct
from typing import NamedTuple

from frigate.util.mp4 import (
    DAMAGE,
    SOUND_ENTRY_SIZE,
    UnreadableMovie,
    boxes_in,
    find,
    need,
    read_count,
    read_index,
    read_offsets,
    read_sizes,
    tracks_in,
)

# samples per second, in the order in which AAC numbers them
RATES = (
    *(96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050),
    *(16000, 12000, 11025, 8000, 7350),
)
# the plain kind of AAC, which the others add something to
LOW_COMPLEXITY = 2
# kinds of AAC that name the plain kind after themselves
ADDITIONS = (5, 29)
# what the parts of a description are called
DESCRIPTION, DECODER, DETAILS = 3, 4, 5
# AAC as in MPEG-4 and in MPEG-2. Others are MP3, for example
AAC_TYPES = (0x40, 0x67)

HEADER_SIZE = 7
# the header has 13 bits for it
MAX_FRAME_SIZE = (1 << 13) - 1
# samples in each frame
FRAME_LENGTH = 1024


class Sound(NamedTuple):
    """The sound of a recording."""

    # AAC frames, each with its header
    data: bytes
    # samples per second
    rate: int
    channels: int
    # seconds
    duration: float


class OtherSound(UnreadableMovie):
    """A recording without sound, or with another kind than AAC."""


def read_sound(path: str) -> Sound:
    """Read the sound of a recording.

    Args:
        path: An MP4 file

    Returns:
        Its first sound track, which any AAC decoder can play

    Raises:
        OtherSound: There's no sound in it, or one that can't be handled
        UnreadableMovie: The file is incomplete
        OSError: The file can't be read
    """
    with open(path, "rb") as file:
        index = read_index(file)

        try:
            parts, rate, channels = _find_frames(index)
            header = _make_header(rate, channels)
        except DAMAGE as e:
            raise UnreadableMovie(f"{path} is damaged: {e!r}") from e

        data = bytearray()

        for offset, sizes in _join(parts):
            # most frames directly follow each other
            block = os.pread(file.fileno(), sum(sizes), offset)

            if len(block) != sum(sizes):
                raise UnreadableMovie(f"{path} is cut off")

            position = 0

            for size in sizes:
                data += _with_size(header, size + HEADER_SIZE)
                data += block[position : position + size]
                position += size

    return Sound(bytes(data), rate, channels, len(parts) * FRAME_LENGTH / rate)


def _find_frames(index: memoryview) -> tuple[list[tuple[int, int]], int, int]:
    """Find out where the frames are, and what a decoder has to know about them."""
    if find(index, b"mvex") is not None:
        raise UnreadableMovie("It is fragmented, so the index isn't complete")

    track = next((track for kind, track in tracks_in(index) if kind == b"soun"), None)

    if track is None:
        raise OtherSound("There's no sound in it")

    table = need(track, b"mdia", b"minf", b"stbl")
    rate, channels = _read_format(need(table, b"stsd"))
    sizes = read_sizes(table)
    frames = list(zip(read_offsets(table, sizes), sizes, strict=True))

    if any(size + HEADER_SIZE > MAX_FRAME_SIZE for size in sizes):
        raise OtherSound("Its frames are too large")

    return frames, rate, channels


def _read_format(descriptions: memoryview) -> tuple[int, int]:
    """Get how many samples there are per second, and how many channels."""
    if read_count(descriptions) != 1:
        raise OtherSound("Its format changes")

    kind, entry = next(boxes_in(descriptions[8:]))

    if kind != b"mp4a":
        raise OtherSound(f"Can't handle {kind.decode('latin-1')} sound")

    details = _find_details(bytes(need(entry[SOUND_ENTRY_SIZE:], b"esds")))
    # a few numbers that aren't aligned to bytes
    bits = int.from_bytes(details[:8].ljust(8, b"\0"), "big")
    position = 64

    def take(count: int) -> int:
        nonlocal position
        position -= count
        return (bits >> position) & ((1 << count) - 1)

    codec = take(5)
    rate = take(4)
    channels = take(4)

    if codec in ADDITIONS:
        # the rate with the addition doesn't matter to who can do without it
        take(4)
        codec = take(5)

    if codec != LOW_COMPLEXITY or rate >= len(RATES) or not 1 <= channels <= 2:
        raise OtherSound(f"Can't handle AAC of kind {codec}, {rate}, {channels}")

    return RATES[rate], channels


def _find_details(description: bytes) -> bytes:
    """Get what's only for the decoder out of an esds box."""
    position = 4

    while True:
        kind = description[position]
        position += 1
        size = 0

        while True:
            byte = description[position]
            position += 1
            size = size << 7 | byte & 0x7F

            if not byte & 0x80:
                break

        if kind == DETAILS:
            return description[position : position + size]

        # inside of these, there are more parts
        if kind == DESCRIPTION:
            position += 3
        elif kind == DECODER:
            if description[position] not in AAC_TYPES:
                raise OtherSound(f"Can't handle sound of type {description[position]}")

            position += 13
        else:
            position += size


def _make_header(rate: int, channels: int) -> bytes:
    """Describe a frame, without its size."""
    return struct.pack(
        ">BBBBBBB",
        0xFF,
        # it's the start of a frame, and there's no checksum
        0xF1,
        LOW_COMPLEXITY - 1 << 6 | RATES.index(rate) << 2 | channels >> 2,
        (channels & 3) << 6,
        0,
        0x1F,
        0xFC,
    )


def _with_size(header: bytes, size: int) -> bytes:
    """Note the size of a frame together with its header."""
    return bytes(
        (
            *header[:3],
            header[3] | size >> 11,
            size >> 3 & 0xFF,
            (size & 7) << 5 | header[5],
            header[6],
        )
    )


def _join(frames: list[tuple[int, int]]) -> list[tuple[int, list[int]]]:
    """Put frames together that directly follow each other in the file."""
    blocks: list[tuple[int, list[int]]] = []
    end = None

    for offset, size in frames:
        if offset == end:
            blocks[-1][1].append(size)
        else:
            blocks.append((offset, [size]))

        end = offset + size

    return blocks
