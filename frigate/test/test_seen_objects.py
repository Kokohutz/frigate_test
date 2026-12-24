"""Tests for what cameras make of the objects that devices see in the live view."""

import unittest

from frigate.browser_detection.help import DeviceHelp
from frigate.browser_detection.looks import SeenObject, SeenReport
from frigate.browser_detection.seen import SeenObjects
from frigate.config import FrigateConfig

WIDTH, HEIGHT = 640, 480

# left, top, right and bottom in the frame
PERSON = (320, 240, 384, 384)
ELSEWHERE = (64, 48, 128, 192)


def detection(label, box, score=0.8):
    area = (box[2] - box[0]) * (box[3] - box[1])
    return (label, score, box, area, 0.5, box)


def tracked(label, box):
    return {"label": label, "box": box}


class SeenObjectsTest(unittest.TestCase):
    def setUp(self):
        config = FrigateConfig(
            mqtt={"enabled": False},
            cameras={
                "yard": {
                    "ffmpeg": {
                        "inputs": [{"path": "rtsp://10.0.0.1/", "roles": ["detect"]}]
                    },
                    "detect": {"width": WIDTH, "height": HEIGHT, "fps": 5},
                    "objects": {
                        "track": ["person", "car"],
                        "filters": {"car": {"min_area": 5000}},
                    },
                }
            },
        )
        self.seen = SeenObjects(config.cameras["yard"])
        self.now = 1000.0

    def report(self, *objects, proven=True):
        """Tell what a device sees, each as label, box, and whether it has moved."""
        self.seen.note(
            [
                SeenReport(
                    [
                        SeenObject(
                            label,
                            0.8,
                            (
                                box[0] / WIDTH,
                                box[1] / HEIGHT,
                                box[2] / WIDTH,
                                box[3] / HEIGHT,
                            ),
                            has_moved,
                        )
                        for label, box, has_moved in objects
                    ],
                    proven,
                )
            ],
            self.now,
        )

    def hints(self, *tracked_objects):
        return self.seen.where_to_look(tracked_objects, self.now)

    def agree(self, times=5):
        """Let the device and the server see the same for some frames."""
        for _ in range(times):
            self.report(("person", ELSEWHERE, True))
            self.assertEqual(
                self.seen.missed([detection("person", ELSEWHERE)], self.now), []
            )
            self.now += 0.2


class TestHints(SeenObjectsTest):
    def test_server_looks_where_it_tracks_nothing(self):
        self.report(("person", PERSON, True), ("person", ELSEWHERE, True))

        self.assertEqual(self.hints(tracked("person", ELSEWHERE)), [("person", PERSON)])

    def test_nothing_is_new_about_things_that_never_move(self):
        self.report(("car", PERSON, False))

        self.assertEqual(self.hints(), [])

    def test_the_filters_of_the_camera_count(self):
        self.report(
            ("dog", PERSON, True),
            ("car", (100, 100, 140, 130), True),
            ("person", (100, 100, 100, 130), True),
        )

        self.assertEqual(self.hints(), [])

    def test_tries_less_and_less_often(self):
        tries = []

        for _ in range(200):
            self.report(("person", PERSON, True))

            if self.hints():
                tries.append(self.now - 1000)

            self.now += 0.5

        self.assertEqual(tries, [0, 1, 3, 7, 15, 31, 63])

    def test_remembers_how_often_it_has_tried(self):
        for _ in range(20):
            self.report(("person", PERSON, True))
            self.hints()
            self.now += 0.5

        # someone opens the page again
        self.now += 4
        self.report(("person", PERSON, True))

        self.assertEqual(self.hints(), [])

    def test_only_what_is_there_now(self):
        self.report(("person", PERSON, True))
        self.now += 2

        self.assertEqual(self.hints(), [])


class TestAgreedScores(SeenObjectsTest):
    def score(self, label, box, score=0.5):
        return self.seen.agreed_score(label, score, box, self.now)

    def test_two_are_surer_than_one(self):
        self.report(("person", PERSON, True))

        # the live view is a little behind
        near = (300, 240, 364, 384)
        self.assertEqual(self.score("person", near), 0.8)
        self.assertEqual(self.score("person", near, 0.9), 0.9)

    def test_only_if_both_mean_the_same(self):
        self.report(("person", PERSON, True))

        self.assertEqual(self.score("person", ELSEWHERE), 0.5)
        self.assertEqual(self.score("car", PERSON), 0.5)

        self.now += 2
        self.assertEqual(self.score("person", PERSON), 0.5)


class TestMissed(SeenObjectsTest):
    def watch(self, seconds=3.0, moved=True, proven=True, found=()):
        """Let a device see a person, and return what is saved on its word at last."""
        for _ in range(round(seconds / 0.2)):
            self.report(
                ("person", PERSON, moved), ("person", ELSEWHERE, True), proven=proven
            )
            self.hints(tracked("person", ELSEWHERE))
            missed = self.seen.missed(
                [detection("person", ELSEWHERE), *found], self.now
            )
            self.now += 0.2

        return missed

    def test_is_saved_if_a_device_is_certain(self):
        (missed,) = self.watch()

        label, score, box, area, ratio, region = missed
        self.assertEqual((label, score, box), ("person", 0.8, PERSON))
        self.assertEqual(area, 64 * 144)
        self.assertAlmostEqual(ratio, 64 / 144)
        self.assertTrue(region[0] <= PERSON[0] and region[3] >= PERSON[3])

    def test_takes_a_while_and_some_tries(self):
        self.assertEqual(self.watch(seconds=1.6), [])

    def test_device_has_to_be_proven(self):
        self.assertEqual(self.watch(proven=False), [])

    def test_has_to_have_moved(self):
        self.assertEqual(self.watch(moved=False), [])

    def test_not_if_the_server_finds_it(self):
        self.assertEqual(self.watch(found=[detection("person", PERSON)]), [])

    def test_not_if_the_server_calls_it_something_else(self):
        self.assertEqual(self.watch(found=[detection("car", PERSON)]), [])

    def test_both_have_to_show_the_same_view(self):
        # a stream with other borders, so that everything is somewhere else
        shifted = (140, 48, 204, 192)

        for _ in range(20):
            self.report(("person", PERSON, True), ("person", ELSEWHERE, True))
            self.hints()
            missed = self.seen.missed([detection("person", shifted)], self.now)
            self.now += 0.2

        self.assertEqual(missed, [])

    def test_ends_when_the_device_is_gone(self):
        self.assertEqual(len(self.watch()), 1)
        self.now += 2

        self.assertEqual(self.seen.missed([], self.now), [])


class TestMark(unittest.TestCase):
    """Which events tell that the server had missed something."""

    def setUp(self):
        self.person = tracked("person", PERSON)

    def mark(self, found=(), missed=()):
        DeviceHelp.mark(
            [self.person],
            [detection(*item) for item in found],
            [detection(*item) for item in missed],
        )

    def test_objects_that_only_devices_see(self):
        self.mark(missed=[("person", PERSON)])

        self.assertEqual(self.person["found_by"], "device")

    def test_not_what_the_server_finds_later(self):
        self.mark(missed=[("person", PERSON)])
        self.mark(found=[("person", PERSON)])

        self.assertIsNone(self.person["found_by"])

    def test_not_what_the_server_has_only_lost(self):
        self.mark(found=[("person", PERSON)])
        self.mark(missed=[("person", PERSON)])

        self.assertIsNone(self.person["found_by"])

    def test_not_if_nothing_was_seen(self):
        self.mark(
            found=[("person", ELSEWHERE), ("car", PERSON)],
            missed=[("car", ELSEWHERE)],
        )

        self.assertNotIn("found_by", self.person)


if __name__ == "__main__":
    unittest.main()
