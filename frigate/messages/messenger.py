"""Sends messages to people, and remembers what became of them."""

import logging
import os
import random
import string
import threading
import time
from collections.abc import Callable, Collection, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from typing import Any, Protocol
from urllib.parse import urlencode

import requests

from frigate.config import FrigateConfig
from frigate.config.messages import ChannelEnum, ChannelsConfig
from frigate.const import MESSAGES_DIR
from frigate.messages import state as state_file
from frigate.messages.channels import (
    Message,
    NotSent,
    Trouble,
    is_nearby,
    is_ready,
    send,
)
from frigate.messages.findings import Absence, Finding
from frigate.messages.outbox import Delivery, DeliveryState, Outbox, Problem
from frigate.messages.picture import draw
from frigate.messages.rules import MINUTE, get_timezone
from frigate.messages.state import Entry, KnownProblem
from frigate.messages.texts import tell_absence, tell_finding
from frigate.models import User
from frigate.notices import raise_notice, resolve_notice
from frigate.util.network import Place, find_place

logger = logging.getLogger(__name__)

# how many messages are kept, with their pictures
MOST_KEPT = 50
# a service that can't be reached for so many seconds is worth a notice
LONG_TROUBLE = 10 * MINUTE
# seconds that Frigate waits for messages that are being sent when it's stopped
LAST_WAIT = 2.0

NOTICE = "messages_not_sent"

# These are always somewhere in the internet
CLOUD = (ChannelEnum.telegram, ChannelEnum.discord, ChannelEnum.slack)


class WebPush(Protocol):
    """Sends messages to browsers."""

    def send_message(self, message: Message) -> None:
        """Send it to everybody who may see all of its cameras.

        Raises:
            NotSent: If nobody gets it
            Suspended: If nobody wants to get it right now
        """


class Messenger:
    """Sends messages the ways that are set, and keeps the last ones."""

    def __init__(
        self,
        get_config: Callable[[], FrigateConfig],
        get_web_push: Callable[[], WebPush],
        path: str | None = None,
    ) -> None:
        """Get ready.

        Args:
            get_config: Gets the current settings
            get_web_push: Gets what sends messages to browsers
            path: The file that keeps the state
        """
        self.get_config = get_config
        self.get_web_push = get_web_push
        self.path = path or state_file.STATE_FILE
        self.lock = threading.RLock()
        self.state = state_file.load(self.path)
        self.outboxes = {
            channel: Outbox(channel, self._deliver, self._after_try)
            for channel in ChannelEnum
        }
        # the ones without a notice, as far as that's known
        self.fine: set[ChannelEnum] = set()
        # draws the pictures, one after the other
        self.writer = ThreadPoolExecutor(1, thread_name_prefix="messages")

    def start(self) -> None:
        """Send what couldn't be sent before."""
        self._remove_pictures()

        for entry in list(self.state.entries):
            for delivery in entry.deliveries:
                outbox = self.outboxes[delivery.channel]

                if delivery.state == DeliveryState.waiting:
                    message = replace(entry.message, picture=_read_picture(entry))
                    outbox.put(message, delivery)
                elif delivery.state == DeliveryState.sent:
                    outbox.last_sent = delivery.tried

        self._forget_unused()

    def stop(self) -> None:
        """Send nothing more. What's waiting is sent after the next start."""
        # what was found a moment ago is still kept for that
        self.writer.shutdown()

        for outbox in self.outboxes.values():
            outbox.close()

        end = time.monotonic() + LAST_WAIT

        for outbox in self.outboxes.values():
            outbox.finish(end - time.monotonic())

        with self.lock:
            if self.state.watched_until is not None:
                self.state.watched_until = time.time()

            self._save()

    def _save(self) -> None:
        with self.lock:
            state_file.save(self.path, self.state)

    # What the rules find

    def tell(self, finding: Finding | Absence) -> None:
        """Send a message about what a rule has found."""
        try:
            self.writer.submit(self._tell, finding)
        except RuntimeError:
            logger.debug("Frigate is about to stop, so there are no more messages")

    def is_paused(self) -> bool:
        state = self.state
        return state.is_paused and (
            state.paused_until is None or time.time() < state.paused_until
        )

    def get_watched(self) -> float | None:
        return self.state.watched_until

    def set_watched(self, moment: float) -> None:
        with self.lock:
            self.state.watched_until = moment
            self._save()

    def _tell(self, finding: Finding | Absence) -> None:
        try:
            self.send(write(self.get_config(), finding), finding.rule.channels)
        except Exception:
            logger.exception(f"Unable to send a message about {finding.rule.name}")

    # Sending

    def is_ready(self, channel: ChannelEnum) -> bool:
        """Tell whether messages can go that way."""
        config = self.get_config()

        if channel == ChannelEnum.push:
            return bool(config.notifications.email) and count_devices() > 0

        return is_ready(config.messages.channels, channel)

    def send(self, message: Message, channels: Iterable[ChannelEnum]) -> None:
        """Send a message as soon as that's possible."""
        id = (
            f"{message.time:.3f}-{''.join(random.choices(string.ascii_lowercase, k=6))}"
        )
        message = replace(message, picture_path=_write_picture(id, message))
        deliveries = [Delivery(channel=channel) for channel in dict.fromkeys(channels)]
        entry = Entry(
            id=id, message=replace(message, picture=None), deliveries=deliveries
        )

        with self.lock:
            entries = [*self.state.entries, entry]
            gone, self.state.entries = entries[:-MOST_KEPT], entries[-MOST_KEPT:]
            self._save()

        for old in gone:
            _remove_file(_get_picture_file(old))

        for delivery in deliveries:
            self.outboxes[delivery.channel].put(message, delivery)

    def try_out(
        self, channels: ChannelsConfig, channel: ChannelEnum, message: Message
    ) -> None:
        """Send a message at once, for example with settings that aren't saved yet.

        Raises:
            NotSent: If that didn't work
        """
        if channel == ChannelEnum.push and (path := _write_picture("test", message)):
            # Browsers get the picture from here. They only look once if the address
            # is always the same
            message = replace(message, picture_path=f"{path}?{message.time:.0f}")

        with requests.Session() as session:
            self._send(session, channels, channel, message)

        if channels == self.get_config().messages.channels:
            # so the ones that are waiting can go as well
            self.outboxes[channel].wake()

    def _deliver(
        self, session: requests.Session, channel: ChannelEnum, message: Message
    ) -> None:
        self._send(session, self.get_config().messages.channels, channel, message)

    def _send(
        self,
        session: requests.Session,
        channels: ChannelsConfig,
        channel: ChannelEnum,
        message: Message,
    ) -> None:
        config = self.get_config()

        if config.local_mode and not _is_private(channels, channel):
            raise NotSent(Trouble.offline)

        if channel != ChannelEnum.push:
            send(session, channels, channel, message, config.messages.address)
        elif config.notifications.email:
            self.get_web_push().send_message(message)
        else:
            raise NotSent(Trouble.missing)

    def _after_try(self, outbox: Outbox) -> None:
        """Keep what has become of a message, and point out what doesn't work."""
        self._save()
        channel, problem = outbox.channel, outbox.problem

        if problem is None:
            if channel not in self.fine:
                self.fine.add(channel)
                resolve_notice(NOTICE, channel.value)
        elif problem.trouble != Trouble.offline and (
            problem.is_final or time.time() - problem.since > LONG_TROUBLE
        ):
            self.fine.discard(channel)
            raise_notice(NOTICE, scope=channel.value, params={"channel": channel.value})

    def wake(self) -> None:
        """Go on with the settings that have just been saved."""
        for outbox in self.outboxes.values():
            outbox.wake()

        self._forget_unused()

    def _forget_unused(self) -> None:
        """It doesn't matter any more whether a way works that nothing goes."""
        config = self.get_config()

        for channel, outbox in self.outboxes.items():
            is_used = config.messages.uses(channel) or (
                config.assistants.enabled and channel in config.assistants.channels
            )

            if not is_used and channel not in self.fine:
                self.fine.add(channel)
                outbox.problem = None
                resolve_notice(NOTICE, channel.value)

    # For the web app

    def pause(self, is_paused: bool, until: float | None = None) -> None:
        """Send nothing about what the rules find, until some time or for good."""
        with self.lock:
            self.state.is_paused = is_paused
            self.state.paused_until = until if is_paused else None
            self._save()

    def keep_problems(self, problems: dict[str, KnownProblem] | None) -> None:
        """Keep which problems people know of."""
        with self.lock:
            self.state.problems = problems
            self._save()

    def is_blocked(self, channel: ChannelEnum) -> bool:
        """Tell whether local mode doesn't let any messages go there at the moment."""
        config = self.get_config()

        if (
            not config.local_mode
            or channel == ChannelEnum.push
            or not self.is_ready(channel)
        ):
            return False

        url = _get_url(config.messages.channels, channel)
        return channel in CLOUD or find_place(url) != Place.home

    def describe(self) -> dict[str, Any]:
        """Get how the messages are doing."""
        config = self.get_config()
        # nobody has to wait for that, it can take a moment to look up a host
        blocked = {channel for channel in ChannelEnum if self.is_blocked(channel)}

        with self.lock:
            return {
                "channels": {
                    channel.value: {
                        "is_ready": self.is_ready(channel),
                        "is_blocked": channel in blocked,
                        "waiting": len(outbox.letters),
                        "problem": _describe_problem(outbox.problem),
                        "last_sent": outbox.last_sent,
                    }
                    for channel, outbox in self.outboxes.items()
                },
                "devices": count_devices(),
                "messages": [
                    _describe_entry(entry, config.cameras)
                    for entry in reversed(self.state.entries)
                ],
                "is_paused": self.is_paused(),
                "paused_until": self.state.paused_until,
                "timezone": str(get_timezone(config)),
            }

    def _remove_pictures(self) -> None:
        """Remove the pictures of messages that aren't kept any more."""
        kept = {_get_picture_file(entry) for entry in self.state.entries}

        for folder, _, files in os.walk(MESSAGES_DIR):
            for name in files:
                file = os.path.join(folder, name)

                if name.endswith(".jpg") and file not in kept:
                    _remove_file(file)


def count_devices() -> int:
    """Count the browsers that have asked for messages."""
    return sum(
        len(user.notification_tokens or [])
        for user in User.select(User.notification_tokens)
    )


def write(config: FrigateConfig, finding: Finding | Absence) -> Message:
    """Write the message about what a rule has found."""
    rule = finding.rule

    if isinstance(finding, Finding):
        return Message(
            title=rule.name,
            text=tell_finding(config, finding),
            time=finding.time,
            camera=finding.camera,
            cameras=(finding.camera,),
            picture=draw(finding.shot) if finding.shot else finding.picture,
            page=get_page(finding.camera, finding.time, finding.object_id),
            facts={
                "rule": rule.name,
                "object_id": finding.object_id,
                "label": finding.label,
                "name": finding.name,
                "plate": finding.plate,
                "zones": list(finding.zones),
                "unusual": finding.unusual["reason"] if finding.unusual else None,
                "more": finding.more,
            },
        )

    cameras = [name for name in config.cameras if name in rule.cameras]
    camera = cameras[0] if len(cameras) == 1 else None
    return Message(
        title=rule.name,
        text=tell_absence(config, finding),
        time=finding.end,
        camera=camera,
        cameras=tuple(cameras or config.cameras),
        page=get_page(camera, finding.start) if camera else "/review",
        facts={
            "rule": rule.name,
            "nobody": True,
            "start": finding.start,
            "end": finding.end,
        },
    )


def get_page(camera: str, moment: float, object_id: str | None = None) -> str:
    """Get the page that shows a moment, live or as a recording.

    Without a recording, it shows what's known about the object.
    """
    params = {"camera": camera, "time": f"{moment:.0f}"}

    if object_id:
        params["id"] = object_id

    return f"/moment?{urlencode(params)}"


def _describe_problem(problem: Problem | None) -> dict[str, Any] | None:
    # Local mode isn't one. And if it's off again, it only looks like one until the next
    # message
    if problem is None or problem.trouble == Trouble.offline:
        return None

    return problem.model_dump(mode="json")


def _describe_entry(entry: Entry, cameras: Collection[str]) -> dict[str, Any]:
    message = entry.message
    return {
        "id": entry.id,
        "title": message.title,
        "text": message.text,
        "time": message.time,
        "kind": message.kind,
        "camera": message.camera,
        # it goes with its camera
        "picture": message.picture_path if message.camera in cameras else "",
        "page": message.page,
        "deliveries": [one.model_dump(mode="json") for one in entry.deliveries],
    }


def _is_private(channels: ChannelsConfig, channel: ChannelEnum) -> bool:
    """Tell whether nobody outside of the own network can read the messages."""
    if channel in CLOUD:
        return False

    if channel == ChannelEnum.push:
        # they go through the makers of the browsers, but only the device that gets
        # one can read it, and the picture isn't in it
        return True

    url = _get_url(channels, channel)
    return not url or is_nearby(url)


def _get_url(channels: ChannelsConfig, channel: ChannelEnum) -> str:
    """Get the address of a channel that can be in the own network, empty without one."""
    if channel == ChannelEnum.ntfy:
        return channels.ntfy.url

    return channels.webhook.url or ""


def _get_picture_file(entry: Entry) -> str:
    return os.path.join(MESSAGES_DIR, str(entry.message.camera), f"{entry.id}.jpg")


def _write_picture(id: str, message: Message) -> str:
    """Keep the picture of a message, and get where the web server has it."""
    if message.picture is None or message.camera is None:
        return ""

    folder = os.path.join(MESSAGES_DIR, message.camera)

    try:
        os.makedirs(folder, exist_ok=True)

        with open(os.path.join(folder, f"{id}.jpg"), "wb") as file:
            file.write(message.picture)
    except OSError as error:
        logger.error(f"Unable to keep the picture of a message: {error.strerror}")
        return ""

    return f"/clips/messages/{message.camera}/{id}.jpg"


def _read_picture(entry: Entry) -> bytes | None:
    if not entry.message.picture_path:
        return None

    try:
        with open(_get_picture_file(entry), "rb") as file:
            return file.read()
    except OSError:
        return None


def _remove_file(file: str) -> None:
    try:
        os.unlink(file)
    except FileNotFoundError:
        # many messages have no picture
        pass
    except OSError as error:
        logger.warning(f"Unable to remove {file}: {error.strerror}")
