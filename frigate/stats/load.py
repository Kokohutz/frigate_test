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


class LoadStats:
    """Tells what changed since the last snapshot, and how much is usually going on."""

    def __init__(self) -> None:
        self.meter = CostMeter()
        self.frame_manager = SharedMemoryFrameManager()
        # by camera: the seconds without anything new to see, and all of them
        self.quiet: dict[str, tuple[float, float]] = {}
        self.updated_at: float | None = None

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
