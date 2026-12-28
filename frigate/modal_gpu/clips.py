"""Smooth copies of clips: which ones to make, and what happens on this side.

A clip is an export. Its copy is another one that is next to it, so it can be played,
moved and deleted in the same way. The original stays as it is.
"""

import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, cast

from frigate.assistants.clips import CASE_ID
from frigate.const import BROWSER_MODELS_DIR, EXPORT_DIR
from frigate.models import Export
from frigate.util.media import REMUX_FFMPEG_PATH
from frigate.util.mp4 import UnreadableMovie, read_movie

# what the model needs over there, besides the program
MODEL_FILES = ("motion.onnx", "motion_painter.onnx")

# The web app knows it, too: web/src/types/export.ts
SUFFIX = "_60fps"
MARK = " (60 FPS)"
# a longer one takes too much of a day's money, in seconds
MAX_DURATION = 5 * 60
# has to fit into a request, see program.py
MAX_SIZE = 250 * 1024 * 1024
COPY_TIMEOUT = 60


class ClipStatus(StrEnum):
    WAITING = "waiting"
    FAILED = "failed"
    DONE = "done"


class ClipProblem(StrEnum):
    """Why there's no smooth copy."""

    TOO_LONG = "too_long"
    # it has nearly as many pictures per second as the copy would have, or it's damaged
    UNUSABLE = "unusable"
    FAILED = "failed"


@dataclass
class Clip:
    """A clip that has a smooth copy, or gets one."""

    added_at: float
    status: ClipStatus = ClipStatus.WAITING
    # somebody has asked for it, so it doesn't have to wait for a batch
    is_wanted: bool = False
    problem: ClipProblem | None = None
    attempts: int = 0


class Unsuitable(Exception):
    """There can't be a copy of this clip."""

    def __init__(self, problem: ClipProblem) -> None:
        super().__init__(problem)
        self.problem = problem


def are_models_there() -> bool:
    """Whether this installation has what it takes."""
    return all(
        os.path.exists(os.path.join(BROWSER_MODELS_DIR, name)) for name in MODEL_FILES
    )


def is_copy(id: str) -> bool:
    """Whether an export is a smooth copy itself."""
    return id.endswith(SUFFIX)


def get_clip(id: str) -> Export | None:
    """Find a clip that could get a smooth copy."""
    export: Export | None = Export.get_or_none(Export.id == id)

    if export is None or export.in_progress or is_copy(id):
        return None

    return export


def has_copy(id: str) -> bool:
    return bool(Export.select().where(Export.id == id + SUFFIX).exists())


def find_existing(ids: Iterable[str]) -> set[str]:
    """Tell which of these exports still exist."""
    query = Export.select(Export.id).where(Export.id << list(ids))
    return {str(row[0]) for row in cast(Any, query.tuples())}


def find_automatic(since: float) -> list[str]:
    """The clips that rules have saved since then, the newest first."""
    query = (
        Export.select(Export.id)
        .where(
            Export.export_case == CASE_ID,
            ~Export.in_progress,
            cast(Any, Export.date) >= since,
        )
        .order_by(Export.date.desc())
    )
    found = [str(row[0]) for row in cast(Any, query.tuples())]
    return [id for id in found if not is_copy(id)]


def get_duration(export: Export) -> float:
    """How long a clip is, in seconds.

    Raises:
        Unsuitable: It's too long or damaged
    """
    try:
        duration = read_movie(str(export.video_path)).duration
        size = os.path.getsize(str(export.video_path))
    except (OSError, UnreadableMovie) as e:
        raise Unsuitable(ClipProblem.UNUSABLE) from e

    if duration > MAX_DURATION or size > MAX_SIZE:
        raise Unsuitable(ClipProblem.TOO_LONG)

    return duration


class Workbench:
    """A folder for the files of one clip, next to where the copy goes."""

    def __init__(self, export: Export) -> None:
        self.export = export

    def __enter__(self) -> "Workbench":
        self.folder = tempfile.mkdtemp(prefix=".smooth-", dir=EXPORT_DIR)
        return self

    def __exit__(self, *_: Any) -> None:
        shutil.rmtree(self.folder, ignore_errors=True)

    def _file(self, name: str) -> str:
        return os.path.join(self.folder, name)

    def pack(self) -> bytes:
        """Nothing but the pictures, without sound, names or times."""
        target = self._file("source.mp4")
        _run_ffmpeg(
            *(
                "-copyts",
                "-i",
                str(self.export.video_path),
                "-map",
                "0:v:0",
                "-c",
                "copy",
            ),
            *("-map_metadata", "-1", "-map_metadata:s:v", "-1", "-map_chapters", "-1"),
            *("-movflags", "+faststart", target),
        )
        return Path(target).read_bytes()

    def save(self, video: bytes) -> None:
        """Add the sound again, and make an export of it."""
        smooth, target = self._file("smooth.mp4"), self._file("target.mp4")
        Path(smooth).write_bytes(video)
        original = str(self.export.video_path)
        _run_ffmpeg(
            *("-copyts", "-i", smooth, "-i", original, "-map", "0:v:0", "-map", "1:a?"),
            *("-c", "copy", "-map_metadata", "1", "-movflags", "+faststart", target),
        )

        # it comes from somewhere else, so it has to prove that it's what was wanted
        difference = read_movie(target).duration - read_movie(original).duration

        if abs(difference) > 1:
            raise UnreadableMovie(f"The copy is {difference:.1f} seconds longer")

        id = f"{self.export.id}{SUFFIX}"
        video_path = os.path.join(EXPORT_DIR, f"{id}.mp4")
        thumb_path = ""

        if self.export.thumb_path:
            thumb = Path(str(self.export.thumb_path))
            thumb_path = str(thumb.with_name(f"{id}{thumb.suffix}"))

            try:
                shutil.copyfile(thumb, thumb_path)
            except OSError:
                thumb_path = ""

        if not thumb_path:
            # every export needs another one
            thumb_path = os.path.join(EXPORT_DIR, f"{id}.webp")

        os.replace(target, video_path)
        Export.insert(
            id=id,
            camera=self.export.camera,
            name=f"{self.export.name}{MARK}",
            date=self.export.date,
            video_path=video_path,
            thumb_path=thumb_path,
            in_progress=False,
            export_case=self.export.export_case_id,
        ).on_conflict_replace().execute()


def clean_up() -> None:
    """Remove what's left from when Frigate was stopped in the middle of it."""
    for folder in Path(EXPORT_DIR).glob(".smooth-*"):
        shutil.rmtree(folder, ignore_errors=True)


def _run_ffmpeg(*arguments: str) -> None:
    try:
        subprocess.run(
            [REMUX_FFMPEG_PATH, "-v", "error", "-y", *arguments],
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=COPY_TIMEOUT,
        )
    except (subprocess.SubprocessError, OSError) as e:
        raise UnreadableMovie("ffmpeg can't copy the video") from e
