"""Configuration for moving older recordings to a second disk."""

import os
from typing import Any

from pydantic import Field, field_validator

from .base import FrigateBaseModel

__all__ = ["SecondDiskConfig", "from_storage_tiers"]


class SecondDiskConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=False,
        title="Move older recordings",
        description="New recordings always go to the first disk, the one of /media/frigate. Older ones move to the second disk by themselves and still play from there. How long recordings are kept doesn't change.",
    )
    path: str = Field(
        default="",
        title="Folder of the second disk",
        description="Where the second disk is found inside the container, for example /media/second_disk. Frigate makes a folder named recordings there.",
    )
    after_days: int = Field(
        default=7,
        ge=0,
        le=3650,
        title="Days on the first disk",
        description="Recordings move when they are this many days old, or earlier if the first disk gets full. With 0, they move within an hour or two.",
    )
    hour: int | None = Field(
        default=None,
        ge=0,
        le=23,
        title="Only once a day",
        description="Recordings only move at this hour of the server's clock, from 0 to 23, so that a hard disk can sleep the rest of the day. Without it, they move every hour.",
    )
    first_max_gb: int | None = Field(
        default=None,
        ge=1,
        title="Limit for the first disk (GB)",
        description="Recordings move earlier if they would take more than this on the first disk. This leaves room for other programs.",
    )
    max_gb: int | None = Field(
        default=None,
        ge=1,
        title="Limit for the second disk (GB)",
        description="The oldest recordings are deleted if they would take more than this on the second disk. This leaves room for other things.",
    )

    @field_validator("path")
    @classmethod
    def validate_path(cls, path: str) -> str:
        return tidy_path(path)


def tidy_path(path: str) -> str:
    path = path.strip()
    return os.path.normpath(path) if path else ""


def from_storage_tiers(tiers: Any) -> dict[str, Any]:
    """The settings of storage_tiers, which this replaces, in the new words.

    The service behind them got its settings from environment variables, so
    those count, too.
    """
    settings: dict[str, Any] = {}

    if isinstance(tiers, dict):
        hot, cold = tiers.get("hot"), tiers.get("cold")

        if "enabled" in tiers:
            settings["enabled"] = tiers["enabled"]
        if isinstance(cold, dict) and cold.get("path"):
            settings["path"] = cold["path"]
        if isinstance(hot, dict) and hot.get("max_days") is not None:
            settings["after_days"] = hot["max_days"]
        if isinstance(hot, dict) and hot.get("max_gb") is not None:
            settings["first_max_gb"] = hot["max_gb"]

    if path := os.environ.get("COLD_PATH"):
        settings |= {"enabled": True, "path": path}

        for name, key in (
            ("HOT_MAX_DAYS", "after_days"),
            ("HOT_MAX_GB", "first_max_gb"),
        ):
            value = os.environ.get(name, "")

            if value.isdigit():
                settings[key] = int(value)

    return settings
