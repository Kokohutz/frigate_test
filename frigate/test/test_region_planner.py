"""Tests for the planner that decides where a camera runs detection."""

import unittest

import numpy as np

from frigate.config.camera.detect import StationaryConfig
from frigate.detectors.detector_config import ModelConfig
from frigate.util.object import (
    create_empty_regions_grid,
    create_region_input,
    create_tensor_input,
)
from frigate.video.region_planner import (
    LARGE_OBJECT,
    MAX_ZOOM,
    MIN_SIDE,
    SMALL_OBJECT,
    Look,
    Plan,
    RegionPlanner,
)

HEIGHT, WIDTH = 480, 640
FPS = 5
MODEL = 320


def inside(box, region) -> bool:
    return (
        region[0] <= box[0]
        and region[1] <= box[1]
        and region[2] >= box[2]
        and region[3] >= box[3]
    )


def detection(label, box, score=0.8):
    return (label, score, box, 0, 1.0, box)


class Tracker:
    """The parts of an object tracker that the planner looks at."""

    def __init__(self):
        self.tracked_objects = {}
        self.disappeared = {}
        self.untracked_object_boxes = []

    def add(self, name, box, label="person", motionless=0, missed=0):
        self.tracked_objects[name] = {
            "label": label,
            "box": box,
            "estimate": box,
            "motionless_count": motionless,
        }
        self.disappeared[name] = missed


class PlannerTest(unittest.TestCase):
    def setUp(self):
        self.tracker = Tracker()
        self.stationary = StationaryConfig(interval=50, threshold=50)
        self.grid = create_empty_regions_grid()
        self.now = 1000.0
        self.planner = self.make_planner()
        # a scene with normal contrast
        blocks = np.array([[90, 40, 150, 90], [180, 90, 90, 40], [90, 150, 40, 90]])
        self.scene = np.kron(blocks, np.ones((160, 160))).astype(np.uint8)

    def make_planner(self, elastic=True, max_delay=1.0):
        return RegionPlanner((HEIGHT, WIDTH), MODEL, FPS, max_delay, elastic)

    def frame(self, *patches):
        """The scene with a bright patch at each (box, level)."""
        luma = self.scene.copy()

        for (x1, y1, x2, y2), level in patches:
            luma[y1:y2, x1:x2] = level

        return np.vstack([luma, np.full((HEIGHT // 2, WIDTH), 128, np.uint8)])

    def step(
        self, frame, motion=(), search=True, found=(), is_short=False, frames_passed=1
    ):
        """Plan a frame and report the given detections in the looks covering them."""
        self.now += frames_passed / FPS
        plan = self.planner.plan(
            frame,
            self.now,
            self.tracker,
            motion if motion is None else list(motion),
            search,
            self.stationary,
            self.grid,
            frames_passed=frames_passed,
            is_short=is_short,
        )

        for look in plan.looks:
            self.planner.observe(
                look, [d for d in found if inside(d[2], look.region)], self.now
            )

        return plan

    def settle(self, frame=None):
        """Let the planner see all of a scene that nothing happens in."""
        self.step(self.frame() if frame is None else frame, motion=None)


class TestSearching(PlannerTest):
    def test_still_scene_costs_nothing(self):
        self.settle()

        for _ in range(20):
            self.assertEqual(self.step(self.frame()).looks, [])

    def test_new_movement_is_looked_at_right_away(self):
        self.settle()
        box = (300, 200, 340, 280)

        plan = self.step(self.frame((box, 200)), motion=[box])

        self.assertEqual(len(plan.looks), 1)
        self.assertTrue(inside(box, plan.looks[0].region))

    def test_changes_without_motion_are_left_alone(self):
        # such as a cloud changing the light
        self.settle()

        plan = self.step(self.frame(((300, 200, 340, 280), 200)))

        self.assertEqual(plan.looks, [])

    def test_everything_is_searched_while_motion_detection_learns(self):
        self.settle()
        box = (300, 200, 340, 280)

        plan = self.step(self.frame((box, 200)), motion=None)

        self.assertEqual(len(plan.looks), 1)
        self.assertTrue(inside(box, plan.looks[0].region))

    def test_search_can_be_paused(self):
        self.settle()
        box = (300, 200, 340, 280)

        self.assertEqual(
            self.step(self.frame((box, 200)), motion=[box], search=False).looks, []
        )

    def test_newcomer_in_a_large_motion_box_is_found(self):
        self.settle()
        known, newcomer = (100, 100, 140, 180), (480, 330, 500, 370)
        self.tracker.add("a", known)
        motion = [(60, 60, 600, 420)]

        plan = self.step(self.frame((known, 200), (newcomer, 200)), motion=motion)

        for box in (known, newcomer):
            self.assertTrue(any(inside(box, look.region) for look in plan.looks))

    def test_motion_mask_is_respected(self):
        self.settle()
        mask = np.full((HEIGHT, WIDTH), 255, np.uint8)
        mask[150:300, 250:400] = 0
        self.planner.set_motion_mask(mask)
        masked, visible = (300, 200, 340, 280), (480, 330, 520, 400)

        plan = self.step(self.frame((masked, 200), (visible, 200)), motion=None)

        self.assertEqual(len(plan.looks), 1)
        self.assertTrue(inside(visible, plan.looks[0].region))

    def test_dim_pictures_count_smaller_differences(self):
        box = (300, 200, 340, 280)
        difference = 5

        for contrast, seen in ((1.0, False), (0.1, True)):
            with self.subTest(contrast=contrast):
                self.planner = self.make_planner()
                base = self.scene
                self.scene = (30 + base * contrast).astype(np.uint8)
                self.settle()
                frame = self.frame()
                frame[box[1] : box[3], box[0] : box[2]] += difference
                plan = self.step(frame, motion=[box])
                self.scene = base

                self.assertEqual(bool(plan.looks), seen)

    def test_noise_is_not_a_change(self):
        rng = np.random.default_rng(0)
        self.scene = (30 + self.scene * 0.1).astype(np.uint8)

        def noisy():
            frame = self.frame()
            noise = rng.normal(0, 6, frame.shape)
            return np.clip(frame + noise, 0, 255).astype(np.uint8)

        self.settle(noisy())

        for _ in range(10):
            self.assertEqual(self.step(noisy(), motion=None).looks, [])

    def test_light_going_on_everywhere_is_a_change(self):
        self.settle()
        whole = (0, 0, WIDTH, HEIGHT)

        plan = self.step(self.frame() + 60, motion=[whole])

        self.assertTrue(plan.looks)

    def test_places_at_the_frame_edge(self):
        # boxes one cell wide used to trip up OpenCV
        self.settle()

        for box in ((WIDTH - 3, 200, WIDTH, 216), (300, HEIGHT - 3, 316, HEIGHT)):
            with self.subTest(box=box):
                look = Look((*box[:2], WIDTH, HEIGHT), (96, 96), (box,))
                self.planner.observe(look, [], self.now)


class TestBackingOff(PlannerTest):
    BOX = (300, 200, 340, 280)

    def sway(self, seconds, found=()):
        """Keep changing one place, and return when it was looked at."""
        times = []

        for i in range(int(seconds * FPS)):
            frame = self.frame((self.BOX, 200 if i % 2 else 160))

            if self.step(frame, motion=[self.BOX], found=found).looks:
                times.append(self.now)

        return times

    def test_fruitless_changes_wait_longer_but_not_forever(self):
        self.settle()
        times = self.sway(20)
        gaps = np.diff(times)

        self.assertAlmostEqual(gaps[0], 1 / FPS)
        self.assertLess(len(times), 40)
        self.assertGreater(gaps[-1], 3 / FPS)
        self.assertLessEqual(gaps.max(), self.planner.max_delay + 1 / FPS)

    def test_other_places_do_not_wait(self):
        self.settle()
        self.sway(20)
        other = (100, 320, 140, 400)

        plan = self.step(self.frame((self.BOX, 200), (other, 200)), motion=[other])

        self.assertTrue(any(inside(other, look.region) for look in plan.looks))

    def test_something_new_ends_the_wait(self):
        self.settle()
        self.sway(20)
        self.sway(2, found=[detection("person", self.BOX)])

        gaps = np.diff(self.sway(1))
        self.assertAlmostEqual(gaps[0], 1 / FPS)

    def test_settled_object_is_not_news(self):
        # a tree swaying in front of a parked car
        self.settle()
        self.tracker.add("car", self.BOX, "car", motionless=100)
        times = self.sway(20, found=[detection("car", self.BOX)])

        self.assertLess(len(times), 60)


class TestNews(PlannerTest):
    """What a resting camera wakes up for."""

    BOX, OTHER = (300, 200, 340, 280), (100, 320, 140, 400)

    def is_news(self, *patches, motion):
        self.now += 1 / FPS
        return self.planner.has_news(self.frame(*patches), self.now, list(motion))

    def sway(self, found=()):
        """Movement that turns out to be nothing, unless something is found."""
        for i in range(20 * FPS):
            frame = self.frame((self.BOX, 200 if i % 2 else 160))
            self.step(frame, motion=[self.BOX], found=found)

    def test_scene_that_was_never_looked_at(self):
        self.assertTrue(self.is_news(motion=[]))

    def test_movement_is_news(self):
        self.settle()

        self.assertFalse(self.is_news(motion=[]))
        self.assertTrue(self.is_news((self.BOX, 200), motion=[self.BOX]))

    def test_changes_without_motion_are_none(self):
        self.settle()

        self.assertFalse(self.is_news((self.BOX, 200), motion=[]))

    def test_movement_behind_a_mask_is_none(self):
        self.settle()
        mask = np.full((HEIGHT, WIDTH), 255, np.uint8)
        mask[180:300, 280:360] = 0
        self.planner.set_motion_mask(mask)

        self.assertFalse(self.is_news((self.BOX, 200), motion=[self.BOX]))

    def test_swaying_tree_is_none_but_something_else_is(self):
        self.settle()
        self.sway()

        self.assertFalse(self.is_news((self.BOX, 160), motion=[self.BOX]))
        # it swings a little further now and then
        x1, y1, x2, y2 = self.BOX
        gust = (x1 - 6, y1, x2 + 6, y2)
        self.assertFalse(self.is_news((gust, 160), motion=[gust]))

        self.assertTrue(
            self.is_news((self.BOX, 200), (self.OTHER, 200), motion=[self.OTHER])
        )

    def test_places_with_finds_stay_news(self):
        self.settle()
        self.sway(found=[detection("person", self.BOX)])

        self.assertTrue(self.is_news((self.BOX, 120), motion=[self.BOX]))

    def test_a_find_next_to_it_is_no_reason(self):
        self.settle()
        self.sway(found=[detection("person", (360, 200, 400, 280))])

        self.assertFalse(self.is_news((self.BOX, 120), motion=[self.BOX]))

    def test_looks_at_a_frame_only_once(self):
        """The plan for a frame starts from the same comparison."""
        self.settle()
        frame = self.frame((self.BOX, 200))
        self.assertTrue(self.is_news((self.BOX, 200), motion=[self.BOX]))
        self.now -= 1 / FPS

        plan = self.step(frame, motion=[self.BOX])

        self.assertTrue(any(inside(self.BOX, look.region) for look in plan.looks))
        self.assertFalse(self.is_news((self.BOX, 200), motion=[self.BOX]))


class TestNewsWithoutPlans(TestNews):
    """The same, while the planner has no say in where detection looks."""

    def step(self, frame, motion=(), search=True, found=(), **_):
        """Look at every movement in every frame, and at everything in the first one."""
        self.now += 1 / FPS
        height, width = HEIGHT, WIDTH
        regions = [
            (
                max(0, x1 - 60),
                max(0, y1 - 60),
                min(width, x2 + 60),
                min(height, y2 + 60),
            )
            for x1, y1, x2, y2 in motion or ()
        ]

        if motion is None:
            regions = [(0, 0, width, height)]

        self.planner.learn(
            frame,
            self.now,
            self.tracker,
            list(motion or ()),
            [
                (region, [d for d in found if inside(d[2], region)])
                for region in regions
            ],
            self.stationary.threshold,
        )
        return Plan([Look(region) for region in regions])

    def test_what_stands_behind_a_swaying_tree_is_none(self):
        self.settle()
        self.tracker.add("car", self.BOX, "car", motionless=100)
        self.sway(found=[detection("car", self.BOX)])

        self.assertFalse(self.is_news((self.BOX, 120), motion=[self.BOX]))

        # it's something else if it only just came
        self.tracker.add("car", self.BOX, "car", motionless=10)
        self.sway(found=[detection("car", self.BOX)])

        self.assertTrue(self.is_news((self.BOX, 120), motion=[self.BOX]))

    def test_nobody_measures_what_was_saved(self):
        self.settle()
        self.sway()

        self.assertLess(self.planner.work_rate, 0)
        self.assertLess(self.planner.saved_rate, 0)


class TestTrackedObjects(PlannerTest):
    BOX = (300, 200, 330, 260)

    def test_unchanged_object_is_carried(self):
        frame = self.frame((self.BOX, 200))
        self.settle(frame)
        self.tracker.add("a", self.BOX)

        plan = self.step(frame)

        self.assertEqual(plan.looks, [])
        self.assertEqual(plan.carried, {"a"})

    def test_changed_object_is_looked_at(self):
        self.settle(self.frame((self.BOX, 200)))
        self.tracker.add("a", self.BOX)

        plan = self.step(self.frame((self.BOX, 120)))

        self.assertEqual(len(plan.looks), 1)
        self.assertTrue(inside(self.BOX, plan.looks[0].region))
        self.assertEqual(plan.carried, set())
        self.assertEqual(plan.expected, [("person", self.BOX)])

    def test_stationary_object_is_confirmed_on_its_interval(self):
        self.stationary = StationaryConfig(interval=10, threshold=50)
        frame = self.frame((self.BOX, 200))
        self.settle(frame)
        self.tracker.add("a", self.BOX, motionless=100)

        looked = [bool(self.step(frame).looks) for _ in range(33)]

        self.assertEqual(sum(looked), 3)

    def test_stationary_object_is_checked_when_something_moves_there(self):
        self.settle(self.frame((self.BOX, 200)))
        self.tracker.add("a", self.BOX, motionless=100)

        moved = self.frame((self.BOX, 120))
        self.assertEqual(self.step(moved).looks, [])
        self.assertEqual(len(self.step(moved, motion=[self.BOX]).looks), 1)

    def test_lost_object_is_looked_for(self):
        self.settle(self.frame((self.BOX, 200)))
        self.tracker.add("a", self.BOX, missed=1)

        looks = [self.step(self.frame()).looks for _ in range(5)]

        self.assertTrue(looks[0])
        # and not on every frame once the place is empty
        self.assertLess(sum(bool(look) for look in looks), 5)

    def test_candidates_are_always_looked_at(self):
        frame = self.frame((self.BOX, 200))
        self.settle(frame)
        self.tracker.untracked_object_boxes = [list(self.BOX)]

        for _ in range(3):
            self.assertEqual(len(self.step(frame).looks), 1)

    def test_neighbors_share_a_region(self):
        self.settle()
        neighbor = (340, 200, 370, 260)
        self.tracker.add("a", self.BOX)
        self.tracker.add("b", neighbor)

        plan = self.step(self.frame((self.BOX, 200), (neighbor, 200)))

        self.assertEqual(len(plan.looks), 1)
        self.assertTrue(inside(self.BOX, plan.looks[0].region))
        self.assertTrue(inside(neighbor, plan.looks[0].region))


class TestRegions(PlannerTest):
    def look_at(self, box):
        self.planner = self.make_planner()
        self.settle()
        self.tracker = Tracker()
        self.tracker.add("a", box)
        looks = self.step(self.frame((box, 200))).looks
        self.assertEqual(len(looks), 1)
        return looks[0]

    def test_objects_are_shown_at_the_size_the_model_sees_best(self):
        for side in (20, 40, 80, 130, 200, 400):
            with self.subTest(side=side):
                look = self.look_at((100, 40, 100 + side, 40 + side))
                shown = side * look.shape[0] / (look.region[3] - look.region[1])

                self.assertGreater(shown, min(side * MAX_ZOOM, SMALL_OBJECT) * 0.95)
                self.assertLess(shown, max(LARGE_OBJECT, SMALL_OBJECT) * 1.05)

    def test_small_objects_are_cheap(self):
        look = self.look_at((300, 200, 320, 250))

        self.assertLess(look.shape[0] * look.shape[1], 0.25 * MODEL**2)

    def test_regions_suit_the_detector_and_the_frame(self):
        rng = np.random.default_rng(0)

        for _ in range(200):
            x, y = rng.integers(0, WIDTH - 20), rng.integers(0, HEIGHT - 20)
            w, h = rng.integers(8, 400, 2)
            box = (x, y, min(WIDTH - 1, x + w), min(HEIGHT - 1, y + h))
            look = self.look_at(tuple(int(v) for v in box))

            with self.subTest(box=box, look=look):
                self.assertTrue(all(v % 2 == 0 for v in look.region))
                self.assertGreaterEqual(min(look.region), 0)

                for side in look.shape:
                    self.assertEqual(side % 32, 0)
                    self.assertGreaterEqual(side, MIN_SIDE)
                    self.assertLessEqual(side, MODEL)

                # the same scale both ways, or things would look squashed
                scale_y = look.shape[0] / (look.region[3] - look.region[1])
                scale_x = look.shape[1] / (look.region[2] - look.region[0])
                self.assertAlmostEqual(scale_y, scale_x, delta=0.03 * scale_x)

    def test_model_with_one_input_size_gets_square_regions(self):
        self.planner = self.make_planner(elastic=False)
        self.settle()
        box, change = (100, 100, 130, 180), (480, 330, 520, 400)
        self.tracker.add("a", box)

        plan = self.step(self.frame((box, 200), (change, 200)), motion=[change])

        self.assertEqual(len(plan.looks), 2)

        for look in plan.looks:
            x1, y1, x2, y2 = look.region
            self.assertIsNone(look.shape)
            self.assertEqual(x2 - x1, y2 - y1)
            self.assertGreaterEqual(x2 - x1, MODEL)


class TestResolutions(PlannerTest):
    """Cameras come in every size and shape, some smaller than the model's input."""

    def follow(self, height, width, elastic):
        planner = RegionPlanner((height, width), MODEL, FPS, 1.0, elastic)
        model = ModelConfig(width=MODEL, height=MODEL)
        rng = np.random.default_rng(height)
        side = min(height, width)
        # one walks across, another stands at the edge of the picture
        size = [max(4, side // 8), max(8, side // 4)]
        corner = (width - side // 5, height - side // 5, width - 1, height - 1)
        looks = 0

        for i in range(12):
            luma = rng.integers(100, 104, (height, width), dtype=np.uint8)
            x, y = (width - size[0]) * i // 12, height // 3
            walker = (x, y, x + size[0], y + size[1])

            for (x1, y1, x2, y2), level in ((walker, 220), (corner, 30)):
                luma[y1:y2, x1:x2] = level

            frame = np.vstack(
                [
                    luma.reshape(-1, 1),
                    np.full((height * width // 2, 1), 128, np.uint8),
                ]
            ).reshape(height * 3 // 2, width)

            if i > 2:
                self.tracker.add("walker", walker)
                self.tracker.add("corner", corner, missed=i % 2)

            plan = planner.plan(
                frame,
                i / FPS,
                self.tracker,
                None if i < 2 else [walker],
                True,
                self.stationary,
                self.grid,
            )
            again = planner.second_looks(plan, [], [detection("person", corner, 0.3)])

            for look in plan.looks + again:
                looks += 1
                x1, y1, x2, y2 = look.region
                self.assertTrue(x1 < width and y1 < height and x2 > 0 and y2 > 0)
                shape = look.shape or (MODEL, MODEL)
                image = (
                    create_region_input(frame, look.region, look.shape)
                    if elastic
                    else create_tensor_input(frame, model, look.region)
                )
                self.assertEqual(image.shape, (1, *shape, 3))
                planner.observe(look, [], i / FPS)

        self.assertGreaterEqual(looks, 12)

    def test_every_resolution_works(self):
        sizes = (
            (120, 160),
            (240, 320),
            (288, 352),
            (360, 640),
            (450, 602),
            (640, 360),
            (1080, 1920),
            (1920, 1080),
            (2160, 3840),
            (400, 1600),
        )

        for height, width in sizes:
            for elastic in (True, False):
                with self.subTest(size=f"{width}x{height}", elastic=elastic):
                    self.tracker = Tracker()
                    self.follow(height, width, elastic)


class TestSavings(PlannerTest):
    def walk(self, seconds):
        for i in range(int(seconds * FPS)):
            box = (100 + 4 * (i % 50), 200, 130 + 4 * (i % 50), 280)
            self.tracker.add("a", box)
            self.step(self.frame((box, 200)), motion=[box])

    def test_work_is_compared_with_a_full_look_per_group(self):
        self.settle()
        self.walk(30)
        planner = self.planner

        # one person takes one region on every frame
        self.assertAlmostEqual(planner.work_rate + planner.saved_rate, FPS, delta=0.5)
        self.assertGreater(planner.saved_rate, 0.6 * FPS)

        # which can't be made any smaller for a model with one input size
        self.planner = self.make_planner(elastic=False)
        self.walk(30)
        self.assertAlmostEqual(self.planner.work_rate, FPS, delta=0.5)

    def test_nothing_is_saved_where_nothing_happens(self):
        for _ in range(30 * FPS):
            self.step(self.frame())

        self.assertEqual(self.planner.saved_rate, 0)

    def test_takes_a_while_to_tell(self):
        """Also after a gap in the stream."""
        self.settle()

        for _ in range(2):
            self.walk(10)
            self.assertLess(self.planner.work_rate, 0)
            self.assertLess(self.planner.saved_rate, 0)
            self.walk(20)
            self.assertGreater(self.planner.saved_rate, 0)
            self.now += 3600


class TestSecondLooks(PlannerTest):
    PERSON = (300, 200, 330, 280)

    def second(self, expected=(), found=(), weak=()):
        return self.planner.second_looks(
            Plan(expected=list(expected)), list(found), list(weak)
        )

    def test_missing_object_is_shown_with_more_around_it(self):
        self.settle()
        self.tracker.add("a", self.PERSON)
        plan = self.step(self.frame((self.PERSON, 200)))
        first = plan.looks[0].region

        looks = self.planner.second_looks(plan, [], [])

        self.assertEqual(len(looks), 1)
        self.assertTrue(inside(first, looks[0].region))

    def test_found_object_needs_no_second_look(self):
        moved = (320, 200, 350, 280)

        for box in (self.PERSON, moved):
            self.assertEqual(
                self.second([("person", self.PERSON)], [detection("person", box)]), []
            )

    def test_another_object_does_not_count(self):
        far = (500, 200, 530, 280)

        for other in (detection("dog", self.PERSON), detection("person", far)):
            self.assertEqual(
                len(self.second([("person", self.PERSON)], [other])), 1, other
            )

    def test_one_detection_is_not_two_objects(self):
        neighbor = (325, 200, 355, 280)
        expected = [("person", self.PERSON), ("person", neighbor)]
        # found twice, by overlapping regions
        found = [
            detection("person", self.PERSON),
            detection("person", (301, 201, 331, 281)),
        ]

        looks = self.second(expected, found)

        self.assertEqual(len(looks), 1)
        self.assertEqual(
            self.second(expected, found + [detection("person", neighbor)]), []
        )

    def test_weak_detection_gets_a_second_look_where_something_changed(self):
        self.settle()
        weak = [detection("person", self.PERSON, 0.45)]
        self.step(self.frame())
        self.assertEqual(self.second(weak=weak), [])

        self.step(self.frame((self.PERSON, 200)))
        self.assertEqual(len(self.second(weak=weak)), 1)

        # unless it is only a part of something that was found
        whole = [detection("person", (295, 180, 335, 290))]
        self.assertEqual(self.second(found=whole, weak=weak), [])

    def test_model_with_one_input_size_gets_none(self):
        self.planner = self.make_planner(elastic=False)

        self.assertEqual(self.second([("person", self.PERSON)]), [])


class TestTooLittleTime(PlannerTest):
    """On a server that has no time for every look."""

    # far enough apart that no region covers two of them
    PLACES = [(40, 60, 70, 120), (560, 60, 590, 120), (300, 380, 330, 440)]

    def setUp(self):
        super().setUp()
        self.settle()
        self.count = 0

    def take(self, seconds):
        """Let a look at a full size input take this long."""
        self.planner.took([Look((0, 0, MODEL, MODEL), (MODEL, MODEL))], seconds)

    def change(self, *places, **options):
        """The next picture, in which something changed at these places."""
        self.count += 1
        # not the same again for any of the last pictures
        patches = [(box, 120 + 40 * (self.count % 4)) for box in places]
        return self.step(
            self.frame(*patches), **{"motion": places, "is_short": True, **options}
        )

    def looked_at(self, plan):
        """The places that all of a plan's looks cover."""
        return [
            i
            for look in plan.looks
            for i, box in enumerate(self.PLACES)
            if inside(box, look.region)
        ]

    def test_all_if_there_is_time(self):
        self.take(0.03)

        self.assertEqual(sorted(self.looked_at(self.change(*self.PLACES))), [0, 1, 2])

    def test_one_after_the_other_if_there_is_not(self):
        self.take(10)

        looked_at = [self.looked_at(self.change(*self.PLACES)) for _ in range(9)]

        # one per picture even if that takes longer than it should, and none twice
        # before all of the others had their turn
        self.assertEqual([len(places) for places in looked_at], [1] * 9)

        for i in range(0, 9, 3):
            self.assertEqual(sorted(sum(looked_at[i : i + 3], [])), [0, 1, 2])

    def test_only_if_time_is_short(self):
        self.take(10)

        plan = self.change(*self.PLACES, is_short=False)

        self.assertEqual(sorted(self.looked_at(plan)), [0, 1, 2])

    def test_more_looks_if_there_are_fewer_pictures(self):
        looks = {}

        for frames_passed in (1, 5, 10, 50):
            self.setUp()
            # which is about half a second for a look at one of these
            self.take(1.6)
            plan = self.change(*self.PLACES, frames_passed=frames_passed)
            looks[frames_passed] = len(plan.looks)

        self.assertEqual(looks, {1: 1, 5: 1, 10: 2, 50: 3})

    def test_new_movement_goes_before_objects_that_stand_still(self):
        self.take(10)
        self.tracker.add("parked", self.PLACES[0], "car", motionless=100)

        plan = self.change(*self.PLACES[:2])

        self.assertEqual(self.looked_at(plan), [1])
        # it's taken to be still there
        self.assertEqual(plan.carried, {"parked"})
        self.assertEqual(plan.waiting, set())
        self.assertEqual(plan.expected, [])
        # and gets its turn before long
        looked_at = [self.looked_at(self.change(*self.PLACES[:2])) for _ in range(6)]
        self.assertIn([0], looked_at)

    def test_moving_objects_wait_for_their_turn(self):
        self.take(10)
        self.tracker.add("a", self.PLACES[0])
        self.tracker.add("b", self.PLACES[1])

        for _ in range(3):
            plan = self.change(*self.PLACES[:2])
            (place,) = self.looked_at(plan)
            looked_at, other = ("a", "b") if place == 0 else ("b", "a")

            self.assertEqual(plan.waiting, {other})
            self.assertEqual(plan.carried, set())
            self.assertEqual(plan.expected, [("person", self.PLACES[place])])
            self.assertNotEqual(looked_at, other)

    def test_a_swaying_tree_goes_last(self):
        self.take(10)
        tree, newcomer = self.PLACES[:2]

        for _ in range(60):
            self.change(tree)

        # it had to wait for some time already
        for _ in range(3):
            self.change(tree, motion=())

        self.assertEqual(self.looked_at(self.change(tree, newcomer)), [1])

    def test_all_stationary_objects_get_their_turn(self):
        self.stationary = StationaryConfig(interval=25, threshold=50)
        self.take(10)

        for name, box in zip("abc", self.PLACES, strict=True):
            self.tracker.add(name, box, motionless=100)

        looked_at = [self.looked_at(self.change()) for _ in range(100)]

        for place in range(3):
            times = [i for i, places in enumerate(looked_at) if places == [place]]
            self.assertAlmostEqual(len(times), 4, delta=1)
            self.assertLessEqual(max(np.diff(times)), 25 + 3)

    def test_model_with_one_input_size(self):
        self.planner = self.make_planner(elastic=False)
        self.take(10)
        self.settle()

        looked_at = [self.looked_at(self.change(*self.PLACES)) for _ in range(3)]

        self.assertEqual(sorted(sum(looked_at, [])), [0, 1, 2])


class TestHints(PlannerTest):
    """What others have seen, like the devices that show the live view."""

    PERSON = (300, 200, 330, 280)

    def plan(self, *hints):
        self.now += 1 / FPS
        return self.planner.plan(
            self.frame(),
            self.now,
            self.tracker,
            [],
            True,
            self.stationary,
            self.grid,
            hints,
        )

    def test_is_looked_at_even_if_nothing_changes(self):
        for elastic in (True, False):
            with self.subTest(elastic=elastic):
                self.planner = self.make_planner(elastic)
                self.settle()

                plan = self.plan(("person", self.PERSON))

                self.assertEqual(len(plan.looks), 1)
                self.assertTrue(inside(self.PERSON, plan.looks[0].region))
                self.assertEqual(self.plan().looks, [])

    def test_gets_a_second_look(self):
        self.settle()
        plan = self.plan(("person", self.PERSON))

        self.assertEqual(len(self.planner.second_looks(plan, [], [])), 1)
        self.assertEqual(
            self.planner.second_looks(plan, [detection("person", self.PERSON)], []), []
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
