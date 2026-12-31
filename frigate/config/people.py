"""Configuration for recognizing people."""

from pydantic import Field

from .base import FrigateBaseModel

__all__ = ["PeopleConfig"]


class PeopleConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=False,
        title="Recognize people",
        description="Compare the faces and clothes of people with those of everyone who has a name. Devices of admins do that while they show the UI, and a GPU at Modal if you use one. The server only compares some numbers about each face and the clothes. It keeps no other pictures than those there are anyway.",
    )
    name_by_face: bool = Field(
        default=True,
        title="Give names by itself",
        description="Someone whose face is clearly that of a person with a name gets this name right away. If it's less clear, or if only the clothes are the same, the UI asks you.",
    )
