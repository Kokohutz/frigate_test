"""Decides which recordings get a second look next.

What moved without being recognized comes first, and the newest before older ones.
"""

import time
from collections.abc import Collection, Sequence
from typing import Any, NamedTuple, cast

from peewee import SQL, fn

from frigate.const import STREAM_TYPE_MAIN
from frigate.models import Recordings

# How good the models are that take a second look. Another one is worth it with a
# better model
LIGHT_MODEL = 1
GOOD_MODEL = 2
BEST_MODEL = 3
# for recordings that can't be read, so that nobody tries again
GIVEN_UP = 100

# long enough to follow somebody, and short enough to be done soon
MAX_RECORDINGS = 12
# recordings with this many seconds in between still belong together
MAX_PAUSE = 1.5
# the live detection may not be done with what's in later ones
MIN_AGE = 120.0
# after that time, nothing will follow that belongs to the same stretch
SETTLED_AGE = 2 * MIN_AGE

DAY = 24 * 60 * 60

# what the database calls the kinds of video that decoders call like this
CODEC_NAMES = {"avc1": "h264", "hvc1": "hevc"}

# Written like in the index, which otherwise can't be used. Nothing can be found where
# nothing moved
HAS_MOTION = SQL(f"motion > 0 AND stream_type = '{STREAM_TYPE_MAIN}'")


class Stretch(NamedTuple):
    """Recordings of one camera that directly follow each other."""

    camera: str
    recordings: list[Recordings]


class Progress(NamedTuple):
    """How many of a camera's recordings with motion got a second look."""

    done: int
    total: int


class Wanted(NamedTuple):
    """Which recordings somebody can take a second look at."""

    # the first ones are due first
    cameras: Sequence[str]
    # how far to go back
    days: int
    # the kinds of video that they can decode
    codecs: Collection[str]
    # ids of recordings that somebody else is looking at
    busy: Collection[str] = ()

    def on_camera(self, camera: str, min_age: float = MIN_AGE) -> Any:
        """Describe the recordings of one of the cameras for a query."""
        now = time.time()
        return (
            HAS_MOTION
            & (Recordings.camera == camera)
            & Recordings.start_time.between(now - self.days * DAY, now - min_age)
            & Recordings.id.not_in(list(self.busy))
            & (
                # old recordings don't tell
                Recordings.video_codec.is_null()
                | Recordings.video_codec.in_(
                    [CODEC_NAMES[codec] for codec in self.codecs]
                )
            )
        )


def choose_stretch(wanted: Wanted, model: int) -> Stretch | None:
    """Find the recordings that need a second look the most.

    Args:
        wanted: Which recordings are possible
        model: How good the model is that will look at them

    Returns:
        The recordings, or None if everything's done
    """
    never = Recordings.second_look.is_null()

    # With each camera in its turn, one with a tree in the wind doesn't keep all others
    # waiting
    for camera in wanted.cameras:
        for is_wanted in (
            never & (fn.COALESCE(Recordings.objects, 0) == 0),
            never,
            *(Recordings.second_look == other for other in range(LIGHT_MODEL, model)),
        ):
            for min_age in (MIN_AGE, SETTLED_AGE):
                newest = (
                    Recordings.select()
                    .where(wanted.on_camera(camera, min_age) & is_wanted)
                    .order_by(Recordings.start_time.desc())
                    .first()
                )

                if newest is None:
                    break

                recordings = _with_previous(newest, wanted, model)

                # soon, there will be more to look at together with the latest ones
                if min_age == SETTLED_AGE or len(recordings) == MAX_RECORDINGS:
                    return Stretch(camera, recordings)

    return None


def choose_known_stretch(wanted: Wanted) -> Stretch | None:
    """Find recordings in which the live detection has found something.

    With these, it shows whether a device can be relied on.

    Args:
        wanted: Which recordings are possible

    Returns:
        The recordings, or None if nothing was found yet
    """
    for camera in wanted.cameras:
        newest = (
            Recordings.select()
            .where(
                wanted.on_camera(camera)
                & (Recordings.objects > 0)
                & (fn.COALESCE(Recordings.second_look, 0) < GIVEN_UP)
            )
            .order_by(Recordings.start_time.desc())
            .first()
        )

        if newest is not None:
            return Stretch(camera, _with_previous(newest, wanted, GIVEN_UP))

    return None


def mark_done(recordings: Collection[str], model: int) -> None:
    """Remember that recordings got a second look.

    Args:
        recordings: Their ids
        model: How good the model was
    """
    Recordings.update(second_look=model).where(
        Recordings.id.in_(list(recordings))
        & (fn.COALESCE(Recordings.second_look, 0) < model)
    ).execute()


def note_codec(recordings: Collection[str], codec: str) -> None:
    """Remember which kind of video recordings have, if nobody has noted it.

    Args:
        recordings: Their ids
        codec: What decoders call it, such as avc1
    """
    Recordings.update(video_codec=CODEC_NAMES[codec]).where(
        Recordings.id.in_(list(recordings))
    ).execute()


def get_progress(days: int) -> dict[str, Progress]:
    """Count the recordings with motion of the last days for every camera."""
    # by itself, the database would choose an index that takes ten times longer
    rows = Recordings._meta.database.execute_sql(
        "SELECT camera, COUNT(second_look), COUNT(*) FROM recordings "
        "INDEXED BY recordings_second_look "
        f"WHERE {HAS_MOTION.sql} AND start_time > ? GROUP BY camera",
        (time.time() - days * DAY,),
    )
    return {camera: Progress(done, total) for camera, done, total in rows}


def _with_previous(newest: Recordings, wanted: Wanted, model: int) -> list[Recordings]:
    """Add the recordings that lead up to one, from the first to the last."""
    earlier = (
        Recordings.select()
        .where(
            wanted.on_camera(newest.camera)
            & (Recordings.start_time < newest.start_time)
            & (fn.COALESCE(Recordings.second_look, 0) < model)
        )
        .order_by(Recordings.start_time.desc())
        .limit(MAX_RECORDINGS - 1)
    )
    stretch = [newest]

    for recording in earlier:
        pause = cast(float, stretch[0].start_time) - cast(float, recording.end_time)

        if abs(pause) > MAX_PAUSE:
            break

        stretch.insert(0, recording)

    return stretch
