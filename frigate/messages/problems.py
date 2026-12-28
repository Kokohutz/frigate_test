"""Tells people when something is wrong with Frigate itself."""

import logging
import re
import threading
import time
from collections.abc import Callable, Mapping
from typing import Any

from frigate.config import FrigateConfig
from frigate.config.messages import ChannelEnum
from frigate.messages.channels import Message
from frigate.messages.messenger import NOTICE, Messenger
from frigate.messages.rules import HOUR
from frigate.messages.state import KnownProblem
from frigate.messages.texts import format_duration
from frigate.notices.registry import NoticeRegistry
from frigate.notices.types import NOTICE_KINDS, NoticeSeverity
from frigate.stats.emitter import OFFLINE_HOLD_S

logger = logging.getLogger(__name__)

# others often follow right away, for example if several cameras lose their power
GATHER = 3.0
# seconds until people are told again about the same problem
PAUSE = HOUR

PAGE = "/system#health"
# what messages start with if they aren't about one of the cameras
NAME = "Frigate"

# These are the same as in the web app
TEXTS = {
    "camera_offline": "This camera is offline. Check its power and its connection",
    "camera_crashed": "A part of this camera crashed. Frigate started the camera again",
    "camera_killed": "The system ended a part of this camera, probably because the server ran out of memory. Frigate started the camera again",
    "detect_high_cpu": "Detection CPU usage is high ({{cpu}}% average)",
    "detector_blocked": "Detector {{detector}} isn't in your network, so it gets no pictures while local mode is on. It finds nothing on the cameras that use it",
    "detector_crashed": "Detector {{detector}} crashed. Frigate started it again",
    "detector_killed": "The system ended detector {{detector}}, probably because the server ran out of memory. Frigate started it again",
    "detector_stuck": "Detector {{detector}} was restarted after it stopped responding",
    "failed_login": "Failed login attempts for {{user}}",
    "ffmpeg_high_cpu": "FFmpeg CPU usage is high ({{cpu}}% average)",
    "frigate_killed": "The system ended Frigate, probably because the server ran out of memory. Frigate started again, but the recordings have a gap",
    "messages_not_sent": "Messages can't be sent through {{channel}}",
    "model_download_failed": "Downloading {{file}} for {{model}} failed: {{error}}",
    "mqtt_offline": "The MQTT broker can't be reached, so Home Assistant and others get no news from Frigate",
    "object_processing_behind": "Tracked object processing could not keep up, so camera frames were dropped. Check CPU utilization, and whether CPU limits or pinning on the container or VM are leaving Frigate too little CPU",
    "process_crashed": "The process for {{part}} crashed. Frigate started it again",
    "process_killed": "The system ended the process for {{part}}, probably because the server ran out of memory. Frigate started it again",
    "recording_place_problem": "Recordings can't go to {{folder}}, so they go to the standard folder",
    "recording_audio_dropout": "Recordings have video but almost no audio, so playback in History can stall. Check the camera's audio or go2rtc's audio conversion, or record without audio using the Record (Generic, no audio) preset",
    "second_disk_full": "Both disks are full, so the oldest recordings are deleted before their time is up",
    "second_disk_problem": "There's a problem with the second disk, so older recordings stay on the first one",
    "shm_too_low": "/dev/shm allocation ({{total}} MB) should be increased to at least {{min}} MB",
    "skipped_detections": "Detection could not keep up and skipped {{pct}}% of frames for over a minute",
    "storage_limit_too_small": "Frigate may use {{limit}} GB, but clips, previews and exports already take {{others}} GB. There's hardly any room for recordings",
}

# what the web app calls the parts of Frigate, and the ways of messages
NAMES = {
    "part": {
        "recording": "recordings",
        "review_segment": "review items",
        "embeddings": "enrichments",
        "output": "live view and birdseye",
        "audio_detector": "audio detection",
    },
    "channel": {
        ChannelEnum.push.value: "push notifications",
        ChannelEnum.telegram.value: "Telegram",
        ChannelEnum.discord.value: "Discord",
        ChannelEnum.slack.value: "Slack",
        ChannelEnum.ntfy.value: "ntfy",
        ChannelEnum.webhook.value: "the webhook",
    },
}


def tell_problem(kind: str, params: Mapping[str, Any]) -> str:
    """Say what a notice is about."""

    def fill(match: re.Match[str]) -> str:
        value = str(params.get(match[1], "?"))
        return NAMES.get(match[1], {}).get(value, value)

    text = TEXTS.get(kind, kind.replace("_", " ").capitalize())
    return re.sub(r"{{(\w+)}}", fill, text) + "."


def _note(row: Mapping[str, Any], told: float | None) -> KnownProblem:
    return KnownProblem(
        kind=row["kind"],
        scope=row["scope"],
        text=tell_problem(row["kind"], row["params"]),
        since=row["first_seen"],
        last_seen=row["last_seen"],
        told=told,
    )


class Problems(threading.Thread):
    """Waits for problems, and tells people about them."""

    def __init__(
        self,
        get_config: Callable[[], FrigateConfig],
        registry: NoticeRegistry,
        messenger: Messenger,
    ) -> None:
        super().__init__(name="message_problems", daemon=True)
        self.get_config = get_config
        self.registry = registry
        self.messenger = messenger
        self.has_changed = threading.Event()
        self.is_stopping = False
        registry.subscribe(self.has_changed.set)

    def wake(self) -> None:
        """Go on with the settings that have just been saved."""
        self.has_changed.set()

    def stop(self) -> None:
        self.is_stopping = True
        self.has_changed.set()

    def run(self) -> None:
        wait: float | None = 0

        while not self.is_stopping:
            if self.has_changed.wait(wait) and not self.is_stopping:
                time.sleep(GATHER)
                self.has_changed.clear()

            try:
                wait = self.check(time.time())
            except Exception:
                logger.exception("Unable to tell about problems")
                wait = PAUSE

    def check(self, now: float) -> float | None:
        """Tell about problems that are new, and about the ones that are solved.

        Returns:
            After how many seconds to look again even if nothing changes, None if that
            isn't necessary
        """
        config = self.get_config()
        before = self.messenger.state.problems

        if not config.messages.problems.enabled:
            if before is not None:
                self.messenger.keep_problems(None)

            return None

        rows = {
            row["id"]: row
            for row in self.registry.active(include_hidden=True)
            if row["severity"] != NoticeSeverity.info.value
        }

        if before is None:
            # what's been there already isn't news
            self.messenger.keep_problems(
                {id: _note(row, None) for id, row in rows.items()}
            )
            return None

        known = dict(before)
        new: list[KnownProblem] = []
        solved: list[KnownProblem] = []
        waits: list[float] = []

        for id, row in rows.items():
            problem = known.get(id)

            if (
                problem
                and not problem.is_solved
                and problem.last_seen >= row["last_seen"]
            ):
                continue

            if row["acknowledged_at"] or row["muted_at"]:
                # somebody has seen it in the web app, and that's enough
                known[id] = _note(row, None)
            elif problem and problem.told and now - problem.told < PAUSE:
                # it's news if it's still there then
                waits.append(problem.told + PAUSE - now)
            else:
                known[id] = _note(row, now)
                new.append(known[id])

        for id in known.keys() - rows.keys():
            problem = known[id]

            if problem.told and not problem.is_solved:
                solved.append(problem)
                known[id] = problem.model_copy(update={"is_solved": True})

            if not problem.told or now - problem.told >= PAUSE:
                del known[id]

        if known != before:
            self.messenger.keep_problems(known)

        self._tell(config, new, solved, now)
        return min(waits, default=None)

    def _tell(
        self,
        config: FrigateConfig,
        new: list[KnownProblem],
        solved: list[KnownProblem],
        now: float,
    ) -> None:
        channels = config.messages.problems.channels

        for problem in [one for one in new if one.kind == NOTICE]:
            # what doesn't work itself can't tell
            others = [
                channel
                for channel in channels
                if channel.value != problem.scope
                and not self.messenger.outboxes[channel].problem
            ]

            if others:
                self.messenger.send(_write(config, [problem], False, now), others)

        if new := [one for one in new if one.kind != NOTICE]:
            self.messenger.send(_write(config, new, False, now), channels)

        if solved := [
            one
            for one in solved
            # that's obvious
            if one.kind != NOTICE
            # one that was deleted has no problems any more, but they aren't solved
            and not (_is_about_camera(one) and one.scope not in config.cameras)
        ]:
            self.messenger.send(_write(config, solved, True, now), channels)


def _is_about_camera(problem: KnownProblem) -> bool:
    kind = NOTICE_KINDS.get(problem.kind)
    return kind is not None and kind.category == "camera"


def _write(
    config: FrigateConfig, problems: list[KnownProblem], is_solved: bool, now: float
) -> Message:
    """Write a message about some problems, which are all new or all solved."""
    cameras = {
        problem.scope: config.cameras[problem.scope]
        for problem in problems
        if _is_about_camera(problem) and problem.scope in config.cameras
    }
    is_about_one = len(cameras) == 1 and all(one.scope in cameras for one in problems)
    title = next(iter(cameras.values())).get_formatted_name() if is_about_one else NAME
    lines = []

    for problem in problems:
        text = problem.text

        if is_solved:
            gone = format_duration(now - problem.since + OFFLINE_HOLD_S)
            text = (
                f"The camera is back. It was offline for {gone}."
                if problem.kind == "camera_offline"
                else f"This is solved: {text}"
            )

        if not is_about_one and problem.scope in cameras:
            text = f"{cameras[problem.scope].get_formatted_name()}: {text}"

        lines.append(text)

    count = len(problems)
    what = "solved" if is_solved else "problem" if count == 1 else f"{count} problems"
    is_only_cameras = all(problem.scope in cameras for problem in problems)
    return Message(
        title=f"{title}: {what}",
        text="\n".join(lines),
        time=now,
        kind="problem",
        camera=problems[0].scope if is_about_one else None,
        cameras=tuple(cameras if is_only_cameras else config.cameras),
        page=PAGE,
        facts={
            "problems": [
                {
                    "kind": problem.kind,
                    "about": problem.scope,
                    "text": text,
                    "is_solved": is_solved,
                }
                for problem, text in zip(problems, lines)
            ]
        },
    )
