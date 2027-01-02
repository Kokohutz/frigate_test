"""What devices and a small machine at Modal tell about license plates, as they send it."""

import base64
import binascii
from typing import Annotated

import numpy as np
from pydantic import AfterValidator, BaseModel, Field

from frigate.plates.reading import CHARACTERS, MAX_LENGTH, Look

SIZE = MAX_LENGTH * len(CHARACTERS)
MAX_LOOKS = 12
MAX_PICTURE = 24 * 1024

# how the kinds of pictures that browsers can make begin
KINDS = {b"\xff\xd8\xff": "image/jpeg", b"RIFF": "image/webp"}


def _decode(text: str) -> bytes:
    try:
        return base64.b64decode(text, validate=True)
    except binascii.Error as e:
        raise ValueError("It has to be base64") from e


def _check_shares(text: str) -> str:
    if len(_decode(text)) != SIZE:
        raise ValueError(f"It has to be {SIZE} bytes")

    return text


def _check_picture(text: str) -> str:
    if get_kind(_decode(text)) is None:
        raise ValueError("It has to be a JPEG or WebP picture")

    return text


def get_kind(picture: bytes) -> str | None:
    """Tell what kind of picture it is, or None for anything else."""
    return next((KINDS[start] for start in KINDS if picture.startswith(start)), None)


class LookBody(BaseModel):
    shares: Annotated[
        str, Field(max_length=SIZE * 2), AfterValidator(_check_shares)
    ] = Field(
        description="How likely each character is at each place from 0 to 255, as base64"
    )
    width: float = Field(
        gt=0, le=10000, description="How wide the plate is in the picture, in pixels"
    )

    def unpack(self) -> Look:
        shares = np.frombuffer(_decode(self.shares), np.uint8)
        return Look(
            shares.reshape(MAX_LENGTH, len(CHARACTERS)).astype(np.float32) / 255,
            self.width,
        )


class PlateBody(BaseModel):
    """What can be read on the license plate of a vehicle."""

    looks: list[LookBody] = Field(
        max_length=MAX_LOOKS,
        description="One for each picture in which the vehicle has a plate",
    )
    picture: (
        Annotated[
            str, Field(max_length=MAX_PICTURE * 4 // 3), AfterValidator(_check_picture)
        ]
        | None
    ) = Field(
        default=None, description="The plate where it's the widest, as base64 of a file"
    )

    def unpack(self) -> tuple[list[Look], bytes | None]:
        picture = None if self.picture is None else _decode(self.picture)
        return [look.unpack() for look in self.looks], picture
