"""Tests for reading and rearranging MP4 files without ffmpeg."""

import os
import struct
import tempfile
import unittest
from datetime import UTC, datetime
from fractions import Fraction
from typing import Any

import numpy as np

from frigate.second_look.keyframes import read_keyframes, read_video
from frigate.test.recordings import box, make_recording
from frigate.util.mp4 import UnreadableMovie, read_movie, save_with_index_first
from frigate.video.stream import can_decode

if can_decode():
    import av

FPS = 15
SOUND_RATE = 16000
CREATED = datetime(2026, 4, 17, 15, 0, 7, 250000, tzinfo=UTC)
PICTURES = [bytes([i]) * (50 + i) for i in range(50)]


def record(
    path: str,
    seconds: float = 4,
    codec: str = "libx264",
    size: tuple[int, int] = (128, 96),
    options: dict[str, str] | None = None,
    sound: tuple[float, float] | None = (0, 4),
    silence: tuple[float, float] = (0, 0),
    is_fragmented: bool = False,
) -> None:
    """Make a file like ffmpeg does for a camera, with a keyframe every second.

    Args:
        path: Where to write it
        seconds: Length of the video
        codec: Kind of the video
        size: Width and height
        options: What the encoder should do in another way
        sound: From when to when there is sound, if there is any
        silence: When there is none in between, because the camera didn't send it
        is_fragmented: Whether the index only tells about the first moments
    """
    flags = {"movflags": "frag_keyframe+empty_moov"} if is_fragmented else {}

    with av.open(path, "w", format="mp4", options=flags) as file:
        video = file.add_stream(codec, rate=FPS, options=options or {})
        video.width, video.height = size
        video.pix_fmt = "yuvj420p" if codec == "mjpeg" else "yuv420p"
        video.gop_size = FPS
        audio = file.add_stream("aac", rate=SOUND_RATE, layout="mono")
        packets = []

        for number in range(round(seconds * FPS)):
            noise = np.random.default_rng(number).integers(
                0, 255, (size[1] * 3 // 2, size[0]), np.uint8
            )
            picture = av.VideoFrame.from_ndarray(noise, format="yuv420p")
            picture.pts = number
            picture.time_base = Fraction(1, FPS)
            packets += video.encode(picture)

        packets += video.encode(None)

        for start in range(0, round(seconds * SOUND_RATE), 1024):
            samples = np.random.default_rng(start).random((1, 1024), np.float32)
            part = av.AudioFrame.from_ndarray(samples, format="fltp", layout="mono")
            part.sample_rate = SOUND_RATE
            part.pts = start
            part.time_base = Fraction(1, SOUND_RATE)
            packets += [
                packet
                for packet in audio.encode(part)
                if sound
                and sound[0] <= packet.pts * packet.time_base < sound[1]
                and not silence[0] <= packet.pts * packet.time_base < silence[1]
            ]

        for packet in sorted(packets, key=lambda p: p.dts * p.time_base):
            file.mux(packet)


def list_packets(path: str) -> dict[str, list[tuple[float, float, bool, bytes]]]:
    """What ffmpeg reads from a file: time, length, whether it's complete, and data."""
    packets: dict[str, list[Any]] = {}

    with av.open(path) as file:
        for packet in file.demux():
            if packet.size:
                packets.setdefault(packet.stream.type, []).append(
                    (
                        float(packet.pts * packet.time_base),
                        float(packet.duration * packet.time_base),
                        packet.is_keyframe,
                        bytes(packet),
                    )
                )

    return packets


def top_boxes(path: str) -> list[bytes]:
    """The kinds of the boxes that a file consists of."""
    kinds = []

    with open(path, "rb") as file:
        while start := file.read(8):
            size, kind = struct.unpack(">I4s", start)
            kinds.append(kind)
            file.seek(size - 8, os.SEEK_CUR)

    return kinds


class MovieTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = os.path.join(directory.name, "segment.mp4")
        self.other_path = os.path.join(directory.name, "other.mp4")


@unittest.skipUnless(can_decode(), "needs PyAV")
class TestReadMovie(MovieTest):
    def test_says_the_same_as_ffmpeg(self) -> None:
        for name, options in (
            ("usual", {}),
            ("without sound", {"sound": None}),
            ("pictures in another order", {"options": {"bf": "3"}}),
            ("H.265", {"codec": "libx265", "options": {"x265-params": "log-level=0"}}),
            ("each picture complete", {"codec": "mjpeg"}),
            ("sound that starts late", {"sound": (1.5, 4)}),
            ("sound that ends early", {"sound": (0, 2)}),
            ("a gap in the sound", {"silence": (1, 3)}),
            ("sound that goes on for longer", {"seconds": 3.2, "sound": (0, 9)}),
        ):
            with self.subTest(name):
                record(self.path, **options)
                packets = list_packets(self.path)

                movie = read_movie(self.path)

                with av.open(self.path) as file:
                    self.assertAlmostEqual(
                        movie.duration, file.duration / av.time_base, delta=0.002
                    )

                times = [time for time, _, is_key, _ in packets["video"] if is_key]
                np.testing.assert_allclose(movie.keyframes, times, atol=1e-6)

                if "audio" in packets:
                    self.assertAlmostEqual(
                        movie.sound or 0,
                        sum(length for _, length, _, _ in packets["audio"]),
                        delta=0.002,
                    )
                else:
                    self.assertIsNone(movie.sound)

    def test_files_of_a_stream_have_the_same_format(self) -> None:
        record(self.path)
        expected = read_movie(self.path).format

        for name, is_same, options in (
            ("other pictures", True, {"seconds": 2, "silence": (1, 1.5)}),
            ("without sound", False, {"sound": None}),
            ("another size", False, {"size": (160, 96)}),
            ("another kind of video", False, {"options": {"profile": "baseline"}}),
        ):
            with self.subTest(name):
                record(self.path, **options)
                self.assertIs(read_movie(self.path).format == expected, is_same)

    def test_unusual_and_damaged_files(self) -> None:
        record(self.path)

        with open(self.path, "rb") as file:
            data = file.read()

        record(self.path, is_fragmented=True)

        with open(self.path, "rb") as file:
            fragmented = file.read()

        descriptions = data.index(b"stsd")

        for name, damaged in (
            ("empty", b""),
            ("still being written", data[: data.index(b"moov") - 4]),
            ("cut off", data[:-100]),
            ("something else", b"\x89PNG\r\n\x1a\n" + bytes(100)),
            ("fragmented", fragmented),
            ("without video", data.replace(b"vide", b"text")),
            (
                "without a description",
                data[: descriptions + 12] + bytes(8) + data[descriptions + 20 :],
            ),
            ("without times", data.replace(b"stts", b"free")),
        ):
            with self.subTest(name):
                with open(self.path, "wb") as file:
                    file.write(damaged)

                self.assertRaises(UnreadableMovie, read_movie, self.path)

        self.assertRaises(FileNotFoundError, read_movie, self.other_path)


@unittest.skipUnless(can_decode(), "needs PyAV")
class TestSaveWithIndexFirst(MovieTest):
    def test_only_moves_the_index(self) -> None:
        for name, options in (
            ("usual", {}),
            ("without sound", {"sound": None}),
            ("pictures in another order", {"options": {"bf": "3"}}),
            ("a gap in the sound", {"silence": (1, 3)}),
        ):
            with self.subTest(name):
                record(self.path, **options)
                self.assertEqual(top_boxes(self.path)[-1], b"moov")

                save_with_index_first(self.path, self.other_path, CREATED)

                self.assertEqual(top_boxes(self.other_path)[:2], [b"ftyp", b"moov"])
                self.assertEqual(list_packets(self.other_path), list_packets(self.path))
                self.assertEqual(
                    os.path.getsize(self.other_path), os.path.getsize(self.path)
                )
                self.assertEqual(read_movie(self.other_path), read_movie(self.path))

    def test_notes_when_it_was_recorded(self) -> None:
        record(self.path)

        save_with_index_first(self.path, self.other_path, CREATED)

        with av.open(self.other_path) as file:
            for metadata in (file.metadata, *(s.metadata for s in file.streams)):
                self.assertEqual(
                    metadata["creation_time"], "2026-04-17T15:00:07.000000Z"
                )

    def test_file_with_the_index_at_the_start(self) -> None:
        record(self.path)
        save_with_index_first(self.path, self.other_path, CREATED)

        save_with_index_first(self.other_path, self.path, CREATED)

        with open(self.path, "rb") as file, open(self.other_path, "rb") as other:
            self.assertEqual(file.read(), other.read())


class TestSaveUnusualFiles(MovieTest):
    def test_large_positions(self) -> None:
        make_recording(
            self.path, PICTURES, [0, 49], has_large_offsets=True, has_sound=False
        )

        save_with_index_first(self.path, self.other_path, CREATED)

        self.assertEqual(top_boxes(self.other_path), [b"ftyp", b"moov", b"mdat"])
        self.assertEqual(
            read_keyframes(self.other_path, read_video(self.other_path).keyframes),
            [PICTURES[0], PICTURES[49]],
        )

    def test_leaves_what_it_does_not_know_to_ffmpeg(self) -> None:
        make_recording(self.path, PICTURES, [0], has_sound=False)

        with open(self.path, "rb") as file:
            data = file.read()

        for name, unusual in (
            ("unknown part", data + box(b"moof", bytes(8))),
            ("two indexes", data + data[data.index(b"moov") - 4 :]),
            ("no start", data[data.index(b"mdat") - 4 :]),
            ("cut off", data[:-1]),
            ("without positions", data.replace(b"stco", b"free")),
        ):
            with self.subTest(name):
                with open(self.path, "wb") as file:
                    file.write(unusual)

                with self.assertRaises(UnreadableMovie):
                    save_with_index_first(self.path, self.other_path, CREATED)

                self.assertFalse(os.path.exists(self.other_path))
