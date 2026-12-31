"""Adds to the statistics what takes the server's CPU time, and what cameras send."""

import os
import time
from typing import Any

from frigate.camera.resting import REST_AFTER, RestNotes
from frigate.config import CameraConfig, FrigateConfig
from frigate.detectors.device import runner_names
from frigate.stats.costs import CostMeter, Costs
from frigate.util.image import SharedMemoryFrameManager

# seconds until half of how much was going on at a camera is forgotten
QUIET_MEMORY = 24 * 60 * 60
# seconds of looking at every picture until half of what that took is forgotten, and how
# many it takes to know it at all
COST_MEMORY = 600.0
MIN_COST_TIME = 10.0
# share of the pictures that has to be left out to know what a camera takes that rests,
# and how many may be left out to know what it takes that doesn't
RESTED_SHARE = 0.9
AWAKE_SHARE = 0.5
# whatever is below that may as well be nothing at all
MIN_SHARE = 0.05


class AwakeCost:
    """Learns what a camera takes while the server looks at every picture.

    That's measured for some seconds at a time, and it leaves out pictures in many of
    them. What it takes to rest is known from the times when it leaves out nearly all, so
    the remaining cost is that of the pictures that it has looked at.
    """

    def __init__(self) -> None:
        # by whether pictures were left out: what that took, times the seconds, and these
        self.spent = {True: (0.0, 0.0), False: (0.0, 0.0)}

    def add(self, cost: float, left_out: float, seconds: float) -> None:
        """Take in what a stretch of time took.

        Args:
            cost: What it took, in percent of a core
            left_out: Share of the pictures that the server didn't look at
            seconds: How long it was
        """
        if left_out >= RESTED_SHARE:
            self._add(True, cost, seconds)
        elif left_out < MIN_SHARE:
            self._add(False, cost, seconds)
        elif left_out <= AWAKE_SHARE and (rested := self._cost(True)) is not None:
            looked = 1 - left_out
            self._add(False, (cost - left_out * rested) / looked, looked * seconds)

    def _add(self, is_rest: bool, cost: float, seconds: float) -> None:
        spent, total = self.spent[is_rest]
        keep = 0.5 ** (seconds / COST_MEMORY)
        self.spent[is_rest] = spent * keep + cost * seconds, total * keep + seconds

    def _cost(self, is_rest: bool) -> float | None:
        spent, total = self.spent[is_rest]
        return spent / total if total >= MIN_COST_TIME else None

    @property
    def value(self) -> float | None:
        """Percent of a core, None while it isn't known."""
        return self._cost(False)


class LoadStats:
    """Tells what changed since the last snapshot, and how much is usually going on."""

    def __init__(self) -> None:
        self.meter = CostMeter()
        self.frame_manager = SharedMemoryFrameManager()
        # by camera: the seconds without anything new to see, and all of them
        self.quiet: dict[str, tuple[float, float]] = {}
        self.updated_at: float | None = None
        # by camera: seconds of video that were left out by the time of the last costs,
        # and what looking at all of it takes with these settings
        self.left_out: dict[str, float] = {}
        self.awake_costs: dict[tuple[str, bool], AwakeCost] = {}

    def update_stats(self, stats: dict[str, Any], config: FrigateConfig) -> None:
        """Add to a snapshot of all other statistics."""
        now = time.monotonic()
        elapsed = 0.0 if self.updated_at is None else now - self.updated_at
        self.updated_at = now

        for name, camera in stats["cameras"].items():
            camera["stream"] = self._stream_stats(config.cameras[name], camera, elapsed)

        costs = self.meter.measure(_owners(stats))

        if costs is not None:
            _add_costs(stats, costs, _cameras_by_detector(config))

            for name, camera in stats["cameras"].items():
                self._add_awake_cost(config.cameras[name], camera, costs.seconds)

    def _add_awake_cost(
        self, config: CameraConfig, camera: dict[str, Any], seconds: float
    ) -> None:
        """Tell how much a camera did without, and what it would have taken otherwise."""
        assert config.name is not None
        notes = RestNotes.open(self.frame_manager, config.name)
        total = 0.0 if notes is None else notes.left_out
        before = self.left_out.get(config.name)
        self.left_out[config.name] = total
        # without detection, there is less to do
        settings = config.name, config.detect.enabled
        awake = self.awake_costs.setdefault(settings, AwakeCost())
        share = None

        # it starts anew with the camera
        if before is not None and before <= total and config.enabled:
            share = min(1.0, (total - before) / seconds)

            if camera["camera_fps"] > 0:
                awake.add(sum(camera["cost"].values()), share, seconds)

        # share of its pictures that the server didn't look at
        camera["left_out_pct"] = None if share is None else round(100 * share, 1)
        # percent of a core if it looks at all of them
        camera["awake_cost"] = None if awake.value is None else round(awake.value, 2)

    def _stream_stats(
        self, config: CameraConfig, camera: dict[str, Any], elapsed: float
    ) -> dict[str, Any] | None:
        """Describe the stream that a camera's objects are found in."""
        assert config.name is not None
        notes = RestNotes.open(self.frame_manager, config.name)

        if notes is None or not config.enabled:
            return None

        quiet, total = self.quiet.get(config.name, (0.0, 0.0))

        if camera["camera_fps"] > 0:
            keep = 0.5 ** (elapsed / QUIET_MEMORY)
            busy_at = max(notes.busy_at, notes.news_at, notes.moving_at)
            is_quiet = time.time() - busy_at > REST_AFTER
            quiet = quiet * keep + (elapsed if is_quiet else 0.0)
            total = total * keep + elapsed
            self.quiet[config.name] = quiet, total

        return {
            # these aren't known if ffmpeg decodes it
            "width": int(notes.width) or None,
            "height": int(notes.height) or None,
            "fps": round(notes.fps, 1) or None,
            # seconds between two complete pictures
            "keyframe_interval": round(notes.interval, 2) or None,
            # percent of a core that capturing takes while the camera is awake. A stream
            # that is left to a graphics chip has the one from before
            "awake_cpu": None if notes.on_chip else round(notes.awake_cost, 2) or None,
            # share of about a day, or of the time since the start
            "quiet_pct": round(100 * quiet / total, 1) if total else None,
            # whether there's too little time to look at every picture
            "is_short": bool(notes.is_short),
            # whether a device follows what moves there, so that the server can rest
            "is_followed": notes.is_covered,
        }


def _add_costs(
    stats: dict[str, Any], costs: Costs, cameras_by_detector: dict[str, list[str]]
) -> None:
    """Add the costs, all of them in percent of a core."""
    # those of detectors and cameras go to the cameras
    parts = {name: cost for name, cost in costs.parts.items() if ":" not in name}

    for name, camera in stats["cameras"].items():
        camera["cost"] = {
            "video": round(costs.parts.get(f"video:{name}", 0.0), 2),
            "look": 0.0,
            "follow": round(costs.parts.get(f"follow:{name}", 0.0), 2),
        }

    for name in stats["detectors"]:
        cost = costs.parts.get(f"detector:{name}", 0.0)
        shares = _shares(stats["cameras"], cameras_by_detector.get(name, []))

        for camera_name, share in shares.items():
            camera = stats["cameras"][camera_name]["cost"]
            camera["look"] = round(camera["look"] + share * cost, 2)

        if not shares:
            # there's nothing to look at, but it takes a bit nevertheless
            parts["detector"] = parts.get("detector", 0.0) + cost

    stats["server_load"] = {
        "cores": costs.cores,
        "limit": round(costs.limit, 2),
        # share of the time that Frigate had to wait because of the limit
        "held_back": round(costs.held_back, 1),
        # what all programs on the server took, and what Frigate did
        "total": round(costs.total, 1),
        "frigate": round(costs.frigate, 1),
        "parts": {name: round(cost, 2) for name, cost in parts.items()},
    }


def _cameras_by_detector(config: FrigateConfig) -> dict[str, list[str]]:
    """Get the cameras whose pictures each detector looks at."""
    models = [
        (model, device)
        for model in config.models
        for device in config.devices_for_model(model)
    ]
    names = runner_names([device for _, device in models])
    return {
        name: [
            camera
            for camera in config.cameras
            if config.model_for_camera(camera).scene == model.scene
        ]
        for name, (model, _) in zip(names, models)
    }


def _owners(stats: dict[str, Any]) -> dict[int, str]:
    """Get the part of Frigate that each of its processes belongs to."""
    # those that aren't listed were started by this one
    owners = {os.getpid(): "main"}

    for name, process in stats["processes"].items():
        owners[process["pid"]] = name

    for name, detector in stats["detectors"].items():
        owners[detector["pid"]] = f"detector:{name}"

    for name, camera in stats["cameras"].items():
        owners[camera["capture_pid"]] = f"video:{name}"
        owners[camera["pid"]] = f"follow:{name}"

    return {id: part for id, part in owners.items() if id}


def _shares(cameras: dict[str, dict[str, Any]], names: list[str]) -> dict[str, float]:
    """Get how much of a detector's time each of its cameras takes, as shares."""
    work = {}

    for name in names:
        # those of the devices that help aren't among them
        looks = cameras[name]["detection_fps"] if name in cameras else 0

        if not looks:
            continue

        camera = cameras[name]
        done = camera["detection_work"]

        if done is None:
            work[name] = looks
        else:
            # a look at a small part of the picture counts less. It isn't known which
            # ones the devices did, so they get an average share
            work[name] = done * looks / (looks + camera["device_detection_fps"])

    total = sum(work.values())
    return {name: part / total for name, part in work.items()} if total else {}
