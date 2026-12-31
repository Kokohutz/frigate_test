"""What the rules find."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from frigate.config.messages import MessageRuleConfig
from frigate.messages.picture import Shot


@dataclass(frozen=True)
class Finding:
    """Somebody did what a rule is about."""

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
    # how many others there have been since the last message
    more: int = 0
    shot: Shot | None = None
    # as JPEG, if somebody was only recognized after they had left
    picture: bytes | None = None


@dataclass(frozen=True)
class Absence:
    """Nobody did what a rule is about, although somebody should have."""

    rule: MessageRuleConfig
    start: float
    end: float
    # for how many seconds the cameras didn't work
    gap: float = 0.0
