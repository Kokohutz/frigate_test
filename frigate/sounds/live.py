"""Takes in what devices hear live, while they show the video of a camera.

That only takes a moment. But they have just a few seconds to go by, in which much sounds
like something else. So they have to be surer than with a recording, which follows soon.
Until then, they also leave open what it is if it could be one of two sounds.
"""

import time
from typing import NamedTuple

from frigate.config import FrigateConfig
from frigate.sounds.answers import LiveBody
from frigate.sounds.keeper import HeardSound
from frigate.sounds.kinds import (
    ALIKE,
    KINDS,
    SoundEnum,
    get_limit,
    get_live_limit,
    get_score,
)
from frigate.sounds.model import get_sound_model
from frigate.sounds.recognizer import get_cameras
from frigate.sounds.report import NamedSound


class Wanted(NamedTuple):
    """What a device should listen for."""

    # the numbers of the model's classes that belong to each sound
    classes: dict[SoundEnum, tuple[int, ...]]
    # from which likelihood on it may be one
    limits: dict[SoundEnum, float]
    # from which on it is one, for those that somebody wants to know about
    sure: dict[SoundEnum, float]
    # what sounds alike. As long as it may be the other one, neither counts
    alike: dict[SoundEnum, SoundEnum]


def find_wanted(config: FrigateConfig, camera: str, rate: int) -> Wanted | None:
    """Tell what somebody wants to know about a camera.

    Args:
        config: The whole config
        camera: The name of the camera
        rate: How many samples per second it sends

    Returns:
        None if nobody has to listen to it
    """
    settings = get_cameras(config).get(camera)

    if settings is None or get_sound_model() is None:
        return None

    sure = {
        label: get_live_limit(label, rate)
        for label in settings.sounds.listen
        if KINDS[label].classes
    }
    alike = {label: ALIKE[label] for label in sure if label in ALIKE}
    doubtful = {
        label: get_limit(label, rate) for pair in alike.items() for label in pair
    }
    return Wanted(
        classes={label: KINDS[label].classes for label in sure | doubtful},
        limits=sure | doubtful,
        sure=sure,
        alike=alike,
    )


def judge(
    config: FrigateConfig, camera: str, body: LiveBody
) -> list[HeardSound] | None:
    """Take what counts of the sounds that a device has heard.

    Args:
        config: The whole config
        camera: What it has listened to
        body: What it says

    Returns:
        What to keep, or None if it has to find out first what's wanted
    """
    now = time.time()
    model = get_sound_model()
    wanted = find_wanted(config, camera, body.rate)

    if model is None or wanted is None or body.model != model["id"]:
        return None

    return [
        HeardSound(
            camera,
            NamedSound(
                label,
                get_score(likelihood, get_limit(label, body.rate)),
                now - began,
                now - ended,
            ),
            body.loudness,
        )
        for label, (likelihood, began, ended) in body.sounds.items()
        if label in wanted.sure and likelihood >= wanted.sure[label]
    ]
