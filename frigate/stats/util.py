"""Utilities for stats."""

import logging
import re
import shutil
import time
from collections.abc import Callable, Mapping
from json import JSONDecodeError
from typing import TYPE_CHECKING, Any

import requests
from requests.exceptions import RequestException

from frigate.camera import CameraMetrics
from frigate.camera.resting import (
    RestNotes,
    can_be_covered,
    covered_limit,
    late_after,
    rest_limit,
)
from frigate.config import CameraConfig, FrigateConfig
from frigate.const import CACHE_DIR, CLIPS_DIR, RECORD_DIR
from frigate.data_processing.types import DataProcessorMetrics
from frigate.object_detection.base import ObjectDetectProcess
from frigate.recording_place import recordings_folder
from frigate.second_disk import get_second_disk
from frigate.stats.hardware import HardwareStats, get_hardware_temperatures
from frigate.stats.load import LoadStats
from frigate.types import StatsTrackingTypes
from frigate.util.image import SharedMemoryFrameManager
from frigate.util.services import (
    calculate_shm_requirements,
    get_bandwidth_stats,
    get_fs_type,
)
from frigate.version import VERSION

if TYPE_CHECKING:
    from frigate.storage import StorageMaintainer

logger = logging.getLogger(__name__)


def get_latest_version(config: FrigateConfig) -> str:
    if not config.telemetry.version_check:
        return "disabled"

    try:
        request = requests.get(
            "https://api.github.com/repos/blakeblackshear/frigate/releases/latest",
            timeout=10,
        )
        response = request.json()
    except (RequestException, JSONDecodeError):
        return "unknown"

    if request.ok and response and "tag_name" in response:
        return str(response.get("tag_name").replace("v", ""))
    else:
        return "unknown"


def _version_tuple(value: str) -> tuple[int, int, int] | None:
    match = re.match(r"^(\d+)\.(\d+)\.(\d+)", value or "")

    if match is None:
        return None

    return int(match.group(1)), int(match.group(2)), int(match.group(3))


# a build's git hash suffix is not a prerelease marker
PRERELEASE_PATTERN = re.compile(r"^\d+\.\d+\.\d+-(?:beta|rc)", re.IGNORECASE)


def _is_prerelease(value: str) -> bool:
    return PRERELEASE_PATTERN.match(value or "") is not None


def is_newer_version(current: str, latest: str) -> bool:
    """Whether latest is a release newer than the running version.

    Build suffixes after the third number are ignored, and a value that does
    not parse (disabled, unknown) is never newer. A prerelease is behind the
    final release of the same number, so 0.19.0-beta2 is behind 0.19.0.
    """
    current_tuple = _version_tuple(current)
    latest_tuple = _version_tuple(latest)

    if current_tuple is None or latest_tuple is None:
        return False

    if current_tuple == latest_tuple:
        return _is_prerelease(current) and not _is_prerelease(latest)

    return latest_tuple > current_tuple


def stats_init(
    config: FrigateConfig,
    camera_metrics: Mapping[str, CameraMetrics],
    embeddings_metrics: DataProcessorMetrics,
    detectors: dict[str, ObjectDetectProcess],
    processes: dict[str, int],
    storage_maintainer: "StorageMaintainer | None" = None,
    is_mqtt_connected: Callable[[], bool | None] = lambda: None,
) -> StatsTrackingTypes:
    stats_tracking: StatsTrackingTypes = {
        "camera_metrics": camera_metrics,
        "embeddings_metrics": embeddings_metrics,
        "detectors": detectors,
        "started": int(time.time()),
        "latest_frigate_version": get_latest_version(config),
        "last_updated": int(time.time()),
        "processes": processes,
        "storage_maintainer": storage_maintainer,
        "is_mqtt_connected": is_mqtt_connected,
    }
    return stats_tracking


def _monotonic_to_wall(timestamp: float) -> float:
    """Convert a monotonic timestamp to wall clock time, keeping 0 as unset."""
    if timestamp <= 0:
        return 0.0

    return time.time() - (time.monotonic() - timestamp)


def get_detector_stats(
    stats_tracking: StatsTrackingTypes,
) -> dict[str, dict[str, Any]]:
    """Get stats for all detectors, including temperatures based on detector type."""
    detector_stats: dict[str, dict[str, Any]] = {}
    # detector type -> device -> index into that type's temperatures
    device_indices: dict[str, dict[str, int]] = {}

    for name, detector in stats_tracking["detectors"].items():
        pid = detector.detect_process.pid if detector.detect_process else None
        detector_type = detector.detector_config.type

        # temperatures are per physical unit, so a repeated device
        # ("hailo:PCIe#2", see runner_names) shares its unit's reading
        device = name.partition("#")[0]
        type_devices = device_indices.setdefault(detector_type, {})
        current_index = type_devices.setdefault(device, len(type_devices))

        detector_stat = {
            "inference_speed": round(detector.avg_inference_speed.value * 1000, 2),  # type: ignore[attr-defined]
            # issue https://github.com/python/typeshed/issues/8799
            # from mypy 0.981 onwards
            "detection_start": _monotonic_to_wall(detector.detection_start.value),  # type: ignore[attr-defined]
            # issue https://github.com/python/typeshed/issues/8799
            # from mypy 0.981 onwards
            "pid": pid,
        }

        temps = get_hardware_temperatures(detector_type)

        if current_index < len(temps) and temps[current_index] is not None:
            detector_stat["temperature"] = round(temps[current_index], 1)

        detector_stats[name] = detector_stat

    return detector_stats


def embeddings_stats(
    config: FrigateConfig, embeddings_metrics: DataProcessorMetrics | None
) -> dict[str, Any]:
    """Enrichment speed metrics plus the device each enrichment loaded on."""
    stats: dict[str, Any] = {}

    if not embeddings_metrics:
        return stats

    # Add metrics based on what's enabled
    if config.semantic_search.enabled:
        stats.update(
            {
                "image_embedding_speed": round(
                    embeddings_metrics.image_embeddings_speed.value * 1000, 2
                ),
                "image_embedding": round(
                    embeddings_metrics.image_embeddings_eps.value, 2
                ),
                "text_embedding_speed": round(
                    embeddings_metrics.text_embeddings_speed.value * 1000, 2
                ),
                "text_embedding": round(
                    embeddings_metrics.text_embeddings_eps.value, 2
                ),
            }
        )

    if config.face_recognition.enabled:
        stats["face_recognition_speed"] = round(
            embeddings_metrics.face_rec_speed.value * 1000, 2
        )
        stats["face_recognition"] = round(embeddings_metrics.face_rec_fps.value, 2)

    if config.lpr.enabled:
        stats["plate_recognition_speed"] = round(
            embeddings_metrics.alpr_speed.value * 1000, 2
        )
        stats["plate_recognition"] = round(embeddings_metrics.alpr_pps.value, 2)

        if embeddings_metrics.yolov9_lpr_pps.value > 0.0:
            stats["yolov9_plate_detection_speed"] = round(
                embeddings_metrics.yolov9_lpr_speed.value * 1000, 2
            )
            stats["yolov9_plate_detection"] = round(
                embeddings_metrics.yolov9_lpr_pps.value, 2
            )

    if embeddings_metrics.review_desc_speed.value > 0.0:
        stats["review_description_speed"] = round(
            embeddings_metrics.review_desc_speed.value * 1000, 2
        )
        stats["review_description_events_per_second"] = round(
            embeddings_metrics.review_desc_dps.value, 2
        )

    if embeddings_metrics.object_desc_speed.value > 0.0:
        stats["object_description_speed"] = round(
            embeddings_metrics.object_desc_speed.value * 1000, 2
        )
        stats["object_description_events_per_second"] = round(
            embeddings_metrics.object_desc_dps.value, 2
        )

    speeds = embeddings_metrics.classification_speeds.copy()
    cps = embeddings_metrics.classification_cps.copy()

    for key, speed in speeds.items():
        stats[f"{key}_classification_speed"] = round(speed * 1000, 2)
        stats[f"{key}_classification_events_per_second"] = round(cps.get(key, 0.0), 2)

    devices = dict(embeddings_metrics.runtime_devices)

    if devices:
        stats["devices"] = devices

    return stats


def frame_percent(fps: float, camera_fps: float, enabled: bool) -> float:
    """Share of a camera's frames, in percent, that a rate such as skipped_fps represents.

    camera_fps counts every frame read from the camera. A disabled camera keeps
    its last readings, so it reports zero.
    """
    if not enabled or camera_fps <= 0:
        return 0.0

    return round(fps / camera_fps * 100, 1)


def get_rest_stats(
    config: CameraConfig, do_devices_help: bool = True
) -> dict[str, Any] | None:
    """How a camera saves decoding while nothing moves, None if it isn't meant to.

    Args:
        config: The camera's configuration
        do_devices_help: Whether devices that show the live view may tell what they see
    """
    assert config.name is not None
    limit = rest_limit(config)
    notes = RestNotes.open(SharedMemoryFrameManager(), config.name)

    if notes is None or not config.enabled or not limit:
        return None

    obstacle: str | None = config.rest_obstacle

    if obstacle is None and notes.on_chip:
        obstacle = "hardware"
    elif obstacle is None and notes.unfit:
        obstacle = "decoder"
    elif obstacle is None and notes.interval > late_after(limit):
        obstacle = "keyframes"

    return {
        # why it doesn't rest, None if it does as soon as nothing moves
        "obstacle": obstacle,
        # but it does while a device shows it live and follows what moves
        "only_watched": (
            obstacle == "keyframes"
            and do_devices_help
            and can_be_covered(config, notes)
            and notes.interval <= late_after(covered_limit(config, notes.interval))
        ),
        "resting": bool(notes.resting),
        # share of the last minutes
        "rested_pct": round(100 * notes.rested, 1),
        # seconds, 0 while it isn't known
        "keyframe_interval": round(notes.interval, 2),
        # percent of a core that capturing takes, 0 while it isn't known
        "awake_cpu": round(notes.awake_cost, 2),
        "resting_cpu": round(notes.resting_cost, 2),
    }


def get_go2rtc_pid(cpu_usages: dict[str, dict[str, Any]]) -> int | None:
    """Find the pid of the running go2rtc process in the cpu usages."""
    for pid, usage in cpu_usages.items():
        if usage.get("cmdline", "").split(" ")[0].endswith("/go2rtc"):
            return int(pid)

    return None


def stats_snapshot(
    config: FrigateConfig,
    stats_tracking: StatsTrackingTypes,
    hardware_stats: HardwareStats,
    load_stats: LoadStats | None = None,
) -> dict[str, Any]:
    """Get a snapshot of the current stats that are being tracked."""
    camera_metrics = stats_tracking["camera_metrics"]
    stats: dict[str, Any] = {}

    total_camera_fps = total_process_fps = total_skipped_fps = total_dropped_fps = 0
    total_detection_fps = total_device_detection_fps = 0
    devices = config.browser_detection
    do_devices_help = devices.enabled and devices.save

    stats["cameras"] = {}
    for name, camera_stats in list(camera_metrics.items()):
        camera_config = config.cameras.get(name)
        if camera_config is None:
            continue

        total_camera_fps += camera_stats.camera_fps.value
        total_process_fps += camera_stats.process_fps.value
        total_skipped_fps += camera_stats.skipped_fps.value
        total_dropped_fps += camera_stats.dropped_fps.value
        total_detection_fps += camera_stats.detection_fps.value
        total_device_detection_fps += camera_stats.device_detection_fps.value
        pid = camera_stats.process_pid.value if camera_stats.process_pid.value else None
        ffmpeg_pid = camera_stats.ffmpeg_pid.value
        capture_pid = (
            camera_stats.capture_process_pid.value
            if camera_stats.capture_process_pid.value
            else None
        )
        # Calculate connection quality based on current state
        # This is computed at stats-collection time so offline cameras
        # correctly show as unusable rather than excellent
        expected_fps = camera_config.detect.fps
        current_fps = camera_stats.camera_fps.value
        reconnects = camera_stats.reconnects_last_hour.value
        stalls = camera_stats.stalls_last_hour.value

        if current_fps < 0.1:
            quality_str = "unusable"
        elif reconnects == 0 and current_fps >= 0.9 * expected_fps and stalls < 5:
            quality_str = "excellent"
        elif reconnects <= 2 and current_fps >= 0.6 * expected_fps:
            quality_str = "fair"
        elif reconnects > 10 or current_fps < 1.0 or stalls > 100:
            quality_str = "unusable"
        else:
            quality_str = "poor"

        connection_quality = {
            "connection_quality": quality_str,
            "expected_fps": expected_fps,
            "reconnects_last_hour": reconnects,
            "stalls_last_hour": stalls,
        }

        work = camera_stats.detection_work.value
        work_saved = camera_stats.detection_work_saved.value

        stats["cameras"][name] = {
            "camera_fps": round(camera_stats.camera_fps.value, 2),
            "process_fps": round(camera_stats.process_fps.value, 2),
            "skipped_fps": round(camera_stats.skipped_fps.value, 2),
            "skipped_pct": frame_percent(
                camera_stats.skipped_fps.value,
                current_fps,
                config.cameras[name].enabled,
            ),
            "dropped_fps": round(camera_stats.dropped_fps.value, 2),
            "dropped_pct": frame_percent(
                camera_stats.dropped_fps.value,
                current_fps,
                config.cameras[name].enabled,
            ),
            "detection_fps": round(camera_stats.detection_fps.value, 2),
            "device_detection_fps": round(camera_stats.device_detection_fps.value, 2),
            "detection_work": round(work, 2) if work >= 0 else None,
            "detection_work_saved": round(work_saved, 2) if work_saved >= 0 else None,
            "rest": get_rest_stats(camera_config, do_devices_help),
            "detection_enabled": camera_config.detect.enabled,
            "pid": pid,
            "capture_pid": capture_pid,
            "ffmpeg_pid": ffmpeg_pid,
            "audio_rms": round(camera_stats.audio_rms.value, 4),
            "audio_dBFS": round(camera_stats.audio_dBFS.value, 4),
            **connection_quality,
        }

    stats["detectors"] = get_detector_stats(stats_tracking)
    stats["camera_fps"] = round(total_camera_fps, 2)
    stats["process_fps"] = round(total_process_fps, 2)
    stats["skipped_fps"] = round(total_skipped_fps, 2)
    stats["dropped_fps"] = round(total_dropped_fps, 2)
    stats["detection_fps"] = round(total_detection_fps, 2)
    stats["device_detection_fps"] = round(total_device_detection_fps, 2)

    stats["embeddings"] = embeddings_stats(
        config, stats_tracking.get("embeddings_metrics")
    )

    hardware_stats.update_stats(stats)

    if config.telemetry.stats.network_bandwidth:
        bandwidth_stats = get_bandwidth_stats(config)

        if bandwidth_stats:
            stats["bandwidth_usages"] = bandwidth_stats

    storage_maintainer = stats_tracking.get("storage_maintainer")

    stats["service"] = {
        "uptime": (int(time.time()) - stats_tracking["started"]),
        "version": VERSION,
        "latest_version": stats_tracking["latest_frigate_version"],
        "storage": {},
        "last_updated": int(time.time()),
        "retention_unmet": bool(
            storage_maintainer and storage_maintainer.retention_unmet
        ),
        # clips, previews and exports, which only count if there's a limit
        "other_files_size": (
            storage_maintainer.others_size if storage_maintainer else None
        ),
        "storage_limit_too_small": bool(
            storage_maintainer and storage_maintainer.is_limit_too_small
        ),
        "mqtt_connected": stats_tracking["is_mqtt_connected"](),
    }

    for path in [RECORD_DIR, CLIPS_DIR, CACHE_DIR]:
        # this is about the disk that recordings go to, wherever that is
        folder = recordings_folder() if path == RECORD_DIR else path

        try:
            storage_stats = shutil.disk_usage(folder)
        except (FileNotFoundError, OSError):
            stats["service"]["storage"][path] = {}
            continue

        stats["service"]["storage"][path] = {
            "total": round(storage_stats.total / pow(2, 20), 1),
            "used": round(storage_stats.used / pow(2, 20), 1),
            "free": round(storage_stats.free / pow(2, 20), 1),
            "mount_type": get_fs_type(folder),
        }

    second_disk = get_second_disk()

    if second_disk and second_disk.folder and (space := second_disk.space):
        stats["service"]["storage"][second_disk.folder] = {
            "total": space.total,
            "used": space.used,
            "free": space.free,
            "mount_type": space.kind,
        }

    stats["service"]["storage"]["/dev/shm"] = calculate_shm_requirements(config)

    cpu_usages = stats.get("cpu_usages", {})

    # go2rtc is supervised by s6, so its pid changes when s6 restarts it
    go2rtc_pid = get_go2rtc_pid(cpu_usages)

    if go2rtc_pid is not None:
        stats_tracking["processes"]["go2rtc"] = go2rtc_pid

    stats["processes"] = {}
    for name, pid in stats_tracking["processes"].items():
        stats["processes"][name] = {
            "pid": pid,
        }

    # Embed cpu/mem stats into detectors, cameras, and processes
    # so history consumers don't need the full cpu_usages dict

    for det_stats in stats["detectors"].values():
        pid_str = str(det_stats.get("pid", ""))
        usage = cpu_usages.get(pid_str, {})
        det_stats["cpu"] = usage.get("cpu")
        det_stats["mem"] = usage.get("mem")

    for cam_stats in stats["cameras"].values():
        for pid_key, field in [
            ("ffmpeg_pid", "ffmpeg_cpu"),
            ("capture_pid", "capture_cpu"),
            ("pid", "detect_cpu"),
        ]:
            pid_str = str(cam_stats.get(pid_key, ""))
            usage = cpu_usages.get(pid_str, {})
            cam_stats[field] = usage.get("cpu")

    for proc_stats in stats["processes"].values():
        pid_str = str(proc_stats.get("pid", ""))
        usage = cpu_usages.get(pid_str, {})
        proc_stats["cpu"] = usage.get("cpu")
        proc_stats["mem"] = usage.get("mem")

    if load_stats is not None:
        load_stats.update_stats(stats, config)

    return stats
