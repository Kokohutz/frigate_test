"""Where new recordings go: to the standard folder, or to one that somebody has chosen."""

from typing import TYPE_CHECKING

from frigate.const import RECORD_DIR

if TYPE_CHECKING:
    from .places import RecordingPlaces

# This stays the same until Frigate starts again, so that nobody has to be prepared for
# recordings that go somewhere else from one moment to the next
_folder: str | None = None
_places: "RecordingPlaces | None" = None


def recordings_folder() -> str:
    """The folder that new recordings go to, in the main and the recording process."""
    return _folder or RECORD_DIR


def set_recordings_folder(folder: str | None) -> None:
    global _folder
    _folder = folder


def standard_folder() -> str:
    """The folder that is always there."""
    return RECORD_DIR


def set_places(places: "RecordingPlaces | None") -> None:
    global _places
    _places = places


def get_places() -> "RecordingPlaces | None":
    """All folders that recordings have gone to. Only the main process knows them."""
    return _places
