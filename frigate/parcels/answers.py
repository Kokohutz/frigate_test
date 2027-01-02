"""What devices and the GPU at Modal tell about places that have changed, as they send it."""

from typing import Annotated, Self

from pydantic import BaseModel, Field, model_validator

# more of them only change if it's something else, like the light
MAX_PLACES = 12

Share = Annotated[float, Field(ge=0, le=1)]


class PlaceBody(BaseModel):
    """A place that looks different from before."""

    box: tuple[Share, Share, Share, Share] = Field(
        description="Its left, top, right and bottom side as shares of the picture"
    )
    before: Share = Field(
        description="How certain it is that a package or a bag was there before"
    )
    after: Share = Field(description="How certain it is that one is there now")

    @model_validator(mode="after")
    def check_sides(self) -> Self:
        left, top, right, bottom = self.box

        if left >= right or top >= bottom:
            raise ValueError("The sides of the box are in the wrong order")

        return self


Places = Annotated[list[PlaceBody], Field(max_length=MAX_PLACES)]
