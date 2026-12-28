"""Run recording maintainer and cleanup."""

import logging
from multiprocessing.synchronize import Event as MpEvent

from frigate.config import FrigateConfig
from frigate.const import PROCESS_PRIORITY_HIGH
from frigate.db.pragmas import get_pragmas
from frigate.db.queue_database import QueueDatabase
from frigate.models import Recordings, ReviewSegment
from frigate.record.maintainer import RecordingMaintainer
from frigate.recording_place import set_recordings_folder
from frigate.util.process import FrigateProcess

logger = logging.getLogger(__name__)


class RecordProcess(FrigateProcess):
    def __init__(self, config: FrigateConfig, stop_event: MpEvent, folder: str) -> None:
        """Get ready to start.

        Args:
            config: The current config
            stop_event: Is set when Frigate stops
            folder: Where recordings go
        """
        super().__init__(
            stop_event,
            PROCESS_PRIORITY_HIGH,
            name="frigate.recording_manager",
            daemon=True,
        )
        self.config = config
        self.folder = folder

    def run(self) -> None:
        self.pre_run_setup(self.config.logger)
        set_recordings_folder(self.folder)
        db = QueueDatabase(
            self.config.database.path,
            pragmas=get_pragmas(),
            timeout=max(
                60, 10 * len([c for c in self.config.cameras.values() if c.enabled])
            ),
        )
        models = [ReviewSegment, Recordings]
        db.bind(models)

        maintainer = RecordingMaintainer(
            self.config,
            self.stop_event,
        )
        maintainer.start()
        # without it, Python would already be shutting down and refuse new threads
        maintainer.join()
