"""Reads the index of MP4 files, and moves it to where players look for it first.

The index, in a box called moov, tells everything about a file: what the video and
the sound in it are, and when and where each part of them comes. It takes less than a
millisecond to read, while a program such as ffprobe takes a hundred times as long
just to start. That adds up when every camera makes a new file every ten seconds.
"""

import os
import struct
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import BinaryIO, NamedTuple

# a file of some seconds has neither a larger index nor more parts than that
MAX_INDEX_SIZE = 16 * 1024 * 1024
MAX_PARTS = 1_000_000

# where the boxes for the decoder start in the description of a track
VISUAL_ENTRY_SIZE = 78
SOUND_ENTRY_SIZE = 28

# what may be next to the index in a file that is to be rearranged
KNOWN_BOXES = {b"ftyp", b"moov", b"mdat", b"free", b"skip", b"wide"}
# times in the index count from here on
EPOCH = datetime(1904, 1, 1, tzinfo=UTC)
# how much to copy at once
COPY_SIZE = 256 * 1024
# what goes wrong when a box isn't like it should be
DAMAGE = (struct.error, IndexError, KeyError, StopIteration)


class UnreadableMovie(Exception):
    """A file that isn't complete, isn't an MP4 file, or is an unusual one."""


class Movie(NamedTuple):
    """What the index of a file tells about it."""

    # seconds
    duration: float
    # describes the video and the sound, the same in each file of a stream
    format: bytes
    # when the keyframes of the video are shown, in seconds from the start
    keyframes: list[float]
    # how many seconds of sound there are, None without a track for it
    sound: float | None


class _TopBox(NamedTuple):
    """A box that isn't inside of another one."""

    kind: bytes
    position: int
    size: int
    # size of what comes before the content
    header: int


def read_movie(path: str) -> Movie:
    """Find out what's in a file.

    Args:
        path: An MP4 file with one video track, and one or none for sound

    Returns:
        What its index says

    Raises:
        UnreadableMovie: The file is damaged or unusual
        OSError: The file can't be read
    """
    with open(path, "rb") as file:
        index = read_index(file)

    try:
        return _read_movie(index)
    except DAMAGE as e:
        raise UnreadableMovie(f"{path} is damaged: {e!r}") from e


def save_with_index_first(source: str, target: str, created: datetime) -> None:
    """Copy a file with its index at the start, so that players find it right away.

    Args:
        source: The file to copy
        target: Where to put the copy
        created: When the video starts, which is noted in the index

    Raises:
        UnreadableMovie: The file is damaged or unusual
        OSError: The file can't be read, or the copy can't be written
    """
    with open(source, "rb") as file:
        boxes = list(_top_boxes(file))
        kinds = [box.kind for box in boxes]

        if (
            kinds[:1] != [b"ftyp"]
            or kinds.count(b"moov") != 1
            or not KNOWN_BOXES.issuperset(kinds)
        ):
            raise UnreadableMovie(f"{source} has unusual parts: {kinds}")

        index = boxes.pop(kinds.index(b"moov"))
        data = _read(file, index)

        try:
            _note_time(data[index.header :], created)
            # everything between the start and the old place of the index moves back
            _move_parts(data[index.header :], index.position, index.size)
        except DAMAGE as e:
            raise UnreadableMovie(f"{source} is damaged: {e!r}") from e

        with open(target, "wb") as copy:
            _copy_range(file, copy, boxes[0].position, boxes[0].size)
            copy.write(data)

            for box in boxes[1:]:
                _copy_range(file, copy, box.position, box.size)


def read_index(file: BinaryIO) -> memoryview:
    """Read the content of the index of a file.

    Raises:
        UnreadableMovie: It has none, most likely because it isn't complete
    """
    for box in _top_boxes(file):
        if box.kind == b"moov":
            return _read(file, box)[box.header :]

    raise UnreadableMovie(f"{file.name} has no index")


def boxes_in(data: memoryview) -> Iterator[tuple[bytes, memoryview]]:
    """Go through the boxes in the content of another one."""
    position = 0

    while position + 8 <= len(data):
        size, kind = struct.unpack_from(">I4s", data, position)

        # sizes of 64 bits only occur at the top
        if size < 8:
            return

        yield kind, data[position + 8 : position + size]
        position += size


def find(data: memoryview, *path: bytes) -> memoryview | None:
    """Get the content of the first box at a path."""
    found: memoryview | None = data

    for kind in path:
        if found is None:
            return None

        found = next((box for name, box in boxes_in(found) if name == kind), None)

    return found


def need(data: memoryview, *path: bytes) -> memoryview:
    """Get the content of the first box at a path, or raise a KeyError."""
    found = find(data, *path)

    if found is None:
        raise KeyError(b"/".join(path).decode())

    return found


def tracks_in(index: memoryview) -> Iterator[tuple[bytes, memoryview]]:
    """Go through the tracks of a file, each with its kind such as vide or soun."""
    for kind, track in boxes_in(index):
        if kind == b"trak":
            yield bytes(need(track, b"mdia", b"hdlr")[8:12]), track


def read_scale(clock: memoryview) -> int:
    """Units per second of the times that a mvhd or mdhd box is about."""
    scale: int = struct.unpack_from(">I", clock, 20 if clock[0] == 1 else 12)[0]

    if not scale:
        raise KeyError("scale")

    return scale


def read_count(table: memoryview, position: int = 4) -> int:
    """How many entries a table has."""
    count: int = struct.unpack_from(">I", table, position)[0]

    if count > MAX_PARTS:
        raise UnreadableMovie(f"It can't have {count} parts")

    return count


def read_durations(table: memoryview) -> list[tuple[int, int]]:
    """How many parts of a track in a row last how long, in units of the track."""
    durations = need(table, b"stts")
    return [
        struct.unpack_from(">II", durations, 8 + i * 8)
        for i in range(read_count(durations))
    ]


def read_times(table: memoryview, count: int) -> list[int]:
    """Find out when each picture is shown, in units of the track."""
    times: list[int] = []
    time = 0

    for repeated, duration in read_durations(table):
        for _ in range(min(repeated, count - len(times))):
            times.append(time)
            time += duration

    # pictures may be shown in another order than they are stored
    delays = find(table, b"ctts")

    if delays is not None:
        layout = ">Ii" if delays[0] == 1 else ">II"
        number = 0

        for i in range(read_count(delays)):
            repeated, delay = struct.unpack_from(layout, delays, 8 + i * 8)

            for _ in range(min(repeated, count - number)):
                times[number] += delay
                number += 1

    return times


def read_edits(
    track: memoryview, scale: int, movie_scale: int
) -> tuple[int, int, int | None]:
    """Find out what part of a track is shown, in units of the track.

    Returns:
        How long nothing is shown at first, which time in the track comes then, and
        how long it's shown from there on, None for all of it
    """
    edits = find(track, b"edts", b"elst")
    wait = 0

    if edits is None:
        return 0, 0, None

    is_long = edits[0] == 1

    for i in range(read_count(edits)):
        length: int
        media_time: int
        length, media_time = struct.unpack_from(
            ">Qq" if is_long else ">Ii", edits, 8 + i * (20 if is_long else 12)
        )
        length = (length * scale + movie_scale // 2) // movie_scale

        if media_time >= 0:
            return wait, media_time, length

        wait += length

    return wait, 0, None


def read_sync(table: memoryview, count: int) -> list[int]:
    """Get the numbers of a video's keyframes, counting from 0."""
    sync = find(table, b"stss")

    # without that list, each picture is one
    if sync is None:
        return list(range(count))

    return [i - 1 for i in struct.unpack_from(f">{read_count(sync)}I", sync, 8)]


def read_chunks(table: memoryview) -> tuple[int, ...]:
    """Find out where in the file the runs of a track's parts start."""
    chunks, layout = _chunks_in(table)
    return struct.unpack_from(layout, chunks, 8)


def read_sizes(table: memoryview) -> list[int]:
    """Find out how many bytes each part of a track has."""
    sizes = need(table, b"stsz")
    size: int = struct.unpack_from(">I", sizes, 4)[0]
    count = read_count(sizes, 8)

    return [size] * count if size else list(struct.unpack_from(f">{count}I", sizes, 12))


def read_offsets(table: memoryview, sizes: list[int]) -> list[int]:
    """Find out where in the file each part of a track is.

    Args:
        table: What the index says about the parts
        sizes: How many bytes each of them has
    """
    starts = read_chunks(table)
    runs = need(table, b"stsc")
    # from which run on there are how many parts in each
    counts = [
        struct.unpack_from(">II", runs, 8 + i * 12) for i in range(read_count(runs))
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


def _top_boxes(file: BinaryIO) -> Iterator[_TopBox]:
    end = os.fstat(file.fileno()).st_size
    position = 0

    while position < end:
        file.seek(position)
        start = file.read(16)

        if len(start) < 8:
            raise UnreadableMovie(f"{file.name} is cut off")

        size, kind = struct.unpack_from(">I4s", start)
        header = 8

        if size == 1 and len(start) == 16:
            size = struct.unpack_from(">Q", start, 8)[0]
            header = 16
        elif size == 0:
            size = end - position

        if size < header or position + size > end:
            raise UnreadableMovie(f"{file.name} is cut off or damaged")

        yield _TopBox(kind, position, size, header)
        position += size


def _read(file: BinaryIO, box: _TopBox) -> memoryview:
    """Read a whole box into memory, where it can be changed."""
    if box.size > MAX_INDEX_SIZE:
        raise UnreadableMovie(f"{file.name} has an index of {box.size} bytes")

    file.seek(box.position)
    data = bytearray(file.read(box.size))

    if len(data) != box.size:
        raise UnreadableMovie(f"{file.name} is cut off")

    return memoryview(data)


def _read_movie(index: memoryview) -> Movie:
    if find(index, b"mvex") is not None:
        raise UnreadableMovie("It is fragmented, so the index isn't complete")

    movie_scale = read_scale(need(index, b"mvhd"))
    tracks = list(tracks_in(index))
    kinds = sorted(kind for kind, _ in tracks)

    if kinds not in ([b"vide"], [b"soun", b"vide"]):
        raise UnreadableMovie(f"It has unusual tracks: {kinds}")

    formats = []
    starts: list[float] = []
    ends: list[float] = []
    keyframes: list[float] = []
    sound: float | None = None

    for kind, track in tracks:
        is_video = kind == b"vide"
        media = need(track, b"mdia")
        table = need(media, b"minf", b"stbl")
        clock = need(media, b"mdhd")
        scale = read_scale(clock)
        formats.append(_describe(need(table, b"stsd"), is_video))

        count = read_count(need(table, b"stsz"), 8)
        length = sum(n * duration for n, duration in read_durations(table))
        wait, first, shown = read_edits(track, scale, movie_scale)

        if is_video:
            times = read_times(table, count)
            keyframes = [
                (times[i] - first + wait) / scale for i in read_sync(table, count)
            ]
        else:
            sound = length / scale
            # what comes before isn't heard
            length -= first

        if count:
            starts.append(wait / scale)
            ends.append((wait + min(length, *_lengths(clock, shown))) / scale)

    duration = max(ends) - min(starts) if ends else 0.0
    return Movie(duration, b"".join(formats), keyframes, sound)


def _lengths(clock: memoryview, shown: int | None) -> list[int]:
    """What a track says about its length, in addition to that of its parts."""
    length: int = struct.unpack_from(
        ">Q" if clock[0] == 1 else ">I", clock, 24 if clock[0] == 1 else 16
    )[0]
    return [length] if shown is None else [length, shown]


def _describe(descriptions: memoryview, is_video: bool) -> bytes:
    """Get what a decoder has to know about a track, without what changes all the time."""
    if read_count(descriptions) != 1:
        raise UnreadableMovie("Its format changes")

    kind, entry = next(boxes_in(descriptions[8:]))
    start = VISUAL_ENTRY_SIZE if is_video else SOUND_ENTRY_SIZE
    parts = [kind, bytes(entry[:start])]

    for name, content in boxes_in(entry[start:]):
        if name == b"esds":
            parts += [name, _without_rates(bytes(content))]
        elif name != b"btrt":
            parts += [name, bytes(content)]

    return b"".join(parts)


def _without_rates(description: bytes) -> bytes:
    """Take the bit rates out of an esds box, which are other ones in each file."""
    position = 4

    # each part starts with its type and size, and then come its id and flags, or
    # the kind of codec
    for part in (3, 4):
        if description[position] != part:
            raise UnreadableMovie("It has an unusual description of its sound")

        position += 1

        while description[position] & 0x80:
            position += 1

        position += 4 if part == 3 else 3

    return description[:position] + description[position + 11 :]


def _note_time(index: memoryview, created: datetime) -> None:
    """Set when a file and its tracks were created and changed."""
    seconds = int((created - EPOCH).total_seconds())
    clocks = [need(index, b"mvhd")]

    for _, track in tracks_in(index):
        clocks += [need(track, b"tkhd"), need(track, b"mdia", b"mdhd")]

    for clock in clocks:
        struct.pack_into(">QQ" if clock[0] == 1 else ">II", clock, 4, seconds, seconds)


def _move_parts(index: memoryview, end: int, distance: int) -> None:
    """Correct where everything is, after what comes before the end moved back."""
    for _, track in tracks_in(index):
        table = need(track, b"mdia", b"minf", b"stbl")
        chunks, layout = _chunks_in(table)
        moved = [p + distance if p < end else p for p in read_chunks(table)]
        # this raises an error for a file that gets too large for its index
        struct.pack_into(layout, chunks, 8, *moved)


def _chunks_in(table: memoryview) -> tuple[memoryview, str]:
    """Get the list of where the runs of a track's parts start, and its layout."""
    chunks = find(table, b"stco")

    if chunks is not None:
        return chunks, f">{read_count(chunks)}I"

    chunks = need(table, b"co64")
    return chunks, f">{read_count(chunks)}Q"


def _copy_range(file: BinaryIO, copy: BinaryIO, position: int, size: int) -> None:
    file.seek(position)

    while size > 0:
        data = file.read(min(size, COPY_SIZE))

        if not data:
            raise UnreadableMovie(f"{file.name} is cut off")

        copy.write(data)
        size -= len(data)
