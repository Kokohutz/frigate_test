"""Tests for taking the sound out of recordings."""

import io
import os
import struct
import tempfile
import unittest

import numpy as np

from frigate.sounds.rhythm import RATE
from frigate.sounds.track import (
    FRAME_LENGTH,
    OtherSound,
    Sound,
    _read_format,
    read_sound,
)
from frigate.test.recordings import box, make_recording
from frigate.test.sounds import make_tone, write_recording
from frigate.util.mp4 import UnreadableMovie
from frigate.video.stream import can_decode

if can_decode():
    import av

    from frigate.sounds.decode import decode


def describe(details: bytes, kind: bytes = b"mp4a", count: int = 1) -> memoryview:
    """Make the description of a sound track.

    Args:
        details: What's only for the decoder
        kind: The kind of sound
        count: How many kinds there are
    """
    decoder = bytes([4, 0x80, 0x80, 0x80, 15 + len(details), 0x40, *bytes(12)])
    parts = bytes([3, 0x80, 0x80, 0x80, 25 + len(details), 0, 0, 0]) + decoder
    esds = box(b"esds", bytes(4), parts, bytes([5, len(details)]), details)
    entry = box(kind, bytes(28), esds)
    return memoryview(struct.pack(">II", 0, count) + entry)


class SoundTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = os.path.join(directory.name, "recording.mp4")


@unittest.skipUnless(can_decode(), "needs PyAV")
class TestReadSound(SoundTest):
    def compare(self, sound: Sound) -> None:
        """Check that the frames are those of the file, and that they can be played."""
        with av.open(self.path) as file:
            expected = [bytes(packet) for packet in file.demux(audio=0) if packet.size]

        with av.open(io.BytesIO(sound.data), format="aac") as file:
            stream = file.streams.audio[0]
            self.assertEqual(stream.rate, sound.rate)
            self.assertEqual(stream.channels, sound.channels)
            found = [bytes(packet) for packet in file.demux(audio=0) if packet.size]

        # each has its header in front
        self.assertEqual([packet[7:] for packet in found], expected)
        self.assertEqual(sound.duration, len(found) * FRAME_LENGTH / sound.rate)

    def test_same_as_in_the_file(self) -> None:
        for name, rate, layout in (
            ("like a cheap camera", 8000, "mono"),
            ("better sound", 16000, "mono"),
            ("best sound", 48000, "stereo"),
            ("an odd rate", 44100, "mono"),
        ):
            with self.subTest(name):
                write_recording(self.path, make_tone(3, 1000), rate, layout)
                sound = read_sound(self.path)
                self.assertEqual(sound.rate, rate)
                self.assertEqual(sound.channels, 2 if layout == "stereo" else 1)
                self.compare(sound)

    def test_sounds_like_it_was_recorded(self) -> None:
        samples = make_tone(3, 1000, [(1, 2)], level=0.5)

        for rate, layout in ((8000, "mono"), (48000, "stereo")):
            with self.subTest(rate):
                write_recording(self.path, samples, rate=rate, layout=layout)
                sound = read_sound(self.path)
                found = decode(sound.data, RATE)

                self.assertEqual(found.dtype, np.float32)
                self.assertAlmostEqual(len(found) / RATE, 3, delta=0.3)
                spectrum = np.abs(np.fft.rfft(found[12000:16000]))
                self.assertAlmostEqual(np.argmax(spectrum) * RATE / 4000, 1000, delta=5)
                # a sine has this much power for its height
                self.assertAlmostEqual(
                    float(np.sqrt(np.mean(found[12000:16000] ** 2))), 0.354, delta=0.05
                )
                self.assertLess(float(np.abs(found[2000:6000]).max()), 0.05)

    def test_others_cannot_be_handled(self) -> None:
        for name, samples, codec in (
            ("no sound", None, "aac"),
            ("MP3", make_tone(2, 1000), "libmp3lame"),
            ("Opus", make_tone(2, 1000), "libopus"),
        ):
            with self.subTest(name):
                write_recording(self.path, samples, rate=48000, codec=codec)

                with self.assertRaises(OtherSound):
                    read_sound(self.path)

    def test_file_without_a_complete_index_is_refused(self) -> None:
        write_recording(self.path, make_tone(3, 1000), is_fragmented=True)

        with self.assertRaises(UnreadableMovie):
            read_sound(self.path)

    def test_damaged_files_are_refused(self) -> None:
        write_recording(self.path, make_tone(2, 1000))

        with open(self.path, "rb") as file:
            whole = file.read()

        # the index comes last
        for size in (0, 20, len(whole) // 2, len(whole) - 20):
            with self.subTest(size):
                with open(self.path, "wb") as file:
                    file.write(whole[:size])

                with self.assertRaises(UnreadableMovie) as caught:
                    read_sound(self.path)

                self.assertNotIsInstance(caught.exception, OtherSound)

    def test_damaged_sound_is_left_out(self) -> None:
        write_recording(self.path, make_tone(3, 1000, level=0.5))
        sound = read_sound(self.path)
        data = bytearray(sound.data)
        middle = len(data) // 2
        data[middle : middle + 200] = bytes(200)

        found = decode(bytes(data), RATE)

        self.assertGreater(len(found) / RATE, 2)
        self.assertLess(len(found) / RATE, 3.3)

    def test_what_is_no_sound_raises_an_error(self) -> None:
        with self.assertRaises(av.FFmpegError):
            decode(b"no sound" * 100, RATE)


class TestReadFormat(SoundTest):
    def test_understands_kinds_of_aac(self) -> None:
        for name, details, rate, channels in (
            # 5 bits for the kind, 4 for the rate, 4 for the channels
            ("8 kHz", 0b00010_1011_0001_000, 8000, 1),
            ("48 kHz stereo", 0b00010_0011_0010_000, 48000, 2),
        ):
            with self.subTest(name):
                found = _read_format(describe(details.to_bytes(2, "big")))
                self.assertEqual(found, (rate, channels))

    def test_additions_are_ignored(self) -> None:
        # HE-AAC: the kind, the rate without the addition, channels, the rate with it,
        # and then the plain kind
        details = 0b00101_1000_0001_0101_00010_00
        found = _read_format(describe(details.to_bytes(3, "big")))
        self.assertEqual(found, (16000, 1))

    def test_refuses_what_a_header_cannot_say(self) -> None:
        for name, details in (
            ("another kind", 0b00001_1011_0001_000),
            ("its own rate", 0b00010_1111_0001_000),
            ("channels described elsewhere", 0b00010_1011_0000_000),
            ("six channels", 0b00010_1011_0110_000),
        ):
            with self.subTest(name), self.assertRaises(OtherSound):
                _read_format(describe(details.to_bytes(2, "big")))

    def test_refuses_other_codecs_and_changes(self) -> None:
        details = (0b00010_1011_0001_000).to_bytes(2, "big")

        for name, description in (
            ("Opus", describe(details, b"Opus")),
            ("two formats", describe(details, count=2)),
        ):
            with self.subTest(name), self.assertRaises(OtherSound):
                _read_format(description)

    def test_incomplete_index_is_refused(self) -> None:
        make_recording(self.path, [b"picture"] * 5, [0])

        with self.assertRaises(UnreadableMovie):
            read_sound(self.path)

    def test_recording_without_sound(self) -> None:
        make_recording(self.path, [b"picture"] * 5, [0], has_sound=False)

        with self.assertRaises(OtherSound):
            read_sound(self.path)


if __name__ == "__main__":
    unittest.main()
