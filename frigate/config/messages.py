"""Configuration for messages: what Frigate tells people about, and where it does."""

import os
import re
from enum import Enum
from typing import Annotated, Any, Self

from pydantic import BeforeValidator, Field, field_validator, model_validator

from frigate.pictures.kinds import GROUPS
from frigate.sounds.kinds import SoundEnum
from frigate.util.env import EnvString
from frigate.util.time import get_normalized_tz_name

from .base import FrigateBaseModel

__all__ = [
    "ChannelEnum",
    "ChannelsConfig",
    "LineDirectionEnum",
    "MessageProblemsConfig",
    "MessageRuleConfig",
    "MessagesConfig",
    "WeekdayEnum",
    "from_event_router",
    "read_places",
]

_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

# as shares of the picture's width and height
Place = tuple[float, float]


class ChannelEnum(str, Enum):
    """Where messages can go."""

    push = "push"
    telegram = "telegram"
    discord = "discord"
    slack = "slack"
    ntfy = "ntfy"
    webhook = "webhook"


class LineDirectionEnum(str, Enum):
    """Which way somebody crosses a line, seen from its first end to its second one."""

    any = "any"
    left = "left"
    right = "right"


class WeekdayEnum(str, Enum):
    monday = "monday"
    tuesday = "tuesday"
    wednesday = "wednesday"
    thursday = "thursday"
    friday = "friday"
    saturday = "saturday"
    sunday = "sunday"


def _tidy_secret(value: Any) -> Any:
    # the numbers of chats look like numbers in YAML
    text = str(value) if isinstance(value, int) else value
    # something that was pasted often has a space or a line break at its end
    return (text.strip() or None) if isinstance(text, str) else text


Secret = Annotated[EnvString | None, BeforeValidator(_tidy_secret)]


def check_hhmm(value: str) -> str:
    if value and not _HHMM.match(value):
        raise ValueError("time must be HH:MM in 24 hour format")

    return value


def check_timezone(name: str) -> str:
    name = name.strip()
    return get_normalized_tz_name(name) if name else ""


def read_places(text: str) -> tuple[Place, ...]:
    """Read places on a picture, which are written like the ones of zones.

    Raises:
        ValueError: If that's something else, or some are outside of the picture
    """
    if not text.strip():
        return ()

    values = [float(value) for value in text.split(",")]

    if len(values) % 2:
        raise ValueError("each place needs an x and a y")

    if not all(0 <= value <= 1 for value in values):
        raise ValueError("places must be shares of the picture, from 0 to 1")

    return tuple(zip(values[::2], values[1::2]))


class TelegramConfig(FrigateBaseModel):
    bot_token: Secret = Field(
        default=None,
        title="Bot token",
        description="BotFather gives you one in Telegram when you make a bot. This can also be a variable such as {FRIGATE_TELEGRAM_TOKEN}.",
    )
    chat_id: Secret = Field(
        default=None,
        title="Chat",
        description="The number of the chat or group that gets the messages.",
    )


class DiscordConfig(FrigateBaseModel):
    webhook_url: Secret = Field(
        default=None,
        title="Webhook URL",
        description="Discord makes one in the settings of a channel, under Integrations. This can also be a variable such as {FRIGATE_DISCORD_URL}.",
    )


class SlackConfig(FrigateBaseModel):
    webhook_url: Secret = Field(
        default=None,
        title="Webhook URL",
        description="The address of an incoming webhook. Slack only gets the text, without the picture. This can also be a variable such as {FRIGATE_SLACK_URL}.",
    )


class NtfyConfig(FrigateBaseModel):
    url: EnvString = Field(
        default="https://ntfy.sh",
        title="Server",
        description="The public server, or your own.",
    )
    topic: Secret = Field(
        default=None,
        title="Topic",
        description="Whoever knows it can read the messages, so choose one that's hard to guess.",
    )
    token: Secret = Field(
        default=None,
        title="Access token",
        description="Only for topics that need one. This can also be a variable such as {FRIGATE_NTFY_TOKEN}.",
    )


class WebhookConfig(FrigateBaseModel):
    url: Secret = Field(
        default=None,
        title="URL",
        description="Gets each message as JSON, with the picture in it. This can also be a variable such as {FRIGATE_WEBHOOK_URL}.",
    )


class ChannelsConfig(FrigateBaseModel):
    telegram: TelegramConfig = Field(default_factory=TelegramConfig, title="Telegram")
    discord: DiscordConfig = Field(default_factory=DiscordConfig, title="Discord")
    slack: SlackConfig = Field(default_factory=SlackConfig, title="Slack")
    ntfy: NtfyConfig = Field(default_factory=NtfyConfig, title="ntfy")
    webhook: WebhookConfig = Field(default_factory=WebhookConfig, title="Webhook")


class MessageRuleConfig(FrigateBaseModel):
    name: str = Field(
        min_length=1,
        max_length=80,
        title="Name",
        description="Messages start with it, for example Someone at the door at night.",
    )
    enabled: bool = Field(default=True, title="Enabled")
    objects: list[str] = Field(
        default_factory=list,
        title="Objects",
        description="Labels such as person or car. Empty means everything that's tracked.",
    )
    sounds: list[SoundEnum] = Field(
        default_factory=list,
        title="Sounds",
        description="What can be heard, such as siren or bark, instead of objects.",
    )
    names: list[str] = Field(
        default_factory=list,
        title="Names",
        description="Only these people or number plates, as soon as they are recognized.",
    )
    strangers: bool = Field(
        default=False,
        title="Only strangers",
        description="Only people whose face isn't like that of anybody with a name, and vehicles whose license plate has no name.",
    )
    looks: list[str] = Field(
        default_factory=list,
        title="Looks like",
        description="Only vehicles of these colors and types, such as red or pickup, and only these animals, such as fox. Needs the search by words, which finds that out.",
    )
    cameras: list[str] = Field(
        default_factory=list,
        title="Cameras",
        description="Empty means all cameras.",
    )
    zones: list[str] = Field(
        default_factory=list,
        title="Zones",
        description="Only who gets into one of these zones. Empty means anywhere.",
    )
    line: str = Field(
        default="",
        title="Line",
        description="Only who crosses this line, given as x1,y1,x2,y2 in shares of the picture. It needs exactly one camera.",
    )
    direction: LineDirectionEnum = Field(
        default=LineDirectionEnum.any,
        title="Direction",
        description="Which side of the line they go to, seen from its first point to its second one.",
    )
    area: str = Field(
        default="",
        title="Area",
        description="Only who gets into this area, given by its corners like a zone. It needs exactly one camera.",
    )
    stays: int = Field(
        default=0,
        ge=0,
        le=86400,
        title="Stays (seconds)",
        description="Only who stays for at least that long.",
    )
    only_unusual: bool = Field(
        default=False,
        title="Only if it's unusual",
        description="Only what hardly ever happens in front of the camera.",
    )
    nobody: bool = Field(
        default=False,
        title="If nobody comes",
        description="The other way round: a message at the end of the time if nothing like that has happened since its start.",
    )
    start: str = Field(
        default="",
        title="From",
        description="Time of the day as HH:MM. The time may go on after midnight.",
    )
    end: str = Field(default="", title="Until", description="Time of the day as HH:MM.")
    days: list[WeekdayEnum] = Field(
        default_factory=list,
        title="Days",
        description="Empty means every day. What's after midnight belongs to the day before.",
    )
    pause: int = Field(
        default=5,
        ge=0,
        le=1440,
        title="Pause (minutes)",
        description="After a message, there's no other one about the same camera for that long.",
    )
    picture: bool = Field(default=True, title="With a picture")
    channels: list[ChannelEnum] = Field(
        default_factory=lambda: [ChannelEnum.push], title="Where to"
    )

    _check_times = field_validator("start", "end")(check_hhmm)

    @field_validator("looks")
    @classmethod
    def _check_looks(cls, looks: list[str]) -> list[str]:
        if unknown := [look for look in looks if look not in GROUPS]:
            raise ValueError(f"nobody can tell what looks like {', '.join(unknown)}")

        return looks

    @field_validator("name")
    @classmethod
    def _tidy_name(cls, name: str) -> str:
        if not (name := " ".join(name.split())):
            raise ValueError("a rule needs a name")

        return name

    @model_validator(mode="after")
    def _check_rule(self) -> Self:
        if self.sounds and (
            self.objects
            or self.names
            or self.strangers
            or self.looks
            or self.zones
            or self.line
            or self.area
            or self.stays
            or self.only_unusual
            or self.nobody
        ):
            # nobody knows where it came from either
            raise ValueError(
                "a rule about sounds can only have cameras and times next to them"
            )

        if self.strangers and (self.names or self.nobody):
            raise ValueError(
                "a rule about strangers can't have names or wait for nobody"
            )

        if self.looks and self.nobody:
            raise ValueError("a rule about looks can't wait for nobody")

        if self.line and len(set(read_places(self.line))) != 2:
            raise ValueError("a line needs two ends")

        if self.area and len(set(read_places(self.area))) < 3:
            raise ValueError("an area needs at least three corners")

        if bool(self.zones) + bool(self.line) + bool(self.area) > 1:
            raise ValueError("a rule can have zones, a line or an area, but only one")

        if (self.line or self.area) and len(self.cameras) != 1:
            raise ValueError("a line or an area needs exactly one camera")

        if self.line and self.stays:
            raise ValueError("nobody can stay on a line")

        if bool(self.start) != bool(self.end):
            raise ValueError("a time needs both a start and an end")

        if self.start and self.start == self.end:
            raise ValueError("a time can't end when it starts")

        if self.nobody and not self.start:
            raise ValueError("it takes a time to tell that nobody came")

        return self


class MessageProblemsConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=False,
        title="Tell me about problems",
        description="For example if a camera is offline or a disk is full.",
    )
    channels: list[ChannelEnum] = Field(
        default_factory=lambda: [ChannelEnum.push], title="Where to"
    )


class MessagesConfig(FrigateBaseModel):
    rules: list[MessageRuleConfig] = Field(
        default_factory=list,
        title="Rules",
        description="What Frigate tells you about.",
    )
    problems: MessageProblemsConfig = Field(
        default_factory=MessageProblemsConfig,
        title="Problems",
        description="Messages about Frigate itself.",
    )
    channels: ChannelsConfig = Field(
        default_factory=ChannelsConfig,
        title="Channels",
        description="Where messages can go. The assistants use these, too.",
    )
    address: str = Field(
        default="",
        title="Address of Frigate",
        description="Links in messages lead there, for example https://frigate.example.com. Empty means no links.",
    )
    timezone: str = Field(
        default="",
        title="Time zone",
        description="The one that the times of the rules are in. Empty means the one of the web app, or else the server's.",
    )

    _check_timezone = field_validator("timezone")(check_timezone)

    @field_validator("rules")
    @classmethod
    def _check_names(cls, rules: list[MessageRuleConfig]) -> list[MessageRuleConfig]:
        names = [rule.name.casefold() for rule in rules]

        if len(names) != len(set(names)):
            raise ValueError("each rule needs a name of its own")

        return rules

    @field_validator("address")
    @classmethod
    def _check_address(cls, address: str) -> str:
        address = address.strip().rstrip("/")

        if address and not address.startswith(("http://", "https://")):
            raise ValueError("the address must start with http:// or https://")

        return address

    def uses(self, channel: ChannelEnum) -> bool:
        """Tell whether any messages go to a channel."""
        return (
            self.problems.enabled
            and channel in self.problems.channels
            or any(rule.enabled and channel in rule.channels for rule in self.rules)
        )


# the former names of the channels' settings, and the variables of the service
_FORMER: dict[str, dict[str, str]] = {
    "telegram": {
        "bot_token": "EVENT_ROUTER_TELEGRAM_TOKEN",
        "chat_id": "EVENT_ROUTER_TELEGRAM_CHAT_ID",
    },
    "discord": {"webhook_url": "EVENT_ROUTER_DISCORD_URL"},
    "slack": {"webhook_url": "EVENT_ROUTER_SLACK_URL"},
    "webhook": {"url": "EVENT_ROUTER_WEBHOOK_URL"},
}


def from_event_router(router: Any) -> dict[str, dict[str, Any]]:
    """The settings of event_router's destinations, as the ones of channels.

    Its service got them from environment variables, so those count, too.
    """
    sinks = router.get("sinks") if isinstance(router, dict) else None
    channels: dict[str, dict[str, Any]] = {}

    for channel, fields in _FORMER.items():
        sink = sinks.get(channel) if isinstance(sinks, dict) else None

        for field, variable in fields.items():
            value = sink.get(field) if isinstance(sink, dict) else None

            if value := value or os.environ.get(variable):
                channels.setdefault(channel, {})[field] = value

    return channels
