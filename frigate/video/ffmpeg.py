"""Manages ffmpeg processes for camera frame capture."""

import logging
import subprocess as sp
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from multiprocessing import Queue, Value
from multiprocessing.synchronize import Event as MpEvent
from typing import Any

from frigate.camera import CameraMetrics
from frigate.camera.handover import Handover
from frigate.camera.resting import (
    MAX_COVERED_AGE,
    RestNotes,
    late_after,
    look_limit,
)
from frigate.comms.inter_process import InterProcessRequestor
from frigate.comms.recordings_updater import (
    RecordingsDataSubscriber,
    RecordingsDataTypeEnum,
)
from frigate.config import CameraConfig, LoggerConfig
from frigate.config.camera.ffmpeg import CameraRoleEnum
from frigate.config.camera.updater import (
    CameraConfigUpdateEnum,
    CameraConfigUpdateSubscriber,
)
from frigate.const import (
    PROCESS_PRIORITY_HIGH,
    RECORD_STREAM_TYPES,
    ROLE_TO_STREAM_TYPE,
    STREAM_TYPE_MAIN,
    STREAM_TYPE_SUB,
    STREAM_TYPE_TO_ROLE,
)
from frigate.ffmpeg_presets import CLOCK_JUMP_LOG
from frigate.log import LogPipe
from frigate.util.builtin import EventsPerSecond, get_record_segment_time
from frigate.util.ffmpeg import start_or_restart_ffmpeg, stop_ffmpeg
from frigate.util.image import (
    FrameManager,
    SharedMemoryFrameManager,
)
from frigate.util.process import FrigateProcess
from frigate.video.stream import StreamCapture, can_decode

logger = logging.getLogger(__name__)

RECORD_GRACE_SECONDS = 90
MAX_INVALID_SEGMENTS = 3
# that many in a row with less than half of the usual length are no coincidence
MAX_SHORT_SEGMENTS = 5

# how many times in a row there may be no picture at all until ffmpeg gets a try at
# decoding the stream, how many seconds it has to do well for that to count, and how
# many times it takes until ffmpeg keeps doing it
MAX_EMPTY_RUNS = 3
TRY_TIME = 60
MAX_TRIES = 2
# how many times in a row the graphics chip may take over without any picture
MAX_CHIP_FAILURES = 2


def capture_frames(
    ffmpeg_process: sp.Popen[Any],
    config: CameraConfig,
    shm_frame_count: int,
    frame_index: int,
    frame_shape: tuple[int, int],
    frame_manager: FrameManager,
    frame_queue,
    fps: Value,
    skipped_fps: Value,
    current_frame: Value,
    stop_event: MpEvent,
    notes: RestNotes | None = None,
) -> None:
    frame_size = frame_shape[0] * frame_shape[1]
    handover = Handover(
        config.name, frame_queue, config.detect.fps, shm_frame_count, frame_index, notes
    )
    frame_rate = EventsPerSecond()
    frame_rate.start()
    skipped_eps = EventsPerSecond()
    skipped_eps.start()
    frame_times = frame_manager.frame_times(config.name)

    while not stop_event.is_set():
        # CameraWatchdog applies enabled updates onto this same CameraConfig
        # before it stops ffmpeg. Do not subscribe here: it would be rebuilt per
        # ffmpeg restart and strand a pipe in the idle main process config PUB.
        if not config.enabled:
            logger.debug(f"Stopping capture thread for disabled {config.name}")
            break

        fps.value = frame_rate.eps()
        skipped_fps.value = skipped_eps.eps()
        current_frame.value = datetime.now().timestamp()
        frame_index = handover.index
        frame_name = handover.name
        frame_buffer = frame_manager.write(frame_name)

        # readinto fills the slot for the whole pipe wait, so readers must not
        # match it until the frame is complete
        frame_times[frame_index] = 0

        try:
            if ffmpeg_process.stdout.readinto(frame_buffer) != frame_size:
                raise EOFError("incomplete frame")
        except Exception:
            # shutdown has been initiated
            if stop_event.is_set():
                break

            logger.error(f"{config.name}: Unable to read frames from ffmpeg process.")

            if ffmpeg_process.poll() is not None:
                logger.error(
                    f"{config.name}: ffmpeg process is not running. exiting capture thread..."
                )
                break

            continue

        frame_times[frame_index] = current_frame.value
        frame_rate.update()

        for _ in range(handover.put(current_frame.value)):
            skipped_eps.update()


@dataclass
class RoleStatus:
    """Publishes a role's status when it changes or the resend interval elapses."""

    requestor: InterProcessRequestor
    topic: str
    resend_interval: float
    last_status: str | None = None
    last_update_time: float = 0.0

    def send(self, status: str, now: float) -> None:
        """Publish a changed status or resend it after the configured interval."""
        if (
            status != self.last_status
            or (now - self.last_update_time) >= self.resend_interval
        ):
            self.requestor.send_data(self.topic, status)
            self.last_status = status
            self.last_update_time = now


class DetectLogPipe(LogPipe):
    """Collects the logs of the detect process and notices jumps of the clock."""

    def __init__(self, log_name: str) -> None:
        self.clock_jumped = False
        super().__init__(log_name)

    def handle_line(self, line: str) -> None:
        jump = CLOCK_JUMP_LOG.fullmatch(line)

        if jump:
            self.handle_clock_jump(float(jump[1]))
        else:
            super().handle_line(line)

    def handle_clock_jump(self, seconds: float) -> None:
        self.clock_jumped = True
        super().handle_line(f"The clock of the stream jumped by {seconds:.0f} seconds")


class CameraWatchdog(threading.Thread):
    def __init__(
        self,
        config: CameraConfig,
        shm_frame_count: int,
        frame_queue: Queue,
        camera_fps,
        skipped_fps,
        ffmpeg_pid,
        stalls,
        reconnects,
        detection_frame,
        stop_event,
        notes: RestNotes | None = None,
    ):
        threading.Thread.__init__(self)
        self.logger = logging.getLogger(f"watchdog.{config.name}")
        self.config = config
        self.notes = notes
        self.shm_frame_count = shm_frame_count
        self.capture_thread = None
        self.ffmpeg_detect_process = None
        self.logpipe = DetectLogPipe(f"ffmpeg.{self.config.name}.detect")
        self.ffmpeg_other_processes: list[dict[str, Any]] = []
        self.camera_fps = camera_fps
        self.skipped_fps = skipped_fps
        self.ffmpeg_pid = ffmpeg_pid
        self.frame_queue = frame_queue
        self.frame_shape = self.config.frame_shape_yuv
        self.frame_size = self.frame_shape[0] * self.frame_shape[1]
        self.fps_overflow_count = 0
        self.frame_index = 0
        self.stop_event = stop_event
        self.sleeptime = self.config.ffmpeg.retry_interval
        self.reconnect_timestamps = deque()
        # current_frame is wall clock because it doubles as the frame time, so
        # track the monotonic time it last changed for the no frames check
        self.last_frame_value = 0.0
        self.last_frame_change = 0.0
        self.stalls = stalls
        self.reconnects = reconnects
        self.detection_frame = detection_frame

        self.config_subscriber = CameraConfigUpdateSubscriber(
            None,
            {config.name: config},
            [
                CameraConfigUpdateEnum.enabled,
                CameraConfigUpdateEnum.ffmpeg,
                CameraConfigUpdateEnum.record,
            ],
        )
        # the size and rate of the detect stream stay the same until a restart, so
        # changes to the detect config go into a copy, to only take over the rest
        self.new_config = config.model_copy()
        self.detect_config_subscriber = CameraConfigUpdateSubscriber(
            None, {config.name: self.new_config}, [CameraConfigUpdateEnum.detect]
        )
        # whether the capture thread decodes the stream rather than ffmpeg, whether it
        # turned out that it can't, and whether it's better left to the graphics chip
        self.decodes_stream = False
        self.decoding_failed = False
        self.needs_chip = False
        # how many times in a row the chip had no picture at all after it took over
        self.chip_failures = 0
        # how many times in a row it had no picture at all, and how many times
        # ffmpeg did well after that
        self.empty_runs = 0
        self.good_tries = 0
        self.requestor = InterProcessRequestor()
        self.was_enabled = self.config.enabled
        self.was_record_enabled_in_config = self.config.record.enabled_in_config
        self.was_record_sub_enabled = self.config.record.sub.enabled
        self.was_record_enabled = self.config.record.enabled

        self.segment_subscriber = RecordingsDataSubscriber(RecordingsDataTypeEnum.all)
        self.latest_valid_segment_time: dict[str, float] = defaultdict(float)
        self.latest_invalid_segment_time: dict[str, float] = defaultdict(float)
        self.invalid_segments_in_a_row: dict[str, int] = defaultdict(int)
        self.short_segments_in_a_row: dict[str, int] = defaultdict(int)
        # streams that had segments of the usual length since ffmpeg was started
        self.usual_segments_seen: set[str] = set()
        self.latest_cache_segment_time: dict[str, float] = defaultdict(float)
        self.record_enable_time: datetime | None = None
        self.stream_grace_until: dict[str, datetime] = {}
        # when each stream's staleness checks began, the baseline for a stream
        # that hasn't produced any segments yet
        self.stream_watch_start: dict[str, datetime] = {}

        # `valid` segments are published with the segment's start time, so the
        # gap between consecutive publishes can reach 2 * segment_time. Pad the
        # staleness threshold so it's never tighter than that worst case.
        self.record_segment_time: dict[str, int] = {
            stream_type: get_record_segment_time(self.config, stream_type)
            for stream_type in RECORD_STREAM_TYPES
        }
        self.record_stale_threshold: dict[str, int] = {
            stream_type: max(120, 2 * segment_time + 30)
            for stream_type, segment_time in self.record_segment_time.items()
        }

        # record streams that share their input, and therefore their ffmpeg
        # process, with detect (commonly the sub stream, or main on a single
        # input camera). they aren't in ffmpeg_other_processes and need their
        # own staleness check
        self.detect_process_record_streams: list[str] = []

        # Stall tracking (based on last processed frame)
        self._stall_timestamps: deque[float] = deque()
        self._stall_active: bool = False

        # Status caching to reduce message volume
        self.detect_status = self._role_status("detect")
        self.record_status = {
            stream_type: self._role_status(role)
            for stream_type, role in STREAM_TYPE_TO_ROLE.items()
        }

    def _role_status(self, role: str) -> RoleStatus:
        return RoleStatus(
            self.requestor, f"{self.config.name}/status/{role}", self.sleeptime
        )

    def _send_roles_offline(self, roles: list[CameraRoleEnum], now: float) -> None:
        """Send offline status for each role of a restarted ffmpeg process."""
        for role in roles:
            # record roles go through the status cache so the recovery to
            # online is published once the stream is healthy again
            stream_type = ROLE_TO_STREAM_TYPE.get(role.value)

            if stream_type is not None:
                self.record_status[stream_type].send("offline", now)
            else:
                self.requestor.send_data(
                    f"{self.config.name}/status/{role.value}", "offline"
                )

    def _reset_segment_times(self) -> None:
        self.latest_valid_segment_time.clear()
        self.latest_invalid_segment_time.clear()
        self.invalid_segments_in_a_row.clear()
        self.short_segments_in_a_row.clear()
        self.usual_segments_seen.clear()
        self.latest_cache_segment_time.clear()
        self.stream_grace_until.clear()
        self.stream_watch_start.clear()

    def _grant_restart_grace(self, stream_types: list[str], now_utc: datetime) -> None:
        for stream_type in stream_types:
            self.stream_grace_until[stream_type] = now_utc + timedelta(
                seconds=RECORD_GRACE_SECONDS
            )
            self.stream_watch_start.pop(stream_type, None)
            self.short_segments_in_a_row.pop(stream_type, None)
            self.usual_segments_seen.discard(stream_type)

    def _note_valid_segment(self, stream_type: str, segment_time: float) -> None:
        previous_time = self.latest_valid_segment_time[stream_type]
        self.latest_valid_segment_time[stream_type] = segment_time
        self.invalid_segments_in_a_row[stream_type] = 0

        if not previous_time:
            return

        if segment_time - previous_time >= self.record_segment_time[stream_type] / 2:
            self.usual_segments_seen.add(stream_type)
            self.short_segments_in_a_row[stream_type] = 0
        elif stream_type in self.usual_segments_seen:
            # a restart doesn't help if they have always been that short
            self.short_segments_in_a_row[stream_type] += 1

    def _stream_staleness(self, stream_type: str, now_utc: datetime) -> str | None:
        """Return why the stream's segments are stale, or None if they're healthy."""
        # ffmpeg needs time to create a first segment after recording is
        # enabled and after a restart, per stream
        in_grace_period = (
            self.record_enable_time is not None
            and (now_utc - self.record_enable_time)
            < timedelta(seconds=RECORD_GRACE_SECONDS)
        ) or now_utc < self.stream_grace_until.get(stream_type, now_utc)

        if in_grace_period:
            return None

        # after a jump of the camera's clock every segment has an impossible
        # length until ffmpeg starts over, so don't lose two minutes first
        if self.invalid_segments_in_a_row[stream_type] >= MAX_INVALID_SEGMENTS:
            return f"{MAX_INVALID_SEGMENTS} invalid recording segments in a row were created"

        # after a jump ahead, ffmpeg starts a segment with every keyframe until it has
        # as many as if the time had passed, which can take most of an hour
        if self.short_segments_in_a_row[stream_type] >= MAX_SHORT_SEGMENTS:
            return f"{MAX_SHORT_SEGMENTS} much too short recording segments in a row were created"

        latest_cache = self.latest_cache_segment_time[stream_type]
        latest_valid = self.latest_valid_segment_time[stream_type]
        latest_invalid = self.latest_invalid_segment_time[stream_type]

        watch_start = self.stream_watch_start.setdefault(stream_type, now_utc)

        def as_dt(timestamp: float) -> datetime:
            if timestamp > 0:
                return datetime.fromtimestamp(timestamp, tz=UTC)

            # no segment yet, so measure from when the checks began
            return watch_start

        stale_window = timedelta(seconds=self.record_stale_threshold[stream_type])

        if now_utc > (as_dt(latest_cache) + stale_window):
            return "No new recording segments were created"

        if now_utc > (as_dt(latest_valid) + stale_window):
            return "No new valid recording segments were created"

        if (
            latest_invalid > 0
            and now_utc > (as_dt(latest_invalid) + stale_window)
            and latest_valid <= latest_invalid
        ):
            return "No valid segments created since last invalid segment"

        return None

    def _no_frames_received(self, now: float, timeout: float = 20) -> bool:
        """Return True if the capture thread hasn't started a new frame read in timeout seconds."""
        frame_value = self.capture_thread.current_frame.value

        if frame_value != self.last_frame_value:
            self.last_frame_value = frame_value
            self.last_frame_change = now
            return False

        return now - self.last_frame_change > timeout

    def _recorded_streams(self, roles: list[Any]) -> list[str]:
        """Record stream types the given roles cover that are currently recording."""
        return [
            stream_type
            for role, stream_type in ROLE_TO_STREAM_TYPE.items()
            if role in roles and self.config.record.stream_enabled(stream_type)
        ]

    def _check_config_updates(self) -> dict[str, list[str]]:
        """Check for config updates and return the update dict."""
        return self.config_subscriber.check_for_updates()

    def _update_enabled_state(self) -> bool:
        """Fetch the latest config and update enabled state."""
        self._check_config_updates()
        return self.config.enabled

    def reset_capture_thread(
        self, terminate: bool = True, is_planned: bool = False
    ) -> None:
        """Start ffmpeg and the capture thread anew.

        Args:
            terminate: Whether ffmpeg is still running
            is_planned: Whether nothing is wrong with the camera's connection
        """
        if terminate:
            # The capture thread keeps draining stdout, so wait() is enough here.
            # communicate() would also buffer every frame ffmpeg writes before it
            # exits, which can be many duplicates after a stall.
            self.ffmpeg_detect_process.terminate()
            try:
                self.logger.info("Waiting for ffmpeg to exit gracefully...")
                self.ffmpeg_detect_process.wait(timeout=30)
            except sp.TimeoutExpired:
                self.logger.info("FFmpeg did not exit. Force killing...")
                self.ffmpeg_detect_process.kill()

                self.ffmpeg_detect_process.wait()

        # Update reconnects
        now = datetime.now().timestamp()

        if not is_planned:
            self.reconnect_timestamps.append(now)

        while self.reconnect_timestamps and self.reconnect_timestamps[0] < now - 3600:
            self.reconnect_timestamps.popleft()
        self.reconnects.value = len(self.reconnect_timestamps)

        # Wait for old capture thread to fully exit before starting a new one
        if self.capture_thread is not None and self.capture_thread.is_alive():
            self.logger.info("Waiting for capture thread to exit...")
            self.capture_thread.join(timeout=5)

            if self.capture_thread.is_alive():
                self.logger.warning(
                    f"Capture thread for {self.config.name} did not exit in time"
                )

        self.logpipe.dump()
        self.logger.info("Restarting ffmpeg...")
        self.start_ffmpeg_detect()

        # this process produces these streams' segments too, so they get the
        # same startup grace however the reset was triggered
        if self.detect_process_record_streams:
            self._grant_restart_grace(
                self.detect_process_record_streams, datetime.now().astimezone(UTC)
            )

    def _wait_for_start(self) -> None:
        """Give ffmpeg time to connect, unless it's known before that it has to change."""
        until = time.monotonic() + self.sleeptime

        while time.monotonic() < until and not self.stop_event.wait(1):
            if self.capture_thread is not None and self.capture_thread.gave_up:
                return

    def run(self) -> None:
        if self._update_enabled_state():
            self.start_all_ffmpeg()

            if self.decodes_stream and self.config.has_video_chip:
                self.logger.info(
                    f"{self.config.name}: The CPU decodes the stream for detection, so that the camera can rest while nothing moves. If that takes too much, the GPU does it"
                )

            # If recording is enabled at startup, set the grace period timer
            if self.config.record.enabled:
                self.record_enable_time = datetime.now().astimezone(UTC)

        self._wait_for_start()
        last_restart_time = time.monotonic()

        # 1 second watchdog loop
        while not self.stop_event.wait(1):
            updates = self._check_config_updates()

            if self.detect_config_subscriber.check_for_updates():
                self.config.detect.cpu_saver = self.new_config.detect.cpu_saver

            if "ffmpeg" in updates:
                self.decoding_failed = self.needs_chip = False
                self.empty_runs = self.good_tries = self.chip_failures = 0

            # Handle ffmpeg config changes by restarting all ffmpeg processes
            if "ffmpeg" in updates and self.config.enabled:
                self.logger.debug(
                    "FFmpeg config updated for %s, restarting ffmpeg processes",
                    self.config.name,
                )
                self.stop_all_ffmpeg()
                self.start_all_ffmpeg()
                self._reset_segment_times()
                self.record_enable_time = datetime.now().astimezone(UTC)
                last_restart_time = time.monotonic()
                continue

            if self.config.enabled and self._is_decoder_outdated():
                self.reset_capture_thread(is_planned=True)
                last_restart_time = time.monotonic()
                continue

            enabled = self.config.enabled
            if enabled != self.was_enabled:
                if enabled:
                    self.logger.debug(f"Enabling camera {self.config.name}")
                    self.start_all_ffmpeg()

                    # reset all timestamps and record the enable time for grace period
                    self._reset_segment_times()
                    self.record_enable_time = datetime.now().astimezone(UTC)
                else:
                    self.logger.debug(f"Disabling camera {self.config.name}")
                    self.stop_all_ffmpeg()
                    self.record_enable_time = None

                    # update camera status
                    now = time.monotonic()
                    self.detect_status.send("disabled", now)
                    self.record_status[STREAM_TYPE_MAIN].send("disabled", now)
                    # cameras without a sub stream never get a record_sub topic
                    if self.config.record.sub.enabled:
                        self.record_status[STREAM_TYPE_SUB].send("disabled", now)
                self.was_enabled = enabled
                continue

            record_enabled_in_config = self.config.record.enabled_in_config
            if record_enabled_in_config != self.was_record_enabled_in_config:
                if record_enabled_in_config and enabled:
                    self.logger.debug(
                        f"Record enabled in config for {self.config.name}, restarting ffmpeg"
                    )
                    self.stop_all_ffmpeg()
                    self.start_all_ffmpeg()
                    self._reset_segment_times()
                    self.record_enable_time = datetime.now().astimezone(UTC)
                    last_restart_time = time.monotonic()
                self.was_record_enabled_in_config = record_enabled_in_config
                continue

            record_sub_enabled = self.config.record.sub.enabled
            if record_sub_enabled != self.was_record_sub_enabled:
                # adding and removing the record_sub output both require a
                # restart, unlike the main record toggle
                if record_enabled_in_config and enabled:
                    self.logger.debug(
                        f"Sub stream recording toggled in config for {self.config.name}, restarting ffmpeg"
                    )
                    self.stop_all_ffmpeg()
                    self.start_all_ffmpeg()
                    self._reset_segment_times()
                    self.record_enable_time = datetime.now().astimezone(UTC)
                    last_restart_time = time.monotonic()
                self.was_record_sub_enabled = record_sub_enabled
                continue

            if not enabled:
                continue

            # recording turned on at runtime: ffmpeg kept writing segments while
            # it was off, but none were validated, so give it time to produce one
            record_enabled = self.config.record.enabled
            if record_enabled != self.was_record_enabled:
                if record_enabled:
                    self.record_enable_time = datetime.now().astimezone(UTC)
                self.was_record_enabled = record_enabled

            while True:
                update = self.segment_subscriber.check_for_update(timeout=0)

                if update == (None, None):
                    break

                raw_topic, payload = update
                if raw_topic and payload:
                    topic = str(raw_topic)
                    camera, stream_type, segment_time, _ = payload

                    if camera != self.config.name:
                        continue

                    if topic.endswith(RecordingsDataTypeEnum.invalid.value):
                        self.logger.warning(
                            f"Invalid recording segment detected for {camera} ({stream_type}) at {segment_time}"
                        )
                        self.latest_invalid_segment_time[stream_type] = segment_time
                        self.invalid_segments_in_a_row[stream_type] += 1
                    elif topic.endswith(RecordingsDataTypeEnum.valid.value):
                        self.logger.debug(
                            f"Latest valid recording segment time on {camera} ({stream_type}): {segment_time}"
                        )
                        self._note_valid_segment(stream_type, segment_time)
                    elif topic.endswith(RecordingsDataTypeEnum.latest.value):
                        # an empty cache keeps the last known segment time so
                        # the stream still ages toward stale
                        if segment_time is not None:
                            self.latest_cache_segment_time[stream_type] = segment_time

            # monotonic so a wall clock step can't trigger or block restarts
            now = time.monotonic()

            # Check if enough time has passed to allow ffmpeg restart (backoff pacing)
            time_since_last_restart = now - last_restart_time
            can_restart = time_since_last_restart >= self.sleeptime

            if not self.capture_thread.is_alive():
                self.detect_status.send("offline", now)
                self.camera_fps.value = 0
                if can_restart:
                    self.logger.error(
                        f"Ffmpeg process crashed unexpectedly for {self.config.name}."
                    )
                    self.reset_capture_thread(
                        terminate=self.ffmpeg_detect_process.poll() is None
                    )
                    last_restart_time = now
            elif (
                self.logpipe.clock_jumped
                and self.detect_process_record_streams
                and can_restart
            ):
                # detection could carry on, but the recordings that the same
                # process makes have unusable lengths until it starts over
                self.detect_status.send("offline", now)
                self.logger.info(
                    f"The clock of the stream from {self.config.name} jumped. Exiting ffmpeg..."
                )
                self.reset_capture_thread()
                last_restart_time = now
            elif self.camera_fps.value >= (self.config.detect.fps + 10):
                self.fps_overflow_count += 1

                # Require 3 retry intervals of sustained overflow. camera_fps
                # averages the last 10s, so one burst of buffered frames stays
                # over the limit for several 1s ticks.
                if self.fps_overflow_count >= 3 * self.sleeptime and can_restart:
                    self.detect_status.send("offline", now)
                    self.fps_overflow_count = 0
                    self.camera_fps.value = 0
                    self.logger.info(
                        f"{self.config.name} exceeded fps limit. Exiting ffmpeg..."
                    )
                    self.reset_capture_thread()
                    last_restart_time = now
            elif self._no_frames_received(now):
                self.detect_status.send("offline", now)
                self.camera_fps.value = 0
                if can_restart:
                    self.logger.info(
                        f"No frames received from {self.config.name} in 20 seconds. Exiting ffmpeg..."
                    )
                    self.reset_capture_thread()
                    last_restart_time = now
            else:
                # process is running normally
                self.detect_status.send("online", now)
                self.fps_overflow_count = 0

            for p in self.ffmpeg_other_processes:
                poll = p["process"].poll()

                recorded_streams = self._recorded_streams(p["roles"])

                if recorded_streams:
                    now_utc = datetime.now().astimezone(UTC)

                    # ensure segments are still being created and that they have
                    # valid video data. each stream is tracked separately so a
                    # healthy one can't mask a stalled one.
                    stale_stream = None
                    stale_reason = None
                    for stream_type in recorded_streams:
                        stale_reason = self._stream_staleness(stream_type, now_utc)

                        if stale_reason is not None:
                            stale_stream = stream_type
                            break

                    if stale_stream is not None and can_restart:
                        self.logger.error(
                            f"{stale_reason} for {self.config.name} ({stale_stream}) in the last {self.record_stale_threshold[stale_stream]}s. Restarting the ffmpeg record process..."
                        )
                        p["process"] = start_or_restart_ffmpeg(
                            p["cmd"],
                            self.logger,
                            p["logpipe"],
                            ffmpeg_process=p["process"],
                        )

                        self._send_roles_offline(p["roles"], now)

                        self._grant_restart_grace(recorded_streams, now_utc)
                        last_restart_time = now

                        continue
                    elif stale_stream is None:
                        if poll is None:
                            for stream_type in recorded_streams:
                                self.record_status[stream_type].send("online", now)

                        p["latest_segment_time"] = max(
                            self.latest_cache_segment_time[stream_type]
                            for stream_type in recorded_streams
                        )

                if poll is None:
                    continue

                self._send_roles_offline(p["roles"], now)

                if can_restart:
                    p["process"] = start_or_restart_ffmpeg(
                        p["cmd"],
                        self.logger,
                        p["logpipe"],
                        ffmpeg_process=p["process"],
                    )
                    last_restart_time = now

            for stream_type in self.detect_process_record_streams:
                if not self.config.record.stream_enabled(stream_type):
                    continue

                now_utc = datetime.now().astimezone(UTC)
                stale_reason = self._stream_staleness(stream_type, now_utc)

                if self.detect_status.last_status == "offline":
                    # the stream is down whenever the detect process is
                    self.record_status[stream_type].send("offline", now)
                elif stale_reason is None:
                    self.record_status[stream_type].send("online", now)
                elif can_restart:
                    self.logger.error(
                        f"{stale_reason} for {self.config.name} ({stream_type}, shared with detect) in the last {self.record_stale_threshold[stream_type]}s. Restarting ffmpeg..."
                    )
                    self.record_status[stream_type].send("offline", now)
                    self.reset_capture_thread()
                    last_restart_time = now
                    # the restart covers every stream this process records
                    break

            # Prune expired reconnect timestamps. wall clock from here on,
            # since processed_ts below is a frame time
            now = datetime.now().timestamp()
            while (
                self.reconnect_timestamps and self.reconnect_timestamps[0] < now - 3600
            ):
                self.reconnect_timestamps.popleft()
            self.reconnects.value = len(self.reconnect_timestamps)

            # Update stall metrics based on last processed frame timestamp
            processed_ts = float(self.detection_frame.value)
            if processed_ts > 0:
                delta = now - processed_ts
                observed_fps = (
                    self.camera_fps.value
                    if self.camera_fps.value > 0
                    else self.config.detect.fps
                )
                interval = 1.0 / max(observed_fps, 0.1)
                stall_threshold = max(2.0 * interval, 2.0)

                if self.notes is not None and self.notes.resting:
                    stall_threshold += late_after(
                        look_limit(self.config, self.notes, self.notes.interval)
                    )

                    if self.notes.is_covered:
                        stall_threshold += MAX_COVERED_AGE

                if delta > stall_threshold:
                    if not self._stall_active:
                        self._stall_timestamps.append(now)
                        self._stall_active = True
                else:
                    self._stall_active = False

                while self._stall_timestamps and self._stall_timestamps[0] < now - 3600:
                    self._stall_timestamps.popleft()

                self.stalls.value = len(self._stall_timestamps)

        self.stop_all_ffmpeg()
        self.logpipe.close()
        self.config_subscriber.stop()
        self.detect_config_subscriber.stop()
        self.segment_subscriber.stop()

    def _can_decode_stream(self) -> bool:
        """Whether the capture thread can decode the detect stream by itself."""
        return (
            self.notes is not None
            and self.config.can_rest
            and not self.decoding_failed
            and not self.needs_chip
            and self.empty_runs < MAX_EMPTY_RUNS
            and can_decode()
        )

    def _is_decoder_outdated(self) -> bool:
        """Whether it takes a restart to change who decodes the detect stream."""
        if self.ffmpeg_detect_process is None:
            return False

        if not self.capture_thread.is_alive():
            # if it's the chip that doesn't work, there's nothing to wait for
            self._check_chip()

        if self.capture_thread.is_too_much:
            self.needs_chip = True
        elif self.capture_thread.gave_up:
            self.decoding_failed = True
        elif (
            self.empty_runs >= MAX_EMPTY_RUNS
            and time.time() - self.capture_thread.started_at >= TRY_TIME
            and self.capture_thread.had_pictures
        ):
            # the camera may have come back just then, so once isn't enough
            self.empty_runs = 0
            self.good_tries += 1

            if self.good_tries >= MAX_TRIES:
                self.logger.warning(
                    f"{self.config.name}: Leaving it to ffmpeg to decode the stream, because there are no pictures otherwise"
                )
                self.decoding_failed = True

        return self._can_decode_stream() != self.decodes_stream

    def _check_chip(self) -> None:
        """Take the stream back if it was left to the graphics chip without success."""
        if self.decodes_stream or not self.needs_chip:
            return

        if self.capture_thread.had_pictures:
            self.chip_failures = 0
            return

        # the chip may be set up wrong, but the camera may as well be off
        self.needs_chip = False
        self.chip_failures += 1

        if self.chip_failures == MAX_CHIP_FAILURES:
            self.logger.warning(
                f"{self.config.name}: The GPU gives no pictures, so the CPU goes on decoding the stream. Please check the camera's hardware acceleration"
            )

    def _count_empty_runs(self) -> None:
        """Keep track of whether there are any pictures without ffmpeg decoding them.

        If there are none, the camera is probably off. But it mustn't be lost if it's
        something else, so ffmpeg gets a try every now and then.
        """
        if not self.decodes_stream:
            self.empty_runs = 0
        elif self.capture_thread.had_pictures:
            self.empty_runs = self.good_tries = 0
        else:
            self.empty_runs += 1

    def start_ffmpeg_detect(self):
        self._check_chip()
        self._count_empty_runs()
        detect_cmd = [c for c in self.config.ffmpeg_cmds if "detect" in c["roles"]][0]
        self.decodes_stream = self._can_decode_stream()

        if self.notes is not None:
            self.notes.unfit = self.decoding_failed or not can_decode()
            self.notes.on_chip = self.needs_chip

        if self.decodes_stream:
            ffmpeg_cmd = self.config.compressed_detect_cmd
            # what the reader gets mustn't be held back until there's more of it
            chunk_size = 0
        else:
            ffmpeg_cmd = detect_cmd["cmd"]
            chunk_size = self.frame_size

        self.detect_process_record_streams = [
            stream_type
            for role, stream_type in ROLE_TO_STREAM_TYPE.items()
            if role in detect_cmd["roles"]
        ]
        self.logpipe.clock_jumped = False
        self.ffmpeg_detect_process = start_or_restart_ffmpeg(
            ffmpeg_cmd, self.logger, self.logpipe, chunk_size
        )
        self.ffmpeg_pid.value = self.ffmpeg_detect_process.pid
        self.capture_thread = CameraCaptureRunner(
            self.config,
            self.shm_frame_count,
            self.frame_index,
            self.ffmpeg_detect_process,
            self.frame_shape,
            self.frame_queue,
            self.camera_fps,
            self.skipped_fps,
            self.stop_event,
            self.notes,
            self.logpipe.handle_clock_jump,
            self.decodes_stream,
            self.config.has_video_chip and self.chip_failures < MAX_CHIP_FAILURES,
        )
        self.capture_thread.start()

    def start_all_ffmpeg(self):
        """Start all ffmpeg processes (detection and others)."""
        logger.debug(f"Starting all ffmpeg processes for {self.config.name}")
        self.start_ffmpeg_detect()
        for c in self.config.ffmpeg_cmds:
            if "detect" in c["roles"]:
                continue
            logpipe = LogPipe(
                f"ffmpeg.{self.config.name}.{'_'.join(sorted(c['roles']))}"
            )
            self.ffmpeg_other_processes.append(
                {
                    "cmd": c["cmd"],
                    "roles": c["roles"],
                    "logpipe": logpipe,
                    "process": start_or_restart_ffmpeg(c["cmd"], self.logger, logpipe),
                }
            )

    def _wait_for_capture_thread(self) -> None:
        if self.capture_thread.is_alive():
            self.capture_thread.join(timeout=5)

            if self.capture_thread.is_alive():
                self.logger.warning(
                    f"Capture thread for {self.config.name} did not stop gracefully."
                )

    def stop_all_ffmpeg(self):
        """Stop all ffmpeg processes (detection and others)."""
        logger.debug(f"Stopping all ffmpeg processes for {self.config.name}")
        capture_reading = False
        if self.capture_thread is not None:
            # in any other case it goes on until ffmpeg stops
            if self.stop_event.is_set() or not self.config.enabled:
                self._wait_for_capture_thread()

            capture_reading = self.capture_thread.is_reading
        if self.ffmpeg_detect_process is not None:
            # A live capture thread drains stdout, so communicate() would race it
            # for the pipe. Without a reader, ffmpeg needs communicate() to exit.
            if capture_reading:
                self.ffmpeg_detect_process.terminate()
                try:
                    self.ffmpeg_detect_process.wait(timeout=30)
                except sp.TimeoutExpired:
                    self.ffmpeg_detect_process.kill()
                    self.ffmpeg_detect_process.wait()

                self._wait_for_capture_thread()
            else:
                stop_ffmpeg(self.ffmpeg_detect_process, self.logger)
            self.ffmpeg_detect_process = None
        for p in self.ffmpeg_other_processes[:]:
            if p["process"] is not None:
                stop_ffmpeg(p["process"], self.logger)
            p["logpipe"].close()
        self.ffmpeg_other_processes.clear()


class CameraCaptureRunner(threading.Thread):
    def __init__(
        self,
        config: CameraConfig,
        shm_frame_count: int,
        frame_index: int,
        ffmpeg_process,
        frame_shape: tuple[int, int],
        frame_queue: Queue,
        fps: Value,
        skipped_fps: Value,
        stop_event: MpEvent,
        notes: RestNotes | None = None,
        on_clock_jump: Callable[[float], None] = lambda seconds: None,
        decodes_stream: bool = False,
        has_chip: bool = False,
    ):
        """Set up the thread, which may decode the stream itself."""
        threading.Thread.__init__(self)
        self.name = f"capture:{config.name}"
        self.config = config
        self.shm_frame_count = shm_frame_count
        self.frame_index = frame_index
        self.frame_shape = frame_shape
        self.frame_queue = frame_queue
        self.fps = fps
        self.stop_event = stop_event
        self.skipped_fps = skipped_fps
        self.frame_manager = SharedMemoryFrameManager()
        self.ffmpeg_process = ffmpeg_process
        self.current_frame = Value("d", 0.0)
        self.last_frame = 0
        self.started_at = time.time()
        self.notes = notes
        self.stream: StreamCapture | None = None

        if notes is not None and decodes_stream:
            self.stream = StreamCapture(
                self.ffmpeg_process,
                self.config,
                self.shm_frame_count,
                self.frame_index,
                self.frame_manager,
                self.frame_queue,
                self.fps,
                self.skipped_fps,
                self.current_frame,
                self.stop_event,
                notes,
                on_clock_jump,
                has_chip,
            )

    @property
    def gave_up(self) -> bool:
        """Whether the stream is left to ffmpeg."""
        return self.stream is not None and self.stream.gave_up

    @property
    def is_too_much(self) -> bool:
        """Whether that's because a graphics chip decodes it for less."""
        return self.stream is not None and self.stream.is_too_much

    @property
    def had_pictures(self) -> bool:
        """Whether there has been a picture since the thread started."""
        frame_times = self.frame_manager.frame_times(self.config.name)
        return frame_times is not None and bool(max(frame_times) >= self.started_at)

    @property
    def is_reading(self) -> bool:
        """Whether something takes what ffmpeg sends."""
        return self.is_alive() or (
            self.stream is not None and self.stream.reader.is_alive()
        )

    def run(self):
        if self.stream is not None:
            self.stream.run()
            return

        capture_frames(
            self.ffmpeg_process,
            self.config,
            self.shm_frame_count,
            self.frame_index,
            self.frame_shape,
            self.frame_manager,
            self.frame_queue,
            self.fps,
            self.skipped_fps,
            self.current_frame,
            self.stop_event,
            self.notes,
        )


class CameraCapture(FrigateProcess):
    def __init__(
        self,
        config: CameraConfig,
        shm_frame_count: int,
        camera_metrics: CameraMetrics,
        stop_event: MpEvent,
        log_config: LoggerConfig | None = None,
    ) -> None:
        super().__init__(
            stop_event,
            PROCESS_PRIORITY_HIGH,
            name=f"frigate.capture:{config.name}",
            daemon=True,
        )
        self.config = config
        self.shm_frame_count = shm_frame_count
        self.camera_metrics = camera_metrics
        self.log_config = log_config

    def run(self) -> None:
        self.pre_run_setup(self.log_config)
        camera_watchdog = CameraWatchdog(
            self.config,
            self.shm_frame_count,
            self.camera_metrics.frame_queue,
            self.camera_metrics.camera_fps,
            self.camera_metrics.skipped_fps,
            self.camera_metrics.ffmpeg_pid,
            self.camera_metrics.stalls_last_hour,
            self.camera_metrics.reconnects_last_hour,
            self.camera_metrics.detection_frame,
            self.stop_event,
            RestNotes.open(SharedMemoryFrameManager(), self.config.name),
        )
        camera_watchdog.start()
        camera_watchdog.join()
