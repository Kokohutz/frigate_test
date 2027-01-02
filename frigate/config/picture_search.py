"""Configuration for finding pictures by words."""

from pydantic import Field

from .base import FrigateBaseModel

__all__ = ["PictureSearchConfig"]


class PictureSearchConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=False,
        title="Search by words",
        description="Finds tracked objects by what you say about them, like a red pickup truck, and those that look like another one. Devices of admins look at each saved picture once while they show the UI, and a GPU at Modal if you use one. Your own device gets the words ready. The server only compares numbers.",
    )
