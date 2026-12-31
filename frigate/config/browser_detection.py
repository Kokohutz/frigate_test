"""Configuration for object detection on the devices that show the UI."""

from enum import Enum

from pydantic import Field, field_validator

from .base import FrigateBaseModel

__all__ = ["BrowserDetectionConfig", "DetectionSourceEnum"]


class DetectionSourceEnum(str, Enum):
    """Who can find objects."""

    device = "device"
    modal = "modal"
    server = "server"


# a GPU at Modal has the best model, and the server can always do it
DEFAULT_ORDER = [
    DetectionSourceEnum.modal,
    DetectionSourceEnum.device,
    DetectionSourceEnum.server,
]


class BrowserDetectionConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=True,
        title="Detect on viewing devices",
        description="Let phones and computers find objects in the live view themselves, on their own GPU or CPU, and draw them on the video. Everyone can turn it off for their device.",
    )
    save: bool = Field(
        default=True,
        title="Save what they find",
        description="Let devices of admins also take over detections from the server while they show a live view, and point it to objects that it has missed. The server tracks and saves the results like its own.",
    )
    on_server: bool = Field(
        default=True,
        title="Detect on the server, too",
        description="Turn this off if the server is too weak for AI. It then loads no detection model at all, and only viewing devices and a GPU at Modal look for objects. While nobody watches, nothing is found until the next batch of recordings.",
    )
    order: list[DetectionSourceEnum] = Field(
        default=DEFAULT_ORDER,
        title="Who goes first",
        description="The first one that can find the objects does it: viewing devices (device), a GPU at Modal (modal), or this server (server). Those after the server aren't needed, unless it doesn't detect. With devices before Modal, a GPU only wakes up if they can't keep up, which saves credits.",
    )

    @field_validator("order", mode="after")
    @classmethod
    def complete_order(
        cls, order: list[DetectionSourceEnum]
    ) -> list[DetectionSourceEnum]:
        """Name everybody once, also those that were left out."""
        return list(dict.fromkeys([*order, *DEFAULT_ORDER]))

    @property
    def do_devices_help(self) -> bool:
        """Whether viewing devices also work for the server."""
        return self.enabled and self.save
