"""Tests for finding objects in recordings that live detection has missed."""

import json
import os
import struct
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from frigate.config import FrigateConfig
from frigate.review.types import SeverityEnum
from frigate.second_look import package as packages
from frigate.second_look.findings import (
    judge,
    leave_out_filtered,
    lowest_score,
    threshold_for,
)
from frigate.second_look.keyframes import read_keyframes, read_video
from frigate.second_look.looks import GRID, MAX_LOOKS, WHOLE_PICTURE, choose_looks
from frigate.second_look.objects import (
    Detection,
    FoundObject,
    KnownObject,
    Picture,
    Sighting,
    combine_looks,
    compare,
    find_new,
    find_same,
    follow,
    is_convincing,
)
from frigate.second_look.package import PackedPicture, pack_stretch
from frigate.second_look.worklist import Stretch
from frigate.test.recordings import make_recording
from frigate.util.mp4 import UnreadableMovie

ASPECT = 16 / 9
PICTURES = [bytes([i]) * (50 + i) for i in range(50)]


class RecordingTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = os.path.join(directory.name, "00.00.mp4")


class TestKeyframes(RecordingTest):
    def test_finds_the_keyframes(self) -> None:
        make_recording(self.path, PICTURES, [0, 20, 40])

        video = read_video(self.path)

        self.assertEqual(video.codec, "avc1.640028")
        self.assertEqual((video.width, video.height), (1920, 1080))
        self.assertEqual(video.description, bytes([1, 0x64, 0, 0x28, 0xFF]))
        self.assertEqual([k.time for k in video.keyframes], [0, 4, 8])
        self.assertEqual(
            read_keyframes(self.path, video.keyframes),
            [PICTURES[0], PICTURES[20], PICTURES[40]],
        )

    def test_large_files(self) -> None:
        make_recording(self.path, PICTURES, [0, 49], has_large_offsets=True)

        keyframes = read_video(self.path).keyframes

        self.assertEqual(
            read_keyframes(self.path, keyframes), [PICTURES[0], PICTURES[49]]
        )

    def test_pictures_that_are_shown_later(self) -> None:
        # the first one is shown after two others, and nothing for the first half second
        make_recording(
            self.path,
            PICTURES,
            [0, 25],
            delays=[(25, 5120), (25, 2560)],
            edits=[(500, -1), (10000, 5120)],
        )

        keyframes = read_video(self.path).keyframes

        self.assertAlmostEqual(keyframes[0].time, 0.5)
        self.assertAlmostEqual(keyframes[1].time, 0.5 + 5 - 0.2)

    def test_names_variants_of_h265(self) -> None:
        # main profile, compatible with itself and main 10, level 3
        parameters = bytes([1, 1, 0x60, 0, 0, 0, 0x90, 0, 0, 0, 0, 0, 90])
        make_recording(self.path, PICTURES, [0], parameters=parameters, is_hevc=True)

        self.assertEqual(read_video(self.path).codec, "hvc1.1.6.L90.90")

    def test_damaged_recordings(self) -> None:
        make_recording(self.path, PICTURES, [0, 20])

        with open(self.path, "rb") as file:
            data = file.read()

        start = data.index(b"stsz")

        for name, damaged in (
            ("empty", b""),
            ("cut off", data[:4000]),
            ("not a video", b"something else entirely"),
            ("without a list", data.replace(b"stsz", b"free")),
            ("without video", data.replace(b"vide", b"text")),
            ("unknown codec", data.replace(b"avcC", b"vpcC")),
            (
                "too many pictures",
                data[: start + 8]
                + struct.pack(">II", 1, 0xFFFFFFFF)
                + data[start + 16 :],
            ),
        ):
            with self.subTest(name), open(self.path, "wb") as file:
                file.write(damaged)
                file.flush()
                self.assertRaises(UnreadableMovie, read_video, self.path)

    def test_missing_recording(self) -> None:
        self.assertRaises(FileNotFoundError, read_video, self.path)


def motion_at(*cells: tuple[int, int]) -> dict[str, int]:
    """Make a heatmap out of rows and columns."""
    return {str(row * GRID + column): 100 for row, column in cells}


class TestLooks(unittest.TestCase):
    def test_only_the_whole_picture_if_nothing_is_known(self) -> None:
        for motion in (None, {}):
            self.assertEqual(choose_looks(motion, 1920, 1080), [WHOLE_PICTURE])

    def test_small_pictures_have_nothing_more_to_show(self) -> None:
        self.assertEqual(choose_looks(motion_at((8, 8)), 768, 576), [WHOLE_PICTURE])

    def test_looks_closer_at_what_moved(self) -> None:
        looks = choose_looks(motion_at((8, 3), (9, 3)), 1920, 1080)

        self.assertEqual(looks[0], WHOLE_PICTURE)
        self.assertEqual(len(looks), 2)
        left, top, right, bottom = looks[1]
        # it's in the middle, and nothing gets smaller for the model
        self.assertAlmostEqual((left + right) / 2, 3.5 / GRID, delta=0.001)
        self.assertAlmostEqual((top + bottom) / 2, 9 / GRID, delta=0.001)
        self.assertAlmostEqual((right - left) * 1920, 640)
        self.assertAlmostEqual((bottom - top) * 1080, 640)

    def test_covers_everything_that_moved(self) -> None:
        corners = [(0, 0), (0, 15), (15, 0), (15, 15)]
        looks = choose_looks(motion_at(*corners), 3840, 2160)[1:]

        self.assertEqual(len(looks), MAX_LOOKS)

        for row, column in corners:
            x, y = (column + 0.5) / GRID, (row + 0.5) / GRID
            self.assertTrue(
                any(
                    left <= x <= right and top <= y <= bottom
                    for left, top, right, bottom in looks
                )
            )

        for look in looks:
            self.assertGreaterEqual(min(look), 0)
            self.assertLessEqual(max(look), 1)

    def test_larger_parts_if_everything_moves(self) -> None:
        everywhere = motion_at(*((r, c) for r in range(GRID) for c in range(GRID)))

        looks = choose_looks(everywhere, 1920, 1080)[1:]

        self.assertEqual(len(looks), 2)
        self.assertEqual((looks[0][0], looks[1][2]), (0, 1))
        self.assertGreater(looks[0][2], looks[1][0])

        for _, top, _, bottom in looks:
            self.assertEqual((top, bottom), (0, 1))


def person(x: float, y: float, score: float = 0.8, label: str = "person") -> Detection:
    """Somebody whose feet are at a place, as shares of the picture."""
    return Detection(label, score, (x - 0.02, y - 0.12, x + 0.02, y))


def walk(
    start: float, end: float, x: float, speed: float, y: float = 0.5
) -> dict[float, tuple[float, float]]:
    """Where somebody is each second who walks sideways."""
    return {float(t): (x + (t - start) * speed, y) for t in np.arange(start, end + 1)}


def show(*ways: dict[float, tuple[float, float]], seconds: int = 30) -> list[Picture]:
    """Make the detections of several people into pictures."""
    return [
        Picture(float(t), [person(*way[t]) for way in ways if t in way])
        for t in range(seconds)
    ]


def know(
    way: dict[float, tuple[float, float]], delay: float = 0.0, id: str = "a"
) -> KnownObject:
    """Make somebody known to the live detection, whose clock is ahead."""
    path = [(time + delay, x, y) for time, (x, y) in way.items()]
    return KnownObject("person", path[0][0], path[-1][0], path, id)


class TestObjects(unittest.TestCase):
    def test_combines_several_looks(self) -> None:
        closer = (0.3, 0.3, 0.7, 0.7)
        combined = combine_looks(
            [
                (WHOLE_PICTURE, [person(0.5, 0.6, 0.6), person(0.9, 0.6, 0.7)]),
                (
                    closer,
                    [
                        person(0.501, 0.6, 0.9),
                        # its feet are outside of what the look has shown
                        Detection("person", 0.95, (0.4, 0.6, 0.44, 0.7)),
                    ],
                ),
            ]
        )

        self.assertEqual([d.score for d in combined], [0.9, 0.7])

    def test_similar_objects_count_once(self) -> None:
        box = (0.4, 0.4, 0.6, 0.6)
        combined = combine_looks(
            [
                (
                    WHOLE_PICTURE,
                    [
                        Detection("car", 0.7, box),
                        Detection("truck", 0.8, box),
                        Detection("person", 0.6, box),
                    ],
                )
            ]
        )

        self.assertEqual([d.label for d in combined], ["truck", "person"])

    def test_follows_people_who_meet(self) -> None:
        pictures = show(walk(0, 20, 0.2, 0.03), walk(0, 20, 0.8, -0.03, 0.55))

        objects = follow(pictures, ASPECT)

        self.assertEqual([len(obj.sightings) for obj in objects], [21, 21])

    def test_somebody_else_after_a_while(self) -> None:
        pictures = show(walk(0, 5, 0.2, 0.01), walk(15, 20, 0.2, 0.01))

        self.assertEqual(len(follow(pictures, ASPECT)), 2)

    def test_finds_nothing_new_if_all_are_known(self) -> None:
        ways = [walk(0, 20, 0.2, 0.03), walk(5, 25, 0.9, -0.03, 0.7)]

        for delay in (0.0, 0.7, -1.5):
            with self.subTest(delay=delay):
                known = [know(way, delay) for way in ways]
                self.assertEqual(find_new(show(*ways), known, ASPECT), [])

    def test_finds_who_was_missed(self) -> None:
        ways = [walk(0, 20, 0.2, 0.03), walk(5, 25, 0.9, -0.03, 0.7)]

        for delay in (0.0, 0.7, -1.5):
            with self.subTest(delay=delay):
                new = find_new(show(*ways), [know(ways[0], delay)], ASPECT)

                self.assertEqual(len(new), 1)
                self.assertEqual((new[0].start, new[0].end), (5, 25))
                self.assertAlmostEqual(new[0].score, 0.8)

    def test_finds_everybody_if_nobody_is_known(self) -> None:
        self.assertEqual(len(find_new(show(walk(0, 9, 0.2, 0.03)), [], ASPECT)), 1)

    def test_knows_that_somebody_was_there_before(self) -> None:
        way, other = walk(0, 20, 0.2, 0.03), walk(0, 25, 0.9, -0.03, 0.8)
        late = {time: place for time, place in way.items() if time >= 12}
        known = [know(other, id="b"), know(late)]

        new = find_new(show(way, other), known, ASPECT)

        self.assertEqual([(obj.start, obj.end) for obj in new], [(0, 10)])
        same = find_same(new, known, ASPECT)
        self.assertEqual([other and other.id for other in same], ["a"])

    def test_nobody_goes_on_as_two_others(self) -> None:
        first = FoundObject(
            "person", [Sighting(t, 0.8, person(0.3, 0.5).box) for t in (1.0, 2.0)]
        )
        second = FoundObject(
            "person", [Sighting(t, 0.8, person(0.32, 0.5).box) for t in (1.0, 2.0)]
        )
        known = [KnownObject("person", 3.0, 9.0, [(3.0, 0.3, 0.5)], "a")]

        same = find_same([second, first], known, ASPECT)

        self.assertEqual(same, [None, known[0]])

    def test_who_is_far_away_is_somebody_else(self) -> None:
        obj = FoundObject("person", [Sighting(1.0, 0.8, person(0.1, 0.5).box)])

        for name, other in (
            ("elsewhere", KnownObject("person", 2.0, 9.0, [(2.0, 0.9, 0.5)])),
            ("much later", KnownObject("person", 60.0, 90.0, [(60.0, 0.1, 0.5)])),
            ("something else", KnownObject("car", 2.0, 9.0, [(2.0, 0.1, 0.5)])),
            ("without a place", KnownObject("person", 2.0, 9.0, [])),
        ):
            with self.subTest(name):
                self.assertEqual(find_same([obj], [other], ASPECT), [None])

    def test_compares_with_what_is_known(self) -> None:
        ways = [walk(0, 20, 0.2, 0.03), walk(5, 25, 0.9, -0.03, 0.7)]
        known = [know(way) for way in ways]
        # was only there in between two pictures
        known.append(KnownObject("person", 3.1, 3.9, [(3.1, 0.5, 0.5)]))

        self.assertEqual(compare(show(*ways), known), (2, 2))
        self.assertEqual(compare(show(ways[0]), known), (2, 1))
        self.assertEqual(compare(show(), known), (2, 0))
        self.assertEqual(compare(show(*ways), []), (0, 0))

    def test_what_is_convincing(self) -> None:
        def make(*sightings: tuple[float, float]) -> FoundObject:
            return FoundObject(
                "person",
                [
                    Sighting(float(t), score, person(x, 0.5).box)
                    for t, (x, score) in enumerate(sightings)
                ],
            )

        for name, obj, has_others, expected in (
            ("moved", make((0.2, 0.8), (0.3, 0.8)), False, True),
            ("two of several", make((0.2, 0.8), (0.3, 0.8)), True, False),
            ("three", make((0.2, 0.8), (0.3, 0.8), (0.4, 0.8)), True, True),
            ("unsure", make((0.2, 0.6), (0.3, 0.6)), False, False),
            ("never moved", make((0.2, 0.9), (0.2, 0.9), (0.2, 0.9)), False, False),
            ("only once", make((0.2, 0.8)), False, False),
            ("once, but clearly", make((0.2, 0.9)), False, True),
            ("once among others", make((0.2, 0.9)), True, False),
            ("followed", make(*((i / 10, 0.56) for i in range(5))), True, True),
            ("not long enough", make(*((i / 10, 0.56) for i in range(4))), True, False),
            ("not far", make(*((i / 200, 0.56) for i in range(9))), True, False),
            ("too unsure", make(*((i / 10, 0.54) for i in range(9))), True, False),
        ):
            with self.subTest(name):
                self.assertEqual(is_convincing(obj, 0.7, has_others, ASPECT), expected)


class RecordingRow:
    """What the database knows about a recording."""

    def __init__(self, path: str, start: float, motion: dict | None = None) -> None:
        self.id = os.path.basename(path)
        self.path = path
        self.start_time = start
        self.motion_heatmap = motion


class TestPackage(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name

    def record(self, name: str, start: float, **options) -> RecordingRow:
        path = os.path.join(self.directory, name)
        make_recording(path, PICTURES, options.pop("keyframes", [0, 25]), **options)
        return RecordingRow(path, start, motion_at((8, 8)))

    def pack(self, *recordings: RecordingRow):
        return pack_stretch(Stretch("front", list(recordings)))

    def test_packs_all_pictures(self) -> None:
        package, unusable = self.pack(self.record("a", 100), self.record("b", 110))

        self.assertEqual(unusable, ([], []))
        self.assertEqual(package.recordings, ["a", "b"])
        self.assertEqual([p.time for p in package.pictures], [100, 105, 110, 115])

        message = package.pack("xyz", 0.5)
        length = struct.unpack("<I", message[:4])[0]
        header = json.loads(message[4 : 4 + length])

        self.assertEqual(header["id"], "xyz")
        self.assertEqual(header["codec"], "avc1.640028")
        self.assertEqual([p["time"] for p in header["pictures"]], [100, 105, 110, 115])
        self.assertEqual(len(header["pictures"][0]["looks"]), 2)
        self.assertEqual(
            message[4 + length :],
            PICTURES[0] + PICTURES[25] + PICTURES[0] + PICTURES[25],
        )

    def test_does_not_tell_everybody_which_camera_it_was(self) -> None:
        package, _ = self.pack(self.record("a", 100))

        message = package.pack("xyz", 0.5, is_anonymous=True)

        self.assertNotIn(b"front", message)
        self.assertNotIn(b'"time"', message)

    def test_leaves_out_pictures_in_quick_succession(self) -> None:
        package, _ = self.pack(self.record("a", 100, keyframes=range(50)))

        self.assertEqual([p.time - 100 for p in package.pictures], list(range(10)))

    def test_the_latest_ones_come_first_if_there_are_too_many(self) -> None:
        with patch.object(packages, "MAX_BYTES", 300):
            package, _ = self.pack(
                self.record("a", 100), self.record("b", 110), self.record("c", 120)
            )

        self.assertEqual(package.recordings, ["b", "c"])

    def test_starts_anew_for_another_kind_of_video(self) -> None:
        package, _ = self.pack(
            self.record("a", 100, parameters=bytes([1, 0x4D, 0, 0x28])),
            self.record("b", 110),
        )

        self.assertEqual(package.recordings, ["b"])

    def test_notes_what_is_unusable(self) -> None:
        damaged = self.record("c", 120)

        with open(damaged.path, "wb") as file:
            file.write(b"damaged")

        missing = RecordingRow(os.path.join(self.directory, "d"), 130)

        package, unusable = self.pack(self.record("b", 110), damaged, missing)

        self.assertEqual(package.recordings, ["b"])
        self.assertEqual(unusable, (["c"], ["d"]))
        self.assertIsNone(self.pack(missing)[0])

    def test_where_something_moved(self) -> None:
        picture = PackedPicture("a", 0, b"", [], motion_at((8, 8)))

        self.assertTrue(picture.shows_motion_at((0.4, 0.4, 0.64, 0.64)))
        self.assertFalse(picture.shows_motion_at((0.9, 0.9, 1.0, 1.0)))
        # nobody has noted it
        self.assertTrue(
            PackedPicture("a", 0, b"", [], None).shows_motion_at((0.9, 0.9, 1.0, 1.0))
        )


def make_config(**camera: dict) -> FrigateConfig:
    return FrigateConfig(
        **{
            "mqtt": {"enabled": False},
            "cameras": {
                "front": {
                    "ffmpeg": {
                        "inputs": [{"path": "rtsp://10.0.0.1/", "roles": ["detect"]}]
                    },
                    "detect": {"width": 1280, "height": 720, "fps": 5},
                    "record": {"enabled": True},
                    "snapshots": {"enabled": True},
                    **camera,
                }
            },
        }
    )


class TestFindings(unittest.TestCase):
    def setUp(self) -> None:
        # crosses the right half after four seconds
        self.obj = FoundObject(
            "person",
            [Sighting(float(t), 0.8, person(0.1 + t * 0.1, 0.5).box) for t in range(9)],
        )

    def judge(self, **camera: dict):
        return judge(self.obj, make_config(**camera).cameras["front"])

    def test_the_cameras_filters_count(self) -> None:
        camera = make_config(
            objects={
                "track": ["person", "car"],
                "filters": {
                    "person": {"min_area": 5000, "min_score": 0.4},
                    "car": {
                        "mask": {
                            "street": {"coordinates": "0,0,1,0,1,0.3,0,0.3"},
                        }
                    },
                },
            }
        ).cameras["front"]
        # 51 x 108 pixels
        wide = (0.5, 0.35, 0.54, 0.5)

        kept = leave_out_filtered(
            [
                Detection("person", 0.45, wide),
                Detection("person", 0.3, wide),
                Detection("person", 0.9, (0.5, 0.45, 0.52, 0.5)),
                Detection("car", 0.9, (0.5, 0.1, 0.6, 0.2)),
                Detection("car", 0.9, (0.5, 0.5, 0.6, 0.6)),
                Detection("dog", 0.9, wide),
            ],
            camera,
        )

        self.assertEqual(
            kept,
            [
                Detection("person", 0.45, wide),
                Detection("car", 0.9, (0.5, 0.5, 0.6, 0.6)),
            ],
        )
        self.assertEqual(lowest_score(camera), 0.4)
        self.assertEqual(threshold_for(camera, "person"), 0.7)

    def test_saves_like_live_detection(self) -> None:
        finding = self.judge()

        self.assertEqual(finding.severity, SeverityEnum.alert)
        self.assertEqual(finding.zones, [])
        self.assertTrue(finding.has_clip)
        self.assertTrue(finding.has_snapshot)

    def test_what_does_not_matter_is_not_saved(self) -> None:
        self.assertIsNone(
            self.judge(record={"enabled": False}, snapshots={"enabled": False})
        )

    def test_zones(self) -> None:
        zone = {"coordinates": "0.5,0,1,0,1,1,0.5,1"}

        for name, more, expected in (
            ("entered", {}, ["right"]),
            ("long enough", {"loitering_time": 4}, ["right"]),
            ("too short", {"loitering_time": 5}, []),
            ("another kind", {"objects": ["car"]}, []),
            ("too small", {"filters": {"person": {"min_area": 50000}}}, []),
            ("large enough", {"filters": {"person": {"min_area": 4000}}}, ["right"]),
            ("sure enough", {"filters": {"person": {"threshold": 0.9}}}, ["right"]),
            ("too unsure", {"filters": {"person": {"threshold": 0.96}}}, []),
            ("turned off", {"enabled": False}, []),
        ):
            with self.subTest(name):
                finding = self.judge(
                    objects={"track": ["person", "car"]},
                    zones={"right": {**zone, **more}},
                )

                self.assertEqual(finding.zones, expected)

    def test_required_zones(self) -> None:
        camera = {
            "zones": {
                "right": {"coordinates": "0.5,0,1,0,1,1,0.5,1"},
                "top": {"coordinates": "0,0,1,0,1,0.1,0,0.1"},
            },
            "snapshots": {"enabled": True, "required_zones": ["top"]},
        }

        finding = self.judge(**camera, review={"alerts": {"required_zones": ["right"]}})
        self.assertEqual(finding.severity, SeverityEnum.alert)
        self.assertFalse(finding.has_snapshot)

        finding = self.judge(**camera, review={"alerts": {"required_zones": ["top"]}})
        self.assertEqual(finding.severity, SeverityEnum.detection)

        self.assertIsNone(
            self.judge(
                **camera,
                review={
                    "alerts": {"required_zones": ["top"]},
                    "detections": {"required_zones": ["top"]},
                },
            )
        )
