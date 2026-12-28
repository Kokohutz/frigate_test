"""Handle storage retention and usage."""

import contextlib
import logging
import os
import shutil
import threading
import time
from collections.abc import Callable, Iterable
from multiprocessing.synchronize import Event as MpEvent
from pathlib import Path
from typing import Any, cast

from peewee import SQL, Case, fn

from frigate.config import FrigateConfig
from frigate.config.camera.updater import (
    CameraConfigUpdateEnum,
    CameraConfigUpdateSubscriber,
)
from frigate.const import (
    CLIPS_DIR,
    EXPORT_DIR,
    REPLAY_CAMERA_PREFIX,
    STREAM_TYPE_MAIN,
    STREAM_TYPE_SUB,
)
from frigate.db.pages import in_pages
from frigate.models import Event, Recordings
from frigate.notices import raise_notice, resolve_notice
from frigate.recording_place import get_places, recordings_folder, standard_folder
from frigate.second_disk import (
    deleting_recordings,
    get_second_disk,
    other_folders,
    out_of_reach,
)
from frigate.second_disk.recordings import below, ends, outside
from frigate.util.builtin import clear_and_unlink

logger = logging.getLogger(__name__)
bandwidth_equation = Recordings.segment_size / (
    Recordings.end_time - Recordings.start_time
)

# how often to look whether there's enough room, in seconds
CHECK_INTERVAL = 300
# how often to look whether somebody has changed the limit
SETTINGS_INTERVAL = 10
# clips, previews and exports are many small files, but don't grow fast
OTHERS_INTERVAL = 3600

# The limit leaves the newest recordings alone, even if there's no room for them. A
# limit that small is a mistake.
ALWAYS_KEEP = 3600
# room for what cameras record until the next look, in hours. It takes less of small limits
LIMIT_RESERVE = 0.25
MAX_LIMIT_RESERVE = 0.05
# how much is deleted at once, in MB, so that somebody can still change the limit
DELETE_AT_ONCE = 5000

MAX_CALCULATED_BANDWIDTH = 10000  # 10Gb/hr
BANDWIDTH_SAMPLE_TARGET = 50


def folder_size(folder: str) -> float:
    """How much the files in a folder take, in MB."""
    size = 0
    folders = [folder]

    while folders:
        # files may disappear at any time
        with contextlib.suppress(OSError), os.scandir(folders.pop()) as entries:
            for entry in entries:
                with contextlib.suppress(OSError):
                    if entry.is_dir(follow_symlinks=False):
                        folders.append(entry.path)
                    else:
                        size += entry.stat(follow_symlinks=False).st_size

    return size / pow(2, 20)


class StorageMaintainer(threading.Thread):
    """Maintain frigates recording storage."""

    def __init__(
        self,
        config: FrigateConfig,
        stop_event: MpEvent,
        get_config: Callable[[], FrigateConfig] | None = None,
    ) -> None:
        """Prepare the maintenance.

        Args:
            config: The config that the cameras' updates go to
            stop_event: Tells when Frigate ends
            get_config: Asks for the latest config, which knows the limit
        """
        super().__init__(name="storage_maintainer")
        self.config = config
        self._get_config = get_config or (lambda: config)
        self.stop_event = stop_event
        self.camera_storage_stats: dict[str, dict] = {}

        # read by stats; true while maintenance has to delete retained recordings
        self.retention_unmet = False

        # how much clips, previews and exports take in MB, None if that doesn't matter
        self.others_size: float | None = None
        self._others_counted = 0.0
        # true if there's a limit that can't be kept, None before the first look
        self.is_limit_too_small: bool | None = None

        self.config_subscriber = CameraConfigUpdateSubscriber(
            self.config,
            self.config.cameras,
            [CameraConfigUpdateEnum.record],
        )

    def _recording_stream_types(self, camera: str) -> tuple[str, ...]:
        """Return the stream types the camera is currently recording."""
        camera_config = self.config.cameras.get(camera)

        if camera_config is None or not camera_config.record.enabled:
            return ()

        if camera_config.record.sub.enabled:
            return (STREAM_TYPE_MAIN, STREAM_TYPE_SUB)

        return (STREAM_TYPE_MAIN,)

    def expected_hourly_bandwidth(self) -> float:
        """Return the MB/hr the cameras are expected to write.

        Only the streams a camera currently records are counted, so toggling
        recording or sub stream recording is reflected without waiting for the
        existing segments of a stopped stream to expire.
        """
        total = 0.0

        for camera, stats in list(self.camera_storage_stats.items()):
            stream_bandwidths = stats.get("bandwidth_by_stream", {})
            total += sum(
                stream_bandwidths.get(stream_type, 0)
                for stream_type in self._recording_stream_types(camera)
            )

        return round(total, 2)

    def _recent_stream_bandwidth(
        self, camera: str, stream_type: str, window: int
    ) -> float | None:
        """Average MB/s over a stream's most recent rows, or None if no sample.

        Zero-size rows are excluded inside the projection, not the WHERE
        clause: a segment_size predicate baits the planner into the
        (camera, segment_size) index plus a full sort of the camera's
        history instead of the time-ordered index.
        """
        recent = (
            Recordings.select(
                Case(
                    None,
                    [(Recordings.segment_size > 0, bandwidth_equation)],
                    None,
                ).alias("bw")
            )
            .where(
                Recordings.camera == camera,
                Recordings.stream_type == stream_type,
            )
            .order_by(Recordings.start_time.desc())
            .limit(window)
            .alias("recent")
        )
        avg: float | None = Recordings.select(fn.AVG(SQL("bw"))).from_(recent).scalar()
        return avg

    def _stream_sample_count(self, camera: str, stream_type: str) -> int:
        """Count a stream's non-zero segments, stopping at the sample target."""
        count: int = (
            Recordings.select(Recordings.id)
            .where(
                Recordings.camera == camera,
                Recordings.stream_type == stream_type,
                Recordings.segment_size > 0,
            )
            .limit(BANDWIDTH_SAMPLE_TARGET)
            .count()
        )
        return count

    def _needs_refresh(self, camera: str) -> bool:
        """Return whether a stream the camera records still lacks samples.

        Counted per stream rather than per camera: a stream that starts
        recording later has no samples of its own yet, and a camera-wide count
        would report it settled on the strength of another stream's history.
        """
        return any(
            self._stream_sample_count(camera, stream_type) < BANDWIDTH_SAMPLE_TARGET
            for stream_type in self._recording_stream_types(camera)
        )

    def calculate_camera_bandwidth(self) -> None:
        """Calculate an average MB/hr for each camera."""
        for camera in list(self.config.cameras):
            # Skip replay cameras
            if camera.startswith(REPLAY_CAMERA_PREFIX):
                continue

            if not self.camera_storage_stats.get(camera, {}).get("needs_refresh", True):
                continue

            # calculate MB/hr from the last 100 segments of each stream
            # type and sum the rates; mixing streams would average small
            # sub segments against large main segments and underestimate
            # the true write rate
            bandwidth_by_stream: dict[str, float] = {}
            for stream_type in (STREAM_TYPE_MAIN, STREAM_TYPE_SUB):
                avg_bw = self._recent_stream_bandwidth(camera, stream_type, 100)
                if avg_bw is None:
                    # the recent window can be all zero-size ingest
                    # glitches; look further back before concluding
                    # the stream writes nothing
                    avg_bw = self._recent_stream_bandwidth(camera, stream_type, 1000)
                if avg_bw is not None:
                    bandwidth_by_stream[stream_type] = round(avg_bw * 3600, 2)

            bandwidth = round(sum(bandwidth_by_stream.values()), 2)

            if bandwidth > MAX_CALCULATED_BANDWIDTH:
                logger.warning(
                    f"{camera} has a bandwidth of {bandwidth} MB/hr which exceeds the expected maximum. This typically indicates an issue with the cameras recordings."
                )
                # scale each stream so the per stream values still sum to
                # the clamped total the UI displays alongside them
                scale = MAX_CALCULATED_BANDWIDTH / bandwidth
                bandwidth_by_stream = {
                    stream_type: round(value * scale, 2)
                    for stream_type, value in bandwidth_by_stream.items()
                }
                bandwidth = MAX_CALCULATED_BANDWIDTH

            self.camera_storage_stats[camera] = {
                "needs_refresh": self._needs_refresh(camera),
                "bandwidth": bandwidth,
                "bandwidth_by_stream": bandwidth_by_stream,
            }
            logger.debug(f"{camera} has a bandwidth of {bandwidth} MiB/hr.")

    def calculate_camera_usages(self) -> dict[str, dict]:
        """Calculate the storage usage of each camera."""
        usages: dict[str, dict] = {}

        for camera in list(self.config.cameras):
            # Skip replay cameras
            if camera.startswith(REPLAY_CAMERA_PREFIX):
                continue

            stream_usages = {
                row["stream_type"]: row["usage"] or 0
                for row in cast(
                    Iterable[dict[str, Any]],
                    Recordings.select(
                        Recordings.stream_type,
                        fn.SUM(Recordings.segment_size).alias("usage"),
                    )
                    .where(Recordings.camera == camera, Recordings.segment_size != 0)
                    .group_by(Recordings.stream_type)
                    .dicts(),
                )
            }
            stream_bandwidths = self.camera_storage_stats.get(camera, {}).get(
                "bandwidth_by_stream", {}
            )

            usages[camera] = {
                "usage": sum(stream_usages.values()),
                "bandwidth": self.camera_storage_stats.get(camera, {}).get(
                    "bandwidth", 0
                ),
                # only streams with segments on disk are reported, so a camera
                # keeps its sub entry until sub retention expires those segments.
                # bandwidth is null rather than 0 when the cache holds no sample
                # for the stream, since 0 would claim it writes nothing
                "streams": {
                    stream_type: {
                        "usage": stream_usages[stream_type],
                        "bandwidth": stream_bandwidths.get(stream_type),
                    }
                    for stream_type in (STREAM_TYPE_MAIN, STREAM_TYPE_SUB)
                    if stream_usages.get(stream_type)
                },
            }

        return usages

    def check_storage_needs_cleanup(self, folder: str | None = None) -> bool:
        """Return if storage needs cleanup.

        Args:
            folder: Where recordings are, or None for where new ones go
        """
        # currently runs cleanup if less than 1 hour of space is left
        # disk_usage should not spin up disks
        hourly_bandwidth = self.expected_hourly_bandwidth()
        remaining_storage = round(
            shutil.disk_usage(folder or recordings_folder()).free / pow(2, 20), 1
        )
        logger.debug(
            f"Storage cleanup check: {hourly_bandwidth} hourly with remaining storage: {remaining_storage}."
        )
        return remaining_storage < float(hourly_bandwidth)

    def reduce_storage_consumption(self, folder: str | None = None) -> None:
        """Remove oldest hour of recordings.

        Args:
            folder: Where recordings are, or None for where new ones go
        """
        logger.debug("Starting storage cleanup.")
        hourly_bandwidth = self.expected_hourly_bandwidth()
        folder = folder or recordings_folder()

        # deleting recordings on one disk doesn't help the others
        with deleting_recordings():
            deleted_segments_size = self.delete_oldest(
                folder if other_folders() else None, hourly_bandwidth
            )

        if deleted_segments_size < hourly_bandwidth:
            logger.error(
                f"Could not clear {hourly_bandwidth} MB, currently {deleted_segments_size:.2f} MB have been cleared."
            )
            self.retention_unmet = True
        else:
            logger.info(f"Cleaned up {deleted_segments_size:.2f} MB of recordings")
            self.retention_unmet = False

    def keep_limit(self) -> None:
        """Delete the oldest recordings if Frigate would take more than it may."""
        if not (limit := self._limit()):
            self.others_size = None

            if self.is_limit_too_small is not False:
                self.is_limit_too_small = False
                resolve_notice("storage_limit_too_small")

            return

        now = time.monotonic()

        if self.others_size is None or now - self._others_counted > OTHERS_INTERVAL:
            self.others_size = folder_size(CLIPS_DIR) + folder_size(EXPORT_DIR)
            self._others_counted = now

        # what's on a disk that isn't there takes no room, and can't be deleted
        away = out_of_reach()
        reserve = min(
            self.expected_hourly_bandwidth() * LIMIT_RESERVE, limit * MAX_LIMIT_RESERVE
        )
        excess = self._recordings_size(away) + self.others_size + reserve - limit
        is_kept = True

        if excess > 0:
            # not just a little every time
            excess += reserve
            logger.info(
                f"Storage limit reached, deleting {excess:.0f} MB of recordings"
            )

        while excess > 0 and limit == self._limit() and not self.stop_event.is_set():
            size = min(excess, DELETE_AT_ONCE)

            with deleting_recordings():
                deleted = self.delete_oldest(
                    None, size, time.time() - ALWAYS_KEEP, away
                )

            excess -= deleted

            if deleted < size:
                # the reserve isn't worth a complaint
                is_kept = excess <= 2 * reserve
                break

        if self.is_limit_too_small is not (not is_kept):
            self.is_limit_too_small = not is_kept

            if is_kept:
                resolve_notice("storage_limit_too_small")
            else:
                logger.warning("The storage limit is too small, nothing left to delete")
                raise_notice(
                    "storage_limit_too_small",
                    params={
                        "limit": round(limit / 1024),
                        "others": round(self.others_size / 1024, 1),
                    },
                )

    def _limit(self) -> float | None:
        """The most that Frigate may store, in MB."""
        max_gb = self._get_config().record.max_gb
        return max_gb * 1024 if max_gb else None

    @staticmethod
    def _recordings_size(away: list[str]) -> float:
        query = Recordings.select(fn.SUM(Recordings.segment_size))
        where = outside(away)
        size: float | None = (query if where is None else query.where(where)).scalar()
        return size or 0.0

    def delete_oldest(
        self,
        folder: str | None,
        size: float,
        before: float | None = None,
        away: Iterable[str] = (),
    ) -> float:
        """Delete the oldest recordings until there's more room.

        Args:
            folder: Only recordings in this folder, or all of them
            size: How much to delete at least, in MB
            before: Only recordings that ended before this time
            away: No recordings in these folders

        Returns:
            How much was deleted, in MB
        """
        deleted_segments_size = 0.0
        query = Recordings.select(
            Recordings.id,
            Recordings.camera,
            Recordings.start_time,
            Recordings.end_time,
            Recordings.segment_size,
            Recordings.path,
        )

        # the path begins with the hour, too, and has an index of its own
        if folder:
            query = query.where(below(folder)).order_by(Recordings.path)
        else:
            query = query.order_by(Recordings.start_time.asc())

        if (where := outside(away)) is not None:
            query = query.where(where)

        if before is not None:
            query = query.where(Recordings.end_time < before)

        failures = 0
        deleted_recordings = []

        for recording in in_pages(query.namedtuples()):
            # check if enough storage has been reclaimed
            if deleted_segments_size > size:
                break

            try:
                clear_and_unlink(Path(recording.path), missing_ok=False)
                deleted_recordings.append(recording)
                deleted_segments_size += recording.segment_size
            except FileNotFoundError:
                # this file was not found so we must assume no space was cleaned up
                pass
            except OSError as error:
                # either this file is damaged, or the whole disk
                logger.error(f"Unable to delete {recording.path}: {error.strerror}")
                failures += 1

                if failures == 10:
                    break

        self._remove_from_db(deleted_recordings)
        return deleted_segments_size

    def forget_recordings(self, folder: str) -> None:
        """Remove recordings from the database whose files are gone for good."""
        logger.info(f"The recordings in {folder} are gone")

        while recordings := list(
            Recordings.select(
                Recordings.id,
                Recordings.camera,
                Recordings.start_time,
                Recordings.end_time,
            )
            .where(below(folder))
            .order_by(Recordings.path)
            .limit(5000)
            .namedtuples()
        ):
            self._remove_from_db(recordings)

    def _remove_from_db(self, deleted_recordings: list[Any]) -> None:
        """Remove recordings, and tell their events that they have no clip any more."""
        logger.debug(f"Expiring {len(deleted_recordings)} recordings")
        # delete up to 100,000 at a time
        max_deletes = 100000

        # Update has_clip for events that overlap with deleted recordings
        if deleted_recordings:
            # Group deleted recordings by camera
            camera_recordings = {}
            for recording in deleted_recordings:
                if recording.camera not in camera_recordings:
                    camera_recordings[recording.camera] = {
                        "min_start": recording.start_time,
                        "max_end": recording.end_time,
                    }
                else:
                    camera_recordings[recording.camera]["min_start"] = min(
                        camera_recordings[recording.camera]["min_start"],
                        recording.start_time,
                    )
                    camera_recordings[recording.camera]["max_end"] = max(
                        camera_recordings[recording.camera]["max_end"],
                        recording.end_time,
                    )

            # Find all events that overlap with deleted recordings time range per camera
            events_to_update = []
            for camera, time_range in camera_recordings.items():
                overlapping_events = Event.select(Event.id).where(
                    Event.camera == camera,
                    Event.has_clip == True,
                    Event.start_time < time_range["max_end"],
                    Event.end_time > time_range["min_start"],
                )

                for event in overlapping_events:
                    events_to_update.append(event.id)

            # Update has_clip to False for overlapping events
            if events_to_update:
                for i in range(0, len(events_to_update), max_deletes):
                    batch = events_to_update[i : i + max_deletes]
                    Event.update(has_clip=False).where(Event.id << batch).execute()
                logger.debug(
                    f"Updated has_clip to False for {len(events_to_update)} events"
                )

        deleted_recordings_list = [r.id for r in deleted_recordings]
        for i in range(0, len(deleted_recordings_list), max_deletes):
            Recordings.delete().where(
                Recordings.id << deleted_recordings_list[i : i + max_deletes]
            ).execute()

    def run(self) -> None:
        """Check every 5 minutes if storage needs to be cleaned up."""
        if self.config.safe_mode:
            logger.info("Safe mode enabled, skipping storage maintenance")
            self.config_subscriber.stop()
            return

        self.calculate_camera_bandwidth()
        last_check, last_limit = time.monotonic(), None

        while not self.stop_event.wait(SETTINGS_INTERVAL):
            limit = self._limit()

            if (
                limit == last_limit
                and time.monotonic() - last_check < CHECK_INTERVAL - SETTINGS_INTERVAL
            ):
                continue

            try:
                self._maintain_once()
            except Exception:
                logger.exception("Storage maintenance failed, trying again later")

            last_check, last_limit = time.monotonic(), limit

        self.config_subscriber.stop()
        logger.info("Exiting storage maintainer...")

    def _maintain_once(self) -> None:
        updated_topics = self.config_subscriber.check_for_updates()

        for camera in updated_topics.get(CameraConfigUpdateEnum.record.name, []):
            if camera in self.camera_storage_stats:
                self.camera_storage_stats[camera]["needs_refresh"] = True

        if not self.camera_storage_stats or True in [
            r["needs_refresh"] for r in self.camera_storage_stats.values()
        ]:
            self.calculate_camera_bandwidth()
            logger.debug(f"Default camera bandwidths: {self.camera_storage_stats}.")

        if places := get_places():
            places.check()

        self.keep_limit()
        self._keep_former_disk_usable()

        if self.check_storage_needs_cleanup():
            second_disk = get_second_disk()

            if second_disk and second_disk.is_making_room():
                logger.info("Little recording space left, moving recordings...")
                return

            logger.info(
                "Less than 1 hour of recording space left, running storage maintenance..."
            )
            self.reduce_storage_consumption()
        else:
            self.retention_unmet = False

    def _keep_former_disk_usable(self) -> None:
        """Clips and exports still go to the standard disk if recordings don't."""
        former = standard_folder()

        if (
            former != recordings_folder()
            and ends(former)[0]
            and self.check_storage_needs_cleanup(former)
        ):
            self.reduce_storage_consumption(former)
