"""Keeps sounds as events.

Those from a moment ago take another way, see report.py. They only get their picture here.
"""

import os
import time
from typing import Any, NamedTuple, cast

import cv2
import numpy as np
from peewee import fn

from frigate.config import CameraConfig, FfmpegConfig
from frigate.const import CLIPS_DIR, STREAM_TYPE_MAIN, THUMB_DIR
from frigate.models import Event, Recordings, Timeline
from frigate.review.late import NoPicture, decode_picture, make_id
from frigate.second_look.keyframes import read_video
from frigate.sounds.kinds import SoundEnum
from frigate.sounds.report import NamedSound
from frigate.util.image import write_image
from frigate.util.mp4 import UnreadableMovie

# It only tells where that was, and large ones take a weak server long to save
PICTURE_HEIGHT = 720
PICTURE_QUALITY = 80
THUMB_HEIGHT = 175


def find_known(camera_config: CameraConfig, sound: NamedSound) -> Event | None:
    """Find the event that a sound belongs to, whoever has noticed that one.

    Args:
        camera_config: The settings of the camera that has recorded it
        sound: What could be heard
    """
    gap = camera_config.audio.max_not_heard
    event: Event | None = _select(
        str(camera_config.name), sound.label, sound.start - gap, sound.end + gap
    ).first()
    return event


def find_sounds(
    camera: str, label: SoundEnum, start: float, end: float
) -> list[NamedSound]:
    """Get what was saved of one kind of sound, whoever has noticed it.

    Args:
        camera: Who has recorded it
        label: The kind of sound
        start: Since when, in seconds since the epoch
        end: Until when
    """
    return [
        NamedSound(
            label,
            event.data.get("top_score") or 0,
            event.start_time,
            # it may still go on
            event.end_time or time.time(),
        )
        for event in _select(camera, label, start, end)
    ]


def _select(camera: str, label: SoundEnum, start: float, end: float) -> Any:
    """Select the events of a sound that could be heard in between, the last one first."""
    return (
        Event.select()
        .where(
            Event.camera == camera,
            Event.label == label.value,
            Event.start_time <= end,
            Event.end_time.is_null() | (Event.end_time >= start),
            fn.json_extract(Event.data, "$.type") == "audio",
        )
        .order_by(Event.start_time.desc())
    )


class Moment(NamedTuple):
    """What it looked like when a sound could be heard."""

    picture: np.ndarray
    # when it was taken, in seconds since the epoch
    time: float


def save_sound(
    camera_config: CameraConfig, sound: NamedSound, ffmpeg: FfmpegConfig
) -> tuple[str, Moment]:
    """Save a sound as an event.

    Args:
        camera_config: The settings of the camera that has recorded it
        sound: What could be heard
        ffmpeg: How to run ffmpeg

    Returns:
        The id of the new event, and what its picture shows

    Raises:
        NoPicture: The recording can't be read anymore
    """
    camera = str(camera_config.name)
    label = sound.label.value
    moment = _get_moment(camera, sound.start, ffmpeg)
    id = make_id(sound.start)
    _write_pictures(camera, id, moment.picture)
    Event.insert(
        {
            Event.id: id,
            Event.label: label,
            Event.camera: camera,
            Event.start_time: sound.start,
            Event.end_time: sound.end,
            Event.zones: [],
            Event.has_clip: True,
            Event.has_snapshot: True,
            Event.data: {
                "type": "audio",
                "score": sound.score,
                "top_score": sound.score,
                "snapshot_clean": True,
                "snapshot_frame_time": moment.time,
            },
        }
    ).execute()
    Timeline.insert(
        {
            Timeline.timestamp: sound.start,
            Timeline.camera: camera,
            Timeline.source: "audio",
            Timeline.source_id: id,
            Timeline.class_type: "heard",
            Timeline.data: {"label": label, "sub_label": None},
        }
    ).execute()
    return id, moment


def save_longer(camera_config: CameraConfig, sound: NamedSound, known: Event) -> None:
    """Note that a sound could be heard for longer than it was known before.

    Args:
        camera_config: The settings of the camera that has recorded it
        sound: What could be heard
        known: The event that it belongs to
    """
    known_start = cast(float, known.start_time)
    start = min(known_start, sound.start)
    # what's still to be heard has no end yet
    known_end = cast(float | None, known.end_time)
    end = None if known_end is None else max(known_end, sound.end)
    data = {**known.data, "top_score": max(known.data["top_score"], sound.score)}
    Event.update(start_time=start, end_time=end, data=data).where(
        Event.id == known.id
    ).execute()

    if start < known_start:
        Timeline.update(timestamp=start).where(
            Timeline.source_id == known.id, Timeline.class_type == "heard"
        ).execute()


def show_moment(
    camera_config: CameraConfig, sound: NamedSound, event: Event, ffmpeg: FfmpegConfig
) -> Moment:
    """Give a new event the picture of its moment.

    What's from a moment ago gets the picture that the camera shows by then, see
    frigate.track.object_processing. Whoever was there may have left.

    Args:
        camera_config: The settings of the camera that has recorded it
        sound: What could be heard
        event: What others have made of it
        ffmpeg: How to run ffmpeg

    Returns:
        What the picture shows

    Raises:
        NoPicture: The recording can't be read anymore
    """
    camera = str(camera_config.name)
    moment = _get_moment(camera, sound.start, ffmpeg)
    _write_pictures(camera, str(event.id), moment.picture)
    Event.update(data={**event.data, "snapshot_frame_time": moment.time}).where(
        Event.id == event.id
    ).execute()
    return moment


def _get_moment(camera: str, time: float, ffmpeg: FfmpegConfig) -> Moment:
    """Get the picture around some time that's the easiest to decode.

    Raises:
        NoPicture: The recording can't be read anymore
    """
    recording = (
        Recordings.select(Recordings.path, Recordings.start_time)
        .where(
            Recordings.camera == camera,
            Recordings.stream_type == STREAM_TYPE_MAIN,
            Recordings.start_time <= time,
            Recordings.end_time >= time,
        )
        .order_by(cast(Any, Recordings.start_time).desc())
        .first()
    )

    if recording is None:
        raise NoPicture(f"There's no recording of {camera} at {time}")

    try:
        keyframes = read_video(recording.path).keyframes
    except (OSError, UnreadableMovie) as e:
        raise NoPicture(f"{recording.path} can't be read") from e

    offset = time - recording.start_time
    nearest = min((frame.time for frame in keyframes), key=lambda t: abs(t - offset))
    # Just after it, which takes ffmpeg two pictures. Just before it, that would be all
    # of those since the last one
    picture = decode_picture(recording.path, nearest + 0.001, ffmpeg, PICTURE_HEIGHT)
    return Moment(picture, recording.start_time + nearest)


def _write_pictures(camera: str, id: str, picture: np.ndarray) -> None:
    """Save the picture of an event, and a small one for lists."""
    write_image(
        os.path.join(CLIPS_DIR, f"{camera}-{id}-clean.webp"),
        picture,
        [int(cv2.IMWRITE_WEBP_QUALITY), PICTURE_QUALITY],
    )
    height, width = picture.shape[:2]
    directory = os.path.join(THUMB_DIR, camera)
    os.makedirs(directory, exist_ok=True)
    write_image(
        os.path.join(directory, f"{id}.webp"),
        cv2.resize(
            picture,
            (round(THUMB_HEIGHT * width / height), THUMB_HEIGHT),
            interpolation=cv2.INTER_AREA,
        ),
    )
