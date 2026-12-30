"""Tests for what cameras make of the objects that devices see in the live view."""

import unittest
from functools import lru_cache
from unittest.mock import patch

from frigate.browser_detection.delay import KnownObjects, LiveDelay
from frigate.browser_detection.help import DeviceHelp
from frigate.browser_detection.looks import SeenObject, SeenReport
from frigate.browser_detection.seen import SeenObjects
from frigate.config import FrigateConfig
from frigate.detectors.detector_config import ModelConfig

WIDTH, HEIGHT = 640, 480

# left, top, right and bottom in the frame
PERSON = (320, 240, 384, 384)
ELSEWHERE = (64, 48, 128, 192)


def detection(label, box, score=0.8):
    area = (box[2] - box[0]) * (box[3] - box[1])
    return (label, score, box, area, 0.5, box)


def tracked(label, box):
    return {"label": label, "box": box}


@lru_cache
def camera_config():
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
    return config.cameras["yard"]


class SeenObjectsTest(unittest.TestCase):
    def setUp(self):
        self.seen = SeenObjects(camera_config())
        self.now = 1000.0

    def report(self, *objects, proven=True, device=1):
        """Tell what a device sees, each as label, box, and whether it has moved."""
        self.seen.note(
            [
                SeenReport(
                    device,
                    [
                        SeenObject(
                            number,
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
                        for number, (label, box, has_moved) in enumerate(objects)
                    ],
                    proven,
                )
            ],
            self.now,
        )

    def hints(self, *tracked_objects):
        return self.seen.where_to_look(tracked_objects, self.now)


class TestHints(SeenObjectsTest):
    def watch(self, *objects, tracks=(), seconds=1.2):
        """Let a device see something for a while, and return the last hints."""
        for _ in range(round(seconds / 0.4)):
            self.report(*objects)
            self.now += 0.4

        return self.hints(*tracks)

    def test_server_looks_where_it_tracks_nothing(self):
        self.assertEqual(
            self.watch(
                ("person", PERSON, True),
                ("person", ELSEWHERE, True),
                tracks=[tracked("person", ELSEWHERE)],
            ),
            [("person", PERSON)],
        )

    def test_waits_until_it_is_no_flicker(self):
        self.assertEqual(self.watch(("person", PERSON, True), seconds=0.8), [])

    def test_nothing_is_new_about_things_that_never_move(self):
        self.assertEqual(self.watch(("car", PERSON, False)), [])

    def test_the_filters_of_the_camera_count(self):
        self.assertEqual(
            self.watch(
                ("dog", PERSON, True),
                ("car", (100, 100, 140, 130), True),
                ("person", (100, 100, 100, 130), True),
            ),
            [],
        )

    def test_tries_less_and_less_often(self):
        tries = []

        for _ in range(200):
            self.report(("person", PERSON, True))

            if self.hints():
                tries.append(self.now - 1000)

            self.now += 0.5

        self.assertEqual(tries, [1, 2, 4, 8, 16, 32, 64])

    def test_remembers_how_often_it_has_tried(self):
        for _ in range(20):
            self.report(("person", PERSON, True))
            self.hints()
            self.now += 0.5

        # someone opens the page again
        self.now += 4

        for _ in range(3):
            self.report(("person", PERSON, True), device=2)
            self.assertEqual(self.hints(), [])
            self.now += 0.5

    def test_only_what_is_there_now(self):
        self.watch(("person", PERSON, True), seconds=0.8)
        self.now += 2

        self.assertEqual(self.hints(), [])

    def test_two_devices_see_one_person(self):
        for _ in range(3):
            self.report(("person", PERSON, True))
            self.report(("person", PERSON, True), device=2)
            self.now += 0.4

        self.assertEqual(self.hints(), [("person", PERSON)])


class TestAgreedScores(SeenObjectsTest):
    def scores(self, *found):
        """What becomes of the scores of what the server has found."""
        return self.seen.agreed_scores(
            [(label, score, box) for label, box, score in found], self.now
        )

    def test_two_are_surer_than_one(self):
        self.report(("person", PERSON, True))

        near = (300, 240, 364, 384)
        self.assertEqual(self.scores(("person", near, 0.5)), [0.8])
        self.assertEqual(self.scores(("person", near, 0.9)), [0.9])

    def test_only_if_both_mean_the_same(self):
        self.report(("person", PERSON, True))

        self.assertEqual(
            self.scores(("person", ELSEWHERE, 0.5), ("car", PERSON, 0.6)), [0.5, 0.6]
        )

        self.now += 2
        self.assertEqual(self.scores(("person", PERSON, 0.5)), [0.5])

    def test_who_walks_past_a_coat_makes_no_person_of_it(self):
        """A device sees one person there, so only one of both can be it."""
        coat = (356, 250, 412, 380)
        self.report(("person", PERSON, True))

        self.assertEqual(
            self.scores(("person", coat, 0.6), ("person", PERSON, 0.7)), [0.6, 0.8]
        )

    def test_a_cone_beside_somebody_is_too_small(self):
        cone = (330, 330, 350, 384)
        self.report(("person", PERSON, True))

        self.assertEqual(self.scores(("person", cone, 0.6)), [0.6])

    def test_two_people_beside_each_other(self):
        other = (390, 236, 454, 380)
        self.report(("person", PERSON, True), ("person", other, True))

        self.assertEqual(
            self.scores(("person", other, 0.6), ("person", PERSON, 0.5)), [0.8, 0.8]
        )

    def test_every_device_can_be_right(self):
        self.report(("person", (330, 244, 394, 388), True), device=1)
        self.report(("person", PERSON, True), device=2)

        self.assertEqual(self.scores(("person", PERSON, 0.5)), [0.8])

    def test_nothing_was_found(self):
        self.report(("person", PERSON, True))

        self.assertEqual(self.scores(), [])


class TestMissed(SeenObjectsTest):
    def watch(self, seconds=3.6, moved=True, proven=True, found=(), added=()):
        """Let a device see a person, and return what is saved on its word at last."""
        for _ in range(round(seconds / 0.2)):
            self.report(
                ("person", PERSON, moved), ("person", ELSEWHERE, True), proven=proven
            )
            self.hints(tracked("person", ELSEWHERE))
            missed = self.seen.missed(
                [detection("person", ELSEWHERE), *found], self.now, added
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

    def test_the_word_of_a_device_does_not_confirm_itself(self):
        self.assertEqual(len(self.watch()), 1)
        saved = ("person", PERSON)

        # it stands still, so that nothing has to look at it again
        self.assertEqual(self.watch(found=[detection(*saved)], added=[saved]), [])
        # and moves on
        self.assertEqual(len(self.watch(seconds=0.4)), 1)

    def test_two_devices_see_one_person(self):
        for _ in range(18):
            for device in (1, 2):
                self.report(
                    ("person", PERSON, True),
                    ("person", ELSEWHERE, True),
                    device=device,
                )

            self.hints(tracked("person", ELSEWHERE))
            missed = self.seen.missed([detection("person", ELSEWHERE)], self.now)
            self.now += 0.2

        self.assertEqual(len(missed), 1)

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


class TestDelay(SeenObjectsTest):
    """The live view can be seconds behind, or a little ahead."""

    def walk(self, delay, seconds, stranger=False):
        """Let somebody walk to and fro, and maybe somebody whom the server misses.

        Returns:
            Where the server was told to look, and what was saved on the device's word
        """
        hints, missed = [], []

        def walker(time, left, top, period, way):
            # a triangle wave, about one and a half times its own width per second
            phase = (time % period) / period
            x = left + way * (2 * phase if phase < 0.5 else 2 - 2 * phase)
            return round(x), top, round(x) + 30, top + 80

        def known(time):
            return walker(time, 20, 100, 24, 540)

        def missing(time):
            return walker(time, 40, 340, 20, 450)

        for step in range(round(seconds * 5)):
            seen_time = self.now - delay

            if step % 2 == 0:
                people = [("person", known(seen_time), True)]

                if stranger:
                    people.append(("person", missing(seen_time), True))

                self.report(*people)

            box = known(self.now)
            hints += [(self.now, h) for _, h in self.hints(tracked("person", box))]
            missed += [
                (self.now, detection[2])
                for detection in self.seen.missed([detection("person", box)], self.now)
            ]
            self.now += 0.2

        self.missing = missing
        return hints, missed

    def test_is_learned_from_what_both_see(self):
        for delay in (-1.0, 0.0, 1.0, 3.4):
            with self.subTest(delay=delay):
                self.setUp()
                self.walk(delay, 20)

                self.assertAlmostEqual(self.seen.delays[1].seconds, delay, delta=0.15)

    def test_nobody_is_counted_twice(self):
        for delay in (-1.0, 0.0, 1.0, 3.4, 7.0):
            with self.subTest(delay=delay):
                self.setUp()
                _, missed = self.walk(delay, 40)

                self.assertEqual(missed, [])

    def test_who_is_missed_is_saved_where_they_are_now(self):
        for delay in (-1.0, 0.0, 1.0, 2.0):
            with self.subTest(delay=delay):
                self.setUp()
                hints, missed = self.walk(delay, 40, stranger=True)
                late = [item for item in missed if item[0] > 1020]
                offsets = sorted(
                    abs(box[0] - self.missing(time)[0]) / 30 for time, box in late
                )

                self.assertGreater(len(hints), 2)
                self.assertGreater(len(late), 60)
                self.assertLess(offsets[len(offsets) // 2], 0.5)

    def test_unknown_if_nobody_moves(self):
        for _ in range(50):
            self.report(("person", PERSON, True))
            self.seen.missed([detection("person", PERSON)], self.now)
            self.now += 0.2

        self.assertEqual(self.seen.delays, {})

    def test_unknown_if_nothing_fits(self):
        known, delay = KnownObjects(), LiveDelay()

        for step in range(100):
            time = step * 0.2
            known.add([("person", ELSEWHERE)], time)
            delay.compare(*known.closeness([(time, "person", PERSON)]))

        self.assertIsNone(delay.seconds)

    def test_nothing_to_compare(self):
        known = KnownObjects()
        closeness, is_known = known.closeness([(0.0, "person", PERSON)])
        self.assertFalse(closeness.any() or is_known.any())

        known.add([], 0.0)
        closeness, is_known = known.closeness([(0.0, "person", PERSON)])
        self.assertFalse(closeness.any())
        self.assertEqual(is_known.sum(), 1)


class TestMark(unittest.TestCase):
    """Which events tell that the server had missed something."""

    def setUp(self):
        self.person = tracked("person", PERSON)

        with patch("frigate.browser_detection.help.DeviceLooks"):
            self.help = DeviceHelp("yard", camera_config(), ModelConfig(), {})

    def mark(self, found=(), missed=()):
        self.help.mark(
            [self.person],
            [detection(*item) for item in found],
            [detection(*item) for item in missed],
        )

    def test_objects_that_only_devices_see(self):
        self.mark(missed=[("person", PERSON)])

        self.assertEqual(self.person["found_by"], "device")
        self.assertEqual(self.help.added, {("person", PERSON)})

        # nothing was looked at
        self.mark()

        self.assertEqual(self.help.added, {("person", PERSON)})

    def test_not_what_the_server_finds_later(self):
        self.mark(missed=[("person", PERSON)])
        self.mark(found=[("person", PERSON)])

        self.assertIsNone(self.person["found_by"])
        self.assertEqual(self.help.added, set())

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
