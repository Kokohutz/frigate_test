"""Notice kinds and the definitions that fix their severity and category."""

from dataclasses import dataclass
from enum import Enum
from typing import Any


class NoticeSeverity(str, Enum):
    error = "error"
    warning = "warning"
    info = "info"


SEVERITY_ORDER: dict[NoticeSeverity, int] = {
    NoticeSeverity.error: 0,
    NoticeSeverity.warning: 1,
    NoticeSeverity.info: 2,
}


@dataclass(frozen=True)
class NoticeKind:
    """One kind of notice. Producers pass the key; everything else comes from here.

    Attributes:
        key: Stable machine-readable name, also the translation key suffix
        severity: error, warning, or info
        category: camera, detector, model, or system; a camera scope is a
            camera name, and the UI shows it
        link: app route or absolute URL for the row, filled in from params
        counts_repeats: whether raising an existing notice counts another
            occurrence, which also shows an acknowledged notice again
        batch_repeats: whether repeats wait in memory for the next flush
        keep_latest: rows of this kind to keep; a new row drops the oldest
        reportable: whether a future analytics reporter may send this kind's counts
    """

    key: str
    severity: NoticeSeverity
    category: str
    link: str | None = None
    counts_repeats: bool = True
    batch_repeats: bool = False
    keep_latest: int | None = None
    reportable: bool = True

    def link_for(self, params: dict[str, Any]) -> str | None:
        """The link with params filled in, or None if a param is missing."""
        if self.link is None:
            return None

        try:
            return self.link.format(**params)
        except (KeyError, IndexError, TypeError, ValueError):
            return None


_KINDS = (
    NoticeKind(
        "detector_stuck", NoticeSeverity.warning, "detector", link="/system#general"
    ),
    # it's on the internet, and local mode is on
    NoticeKind(
        "detector_blocked",
        NoticeSeverity.error,
        "detector",
        link="/settings?page=localMode",
        counts_repeats=False,
    ),
    NoticeKind("model_download_failed", NoticeSeverity.error, "model"),
    NoticeKind(
        "skipped_detections",
        NoticeSeverity.warning,
        "camera",
        link="/system#tuneUp",
    ),
    NoticeKind(
        "ffmpeg_high_cpu", NoticeSeverity.warning, "camera", link="/system#tuneUp"
    ),
    NoticeKind(
        "detect_high_cpu", NoticeSeverity.warning, "camera", link="/system#tuneUp"
    ),
    # no pictures arrive from a camera that's switched on
    NoticeKind(
        "camera_offline",
        NoticeSeverity.error,
        "camera",
        link="/settings?page=cameraFfmpeg&camera={camera}",
        counts_repeats=False,
    ),
    # once per run of recordings with almost no audio, which stall in browsers
    NoticeKind(
        "recording_audio_dropout",
        NoticeSeverity.warning,
        "camera",
        link="/settings?page=cameraFfmpeg&camera={camera}",
    ),
    # a part of Frigate was gone and has been started again. "killed" means that the
    # system did it, which it does when there's no memory left
    NoticeKind(
        "camera_killed", NoticeSeverity.warning, "camera", link="/system#general"
    ),
    NoticeKind("camera_crashed", NoticeSeverity.warning, "camera", link="/logs"),
    NoticeKind(
        "detector_killed", NoticeSeverity.warning, "detector", link="/system#general"
    ),
    NoticeKind("detector_crashed", NoticeSeverity.warning, "detector", link="/logs"),
    NoticeKind(
        "process_killed", NoticeSeverity.warning, "system", link="/system#general"
    ),
    NoticeKind("process_crashed", NoticeSeverity.warning, "system", link="/logs"),
    NoticeKind(
        "frigate_killed", NoticeSeverity.warning, "system", link="/system#general"
    ),
    NoticeKind("shm_too_low", NoticeSeverity.warning, "system", link="/system#storage"),
    # recordings can't move to the second disk, or what's there is out of reach
    NoticeKind(
        "second_disk_problem",
        NoticeSeverity.error,
        "system",
        link="/settings?page=globalSecondDisk",
        counts_repeats=False,
    ),
    # recordings can't go to the folder that was chosen for them
    NoticeKind(
        "recording_place_problem",
        NoticeSeverity.error,
        "system",
        link="/system#storage",
        counts_repeats=False,
    ),
    # both disks are full, so the oldest recordings are deleted before their time
    NoticeKind(
        "second_disk_full",
        NoticeSeverity.warning,
        "system",
        link="/settings?page=globalSecondDisk",
        counts_repeats=False,
    ),
    # clips and exports alone take more than all of Frigate may
    NoticeKind(
        "storage_limit_too_small",
        NoticeSeverity.warning,
        "system",
        link="/system#storage",
        counts_repeats=False,
    ),
    # neither Home Assistant nor anything else gets news from Frigate
    NoticeKind(
        "mqtt_offline",
        NoticeSeverity.error,
        "system",
        link="/settings?page=systemMqtt",
        counts_repeats=False,
    ),
    # a service doesn't take the messages that Frigate sends
    NoticeKind(
        "messages_not_sent",
        NoticeSeverity.warning,
        "system",
        link="/settings?page=messages",
        counts_repeats=False,
    ),
    NoticeKind(
        "object_processing_behind",
        NoticeSeverity.warning,
        "system",
        link="/system#tuneUp",
    ),
    # one row per user per burst; the login log lines carry the address
    NoticeKind(
        "failed_login",
        NoticeSeverity.warning,
        "system",
        link="/logs",
        batch_repeats=True,
        keep_latest=100,
    ),
    # one row per release, so muting it lasts until the next release
    NoticeKind(
        "update_available",
        NoticeSeverity.info,
        "system",
        link="https://github.com/blakeblackshear/frigate/releases/tag/v{version}",
        counts_repeats=False,
        keep_latest=1,
        reportable=False,
    ),
    # raised while analytics is off; the row keeps a dismissal across restarts
    NoticeKind(
        "analytics_prompt",
        NoticeSeverity.info,
        "system",
        link="/settings?page=systemTelemetry",
        counts_repeats=False,
        reportable=False,
    ),
)

NOTICE_KINDS: dict[str, NoticeKind] = {kind.key: kind for kind in _KINDS}

# the Health tab builds config and stream check rows in the browser, so a notice
# row of these kinds only records a mute; its other fields are placeholders
CHECK_KINDS = frozenset({"config", "stream"})


def notice_id(kind: str, scope: str | None) -> str:
    """The row id for a kind and optional scope."""
    return f"{kind}:{scope}" if scope else kind
