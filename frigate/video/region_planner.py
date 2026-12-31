"""Plans where a camera runs object detection when CPU time is scarce.

Frigate normally looks at every tracked object and every motion area on every
frame. Many of those looks can only repeat the last answer: a car that was just
checked and hasn't moved, the spot where someone walked out of view, a tree that
has been waving all day. The planner keeps a small picture of what the detector
last saw and asks again only where that picture is out of date. Where asking
keeps turning up nothing it waits longer before asking again.

With a detector that accepts any input size it also fits each region closely
around what it has to cover, because the cost of a look follows its area, and
scales it so that objects appear at the size the model recognizes best.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

import cv2
import numpy as np

from frigate.config.camera.detect import StationaryConfig
from frigate.detectors.elastic import SIDE_STEP
from frigate.util.image import intersection_over_union
from frigate.util.matching import SAME_OBJECT_IOU, Box, pair_up
from frigate.util.object import (
    get_cluster_candidates,
    get_cluster_region,
    get_cluster_region_from_grid,
    get_region_from_grid,
    get_startup_regions,
    inside_any,
    intersects_any,
)

# smallest model input side worth using
MIN_SIDE = 96
# what running the model costs regardless of size, as a share of a full input
LOOK_OVERHEAD = 0.06

# The model is surest of objects of about this size, in pixels of their long side.
# Smaller ones are zoomed in on and larger ones are scaled down
SMALL_OBJECT = 96
LARGE_OBJECT = 160
MAX_ZOOM = 2.0
# context kept around a known object, in model pixels
MARGIN = 32
# an object that wasn't found gets a second look, which works best a step back
SECOND_MARGIN = 64
SECOND_SCALE = 0.67
# share of a weak detection's box inside a found object at which it is part of it
PART_OVERLAP = 0.5
# sharing a region may shrink an object to this share of its size at most
MIN_SHARED_SCALE = 0.8
# a change often covers only part of what moved, so look at more than it, and at
# this many pixels at least. Small regions are zoomed in on to fill this input
MOTION_SCALE = 2.0
MIN_MOTION_SIDE = 128
MIN_MOTION_INPUT = 160

# how different a patch must be from when it was last looked at, in gray levels.
# Dark or hazy pictures have less contrast, so they count smaller differences
CHANGE_LEVEL = 10
MIN_CHANGE_LEVEL = 3
CHANGE_CONTRAST = 0.06
# a difference must also be this many times what the calmer half of the picture
# flickers from one frame to the next. That covers nearly all sensor noise, while
# the limit makes sure that light going on everywhere isn't taken for noise
CHANGE_NOISE = 12
MAX_NOISE_LEVEL = 20
MIN_CHANGED_CELLS = 2
MIN_CHANGED_SHARE = 0.02
# smallest change that is searched for new objects, and how many places at once
MIN_SOURCE_CELLS = 6
MAX_SOURCES = 8
# objects are easily missed at a region's edge, so this many pixels there don't
# count as looked at
EDGE = 8

# seconds between looks for an object that is gone from where it was
LOST_RECHECK = 0.4
# seconds of fruitless looks before changes in one place can wait
FRUITLESS_AFTER = 1.0
# seconds until half of a place's fruitless looks are forgotten
FRUITLESS_MEMORY = 120.0
# leaves swing further at times, so movement right next to such a place is no news.
# This is how large a cell of one is taken for that, in cells
SWAY = 5

# When there isn't time for every look, those that are most overdue go first. This is
# after how many seconds a look is due at something new, at an object that moves and
# at one that stands still while something changes in front of it
NEW_DUE = 0.2
MOVING_DUE = 0.4
STILL_DUE = 1.0
# seconds after which waiting longer doesn't make a look more urgent
MAX_AGE = 5.0
# seconds that all looks at one picture may take then
LOOK_TIME = 0.5
LOOK_SHARE = 0.5
MAX_LOOK_TIME = 2.0

# seconds between estimates of what would have been run without the planner,
# until there are enough of them, and until half of them are forgotten
ESTIMATE_INTERVAL = 1.0
MIN_ESTIMATED_TIME = 20.0
WORK_MEMORY = 60.0


@dataclass(frozen=True)
class Look:
    """A region to run detection on."""

    region: Box
    # height and width of the model input, None for the model's own
    shape: tuple[int, int] | None = None
    # changes this look is meant to explain
    changes: tuple[Box, ...] = ()
    # how overdue it is, 1 when it's due
    urgency: float = 1.0


@dataclass
class Plan:
    """What to do with one frame."""

    looks: list[Look] = field(default_factory=list)
    # tracked objects whose last detection still stands
    carried: set[str] = field(default_factory=set)
    # labels and boxes of objects that the looks should find
    expected: list[tuple[str | None, Box]] = field(default_factory=list)
    # tracked objects that should be looked at, but there's no time for it
    waiting: set[str] = field(default_factory=set)
    # boxes of the tracked objects that the looks are for, and whether they rest
    objects: dict[str, tuple[Box, bool]] = field(default_factory=dict)


@dataclass
class Work:
    """How much detection was run lately, counted in full size inputs."""

    done: float = 0.0
    # what would have been run without the planner
    usual: float = 0.0
    seconds: float = 0.0


@dataclass(frozen=True)
class _Demand:
    """An area that has to be visible in a region."""

    box: Box
    margin: int
    scale: float
    changes: tuple[Box, ...] = ()
    urgency: float = 1.0


def union(a: Box, b: Box) -> Box:
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _overlap(a: Box, b: Box) -> float:
    """Share of the smaller box that lies inside of the larger one."""
    width = min(a[2], b[2]) - max(a[0], b[0])
    height = min(a[3], b[3]) - max(a[1], b[1])

    if width <= 0 or height <= 0:
        return 0.0

    smaller = min(
        (a[2] - a[0]) * (a[3] - a[1]),
        (b[2] - b[0]) * (b[3] - b[1]),
    )
    return width * height / max(1, smaller)


def as_box(values: Iterable[Any]) -> Box:
    x1, y1, x2, y2 = (int(v) for v in values)
    return (x1, y1, x2, y2)


class RegionPlanner:
    """Chooses the regions to detect on for one camera."""

    def __init__(
        self,
        frame_shape: tuple[int, int],
        min_region: int,
        fps: int,
        max_delay: float,
        elastic: bool,
    ) -> None:
        """Set up the planner.

        Args:
            frame_shape: Height and width of the detect stream
            min_region: Smallest region the model is given, also the largest
                input an elastic model is given
            fps: Frames per second the camera detects at
            max_delay: Longest time in seconds that a change may go unchecked
                because nothing new is expected there
            elastic: Whether the detector accepts any input size
        """
        self.frame_shape = frame_shape
        self.min_region = min_region
        self.max_delay = max_delay
        self.elastic = elastic
        self.fps = fps
        self.fruitless_after = max(2, round(fps * FRUITLESS_AFTER))

        # a cell is a few pixels, so sensor noise averages out within it
        self.cell = max(4, round(frame_shape[0] / 144))
        grid = (
            -(-frame_shape[0] // self.cell),
            -(-frame_shape[1] // self.cell),
        )
        # what each cell looked like when it was last looked at, and when
        self.seen = np.zeros(grid, np.uint8)
        self.seen_at = np.full(grid, -np.inf, np.float64)
        # how many looks at changes in a cell turned up nothing new
        self.fruitless = np.zeros(grid, np.uint8)
        self.forgot_at = -np.inf

        self.view: np.ndarray | None = None
        # time of the frame that this is from
        self.viewed_at = -np.inf
        # cells that differ from when they were last looked at, and those of them
        # that are worth another look by now
        self.changed = np.ones(grid, np.uint8)
        self.due = self.changed
        self.masked = np.zeros(grid, bool)

        # stationary objects, which are no news to find again
        self.settled: list[tuple[str, Box]] = []
        self.unconfirmed_frames = 0
        self.scanned = False
        # seconds that a full size input takes, as far as is known
        self.pace = 0.0

        self.work = Work()
        self.estimated_at = -np.inf
        self.unestimated_frames = 0
        # full size inputs per second that were run and that were avoided,
        # negative while there is too little to compare
        self.work_rate = -1.0
        self.saved_rate = -1.0

    def set_motion_mask(self, mask: np.ndarray) -> None:
        """Set where changes don't matter.

        Args:
            mask: The camera's motion mask at frame size, 0 where masked
        """
        rows, cols = self.seen.shape
        self.masked = cv2.resize(mask, (cols, rows), interpolation=cv2.INTER_AREA) == 0

    def has_news(self, frame: np.ndarray, now: float, motion: list[Box]) -> bool:
        """Whether something moves in a place where that may be something new.

        Movement that the detector keeps finding nothing behind doesn't count, such
        as that of a tree, and neither does what it has just looked at.

        Args:
            frame: The I420 frame
            now: The frame's time in seconds
            motion: Motion boxes in this frame
        """
        self._compare(frame, now)

        if not self.scanned:
            return True

        moving = np.zeros_like(self.changed)

        for box in motion:
            area = self._cells(box)
            moving[area] = self.changed[area]

        known = (self.fruitless >= self.fruitless_after).astype(np.uint8)
        moving[cv2.dilate(known, np.ones((SWAY, SWAY), np.uint8)) > 0] = 0
        moving[self.masked] = 0
        return bool(self._patches(moving))

    def learn(
        self,
        frame: np.ndarray,
        now: float,
        tracker: Any,
        motion: list[Box],
        looks: list[tuple[Box, list[tuple[Any, ...]]]],
        threshold: int,
    ) -> None:
        """Learn from looks that were planned without it, to know what is news.

        Args:
            frame: The I420 frame
            now: The frame's time in seconds
            tracker: The camera's object tracker, before it hears about this frame
            motion: Motion boxes in this frame
            looks: The regions that were run, each with the detections in it that are
                certain enough for a true positive
            threshold: After how many frames objects are stationary
        """
        self._compare(frame, now)
        self.scanned = True
        self.settled = [
            (obj["label"], as_box(obj["box"]))
            for obj_id, obj in tracker.tracked_objects.items()
            if tracker.disappeared[obj_id] == 0 and obj["motionless_count"] >= threshold
        ]
        changes = self._sources(motion, [], now)

        for region, found in looks:
            behind = tuple(box for box in changes if inside_any(box, [region]))
            self.observe(Look(region, changes=behind), found, now)

    def plan(
        self,
        frame: np.ndarray,
        now: float,
        tracker: Any,
        motion: list[Box] | None,
        search: bool,
        stationary_config: StationaryConfig,
        region_grid: list[list[dict[str, Any]]],
        hints: Iterable[tuple[str, Box]] = (),
        frames_passed: int = 1,
        is_short: bool = False,
    ) -> Plan:
        """Decide where to look in a frame.

        Args:
            frame: The I420 frame
            now: The frame's time in seconds
            tracker: The camera's object tracker
            motion: Motion boxes in this frame, None while motion detection is
                still learning the scene
            search: Whether to search for new objects
            stationary_config: When objects are stationary, and how many frames
                go by between confirming that they are still there
            region_grid: The camera's learned region sizes
            hints: Labels and boxes of further objects that should be there
            frames_passed: How many frames went by since the last one, which is more
                than one while the camera rests
            is_short: Whether there's too little time to look everywhere

        Returns:
            The regions to run and the objects that need no new look
        """
        self._compare(frame, now)
        self.unestimated_frames += frames_passed
        self._estimate_usual(now, tracker, motion, search, stationary_config)
        self.settled = []
        check_stationary = self.unconfirmed_frames >= (stationary_config.interval or 0)
        confirm_after = (stationary_config.interval or 0) / self.fps
        self.unconfirmed_frames = (
            0 if check_stationary else self.unconfirmed_frames + frames_passed
        )

        plan = Plan()
        demands: list[_Demand] = []

        for obj_id, obj in tracker.tracked_objects.items():
            box = as_box(obj["box"])
            missed = tracker.disappeared[obj_id]
            stationary = obj["motionless_count"] >= (stationary_config.threshold or 0)
            changes: tuple[Box, ...] = ()
            scale = self._object_scale(box)
            due_after = MOVING_DUE

            if stationary:
                if missed == 0:
                    self.settled.append((obj["label"], box))
            else:
                box = union(box, as_box(obj["estimate"]))

            if missed > 0:
                due_after = LOST_RECHECK * (1 + missed)
                due = self._age(box, now) >= LOST_RECHECK or (
                    missed <= self.fps and self._any(self.changed, box)
                )
            elif stationary:
                due_after = STILL_DUE
                # those that there's no time for have to get their turn later
                due = check_stationary or (
                    is_short and self._age(box, now) >= confirm_after
                )

                if (motion is None or intersects_any(box, motion)) and self._any(
                    self.due, box
                ):
                    due = True
                    changes = (box,)
            else:
                due = self._age(box, now) >= self.max_delay or self._any(
                    self.changed, box
                )

            if due:
                # the odds of finding something again are best if every try differs
                demands.append(
                    self._object_demand(
                        box,
                        scale,
                        missed % 2 == 1,
                        changes,
                        self._urgency(box, now, due_after),
                    )
                )

                if missed == 0:
                    plan.expected.append((obj["label"], box))
                    plan.objects[obj_id] = box, stationary
            elif missed == 0:
                plan.carried.add(obj_id)

        untracked = [(None, as_box(box)) for box in tracker.untracked_object_boxes]

        for label, box in [*untracked, *hints]:
            urgency = self._urgency(box, now, NEW_DUE)
            demands.append(
                self._object_demand(box, self._object_scale(box), urgency=urgency)
            )
            plan.expected.append((label, box))

        demands = self._merge(demands)
        plan.looks = self._looks(demands)

        if search:
            sources = self._sources(motion, plan.looks, now)

            if self.elastic:
                demands = self._merge(
                    demands
                    + [self._change_demand(box, region_grid, now) for box in sources]
                )
                plan.looks = self._looks(demands)
            else:
                plan.looks += self._square_change_looks(sources, region_grid, now)

        if self.scanned:
            if is_short:
                self._shorten(plan, frames_passed / self.fps)
        else:
            self.scanned = True
            shape = (self.min_region, self.min_region) if self.elastic else None
            startup_looks = [
                Look(as_box(region), shape)
                for region in get_startup_regions(
                    self.frame_shape, self.min_region, region_grid
                )
            ]
            plan.looks += startup_looks
            self.work.usual += len(startup_looks)

        return plan

    def _shorten(self, plan: Plan, elapsed: float) -> None:
        """Keep only the most urgent looks, as many as there is time for.

        Args:
            plan: The plan with all looks
            elapsed: Seconds since the last picture
        """
        # small regions go before large ones, unless those are a lot more overdue
        plan.looks.sort(
            key=lambda look: look.urgency / self._look_cost(look.shape) ** 0.5,
            reverse=True,
        )
        # few pictures are worth more looks each
        left = max(LOOK_TIME, min(MAX_LOOK_TIME, LOOK_SHARE * elapsed))
        count = 0

        for look in plan.looks:
            left -= self._look_cost(look.shape) * self.pace

            if count and left < 0:
                break

            count += 1

        self.leave_out(plan, plan.looks[count:])

    @staticmethod
    def leave_out(plan: Plan, looks: list[Look]) -> set[str]:
        """Do without some of the looks, and expect the objects there to be still there.

        Args:
            plan: The plan, which is changed
            looks: Those of its looks that nobody has time for

        Returns:
            Those objects whose last detection stands because of that
        """
        left_out = {id(look) for look in looks}
        plan.looks = [look for look in plan.looks if id(look) not in left_out]
        regions = [look.region for look in plan.looks]
        plan.expected = [
            (label, box) for label, box in plan.expected if inside_any(box, regions)
        ]

        standing = set()

        for obj_id, (box, stationary) in plan.objects.items():
            if not inside_any(box, regions):
                (standing if stationary else plan.waiting).add(obj_id)

        plan.carried |= standing
        return standing

    def took(self, looks: list[Look], seconds: float) -> None:
        """Take note of how long some looks took."""
        cost = sum(self._look_cost(look.shape) for look in looks)

        if cost:
            pace = seconds / cost
            self.pace = (self.pace + pace) / 2 if self.pace else pace

    def second_looks(
        self, plan: Plan, found: list[tuple[Any, ...]], weak: list[tuple[Any, ...]]
    ) -> list[Look]:
        """Plan another try for objects that the first looks should have found.

        Args:
            plan: The plan whose looks have been run
            found: The detections that passed the camera's filters
            weak: The detections that would have with a higher score

        Returns:
            The regions to run next
        """
        # a model with one input size would get much the same region again
        if not self.elastic:
            return []

        boxes = [(detection[0], as_box(detection[2])) for detection in found]
        pairs = pair_up(plan.expected, boxes)
        missing = [box for i, (_, box) in enumerate(plan.expected) if i not in pairs]

        for label, _, area, *_ in weak:
            box = as_box(area)

            # things that always look a bit like an object aren't worth the effort,
            # and neither are parts of an object that was found
            if self._any(self.changed, box) and not any(
                label == other and _overlap(box, whole) >= PART_OVERLAP
                for other, whole in boxes
            ):
                missing.append(box)

        demands = [
            self._object_demand(box, self._object_scale(box), second=True)
            for box in missing
        ]
        return self._looks(self._merge(demands))

    def observe(self, look: Look, found: list[tuple[Any, ...]], now: float) -> None:
        """Record what a look showed.

        Args:
            look: The region that was run
            found: The detections that are certain enough for a true positive
            now: The frame's time in seconds
        """
        self.work.done += self._look_cost(look.shape)

        height, width = self.frame_shape
        x1, y1, x2, y2 = look.region
        cells = self._cells(
            (
                x1 + EDGE if x1 > 0 else 0,
                y1 + EDGE if y1 > 0 else 0,
                x2 - EDGE if x2 < width else width,
                y2 - EDGE if y2 < height else height,
            )
        )

        if self.view is not None:
            self.seen[cells] = self.view[cells]
            self.seen_at[cells] = now

        news = [
            as_box(detection[2])
            for detection in found
            if not any(
                detection[0] == label
                and intersection_over_union(detection[2], box) >= SAME_OBJECT_IOU
                for label, box in self.settled
            )
        ]

        for box in look.changes:
            if not intersects_any(box, news):
                tries = self.fruitless[self._cells(box)]
                tries += tries < 255

        for box in news:
            self.fruitless[self._cells(box)] = 0

    def _estimate_usual(
        self,
        now: float,
        tracker: Any,
        motion: list[Box] | None,
        search: bool,
        stationary_config: StationaryConfig,
    ) -> None:
        """Keep track of how much would have been run without the planner.

        That is a region for every group of tracked objects that aren't resting,
        and one for every group of motion boxes outside of those.
        """
        elapsed = now - self.estimated_at

        if elapsed < ESTIMATE_INTERVAL:
            return

        frames = self.unestimated_frames
        self.unestimated_frames = 0
        self.estimated_at = now

        # there is nothing to compare with after a gap in the stream
        if elapsed > 5 * ESTIMATE_INTERVAL:
            self.work = Work()
            self.work_rate = self.saved_rate = -1.0
            return

        boxes = [
            obj["estimate" if moving else "box"]
            for obj_id, obj in tracker.tracked_objects.items()
            if (moving := obj["motionless_count"] < (stationary_config.threshold or 0))
            or tracker.disappeared[obj_id] > 0
            or intersects_any(obj["box"], motion or [])
        ] + tracker.untracked_object_boxes
        regions = [
            get_cluster_region(self.frame_shape, self.min_region, cluster, boxes)
            for cluster in get_cluster_candidates(
                self.frame_shape, self.min_region, boxes
            )
        ]
        count = len(regions)

        if search and motion:
            others = [box for box in motion if not inside_any(box, regions)]
            count += len(
                get_cluster_candidates(self.frame_shape, self.min_region, others)
            )

        work, keep = self.work, 0.5 ** (elapsed / WORK_MEMORY)
        work.usual += count * frames
        work.seconds += elapsed

        if work.seconds >= MIN_ESTIMATED_TIME:
            self.work_rate = work.done / work.seconds
            self.saved_rate = max(0.0, work.usual - work.done) / work.seconds

        self.work = Work(work.done * keep, work.usual * keep, work.seconds * keep)

    def _compare(self, frame: np.ndarray, now: float) -> None:
        """Find where the frame differs from what the detector last saw."""
        if now == self.viewed_at:
            return

        self.viewed_at = now
        height, width = self.frame_shape
        previous = self.view
        self.view = cv2.resize(
            frame[:height, :width],
            (self.seen.shape[1], self.seen.shape[0]),
            interpolation=cv2.INTER_AREA,
        )
        _, self.changed = cv2.threshold(
            cv2.absdiff(self.view, self.seen),
            self._change_level(self.view, previous),
            1,
            cv2.THRESH_BINARY,
        )
        self.changed[np.isneginf(self.seen_at)] = 1

        if now - self.forgot_at >= FRUITLESS_MEMORY:
            self.forgot_at = now
            self.fruitless //= 2

        self.due = self.changed

        if self.fruitless.max() >= self.fruitless_after:
            # wait a little longer with every fruitless look
            wait = 0.2 * (self.fruitless.astype(np.float32) - self.fruitless_after + 2)
            wait = np.minimum(wait, self.max_delay) - 0.01
            waiting = (self.fruitless >= self.fruitless_after) & (
                now - self.seen_at < wait
            )
            self.due = np.where(waiting, 0, self.changed).astype(np.uint8)

    @staticmethod
    def _change_level(view: np.ndarray, previous: np.ndarray | None) -> float:
        """How many gray levels of difference are a change in this picture."""
        sample = view[::3, ::3].astype(np.int16)
        low, high = np.percentile(sample, (4, 96))
        level = min(CHANGE_LEVEL, max(MIN_CHANGE_LEVEL, CHANGE_CONTRAST * (high - low)))

        if previous is None:
            return float(level)

        flicker = np.sort(np.abs(sample - previous[::3, ::3]), axis=None)
        noise = CHANGE_NOISE * flicker[: flicker.size // 2].mean()
        return float(max(level, min(MAX_NOISE_LEVEL, noise)))

    def _cells(self, box: Box) -> tuple[slice, slice]:
        """The cells a box touches."""
        rows, cols = self.seen.shape
        y1 = min(max(0, box[1] // self.cell), rows - 1)
        x1 = min(max(0, box[0] // self.cell), cols - 1)
        return (
            slice(y1, max(y1 + 1, min(rows, -(-box[3] // self.cell)))),
            slice(x1, max(x1 + 1, min(cols, -(-box[2] // self.cell)))),
        )

    def _any(self, cells: np.ndarray, box: Box) -> bool:
        """Whether enough cells of a box are set to call it different."""
        patch = cells[self._cells(box)]
        needed = max(MIN_CHANGED_CELLS, MIN_CHANGED_SHARE * patch.size)
        return cv2.countNonZero(patch) >= needed

    def _age(self, box: Box, now: float) -> float:
        """Seconds since all of a box was last looked at."""
        return float(now - self.seen_at[self._cells(box)].min())

    def _urgency(self, box: Box, now: float, due_after: float) -> float:
        """How overdue a look at a box is that is due after some seconds."""
        return min(MAX_AGE, self._age(box, now)) / due_after

    def _change_urgency(self, box: Box, now: float) -> float:
        """How overdue a look at a change is.

        The more looks turned up nothing there, the longer it can wait.
        """
        tries = int(self.fruitless[self._cells(box)].max()) - self.fruitless_after
        return self._urgency(box, now, NEW_DUE * max(1, tries + 2))

    def _patches(self, cells: np.ndarray) -> list[Box]:
        """Find the groups of set cells that are large enough to be something."""
        patches: list[Box] = []
        height, width = self.frame_shape
        # parts that are only a cell or two apart belong to the same thing
        count, _, stats, _ = cv2.connectedComponentsWithStats(
            cv2.dilate(cells, np.ones((3, 3), np.uint8)), connectivity=8
        )

        for x, y, w, h, _ in stats[1:count]:
            if cv2.countNonZero(cells[y : y + h, x : x + w]) < MIN_SOURCE_CELLS:
                continue

            patches.append(
                (
                    int(x + 1) * self.cell if x > 0 else 0,
                    int(y + 1) * self.cell if y > 0 else 0,
                    min(width, int(x + w - 1) * self.cell),
                    min(height, int(y + h - 1) * self.cell),
                )
            )

        return patches

    def _sources(
        self, motion: list[Box] | None, looks: list[Look], now: float
    ) -> list[Box]:
        """Find the changes that no planned look covers.

        Motion boxes only say where to search, since a single one can hold many
        moving objects.
        """
        if motion is None:
            cells = self.due.copy()
        else:
            cells = np.zeros_like(self.due)

            for box in motion:
                area = self._cells(box)
                cells[area] = self.due[area]

        cells[self.masked] = 0

        for look in looks:
            cells[self._cells(look.region)] = 0

        sources = self._patches(cells)

        # still moving but no different from when it was looked at, so only ask
        # again in case the first answer was wrong
        regions = [look.region for look in looks] + sources
        sources += [
            box
            for box in motion or []
            if not intersects_any(box, regions)
            and self._age(box, now) >= self.max_delay
        ]

        # what doesn't fit into this frame has waited longest in the next one
        sources.sort(key=lambda box: self._age(box, now), reverse=True)
        return sources[:MAX_SOURCES]

    @staticmethod
    def _object_scale(box: Box) -> float:
        """The scale at which the model sees an object of this size best."""
        side = max(box[2] - box[0], box[3] - box[1], 1)

        if side < SMALL_OBJECT:
            return min(MAX_ZOOM, SMALL_OBJECT / side)

        return min(1.0, LARGE_OBJECT / side)

    @staticmethod
    def _object_demand(
        area: Box,
        scale: float,
        second: bool = False,
        changes: tuple[Box, ...] = (),
        urgency: float = 1.0,
    ) -> _Demand:
        """Ask for a region around a known object."""
        if second:
            return _Demand(area, SECOND_MARGIN, scale * SECOND_SCALE, changes, urgency)

        return _Demand(area, MARGIN, scale, changes, urgency)

    def _change_demand(
        self, box: Box, region_grid: list[list[dict[str, Any]]], now: float
    ) -> _Demand:
        """Ask for a region around a change, which may be only part of an object."""
        height, width = self.frame_shape
        x1, y1, x2, y2 = get_region_from_grid(
            self.frame_shape, list(box), self.min_region, region_grid
        )

        # a small object needs no full region, unless larger ones are usual here
        if x2 - x1 <= self.min_region:
            half_w = max(MIN_MOTION_SIDE, (box[2] - box[0]) * MOTION_SCALE) / 2
            half_h = max(MIN_MOTION_SIDE, (box[3] - box[1]) * MOTION_SCALE) / 2
            center_x = (box[0] + box[2]) / 2
            center_y = (box[1] + box[3]) / 2
            x1, x2 = int(center_x - half_w), int(center_x + half_w)
            y1, y2 = int(center_y - half_h), int(center_y + half_h)

        # nothing to see beyond the frame, so it isn't worth making things smaller
        area = (max(0, x1), max(0, y1), min(width, x2), min(height, y2))
        side = max(area[2] - area[0], area[3] - area[1], 1)
        zoom = max(1.0, min(MAX_ZOOM, MIN_MOTION_INPUT / side))
        return _Demand(
            area,
            0,
            min(zoom, self.min_region / side),
            (box,),
            self._change_urgency(box, now),
        )

    def _shape(self, demand: _Demand) -> tuple[int, int] | None:
        """The model input a demand needs, or None if it doesn't fit."""
        sides = []

        for low, high, limit in (
            (demand.box[1], demand.box[3], self.frame_shape[0]),
            (demand.box[0], demand.box[2], self.frame_shape[1]),
        ):
            # margin beyond the frame would show nothing
            wanted = min(high - low + 2 * demand.margin / demand.scale, limit)
            steps = np.ceil((wanted * demand.scale - 0.5) / SIDE_STEP)
            side = max(MIN_SIDE, int(steps) * SIDE_STEP)

            if side > self.min_region:
                return None

            sides.append(side)

        return (sides[0], sides[1])

    def _cost(self, demand: _Demand) -> float | None:
        shape = self._shape(demand)
        return None if shape is None else self._look_cost(shape)

    def _look_cost(self, shape: tuple[int, int] | None) -> float:
        """What a look costs, relative to running the model at full size."""
        if shape is None:
            return 1.0

        share = shape[0] * shape[1] / self.min_region**2
        return (LOOK_OVERHEAD + share) / (LOOK_OVERHEAD + 1.0)

    def _merge(self, demands: list[_Demand]) -> list[_Demand]:
        """Join demands wherever one region is cheaper than two."""
        if not self.elastic:
            return demands

        demands = list(demands)
        costs = [self._cost(demand) or 1.0 for demand in demands]

        while len(demands) > 1:
            best: tuple[float, int, int, _Demand, float] | None = None

            for i, a in enumerate(demands):
                for j in range(i + 1, len(demands)):
                    b = demands[j]
                    scale = min(a.scale, b.scale)

                    if scale < MIN_SHARED_SCALE * max(a.scale, b.scale):
                        continue

                    joined = _Demand(
                        union(a.box, b.box),
                        max(a.margin, b.margin),
                        scale,
                        a.changes + b.changes,
                        a.urgency + b.urgency,
                    )
                    cost = self._cost(joined)

                    if cost is None:
                        continue

                    saving = costs[i] + costs[j] - cost

                    if saving >= 0 and (best is None or saving > best[0]):
                        best = (saving, i, j, joined, cost)

            if best is None:
                break

            _, i, j, joined, cost = best
            demands[i], costs[i] = joined, cost
            del demands[j], costs[j]

        return demands

    def _looks(self, demands: list[_Demand]) -> list[Look]:
        if self.elastic:
            return [self._elastic_look(demand) for demand in demands]

        boxes = [demand.box for demand in demands]
        return [
            Look(
                as_box(
                    get_cluster_region(
                        self.frame_shape, self.min_region, cluster, boxes
                    )
                ),
                urgency=sum(demands[i].urgency for i in cluster),
            )
            for cluster in get_cluster_candidates(
                self.frame_shape, self.min_region, boxes
            )
        ]

    def _elastic_look(self, demand: _Demand) -> Look:
        """Place the smallest region that covers a demand."""
        shape = self._shape(demand) or (self.min_region, self.min_region)
        height, width = self.frame_shape
        # chroma is subsampled, so regions start and end on even pixels
        h = round(shape[0] / demand.scale / 2) * 2
        w = round(shape[1] / demand.scale / 2) * 2
        x = (demand.box[0] + demand.box[2] - w) / 2
        y = (demand.box[1] + demand.box[3] - h) / 2
        x1 = int(min(max(0, x), max(0, width - w))) // 2 * 2
        y1 = int(min(max(0, y), max(0, height - h))) // 2 * 2
        return Look((x1, y1, x1 + w, y1 + h), shape, demand.changes, demand.urgency)

    def _square_change_looks(
        self, boxes: list[Box], region_grid: list[list[dict[str, Any]]], now: float
    ) -> list[Look]:
        """Regions around changes for a model with one input size."""
        return [
            Look(
                as_box(
                    get_cluster_region_from_grid(
                        self.frame_shape, self.min_region, cluster, boxes, region_grid
                    )
                ),
                changes=tuple(boxes[i] for i in cluster),
                urgency=sum(self._change_urgency(boxes[i], now) for i in cluster),
            )
            for cluster in get_cluster_candidates(
                self.frame_shape, self.min_region, boxes
            )
        ]
