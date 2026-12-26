import logging
import os
import signal
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from multiprocessing.managers import SyncManager
from multiprocessing.synchronize import Event as MpEvent

from frigate.notices import raise_notice
from frigate.object_detection.base import ObjectDetectProcess
from frigate.util.memory import give_back_free_memory
from frigate.util.process import FrigateProcess
from frigate.util.services import restart_frigate

logger = logging.getLogger(__name__)

CHECK_INTERVAL_S = 2
# how often the main process gives back the memory that it doesn't need any more
MEMORY_INTERVAL_S = 60
# how often a detector is started again on its own before Frigate starts over
MAX_DETECTOR_RESTARTS = 3
# what Python reports for all processes when the one that starts them is gone. They
# go on, so there would be two of each if they were started again
FORK_SERVER_GONE = 255
# how long an optional process stays away that the system has ended to get memory
MEMORY_PAUSE_S = 10
# how long Frigate may take to stop when it has lost a process it can't do without
STOP_LIMIT_S = 60


class Restarts:
    """Decides when to start something again: at once, then less and less often."""

    FIRST_PAUSE_S = 10.0
    LONGEST_PAUSE_S = 300.0
    # after that long without trouble, the next restart counts as the first one again
    CALM_S = 900.0

    def __init__(self) -> None:
        self.in_a_row = 0
        self.pause = 0.0
        self.last_at = 0.0

    def is_due(self, now: float) -> bool:
        return now >= self.last_at + self.pause

    def note(self, now: float) -> None:
        if now > self.last_at + self.CALM_S:
            self.in_a_row = 0
            self.pause = 0.0

        self.in_a_row += 1
        self.pause = min(max(self.pause * 2, self.FIRST_PAUSE_S), self.LONGEST_PAUSE_S)
        self.last_at = now


@dataclass
class MonitoredProcess:
    """A process monitored by the watchdog for automatic restart."""

    name: str
    process: FrigateProcess
    factory: Callable[[], FrigateProcess]
    on_restart: Callable[[FrigateProcess], None] | None = None
    restarts: Restarts = field(default_factory=Restarts)
    gone_since: float | None = None
    clean_exit_logged: bool = False


class FrigateWatchdog(threading.Thread):
    def __init__(
        self,
        detectors: dict[str, ObjectDetectProcess],
        stop_event: MpEvent,
        manager: SyncManager | None = None,
    ):
        super().__init__(name="frigate_watchdog")
        self.detectors = detectors
        self.stop_event = stop_event
        self.manager = manager
        self._monitored: list[MonitoredProcess] = []
        self._detector_restarts: dict[str, Restarts] = {}

    def register(
        self,
        name: str,
        process: FrigateProcess,
        factory: Callable[[], FrigateProcess],
        on_restart: Callable[[FrigateProcess], None] | None = None,
    ) -> None:
        """Register a FrigateProcess for monitoring and automatic restart."""
        self._monitored.append(
            MonitoredProcess(
                name=name,
                process=process,
                factory=factory,
                on_restart=on_restart,
            )
        )

    def _is_vital_process_gone(self) -> bool:
        """Whether one is gone that the others can't go on without.

        One holds what they share, such as the statistics and the pictures that wait
        for detection. Another one starts them.
        """
        manager_process = getattr(self.manager, "_process", None)

        if manager_process is not None and not manager_process.is_alive():
            return True

        processes = [
            *(entry.process for entry in self._monitored),
            *(detector.detect_process for detector in self.detectors.values()),
        ]
        return any(p is not None and p.exitcode == FORK_SERVER_GONE for p in processes)

    def _start_over(self) -> None:
        """Restart all of Frigate, also if it can't stop properly anymore."""
        logger.error("A vital process is gone. Exiting Frigate...")
        raise_notice("frigate_killed")

        last_resort = threading.Timer(STOP_LIMIT_S, os._exit, args=(1,))
        last_resort.daemon = True
        last_resort.start()

        restart_frigate()

    def _check_process(self, entry: MonitoredProcess) -> None:
        if entry.process.is_alive():
            return

        exitcode = entry.process.exitcode
        if exitcode == 0:
            if not entry.clean_exit_logged:
                logger.info("Process %s exited cleanly, not restarting", entry.name)
                entry.clean_exit_logged = True
            return

        now = time.monotonic()
        was_killed = exitcode == -signal.SIGKILL

        if entry.gone_since is None:
            entry.gone_since = now

        if (
            was_killed
            and entry.process.is_optional
            and now < entry.gone_since + MEMORY_PAUSE_S
        ):
            # cameras and recordings need the memory more
            return

        if not entry.restarts.is_due(now):
            return

        entry.restarts.note(now)
        logger.warning(
            "Process %s (PID %s) exited with code %s",
            entry.name,
            entry.process.pid,
            exitcode,
        )
        raise_notice(
            "process_killed" if was_killed else "process_crashed",
            scope=entry.name,
            params={"part": entry.name},
        )

        try:
            new_process = entry.factory()
            new_process.start()

            entry.process.close()
            entry.process = new_process
            entry.gone_since = None

            if entry.on_restart:
                entry.on_restart(new_process)

            logger.info("Restarted %s (PID %s)", entry.name, new_process.pid)
        except Exception:
            logger.exception("Failed to restart %s", entry.name)

    def _check_detectors(self) -> None:
        # detection_start is set from the monotonic clock
        now = time.monotonic()

        for name, detector in self.detectors.items():
            detection_start = detector.detection_start.value
            # issue https://github.com/python/typeshed/issues/8799
            # from mypy 0.981 onwards
            if detection_start > 0.0 and now - detection_start > 10:
                logger.info(
                    "Detection appears to be stuck. Restarting detection process..."
                )
                self._start_detector(name, detector)
                raise_notice("detector_stuck", scope=name, params={"detector": name})
            elif (
                detector.detect_process is not None
                and not detector.detect_process.is_alive()
            ):
                self._restart_detector(name, detector, now)

    def _restart_detector(
        self, name: str, detector: ObjectDetectProcess, now: float
    ) -> None:
        """Start a detector again that is gone, while everything else goes on."""
        restarts = self._detector_restarts.setdefault(name, Restarts())

        if not restarts.is_due(now):
            return

        restarts.note(now)

        if restarts.in_a_row > MAX_DETECTOR_RESTARTS:
            # some hardware is only found again when the container starts over
            logger.error("Detection appears to have stopped. Exiting Frigate...")
            restart_frigate()
            return

        assert detector.detect_process is not None
        exitcode = detector.detect_process.exitcode
        logger.error("Detector %s ended with exit code %s", name, exitcode)
        raise_notice(
            "detector_killed" if exitcode == -signal.SIGKILL else "detector_crashed",
            scope=name,
            params={"detector": name},
        )
        self._start_detector(name, detector)

    def _start_detector(self, name: str, detector: ObjectDetectProcess) -> None:
        try:
            detector.start_or_restart()
        except Exception:
            # there can be too little memory for a new process as well
            logger.exception("Failed to restart detector %s", name)

    def run(self) -> None:
        time.sleep(10)
        memory_due_at = time.monotonic()

        while not self.stop_event.wait(CHECK_INTERVAL_S):
            if self._is_vital_process_gone():
                self._start_over()
                break

            self._check_detectors()

            for entry in self._monitored:
                self._check_process(entry)

            if time.monotonic() >= memory_due_at:
                give_back_free_memory()
                memory_due_at = time.monotonic() + MEMORY_INTERVAL_S

        logger.info("Exiting watchdog...")
