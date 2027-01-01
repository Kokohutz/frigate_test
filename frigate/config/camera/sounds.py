"""Configuration for recognizing sounds in recordings and while somebody watches."""

from pydantic import Field, field_validator

from frigate.sounds.kinds import DEFAULT_SOUNDS, SoundEnum

from ..base import FrigateBaseModel

__all__ = ["SoundsConfig"]


class SoundsConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=True,
        title="Recognize sounds",
        description="Find out what can be heard on a camera with a microphone. Devices of admins do that while they show the UI, and a GPU at Modal if you use one. The server itself only knows the beeps of smoke and CO alarms, which takes hardly any time.",
    )
    listen: list[SoundEnum] = Field(
        default=DEFAULT_SOUNDS,
        title="Sounds",
        description="The sounds that you want to know about. Smoke alarms, CO alarms and breaking glass show up as alerts.",
    )

    @field_validator("listen", mode="after")
    @classmethod
    def name_once(cls, listen: list[SoundEnum]) -> list[SoundEnum]:
        """Leave out what's there twice."""
        return list(dict.fromkeys(listen))
