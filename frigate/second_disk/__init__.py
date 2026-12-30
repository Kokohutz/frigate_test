"""Older recordings can move to a second disk."""

import contextlib
from collections.abc import Callable
from typing import TYPE_CHECKING

from frigate.recording_place import get_places

if TYPE_CHECKING:
    from .disk import SecondDisk

_second_disk: "SecondDisk | None" = None


def set_second_disk(second_disk: "SecondDisk | None") -> None:
    global _second_disk
    _second_disk = second_disk


def get_second_disk() -> "SecondDisk | None":
    """The second disk, which may not be set up. Only the main process knows it."""
    return _second_disk


def deleting_recordings() -> contextlib.AbstractContextManager[None]:
    """Everybody who deletes recordings has to do it in here, so that none moves."""
    return _second_disk.deleting() if _second_disk else contextlib.nullcontext()


def moving_recordings(
    wait: Callable[[], None],
) -> contextlib.AbstractContextManager[None]:
    """Whoever gives recordings another path has to do it in here.

    Args:
        wait: Called about once a second until it can begin
    """
    return _second_disk.moving(wait) if _second_disk else contextlib.nullcontext()


def second_folder() -> str | None:
    """Where recordings are on the second disk, if there is one."""
    return _second_disk.recordings if _second_disk else None


def other_folders() -> list[str]:
    """Every folder with recordings besides the standard one."""
    folders = places.folders() if (places := get_places()) else []

    if folder := second_folder():
        folders.append(folder)

    return folders


def out_of_reach(may_wake: bool = True) -> list[str]:
    """The folders in which nothing can be deleted now.

    Recordings in them have to stay in the database, or nobody would ever delete their
    files.

    Args:
        may_wake: Whether it's worth to wake up the second disk
    """
    folders = places.away() if (places := get_places()) else []
    folder = second_folder()

    if _second_disk and folder and not _second_disk.is_in_reach(may_wake):
        folders.append(folder)

    return folders
