"""Configuration for going over recordings again."""

from pydantic import Field

from .base import FrigateBaseModel

__all__ = ["SecondLookConfig"]


class SecondLookConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=True,
        title="Take a second look",
        description="Go over recordings with motion again, with a better model or in full resolution, and save the objects that live detection has missed. Devices of admins do that while they show the UI, so it costs the server next to nothing.",
    )
    days: int = Field(
        default=7,
        ge=1,
        le=365,
        title="Days to go back",
        description="Older recordings are left as they are. The newest ones come first.",
    )
