"""Configuration for reading license plates in recordings and while somebody watches."""

from pydantic import Field

from ..base import FrigateBaseModel

__all__ = ["PlatesConfig"]


class PlatesConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=False,
        title="Read license plates",
        description="Devices of admins read them while they show the UI, and Modal if you use it. The server itself doesn't.",
    )
