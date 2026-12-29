"""Test that the way of an object is where the object was."""

import math
import unittest

from frigate.track.path import LONGEST_STEP, PathRecorder

WIDTH, HEIGHT = 1000, 500
TALL = 100


def box_at(x: float, bottom: float, height: float = TALL, top: float | None = None):
    top = bottom - height if top is None else top
    return (int(x - 20), int(top), int(x + 20), int(bottom))


class TestPathRecorder(unittest.TestCase):
    def setUp(self) -> None:
        self.path = PathRecorder("person", WIDTH, HEIGHT)
        self.now = 0.0

    def walk(self, *places, seconds: float = 0.2, **kwargs) -> None:
        for x, bottom in places:
            self.path.add(box_at(x, bottom, **kwargs), self.now)
            self.now += seconds

    def place_at(self, time: float) -> tuple[float, float]:
        """Tell where the points say that it was, in pixels."""
        points = self.path.points

        for ((x, y), start), ((to_x, to_y), end) in zip(points, points[1:]):
            if start <= time <= end:
                share = (time - start) / (end - start)
                return (
                    (x + (to_x - x) * share) * WIDTH,
                    (y + (to_y - y) * share) * HEIGHT,
                )

        (x, y), _ = points[0] if time < points[0][1] else points[-1]
        return x * WIDTH, y * HEIGHT

    def test_begins_and_ends_where_the_object_did(self) -> None:
        self.walk(*[(100 + 7 * i, 300) for i in range(40)])
        self.path.finish()
        self.assertEqual(self.path.points[0], ((0.1, 0.6), 0.0))
        (x, y), time = self.path.points[-1]
        self.assertAlmostEqual(x, (100 + 7 * 39) / WIDTH, delta=0.015)
        self.assertEqual(y, 0.6)
        self.assertLessEqual(time, 0.2 * 39)

    def test_keeps_corners(self) -> None:
        there = [(100 + 8 * i, 200) for i in range(30)]
        down = [(100 + 8 * 29, 200 + 8 * i) for i in range(1, 30)]
        self.walk(*there, *down)
        self.path.finish()

        for i, place in enumerate([*there, *down]):
            self.assertLess(math.dist(self.place_at(0.2 * i), place), 0.2 * TALL)

    def test_knows_when_it_stood_still(self) -> None:
        self.walk(*[(100 + 8 * i, 300) for i in range(20)])
        self.walk(*[(252, 300)] * 100)
        self.walk(*[(252 + 8 * i, 300) for i in range(1, 20)])
        self.path.finish()
        self.assertAlmostEqual(self.place_at(4)[0], 252, delta=0.2 * TALL)
        self.assertAlmostEqual(self.place_at(23)[0], 252, delta=0.2 * TALL)

    def test_needs_few_points(self) -> None:
        self.walk(*[(20 + 6 * i, 300 + i % 3) for i in range(160)])
        steps = 160 * 6 / WIDTH / LONGEST_STEP
        self.assertLess(len(self.path.points), 1.3 * steps)
        # and none at all for whoever stands there and trembles
        count = len(self.path.points)
        self.walk(*[(974 + i % 5, 300 + i % 4) for i in range(5000)])
        self.assertLessEqual(len(self.path.points), count + 2)
        self.assertLess(len(self.path.pending), 200)

    def test_only_ever_adds_points_in_order(self) -> None:
        seen: list = []

        for i in range(200):
            self.walk((500 + 300 * math.sin(i / 9), 300 + 100 * math.cos(i / 5)))
            self.assertEqual(self.path.points[: len(seen)], seen)
            seen = list(self.path.points)

        self.path.finish()
        self.assertEqual(self.path.points[: len(seen)], seen)
        times = [time for _, time in self.path.points]
        self.assertEqual(times, sorted(set(times)))

    def test_leaves_out_a_single_wrong_box(self) -> None:
        self.walk(*[(100 + 5 * i, 300) for i in range(10)])
        self.walk((600, 100))
        self.walk(*[(155 + 5 * i, 300) for i in range(10)])
        self.assertTrue(all(y == 0.6 and x < 0.3 for (x, y), _ in self.path.points))

    def test_knows_where_covered_feet_are(self) -> None:
        self.walk(*[(100 + 8 * i, 300) for i in range(20)])
        # a sign hides everything below the hips
        self.walk(*[(260 + 8 * i, 250) for i in range(10)], top=200)
        self.walk(*[(340 + 8 * i, 300) for i in range(20)])
        self.assertEqual({y for (_, y), _ in self.path.points}, {0.6})

    def test_someone_who_bends_down_stays_where_they_are(self) -> None:
        self.walk(*[(300, 300)] * 10)
        self.walk(*[(300, 300)] * 10, height=50)
        self.path.finish()
        self.assertEqual({y for (_, y), _ in self.path.points}, {0.6})

    def test_believes_a_smaller_box_that_stays(self) -> None:
        self.walk(*[(300, 300)] * 10)
        self.walk(*[(300, 240)] * 60, top=200)
        self.path.finish()
        self.assertEqual(self.path.points[-1][0][1], 0.48)

    def test_a_car_has_no_feet(self) -> None:
        self.path = PathRecorder("car", WIDTH, HEIGHT)
        self.walk(*[(300, 300)] * 10)
        self.walk(*[(300, 250)] * 10, top=200)
        self.path.finish()
        self.assertEqual(self.path.points[-1][0][1], 0.5)

    def test_ignores_the_same_picture_again(self) -> None:
        self.assertTrue(self.path.add(box_at(100, 300), 5.0))
        self.assertFalse(self.path.add(box_at(900, 300), 5.0))
        self.assertFalse(self.path.finish())
        self.assertEqual(len(self.path.points), 1)
