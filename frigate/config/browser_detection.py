"""Configuration for object detection on the devices that show the UI."""

from pydantic import Field

from .base import FrigateBaseModel

__all__ = ["BrowserDetectionConfig"]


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
