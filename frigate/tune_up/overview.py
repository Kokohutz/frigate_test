"""Tells where the CPU time of the last minutes went, and what would save some of it."""

import os
import threading
import time
from collections.abc import Mapping, Sequence
from statistics import fmean, median
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from frigate.config import CameraConfig, FrigateConfig
from frigate.stats.watching import camera_stats
from frigate.tune_up.advice import Advice, CameraFacts, Kind, advise
from frigate.tune_up.changes import (
    Change,
    ChangeLog,
    nested,
    use_smaller_stream,
    values_at,
)
from frigate.tune_up.streams import Stream, find_smaller_stream
from frigate.util.config import find_config_file

# what the costs of a camera consist of: getting pictures out of its video, looking for
# objects in them, and following these
PARTS = ("video", "look", "follow")

# percent of the CPU time that Frigate may use below which it's not worth anybody's
# attention
MIN_SAVING = 0.25

# seconds after a change until costs count as those with it, and how many statistics
# there have to be since then
SETTLE_TIME = 30
MIN_POINTS = 4

Stats = Mapping[str, Any]


class TuneUp:
    """Keeps what is known about how to save CPU time, and what was done about it."""

    def __init__(self) -> None:
        self.log = ChangeLog()
        # the stream that detection uses and a smaller one, for the cameras that
        # somebody has looked for one since the start
        self.streams: dict[str, tuple[Stream, Stream | None]] = {}
        # cameras only serve so many at once, and it takes some CPU time, too
        self.search = threading.Lock()
        # when settings were last changed that take effect right away
        self.changed_at = 0.0
        # the configuration as it's in the file, and when that was written
        self._saved: tuple[int, dict[str, Any]] = (0, {})

    def overview(
        self, config: FrigateConfig, history: Sequence[Stats], started_at: float
    ) -> dict[str, Any]:
        """Describe where the CPU time went, and what can be done about it.

        Args:
            config: Frigate's configuration
            history: The statistics of the last minutes
            started_at: When Frigate was started

        Returns:
            Costs in percent of a core, advice, and what was changed so far
        """
        history = self._recent(history, started_at)
        costs = camera_costs(history)
        server = _server(history)
        min_saving = MIN_SAVING * server["limit"] if server else 0.0
        hidden = set(self.log.state.hidden)
        saved = self.saved_config()

        return {
            "updated_at": history[-1]["service"]["last_updated"] if history else None,
            "minutes": round(_span(history) / 60, 1),
            "server": server,
            "cameras": {
                name: {**costs[name], **_camera(history[-1], name)}
                for name, camera in config.cameras.items()
                if camera.enabled and name in costs
            },
            "advice": [
                {
                    "id": advice.id,
                    "kind": advice.kind,
                    "camera": advice.camera,
                    "saves": round(advice.saves, 2),
                    "params": advice.params,
                    "can_apply": self.settings_for(config, advice, saved) is not None,
                    "needs_restart": advice.needs_restart,
                    "is_hidden": advice.id in hidden,
                }
                for advice in self.advice(config, history, started_at, min_saving)
            ],
            "changes": [
                {
                    "id": change.id,
                    "kind": change.kind,
                    "camera": change.camera,
                    "params": change.params,
                    "changed_at": change.changed_at,
                    "needs_restart": change.needs_restart,
                    "is_pending": is_pending(change, started_at),
                    "cost_before": round(change.cost_before, 2),
                    "cost_now": _cost_since(change, history, started_at),
                }
                for change in reversed(self.log.state.changes)
                if change.camera in costs and is_in_effect(change, saved)
            ],
        }

    def advice(
        self,
        config: FrigateConfig,
        history: Sequence[Stats],
        started_at: float,
        min_saving: float,
    ) -> list[Advice]:
        """Get what would save CPU time, without what only waits for a restart.

        Args:
            config: Frigate's configuration
            history: The statistics of the last minutes
            started_at: When Frigate was started
            min_saving: Leave out what saves less than this many percent of a core
        """
        history = self._recent(history, started_at)

        if not history:
            return []

        costs = {**camera_costs(history), **camera_costs(history, followed=False)}
        waiting = {
            change.id
            for change in self.log.state.changes
            if is_pending(change, started_at)
        }
        facts = [
            self._facts(config, camera, costs[name], history)
            for name, camera in config.cameras.items()
            if name in costs
        ]
        return [item for item in advise(facts, min_saving) if item.id not in waiting]

    def look_for_stream(self, config: FrigateConfig, camera: CameraConfig) -> bool:
        """Look for a stream of a camera that takes less time to decode.

        Returns:
            Whether the camera could be reached at all
        """
        assert camera.name is not None

        with self.search:
            current, smaller = find_smaller_stream(config, camera)

        if current is None:
            return False

        self.streams[camera.name] = current, smaller
        return True

    def settings_for(
        self, config: FrigateConfig, advice: Advice, saved: Mapping[str, Any]
    ) -> dict[str, Any] | None:
        """Get what has to be written to the configuration to follow an advice.

        Args:
            config: Frigate's configuration
            advice: The advice
            saved: The configuration as it's in the file

        Returns:
            The settings, None if somebody has to do it by hand
        """
        settings = advice.settings

        if advice.kind == Kind.STREAM and advice.camera is not None:
            _, smaller = self.streams.get(advice.camera, (None, None))
            detect = config.cameras[advice.camera].detect
            settings = None

            if smaller is not None and detect.width and detect.height:
                settings = use_smaller_stream(
                    saved,
                    advice.camera,
                    smaller.attempt,
                    (smaller.width, smaller.height),
                    (detect.width, detect.height),
                )

        return {"cameras": {advice.camera: settings}} if settings else None

    def remember(
        self,
        advice: Advice,
        saved: Mapping[str, Any],
        settings: dict[str, Any],
        history: Sequence[Stats],
        started_at: float,
    ) -> None:
        """Take note of settings that were just written to the configuration.

        Args:
            advice: The advice that was followed
            saved: The configuration as it was in the file before
            settings: What was written
            history: The statistics of the last minutes
            started_at: When Frigate was started
        """
        assert advice.camera is not None
        before = values_at(saved, settings)
        recent = self._recent(history, started_at)
        alone = camera_costs(recent, followed=False)
        was_followed = advice.camera not in alone
        costs = camera_costs(recent) if was_followed else alone
        cost = sum(costs.get(advice.camera, {}).values())
        last = self.log.get(advice.id)

        if last is not None and is_in_effect(last, saved):
            # it goes further than last time, and back means all the way
            before |= {k: v for k, v in last.before.items() if k in before}
            cost, was_followed = last.cost_before, last.was_followed

        self.log.add(
            Change(
                id=advice.id,
                kind=advice.kind,
                camera=advice.camera,
                params=advice.params,
                needs_restart=advice.needs_restart,
                changed_at=time.time(),
                cost_before=cost,
                was_followed=was_followed,
                before=before,
                after=values_at(settings, settings),
            )
        )
        self._note_change(advice.needs_restart)

    def forget(self, change: Change) -> None:
        """Take note that a camera got the settings back that it had before a change."""
        self.log.remove(change.id)
        self._note_change(change.needs_restart)

    def _note_change(self, needs_restart: bool) -> None:
        if not needs_restart:
            self.changed_at = time.time()

    def saved_config(self) -> dict[str, Any]:
        """Get the configuration the way it is in the file, nothing if it's damaged."""
        path = find_config_file()

        try:
            written_at = os.stat(path).st_mtime_ns

            if written_at != self._saved[0]:
                with open(path) as file:
                    saved = YAML(typ="safe").load(file)

                self._saved = written_at, saved if isinstance(saved, dict) else {}
        except (OSError, YAMLError):
            return {}

        return self._saved[1]

    def _facts(
        self,
        config: FrigateConfig,
        camera: CameraConfig,
        costs: Mapping[str, float],
        history: Sequence[Stats],
    ) -> CameraFacts:
        assert camera.name is not None
        model = config.model_for_camera(camera.name)
        latest = history[-1]["cameras"].get(camera.name) or {}
        stream = latest.get("stream") or {}
        quiet = stream.get("quiet_pct")
        facts = CameraFacts(
            config=camera,
            on_cpu=config.runs_on_cpu(model),
            is_elastic=model.elastic,
            video=costs["video"],
            look=costs["look"],
            follow=costs["follow"],
            obstacle=(latest.get("rest") or {}).get("obstacle"),
            # some cameras send complete pictures more or less often, as they see fit
            keyframe_interval=_usual(history, camera.name, "keyframe_interval"),
            awake_cost=stream.get("awake_cpu") or 0.0,
            quiet=None if quiet is None else quiet / 100,
            width=stream.get("width") or 0,
            height=stream.get("height") or 0,
            fps=_usual(history, camera.name, "fps"),
        )

        if camera.name in self.streams:
            current, smaller = self.streams[camera.name]
            facts.has_looked = True
            facts.width, facts.height = current.width, current.height
            facts.fps = facts.fps or current.fps

            if smaller is not None:
                facts.smaller = (smaller.width, smaller.height, smaller.fps)

        return facts

    def _recent(self, history: Sequence[Stats], started_at: float) -> list[Stats]:
        """Get the statistics that are about how it is now.

        Args:
            history: The statistics of the last minutes
            started_at: When Frigate was started

        Returns:
            Those since the last change, or all if there are too few of these
        """
        # there are none about what anything costs right after a start
        known = [stats for stats in history if stats.get("server_load")]
        since = max(self.changed_at, started_at) + SETTLE_TIME
        recent = [s for s in known if s["service"]["last_updated"] > since]
        return recent if len(recent) >= MIN_POINTS else known


def is_in_effect(change: Change, saved: Mapping[str, Any]) -> bool:
    """Whether the configuration still has everything that a change has set."""
    return values_at(saved, nested(change.after)) == change.after


def is_pending(change: Change, started_at: float) -> bool:
    """Whether a change takes effect only after a restart that's still to come."""
    return change.needs_restart and change.changed_at > started_at


def camera_costs(
    history: Sequence[Stats], followed: bool | None = None
) -> dict[str, dict[str, float]]:
    """Get what each camera takes on average, in percent of a core.

    Args:
        history: The statistics of the last minutes
        followed: Whether to go only by the times when a device followed what moves there
            for the server, or only by those when none did
    """
    costs = {
        name: [
            camera["cost"]
            for camera in camera_stats(history, name, followed)
            if camera.get("cost")
        ]
        for name in {name for stats in history for name in stats["cameras"]}
    }
    return {
        name: {part: round(fmean(cost[part] for cost in known), 2) for part in PARTS}
        for name, known in costs.items()
        if known
    }


def _cost_since(
    change: Change, history: Sequence[Stats], started_at: float
) -> float | None:
    """Get what a camera takes since a change, None if it's too early to tell."""
    since = change.changed_at + SETTLE_TIME

    if (
        is_pending(change, started_at)
        or not history
        or history[0]["service"]["last_updated"] <= since
    ):
        return None

    # there's no comparing the two while a device watches that didn't before
    costs = camera_costs(history, change.was_followed).get(change.camera)
    return round(sum(costs.values()), 2) if costs else None


def _server(history: Sequence[Stats]) -> dict[str, Any] | None:
    """Get what took the server's CPU time on average, in percent of a core."""
    if not history:
        return None

    loads = [stats["server_load"] for stats in history]
    parts = {part for load in loads for part in load["parts"]}
    # whether some camera didn't get enough to look at every picture
    is_short = [
        any(
            (camera.get("stream") or {}).get("is_short")
            for camera in stats["cameras"].values()
        )
        for stats in history
    ]

    return {
        "cores": loads[-1]["cores"],
        "limit": loads[-1]["limit"],
        **{
            name: round(fmean(load[name] for load in loads), 1)
            for name in ("held_back", "total", "frigate")
        },
        "short_pct": round(100 * fmean(is_short), 1),
        "parts": {
            part: round(fmean(load["parts"].get(part, 0.0) for load in loads), 2)
            for part in sorted(parts)
        },
    }


def _camera(stats: Stats, name: str) -> dict[str, Any]:
    """Get what else there is to say about a camera."""
    camera = stats["cameras"].get(name) or {}
    stream = camera.get("stream") or {}
    return {
        "rested_pct": (camera.get("rest") or {}).get("rested_pct"),
        "width": stream.get("width"),
        "height": stream.get("height"),
        "fps": stream.get("fps"),
    }


def _usual(history: Sequence[Stats], camera: str, name: str) -> float:
    """Get what a number about a camera's stream usually is, 0 if that isn't known."""
    values = [
        value
        for stats in history
        if (
            value := ((stats["cameras"].get(camera) or {}).get("stream") or {}).get(
                name
            )
        )
    ]
    return float(median(values)) if values else 0.0


def _span(history: Sequence[Stats]) -> float:
    """Get the seconds that statistics are about."""
    if len(history) < 2:
        return 0.0

    first, last = (history[i]["service"]["last_updated"] for i in (0, -1))
    # each of them is about the time since the one before
    return float(last - first) * len(history) / (len(history) - 1)
