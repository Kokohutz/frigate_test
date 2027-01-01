"""The sounds that can be recognized.

Their names are the same as those of the live detection of sounds on the server, see
audio-labelmap.txt. So events, messages and Home Assistant treat both alike.

The model says for 527 kinds of sounds how likely they are in a recording. For some of
them, such as breaking glass, it hardly ever says more than a few percent, even when it's
right. So each one has its own limit, which was chosen with 4,608 clips of AudioSet
(https://research.google.com/audioset) that the model hasn't learned from, once in good
quality, once like the microphone of a telephone, and once far away with echo and noise,
and with 8.7 hours of ordinary sound from streets and a living room with children.
"""

from enum import StrEnum
from typing import NamedTuple


class SoundEnum(StrEnum):
    """What somebody can have recognized."""

    fire_alarm = "fire_alarm"
    co_alarm = "co_alarm"
    shatter = "shatter"
    siren = "siren"
    car_alarm = "car_alarm"
    crying = "crying"
    bark = "bark"
    meow = "meow"
    yell = "yell"
    honk = "honk"
    gunshot = "gunshot"
    doorbell = "doorbell"
    knock = "knock"
    speech = "speech"


class Kind(NamedTuple):
    """What a sound is called, and how it's recognized."""

    # in messages
    name: str
    # the numbers of the model's classes, the likeliest one counts. Without any, the
    # rhythm alone tells
    classes: tuple[int, ...]
    # from which likelihood on it counts
    limit: float
    # the same for a microphone that leaves out high tones, if that makes a difference
    dull_limit: float | None = None
    # which score it needs when somebody listens live, see get_live_limit
    live_score: float = 0.7
    # whether somebody has to know right away
    is_alarm: bool = False


KINDS = {
    SoundEnum.fire_alarm: Kind("Smoke alarm", (399, 400), 0.1, is_alarm=True),
    SoundEnum.co_alarm: Kind("CO alarm", (), 1, is_alarm=True),
    SoundEnum.shatter: Kind("Breaking glass", (443,), 0.02, 0.005, is_alarm=True),
    SoundEnum.siren: Kind("Siren", (323, 324, 325, 396, 397), 0.3),
    SoundEnum.car_alarm: Kind("Car alarm", (310,), 0.04, live_score=0.8),
    SoundEnum.crying: Kind("Crying baby", (23,), 0.12, live_score=0.8),
    SoundEnum.bark: Kind("Barking dog", (75, 76, 77, 78), 0.12, live_score=0.8),
    SoundEnum.meow: Kind("Meowing cat", (83, 85), 0.5, live_score=0.8),
    SoundEnum.yell: Kind("Shouting", (8, 11, 13, 14), 0.2),
    SoundEnum.honk: Kind("Car horn", (308, 309), 0.15, live_score=0.8),
    SoundEnum.gunshot: Kind("Gunshot", (426, 427, 428, 429, 430), 0.4),
    SoundEnum.doorbell: Kind("Doorbell", (355, 356), 0.08),
    SoundEnum.knock: Kind("Knocking", (359,), 0.2, live_score=0.8),
    SoundEnum.speech: Kind("Talking", (0,), 0.5),
}

# the others are heard every day at many places
DEFAULT_SOUNDS = [
    SoundEnum.fire_alarm,
    SoundEnum.co_alarm,
    SoundEnum.shatter,
    SoundEnum.siren,
    SoundEnum.car_alarm,
    SoundEnum.crying,
    SoundEnum.bark,
]

# These sound alike, so one of them is sometimes taken for both. It's only the other one if
# that one is so much surer, or goes on for so many times as long and isn't much less sure.
# In the clips of AudioSet, nearly half of the wrong second names are gone then, and hardly
# any of the right ones
ALIKE = {
    SoundEnum.siren: SoundEnum.car_alarm,
    SoundEnum.car_alarm: SoundEnum.siren,
}
SURER = 0.1
LONGER = 2

# samples per second. With less, there are no tones above 6 kHz
MIN_BRIGHT_RATE = 12000
# what's said about a sound that is just likely enough
SCORE_AT_LIMIT = 0.6


def _get_odds(likelihood: float) -> float:
    """Tell how many times likelier something is than not."""
    return likelihood / max(1e-6, 1 - likelihood)


def get_limit(label: SoundEnum, rate: int) -> float:
    """From which likelihood on a sound counts.

    Args:
        label: The sound
        rate: How many samples per second the recording has
    """
    kind = KINDS[label]
    is_dull = rate < MIN_BRIGHT_RATE and kind.dull_limit is not None
    return kind.dull_limit if is_dull and kind.dull_limit else kind.limit


def get_live_limit(label: SoundEnum, rate: int) -> float:
    """From which likelihood on a sound counts for somebody who listens live.

    Much sounds like something else for a few seconds. So whoever listens live has to be
    surer than with a recording, both about the last 3 seconds and about the last 5. In five
    hours of ordinary sound, it took nothing for something else on streets then, and two
    sounds an hour in a living room with children. Of those that can be recognized in the
    recording later, three of four are known after 5 seconds.

    Args:
        label: The sound
        rate: How many samples per second the camera sends
    """
    odds = (
        _get_odds(get_limit(label, rate))
        * _get_odds(KINDS[label].live_score)
        / _get_odds(SCORE_AT_LIMIT)
    )
    return odds / (1 + odds)


def get_score(likelihood: float, limit: float) -> float:
    """Tell how sure it is, in a way that means the same for all sounds.

    What the model says can't be compared, as it's hardly ever sure about some of them.
    So this goes by how much likelier it is than it has to be.

    Args:
        likelihood: What the model says
        limit: From which likelihood on it counts

    Returns:
        SCORE_AT_LIMIT for a sound that is just likely enough, and up to 1 for others
    """
    odds = _get_odds(likelihood) / _get_odds(limit) * _get_odds(SCORE_AT_LIMIT)
    return round(odds / (1 + odds), 4)


def is_alarm(label: str) -> bool:
    """Whether somebody has to know about a sound right away."""
    return label in KINDS and KINDS[SoundEnum(label)].is_alarm


def get_name(label: str) -> str:
    """Get what people call a sound, also one that only the live detection knows."""
    if label in KINDS:
        return KINDS[SoundEnum(label)].name

    return label.replace("_", " ").capitalize()
