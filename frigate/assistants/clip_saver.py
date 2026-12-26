"""Saves a clip of everybody and everything that a rule asks for."""

import logging
import random
import string
import time
from collections import deque
from collections.abc import Callable, Iterator
from datetime import datetime
from math import ceil, floor
from typing import Any, cast

from peewee import fn

from frigate.assistants import clips
from frigate.assistants.clips import Clips
from frigate.config import FrigateConfig
from frigate.config.assistants import AutoClipRuleConfig, AutoClipsConfig
from frigate.jobs.export import ExportJob, ExportQueueFullError, start_export_job
from frigate.messages.rules import get_timezone
from frigate.messages.texts import format_time, tell_who
from frigate.models import Event, Recordings
from frigate.types import JobStatusTypesEnum

logger = logging.getLogger(__name__)

# All in seconds
HOUR = 60 * 60
# Recordings are saved in pieces of ten seconds. The one with the end of a clip is
# only there a while later.
SETTLE = 30
# A parked car can be the same object for days. All there is to see of it is how it
# arrives and how it leaves, so whatever stays longer than this gets two clips
STAYS = 600
PART = 300

MOST_PER_HOUR = 30
# The page with the settings asks again every few seconds
REMEMBER_USE = 10


class ClipSaver:
    """Finds what the rules ask for, and saves clips of it within their limits."""

    def __init__(
        self,
        config_source: Callable[[], FrigateConfig],
        record: Callable[..., None],
    ) -> None:
        """
        Args:
            config_source: Gets the current config
            record: Adds a line to the list of what the assistants did
        """
        self._config_source = config_source
        self._record = record
        self._jobs: list[tuple[ExportJob, str]] = []
        self._started: deque[float] = deque()
        self._has_new = False
        self._limits: tuple[float, int | None] | None = None
        self._tidied_at = 0.0
        self._use = Clips(0, 0)
        self._measured_at: float | None = None

    @property
    def _config(self) -> AutoClipsConfig:
        return self._config_source().assistants.auto_clips

    def look(self, since: float, now: float) -> float:
        """Save clips of what has happened since the last time.

        Args:
            since: What the last call returned
            now: The time

        Returns:
            Up to when everything has been looked at.
        """
        rules = [rule for rule in self._config.rules if rule.enabled]
        padding = max((rule.padding_seconds for rule in rules), default=0)
        # after some time without Frigate, what's long ago doesn't come all at once
        since = max(since, now - HOUR)
        until = now - SETTLE - padding

        if until <= since:
            return since

        for visit in _get_visits(since, until) if rules else []:
            rule = next((rule for rule in rules if _fits(rule, visit)), None)

            if rule:
                for start, end, note in _get_parts(visit, since, until):
                    self._save(rule, visit, start, end, note, now)

        return until

    @property
    def is_busy(self) -> bool:
        return bool(self._jobs)

    def follow(self) -> None:
        """Note what has become of the clips that were started."""
        waiting = []

        for job, rule in self._jobs:
            match job.status:
                case JobStatusTypesEnum.success:
                    self._has_new = True
                    self._record("clip", "ok", f"Saved: {job.name}", rule, job.camera)
                case JobStatusTypesEnum.failed:
                    self._record(
                        "clip", "error", f"Couldn't save: {job.name}", rule, job.camera
                    )
                case JobStatusTypesEnum.cancelled:
                    pass
                case _:
                    waiting.append((job, rule))

        self._jobs = waiting

    def tidy(self, now: float) -> None:
        """Delete the clips that are beyond the limits."""
        limits = (self._config.max_gb, self._config.keep_days)

        if self._has_new or limits != self._limits or now - self._tidied_at >= HOUR:
            self._has_new = False
            self._limits = limits
            self._tidied_at = now
            self._measured_at = None
            deleted = clips.tidy(*limits, now)
            logger.debug(f"Deleted {deleted.count} automatic clips")

    def get_use(self) -> Clips:
        """Get how many clips there are, and what they take."""
        now = time.monotonic()

        if self._measured_at is None or now - self._measured_at > REMEMBER_USE:
            self._use = clips.measure()
            self._measured_at = now

        return self._use

    def _save(
        self,
        rule: AutoClipRuleConfig,
        visit: dict[str, Any],
        start: float,
        end: float,
        note: str,
        now: float,
    ) -> None:
        config = self._config_source()
        camera = config.cameras.get(visit["camera"])

        if camera is None:
            return

        while self._started and now - self._started[0] >= HOUR:
            self._started.popleft()

        if len(self._started) >= MOST_PER_HOUR:
            self._record(
                "clip",
                "skipped",
                f"{MOST_PER_HOUR} clips an hour is the limit",
                rule.name,
            )
            return

        who = tell_who(
            visit["label"],
            visit["sub_label"],
            visit["plate"],
            config.all_attribute_logos,
        )
        day = datetime.fromtimestamp(start, get_timezone(config)).strftime("%b %d")
        name = f"{who}{note} at {camera.get_formatted_name()}, {day} {format_time(config, start)}"
        start = floor(start - rule.padding_seconds)
        end = ceil(end + rule.padding_seconds)

        if not _is_recorded(visit["camera"], start, end):
            self._record(
                "clip", "skipped", f"Not recorded: {name}", rule.name, visit["camera"]
            )
            return

        code = "".join(random.choices(string.ascii_lowercase + string.digits, k=6))
        job = ExportJob(
            id=f"{visit['camera']}_{code}",
            camera=visit["camera"],
            name=name,
            export_case_id=clips.open_case(),
            request_start_time=start,
            request_end_time=end,
        )

        try:
            start_export_job(config, job)
        except ExportQueueFullError:
            self._record(
                "clip",
                "error",
                f"Couldn't save, too many exports are waiting: {name}",
                rule.name,
                visit["camera"],
            )
            return

        self._started.append(now)
        self._jobs.append((job, rule.name))


def _get_visits(since: float, until: float) -> list[dict[str, Any]]:
    """Get the objects that have left in this time, or have become ones that stay."""
    has_left = (Event.end_time > since) & (Event.end_time <= until)
    has_stayed = (
        (Event.start_time > since - STAYS)
        & (Event.start_time <= until - STAYS)
        & (Event.end_time.is_null() | (Event.end_time > Event.start_time + STAYS))
    )

    visits = (
        Event.select(
            Event.camera,
            Event.label,
            Event.sub_label,
            Event.zones,
            Event.start_time,
            Event.end_time,
            fn.json_extract(Event.data, "$.recognized_license_plate").alias("plate"),
            # when it has moved for the last time
            fn.json_extract(Event.data, "$.path_data[#-1][1]").alias("moved_at"),
        )
        .where(Event.has_clip == True, has_left | has_stayed)  # noqa: E712
        # in the order of an index, or SQLite reads the whole table
        .order_by(Event.start_time)
        .dicts()
    )
    return cast(list[dict[str, Any]], list(visits))


def _get_parts(
    visit: dict[str, Any], since: float, until: float
) -> Iterator[tuple[float, float, str]]:
    """Get what to save of a visit now: start, end and what it shows."""
    start, end, moved_at = visit["start_time"], visit["end_time"], visit["moved_at"]

    if end is not None and end - start <= STAYS:
        yield start, end, ""
        return

    if since < start + STAYS <= until:
        yield start, start + PART, " arrives"

    # When Frigate stops, every visit ends. That's no reason to show a car that just
    # stands there
    if (
        end is not None
        and since < end <= until
        and (moved_at is None or moved_at > end - PART)
    ):
        yield end - PART, end, " leaves"


def _fits(rule: AutoClipRuleConfig, visit: dict[str, Any]) -> bool:
    return (
        (not rule.cameras or visit["camera"] in rule.cameras)
        and (not rule.labels or visit["label"] in rule.labels)
        and (not rule.zones or not set(rule.zones).isdisjoint(visit["zones"] or []))
    )


def _is_recorded(camera: str, start: float, end: float) -> bool:
    return bool(
        Recordings.select()
        .where(
            Recordings.camera == camera,
            Recordings.start_time < end,
            Recordings.end_time > start,
        )
        .exists()
    )
