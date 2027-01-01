"""Maintain recording segments in cache."""

import asyncio
import contextlib
import datetime
import logging
import os
import random
import string
import threading
import time
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import Future
from multiprocessing.synchronize import Event as MpEvent
from pathlib import Path
from typing import Any, TypeVar

import numpy as np
import psutil
from peewee import fn

from frigate.comms.detections_updater import DetectionSubscriber, DetectionTypeEnum
from frigate.comms.inter_process import InterProcessRequestor
from frigate.comms.recordings_updater import (
    RecordingsDataPublisher,
    RecordingsDataTypeEnum,
)
from frigate.config import FrigateConfig, RetainModeEnum
from frigate.config.camera.updater import (
    CameraConfigUpdateEnum,
    CameraConfigUpdateSubscriber,
)
from frigate.const import (
    CACHE_DIR,
    CACHE_SEGMENT_FORMAT,
    FAST_QUEUE_TIMEOUT,
    INSERT_MANY_RECORDINGS,
    MAX_SEGMENT_DURATION,
    MAX_SEGMENTS_IN_CACHE,
    STREAM_TYPE_MAIN,
    STREAM_TYPE_SUB,
    SUB_CACHE_TAG,
)
from frigate.models import Recordings, ReviewSegment
from frigate.notices import raise_notice
from frigate.recording_place import recordings_folder, standard_folder
from frigate.review.types import SeverityEnum
from frigate.sounds.ear import Heard
from frigate.sounds.recordings import RecordingListener, get_level
from frigate.track.passed import Passed
from frigate.util.media import REMUX_FFMPEG_PATH, get_playback_index
from frigate.util.mp4 import read_movie, save_with_index_first
from frigate.util.ownership import chown_to_runtime
from frigate.util.services import get_video_properties

logger = logging.getLogger(__name__)

T = TypeVar("T")

# ffmpeg messages that mean the cache segment itself cannot be read
UNREADABLE_INPUT_ERRORS = (
    "Could not find codec parameters",
    "moov atom not found",
    "Invalid data found when processing input",
)
MAX_UNREADABLE_ATTEMPTS = 3

# seconds until ffmpeg must have copied a segment, which otherwise takes a fraction
# of one. While it hangs, no camera's recordings are saved
REMUX_TIMEOUT = 60
# how much of its output to log if it fails. It has a line for every damaged frame
MAX_LOGGED_LINES = 20

STALE_RECORDINGS_INFO_TTL = MAX_SEGMENTS_IN_CACHE * MAX_SEGMENT_DURATION * 2

# cache filenames have whole-second resolution, so a contiguous segment's
# parsed start lands up to 1s before the previous segment's true end
SEGMENT_CHAIN_TOLERANCE_S = 1.0

# pictures don't arrive evenly, so a segment that starts close to a full second can
# seem to start this much outside of the one in its name
SEGMENT_START_JITTER_S = 0.25

# against an mtime-measured start, disagreement beyond this means
# accumulated probe-duration error and the chain re-anchors on the mtime
SEGMENT_CHAIN_DRIFT_LIMIT_S = 0.5

# probing every cached segment at once starves the camera and detection
# processes, and the probes then blow their own timeouts together, so
# segments get discarded as corrupt and the record watchdog restarts ffmpeg
MAX_CONCURRENT_SEGMENT_PROBES = 4

# a stream's segments are all of one kind, or of two if some of them lack the audio
MAX_KNOWN_FORMATS = 8
# how much ffprobe's durations may differ from those in the index of a segment
INDEX_TOLERANCE_S = 0.05


# seconds until the chosen folder is tried again after a problem
FOLDER_PAUSE = 300
# how long it may take to make a folder or a tiny file there. A disk may have to wake
# up first
FOLDER_TIMEOUT = 15
# and to write a segment, which has a few MB
FOLDER_SAVE_TIMEOUT = 30


async def in_time(seconds: float, work: Callable[..., T], *args: Any) -> T:
    """Do something in a thread that nobody has to wait for if it never ends.

    Raises:
        TimeoutError: It takes too long
    """
    future: Future[T] = Future()

    def run() -> None:
        try:
            future.set_result(work(*args))
        except Exception as error:
            future.set_exception(error)

    threading.Thread(target=run, name="recording_folder", daemon=True).start()
    # what still comes later is of no interest to anybody
    return await asyncio.wait_for(asyncio.shield(asyncio.wrap_future(future)), seconds)


def make_directories(root: str, file_path: str) -> bool:
    """Make the directories for a recording. Returns whether it doesn't exist yet."""
    directory = os.path.dirname(file_path)
    os.makedirs(directory, exist_ok=True)

    # own every level makedirs creates so the host user can prune recordings
    level = directory
    while level != root:
        chown_to_runtime(level)
        level = os.path.dirname(level)

    return not os.path.exists(file_path)


def try_folder(folder: str) -> None:
    """Make sure that files can be written to a folder, or raise an OSError."""
    probe = os.path.join(folder, f".{random.getrandbits(64):016x}")

    try:
        with open(probe, "wb") as file:
            file.write(b"1")
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(probe)


def parse_cache_segment_name(basename: str) -> tuple[str, str, str] | None:
    """Parse a cache segment basename into (camera, stream_type, date).

    Main segments are named {camera}@{date}; sub segments {camera}@sub@{date}.
    """
    try:
        prefix, date = basename.rsplit("@", maxsplit=1)
    except ValueError:
        return None

    if prefix.endswith(SUB_CACHE_TAG):
        return (prefix[: -len(SUB_CACHE_TAG)], STREAM_TYPE_SUB, date)

    return (prefix, STREAM_TYPE_MAIN, date)


def format_segment_details(cache_path: str, segment_info: dict[str, Any]) -> str:
    """Comma separated facts about a segment, for discard warnings."""
    details: list[str] = []

    duration = segment_info.get("duration", -1)

    if duration != -1:
        details.append(f"duration: {duration:.2f}s")

    try:
        details.append(f"size: {os.path.getsize(cache_path) / 1024:.1f} KB")
    except OSError:
        pass

    details.append(f"video: {segment_info.get('video_codec') or 'none'}")

    if segment_info.get("has_audio"):
        audio = segment_info.get("audio_codec") or "unknown"
        rate = segment_info.get("audio_rate")
        details.append(f"audio: {audio} {rate}Hz" if rate else f"audio: {audio}")
    else:
        details.append("audio: none")

    return ", ".join(details)


def segment_path_time(cache_path: str) -> datetime.datetime | None:
    """Timestamp a segment's recording path is built from, or None if unparsable.

    Recording paths carry one second of resolution, and so does ffmpeg's cache
    segment template, which makes a cache file name unique per camera stream
    and second. Resolved start times are not: a stream cutting segments faster
    than once a second resolves consecutive segments into the same second, and
    building the path from those collides on the unique path index.
    """
    parsed = parse_cache_segment_name(Path(cache_path).stem)

    if parsed is None:
        return None

    try:
        return datetime.datetime.strptime(parsed[2], CACHE_SEGMENT_FORMAT).astimezone(
            datetime.UTC
        )
    except ValueError:
        return None


class SegmentInfo:
    def __init__(
        self,
        motion_count: int,
        active_object_count: int,
        region_count: int,
        average_dBFS: int,
        motion_heatmap: dict[str, int] | None = None,
    ) -> None:
        self.motion_count = motion_count
        self.active_object_count = active_object_count
        self.region_count = region_count
        self.average_dBFS = average_dBFS
        self.motion_heatmap = motion_heatmap

    def should_discard_segment(self, retain_mode: RetainModeEnum) -> bool:
        keep = False

        # all mode should never discard
        if retain_mode == RetainModeEnum.all:
            keep = True

        # motion mode should keep if motion or audio is detected
        if (
            not keep
            and retain_mode == RetainModeEnum.motion
            and (self.motion_count > 0 or self.average_dBFS != 0)
        ):
            keep = True

        # active objects mode should keep if any active objects are detected
        if not keep and self.active_object_count > 0:
            keep = True

        return not keep


class RecordingMaintainer(threading.Thread):
    # move_files replaces this per cycle: an asyncio primitive binds to the
    # first event loop that contends it, and every cycle runs in a new loop
    probe_semaphore = asyncio.Semaphore(MAX_CONCURRENT_SEGMENT_PROBES)

    def __init__(self, config: FrigateConfig, stop_event: MpEvent):
        super().__init__(name="recording_maintainer")
        self.config = config

        # create communication for retained recordings
        self.requestor = InterProcessRequestor()
        self.config_subscriber = CameraConfigUpdateSubscriber(
            self.config,
            self.config.cameras,
            [
                CameraConfigUpdateEnum.add,
                CameraConfigUpdateEnum.record,
                CameraConfigUpdateEnum.sounds,
            ],
        )
        self.detection_subscriber = DetectionSubscriber(DetectionTypeEnum.all.value)
        self.recordings_publisher = RecordingsDataPublisher()
        self.listener = RecordingListener(self.config, self.requestor)

        self.stop_event = stop_event
        # when recordings couldn't go to the folder that somebody has chosen
        self.folder_failed_at: float | None = None
        self.object_recordings_info: dict[str, list] = defaultdict(list)
        self.audio_recordings_info: dict[str, list] = defaultdict(list)
        # cache_path -> failed remux attempts caused by an unreadable input
        self.unreadable_segments: dict[str, int] = {}
        # what ffprobe says about each kind of segment of a (camera, stream_type)
        self.known_formats: dict[tuple[str, str], dict[bytes, dict[str, Any]]] = (
            defaultdict(dict)
        )
        # cache_path -> (end_time, duration, has_audio, audio_rate,
        # audio_codec, video_codec, keyframes, audio_duration, heard)
        self.end_time_cache: dict[
            str,
            tuple[
                datetime.datetime,
                float,
                bool | None,
                int | None,
                str | None,
                str | None,
                list[int] | None,
                float | None,
                Heard | None,
            ],
        ] = {}
        # last known capture end per (camera, stream_type); 0.0 marks a key
        # whose DB seed found no rows
        self.last_segment_end: dict[tuple[str, str], float] = {}
        self.unexpected_cache_files_logged: bool = False
        # length of each (camera, stream_type)'s current run of segments
        # with almost no audio
        self.audio_dropout_seconds: dict[tuple[str, str], float] = {}

    def _get_last_segment_end(self, camera: str, stream_type: str) -> float | None:
        """Return the last known capture end time for a camera stream.

        Lazily seeds from the most recent stored recording so start-time
        chains survive restarts.
        """
        key = (camera, stream_type)

        if key not in self.last_segment_end:
            last_db_end = (
                Recordings.select(fn.MAX(Recordings.end_time))
                .where(
                    Recordings.camera == camera,
                    Recordings.stream_type == stream_type,
                )
                .scalar()
            )
            # the 0.0 sentinel keeps the seed query from repeating
            self.last_segment_end[key] = last_db_end if last_db_end is not None else 0.0

        return self.last_segment_end[key] or None

    def _track_audio_dropout(
        self,
        camera: str,
        stream_type: str,
        duration: float,
        has_audio: bool | None,
        audio_duration: float | None,
    ) -> None:
        """Raise a notice once a minute of a stream's segments has almost no audio.

        Browsers stall playback where the audio runs out, so these recordings
        play badly in History. A segment with an audio track that covers under
        10% of it adds to the run, and one covering at least half resets it.
        Segments without an audio track never count, so recording without
        audio never raises it.
        """
        if duration < 5 or not has_audio or audio_duration is None:
            return

        key = (camera, stream_type)
        coverage = audio_duration / duration

        if coverage >= 0.5:
            self.audio_dropout_seconds.pop(key, None)
            return

        if coverage >= 0.1:
            return

        total = self.audio_dropout_seconds.get(key, 0.0)
        self.audio_dropout_seconds[key] = total + duration

        if total < 60 <= total + duration:
            raise_notice(
                "recording_audio_dropout", scope=camera, params={"camera": camera}
            )

    def _resolve_segment_start(
        self,
        camera: str,
        stream_type: str,
        filename_start: datetime.datetime,
        duration: float,
        cache_path: str,
    ) -> datetime.datetime:
        """Resolve a segment's true start time from its cache file.

        Cache filenames carry whole-second resolution, so the parsed start
        sits up to 1s early. The cache file's mtime is the wall clock when
        ffmpeg rolled the segment, so mtime minus the probed duration
        restores the fractional start. Contiguous segments still chain to
        the previous segment's end so rows stay exactly adjacent.
        """
        filename_ts = filename_start.timestamp()

        def fits_filename(start: float) -> bool:
            return (
                -SEGMENT_START_JITTER_S
                <= start - filename_ts
                < SEGMENT_CHAIN_TOLERANCE_S + SEGMENT_START_JITTER_S
            )

        measured: float | None = None
        try:
            mtime = os.path.getmtime(cache_path)
        except OSError:
            mtime = None
        if mtime is not None:
            candidate = mtime - duration
            # media shorter than its wall span (a stalled stream, an early
            # close) derives a start past the truncation window, where the
            # floored filename start is safer
            if fits_filename(candidate):
                measured = candidate

        last_end = self._get_last_segment_end(camera, stream_type)

        if measured is not None:
            if (
                last_end is not None
                and abs(last_end - measured) < SEGMENT_CHAIN_DRIFT_LIMIT_S
            ):
                return datetime.datetime.fromtimestamp(last_end, tz=datetime.UTC)
            return datetime.datetime.fromtimestamp(measured, tz=datetime.UTC)

        # no usable mtime: capture is continuous within a run, so a
        # filename start just before the previous end chains to that end
        if last_end is not None and fits_filename(last_end):
            return datetime.datetime.fromtimestamp(last_end, tz=datetime.UTC)

        return filename_start

    async def move_files(self) -> None:
        self.probe_semaphore = asyncio.Semaphore(MAX_CONCURRENT_SEGMENT_PROBES)

        cache_files = [
            d
            for d in os.listdir(CACHE_DIR)
            if os.path.isfile(os.path.join(CACHE_DIR, d))
            and d.endswith(".mp4")
            and not d.startswith("preview_")
        ]

        # publish newest cached segment per camera stream (including in use files)
        newest_cache_segments: dict[tuple[str, str], dict[str, Any]] = {}
        for cache in cache_files:
            cache_path = os.path.join(CACHE_DIR, cache)
            basename = os.path.splitext(cache)[0]
            parsed = parse_cache_segment_name(basename)
            if parsed is None:
                if not self.unexpected_cache_files_logged:
                    logger.warning(f"Skipping unexpected files in cache, e.g. {cache}")
                    self.unexpected_cache_files_logged = True
                continue
            camera, stream_type, date = parsed

            start_time = datetime.datetime.strptime(
                date, CACHE_SEGMENT_FORMAT
            ).astimezone(datetime.UTC)
            key = (camera, stream_type)
            if (
                key not in newest_cache_segments
                or start_time > newest_cache_segments[key]["start_time"]
            ):
                newest_cache_segments[key] = {
                    "start_time": start_time,
                    "cache_path": cache_path,
                }

        for (camera, stream_type), newest in newest_cache_segments.items():
            self.recordings_publisher.publish(
                (
                    camera,
                    stream_type,
                    newest["start_time"].timestamp(),
                    newest["cache_path"],
                ),
                RecordingsDataTypeEnum.latest.value,
            )
        # publish None for streams with no cache files (but only if we know the camera exists)
        for camera_name, camera_config in self.config.cameras.items():
            stream_types = [STREAM_TYPE_MAIN]

            if camera_config.record.sub.enabled:
                stream_types.append(STREAM_TYPE_SUB)

            for stream_type in stream_types:
                if (camera_name, stream_type) not in newest_cache_segments:
                    self.recordings_publisher.publish(
                        (camera_name, stream_type, None, None),
                        RecordingsDataTypeEnum.latest.value,
                    )

        files_in_use = []
        for process in psutil.process_iter():
            try:
                if process.name() != "ffmpeg":
                    continue
                file_list = process.open_files()
                if file_list:
                    for nt in file_list:
                        if nt.path.startswith(CACHE_DIR):
                            files_in_use.append(nt.path.split("/")[-1])
            except psutil.Error:
                continue

        # group recordings by camera and stream type (skip in-use for validation/moving)
        grouped_recordings: defaultdict[tuple[str, str], list[dict[str, Any]]] = (
            defaultdict(list)
        )
        for cache in cache_files:
            # Skip files currently in use
            if cache in files_in_use:
                continue

            cache_path = os.path.join(CACHE_DIR, cache)
            basename = os.path.splitext(cache)[0]
            parsed = parse_cache_segment_name(basename)
            if parsed is None:
                if not self.unexpected_cache_files_logged:
                    logger.warning(f"Skipping unexpected files in cache, e.g. {cache}")
                    self.unexpected_cache_files_logged = True
                continue
            camera, stream_type, date = parsed

            # important that start_time is utc because recordings are stored and compared in utc
            start_time = datetime.datetime.strptime(
                date, CACHE_SEGMENT_FORMAT
            ).astimezone(datetime.UTC)

            grouped_recordings[(camera, stream_type)].append(
                {
                    "cache_path": cache_path,
                    "start_time": start_time,
                    "stream_type": stream_type,
                }
            )

        # delete all cached files past the most recent MAX_SEGMENTS_IN_CACHE
        keep_count = MAX_SEGMENTS_IN_CACHE
        for key in grouped_recordings.keys():
            camera, stream_type = key

            # sort based on start time
            grouped_recordings[key] = sorted(
                grouped_recordings[key], key=lambda s: s["start_time"]
            )

            camera_info = self.object_recordings_info[camera]
            most_recently_processed_frame_time = (
                camera_info[-1][0] if len(camera_info) > 0 else 0
            )

            processed_segment_count = len(
                list(
                    filter(
                        lambda r: (
                            r["start_time"].timestamp()
                            < most_recently_processed_frame_time
                        ),
                        grouped_recordings[key],
                    )
                )
            )

            # see if the recording mover is too slow and segments need to be deleted
            if processed_segment_count > keep_count:
                logger.warning(
                    f"Unable to keep up with recording segments in cache for {camera}. Keeping the {keep_count} most recent segments out of {processed_segment_count} and discarding the rest..."
                )
                to_remove = grouped_recordings[key][:-keep_count]
                for rec in to_remove:
                    cache_path = rec["cache_path"]
                    Path(cache_path).unlink(missing_ok=True)
                    self.end_time_cache.pop(cache_path, None)
                grouped_recordings[key] = grouped_recordings[key][-keep_count:]

            # see if detection has failed and unprocessed segments need to be deleted
            unprocessed_segment_count = (
                len(grouped_recordings[key]) - processed_segment_count
            )
            if unprocessed_segment_count > keep_count:
                logger.warning(
                    f"Too many unprocessed recording segments in cache for {camera}. This likely indicates an issue with the detect stream, keeping the {keep_count} most recent segments out of {unprocessed_segment_count} and discarding the rest..."
                )
                to_remove = grouped_recordings[key][:-keep_count]
                for rec in to_remove:
                    cache_path = rec["cache_path"]
                    Path(cache_path).unlink(missing_ok=True)
                    self.end_time_cache.pop(cache_path, None)
                grouped_recordings[key] = grouped_recordings[key][-keep_count:]

        # frame stats are shared per camera across stream types, so trimming
        # to one stream's oldest cache would pop frames the other still needs
        min_start_per_camera: dict[str, float] = {}
        for key, recordings in grouped_recordings.items():
            camera, _ = key
            oldest_start = recordings[0]["start_time"].timestamp()
            if (
                camera not in min_start_per_camera
                or oldest_start < min_start_per_camera[camera]
            ):
                min_start_per_camera[camera] = oldest_start

        for camera, min_start in min_start_per_camera.items():
            # clear out all the object recording info for old frames
            while (
                len(self.object_recordings_info[camera]) > 0
                and self.object_recordings_info[camera][0][0] < min_start
            ):
                self.object_recordings_info[camera].pop(0)

            # clear out all the audio recording info for old frames
            while (
                len(self.audio_recordings_info[camera]) > 0
                and self.audio_recordings_info[camera][0][0] < min_start
            ):
                self.audio_recordings_info[camera].pop(0)

        tasks = []
        reviews_by_camera: dict[str, Any] = {}
        for key, recordings in grouped_recordings.items():
            camera, stream_type = key

            # get all reviews whose post capture reaches the oldest cache file
            # or with end_time None; shared across stream types
            if camera not in reviews_by_camera:
                post_capture = (
                    self.config.cameras[camera].record.event_post_capture
                    if camera in self.config.cameras
                    else 0
                )
                reviews_by_camera[camera] = (
                    ReviewSegment.select(
                        ReviewSegment.start_time,
                        ReviewSegment.end_time,
                        ReviewSegment.severity,
                        ReviewSegment.data,
                    )
                    .where(
                        ReviewSegment.camera == camera,
                        (ReviewSegment.end_time == None)
                        | (
                            ReviewSegment.end_time
                            >= min_start_per_camera[camera] - post_capture
                        ),
                    )
                    .order_by(ReviewSegment.start_time)
                )
            reviews = reviews_by_camera[camera]

            # probes run concurrently, but each segment's start chains off the
            # previous segment's end, so starts resolve in segment order
            previous: asyncio.Event | None = None
            for recording in recordings:
                resolved = asyncio.Event()
                tasks.append(
                    self._validate_in_order(
                        camera, reviews, recording, previous, resolved
                    )
                )
                previous = resolved

            # publish most recently available recording time and None if disabled
            if stream_type == STREAM_TYPE_MAIN:
                camera_cfg = self.config.cameras.get(camera)
                self.recordings_publisher.publish(
                    (
                        camera,
                        stream_type,
                        recordings[0]["start_time"].timestamp()
                        if camera_cfg and camera_cfg.record.enabled
                        else None,
                        None,
                    ),
                    RecordingsDataTypeEnum.saved.value,
                )

        self._expire_stale_recordings_info(grouped_recordings)

        # one segment must not abort the cycle: an exception propagating out
        # of gather would abandon the other segments' in-flight probes
        results: list[dict[str, Any] | None | BaseException] = await asyncio.gather(
            *tasks, return_exceptions=True
        )

        recordings_to_insert: list[dict[str, Any]] = []

        for result in results:
            if isinstance(result, BaseException):
                logger.error(
                    "Failed to validate and move a recording segment", exc_info=result
                )
                continue

            if result is not None:
                recordings_to_insert.append(result)

        # fire and forget recordings entries
        self.requestor.send_data(INSERT_MANY_RECORDINGS, recordings_to_insert)

    def _expire_stale_recordings_info(
        self, grouped_recordings: defaultdict[tuple[str, str], list[dict[str, Any]]]
    ) -> None:
        expire_before = datetime.datetime.now().timestamp() - STALE_RECORDINGS_INFO_TTL
        # a camera is still active when any of its streams cached segments
        cameras_with_cache = {camera for camera, _ in grouped_recordings}

        for recordings_info in (
            self.object_recordings_info,
            self.audio_recordings_info,
        ):
            for camera in list(recordings_info.keys()):
                if camera in cameras_with_cache:
                    continue
                info = recordings_info[camera]
                while info and info[0][0] < expire_before:
                    info.pop(0)

    async def _validate_in_order(
        self,
        camera: str,
        reviews: Any,
        recording: dict[str, Any],
        previous_start: asyncio.Event | None,
        start_resolved: asyncio.Event,
    ) -> dict[str, Any] | None:
        """Validate a segment, always releasing the next one in its stream."""
        try:
            return await self.validate_and_move_segment(
                camera, reviews, recording, previous_start, start_resolved
            )
        finally:
            start_resolved.set()

    def drop_segment(self, cache_path: str) -> None:
        Path(cache_path).unlink(missing_ok=True)
        self.end_time_cache.pop(cache_path, None)
        self.unreadable_segments.pop(cache_path, None)

    async def _inspect_segment(
        self, camera: str, stream_type: str, cache_path: str
    ) -> tuple[dict[str, Any], list[int] | None, float | None]:
        """Find out what's in a cache segment, like _probe_segment does.

        Starting ffprobe for every segment takes more CPU time than the recording
        itself, although the segments of a stream only differ in what their index tells
        within a millisecond. So ffprobe is just asked about the first one of a kind,
        for the names of the codecs and to be sure that the index is understood.
        """
        try:
            movie = read_movie(cache_path)
        except Exception as e:
            logger.debug(f"Unable to read the index of {cache_path}: {e!r}")
            return await self._probe_segment(cache_path)

        keyframes = [int(time * 1000) for time in movie.keyframes]
        audio_duration = movie.sound or 0.0
        formats = self.known_formats[(camera, stream_type)]

        if movie.format not in formats:
            probed = await self._probe_segment(cache_path)
            segment_info, probed_keyframes, probed_audio = probed

            if (
                probed_keyframes is None
                or probed_audio is None
                or len(probed_keyframes) != len(keyframes)
                or abs(probed_audio - audio_duration) > INDEX_TOLERANCE_S
                or abs(segment_info["duration"] - movie.duration) > INDEX_TOLERANCE_S
                or segment_info["has_audio"] != (movie.sound is not None)
            ):
                return probed

            if len(formats) >= MAX_KNOWN_FORMATS:
                formats.clear()

            formats[movie.format] = segment_info

        return (
            {**formats[movie.format], "duration": movie.duration},
            keyframes,
            audio_duration,
        )

    async def _probe_segment(
        self, cache_path: str
    ) -> tuple[dict[str, Any], list[int] | None, float | None]:
        """Let ffprobe find out what's in a cache segment.

        Returns:
            Facts about the segment, when its keyframes come, and the length of its
            audio. Without a valid video or duration, there are just the facts
        """
        async with self.probe_semaphore:
            segment_info = await get_video_properties(
                self.config.ffmpeg, cache_path, get_duration=True
            )

        if (
            not segment_info.get("has_valid_video", False)
            or not 0 < float(segment_info.get("duration", -1)) < MAX_SEGMENT_DURATION
        ):
            return segment_info, None, None

        # playback snaps mid-file entry points against these offsets instead of
        # probing files on demand
        async with self.probe_semaphore:
            keyframes, audio_duration = await get_playback_index(cache_path)

        return segment_info, keyframes, audio_duration

    def _give_up_on_unreadable(self, cache_path: str, stderr: str) -> bool:
        """Drop a cache segment ffmpeg cannot read after a few attempts.

        A segment truncated by a crash or power loss otherwise fails to remux
        every few seconds forever. Only input errors count: failures writing
        the output (such as a full disk) keep the segment for the next try.
        """
        if not any(marker in stderr for marker in UNREADABLE_INPUT_ERRORS):
            return False
        attempts = self.unreadable_segments.get(cache_path, 0) + 1
        self.unreadable_segments[cache_path] = attempts
        if attempts < MAX_UNREADABLE_ATTEMPTS:
            return False
        logger.warning(
            f"Discarding unreadable recording segment {cache_path} after "
            f"{attempts} attempts"
        )
        self.drop_segment(cache_path)
        return True

    async def validate_and_move_segment(
        self,
        camera: str,
        reviews: Any,
        recording: dict[str, Any],
        previous_start: asyncio.Event | None = None,
        start_resolved: asyncio.Event | None = None,
    ) -> dict[str, Any] | None:
        cache_path: str = recording["cache_path"]
        start_time: datetime.datetime = recording["start_time"]
        stream_type: str = recording["stream_type"]

        # Just delete files if camera removed or recordings are turned off
        if (
            camera not in self.config.cameras
            or not self.config.cameras[camera].record.enabled
            or (
                stream_type == STREAM_TYPE_SUB
                and not self.config.cameras[camera].record.sub.enabled
            )
        ):
            self.drop_segment(cache_path)
            return None

        if cache_path in self.end_time_cache:
            (
                end_time,
                duration,
                has_audio,
                audio_rate,
                audio_codec,
                video_codec,
                keyframes,
                audio_duration,
                heard,
            ) = self.end_time_cache[cache_path]
            # recover the resolved start rather than reusing the truncated
            # filename timestamp
            start_time = end_time - datetime.timedelta(seconds=duration)
        else:
            segment_info, keyframes, audio_duration = await self._inspect_segment(
                camera, stream_type, cache_path
            )

            if not segment_info.get("has_valid_video", False):
                logger.warning(
                    f"Invalid or missing video stream in segment {cache_path} "
                    f"({format_segment_details(cache_path, segment_info)}). Discarding."
                )
                self.recordings_publisher.publish(
                    (camera, stream_type, start_time.timestamp(), cache_path),
                    RecordingsDataTypeEnum.invalid.value,
                )
                self.drop_segment(cache_path)
                return None

            duration = float(segment_info.get("duration", -1))
            has_audio = segment_info.get("has_audio")
            audio_rate = segment_info.get("audio_rate")
            audio_codec = segment_info.get("audio_codec")
            video_codec = segment_info.get("video_codec")

            # ensure duration is within expected length
            if 0 < duration < MAX_SEGMENT_DURATION:
                if previous_start is not None:
                    await previous_start.wait()

                start_time = self._resolve_segment_start(
                    camera, stream_type, start_time, duration, cache_path
                )
                end_time = start_time + datetime.timedelta(seconds=duration)
                heard = None

                if has_audio and stream_type == STREAM_TYPE_MAIN:
                    heard = await self.listener.listen(
                        camera, cache_path, start_time.timestamp()
                    )

                self.end_time_cache[cache_path] = (
                    end_time,
                    duration,
                    has_audio,
                    audio_rate,
                    audio_codec,
                    video_codec,
                    keyframes,
                    audio_duration,
                    heard,
                )
                # segments later discarded by retention still advance the
                # chain for the next kept segment
                self.last_segment_end[(camera, stream_type)] = end_time.timestamp()
                self._track_audio_dropout(
                    camera, stream_type, duration, has_audio, audio_duration
                )
            else:
                if duration == -1:
                    logger.warning(f"Failed to probe corrupt segment {cache_path}")

                logger.warning(
                    f"Discarding a corrupt recording segment: {cache_path} "
                    f"({format_segment_details(cache_path, segment_info)})"
                )
                self.recordings_publisher.publish(
                    (camera, stream_type, start_time.timestamp(), cache_path),
                    RecordingsDataTypeEnum.invalid.value,
                )
                self.drop_segment(cache_path)
                return None

            # this segment has a valid duration and has video data, so publish an update
            self.recordings_publisher.publish(
                (camera, stream_type, start_time.timestamp(), cache_path),
                RecordingsDataTypeEnum.valid.value,
            )

        # the start is settled, so the next segment of the stream can chain
        # off it while this one waits on retention and the move
        if start_resolved is not None:
            start_resolved.set()

        # assume that empty means the relevant recording info has not been received yet
        camera_info = self.object_recordings_info[camera]
        most_recently_processed_frame_time = (
            camera_info[-1][0] if len(camera_info) > 0 else 0
        )

        # ensure delayed segment info does not lead to lost segments, every
        # retention decision below depends on complete stats for the segment
        if (
            datetime.datetime.fromtimestamp(
                most_recently_processed_frame_time
            ).astimezone(datetime.UTC)
            < end_time
        ):
            return None

        record_config = self.config.cameras[camera].record

        # sub's alerts/detections carry the retain mode directly, unlike
        # main's nested retain config
        if stream_type == STREAM_TYPE_SUB:
            continuous_days = record_config.sub.continuous.days
            motion_days = record_config.sub.motion.days
            alerts_retain_mode = record_config.sub.alerts.mode
            detections_retain_mode = record_config.sub.detections.mode
        else:
            continuous_days = record_config.continuous.days
            motion_days = record_config.motion.days
            alerts_retain_mode = record_config.alerts.retain.mode
            detections_retain_mode = record_config.detections.retain.mode

        segment_stats: SegmentInfo | None = None
        highest = None

        if continuous_days > 0:
            highest = "continuous"
        elif motion_days > 0:
            highest = "motion"

        # if we have continuous or motion recording enabled
        # we should first just check if this segment matches that
        # and avoid any DB calls
        if highest is not None:
            record_mode = (
                RetainModeEnum.all if highest == "continuous" else RetainModeEnum.motion
            )
            segment_stats = self.segment_stats(
                camera, start_time, end_time, get_level(heard)
            )

            # Here we only check if we should move the segment based on non-object recording retention
            # we will always want to check for overlapping review items below before dropping the segment
            if not segment_stats.should_discard_segment(record_mode):
                return await self.move_segment(
                    camera,
                    stream_type,
                    start_time,
                    end_time,
                    duration,
                    cache_path,
                    segment_stats,
                    has_audio,
                    audio_rate,
                    audio_codec,
                    video_codec,
                    keyframes,
                    audio_duration,
                    self.listener.get_rating(camera, heard),
                )

        # we fell through the continuous / motion check, so we need to check the review items
        # if the cached segment overlaps with the review items:
        modes: set[RetainModeEnum] = set()
        for review in reviews:
            severity = SeverityEnum[review.severity]

            # stop once no later review item's pre capture can reach this segment
            if (
                review.start_time - record_config.event_pre_capture
            ) > end_time.timestamp():
                break

            if (
                review.start_time - record_config.get_review_pre_capture(severity)
            ) > end_time.timestamp():
                continue

            # collect every review item that is in progress or ends after the
            # recording starts, since their windows can overlap
            if (
                review.end_time is None
                or (review.end_time + record_config.get_review_post_capture(severity))
                >= start_time.timestamp()
            ):
                modes.add(
                    alerts_retain_mode
                    if review.severity == "alert"
                    else detections_retain_mode
                )

        if modes:
            if segment_stats is None:
                segment_stats = self.segment_stats(
                    camera, start_time, end_time, get_level(heard)
                )

            # keep the segment if any overlapping review item's mode keeps it
            if any(not segment_stats.should_discard_segment(m) for m in modes):
                # move from cache to recordings immediately
                return await self.move_segment(
                    camera,
                    stream_type,
                    start_time,
                    end_time,
                    duration,
                    cache_path,
                    segment_stats,
                    has_audio,
                    audio_rate,
                    audio_codec,
                    video_codec,
                    keyframes,
                    audio_duration,
                    self.listener.get_rating(camera, heard),
                )
            else:
                self.drop_segment(cache_path)
                return None

        # if it doesn't overlap with a review item, drop the segment once it
        # ends more than event_pre_capture before the most recently processed
        # frame. at this point we've already decided not to keep it for
        # continuous/motion retention (either disabled or segment_stats said
        # discard), so waiting longer just fills the cache.
        else:
            retain_cutoff = datetime.datetime.fromtimestamp(
                most_recently_processed_frame_time - record_config.event_pre_capture
            ).astimezone(datetime.UTC)

            if end_time < retain_cutoff:
                self.drop_segment(cache_path)

        return None

    def _compute_motion_heatmap(
        self, camera: str, motion_boxes: list[tuple[int, int, int, int]]
    ) -> dict[str, int] | None:
        """Compute a 16x16 motion intensity heatmap from motion boxes.

        Returns a sparse dict mapping cell index (as string) to intensity (1-255).
        Only cells with motion are included.

        Args:
            camera: Camera name to get detect dimensions from.
            motion_boxes: List of (x1, y1, x2, y2) pixel coordinates.

        Returns:
            Sparse dict like {"45": 3, "46": 5}, or None if no boxes.
        """
        if not motion_boxes:
            return None

        camera_config = self.config.cameras.get(camera)
        if not camera_config:
            return None

        frame_width = camera_config.detect.width
        frame_height = camera_config.detect.height

        if not frame_width or frame_width <= 0 or not frame_height or frame_height <= 0:
            return None

        GRID_SIZE = 16
        counts: dict[int, int] = {}

        for box in motion_boxes:
            if len(box) < 4:
                continue  # type: ignore[unreachable]
            x1, y1, x2, y2 = box

            # Convert pixel coordinates to grid cells
            grid_x1 = max(0, int((x1 / frame_width) * GRID_SIZE))
            grid_y1 = max(0, int((y1 / frame_height) * GRID_SIZE))
            grid_x2 = min(GRID_SIZE - 1, int((x2 / frame_width) * GRID_SIZE))
            grid_y2 = min(GRID_SIZE - 1, int((y2 / frame_height) * GRID_SIZE))

            for y in range(grid_y1, grid_y2 + 1):
                for x in range(grid_x1, grid_x2 + 1):
                    idx = y * GRID_SIZE + x
                    counts[idx] = min(255, counts.get(idx, 0) + 1)

        if not counts:
            return None

        # Convert to string keys for JSON storage
        return {str(k): v for k, v in counts.items()}

    def segment_stats(
        self,
        camera: str,
        start_time: datetime.datetime,
        end_time: datetime.datetime,
        level: int = 0,
    ) -> SegmentInfo:
        """Sum up what happened during a segment.

        Args:
            camera: Where it was recorded
            start_time: When it starts
            end_time: When it ends
            level: dBFS of a sound that it has to be kept for, unless the live
                detection of sounds measures that
        """
        video_frame_count = 0
        active_count = 0
        region_count = 0
        motion_count = 0
        all_motion_boxes: list[tuple[int, int, int, int]] = []

        for frame in self.object_recordings_info[camera]:
            # frame is after end time of segment
            if frame[0] > end_time.timestamp():
                break
            # frame is before start time of segment
            if frame[0] < start_time.timestamp():
                continue

            video_frame_count += 1
            active_count += len(
                [
                    o
                    for o in frame[1]
                    if not o["false_positive"] and o["motionless_count"] == 0
                ]
            )
            motion_count += len(frame[2])
            region_count += len(frame[3])
            # Collect motion boxes for heatmap computation
            all_motion_boxes.extend(frame[2])

            # what moved in frames that were left out before this one
            for obj in frame[1]:
                passed: Passed | None = obj.get("passed")

                if passed:
                    motion_count += len(passed["boxes"])
                    all_motion_boxes.extend(passed["boxes"])

                    if not obj["false_positive"]:
                        active_count += len(passed["boxes"])

        audio_values = []
        for frame in self.audio_recordings_info[camera]:
            # frame is after end time of segment
            if frame[0] > end_time.timestamp():
                break

            # frame is before start time of segment
            if frame[0] < start_time.timestamp():
                continue

            # add active audio label count to count of active objects
            active_count += len(frame[2])

            # add sound level to audio values
            audio_values.append(frame[1])

        average_dBFS = level if not audio_values else np.average(audio_values)

        motion_heatmap = self._compute_motion_heatmap(camera, all_motion_boxes)

        return SegmentInfo(
            motion_count,
            active_count,
            region_count,
            round(average_dBFS),
            motion_heatmap,
        )

    async def move_segment(
        self,
        camera: str,
        stream_type: str,
        start_time: datetime.datetime,
        end_time: datetime.datetime,
        duration: float,
        cache_path: str,
        segment_info: SegmentInfo,
        has_audio: bool | None = None,
        audio_rate: int | None = None,
        audio_codec: str | None = None,
        video_codec: str | None = None,
        keyframes: list[int] | None = None,
        audio_duration: float | None = None,
        sound: float | None = None,
    ) -> dict[str, Any] | None:
        path_time = segment_path_time(cache_path) or start_time

        # directory will be in utc due to path_time being in utc
        # sub segments get a tagged directory to avoid filename collisions
        name = os.path.join(
            path_time.strftime("%Y-%m-%d/%H"),
            camera if stream_type == STREAM_TYPE_MAIN else f"{camera}{SUB_CACHE_TAG}",
            path_time.strftime("%M.%S.mp4"),
        )

        try:
            root = await self._find_working_folder()
            file_path = os.path.join(root, name)

            try:
                is_saved = await self._save_segment(
                    cache_path, root, file_path, start_time
                )
            except OSError as error:
                if root == standard_folder():
                    raise

                self._avoid_folder(error)
                root = standard_folder()
                file_path = os.path.join(root, name)
                is_saved = await self._save_segment(
                    cache_path, root, file_path, start_time
                )

            if is_saved is None:
                return None

            if is_saved:
                try:
                    # get the segment size of the cache file
                    # file without faststart is same size
                    segment_size = round(
                        float(os.path.getsize(cache_path)) / pow(2, 20), 2
                    )
                except OSError:
                    segment_size = 0

                self.drop_segment(cache_path)

                rand_id = "".join(
                    random.choices(string.ascii_lowercase + string.digits, k=6)
                )

                return {
                    Recordings.id.name: f"{start_time.timestamp()}-{rand_id}",
                    Recordings.camera.name: camera,
                    Recordings.stream_type.name: stream_type,
                    Recordings.path.name: file_path,
                    Recordings.start_time.name: start_time.timestamp(),
                    Recordings.end_time.name: end_time.timestamp(),
                    Recordings.duration.name: duration,
                    Recordings.motion.name: segment_info.motion_count,
                    # TODO: update this to store list of active objects at some point
                    Recordings.objects.name: segment_info.active_object_count,
                    Recordings.regions.name: segment_info.region_count,
                    Recordings.dBFS.name: segment_info.average_dBFS,
                    Recordings.segment_size.name: segment_size,
                    Recordings.motion_heatmap.name: segment_info.motion_heatmap,
                    Recordings.has_audio.name: has_audio,
                    Recordings.audio_rate.name: audio_rate,
                    Recordings.audio_codec.name: audio_codec,
                    Recordings.video_codec.name: video_codec,
                    Recordings.keyframes.name: keyframes,
                    Recordings.audio_duration.name: audio_duration,
                    Recordings.sound.name: sound,
                }
        except Exception:
            logger.exception(f"Unable to store recording segment {cache_path}")

        self.drop_segment(cache_path)
        return None

    async def _find_working_folder(self) -> str:
        """The folder that somebody has chosen, or the standard one if that fails."""
        folder = recordings_folder()

        if folder == standard_folder():
            return folder

        now = time.monotonic()

        if self.folder_failed_at is not None:
            if now - self.folder_failed_at < FOLDER_PAUSE:
                return standard_folder()

            try:
                await in_time(FOLDER_TIMEOUT, try_folder, folder)
            except OSError:
                self.folder_failed_at = time.monotonic()
                return standard_folder()

            logger.info(f"Recordings go to {folder} again")
            self.folder_failed_at = None

        return folder

    def _avoid_folder(self, error: OSError) -> None:
        """Remember that recordings can't go to the chosen folder now."""
        # segments of other cameras may have failed at the same time
        if self.folder_failed_at is None:
            reason = error.strerror or "it doesn't answer"
            logger.error(
                f"Unable to record to {recordings_folder()}: {reason}. "
                f"For now, recordings go to {standard_folder()}"
            )

        self.folder_failed_at = time.monotonic()

    async def _save_segment(
        self, cache_path: str, root: str, file_path: str, start_time: datetime.datetime
    ) -> bool | None:
        """Write a segment from the cache to a folder for recordings.

        Returns:
            Whether it was written. False if there's a file already, None if the
            segment can't be converted

        Raises:
            OSError: There's a problem with the disk
        """
        is_standard = root == standard_folder()
        started = time.monotonic()

        # one that somebody has chosen may be a network drive that never answers
        if is_standard:
            is_new = make_directories(root, file_path)
        else:
            is_new = await in_time(FOLDER_TIMEOUT, make_directories, root, file_path)

        if not is_new:
            return False

        # the index comes first in kept segments, to find it faster
        try:
            if is_standard:
                await asyncio.to_thread(
                    save_with_index_first, cache_path, file_path, start_time
                )
            else:
                await in_time(
                    FOLDER_SAVE_TIMEOUT,
                    save_with_index_first,
                    cache_path,
                    file_path,
                    start_time,
                )
        except Exception as e:
            if isinstance(e, OSError) and not is_standard:
                raise

            # ffmpeg takes longer, but copes with more unusual files too
            logger.debug(f"Leaving {cache_path} to ffmpeg: {e!r}")

            if not await self._remux(cache_path, file_path, start_time):
                return None

        logger.debug(f"Copied {file_path} in {time.monotonic() - started} seconds.")
        chown_to_runtime(file_path)
        return True

    async def _remux(
        self, cache_path: str, file_path: str, start_time: datetime.datetime
    ) -> bool:
        """Let ffmpeg write the recording, and tell whether it has.

        It's the build that probed the cache file, so that the stored audio length
        matches the saved file.
        """
        p = await asyncio.create_subprocess_exec(
            REMUX_FFMPEG_PATH,
            "-hide_banner",
            "-loglevel",
            "warning",
            "-y",
            "-i",
            cache_path,
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            "-metadata",
            f"creation_time={start_time.strftime('%Y-%m-%dT%H:%M:%S.%fZ')}",
            file_path,
            stderr=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
        )

        # its output has to be read while it runs. Otherwise it waits forever once
        # the pipe is full
        try:
            _, output = await asyncio.wait_for(p.communicate(), timeout=REMUX_TIMEOUT)
        except TimeoutError:
            output = f"No result after {REMUX_TIMEOUT} seconds".encode()
            with contextlib.suppress(ProcessLookupError):
                p.kill()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(p.communicate(), timeout=2)

        if p.returncode == 0:
            return True

        stderr = (output or b"").decode("ascii", "replace")
        Path(file_path).unlink(missing_ok=True)

        if not self._give_up_on_unreadable(cache_path, stderr):
            logger.error(f"Unable to convert {cache_path} to {file_path}")

            if stderr:
                logger.error("\n".join(stderr.splitlines()[-MAX_LOGGED_LINES:]))

        return False

    def run(self) -> None:
        # Check for new files every 5 seconds
        wait_time = 0.0
        while not self.stop_event.is_set():
            time.sleep(wait_time)

            if self.stop_event.is_set():
                break

            run_start = datetime.datetime.now().timestamp()

            # check if there is an updated config
            self.config_subscriber.check_for_updates()

            stale_frame_count = 0
            stale_frame_count_threshold = 10
            # empty the object recordings info queue
            while True:
                result = self.detection_subscriber.check_for_update(
                    timeout=FAST_QUEUE_TIMEOUT
                )

                if not result:
                    break

                topic, data = result

                if not topic or not data:
                    break

                if topic == DetectionTypeEnum.video.value:
                    (
                        camera,
                        _,
                        frame_time,
                        current_tracked_objects,
                        motion_boxes,
                        regions,
                    ) = data

                    camera_config = self.config.cameras.get(camera)

                    if camera_config is not None and camera_config.record.enabled:
                        self.object_recordings_info[camera].append(
                            (
                                frame_time,
                                current_tracked_objects,
                                motion_boxes,
                                regions,
                            )
                        )
                elif topic == DetectionTypeEnum.audio.value:
                    (
                        camera,
                        frame_time,
                        dBFS,
                        audio_detections,
                    ) = data

                    camera_config = self.config.cameras.get(camera)

                    if camera_config is not None and camera_config.record.enabled:
                        self.audio_recordings_info[camera].append(
                            (
                                frame_time,
                                dBFS,
                                audio_detections,
                            )
                        )
                elif (
                    topic == DetectionTypeEnum.api.value
                    or topic == DetectionTypeEnum.lpr.value
                    or topic == DetectionTypeEnum.classification_state.value
                ):
                    continue

                if frame_time < run_start - stale_frame_count_threshold:
                    stale_frame_count += 1

            if stale_frame_count > 0:
                logger.debug(f"Found {stale_frame_count} old frames.")

            try:
                asyncio.run(self.move_files())
            except Exception:
                logger.exception(
                    "Error occurred when attempting to maintain recording cache"
                )

            self.listener.let_end()
            duration = datetime.datetime.now().timestamp() - run_start
            wait_time = max(0, 5 - duration)

        self.requestor.stop()
        self.config_subscriber.stop()
        self.detection_subscriber.stop()
        self.recordings_publisher.stop()
        self.listener.stop()
        logger.info("Exiting recording maintenance...")
