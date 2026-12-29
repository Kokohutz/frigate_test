"""Lets each of those who can find objects show it with the same picture.

Two people are on it, so it's known what has to be found. The browser asks the device
itself, here is what the server does, and what is told about a GPU at Modal.
"""

import logging
import multiprocessing as mp
import os
import statistics
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from functools import lru_cache
from multiprocessing.connection import Connection
from multiprocessing.queues import Queue
from pathlib import Path
from threading import Lock, Thread
from typing import Any

import cv2
import numpy as np

import frigate
from frigate.config import FrigateConfig
from frigate.detectors.detector_config import (
    BaseDetectorConfig,
    ModelConfig,
    PixelFormatEnum,
)
from frigate.detectors.device import build_detector_config
from frigate.object_detection.base import (
    NOBODY_LOOKED,
    LocalObjectDetector,
    RemoteObjectDetector,
)
from frigate.object_detection.gate import may_get_pictures
from frigate.object_detection.util import create_detection_input_shm
from frigate.util.image import UntrackedSharedMemory

logger = logging.getLogger(__name__)

# put together from two photos in the public domain: "Cameraman" by Lav Varshney, and
# a portrait of Eileen Collins by NASA
PICTURE_PATH = Path(frigate.__file__).parent / "images" / "two-people.jpg"

# left, top, right and bottom of the people from 0 to 1
PEOPLE = ((0.0, 0.12, 0.5, 1.0), (0.5, 0.02, 1.0, 1.0))
MIN_SCORE = 0.5

# what the server's detectors know it as, instead of the name of a camera
NAME = "argus_test_picture"

# how long to look at it again and again, and how often at least and at most
LOOK_TIME = 1.0
MIN_LOOKS = 3
MAX_LOOKS = 20
# a weak server needs its time to load a model
TIMEOUT = 90.0


class TrialProblem(StrEnum):
    """Why somebody couldn't show what they can."""

    # it's turned off, or not set up
    OFF = "off"
    # local mode keeps pictures at home
    BLOCKED = "blocked"
    MONEY = "money"
    LOGIN = "login"
    OFFLINE = "offline"
    LATE = "late"
    FAILED = "failed"


class TrialState(StrEnum):
    """How far somebody is."""

    # it has something else to do at first
    WAITING = "waiting"
    # the model gets loaded, or the GPU wakes up
    STARTING = "starting"
    LOOKING = "looking"
    DONE = "done"
    FAILED = "failed"


@dataclass
class Trial:
    """How somebody does with the picture."""

    state: TrialState
    started_at: float
    # labels, scores and boxes with left, top, right and bottom from 0 to 1
    found: list[tuple[str, float, tuple[float, float, float, float]]] = field(
        default_factory=list
    )
    # usual milliseconds from asking to the answer
    took: float | None = None
    # how many of the server's cores were busy all the time
    cores: float | None = None
    problem: TrialProblem | None = None
    message: str = ""

    @property
    def is_over(self) -> bool:
        return self.state in (TrialState.DONE, TrialState.FAILED)

    def fail(self, problem: TrialProblem, message: str = "") -> None:
        self.problem = problem
        self.message = message
        self.state = TrialState.FAILED


@lru_cache(maxsize=1)
def get_picture() -> bytes:
    """Get the JPEG that everybody looks at."""
    return PICTURE_PATH.read_bytes()


def make_input(model: ModelConfig) -> np.ndarray:
    """Make the picture what the server's detectors expect from a camera."""
    image = cv2.imdecode(np.frombuffer(get_picture(), np.uint8), cv2.IMREAD_COLOR)
    image = cv2.resize(
        image, (model.width, model.height), interpolation=cv2.INTER_LINEAR
    )

    if model.input_pixel_format == PixelFormatEnum.rgb:
        image = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    elif model.input_pixel_format == PixelFormatEnum.yuv:
        image = cv2.cvtColor(image, cv2.COLOR_BGR2YUV)

    return np.expand_dims(image, axis=0)


def _look(look: Callable[[], Any]) -> tuple[Any, float]:
    """Look again and again for a moment.

    Returns:
        What was found in the end, and the usual seconds for it
    """
    start = time.monotonic()
    times: list[float] = []
    found = None

    while len(times) < MIN_LOOKS or (
        len(times) < MAX_LOOKS and time.monotonic() - start < LOOK_TIME
    ):
        before = time.monotonic()
        found = look()
        times.append(time.monotonic() - before)

    return found, statistics.median(times)


def look_alone(detector_config: BaseDetectorConfig, results: Connection) -> None:
    """Load the model and look, in a process that takes all of it along in the end.

    Args:
        detector_config: The detector, with the model
        results: Gets None once the model is loaded, then what was found with the
            seconds and the busy cores. Or a text if something goes wrong
    """
    try:
        # others go first
        os.nice(19)
        assert detector_config.model is not None
        picture = make_input(detector_config.model)
        detector = LocalObjectDetector(detector_config=detector_config)
        # the first time takes longer
        detector.detect_raw(picture)
        results.send(None)
        start, busy = time.monotonic(), time.process_time()
        found, seconds = _look(lambda: detector.detect_raw(picture))
        cores = (time.process_time() - busy) / (time.monotonic() - start)
        results.send((np.asarray(found).tolist(), seconds, cores))
    except Exception as e:
        logger.exception("The server's detector can't look at the test picture")
        results.send(f"{type(e).__name__}: {e}"[:300])


class ServerTrial:
    """Lets the server look, whether it usually does so or not."""

    def __init__(
        self,
        get_config: Callable[[], FrigateConfig],
        queues: Mapping[str, "Queue[Any]"] | None = None,
    ) -> None:
        """Get ready without doing anything.

        Args:
            get_config: Returns the current config
            queues: Where cameras ask the running detectors, by the scene of the
                model. None if there are none
        """
        self.get_config = get_config
        self.queues = queues
        self.trial: Trial | None = None
        self.lock = Lock()
        # the running detectors keep using its memory, so it's never given back
        self.detector: RemoteObjectDetector | None = None

    def start(self) -> None:
        """Start to look in the background, unless that's going on already."""
        with self.lock:
            if self.trial is not None and not self.trial.is_over:
                return

            self.trial = Trial(TrialState.STARTING, time.time())

        Thread(
            target=self._run, args=(self.trial,), name="server_trial", daemon=True
        ).start()

    def _run(self, trial: Trial) -> None:
        try:
            config = self.get_config()
            model = config.models[0]
            detector_config = build_detector_config(
                config.devices_for_model(model)[0], model
            )
            address = detector_config.find_address()

            if address and not may_get_pictures(address, config.local_mode):
                trial.fail(TrialProblem.BLOCKED)
            elif self.queues is None:
                self._load_and_look(trial, detector_config, model)
            else:
                self._ask(trial, config, model)
        except Exception as e:
            logger.exception("The server can't look at the test picture")
            trial.fail(TrialProblem.FAILED, f"{type(e).__name__}: {e}"[:300])

    def _ask(self, trial: Trial, config: FrigateConfig, model: ModelConfig) -> None:
        """Ask the detectors that are running, like a camera would."""
        detector = self.detector or self._connect(config, model)
        self.detector = detector
        picture = make_input(model)
        detector.out_np_shm[:] = NOBODY_LOOKED
        detector.detect(picture, MIN_SCORE)

        if detector.out_np_shm[0][1] == NOBODY_LOOKED:
            trial.fail(TrialProblem.LATE)
            return

        trial.state = TrialState.LOOKING
        _, seconds = _look(lambda: detector.detect(picture, MIN_SCORE))
        self._finish(trial, model, detector.out_np_shm.tolist(), seconds, None)

    def _connect(
        self, config: FrigateConfig, model: ModelConfig
    ) -> RemoteObjectDetector:
        assert self.queues is not None
        create_detection_input_shm(NAME, config.models)

        try:
            UntrackedSharedMemory(name=f"out-{NAME}", create=True, size=20 * 6 * 4)
        except FileExistsError:
            pass

        return RemoteObjectDetector(
            NAME, model.merged_labelmap, self.queues[model.scene], model, mp.Event()
        )

    def _load_and_look(
        self, trial: Trial, detector_config: BaseDetectorConfig, model: ModelConfig
    ) -> None:
        """Load the model only for this."""
        ours, theirs = mp.Pipe(duplex=False)
        process = mp.Process(
            target=look_alone,
            args=(detector_config, theirs),
            name="server_trial",
            daemon=True,
        )
        process.start()
        theirs.close()
        deadline = time.monotonic() + TIMEOUT

        try:
            while True:
                if not ours.poll(max(0, deadline - time.monotonic())):
                    trial.fail(TrialProblem.LATE)
                    return

                match ours.recv():
                    case None:
                        trial.state = TrialState.LOOKING
                    case str(message):
                        trial.fail(TrialProblem.FAILED, message)
                        return
                    case found, seconds, cores:
                        self._finish(trial, model, found, seconds, cores)
                        return
        except EOFError:
            # for example because the processor lacks what the model needs
            process.join(5)
            trial.fail(
                TrialProblem.FAILED, f"It ended with exit code {process.exitcode}"
            )
        finally:
            ours.close()
            process.kill()
            process.join()

    @staticmethod
    def _finish(
        trial: Trial,
        model: ModelConfig,
        rows: list[list[float]],
        seconds: float,
        cores: float | None,
    ) -> None:
        trial.found = [
            (model.merged_labelmap.get(int(label), ""), score, (x1, y1, x2, y2))
            for label, score, y1, x1, y2, x2 in rows
            if score >= MIN_SCORE
        ]
        trial.took = round(seconds * 1000, 1)
        trial.cores = None if cores is None else round(cores, 2)
        trial.state = TrialState.DONE
