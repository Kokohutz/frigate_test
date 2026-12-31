import logging
import random
import string
from collections.abc import Collection, Iterator, Mapping, Sequence
from typing import Any, cast

import cv2
import numpy as np
from norfair.drawing.draw_boxes import draw_boxes
from norfair.drawing.drawer import Drawable, Drawer
from norfair.filter import OptimizedKalmanFilter, OptimizedKalmanFilterFactory
from norfair.tracker import Detection, TrackedObject, Tracker
from rich import print
from rich.console import Console
from rich.table import Table

from frigate.camera import PTZMetrics
from frigate.config import CameraConfig
from frigate.ptz.autotrack import PtzMotionEstimator
from frigate.track import Claim, ObjectTracker, Sight, Step
from frigate.track.appearance import get_difference, get_look
from frigate.track.stationary_classifier import (
    StationaryMotionClassifier,
    StationaryThresholds,
    get_stationary_threshold,
)
from frigate.util.image import (
    SharedMemoryFrameManager,
    get_histogram,
    intersection_over_union,
)
from frigate.util.object import average_boxes, median_of_boxes

logger = logging.getLogger(__name__)

# how much a distance to where an object was last seen counts, compared to one to where
# it's expected to be
LAST_SEEN_WEIGHT = 1.3
# after this many seconds without a picture, objects still can't be further away than from
# one frame to the next. After twice that time it's twice as far
USUAL_GAP = 0.5
# for so many seconds after it was found, an object goes on if nobody has looked since
KEPT_UNSEEN = 2.0

# which objects are told apart by what they look like, as they often pass each other
KNOWN_BY_LOOK = {"person"}
# how much it counts that an object looks different, compared to that it's further away
LOOK_WEIGHT = 3.0
# one that is further away than this and looks more different is another one
SURE_DISTANCE = 0.8
OTHER_LOOK = 0.3
# how much of a look remains when the object is seen again
LOOK_KEPT = 0.8

# how far away something is that somebody has followed all the time
CLAIMED_DISTANCE = 0.1


class FrameDetection(Detection):
    """A detection that knows for how many seconds there was no picture before it."""

    gap = 0.0
    fps = 1.0
    # what the object looks like, if that matters
    look: np.ndarray | None = None
    # what somebody knows about it who has seen the pictures in between
    claim: Claim | None = None


# Normalizes distance from estimate relative to object size
# Other ideas:
# - if estimates are inaccurate for first N detections, compare with last_detection (may be fine)
# - could be variable based on time since last_detection
# - include estimated velocity in the distance (car driving by of a parked car)
# - include some visual similarity factor in the distance for occlusions
def distance(detection: np.ndarray, estimate: np.ndarray, reach: float = 1.0) -> float:
    # ultimately, this should try and estimate distance in 3-dimensional space
    # consider change in location, width, and height

    estimate_dim = np.diff(estimate, axis=0).flatten()
    detection_dim = np.diff(detection, axis=0).flatten()

    # Guard against degenerate or non-finite boxes
    if (
        not np.all(np.isfinite(estimate_dim))
        or not np.all(np.isfinite(detection_dim))
        or estimate_dim[0] <= 0
        or estimate_dim[1] <= 0
        or detection_dim[0] <= 0
        or detection_dim[1] <= 0
    ):
        return float("inf")

    # get bottom center positions
    detection_position = np.array(
        [np.average(detection[:, 0]), np.max(detection[:, 1])]
    )
    estimate_position = np.array([np.average(estimate[:, 0]), np.max(estimate[:, 1])])

    distance = (detection_position - estimate_position).astype(float)
    # change in x relative to w
    distance[0] /= estimate_dim[0]
    # change in y relative to h
    distance[1] /= estimate_dim[1]
    # both relative to how much further than usual an object may have moved
    distance /= reach

    # get ratio of widths and heights
    # normalize to 1
    widths = np.sort([estimate_dim[0], detection_dim[0]])
    heights = np.sort([estimate_dim[1], detection_dim[1]])
    width_ratio = widths[1] / widths[0] - 1.0
    height_ratio = heights[1] / heights[0] - 1.0

    # change vector is relative x,y change and w,h ratio
    change = np.append(distance, np.array([width_ratio, height_ratio]))

    # calculate euclidean distance of the change vector
    return float(np.linalg.norm(change))


def frigate_distance(detection: Detection, tracked_object: TrackedObject) -> float:
    claim = getattr(detection, "claim", None)
    object_id = getattr(tracked_object, "object_id", None)

    if claim is not None and object_id is not None:
        if object_id == claim.id:
            return CLAIMED_DISTANCE

        if claim.id is not None or object_id in claim.others:
            return float("inf")

    away = distance_in_picture(detection, tracked_object)
    look = getattr(detection, "look", None)
    known = getattr(tracked_object, "look", None)

    if look is None or known is None:
        return away

    difference = get_difference(look, known)

    if away > SURE_DISTANCE and difference > OTHER_LOOK:
        return float("inf")

    return away + LOOK_WEIGHT * difference


def remember_look(tracked_object: TrackedObject, look: np.ndarray) -> None:
    """Get to know an object that was found, as it looks different from each side."""
    known = getattr(tracked_object, "look", None)

    if known is not None:
        look = LOOK_KEPT * known + (1 - LOOK_KEPT) * look

    setattr(tracked_object, "look", look)


def distance_in_picture(detection: Detection, tracked_object: TrackedObject) -> float:
    if (
        not isinstance(detection, FrameDetection)
        or not detection.gap
        or getattr(tracked_object, "is_carried", False)
    ):
        return distance(detection.points, tracked_object.estimate)

    points, estimate = detection.points, tracked_object.estimate
    last_seen, gap = tracked_object.last_detection.points, detection.gap
    first_sight = None if detection.claim is None else detection.claim.first
    last_sight: Sight | None = getattr(tracked_object, "last_sight", None)

    if first_sight is not None or last_sight is not None:
        # Somebody has seen where one or both of them were in the meantime, so there's
        # less time that nobody knows about
        kalman = tracked_object.filter
        speed = detection.fps * kalman.x[kalman.dim_z :].reshape(-1, 2)
        now = detection.data["frame_time"]
        then = now if first_sight is None else first_sight.time
        gap -= now - then
        estimate = estimate - (now - then) * speed

        if first_sight is not None:
            points = np.array(first_sight.box).reshape(-1, 2)

        if last_sight is not None:
            gap = then - last_sight.time
            last_seen = np.array(last_sight.box).reshape(-1, 2)
            estimate = last_seen + gap * speed

    reach = max(1.0, gap / USUAL_GAP)
    # an estimate for so long can be far off, so an object may also still be close to
    # where it was last seen
    return min(
        distance(points, estimate, reach),
        LAST_SEEN_WEIGHT * distance(points, last_seen, reach),
    )


def skip_frames(kalman: OptimizedKalmanFilter, count: int) -> None:
    """Advance the filter of an object by frames that were left out.

    It expects the object further along then, and is less sure of that.
    """
    for _ in range(count):
        kalman.predict()
        kalman.pos_variance = (
            kalman.pos_variance
            + 2 * kalman.pos_vel_covariance
            + kalman.vel_variance
            + kalman.q_Q
        )
        kalman.pos_vel_covariance = kalman.pos_vel_covariance + kalman.vel_variance
        kalman.vel_variance = kalman.vel_variance + kalman.q_Q


def histogram_distance(
    matched_not_init_trackers: TrackedObject, unmatched_trackers: TrackedObject
) -> float:
    snd_embedding = unmatched_trackers.last_detection.embedding

    if snd_embedding is None:
        for detection in reversed(unmatched_trackers.past_detections):
            if detection.embedding is not None:
                snd_embedding = detection.embedding
                break
        else:
            return 1

    for detection_fst in matched_not_init_trackers.past_detections:
        if detection_fst.embedding is None:
            continue

        distance = 1 - cv2.compareHist(
            snd_embedding, detection_fst.embedding, cv2.HISTCMP_CORREL
        )
        if distance < 0.5:
            return distance
    return 1


class NorfairTracker(ObjectTracker):
    def __init__(
        self,
        config: CameraConfig,
        ptz_metrics: PTZMetrics,
    ):
        self.frame_manager = SharedMemoryFrameManager()
        self.tracked_objects: dict[str, dict[str, Any]] = {}
        self.untracked_object_boxes: list[list[int]] = []
        self.disappeared: dict[str, int] = {}
        self.positions: dict[str, dict[str, Any]] = {}
        self.stationary_box_history: dict[str, list[tuple[int, int, int, int]]] = {}
        self.camera_config = config
        self.detect_config = config.detect
        self.ptz_metrics = ptz_metrics
        self.ptz_motion_estimator: PtzMotionEstimator | None = None
        self.camera_name = config.name
        self.track_id_map: dict[str, str] = {}
        self.stationary_classifier = StationaryMotionClassifier()
        # where objects were in frames that were left out, until somebody takes it, and
        # for how many frames that was known since the last one that wasn't
        self.steps: list[Step] = []
        self.steps_ahead: dict[str, int] = {}

        # Define tracker configurations for static camera
        self.object_type_configs = {
            "car": {
                "filter_factory": OptimizedKalmanFilterFactory(R=3.4, Q=0.03),
                "distance_function": frigate_distance,
                "distance_threshold": 2.5,
            },
            "license_plate": {
                "filter_factory": OptimizedKalmanFilterFactory(R=2.5, Q=0.05),
                "distance_function": frigate_distance,
                "distance_threshold": 3.75,
            },
        }

        # Define autotracking PTZ-specific configurations
        self.ptz_object_type_configs = {
            "person": {
                "filter_factory": OptimizedKalmanFilterFactory(
                    R=4.5,
                    Q=0.25,
                ),
                "distance_function": frigate_distance,
                "distance_threshold": 2,
                "past_detections_length": 5,
                "reid_distance_function": histogram_distance,
                "reid_distance_threshold": 0.5,
                "reid_hit_counter_max": 10,
            },
        }

        # Default tracker configuration
        # use default filter factory with custom values
        # R is the multiplier for the sensor measurement noise matrix, default of 4.0
        # lowering R means that we trust the position of the bounding boxes more
        # testing shows that the prediction was being relied on a bit too much
        self.default_tracker_config = {
            "filter_factory": OptimizedKalmanFilterFactory(R=3.4),
            "distance_function": frigate_distance,
            "distance_threshold": 2.5,
        }

        self.default_ptz_tracker_config = {
            "filter_factory": OptimizedKalmanFilterFactory(R=4, Q=0.2),
            "distance_function": frigate_distance,
            "distance_threshold": 3,
        }

        self.trackers: dict[str, dict[str, Tracker]] = {}
        self.default_tracker: dict[str, Tracker] = {}
        self.tracker_selection: tuple[bool | None, tuple[str, ...]] | None = None
        self.sync_trackers()

        if self.camera_config.onvif.autotracking.enabled:
            self.ptz_motion_estimator = PtzMotionEstimator(
                self.camera_config, self.ptz_metrics
            )

    def _create_tracker(self, obj_type: str, tracker_config: dict[str, Any]) -> Tracker:
        """Helper function to create a tracker with given configuration."""
        tracker_params = {
            "distance_function": tracker_config["distance_function"],
            "distance_threshold": tracker_config["distance_threshold"],
            "initialization_delay": self.detect_config.min_initialized,
            "hit_counter_max": self.detect_config.max_disappeared,
            "filter_factory": tracker_config["filter_factory"],
        }

        # Add reid parameters if max_frames is None
        if (
            self.detect_config.stationary.max_frames.objects.get(
                obj_type, self.detect_config.stationary.max_frames.default
            )
            is None
        ):
            reid_keys = [
                "past_detections_length",
                "reid_distance_function",
                "reid_distance_threshold",
                "reid_hit_counter_max",
            ]
            tracker_params.update(
                {key: tracker_config[key] for key in reid_keys if key in tracker_config}
            )

        return Tracker(**tracker_params)

    def _tracker_selection(self) -> tuple[bool | None, tuple[str, ...]]:
        autotracking = self.camera_config.onvif.autotracking

        if not autotracking.enabled_in_config:
            return (False, ())

        ptz_labels = tuple(
            label
            for label in self.ptz_object_type_configs
            if label in autotracking.track
        )
        return (True, ptz_labels)

    def sync_trackers(self) -> None:
        """Rebuild the trackers when the config that selects them has changed.

        The camera process receives onvif config updates at runtime, so which
        labels use a PTZ tracker can change after startup. Rebuilding drops
        norfair state, so an update that leaves the selection alone is a no-op.
        """
        selection = self._tracker_selection()

        if selection == self.tracker_selection:
            return

        if self.tracker_selection is not None:
            logger.debug(
                "%s: autotracking changed, rebuilding trackers", self.camera_name
            )

        self.tracker_selection = selection
        ptz_enabled, ptz_labels = selection
        self.trackers = {}

        for obj_type, tracker_config in self.object_type_configs.items():
            if obj_type in self.camera_config.objects.track:
                self.trackers.setdefault(obj_type, {})["static"] = self._create_tracker(
                    obj_type, tracker_config
                )

        if ptz_enabled:
            for obj_type, tracker_config in self.ptz_object_type_configs.items():
                if obj_type in ptz_labels:
                    self.trackers.setdefault(obj_type, {})["ptz"] = (
                        self._create_tracker(obj_type, tracker_config)
                    )

        self.default_tracker = {
            "static": Tracker(
                distance_function=frigate_distance,
                distance_threshold=self.default_tracker_config[  # type: ignore[arg-type]
                    "distance_threshold"
                ],
                initialization_delay=self.detect_config.min_initialized,
                hit_counter_max=self.detect_config.max_disappeared,  # type: ignore[arg-type]
                filter_factory=self.default_tracker_config["filter_factory"],  # type: ignore[arg-type]
            ),
            "ptz": Tracker(
                distance_function=frigate_distance,
                distance_threshold=self.default_ptz_tracker_config[
                    "distance_threshold"
                ],  # type: ignore[arg-type]
                initialization_delay=self.detect_config.min_initialized,
                hit_counter_max=self.detect_config.max_disappeared,  # type: ignore[arg-type]
                filter_factory=self.default_ptz_tracker_config["filter_factory"],  # type: ignore[arg-type]
            ),
        }

    def _default_mode(self) -> str:
        """Pick the default tracker from saved config, not the runtime toggle."""
        return (
            "ptz"
            if self.camera_config.onvif.autotracking.enabled_in_config
            else "static"
        )

    def get_tracker(self, object_type: str) -> Tracker:
        """Get the tracker that match_and_update feeds this label's detections to."""
        trackers = self.trackers.get(object_type)

        if trackers is None:
            return self.default_tracker[self._default_mode()]

        # sync_trackers only creates a ptz tracker for labels the config selects
        return trackers["ptz"] if "ptz" in trackers else trackers["static"]

    def register(self, track_id: str, obj: dict[str, Any]) -> None:
        rand_id = "".join(random.choices(string.ascii_lowercase + string.digits, k=6))
        id = f"{obj['frame_time']}-{rand_id}"
        self.track_id_map[track_id] = id
        obj["id"] = id
        obj["start_time"] = obj["frame_time"]
        obj["motionless_count"] = 0
        obj["position_changes"] = 0

        # Get the correct tracker for this object's label
        tracker = self.get_tracker(obj["label"])
        obj_match = next(
            (o for o in tracker.tracked_objects if str(o.global_id) == track_id), None
        )
        claim = getattr(obj_match and obj_match.last_detection, "claim", None)
        way = () if claim is None else claim.way

        if claim is not None and claim.since is not None:
            obj["start_time"] = min(claim.since, obj["frame_time"])

        # if we don't have a match, we have a new object
        obj["score_history"] = (
            [p.data["score"] for p in obj_match.past_detections] if obj_match else []
        )
        self.tracked_objects[id] = obj
        self.disappeared[id] = 0
        if way:
            boxes = [way[0][1]]
        elif obj_match:
            boxes = [p.data["box"] for p in obj_match.past_detections]
        else:
            boxes = [obj["box"]]

        xmins, ymins, xmaxs, ymaxs = zip(*boxes)

        self.positions[id] = {
            "xmins": list(xmins),
            "ymins": list(ymins),
            "xmaxs": list(xmaxs),
            "ymaxs": list(ymaxs),
            "xmin": 0,
            "ymin": 0,
            "xmax": self.detect_config.width,
            "ymax": self.detect_config.height,
        }
        self.stationary_box_history[id] = boxes

        if way:
            # somebody has seen where it was before it was found here
            self._add_step(id, *way[0])

            for time, box in way[1:]:
                self._note_position(id, box, 1)
                self._add_step(id, time, box)

            self._note_position(id, obj["box"], 1)

    def deregister(self, id: str, track_id: str) -> None:
        obj = self.tracked_objects[id]

        del self.tracked_objects[id]
        del self.disappeared[id]
        self.positions.pop(id, None)
        self.stationary_box_history.pop(id, None)
        self.stationary_classifier.forget(id)

        # only manually deregister objects from norfair's list if max_frames is defined
        if (
            self.detect_config.stationary.max_frames.objects.get(
                obj["label"], self.detect_config.stationary.max_frames.default
            )
            is not None
        ):
            tracker = self.get_tracker(obj["label"])
            tracker.tracked_objects = [
                o for o in tracker.tracked_objects if str(o.global_id) != track_id
            ]

        del self.track_id_map[track_id]

    # tracks the current position of the object based on the last N bounding boxes
    # returns False if the object has moved outside its previous position
    def update_position(
        self,
        id: str,
        box: tuple[int, int, int, int],
        stationary: bool,
        thresholds: StationaryThresholds,
        yuv_frame: np.ndarray | None,
    ) -> bool:
        def reset_position(xmin: int, ymin: int, xmax: int, ymax: int) -> None:
            self.positions[id] = {
                "xmins": [xmin],
                "ymins": [ymin],
                "xmaxs": [xmax],
                "ymaxs": [ymax],
                "xmin": xmin,
                "ymin": ymin,
                "xmax": xmax,
                "ymax": ymax,
            }

        xmin, ymin, xmax, ymax = box
        position = self.positions[id]
        self.stationary_box_history[id].append(box)

        if len(self.stationary_box_history[id]) > thresholds.max_stationary_history:
            self.stationary_box_history[id] = self.stationary_box_history[id][
                -thresholds.max_stationary_history :
            ]

        avg_box = average_boxes(self.stationary_box_history[id])
        avg_iou = intersection_over_union(box, avg_box)
        median_box = median_of_boxes(self.stationary_box_history[id])

        # Establish anchor early when stationary and stable
        if stationary and yuv_frame is not None:
            history = self.stationary_box_history[id]
            if id not in self.stationary_classifier.anchor_crops and len(history) >= 5:
                stability_iou = intersection_over_union(avg_box, median_box)
                if stability_iou >= 0.7:
                    self.stationary_classifier.ensure_anchor(
                        id, yuv_frame, cast(tuple[int, int, int, int], median_box)
                    )

        # object has minimal or zero iou
        # assume object is active
        if avg_iou < thresholds.known_active_iou:
            if stationary and yuv_frame is not None:
                if not self.stationary_classifier.evaluate(
                    id, yuv_frame, cast(tuple[int, int, int, int], tuple(box))
                ):
                    reset_position(xmin, ymin, xmax, ymax)
                    return False
            else:
                reset_position(xmin, ymin, xmax, ymax)
                return False

        threshold = (
            thresholds.stationary_check_iou
            if stationary
            else thresholds.active_check_iou
        )

        # object has iou below threshold, check median and optionally crop similarity
        if avg_iou < threshold:
            median_iou = intersection_over_union(
                (
                    position["xmin"],
                    position["ymin"],
                    position["xmax"],
                    position["ymax"],
                ),
                median_box,
            )

            # if the median iou drops below the threshold
            # assume object is no longer stationary
            if median_iou < threshold:
                # If we have a yuv_frame to check before flipping to active, check with classifier if we have YUV frame
                if stationary and yuv_frame is not None:
                    if not self.stationary_classifier.evaluate(
                        id, yuv_frame, cast(tuple[int, int, int, int], tuple(box))
                    ):
                        reset_position(xmin, ymin, xmax, ymax)
                        return False
                else:
                    reset_position(xmin, ymin, xmax, ymax)
                    return False

        # if there are more than 5 and less than 10 entries for the position, add the bounding box
        # and recompute the position box
        if len(position["xmins"]) < 10:
            position["xmins"].append(xmin)
            position["ymins"].append(ymin)
            position["xmaxs"].append(xmax)
            position["ymaxs"].append(ymax)
            # by using percentiles here, we hopefully remove outliers
            position["xmin"] = np.percentile(position["xmins"], 15)
            position["ymin"] = np.percentile(position["ymins"], 15)
            position["xmax"] = np.percentile(position["xmaxs"], 85)
            position["ymax"] = np.percentile(position["ymaxs"], 85)

        return True

    def is_expired(self, id: str) -> bool:
        obj = self.tracked_objects[id]
        # get the max frames for this label type or the default
        max_frames = self.detect_config.stationary.max_frames.objects.get(
            obj["label"], self.detect_config.stationary.max_frames.default
        )

        # if there is no max_frames for this label type, continue
        if max_frames is None:
            return False

        # if the object has exceeded the max_frames setting, deregister
        if (
            obj["motionless_count"] - self.detect_config.stationary.threshold
            > max_frames
        ):
            return True

        return False

    def update(
        self,
        track_id: str,
        obj: dict[str, Any],
        thresholds: StationaryThresholds,
        yuv_frame: np.ndarray | None,
    ) -> None:
        id = self.track_id_map[track_id]
        self.disappeared[id] = 0
        # those that somebody else has told about are counted already
        frames = max(0, self.frames_passed - self.steps_ahead.get(id, 0))

        if self._note_position(
            id, obj["box"], frames, thresholds, yuv_frame
        ) and self.is_expired(id):
            self.deregister(id, track_id)
            return

        self.tracked_objects[id].update(obj)

    def _note_position(
        self,
        id: str,
        box: tuple[int, int, int, int],
        frames: int,
        thresholds: StationaryThresholds | None = None,
        yuv_frame: np.ndarray | None = None,
    ) -> bool:
        """Count for how long an object has been where it is, and how often it moved.

        Args:
            id: The object
            box: Where it is now
            frames: How many frames went by since the last time
            thresholds: What counts as a movement, None to find out by its label
            yuv_frame: The frame, if there is one

        Returns:
            Whether it's still at the same place
        """
        obj = self.tracked_objects[id]
        thresholds = thresholds or get_stationary_threshold(obj["label"])
        stationary = obj["motionless_count"] >= self.detect_config.stationary.threshold

        # update the motionless count if the object has not moved to a new position
        if self.update_position(id, box, stationary, thresholds, yuv_frame):
            obj["motionless_count"] += frames
            return True

        # register the first position change and then only increment if
        # the object was previously stationary
        if obj["position_changes"] == 0 or stationary:
            obj["position_changes"] += 1

        obj["motionless_count"] = 0
        self.stationary_box_history[id] = []
        self.stationary_classifier.on_active(id)
        return False

    def follow(
        self, time: float, boxes: Mapping[str, tuple[int, int, int, int]]
    ) -> None:
        """Note where objects were in a frame that was left out, if somebody knows that.

        Args:
            time: When it was taken
            boxes: Where they were, by their IDs
        """
        for id, box in boxes.items():
            if id in self.tracked_objects:
                self.steps_ahead[id] = self.steps_ahead.get(id, 0) + 1
                self._note_position(id, box, 1)
                self._add_step(id, time, box)

    def _add_step(self, id: str, time: float, box: tuple[int, int, int, int]) -> None:
        obj = self.tracked_objects[id]
        self.steps.append(
            Step(id, time, box, obj["motionless_count"], obj["position_changes"])
        )

    def take_steps(self) -> list[Step]:
        """Get where objects were in frames that were left out, since the last time."""
        steps, self.steps = self.steps, []
        return steps

    def update_frame_times(self, frame_name: str, frame_time: float) -> None:
        # if the object was there in the last frame, assume it's still there
        detections = [
            (
                obj["label"],
                obj["score"],
                obj["box"],
                obj["area"],
                obj["ratio"],
                obj["region"],
            )
            for id, obj in self.tracked_objects.items()
            if self.disappeared[id] == 0
        ]
        self.match_and_update(
            frame_name, frame_time, detections=detections, is_seen=False
        )

    def _all_trackers(self) -> Iterator[Tracker]:
        """The trackers that get detections."""
        for label in self.trackers:
            yield self.get_tracker(label)

        yield self.default_tracker[self._default_mode()]

    def carry(self, places: Mapping[str, Sight], frame_time: float) -> None:
        """Move objects to where they are in the next frame, if somebody knows that.

        They are looked for there then, and what is found there belongs to them, however
        long it's been since the last frame.

        Args:
            places: Where they were seen last, by their IDs
            frame_time: When the next frame was taken
        """
        for tracker in self._all_trackers():
            for track in tracker.tracked_objects:
                id = self.track_id_map.get(str(track.global_id), "")
                sight = places.get(id)

                if sight is None:
                    continue

                x1, y1, x2, y2 = box = tuple(round(side) for side in sight.box)

                if sight.time < frame_time:
                    # it was still there after the last frame, but not until now
                    setattr(track, "last_sight", sight)
                    self.tracked_objects[id]["estimate"] = box
                    continue

                place = np.array(sight.box).reshape(-1, 1)
                last = track.last_detection
                passed = (frame_time - last.data["frame_time"]) * self.detect_config.fps
                speed = (place - np.asarray(last.points).reshape(-1, 1)) / max(
                    1.0, passed
                )
                kalman = track.filter
                # it's as uncertain as ever how the next detection will fit
                skip_frames(kalman, max(0, self.frames_passed - 1))
                kalman.x[: kalman.dim_z] = place - speed
                kalman.x[kalman.dim_z :] = speed
                setattr(track, "is_carried", True)
                self.tracked_objects[id].update(
                    box=box,
                    estimate=box,
                    centroid=(int((x1 + x2) / 2), int((y1 + y2) / 2)),
                    area=(x2 - x1) * (y2 - y1),
                    ratio=(x2 - x1) / max(1, y2 - y1),
                )

    def _update_tracker(
        self,
        tracker: Tracker,
        frame_time: float,
        detections: list[Detection],
        coord_transformations: Any,
        waiting: Collection[str],
    ) -> list[TrackedObject]:
        """Update a tracker with what was detected, and return its objects.

        A tracker counts frames, so it has to know about those that were left out.
        Otherwise objects would seem to jump, and it would take longer to be sure of
        a new one, and to give up on one that is gone.
        """
        skipped = max(0, self.frames_passed - 1)

        for obj in tracker.tracked_objects:
            setattr(obj, "object_id", self.track_id_map.get(str(obj.global_id)))

            if skipped and not getattr(obj, "is_carried", False):
                skip_frames(obj.filter, skipped)

        delay = tracker.initialization_delay
        objects = tracker.update(
            detections=detections,
            # one detection alone must not be enough for a new object
            period=max(1, min(self.frames_passed, delay)),
            coord_transformations=coord_transformations,
        )

        # new ones aren't among those that it returns yet
        for obj in tracker.tracked_objects:
            setattr(obj, "is_carried", False)
            setattr(obj, "last_sight", None)
            found = obj.last_detection

            if (
                not isinstance(found, FrameDetection)
                or found.data["frame_time"] != frame_time
            ):
                continue

            if found.look is not None:
                remember_look(obj, found.look)

            if (
                obj.is_initializing
                and found.claim is not None
                and found.claim.since is not None
            ):
                # unless somebody else has followed it for long enough
                obj.hit(found, period=delay)
                objects.append(obj)

        for obj in objects if skipped or waiting else []:
            if obj.last_detection.data["frame_time"] == frame_time:
                continue

            if self.track_id_map.get(str(obj.global_id)) not in waiting:
                obj.hit_counter -= skipped
            elif skipped:
                obj.hit_counter += 1
            elif frame_time - obj.last_detection.data["frame_time"] <= KEPT_UNSEEN:
                # one that was found just now has little to live on
                obj.hit_counter = max(obj.hit_counter, 1)

        return objects

    def _expect(
        self, id: str, frame_time: float, estimate: tuple[int, int, int, int]
    ) -> None:
        """Move an object that there was no time to look at to where it should be."""
        obj = self.tracked_objects[id]
        obj["frame_time"] = frame_time
        obj["is_waiting"] = True
        x1, y1, x2, y2 = estimate

        if x1 < x2 and y1 < y2:
            obj["box"] = obj["estimate"] = estimate
            obj["centroid"] = (int((x1 + x2) / 2), int((y1 + y2) / 2))
            obj["area"] = (x2 - x1) * (y2 - y1)
            obj["ratio"] = (x2 - x1) / (y2 - y1)

    def match_and_update(
        self,
        frame_name: str,
        frame_time: float,
        detections: list[tuple[Any, Any, Any, Any, Any, Any]],
        waiting: Collection[str] = (),
        is_seen: bool = True,
        claims: Mapping[tuple[int, int, int, int], Claim] | None = None,
    ) -> None:
        """Find out which of the objects were detected in a frame.

        Args:
            frame_name: The frame
            frame_time: When it was taken
            detections: What was found in it
            waiting: The objects that there was no time to look at
            is_seen: Whether somebody has really looked, or objects that stand still are
                only assumed to be there
            claims: What somebody who has seen the pictures in between knows about the
                detections, by their boxes
        """
        # Group detections by object type
        detections_by_type: dict[str, list[Detection]] = {}
        yuv_frame: np.ndarray | None = None

        if (
            self.camera_config.onvif.autotracking.enabled
            or self.detect_config.stationary.classifier
            or (is_seen and any(d[0] in KNOWN_BY_LOOK for d in detections))
        ):
            yuv_frame = self.frame_manager.get(
                frame_name, self.camera_config.frame_shape_yuv
            )
        for obj in detections:
            label = obj[0]
            if label not in detections_by_type:
                detections_by_type[label] = []

            # centroid is used for other things downstream
            centroid_x = int((obj[2][0] + obj[2][2]) / 2.0)
            centroid_y = int((obj[2][1] + obj[2][3]) / 2.0)

            # track based on top,left and bottom,right corners instead of centroid
            points = np.array([[obj[2][0], obj[2][1]], [obj[2][2], obj[2][3]]])

            embedding = None
            if self.camera_config.onvif.autotracking.enabled and yuv_frame is not None:
                embedding = get_histogram(
                    yuv_frame, obj[2][0], obj[2][1], obj[2][2], obj[2][3]
                )

            detection = FrameDetection(
                points=points,
                label=label,
                # TODO: stationary objects won't have embeddings
                embedding=embedding,
                data={
                    "label": label,
                    "score": obj[1],
                    "box": obj[2],
                    "area": obj[3],
                    "ratio": obj[4],
                    "region": obj[5],
                    "frame_time": frame_time,
                    "centroid": (centroid_x, centroid_y),
                },
            )

            if self.frames_passed > 1:
                detection.gap = self.frames_passed / self.detect_config.fps
                detection.fps = self.detect_config.fps

            if claims is not None:
                detection.claim = claims.get(tuple(obj[2]))

            if is_seen and label in KNOWN_BY_LOOK and yuv_frame is not None:
                detection.look = get_look(yuv_frame, obj[2])

            detections_by_type[label].append(detection)

        coord_transformations = None

        if self.camera_config.onvif.autotracking.enabled:
            # we must have been enabled by mqtt, so set up the estimator
            if not self.ptz_motion_estimator:
                self.ptz_motion_estimator = PtzMotionEstimator(
                    self.camera_config, self.ptz_metrics
                )

            coord_transformations = self.ptz_motion_estimator.motion_estimator(
                detections, frame_name, frame_time, self.camera_name
            )

        # Update all configured trackers
        all_tracked_objects = []
        for label in self.trackers:
            all_tracked_objects.extend(
                self._update_tracker(
                    self.get_tracker(label),
                    frame_time,
                    detections_by_type.get(label, []),
                    coord_transformations,
                    waiting,
                )
            )

        # Collect detections for objects without specific trackers
        default_detections = []
        for label, dets in detections_by_type.items():
            if label not in self.trackers:
                default_detections.extend(dets)

        # Update default tracker with untracked detections
        all_tracked_objects.extend(
            self._update_tracker(
                self.default_tracker[self._default_mode()],
                frame_time,
                default_detections,
                coord_transformations,
                waiting,
            )
        )

        # update or create new tracks
        active_ids = []
        for t in all_tracked_objects:
            estimate = tuple(t.estimate.flatten().astype(int).tolist())
            # keep the estimate within the bounds of the image
            estimate = (
                max(0, estimate[0]),
                max(0, estimate[1]),
                min(self.detect_config.width - 1, estimate[2]),  # type: ignore[operator]
                min(self.detect_config.height - 1, estimate[3]),  # type: ignore[operator]
            )
            new_obj = {
                **t.last_detection.data,
                "estimate": estimate,
                "estimate_velocity": t.estimate_velocity,
                # whether there was no time to look at it, so this is only expected
                "is_waiting": False,
            }
            active_ids.append(str(t.global_id))
            if str(t.global_id) not in self.track_id_map:
                self.register(str(t.global_id), new_obj)
            # if there wasn't a detection in this frame, increment disappeared
            elif t.last_detection.data["frame_time"] != frame_time:
                id = self.track_id_map[str(t.global_id)]

                if id in waiting:
                    self._expect(id, frame_time, estimate)
                    continue

                self.tracked_objects[id]["is_waiting"] = False
                self.disappeared[id] += 1
                # sometimes the estimate gets way off
                # only update if the upper left corner is actually upper left
                if estimate[0] < estimate[2] and estimate[1] < estimate[3]:
                    self.tracked_objects[id]["estimate"] = new_obj["estimate"]
            # else update it
            else:
                thresholds = get_stationary_threshold(new_obj["label"])
                self.update(
                    str(t.global_id),
                    new_obj,
                    thresholds,
                    yuv_frame if thresholds.motion_classifier_enabled else None,
                )

        # clear expired tracks
        expired_ids = [k for k in self.track_id_map.keys() if k not in active_ids]
        for e_id in expired_ids:
            self.deregister(self.track_id_map[e_id], e_id)

        # frames that were left out at first may still come one by one
        self.steps_ahead = {
            id: count - self.frames_passed
            for id, count in self.steps_ahead.items()
            if count > self.frames_passed
        }

        # update list of object boxes that don't have a tracked object yet
        tracked_object_boxes = {
            tuple(obj["box"]) for obj in self.tracked_objects.values()
        }
        self.untracked_object_boxes = [
            o[2] for o in detections if tuple(o[2]) not in tracked_object_boxes
        ]

    def print_objects_as_table(self, tracked_objects: Sequence) -> None:
        """Used for helping in debugging"""
        print()
        console = Console()
        table = Table(show_header=True, header_style="bold magenta")
        table.add_column("Id", style="yellow", justify="center")
        table.add_column("Age", justify="right")
        table.add_column("Hit Counter", justify="right")
        table.add_column("Last distance", justify="right")
        table.add_column("Init Id", justify="center")
        for obj in tracked_objects:
            table.add_row(
                str(obj.id),
                str(obj.age),
                str(obj.hit_counter),
                f"{obj.last_distance:.4f}" if obj.last_distance is not None else "N/A",
                str(obj.initializing_id),
            )
        console.print(table)

    def debug_draw(self, frame: np.ndarray, frame_time: float) -> None:
        # Collect all tracked objects from each tracker
        all_tracked_objects: list[TrackedObject] = []

        # print a table to the console with norfair tracked object info
        if False:
            if len(self.trackers["license_plate"]["static"].tracked_objects) > 0:  # type: ignore[unreachable]
                self.print_objects_as_table(
                    self.trackers["license_plate"]["static"].tracked_objects
                )

        # Get tracked objects from type-specific trackers
        for object_trackers in self.trackers.values():
            for tracker in object_trackers.values():
                all_tracked_objects.extend(tracker.tracked_objects)

        # Get tracked objects from default trackers
        for tracker in self.default_tracker.values():
            all_tracked_objects.extend(tracker.tracked_objects)

        active_detections = [
            Drawable(id=obj.id, points=obj.last_detection.points, label=obj.label)
            for obj in all_tracked_objects
            if obj.last_detection.data["frame_time"] == frame_time
        ]
        missing_detections = [
            Drawable(id=obj.id, points=obj.last_detection.points, label=obj.label)
            for obj in all_tracked_objects
            if obj.last_detection.data["frame_time"] != frame_time
        ]
        # draw the estimated bounding box
        draw_boxes(frame, all_tracked_objects, color="green", draw_ids=True)
        # draw the detections that were detected in the current frame
        draw_boxes(frame, active_detections, color="blue", draw_ids=True)  # type: ignore[arg-type]
        # draw the detections that are missing in the current frame
        draw_boxes(frame, missing_detections, color="red", draw_ids=True)  # type: ignore[arg-type]

        # draw the distance calculation for the last detection
        # estimate vs detection
        for obj in all_tracked_objects:
            ld = obj.last_detection
            # bottom right
            text_anchor = (
                ld.points[1, 0],  # type: ignore[index]
                ld.points[1, 1],  # type: ignore[index]
            )
            frame = Drawer.text(
                frame,
                f"{obj.id}: {str(obj.last_distance)}",
                position=text_anchor,
                size=None,
                color=(255, 0, 0),
                thickness=None,
            )

        if False:
            # draw the current formatted time on the frame
            from datetime import datetime  # type: ignore[unreachable]

            formatted_time = datetime.fromtimestamp(frame_time).strftime(
                "%m/%d/%Y %I:%M:%S %p"
            )

            frame = Drawer.text(
                frame,
                formatted_time,
                position=(10, 50),
                size=1.5,
                color=(255, 255, 255),
                thickness=None,
            )
