"""Makes small recordings for tests, without encoding anything."""

import struct
from collections.abc import Sequence


def box(kind: bytes, *contents: bytes) -> bytes:
    data = b"".join(contents)
    return struct.pack(">I4s", len(data) + 8, kind) + data


def table(kind: bytes, entries: Sequence[tuple[int, ...]], layout: str) -> bytes:
    return box(
        kind,
        struct.pack(">II", 0, len(entries)),
        *(struct.pack(f">{layout}", *entry) for entry in entries),
    )


def make_recording(
    path: str,
    pictures: Sequence[bytes],
    keyframes: Sequence[int],
    duration: float = 0.2,
    size: tuple[int, int] = (1920, 1080),
    parameters: bytes = bytes([1, 0x64, 0, 0x28, 0xFF]),
    is_hevc: bool = False,
    per_chunk: int = 4,
    edits: Sequence[tuple[int, int]] = (),
    delays: Sequence[tuple[int, int]] = (),
    has_large_offsets: bool = False,
    has_sound: bool = True,
) -> None:
    """Write an MP4 file with a track for the sound before the one for the video.

    Args:
        path: Where to write it
        pictures: The encoded pictures
        keyframes: Which of them are keyframes, where the first one is number 0
        duration: Seconds from one picture to the next
        size: Width and height
        parameters: What the decoder needs to know
        is_hevc: Whether the video is H.265 instead of H.264
        per_chunk: How many pictures there are before some sound comes
        edits: When what is shown, in milliseconds
        delays: How many pictures are shown how much later than stored, in ticks
        has_large_offsets: Whether positions in the file have 64 bits
        has_sound: Whether there is a track for the sound, although an incomplete one
    """
    scale = 12800
    sound = b"\xaa" * 100
    chunks = [pictures[i : i + per_chunk] for i in range(0, len(pictures), per_chunk)]
    media = b""
    offsets = []
    start = box(b"ftyp", b"isom")

    for chunk in chunks:
        offsets.append(len(start) + 8 + len(media))
        media += b"".join(chunk) + sound

    counts = [(1, per_chunk, 1)]

    if len(chunks) > 1 and len(chunks[-1]) != per_chunk:
        counts.append((len(chunks), len(chunks[-1]), 1))

    codec, configuration = (b"hvc1", b"hvcC") if is_hevc else (b"avc1", b"avcC")
    description = box(
        codec,
        bytes(24),
        struct.pack(">HH", *size),
        bytes(50),
        # comes before the interesting one in some files
        box(b"pasp", bytes(8)),
        box(configuration, parameters),
    )
    video = box(
        b"trak",
        box(b"tkhd", bytes(84)),
        *(
            [box(b"edts", table(b"elst", [(*e, 1) for e in edits], "IiI"))]
            * bool(edits)
        ),
        box(
            b"mdia",
            box(b"mdhd", struct.pack(">IIIIII", 0, 0, 0, scale, 0, 0)),
            box(b"hdlr", bytes(8), b"vide", bytes(13)),
            box(
                b"minf",
                box(
                    b"stbl",
                    box(b"stsd", struct.pack(">II", 0, 1), description),
                    table(b"stts", [(len(pictures), round(duration * scale))], "II"),
                    *([table(b"ctts", delays, "II")] * bool(delays)),
                    table(b"stss", [(number + 1,) for number in keyframes], "I"),
                    table(b"stsc", counts, "III"),
                    box(
                        b"stsz",
                        struct.pack(">III", 0, 0, len(pictures)),
                        *(struct.pack(">I", len(picture)) for picture in pictures),
                    ),
                    table(b"co64", [(offset,) for offset in offsets], "Q")
                    if has_large_offsets
                    else table(b"stco", [(offset,) for offset in offsets], "I"),
                ),
            ),
        ),
    )
    audio = box(b"trak", box(b"mdia", box(b"hdlr", bytes(8), b"soun", bytes(13))))
    movie = box(
        b"moov",
        box(b"mvhd", struct.pack(">IIIIII", 0, 0, 0, 1000, 0, 0), bytes(76)),
        *([audio] * has_sound),
        video,
    )

    with open(path, "wb") as file:
        file.write(start + box(b"mdat", media) + movie)
