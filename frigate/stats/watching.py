"""Tells who watches each camera right now, and what the server saves when it rests.

Somebody always knows what goes on at a camera. That's the server, which looks at every
picture while something moves, and at one every now and then while nothing does. Or it's
a device that shows the live view and follows everything that moves there. The server
only checks a picture every now and then in the meantime.
"""

import time
from collections.abc import Iterable, Mapping, Sequence
from enum import StrEnum
from math import floor
from statistics import fmean
from typing import Any

from frigate.camera.resting import (
    REST_AFTER,
    WATCHED_FOR,
    RestNotes,
    look_limit,
    rest_limit,
)
from frigate.config import CameraConfig, FrigateConfig
from frigate.stats.util import get_rest_stats
from frigate.util.image import SharedMemoryFrameManager

# seconds of statistics that costs are averaged over
COST_TIME = 60.0


class Watching(StrEnum):
    """How a camera is watched."""

    # not at all
    off = "off"
    # by a device
    followed = "followed"
    # by the server, which rests or doesn't
    resting = "resting"
    awake = "awake"


class AwakeFor(StrEnum):
    """Why the server looks at every picture, next to the obstacles to any rest."""

    # the setting is turned off
    setting = "setting"
    # somebody gets the pictures from the server
    viewer = "viewer"
    movement = "movement"


def describe_watching(
    config: FrigateConfig, history: Sequence[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """Tell how each camera is watched.

    Args:
        config: Frigate's configuration
        history: The statistics of the last minutes

    Returns:
        By camera, how it's watched and what that takes in percent of a core
    """
    frame_manager = SharedMemoryFrameManager()
    since = history[-1]["service"]["last_updated"] - COST_TIME if history else 0.0
    recent = [stats for stats in history if stats["service"]["last_updated"] > since]
    cameras = {}

    for name, camera in config.cameras.items():
        about = _describe(camera, RestNotes.open(frame_manager, name))
        is_followed = about["state"] == Watching.followed
        cameras[name] = {**about, **_costs(camera_stats(recent, name, is_followed))}

    return cameras


def camera_stats(
    history: Iterable[Mapping[str, Any]], name: str, followed: bool | None = None
) -> list[Mapping[str, Any]]:
    """Get the statistics of a camera, from all times or from those of one kind.

    Args:
        history: The statistics of the last minutes
        name: The camera's name
        followed: Whether a device followed what moves there for the server all the time
            between two looks, or not at all. The camera takes much less if one does
    """
    found = []
    before: bool | None = None

    for stats in history:
        camera = stats["cameras"].get(name) or {}
        now = bool((camera.get("stream") or {}).get("is_followed"))

        if followed is None or now == followed == (now if before is None else before):
            found.append(camera)

        before = now

    return found


def _describe(config: CameraConfig, notes: RestNotes | None) -> dict[str, Any]:
    state, device, interval, reason = Watching.awake, None, None, None

    if not config.enabled:
        state = Watching.off
    elif notes is not None and (notes.is_covered or notes.resting):
        state = Watching.followed if notes.is_covered else Watching.resting
        device = int(notes.covered_by) or None
        interval = _look_interval(config, notes)
    else:
        reason = _why_awake(config, notes)

    return {
        "state": state,
        # the number of the device that follows what moves
        "device": device,
        # seconds between two looks of the server while it doesn't look at all pictures
        "interval": interval,
        "reason": reason,
    }


def _look_interval(config: CameraConfig, notes: RestNotes) -> float | None:
    """Seconds between two looks at a camera, which are only at complete pictures."""
    if notes.interval <= 0:
        return None

    limit = look_limit(config, notes, notes.interval)
    steps = max(1, floor((limit + 0.05) / notes.interval))
    return round(steps * notes.interval, 1)


def _why_awake(config: CameraConfig, notes: RestNotes | None) -> str | None:
    if not rest_limit(config):
        return AwakeFor.setting

    rest = get_rest_stats(config)

    if notes is None or rest is None:
        # it's just starting
        return None

    if rest["obstacle"] is not None:
        return str(rest["obstacle"])

    now = time.time()

    if now - notes.watched_at <= WATCHED_FOR:
        return AwakeFor.viewer

    moved_at = max(notes.busy_at, notes.news_at, notes.moving_at)
    # it takes a moment to hear of a picture
    return AwakeFor.movement if now - moved_at <= REST_AFTER + 1 else None


def _costs(recent: Sequence[Mapping[str, Any]]) -> dict[str, float | None]:
    """What a camera has taken lately, and what it would take without any rest."""
    costs = [sum(camera["cost"].values()) for camera in recent if camera.get("cost")]
    left_out = [
        camera["left_out_pct"]
        for camera in recent
        if camera.get("left_out_pct") is not None
    ]
    cost = fmean(costs) if costs else None
    awake = recent[-1].get("awake_cost") if recent else None
    has_rested = bool(left_out) and max(left_out) > 0
    return {
        "cost": None if cost is None else round(cost, 2),
        "awake_cost": awake,
        "saves": (
            None
            if cost is None or awake is None
            else round(max(0.0, awake - cost), 2)
            if has_rested
            else 0.0
        ),
    }
