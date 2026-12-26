import multiprocessing as mp
from collections import UserDict
from collections.abc import ItemsView, Iterator, ValuesView
from ctypes import c_double, c_int
from multiprocessing.managers import DictProxy, SyncManager, ValueProxy
from multiprocessing.sharedctypes import RawValue, Synchronized
from multiprocessing.synchronize import Event
from typing import NamedTuple

from frigate.util.shared_queue import SharedQueue


class CameraMetrics:
    """What the processes of a camera tell about it.

    They write their numbers for every picture, so these are plain shared memory.
    None needs a lock, as only one process writes it.
    """

    camera_fps: c_double
    detection_fps: c_double
    # looks per second that devices showing the UI did instead
    device_detection_fps: c_double
    # full size model inputs per second that the CPU saver ran and avoided,
    # negative while it is off or there is too little to compare
    detection_work: c_double
    detection_work_saved: c_double
    detection_frame: c_double
    process_fps: c_double
    skipped_fps: c_double
    dropped_fps: c_double

    process_pid: c_int
    capture_process_pid: c_int
    ffmpeg_pid: c_int
    reconnects_last_hour: c_int
    stalls_last_hour: c_int

    # shared memory only gets to a process as it starts, but the audio process may
    # have to do with a camera that's added later
    audio_rms: ValueProxy[float]
    audio_dBFS: ValueProxy[float]

    # names and times of the pictures that wait for detection
    frame_queue: SharedQueue

    def __init__(self, manager: SyncManager):
        self.camera_fps = RawValue(c_double, 0)
        self.detection_fps = RawValue(c_double, 0)
        self.device_detection_fps = RawValue(c_double, 0)
        self.detection_work = RawValue(c_double, -1)
        self.detection_work_saved = RawValue(c_double, -1)
        self.detection_frame = RawValue(c_double, 0)
        self.process_fps = RawValue(c_double, 0)
        self.skipped_fps = RawValue(c_double, 0)
        self.dropped_fps = RawValue(c_double, 0)

        self.process_pid = RawValue(c_int, 0)
        self.capture_process_pid = RawValue(c_int, 0)
        self.ffmpeg_pid = RawValue(c_int, 0)
        self.reconnects_last_hour = RawValue(c_int, 0)
        self.stalls_last_hour = RawValue(c_int, 0)

        self.audio_rms = manager.Value("d", 0)
        self.audio_dBFS = manager.Value("d", 0)

        self.frame_queue = SharedQueue(2)


class AudioMetrics(NamedTuple):
    """What the audio process tells about a camera."""

    audio_rms: ValueProxy[float]
    audio_dBFS: ValueProxy[float]


class AllCameraMetrics(UserDict[str, CameraMetrics]):
    """The metrics of each camera, for the process that creates them.

    The audio process finds its part in `audio`, also that of cameras that are added
    while it runs.
    """

    def __init__(self, manager: SyncManager) -> None:
        super().__init__()
        self.audio: DictProxy[str, AudioMetrics] = manager.dict()

    def __setitem__(self, camera: str, metrics: CameraMetrics) -> None:
        super().__setitem__(camera, metrics)
        self.audio[camera] = AudioMetrics(metrics.audio_rms, metrics.audio_dBFS)

    def __delitem__(self, camera: str) -> None:
        super().__delitem__(camera)
        self.audio.pop(camera, None)

    # a camera can come or go while another thread is looking through them

    def __iter__(self) -> Iterator[str]:
        return iter(dict(self.data))

    def values(self) -> ValuesView[CameraMetrics]:
        return dict(self.data).values()

    def items(self) -> ItemsView[str, CameraMetrics]:
        return dict(self.data).items()


class PTZMetrics:
    start_time: Synchronized
    stop_time: Synchronized
    frame_time: Synchronized
    zoom_level: Synchronized
    max_zoom: Synchronized
    min_zoom: Synchronized

    motor_stopped: Event
    reset: Event

    def __init__(self) -> None:
        self.start_time = mp.Value("d", 0)
        self.stop_time = mp.Value("d", 0)
        self.frame_time = mp.Value("d", 0)
        self.zoom_level = mp.Value("d", 0)
        self.max_zoom = mp.Value("d", 0)
        self.min_zoom = mp.Value("d", 0)

        self.motor_stopped = mp.Event()
        self.reset = mp.Event()

        self.motor_stopped.set()
