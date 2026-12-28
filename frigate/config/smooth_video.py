"""Configuration for showing videos with more pictures per second than cameras send."""

from pydantic import Field

from .base import FrigateBaseModel

__all__ = ["SmoothVideoConfig"]


class SmoothVideoConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=True,
        title="Offer smooth motion",
        description="Adds a button to the live view of a camera and to recordings. Phones and computers with a GPU then calculate the pictures between those of the camera, up to 60 per second. The server has no work with it, and nothing is saved.",
    )
    by_default: bool = Field(
        default=False,
        title="On from the start",
        description="Smooth motion starts on every device that has a GPU, until somebody turns it off there. Otherwise, everybody turns it on for their own device.",
    )
