"""The clips that rules save by themselves: where they are, and for how long.

They have a case of their own among the exports. It's the only place where Frigate
ever deletes an export on its own, so whatever somebody takes out of it is kept.
"""

import logging
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, cast

from frigate.models import Export, ExportCase

logger = logging.getLogger(__name__)

# The web app knows it, too: web/src/types/export.ts
CASE_ID = "automatic_clips"
CASE_NAME = "Automatic clips"

DAY = 24 * 60 * 60
GB = 1024**3


@dataclass(frozen=True)
class Clips:
    count: int
    # In bytes
    size: int


def open_case() -> str:
    """Get the case for the clips. It's made again if somebody has deleted it."""
    now = datetime.now()
    ExportCase.insert(
        id=CASE_ID, name=CASE_NAME, created_at=now, updated_at=now
    ).on_conflict_ignore().execute()
    return CASE_ID


def measure() -> Clips:
    """How many clips there are, and what they take."""
    sizes = [_get_size(clip) for clip in _get_clips()]
    return Clips(len(sizes), sum(sizes))


def tidy(max_gb: float, keep_days: int | None, now: float) -> Clips:
    """Delete what's too old, and then the oldest clips until the others fit.

    The newest one always stays, or a single large clip would leave nothing at all.

    Returns:
        What has been deleted.
    """
    total = count = freed = 0

    for index, clip in enumerate(_get_clips()):
        size = _get_size(clip)
        total += size
        # the model calls it a date, but it's when the clip starts, in seconds
        starts_at = float(cast(Any, clip.date))
        is_old = keep_days is not None and starts_at < now - keep_days * DAY

        if is_old or (index > 0 and total > max_gb * GB):
            try:
                _delete(clip)
            except OSError as error:
                logger.warning(f"Can't delete the automatic clip {clip.name}: {error}")
            else:
                count += 1
                freed += size

    return Clips(count, freed)


def _get_clips() -> list[Export]:
    """The finished ones, the newest first."""
    return list(
        Export.select()
        .where((Export.export_case == CASE_ID) & ~Export.in_progress)
        .order_by(Export.date.desc(), Export.id)
    )


def _get_size(clip: Export) -> int:
    try:
        return os.path.getsize(clip.video_path)
    except OSError:
        return 0


def _delete(clip: Export) -> None:
    # The files go first: without its entry, a file would never be found again
    Path(clip.video_path).unlink(missing_ok=True)

    if clip.thumb_path:
        Path(clip.thumb_path).unlink(missing_ok=True)

    clip.delete_instance()
