"""Tells which cameras send sound."""

from collections.abc import Iterable

from frigate.const import STREAM_TYPE_MAIN
from frigate.models import Recordings


def find_microphones(cameras: Iterable[str]) -> dict[str, bool | None]:
    """Find out which cameras send sound, by what was recorded of them last.

    Args:
        cameras: Their names

    Returns:
        None for those of which nothing was recorded, as nobody knows then
    """
    return {camera: _has_sound(camera) for camera in cameras}


def _has_sound(camera: str) -> bool | None:
    last: Recordings | None = (
        Recordings.select(Recordings.has_audio)
        .where(
            Recordings.camera == camera,
            Recordings.stream_type == STREAM_TYPE_MAIN,
        )
        .order_by(Recordings.start_time.desc())
        .limit(1)
        .first()
    )
    return None if last is None else last.has_audio
