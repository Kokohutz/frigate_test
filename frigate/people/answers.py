"""What devices and a GPU at Modal tell about people, as they send it."""

import base64
import binascii
from collections.abc import Callable
from typing import Annotated, Self

import numpy as np
from pydantic import AfterValidator, BaseModel, Field, model_validator

from frigate.people import store
from frigate.people.matching import Description, Face


def _expect(count: int) -> Callable[[str], str]:
    """Check that a text holds that many numbers with 32 bits each, as base64."""

    def check(text: str) -> str:
        try:
            values = _decode(text)
        except binascii.Error as e:
            raise ValueError("It has to be base64") from e

        if len(values) != count or not np.isfinite(values).all() or not values.any():
            raise ValueError(f"It has to be {count} numbers")

        return text

    return check


def _decode(text: str) -> np.ndarray:
    data = base64.b64decode(text, validate=True)
    return np.frombuffer(data[: len(data) // 4 * 4], "<f4")


FaceNumbers = Annotated[
    str, Field(max_length=1000), AfterValidator(_expect(store.FACE_LENGTH))
]
ClothesNumbers = Annotated[
    str, Field(max_length=2000), AfterValidator(_expect(store.CLOTHES_LENGTH))
]
Share = Annotated[float, Field(ge=0, le=1)]
# left, top, right and bottom, as shares of the whole picture
Box = tuple[Share, Share, Share, Share]


class FaceBody(BaseModel):
    numbers: FaceNumbers = Field(
        description="128 numbers with 32 bits each, as base64, just as they come from the model"
    )
    width: float = Field(ge=0, le=10000, description="How wide it is, in pixels")
    detail: float = Field(
        ge=0,
        le=1000,
        description="How much of it can be seen, around 0.3 if it's sharp",
    )
    box: Box = Field(
        description="Where it is: left, top, right and bottom, as shares of the picture"
    )


class DescriptionBody(BaseModel):
    box: Box | None = Field(
        default=None, description="Where they are, which a face can't do without"
    )
    clothes: ClothesNumbers | None = Field(
        default=None, description="256 numbers with 32 bits each, as base64"
    )
    face: FaceBody | None = None

    @model_validator(mode="after")
    def check_box(self) -> Self:
        if self.face is not None and self.box is None:
            raise ValueError("A face needs the box of whoever has it")

        return self

    def unpack(self) -> Description:
        clothes = None if self.clothes is None else _decode(self.clothes)

        if self.face is None or self.box is None:
            return Description(clothes, None)

        numbers, width, detail = self.face.numbers, self.face.width, self.face.detail
        left, _, right, _ = self.box
        place = (*self.face.box, left, right)
        return Description(clothes, Face(_decode(numbers), width, detail, place))
