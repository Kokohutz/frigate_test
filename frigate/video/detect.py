"""Manages camera object detection processes."""

import logging
import queue
import random
import time
from datetime import UTC, datetime, timedelta
from functools import partial
from multiprocessing import Queue
from multiprocessing.synchronize import Event as MpEvent
from typing import Any

import cv2
import numpy as np

from frigate.browser_detection.help import DeviceHelp
from frigate.camera import CameraMetrics, PTZMetrics
from frigate.camera.resting import RestNotes, StandingThings
from frigate.comms.inter_process import InterProcessRequestor
from frigate.config import CameraConfig, DetectConfig, LoggerConfig, ModelConfig
from frigate.config.camera.camera import CameraTypeEnum
from frigate.config.camera.updater import (
    CameraConfigUpdateEnum,
    CameraConfigUpdateSubscriber,
)
from frigate.const import (
    PROCESS_PRIORITY_HIGH,
    REQUEST_REGION_GRID,
)
from frigate.motion import MotionDetector
from frigate.object_detection.base import RemoteObjectDetector
from frigate.ptz.autotrack import ptz_moving_at_frame_time
from frigate.track import ObjectTracker, Step
from frigate.track.tracked_object import TrackedObjectAttribute
from frigate.util.builtin import EventsPerSecond
from frigate.util.image import (
    FrameManager,
    SharedMemoryFrameManager,
    calculate_region,
    draw_box_with_label,
)
from frigate.util.object import (
    create_region_input,
    create_tensor_input,
    get_cluster_candidates,
    get_cluster_region,
    get_cluster_region_from_grid,
    get_min_region_size,
    get_startup_regions,
    inside_any,
    intersects_any,
    is_certain,
    is_object_filtered,
    reduce_detections,
)
from frigate.util.process import FrigateProcess
from frigate.util.time import get_tomorrow_at_time
from frigate.video.region_planner import Look, RegionPlanner

logger = logging.getLogger(__name__)

# frames that are older than this many seconds come from while a camera rested, and
# seconds to wait for the tracked object processor when it isn't done with those
CATCH_UP_AGE = 0.5
CATCH_UP_PATIENCE = 1.0

# seconds to wait for a frame until hearing whether a device still follows everything
COVERED_WAIT = 0.25

# how much to remember of what devices tell while nobody has time for it
MAX_STEPS = 2000


class CameraTracker(FrigateProcess):
    def __init__(
        self,
        config: CameraConfig,
        model_config: ModelConfig,
        labelmap: dict[int, str],
        detection_queue: Queue,
        detected_objects_queue,
        camera_metrics: CameraMetrics,
        ptz_metrics: PTZMetrics,
        region_grid: list[list[dict[str, Any]]],
        stop_event: MpEvent,
        log_config: LoggerConfig | None = None,
        device_models: dict[str, set[str]] | None = None,
        only_devices: bool = False,
    ) -> None:
        super().__init__(
            stop_event,
            PROCESS_PRIORITY_HIGH,
            name=f"frigate.process:{config.name}",
            daemon=True,
        )
        self.config = config
        self.model_config = model_config
        self.labelmap = labelmap
        self.detection_queue = detection_queue
        self.detected_objects_queue = detected_objects_queue
        self.camera_metrics = camera_metrics
        self.ptz_metrics = ptz_metrics
        self.region_grid = region_grid
        self.log_config = log_config
        self.device_models = device_models
        self.only_devices = only_devices

    def run(self) -> None:
        self.pre_run_setup(self.log_config)

        # only needed here, the main process does without these
        from frigate.motion.improved_motion import ImprovedMotionDetector
        from frigate.track.norfair_tracker import NorfairTracker

        frame_queue = self.camera_metrics.frame_queue
        frame_shape = self.config.frame_shape

        motion_detector = ImprovedMotionDetector(
            frame_shape,
            self.config.motion,
            self.config.detect.fps,
            name=self.config.name,
            ptz_metrics=self.ptz_metrics,
            autotracking_enabled=self.config.onvif.autotracking.enabled,
        )
        object_detector = RemoteObjectDetector(
            self.config.name,
            self.labelmap,
            self.detection_queue,
            self.model_config,
            self.stop_event,
        )

        object_tracker = NorfairTracker(self.config, self.ptz_metrics)

        frame_manager = SharedMemoryFrameManager()

        # create communication for region grid updates
        requestor = InterProcessRequestor()

        devices = None

        if self.device_models is not None:
            devices = DeviceHelp(
                self.config.name,
                self.config,
                self.model_config,
                self.device_models,
                self.only_devices,
            )

        process_frames(
            requestor,
            frame_queue,
            frame_shape,
            self.model_config,
            self.config,
            frame_manager,
            motion_detector,
            object_detector,
            object_tracker,
            self.detected_objects_queue,
            self.camera_metrics,
            self.stop_event,
            self.ptz_metrics,
            self.region_grid,
            devices=devices,
            notes=RestNotes.open(frame_manager, self.config.name),
        )

        # empty the frame queue
        logger.info(f"{self.config.name}: emptying frame queue")
        while not frame_queue.empty():
            (frame_name, _) = frame_queue.get(False)
            frame_manager.delete(frame_name)

        logger.info(f"{self.config.name}: exiting subprocess")


def detect(
    detect_config: DetectConfig,
    object_detector,
    frame,
    model_config: ModelConfig,
    regions: list[tuple[int, int, int, int]],
    objects_to_track,
    object_filters,
    input_shapes: list[tuple[int, int]] | None = None,
    weak: list[tuple[Any, ...]] | None = None,
    devices: DeviceHelp | None = None,
) -> list[list[tuple[Any, ...]] | None]:
    """Run detection on regions of a frame.

    Args:
        input_shapes: Height and width to scale each region to, for detectors that
            accept any input size. Without them the regions have to be square
        weak: Collects the detections that were only dropped for their score
        devices: The devices that show the UI, which may do some of it instead

    Returns:
        The detections in each region, or None where nobody has looked
    """
    if devices is not None and devices.is_nobody_there:
        # not even worth to cut out the pictures
        if regions:
            devices.skip()

        return [None for _ in regions]

    if input_shapes is None:
        pictures = [
            create_tensor_input(frame, model_config, region) for region in regions
        ]
        detect_here = object_detector.detect
    else:
        pictures = [
            create_region_input(frame, region, input_shape)
            for region, input_shape in zip(regions, input_shapes)
        ]
        detect_here = partial(object_detector.detect, elastic=True)

    if devices is None:
        found = [detect_here(picture) for picture in pictures]
    else:
        found = devices.detect(pictures, regions, detect_here)

    return [
        None
        if region_detections is None
        else convert_detections(
            detect_config,
            region,
            region_detections,
            objects_to_track,
            object_filters,
            weak,
        )
        for region, region_detections in zip(regions, found)
    ]


def convert_detections(
    detect_config: DetectConfig,
    region: tuple[int, int, int, int],
    region_detections: list[tuple[Any, ...]],
    objects_to_track,
    object_filters,
    weak: list[tuple[Any, ...]] | None = None,
) -> list[tuple[Any, ...]]:
    """Find out where detections in a region are in the frame, and filter them."""
    detections: list[tuple[Any, ...]] = []
    region_width = region[2] - region[0]
    region_height = region[3] - region[1]

    for d in region_detections:
        box = d[2]
        x_min = int(max(0, (box[1] * region_width) + region[0]))
        y_min = int(max(0, (box[0] * region_height) + region[1]))
        x_max = int(min(detect_config.width - 1, (box[3] * region_width) + region[0]))
        y_max = int(min(detect_config.height - 1, (box[2] * region_height) + region[1]))

        # ignore objects that were detected outside the frame
        if (x_min >= detect_config.width - 1) or (y_min >= detect_config.height - 1):
            continue

        width = x_max - x_min
        height = y_max - y_min
        area = width * height
        ratio = width / max(1, height)
        det = (d[0], d[1], (x_min, y_min, x_max, y_max), area, ratio, region)
        # apply object filters
        if is_object_filtered(det, objects_to_track, object_filters):
            if weak is not None and not is_object_filtered(
                (det[0], 1.0, *det[2:]), objects_to_track, object_filters
            ):
                weak.append(det)
            continue
        detections.append(det)
    return detections


def detect_where_needed(
    planner: RegionPlanner,
    frame: np.ndarray,
    frame_name: str,
    frame_time: float,
    motion_boxes: list[tuple[int, int, int, int]] | None,
    search: bool,
    camera_config: CameraConfig,
    model_config: ModelConfig,
    object_detector: RemoteObjectDetector,
    object_tracker: ObjectTracker,
    region_grid: list[list[dict[str, Any]]],
    all_attributes: list[str],
    devices: DeviceHelp | None = None,
    frames_passed: int = 1,
    is_short: bool = False,
) -> tuple[list[tuple[int, int, int, int]], list[tuple[Any, ...]]]:
    """Run detection only where it can tell something new, and update the tracker.

    Args:
        planner: The camera's region planner
        frame: The I420 frame
        frame_name: The frame's name in the frame manager
        frame_time: The frame's time
        motion_boxes: Motion in the frame, None while motion detection is still
            learning the scene
        search: Whether to search for new objects
        camera_config: The camera's config
        model_config: The model the camera runs on
        object_detector: The detector to run regions on
        object_tracker: The camera's tracker, which is updated
        region_grid: The camera's learned region sizes
        all_attributes: Labels that belong to an object rather than being one
        devices: The devices that show the UI, which may help
        frames_passed: How many frames went by since the last one
        is_short: Whether there's too little time to look everywhere

    Returns:
        The regions that were run and every detection in the frame
    """
    hints: list[tuple[str, tuple[int, int, int, int]]] = []

    if devices is not None:
        hints = devices.where_to_look(object_tracker.tracked_objects.values())

    plan = planner.plan(
        frame,
        frame_time,
        object_tracker,
        motion_boxes,
        search,
        camera_config.detect.stationary,
        region_grid,
        hints,
        frames_passed,
        is_short,
    )

    def last_detections(ids: set[str]) -> list[tuple[Any, ...]]:
        return [
            (
                obj["label"],
                obj["score"],
                obj["box"],
                obj["area"],
                obj["ratio"],
                obj["region"],
            )
            for obj_id, obj in object_tracker.tracked_objects.items()
            if obj_id in ids
        ]

    # nothing changed for these, so their last detection still stands
    detections = last_detections(plan.carried)
    weak: list[tuple[Any, ...]] = []
    found: list[tuple[Any, ...]] = []

    def run(looks: list[Look]) -> list[Look]:
        """Run looks, and return those that nobody has answered."""
        # only elastic models get a look in its own size
        shapes = [look.shape for look in looks if look.shape is not None]
        began = time.monotonic()
        results = detect(
            camera_config.detect,
            object_detector,
            frame,
            model_config,
            [look.region for look in looks],
            camera_config.objects.track,
            camera_config.objects.filters,
            shapes or None,
            weak,
            devices,
        )
        unanswered = [look for look, result in zip(looks, results) if result is None]

        if len(unanswered) < len(looks):
            planner.took(looks, time.monotonic() - began)

        for look, look_detections in zip(looks, results):
            if look_detections is None:
                continue

            # leaves look a bit like something every now and then
            certain = [
                detection
                for detection in look_detections
                if is_certain(detection, camera_config.objects.filters)
            ]
            planner.observe(look, certain, frame_time)
            detections.extend(look_detections)
            found.extend(look_detections)

        return unanswered

    unanswered = run(plan.looks)

    if unanswered:
        standing = planner.leave_out(plan, unanswered)

        if devices is not None and devices.has_given_up:
            # nobody knows whether they are still there
            plan.waiting.clear()
        else:
            detections += last_detections(standing)

    second_looks = planner.second_looks(plan, detections, weak)
    unanswered = run(second_looks)
    second_looks = [
        look for look in second_looks if not any(look is other for other in unanswered)
    ]

    missed = (
        devices.missed(detections, object_tracker.tracked_objects)
        if devices is not None
        else []
    )
    detections += missed

    consolidated_detections = reduce_detections(planner.frame_shape, detections)

    if model_config.elastic:
        # snapshots and descriptions crop to an object's region, so give them the
        # surroundings a fixed size region would have had
        consolidated_detections = [
            (
                *d[:5],
                calculate_region(planner.frame_shape, *d[2], planner.min_region, 1.35),
            )
            for d in consolidated_detections
        ]

    tracked_detections = [
        d for d in consolidated_detections if d[0] not in all_attributes
    ]
    object_tracker.match_and_update(
        frame_name,
        frame_time,
        tracked_detections,
        plan.waiting,
        claims=devices.claims(tracked_detections) if devices is not None else None,
    )

    if devices is not None:
        devices.mark(object_tracker.tracked_objects.values(), found, missed)

    return [look.region for look in plan.looks + second_looks], consolidated_detections


def process_frames(
    requestor: InterProcessRequestor,
    frame_queue: Queue,
    frame_shape: tuple[int, int],
    model_config: ModelConfig,
    camera_config: CameraConfig,
    frame_manager: FrameManager,
    motion_detector: MotionDetector,
    object_detector: RemoteObjectDetector,
    object_tracker: ObjectTracker,
    detected_objects_queue: Queue,
    camera_metrics: CameraMetrics,
    stop_event: MpEvent,
    ptz_metrics: PTZMetrics,
    region_grid: list[list[dict[str, Any]]],
    exit_on_empty: bool = False,
    devices: DeviceHelp | None = None,
    notes: RestNotes | None = None,
):
    # cameras share one dispatcher, so stagger the daily grid rebuilds
    region_update_offset = timedelta(seconds=random.randrange(3600))
    next_region_update = get_tomorrow_at_time(2) + region_update_offset
    config_subscriber = CameraConfigUpdateSubscriber(
        None,
        {camera_config.name: camera_config},
        [
            CameraConfigUpdateEnum.autotracking,
            CameraConfigUpdateEnum.detect,
            CameraConfigUpdateEnum.enabled,
            CameraConfigUpdateEnum.motion,
            CameraConfigUpdateEnum.motion_trial,
            CameraConfigUpdateEnum.objects,
            CameraConfigUpdateEnum.onvif,
        ],
    )

    fps_tracker = EventsPerSecond()
    fps_tracker.start()
    dropped_eps = EventsPerSecond()
    dropped_eps.start()

    startup_scan = True
    stationary_frame_counter = 0
    camera_enabled = True
    last_frame_time = 0.0

    region_min_size = get_min_region_size(model_config)
    planner: RegionPlanner | None = None
    # whether the planner decides where to look, or only learns what is news
    is_planned = False
    standing = StandingThings()
    # where objects were in frames that were left out, until it could be handed on
    steps: list[Step] = []

    attributes_map = model_config.attributes_map
    all_attributes = model_config.all_attributes

    # remove license_plate from attributes if this camera is a dedicated LPR cam
    if camera_config.type == CameraTypeEnum.lpr:
        attributes_map = {
            label: [attr for attr in attributes if attr != "license_plate"]
            for label, attributes in model_config.attributes_map.items()
        }
        all_attributes = [
            attr for attr in model_config.all_attributes if attr != "license_plate"
        ]

    while not stop_event.is_set():
        updated_configs = config_subscriber.check_for_updates()

        camera_metrics.dropped_fps.value = dropped_eps.eps()
        saver = planner if is_planned else None
        camera_metrics.detection_work.value = saver.work_rate if saver else -1.0
        camera_metrics.detection_work_saved.value = saver.saved_rate if saver else -1.0

        if "enabled" in updated_configs:
            prev_enabled = camera_enabled
            camera_enabled = camera_config.enabled

        if "motion" in updated_configs or "motion_trial" in updated_configs:
            motion_detector.config = camera_config.motion
            motion_detector.update_mask()

            if planner is not None:
                planner.set_motion_mask(camera_config.motion.rasterized_mask)

        if "autotracking" in updated_configs or "onvif" in updated_configs:
            motion_detector.autotracking_enabled = (
                camera_config.onvif.autotracking.enabled
            )
            object_tracker.sync_trackers()

        if (
            not camera_enabled
            and prev_enabled != camera_enabled
            and camera_metrics.frame_queue.empty()
        ):
            logger.debug(
                f"Camera {camera_config.name} disabled, clearing tracked objects"
            )
            prev_enabled = camera_enabled

            # Clear norfair's dictionaries
            object_tracker.tracked_objects.clear()
            object_tracker.disappeared.clear()
            object_tracker.stationary_box_history.clear()
            object_tracker.positions.clear()
            object_tracker.track_id_map.clear()

            if devices is not None:
                devices.library.objects.clear()

            # Clear internal norfair states
            for trackers_by_type in object_tracker.trackers.values():
                for tracker in trackers_by_type.values():
                    tracker.tracked_objects = []
            for tracker in object_tracker.default_tracker.values():
                tracker.tracked_objects = []

        if not camera_enabled:
            planner = None

            if notes is not None:
                notes.is_covered = 0

            time.sleep(0.1)
            continue

        if datetime.now().astimezone(UTC) > next_region_update:
            updated_grid = requestor.send_data(REQUEST_REGION_GRID, camera_config.name)

            # A failed request replies empty, so keep the current grid
            if updated_grid:
                region_grid = updated_grid

            next_region_update = get_tomorrow_at_time(2) + region_update_offset

        try:
            if exit_on_empty:
                frame_name, frame_time = frame_queue.get(False)
            else:
                is_covered = notes is not None and bool(notes.is_covered)
                frame_name, frame_time = frame_queue.get(
                    True, COVERED_WAIT if is_covered else 1
                )
        except queue.Empty:
            if exit_on_empty:
                logger.info("Exiting track_objects...")
                break

            if devices is not None and notes is not None:
                devices.listen(notes)
                devices.follow(object_tracker, notes)
                steps = [*steps, *object_tracker.take_steps()][-MAX_STEPS:]

                # so that it doesn't take until the next complete picture to know that
                # somebody has got to a zone. If there's no room, that one tells it, too
                if steps:
                    try:
                        detected_objects_queue.put_nowait(
                            (
                                camera_config.name,
                                None,
                                steps[-1].time,
                                {},
                                [],
                                [],
                                steps,
                            )
                        )
                        steps = []
                    except queue.Full:
                        pass

            continue

        camera_metrics.detection_frame.value = frame_time
        ptz_metrics.frame_time.value = frame_time

        frame = frame_manager.get(frame_name, (frame_shape[0] * 3 // 2, frame_shape[1]))

        if frame is None:
            logger.debug(
                f"{camera_config.name}: frame {frame_time} is not in memory store."
            )
            continue

        # a resting camera only shows its complete pictures, to be told whether there
        # is anything new in them, and one that is short of time shows what it can.
        # Each picture stands for all those that were left out
        is_resting = notes is not None and frame_time == notes.looked_at
        is_short = notes is not None and bool(notes.is_short)
        frames_passed = 1

        if last_frame_time and (is_resting or is_short):
            fps = camera_config.detect.fps
            passed = round((frame_time - last_frame_time) * fps)
            frames_passed = max(1, min(10 * fps, passed))

        # look for motion if enabled
        motion_boxes = motion_detector.detect(frame, frames_passed)

        regions = []
        consolidated_detections = []
        cpu_saver = camera_config.detect.cpu_saver

        # what the planner remembers is only valid while it sees every frame
        if not camera_config.detect.enabled or not (
            cpu_saver.enabled or (cpu_saver.rest and notes is not None)
        ):
            planner = None
        elif planner is None or is_planned != bool(cpu_saver.enabled):
            is_planned = bool(cpu_saver.enabled)
            planner = RegionPlanner(
                frame_shape,
                region_min_size,
                camera_config.detect.fps,
                cpu_saver.max_delay,
                model_config.elastic,
            )
            planner.set_motion_mask(camera_config.motion.rasterized_mask)
        else:
            planner.max_delay = cpu_saver.max_delay

        if notes is not None:
            if camera_config.motion.enabled and motion_detector.is_calibrating():
                has_news = True
            elif devices is not None and devices.is_nobody_there:
                # Then it's of no use to decode everything. That something moves can be
                # seen in the complete pictures, too
                has_news = False
            elif planner is not None:
                has_news = planner.has_news(frame, frame_time, motion_boxes)
            else:
                has_news = len(motion_boxes) > 0

            if devices is not None:
                has_news = devices.settle(
                    has_news, frame, frame_time, notes, stop_event
                )

            if has_news:
                notes.busy_at = notes.moving_at = frame_time

                if is_resting:
                    # everything that led to this comes next, and then this again
                    notes.news_at = frame_time
                    continue

        last_frame_time = frame_time
        object_tracker.frames_passed = frames_passed

        if devices is not None:
            devices.start_frame(frame_time)
            devices.follow(object_tracker)
            object_tracker.carry(
                devices.places(object_tracker.tracked_objects), frame_time
            )

        # if detection is disabled
        if not camera_config.detect.enabled:
            object_tracker.match_and_update(frame_name, frame_time, [])
        elif planner is not None and is_planned:
            regions, consolidated_detections = detect_where_needed(
                planner,
                frame,
                frame_name,
                frame_time,
                None if motion_detector.is_calibrating() else motion_boxes,
                # the ptz timestamps are only maintained while autotracking is on
                camera_config.motion.enabled
                and not (
                    camera_config.onvif.autotracking.enabled
                    and ptz_moving_at_frame_time(
                        frame_time,
                        ptz_metrics.start_time.value,
                        ptz_metrics.stop_time.value,
                    )
                ),
                camera_config,
                model_config,
                object_detector,
                object_tracker,
                region_grid,
                all_attributes,
                devices,
                frames_passed,
                is_short,
            )
            startup_scan = False
        else:
            # get stationary object ids
            # check every Nth frame for stationary objects, counting those left out
            # disappeared objects are not stationary
            # also check for overlapping motion boxes
            if stationary_frame_counter >= camera_config.detect.stationary.interval:
                stationary_frame_counter = 0
                stationary_object_ids = []
            else:
                stationary_frame_counter += frames_passed
                stationary_object_ids = [
                    obj["id"]
                    for obj in object_tracker.tracked_objects.values()
                    # if it has exceeded the stationary threshold
                    if obj["motionless_count"]
                    >= camera_config.detect.stationary.threshold
                    # and it hasn't disappeared
                    and object_tracker.disappeared[obj["id"]] == 0
                    # and it doesn't overlap with any current motion boxes when not calibrating
                    and not intersects_any(
                        obj["box"],
                        [] if motion_detector.is_calibrating() else motion_boxes,
                    )
                ]

            # get tracked object boxes that aren't stationary
            tracked_object_boxes = [
                (
                    # use existing object box for stationary objects
                    obj["estimate"]
                    if obj["motionless_count"]
                    < camera_config.detect.stationary.threshold
                    else obj["box"]
                )
                for obj in object_tracker.tracked_objects.values()
                if obj["id"] not in stationary_object_ids
            ]
            object_boxes = tracked_object_boxes + object_tracker.untracked_object_boxes

            # look where the devices that show the UI see something else
            if devices is not None:
                object_boxes += [
                    box
                    for _, box in devices.where_to_look(
                        object_tracker.tracked_objects.values()
                    )
                ]

            # get consolidated regions for tracked objects
            regions = [
                get_cluster_region(
                    frame_shape, region_min_size, candidate, object_boxes
                )
                for candidate in get_cluster_candidates(
                    frame_shape, region_min_size, object_boxes
                )
            ]

            # only add in the motion boxes when not calibrating and a ptz is not moving via autotracking
            # the ptz timestamps are only maintained while autotracking is on, so gate
            # on the config rather than trusting them to be reset otherwise
            ptz_moving = camera_config.onvif.autotracking.enabled and (
                ptz_moving_at_frame_time(
                    frame_time,
                    ptz_metrics.start_time.value,
                    ptz_metrics.stop_time.value,
                )
            )

            if not motion_detector.is_calibrating() and not ptz_moving:
                # find motion boxes that are not inside tracked object regions
                standalone_motion_boxes = [
                    b for b in motion_boxes if not inside_any(b, regions)
                ]

                if standalone_motion_boxes:
                    motion_clusters = get_cluster_candidates(
                        frame_shape,
                        region_min_size,
                        standalone_motion_boxes,
                    )
                    motion_regions = [
                        get_cluster_region_from_grid(
                            frame_shape,
                            region_min_size,
                            candidate,
                            standalone_motion_boxes,
                            region_grid,
                        )
                        for candidate in motion_clusters
                    ]
                    regions += motion_regions

            # if starting up, get the next startup scan region
            if startup_scan:
                for region in get_startup_regions(
                    frame_shape, region_min_size, region_grid
                ):
                    regions.append(region)
                startup_scan = False

            # resize regions and detect
            # seed with stationary objects
            detections = [
                (
                    obj["label"],
                    obj["score"],
                    obj["box"],
                    obj["area"],
                    obj["ratio"],
                    obj["region"],
                )
                for obj in object_tracker.tracked_objects.values()
                if obj["id"] in stationary_object_ids
            ]

            results = detect(
                camera_config.detect,
                object_detector,
                frame,
                model_config,
                regions,
                camera_config.objects.track,
                camera_config.objects.filters,
                devices=devices,
            )
            found = [
                detection
                for region_detections in results
                for detection in region_detections or []
            ]
            detections += found

            if planner is not None and not motion_detector.is_calibrating():
                planner.learn(
                    frame,
                    frame_time,
                    object_tracker,
                    motion_boxes,
                    [
                        (
                            region,
                            [
                                detection
                                for detection in region_detections
                                if is_certain(detection, camera_config.objects.filters)
                            ],
                        )
                        for region, region_detections in zip(regions, results)
                        if region_detections is not None
                    ],
                    camera_config.detect.stationary.threshold,
                )

            missed = (
                devices.missed(detections, object_tracker.tracked_objects)
                if devices is not None
                else []
            )
            detections += missed
            consolidated_detections = reduce_detections(frame_shape, detections)

            # if detection was run on this frame, consolidate
            if regions or missed:
                tracked_detections = [
                    d for d in consolidated_detections if d[0] not in all_attributes
                ]
                # now that we have refined our detections, we need to track objects
                object_tracker.match_and_update(
                    frame_name,
                    frame_time,
                    tracked_detections,
                    claims=devices.claims(tracked_detections)
                    if devices is not None
                    else None,
                )
            # else, just update the frame times for the stationary objects
            else:
                object_tracker.update_frame_times(frame_name, frame_time)

            if devices is not None:
                devices.mark(object_tracker.tracked_objects.values(), found, missed)

        # build detections
        detections = {}
        for obj in object_tracker.tracked_objects.values():
            detections[obj["id"]] = {**obj, "attributes": []}

        if devices is not None and camera_config.detect.enabled:
            # these follow what they find themselves, as they look less often
            for obj in devices.library.update(
                frame,
                frame_time,
                [] if motion_detector.is_calibrating() else motion_boxes,
                frames_passed,
            ):
                detections[obj["id"]] = {**obj, "attributes": []}

        # assign each detected attribute to the best matching object.
        # iterate consolidated_detections once so attributes that appear under
        # multiple parent labels in attributes_map (e.g. license_plate is in
        # both "car" and "motorcycle") are not appended more than once
        all_objects: list[dict[str, Any]] = object_tracker.tracked_objects.values()
        detected_attributes = [
            TrackedObjectAttribute(d)
            for d in consolidated_detections
            if d[0] in all_attributes
        ]
        for attribute in detected_attributes:
            filtered_objects = filter(
                lambda o: attribute.label in attributes_map.get(o["label"], []),
                all_objects,
            )
            selected_object_id = attribute.find_best_object(filtered_objects)

            if selected_object_id is not None:
                detections[selected_object_id]["attributes"].append(
                    attribute.get_tracking_data()
                )

        # debug object tracking
        if False:
            bgr_frame = cv2.cvtColor(
                frame,
                cv2.COLOR_YUV2BGR_I420,
            )
            object_tracker.debug_draw(bgr_frame, frame_time)
            cv2.imwrite(
                f"debug/frames/track-{'{:.6f}'.format(frame_time)}.jpg", bgr_frame
            )
        # debug
        if False:
            bgr_frame = cv2.cvtColor(
                frame,
                cv2.COLOR_YUV2BGR_I420,
            )

            for m_box in motion_boxes:
                cv2.rectangle(
                    bgr_frame,
                    (m_box[0], m_box[1]),
                    (m_box[2], m_box[3]),
                    (0, 0, 255),
                    2,
                )

            for b in tracked_object_boxes:
                cv2.rectangle(
                    bgr_frame,
                    (b[0], b[1]),
                    (b[2], b[3]),
                    (255, 0, 0),
                    2,
                )

            for obj in object_tracker.tracked_objects.values():
                if obj["frame_time"] == frame_time:
                    thickness = 2
                    color = model_config.colormap.get(obj["label"], (255, 255, 255))
                else:
                    thickness = 1
                    color = (255, 0, 0)

                # draw the bounding boxes on the frame
                box = obj["box"]

                draw_box_with_label(
                    bgr_frame,
                    box[0],
                    box[1],
                    box[2],
                    box[3],
                    obj["label"],
                    obj["id"],
                    thickness=thickness,
                    color=color,
                )

            for region in regions:
                cv2.rectangle(
                    bgr_frame,
                    (region[0], region[1]),
                    (region[2], region[3]),
                    (0, 255, 0),
                    2,
                )

            cv2.imwrite(
                f"debug/frames/{camera_config.name}-{'{:.6f}'.format(frame_time)}.jpg",
                bgr_frame,
            )

        if notes is not None:
            others = standing.what_else(object_tracker, frame_time, camera_config)

            if others:
                notes.moving_at = frame_time

            if devices is not None:
                devices.note(frame_time, object_tracker.tracked_objects, others, notes)
            elif others:
                notes.busy_at = frame_time

            notes.seen_at = frame_time

        # a full queue means the tracked object processor is behind. After a rest
        # the frames come faster than it is meant to handle them, so it gets a moment
        is_catching_up = notes is not None and time.time() - frame_time > CATCH_UP_AGE
        steps = [*steps, *object_tracker.take_steps()][-MAX_STEPS:]

        try:
            detected_objects_queue.put(
                (
                    camera_config.name,
                    frame_name,
                    frame_time,
                    detections,
                    motion_boxes,
                    regions,
                    steps,
                ),
                is_catching_up,
                CATCH_UP_PATIENCE,
            )
        except queue.Full:
            dropped_eps.update()
            continue

        steps = []
        fps_tracker.update()
        camera_metrics.process_fps.value = fps_tracker.eps()
        camera_metrics.detection_fps.value = object_detector.fps.eps()

        if devices is not None:
            camera_metrics.device_detection_fps.value = devices.fps.eps()

    motion_detector.stop()
    requestor.stop()
    config_subscriber.stop()
