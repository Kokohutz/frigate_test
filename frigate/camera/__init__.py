import multiprocessing as mp
import queue
from collections import UserDict
from collections.abc import ItemsView, Iterator, ValuesView
from multiprocessing.managers import DictProxy, SyncManager, ValueProxy
from multiprocessing.sharedctypes import Synchronized
from multiprocessing.synchronize import Event


class CameraMetrics:
    camera_fps: ValueProxy[float]
    detection_fps: ValueProxy[float]
    # looks per second that devices showing the UI did instead
    device_detection_fps: ValueProxy[float]
    # full size model inputs per second that the CPU saver ran and avoided,
    # negative while it is off or there is too little to compare
    detection_work: ValueProxy[float]
    detection_work_saved: ValueProxy[float]
    detection_frame: ValueProxy[float]
    process_fps: ValueProxy[float]
    skipped_fps: ValueProxy[float]
    dropped_fps: ValueProxy[float]
    read_start: ValueProxy[float]
    audio_rms: ValueProxy[float]
    audio_dBFS: ValueProxy[float]

    frame_queue: queue.Queue

    process_pid: ValueProxy[int]
    capture_process_pid: ValueProxy[int]
    ffmpeg_pid: ValueProxy[int]
    reconnects_last_hour: ValueProxy[int]
    stalls_last_hour: ValueProxy[int]

    def __init__(self, manager: SyncManager):
        self.camera_fps = manager.Value("d", 0)
        self.detection_fps = manager.Value("d", 0)
        self.device_detection_fps = manager.Value("d", 0)
        self.detection_work = manager.Value("d", -1)
        self.detection_work_saved = manager.Value("d", -1)
        self.detection_frame = manager.Value("d", 0)
        self.process_fps = manager.Value("d", 0)
        self.skipped_fps = manager.Value("d", 0)
        self.dropped_fps = manager.Value("d", 0)
        self.read_start = manager.Value("d", 0)
        self.audio_rms = manager.Value("d", 0)
        self.audio_dBFS = manager.Value("d", 0)

        self.frame_queue = manager.Queue(maxsize=2)

        self.process_pid = manager.Value("i", 0)
        self.capture_process_pid = manager.Value("i", 0)
        self.ffmpeg_pid = manager.Value("i", 0)
        self.reconnects_last_hour = manager.Value("i", 0)
        self.stalls_last_hour = manager.Value("i", 0)


class AllCameraMetrics(UserDict[str, CameraMetrics]):
    """The metrics of each camera, for the process that creates them.

    Others find them in `shared`. Looking there is slow, as every single value of a
    camera has to connect to the manager then, and once more when it's forgotten.
    """

    def __init__(self, manager: SyncManager) -> None:
        super().__init__()
        self.shared: DictProxy[str, CameraMetrics] = manager.dict()

    def __setitem__(self, camera: str, metrics: CameraMetrics) -> None:
        super().__setitem__(camera, metrics)
        self.shared[camera] = metrics

    def __delitem__(self, camera: str) -> None:
        super().__delitem__(camera)
        self.shared.pop(camera, None)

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
