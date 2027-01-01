"""Listens to recordings just enough to tell which ones are worth a closer look.

It takes a model to name a sound, and the server leaves that to others. They can't listen
to everything if there's little time. So this rates each recording by how different it
sounds from the ten minutes before. That's not only about loudness. On a noisy street, a
siren far away isn't louder than the traffic, but other tones stand out. A window that
breaks is over after a moment, but nothing else starts so suddenly.

It also knows smoke and CO alarms, see frigate.sounds.rhythm.
"""

from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import NamedTuple

import numpy as np

from frigate.sounds.rhythm import (
    HOP,
    MAX_LENGTH,
    RATE,
    SIZE,
    WINDOW,
    Alarm,
    Beep,
    find_alarm,
    find_beeps,
    get_spectrum,
)

# the bands that are compared with each other get wider with their tone, like for an ear
BANDS = 24
LOWEST, HIGHEST = 200, 3900
# so many of them together tell how suddenly something starts
PART = 6
# steps of the spectrum that are put together, which are 64 ms
BLOCK = 8
# Some sounds are over after a moment, others go on. So what counts is the most remarkable
# block, and also the quarter of a second, the second and the four seconds that are
LENGTHS = (1, 4, 16, 64)

# how many recordings before tell what's usual, and how many there have to be at least
MAX_PAST = 60
MIN_PAST = 6
# Nothing is so steady that less than that many dB are remarkable
MIN_SPREAD = 1.0
# so many of the largest differences count, as a single one may come about by chance
LARGEST = 5

# so that it still counts as one that stands out a little
MIN_RATING = 0.001
# About every second recording is like that, but nine out of ten in which a model knows
# something. So it's worth it to listen to them later on
UNUSUAL = 2.0
# About one in six is like that, and is kept until somebody has listened to it, even if
# nothing moves in it
REMARKABLE = 3.0
# as long as nobody knows what's usual
UNKNOWN = UNUSUAL

# dBFS of the loudest block. Below that, there's nothing to hear, or no microphone
SILENCE = -66.0

# a recording follows another one if there are less seconds in between, since the names
# of the files only have whole ones
MAX_GAP = 1.5


def _find_edges() -> np.ndarray:
    """Divide the spectrum into bands."""

    def to_mel(frequency: float) -> float:
        return float(2595 * np.log10(1 + frequency / 700))

    mel = np.linspace(to_mel(LOWEST), to_mel(HIGHEST), BANDS + 1)
    frequencies = 700 * (10 ** (mel / 2595) - 1)
    return np.unique(np.round(frequencies * SIZE / RATE).astype(int))


EDGES = _find_edges()
WIDTHS = np.diff(EDGES)
# the power of the loudest possible tone in all parts of the spectrum together
FULL_SCALE = SIZE * float((WINDOW**2).sum()) / 4


class Heard(NamedTuple):
    """What a recording sounds like."""

    # how much it differs from those before, 0 if there's nothing to hear
    rating: float
    # dBFS of its loudest moment
    loudness: float
    # in seconds since the epoch
    alarm: Alarm | None


@dataclass
class _Camera:
    """What the last recordings of a camera have sounded like."""

    past: deque[np.ndarray] = field(default_factory=lambda: deque(maxlen=MAX_PAST))
    # when the last recording ended
    end: float = 0.0
    # how many seconds of sound there were until then
    position: float = 0.0
    # those of each band in the last seconds, by the seconds of sound before them
    beeps: list[list[Beep]] = field(default_factory=list)


class Ear:
    """Listens to the recordings of all cameras, one after the other."""

    def __init__(self) -> None:
        self.cameras: dict[str, _Camera] = {}

    def listen(self, name: str, start: float, samples: np.ndarray) -> Heard:
        """Find out what a recording sounds like.

        Args:
            name: The camera, whose recordings have to come in their order
            start: When it starts, in seconds since the epoch
            samples: Its sound, with 8,000 samples per second
        """
        camera = self.cameras.setdefault(name, _Camera())

        if len(samples) < SIZE + BLOCK * HOP:
            return Heard(0.0, SILENCE, None)

        spectrum = get_spectrum(samples)
        loudness = float(10 * np.log10(_get_loudest(spectrum) + 1e-10))
        alarm = self._find_alarm(camera, start, len(samples) / RATE, spectrum)
        traits = _describe(_get_levels(spectrum))
        rating = _rate(traits, camera.past) if loudness >= SILENCE else 0.0
        # Silence is usual too. Many cameras send nothing at all until it gets loud enough
        camera.past.append(traits)
        return Heard(rating, loudness, alarm)

    def forget(self, name: str) -> None:
        """Start over with a camera."""
        self.cameras.pop(name, None)

    def _find_alarm(
        self, camera: _Camera, start: float, length: float, spectrum: np.ndarray
    ) -> Alarm | None:
        """Look for the rhythm of an alarm, which may have begun in the last recording."""
        if abs(start - camera.end) > MAX_GAP:
            camera.beeps = []

        # the sound goes on without a break, unlike the times of the recordings
        position = camera.position
        since = position - MAX_LENGTH
        found = find_beeps(spectrum, position)
        before = camera.beeps or [[] for _ in found]
        camera.beeps = [
            [beep for beep in (*old, *new) if beep.start >= since]
            for old, new in zip(before, found, strict=True)
        ]
        camera.position = position + length
        camera.end = start + length

        for new, beeps in zip(found, camera.beeps, strict=True):
            # without a new one, it was over before, and somebody knows already
            if new and (alarm := find_alarm(beeps)):
                shift = start - position
                return alarm._replace(start=alarm.start + shift, end=alarm.end + shift)

        return None


def _get_loudest(spectrum: np.ndarray) -> float:
    """Get the power of the loudest block, compared to the loudest possible tone."""
    power = spectrum[:, EDGES[0] : EDGES[-1]].sum(1)
    blocks = power[: len(power) // BLOCK * BLOCK].reshape(-1, BLOCK).mean(1)
    return float(blocks.max() / FULL_SCALE)


def _get_levels(spectrum: np.ndarray) -> np.ndarray:
    """Find out how loud each band is in every block, in dB."""
    bands = np.add.reduceat(spectrum[:, : EDGES[-1]], EDGES[:-1], axis=1) / WIDTHS
    count = len(bands) // BLOCK
    blocks = bands[: count * BLOCK].reshape(count, BLOCK, -1).mean(1)
    return 10 * np.log10(blocks / FULL_SCALE + 1e-10)


def _describe(levels: np.ndarray) -> np.ndarray:
    """Put into numbers what a recording sounds like.

    That's how loud each band is compared with the others, how loud all of them are
    together, and how much louder it gets from one block to the next. Each of them is there
    for all lengths.
    """
    level = levels.mean(1, keepdims=True)
    parts = levels.reshape(len(levels), -1, PART).mean(2)
    loud = np.concatenate([level, parts], axis=1)
    rise = np.diff(loud, axis=0, prepend=loud[:1])
    traits = np.sort(np.concatenate([levels - level, level, rise], axis=1), axis=0)
    return np.concatenate([traits[-length:].mean(0) for length in LENGTHS])


def _rate(traits: np.ndarray, past: Sequence[np.ndarray]) -> float:
    """Tell how much a recording differs from those before."""
    if len(past) < MIN_PAST:
        return UNKNOWN

    before = np.stack(past)
    spread = np.maximum(before.std(0), MIN_SPREAD)
    differences = np.sort((traits - before.mean(0)) / spread)
    return max(MIN_RATING, float(differences[-LARGEST:].mean()))
