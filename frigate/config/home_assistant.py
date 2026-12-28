"""Configuration for Home Assistant: what appears there by itself."""

import re
from urllib.parse import urlsplit

from pydantic import Field, field_validator

from .base import FrigateBaseModel

__all__ = ["HomeAssistantConfig"]

_TOPIC = re.compile(r"^[A-Za-z0-9_-]+(/[A-Za-z0-9_-]+)*$")


class HomeAssistantConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=False,
        title="Show the cameras in Home Assistant",
        description="Each camera becomes a device there, with its picture, what it sees and its switches. Both need the same MQTT broker.",
    )
    cameras: list[str] = Field(
        default_factory=list,
        title="Cameras",
        description="Empty means all cameras.",
    )
    stays: int = Field(
        default=30,
        ge=1,
        le=86400,
        title="Somebody stays (seconds)",
        description="After that long, Home Assistant is told that somebody stays, for example at the door. It also always knows for how long they've been there.",
    )
    pictures: bool = Field(
        default=True,
        title="With pictures",
        description="Sends a picture of each camera now and then, and whenever there's an alert. Everybody who can use the broker can see them.",
    )
    picture_interval: int = Field(
        default=60,
        ge=5,
        le=3600,
        title="New picture every (seconds)",
        description="More often costs more of the CPU.",
    )
    address: str = Field(
        default="",
        title="Address of Frigate",
        description="Links in Home Assistant lead there, for example https://192.168.1.20:8971. Empty means the address that messages use, or else no links.",
    )
    discovery_prefix: str = Field(
        default="homeassistant",
        title="Discovery prefix",
        description="Only needs a change if it has been changed in Home Assistant.",
    )

    @field_validator("address")
    @classmethod
    def _check_address(cls, address: str) -> str:
        if not (address := address.strip().rstrip("/")):
            return ""

        parts = urlsplit(address)

        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("the address must start with http:// or https://")

        return address

    @field_validator("discovery_prefix")
    @classmethod
    def _check_prefix(cls, prefix: str) -> str:
        if not _TOPIC.match(prefix := prefix.strip().strip("/")):
            raise ValueError("a prefix only has letters, digits, - and _")

        return prefix
