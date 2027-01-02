"""Configuration for sentences that a camera says."""

from enum import Enum
from typing import Annotated

from pydantic import Field, StringConstraints

from .base import FrigateBaseModel

__all__ = ["SpeakingConfig", "VoiceEnum"]

# also what the web app lets somebody type
LONGEST_SENTENCE = 300
MOST_SENTENCES = 30


class VoiceEnum(str, Enum):
    edith = "edith"
    iris = "iris"
    otis = "otis"
    danny = "danny"


class SpeakingConfig(FrigateBaseModel):
    voice: VoiceEnum = Field(
        default=VoiceEnum.iris,
        title="Voice",
        description="Who says typed sentences through the speaker of a camera. Edith and Iris are women's voices, Otis and Danny men's.",
    )
    sentences: list[
        Annotated[
            str,
            StringConstraints(
                strip_whitespace=True, min_length=1, max_length=LONGEST_SENTENCE
            ),
        ]
    ] = Field(
        default=[
            "Please leave the package at the door. Thank you!",
            "I'll be there in a moment.",
            "Nobody is at home right now. Please come back later.",
            "No, thank you. Have a nice day!",
            "You are being recorded. Please leave the property.",
        ],
        max_length=MOST_SENTENCES,
        title="Ready-made sentences",
        description="What can be said with a single click. The voices speak English.",
    )
