"""Makes events of sounds that were recognized long after they could be heard.

Nobody gets a message about them. Those from a moment ago take another way, see report.py.
"""

import os
from typing import Any, cast

import cv2
import numpy as np
from peewee import fn

from frigate.config import CameraConfig, FfmpegConfig
from frigate.const import CLIPS_DIR, STREAM_TYPE_MAIN, THUMB_DIR
from frigate.models import Event, Recordings, ReviewSegment, Timeline
from frigate.review.late import (
    LateFind,
    NoPicture,
    add_review_item,
    add_to_review,
    decode_picture,
    make_id,
    write_thumbnail,
)
from frigate.review.severity import get_sound_severity
from frigate.second_look.keyframes import read_video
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
    event: Event | None = (
        Event.select()
        .where(
            Event.camera == str(camera_config.name),
            Event.label == sound.label.value,
            Event.start_time <= sound.end + gap,
            Event.end_time.is_null() | (Event.end_time >= sound.start - gap),
            _is_sound(),
        )
        .order_by(Event.start_time.desc())
        .first()
    )
    return event


def _is_sound() -> Any:
    return fn.json_extract(Event.data, "$.type") == "audio"


def save_sound(
    camera_config: CameraConfig, sound: NamedSound, ffmpeg: FfmpegConfig
) -> str:
    """Save a sound as an event, and make it show up for review.

    Args:
        camera_config: The settings of the camera that has recorded it
        sound: What could be heard
        ffmpeg: How to run ffmpeg

    Returns:
        The id of the new event

    Raises:
        NoPicture: The recording can't be read anymore
    """
    camera = str(camera_config.name)
    label = sound.label.value
    picture, time = _get_picture(camera, sound.start, ffmpeg)
    id = make_id(sound.start)
    _write_pictures(camera, id, picture)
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
                "snapshot_frame_time": time,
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
    severity = get_sound_severity(camera_config, label)

    if severity is not None:
        found = LateFind(id, sound.start, sound.end, severity, sounds=[label])

        if not add_to_review(camera, found):
            add_review_item(camera, found, picture, time)

    return id


def save_longer(camera_config: CameraConfig, sound: NamedSound, known: Event) -> None:
    """Note that a sound could be heard for longer than it was known before.

    Args:
        camera_config: The settings of the camera that has recorded it
        sound: What could be heard
        known: The event that it belongs to
    """
    camera = str(camera_config.name)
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

    severity = get_sound_severity(camera_config, sound.label.value)

    if severity is not None:
        found = LateFind(
            str(known.id), start, end or sound.end, severity, sounds=[sound.label.value]
        )
        add_to_review(camera, found)


def show_moment(
    camera_config: CameraConfig, sound: NamedSound, ffmpeg: FfmpegConfig
) -> None:
    """Give a new event the picture of its moment.

    What's from a moment ago gets the picture that the camera shows by then, see
    frigate.track.object_processing. Whoever was there may have left.

    Args:
        camera_config: The settings of the camera that has recorded it
        sound: What could be heard. It doesn't matter if it belongs to an older event
        ffmpeg: How to run ffmpeg

    Raises:
        NoPicture: The recording can't be read anymore
    """
    camera = str(camera_config.name)
    event: Event | None = Event.get_or_none(
        Event.camera == camera,
        Event.label == sound.label.value,
        Event.start_time == sound.start,
        _is_sound(),
    )

    if event is None:
        return

    picture, time = _get_picture(camera, sound.start, ffmpeg)
    _write_pictures(camera, str(event.id), picture)
    Event.update(data={**event.data, "snapshot_frame_time": time}).where(
        Event.id == event.id
    ).execute()

    for item in ReviewSegment.select().where(
        ReviewSegment.camera == camera,
        ReviewSegment.start_time <= sound.end,
        ReviewSegment.end_time.is_null() | (ReviewSegment.end_time >= sound.start),
    ):
        # an object tells more than a picture of nothing
        if sound.label.value in item.data["audio"] and not item.data["objects"]:
            write_thumbnail(item.thumb_path, picture)


def _get_picture(
    camera: str, time: float, ffmpeg: FfmpegConfig
) -> tuple[np.ndarray, float]:
    """Get the picture around some time that's the easiest to decode.

    Returns:
        The picture, and when it was taken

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
    return picture, recording.start_time + nearest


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
