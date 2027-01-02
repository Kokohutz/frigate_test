"""Configuration for noticing packages that somebody has left or taken."""

from pydantic import Field

from ..base import FrigateBaseModel

__all__ = ["PackagesConfig"]


class PackagesConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=False,
        title="Notice packages",
        description="Devices of admins compare what it looks like before and after somebody was there, while they show the UI, and Modal if you use it. The server itself doesn't.",
    )
