"""Reads single pictures out of recordings, without decoding anything.

A keyframe is a whole picture, while all others only hold what has changed since. So
these can be handed out as they are, to be decoded where the time is.
"""

import os
import struct
from collections.abc import Iterator
from typing import BinaryIO, NamedTuple

# a recording of some seconds doesn't have more than that
MAX_HEADER_SIZE = 16 * 1024 * 1024
MAX_PICTURES = 1_000_000

# where the boxes for the decoder start in the description of a video track
VISUAL_ENTRY_SIZE = 78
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


class UnreadableRecording(Exception):
    """A file that isn't a recording, or one with an unknown kind of video."""


def read_video(path: str) -> Video:
    """Find the keyframes of a recording.

    Args:
        path: An MP4 file with H.264 or H.265

    Returns:
        The keyframes, and what's needed to decode them

    Raises:
        UnreadableRecording: The file is incomplete or something else
        OSError: The file can't be read
    """
    with open(path, "rb") as file:
        try:
            movie = _read_top_box(file, b"moov")
            return _read_video_track(movie)
        except (struct.error, IndexError, KeyError) as e:
            raise UnreadableRecording(f"{path} is damaged: {e!r}") from e


def read_keyframes(path: str, keyframes: list[Keyframe]) -> list[bytes]:
    """Read the encoded pictures.

    Args:
        path: The recording
        keyframes: Which pictures to read

    Returns:
        Each picture, with the length of every part in front of it like in the file

    Raises:
        UnreadableRecording: The file is shorter than it should be
        OSError: The file can't be read
    """
    pictures = []

    with open(path, "rb") as file:
        for keyframe in keyframes:
            picture = os.pread(file.fileno(), keyframe.size, keyframe.offset)

            if len(picture) != keyframe.size:
                raise UnreadableRecording(f"{path} is cut off")

            pictures.append(picture)

    return pictures


def _read_top_box(file: BinaryIO, wanted: bytes) -> bytes:
    """Read the content of a box that isn't inside of another one."""
    end = os.fstat(file.fileno()).st_size
    position = 0

    while position + 8 <= end:
        file.seek(position)
        size, kind = struct.unpack(">I4s", file.read(8))
        header = 8

        if size == 1:
            size = struct.unpack(">Q", file.read(8))[0]
            header = 16
        elif size == 0:
            size = end - position

        if size < header:
            break

        if kind == wanted:
            if size > MAX_HEADER_SIZE:
                break

            return file.read(size - header)

        position += size

    raise UnreadableRecording(f"{file.name} has no {wanted.decode()} box")


def _boxes(data: bytes) -> Iterator[tuple[bytes, bytes]]:
    """Go through the boxes in the content of another one."""
    position = 0

    while position + 8 <= len(data):
        size, kind = struct.unpack_from(">I4s", data, position)

        # sizes of 64 bits only occur at the top
        if size < 8:
            return

        yield kind, data[position + 8 : position + size]
        position += size


def _find(data: bytes, *path: bytes) -> bytes | None:
    """Get the content of the first box at a path."""
    found: bytes | None = data

    for kind in path:
        if found is None:
            return None

        found = next((content for name, content in _boxes(found) if name == kind), None)

    return found


def _need(data: bytes, *path: bytes) -> bytes:
    found = _find(data, *path)

    if found is None:
        raise KeyError(b"/".join(path).decode())

    return found


def _read_video_track(movie: bytes) -> Video:
    for kind, track in _boxes(movie):
        if kind == b"trak" and _need(track, b"mdia", b"hdlr")[8:12] == b"vide":
            break
    else:
        raise UnreadableRecording("There's no video in it")

    media = _need(track, b"mdia")
    table = _need(media, b"minf", b"stbl")
    codec, description, width, height = _read_format(_need(table, b"stsd"))

    clock = _need(media, b"mdhd")
    scale = struct.unpack_from(">I", clock, 20 if clock[0] == 1 else 12)[0]
    movie_clock = _need(movie, b"mvhd")
    movie_scale = struct.unpack_from(
        ">I", movie_clock, 20 if movie_clock[0] == 1 else 12
    )[0]

    sizes = _read_sizes(_need(table, b"stsz"))
    offsets = _read_offsets(table, sizes)
    times = _read_times(table, len(sizes))
    start = _read_start(track, scale, movie_scale)
    sync = _find(table, b"stss")

    # without that list, each picture is a keyframe
    numbers: tuple[int, ...] = (
        tuple(range(1, len(sizes) + 1))
        if sync is None
        else struct.unpack_from(f">{struct.unpack_from('>I', sync, 4)[0]}I", sync, 8)
    )

    return Video(
        codec,
        description,
        width,
        height,
        [
            Keyframe(times[i - 1] / scale + start, offsets[i - 1], sizes[i - 1])
            for i in numbers
        ],
    )


def _read_format(descriptions: bytes) -> tuple[str, bytes, int, int]:
    """Get the codec, its parameter sets, and the size of the pictures."""
    kind, entry = next(_boxes(descriptions[8:]))

    for name, parameters in _boxes(entry[VISUAL_ENTRY_SIZE:]):
        if name in PARAMETER_BOXES:
            width, height = struct.unpack_from(">HH", entry, 24)
            suffix = (
                parameters[1:4].hex() if name == b"avcC" else _describe_hevc(parameters)
            )
            return f"{PARAMETER_BOXES[name]}.{suffix}", parameters, width, height

    raise UnreadableRecording(f"Can't handle {kind.decode('latin-1')} video")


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


def _read_sizes(box: bytes) -> list[int]:
    size, count = struct.unpack_from(">II", box, 4)

    if count > MAX_PICTURES:
        raise UnreadableRecording(f"It can't have {count} pictures")

    return [size] * count if size else list(struct.unpack_from(f">{count}I", box, 12))


def _read_offsets(table: bytes, sizes: list[int]) -> list[int]:
    """Find out where each picture is in the file."""
    chunks = _find(table, b"stco")

    if chunks is None:
        chunks = _need(table, b"co64")
        layout = "Q"
    else:
        layout = "I"

    starts = struct.unpack_from(
        f">{struct.unpack_from('>I', chunks, 4)[0]}{layout}", chunks, 8
    )
    runs = _need(table, b"stsc")
    # from which chunk on there are how many pictures in each
    counts = [
        struct.unpack_from(">II", runs, 8 + i * 12)
        for i in range(struct.unpack_from(">I", runs, 4)[0])
    ]
    offsets: list[int] = []
    run = 0

    for number, position in enumerate(starts, 1):
        while run + 1 < len(counts) and counts[run + 1][0] <= number:
            run += 1

        for _ in range(counts[run][1]):
            if len(offsets) == len(sizes):
                return offsets

            offsets.append(position)
            position += sizes[len(offsets) - 1]

    return offsets


def _read_times(table: bytes, count: int) -> list[int]:
    """Find out when each picture is shown, in units of the track."""
    durations = _need(table, b"stts")
    times: list[int] = []
    time = 0

    for i in range(struct.unpack_from(">I", durations, 4)[0]):
        repeated, duration = struct.unpack_from(">II", durations, 8 + i * 8)

        for _ in range(min(repeated, count - len(times))):
            times.append(time)
            time += duration

    # pictures may be shown in another order than they are stored
    delays = _find(table, b"ctts")

    if delays is not None:
        layout = ">Ii" if delays[0] == 1 else ">II"
        number = 0

        for i in range(struct.unpack_from(">I", delays, 4)[0]):
            repeated, delay = struct.unpack_from(layout, delays, 8 + i * 8)

            for _ in range(min(repeated, count - number)):
                times[number] += delay
                number += 1

    return times


def _read_start(track: bytes, scale: int, movie_scale: int) -> float:
    """Find out at how many seconds a picture with the time 0 is shown."""
    edits = _find(track, b"edts", b"elst")
    start = 0.0

    if edits is None:
        return start

    is_long = edits[0] == 1

    for i in range(struct.unpack_from(">I", edits, 4)[0]):
        duration: int
        media_time: int
        duration, media_time = struct.unpack_from(
            ">Qq" if is_long else ">Ii", edits, 8 + i * (20 if is_long else 12)
        )

        if media_time >= 0:
            return start - media_time / scale

        # nothing is shown for a while
        start += duration / movie_scale

    return start
