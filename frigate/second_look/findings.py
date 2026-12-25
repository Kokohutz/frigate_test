"""Applies a camera's rules to what was found in its recordings.

They are the same as for live detection: what counts as an object, which zones it was
in, and whether it matters enough to be saved.
"""

from collections.abc import Iterable
from typing import NamedTuple

import cv2

from frigate.config import CameraConfig, FilterConfig, ZoneConfig
from frigate.review.severity import get_review_severity
from frigate.review.types import SeverityEnum
from frigate.second_look.looks import Area
from frigate.second_look.objects import Detection, FoundObject, Sighting, certainty
from frigate.util.object import is_object_filtered

DEFAULT_LIMITS = FilterConfig()


class Finding(NamedTuple):
    """An object that's worth saving."""

    obj: FoundObject
    zones: list[str]
    severity: SeverityEnum | None
    has_clip: bool
    has_snapshot: bool


def lowest_score(camera_config: CameraConfig) -> float:
    """How sure a detection has to be to matter for any kind of object."""
    filters = camera_config.objects.filters
    return min(
        (
            filters.get(label, DEFAULT_LIMITS).min_score
            for label in camera_config.objects.track
        ),
        default=DEFAULT_LIMITS.min_score,
    )


def threshold_for(camera_config: CameraConfig, label: str) -> float:
    """How sure it has to be overall that an object is what it seems to be."""
    limits: FilterConfig = camera_config.objects.filters.get(label, DEFAULT_LIMITS)
    return limits.threshold


def leave_out_filtered(
    detections: Iterable[Detection], camera_config: CameraConfig
) -> list[Detection]:
    """Keep only what the camera's settings want to know about.

    Args:
        detections: What was found in a picture
        camera_config: The camera's settings

    Returns:
        Detections of the kinds, sizes and places that count
    """
    return [
        detection
        for detection in detections
        if not is_object_filtered(
            (
                detection.label,
                detection.score,
                *_measure(detection.box, camera_config),
            ),
            camera_config.objects.track,
            camera_config.objects.filters,
        )
    ]


def judge(
    obj: FoundObject, camera_config: CameraConfig, is_wanted: bool = False
) -> Finding | None:
    """Decide what to save about an object.

    Args:
        obj: An object that nobody knew before
        camera_config: The camera's settings
        is_wanted: Somebody has asked for it, so it's saved whatever the settings say

    Returns:
        What to save, or None if the live detection wouldn't have saved it either
    """
    zones = [
        name
        for name, zone in camera_config.zones.items()
        if zone.enabled and _was_inside(obj, zone, camera_config)
    ]
    severity = get_review_severity(
        camera_config,
        label=obj.label,
        current_zones=zones,
        false_positive=False,
        detected=True,
        position_changes=1,
        motionless_count=0,
        pending_loitering=False,
    )
    has_clip = camera_config.record.enabled and (is_wanted or severity is not None)
    snapshots = camera_config.snapshots
    has_snapshot = is_wanted or (
        snapshots.enabled
        and (
            not snapshots.required_zones
            or not set(zones).isdisjoint(snapshots.required_zones)
        )
    )

    if not has_clip and not has_snapshot:
        return None

    return Finding(obj, zones, severity, has_clip, has_snapshot)


def _was_inside(
    obj: FoundObject, zone: ZoneConfig, camera_config: CameraConfig
) -> bool:
    """Whether an object was in a zone, for as long as it has to be."""
    # single pictures don't tell how fast something was
    if (zone.objects and obj.label not in zone.objects) or zone.speed_threshold:
        return False

    height, width = camera_config.frame_shape
    times = [
        sighting.time
        for sighting in obj.sightings
        if cv2.pointPolygonTest(
            zone.contour,
            (
                (sighting.box[0] + sighting.box[2]) / 2 * width,
                sighting.box[3] * height,
            ),
            False,
        )
        >= 0
        and not _is_filtered(obj, sighting, zone, camera_config)
    ]
    return bool(times) and times[-1] - times[0] >= zone.loitering_time


def _is_filtered(
    obj: FoundObject,
    sighting: Sighting,
    zone: ZoneConfig,
    camera_config: CameraConfig,
) -> bool:
    """Whether a zone has own limits that an object isn't within."""
    limits = zone.filters.get(obj.label)

    if limits is None:
        return False

    height, width = camera_config.frame_shape
    _, area, ratio = _measure(sighting.box, camera_config)
    return bool(
        certainty(obj, width / height) < limits.threshold
        or not limits.min_area <= area <= limits.max_area
        or not limits.min_ratio <= ratio <= limits.max_ratio
    )


def _measure(
    box: Area, camera_config: CameraConfig
) -> tuple[tuple[int, int, int, int], int, float]:
    """Get a box, its area and its ratio in pixels of the live detection."""
    height, width = camera_config.frame_shape
    pixels = (
        round(box[0] * width),
        round(box[1] * height),
        min(width - 1, round(box[2] * width)),
        min(height - 1, round(box[3] * height)),
    )
    w, h = max(1, pixels[2] - pixels[0]), max(1, pixels[3] - pixels[1])
    return pixels, w * h, w / h
