"""What devices and a small machine at Modal tell about sounds, as they send it."""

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


class LiveBody(BaseModel):
    """What can be heard live."""

    model: str = Field(max_length=40, description="What has listened")
    rate: int = Field(
        ge=1, le=384000, description="Samples per second that the camera sends"
    )
    loudness: Level = Field(description="dBFS of the loudest second")
    sounds: dict[SoundEnum, tuple[Share, Seconds, Seconds]] = Field(
        max_length=len(KINDS),
        description="How likely each sound is, and how many seconds ago it has started and could be heard the last time",
    )

    @model_validator(mode="after")
    def check_times(self) -> Self:
        if any(started < ended for _, started, ended in self.sounds.values()):
            raise ValueError("Sounds can't end before they start")

        return self
