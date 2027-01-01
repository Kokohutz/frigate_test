"""What devices and a GPU at Modal tell about sounds, as they send it."""

from typing import Annotated, Self

from pydantic import BaseModel, Field, model_validator

from frigate.sounds.kinds import KINDS, SoundEnum

Share = Annotated[float, Field(ge=0, le=1)]
# recordings take ten seconds, and never more than a few minutes
Seconds = Annotated[float, Field(ge=0, le=3600)]
Level = Annotated[float, Field(ge=-200, le=20)]


class HeardBody(BaseModel):
    """What can be heard in a recording."""

    loudness: Level = Field(description="dBFS of its loudest second")
    sounds: dict[SoundEnum, tuple[Share, Seconds, Seconds]] = Field(
        max_length=len(KINDS),
        description="How likely each sound is, and from when to when it can be heard, in seconds since the start",
    )

    @model_validator(mode="after")
    def check_times(self) -> Self:
        if any(start > end for _, start, end in self.sounds.values()):
            raise ValueError("Sounds can't end before they start")

        return self
