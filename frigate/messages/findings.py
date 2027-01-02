"""What the rules find."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from frigate.config.messages import MessageRuleConfig
from frigate.messages.picture import Shot


@dataclass(frozen=True)
class Finding:
    """Somebody did what a rule is about, or it could be heard."""

    rule: MessageRuleConfig
    camera: str
    object_id: str
    label: str
    name: str | None
    plate: str | None
    time: float
    zones: tuple[str, ...] = ()
    # what's unusual about it, if anything is
    unusual: Mapping[str, Any] | None = None
    # the color and the type of a vehicle, or what kind of animal it is, if it's known
    looks: Mapping[str, str] = field(default_factory=dict)
    # how many others there have been since the last message
    more: int = 0
    shot: Shot | None = None
    # as JPEG, if nobody is there anymore who it could show
    picture: bytes | None = None


@dataclass(frozen=True)
class Absence:
    """Nobody did what a rule is about, although somebody should have."""

    rule: MessageRuleConfig
    start: float
    end: float
    # for how many seconds the cameras didn't work
    gap: float = 0.0
    # When people without a name came in that time, if it's about somebody with one
    nameless: tuple[float, ...] = ()
