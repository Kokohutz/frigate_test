"""Lets a large model at Kaggle go over recordings, once every night.

Kaggle can't reach this server, so everything goes the other way: the server uploads
pictures, starts a script that looks at them, asks now and then whether it's done, and
fetches the results. In the end, it deletes what it has uploaded.
"""

import json
import logging
import math
import os
import random
import string
import struct
import time
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path
from threading import Event, Thread
from typing import Annotated, Any

from pydantic import Field, TypeAdapter, ValidationError

from frigate.browser_detection.models import load_coco_labels
from frigate.config import FrigateConfig
from frigate.const import CONFIG_DIR
from frigate.models import Recordings
from frigate.second_look import worklist
from frigate.second_look.findings import lowest_score
from frigate.second_look.jobs import (
    MIN_COMPARED,
    MIN_RECOGNIZED,
    Results,
    SecondLook,
    compare_with_known,
    understand,
)
from frigate.second_look.kaggle_api import (
    Kaggle,
    KaggleError,
    Problem,
    Quota,
    ScriptState,
)
from frigate.second_look.keyframes import Video
from frigate.second_look.looks import Area
from frigate.second_look.objects import Detection, Picture
from frigate.second_look.package import Package, PackedPicture

logger = logging.getLogger(__name__)

# what has to survive a restart
STATE_FILE = os.path.join(CONFIG_DIR, "second_look_on_kaggle.json")
SCRIPT = Path(__file__).with_name("on_kaggle.py")
RESULTS_FILE = "results.json"

HOUR = 60 * 60
DAY = 24 * HOUR
MB = 1024 * 1024

# how much is uploaded at once, which has to fit into the memory
FILE_SIZE = 16 * MB
# seconds between two questions
TICK = 30.0
DATASET_PAUSE = 10.0
SCRIPT_PAUSE = 60.0

# there may have been no power or no connection at the hour when it's supposed to start
MAX_DELAY = 6 * HOUR
OFFLINE_PAUSE = 0.5 * HOUR
# how often an upload may be interrupted by a restart
MAX_UPLOADS = 3
# If the last run has failed, for example because the account can't use GPUs, it's
# pointless to upload everything before that has changed
TEST_SIZE = 10 * MB

# Less isn't worth it, it takes some minutes until the script has loaded the model
MIN_GPU_TIME = 0.25 * HOUR
# for the start and the end of the script
RESERVED_TIME = 0.15 * HOUR
# how long Kaggle may take to process the pictures, and to find a machine
MAX_PROCESSING = 1 * HOUR
MAX_QUEUE = 12 * HOUR
# how often in a row it may not know the script
MAX_MISSES = 5

# seconds between two attempts to delete something
CLEAN_UP_PAUSE = 1 * HOUR
# what's left in an account that isn't used anymore can't be deleted
FORGET_AFTER = 30 * DAY


class Step(StrEnum):
    """What's going on during a run."""

    UPLOAD = "upload"
    # Kaggle processes the pictures and looks for a free machine
    WAIT = "wait"
    LOOK = "look"
    SAVE = "save"


@dataclass
class LentPackage:
    """What it takes to understand the results for some recordings later on."""

    camera: str
    width: int
    height: int
    # for each recording its id, the times of its pictures, and the looks at each
    recordings: list[tuple[str, list[float], list[Area]]]

    @classmethod
    def note(cls, package: Package) -> "LentPackage":
        """Note everything but the pictures."""
        times: dict[str, list[float]] = {}
        looks: dict[str, list[Area]] = {}

        for picture in package.pictures:
            times.setdefault(picture.recording, []).append(round(picture.time, 3))
            looks[picture.recording] = picture.looks

        return cls(
            package.camera,
            package.video.width,
            package.video.height,
            [(id, times[id], looks[id]) for id in times],
        )

    @property
    def ids(self) -> list[str]:
        """The ids of the recordings."""
        return [id for id, _, _ in self.recordings]

    @property
    def picture_count(self) -> int:
        """How many pictures it has."""
        return sum(len(times) for _, times, _ in self.recordings)

    def restore(self, results: Results) -> tuple[Package, Results]:
        """Put the package together again, without its pictures.

        Args:
            results: What was found in each picture

        Returns:
            The recordings that still exist, and what was found in these
        """
        motion = {
            recording.id: recording.motion_heatmap
            for recording in Recordings.select(
                Recordings.id, Recordings.motion_heatmap
            ).where(Recordings.id.in_(self.ids))
        }
        found = iter(results)
        pictures: list[PackedPicture] = []
        kept: list[Any] = []

        for id, times, looks in self.recordings:
            for picture_time in times:
                result = next(found)

                if id in motion:
                    pictures.append(
                        PackedPicture(id, picture_time, b"", looks, motion[id])
                    )
                    kept.append(result)

        video = Video("", b"", self.width, self.height, [])
        ids = [id for id in self.ids if id in motion]
        return Package(self.camera, ids, video, pictures), kept


@dataclass
class Run:
    """One night's work."""

    started_at: float
    step: Step = Step.UPLOAD
    # how often the upload was started
    uploads: int = 0
    packages: dict[str, LentPackage] = field(default_factory=dict)
    recordings: int = 0
    pictures: int = 0
    size: int = 0
    max_size: int = 0
    # Seconds that the script may take, when it was first seen running, and for how long
    max_time: float = 0
    seen_at: float = 0
    gpu_time: float = 0
    # what they are called at Kaggle
    dataset: str = ""
    script: str = ""


@dataclass
class Report:
    """How the last run went."""

    finished_at: float
    recordings: int = 0
    found: int = 0
    # seconds
    gpu_time: float = 0
    problem: Problem | None = None
    # what Kaggle has to say about it
    message: str = ""
    was_stopped: bool = False


@dataclass
class State:
    """What has to survive a restart."""

    run: Run | None = None
    report: Report | None = None
    # when the last run was started, whatever came out of it
    started_at: float = 0
    # what's still at Kaggle, and since when
    datasets: dict[str, float] = field(default_factory=dict)
    scripts: dict[str, float] = field(default_factory=dict)


Share = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
_STATE = TypeAdapter(State)
_RESULTS = TypeAdapter(
    dict[
        str,
        list[list[list[tuple[int, Share, Share, Share, Share, Share]]] | None],
    ]
)


class _Stopped(Exception):
    """Somebody doesn't want it to go on."""


class _Interrupted(Exception):
    """It can't go on now, but later."""


class KaggleRunner:
    """Takes care of the runs in the background."""

    def __init__(
        self, second_look: SecondLook, get_config: Callable[[], FrigateConfig]
    ) -> None:
        """Get ready to start.

        Args:
            second_look: Decides which recordings need a second look
            get_config: Returns the current config
        """
        self.second_look = second_look
        self.get_config = get_config
        self.state = State()
        self.wake = Event()
        self.is_closing = False
        # somebody wants a run right now, or none
        self.is_wanted = False
        self.is_unwanted = False
        self.next_clean_up = 0.0

    def start(self) -> None:
        """Start working in the background."""
        self.state = self._load()

        if self.state.run:
            self.second_look.lent.update(_ids(self.state.run))

        Thread(target=self._work, name="kaggle", daemon=True).start()

    def close(self) -> None:
        """Stop working. After the next start, it goes on where it was."""
        self.is_closing = True
        self.wake.set()

    def request_run(self) -> bool:
        """Start a run now instead of at night, if that's possible."""
        if self.state.run is None and _is_on(self.get_config()):
            self.is_wanted = True
            self.wake.set()

        return self.is_wanted

    def request_stop(self) -> None:
        """Stop the current run, and delete what was uploaded."""
        self.is_wanted = False
        self.is_unwanted = self.state.run is not None
        self.wake.set()

    def describe(self) -> dict[str, Any]:
        """Tell what's going on, and how the last run went."""
        config = self.get_config()
        run, report = self.state.run, self.state.report
        is_on = _is_on(config)
        return {
            "enabled": config.second_look.kaggle.enabled,
            "is_ready": is_on,
            "is_starting": self.is_wanted,
            "is_stopping": self.is_unwanted,
            "next_start": self._next_start() if is_on and run is None else None,
            "run": run
            and {
                "step": run.step,
                "started_at": run.started_at,
                "recordings": run.recordings,
                "pictures": run.pictures,
                "size": run.size,
                "max_size": run.max_size,
                "dataset": run.dataset or None,
                "script": run.script or None,
            },
            "report": report and asdict(report),
            # datasets that should be gone by now
            "leftovers": [] if run else list(self.state.datasets),
        }

    def _work(self) -> None:
        while not self.is_closing:
            try:
                self._tick()
            except _Interrupted:
                pass
            except Exception:
                logger.exception("The second look at Kaggle has failed")
                self.is_wanted = False

                if self.state.run:
                    self._finish(Problem.FAILED)

            if not self.is_wanted:
                self.wake.wait(TICK)
                self.wake.clear()

    def _tick(self) -> None:
        """Do whatever has to be done now."""
        config = self.get_config()

        if not _is_on(config):
            self.is_wanted = False

        # there mustn't be any contact, not even to delete something
        if config.local_mode:
            return

        kaggle = Kaggle(config.second_look.kaggle.token or "", self._pause)

        if self.is_wanted or (
            self.state.run is None
            and _is_on(config)
            and time.time() >= self._next_start()
        ):
            self.is_wanted = self.is_unwanted = False
            self.state.started_at = time.time()
            self.state.run = Run(self.state.started_at)

        if self.state.run:
            try:
                self._check()
                found = self._go_on(self.state.run, kaggle)
            except _Stopped:
                self._finish(was_stopped=True)
            except KaggleError as e:
                logger.warning("The second look at Kaggle didn't work: %s", e)
                self._finish(e.problem, e.message)
            else:
                logger.info("Kaggle has found %s objects that were missed", found)
                self._finish(found=found)

        if time.time() >= self.next_clean_up:
            self._clean_up(kaggle)

    def _next_start(self) -> float:
        """Find out when the next run is due, which may be a while ago."""
        now = datetime.now()
        hour = self.get_config().second_look.kaggle.start_hour
        start = now.replace(hour=hour, minute=0, second=0, microsecond=0)

        if start > now:
            start -= timedelta(days=1)

        deadline = start.timestamp() + MAX_DELAY
        tomorrow = (start + timedelta(days=1)).timestamp()

        if self.state.started_at < start.timestamp():
            return start.timestamp() if now.timestamp() < deadline else tomorrow

        report = self.state.report

        if report and report.problem == Problem.OFFLINE:
            again = report.finished_at + OFFLINE_PAUSE
            return again if again < deadline else tomorrow

        return tomorrow

    def _go_on(self, run: Run, kaggle: Kaggle) -> int:
        """Bring a run to its end, from wherever it was.

        Returns:
            How many objects were found that nobody knew before
        """
        if run.step == Step.UPLOAD:
            self._upload(run, kaggle)

            if not run.packages:
                return 0

        if not run.script:
            self._start_script(run, kaggle)

        results = _read_results(run, *self._wait_for_output(run, kaggle))
        self._enter(run, Step.SAVE)
        return self._take_in(run, results)

    def _upload(self, run: Run, kaggle: Kaggle) -> None:
        """Choose recordings, and make a dataset of their pictures."""
        # what was uploaded before a restart can't be used anymore
        self.second_look.take_back(_ids(run))
        run.packages.clear()
        run.recordings = run.pictures = run.size = 0
        run.uploads += 1
        self._save()

        if run.uploads > MAX_UPLOADS:
            raise KaggleError(Problem.FAILED, "The upload was interrupted too often")

        settings = self.get_config().second_look.kaggle
        report = self.state.report
        is_unsure = report and report.problem not in (None, Problem.OFFLINE)
        run.max_size = settings.max_upload * MB

        if is_unsure:
            run.max_size = min(run.max_size, TEST_SIZE)

        run.max_time = _share_quota(settings.hours_per_week, kaggle.get_quota())
        files = [
            kaggle.upload(f"{number:04}.bin", content)
            for number, content in enumerate(self._pack(run))
        ]

        if not files:
            return

        logger.info(
            "Kaggle takes a second look at %s recordings, with %s pictures in %s MB",
            run.recordings,
            run.pictures,
            run.size // MB,
        )
        job = {
            "seconds": run.max_time - RESERVED_TIME,
            "packages": len(run.packages),
        }
        files.append(kaggle.upload("job.json", json.dumps(job).encode()))

        suffix = "".join(random.choices(string.ascii_lowercase + string.digits, k=6))
        name = f"second-look-{datetime.now():%Y-%m-%d}-{suffix}"
        run.dataset = f"{kaggle.user}/{name}"
        # whatever happens from now on, it has to be deleted in the end
        self.state.datasets[run.dataset] = time.time()
        self._save()
        kaggle.create_dataset(name, _make_title(name), files)
        self._enter(run, Step.WAIT)

    def _start_script(self, run: Run, kaggle: Kaggle) -> None:
        """Start the script as soon as Kaggle has processed the pictures."""
        deadline = time.time() + MAX_PROCESSING

        while not kaggle.is_dataset_ready(run.dataset):
            if time.time() > deadline:
                raise KaggleError(Problem.LATE)

            self._pause(DATASET_PAUSE)

        # it gets the same name
        self.state.scripts[run.dataset] = time.time()
        self._save()
        name = run.dataset.partition("/")[2]
        run.script = kaggle.run_script(
            name, _make_title(name), SCRIPT.read_text(), run.dataset, run.max_time
        )
        self.state.scripts[run.script] = time.time()
        self._save()

    def _pack(self, run: Run) -> Iterator[bytes]:
        """Choose recordings and put their pictures into files."""
        labels = load_coco_labels().values()
        content = bytearray()

        while run.size < run.max_size:
            self._check()
            config = self.get_config()
            package = self.second_look.lend(config, labels)

            if package is None:
                break

            id = str(len(run.packages))
            run.packages[id] = LentPackage.note(package)
            packed = package.pack(
                id, lowest_score(config.cameras[package.camera]), is_anonymous=True
            )
            content += struct.pack("<I", len(packed)) + packed
            run.recordings += len(package.recordings)
            run.pictures += len(package.pictures)
            run.size += len(packed)

            if len(content) >= FILE_SIZE:
                yield bytes(content)
                content.clear()

        if content:
            yield bytes(content)

    def _wait_for_output(self, run: Run, kaggle: Kaggle) -> tuple[bytes | None, str]:
        """Wait until the script is done, and get what it has written and printed."""
        deadline = run.started_at + MAX_QUEUE + run.max_time
        misses = 0

        while time.time() < deadline:
            state = ScriptState.WAITING
            message = ""

            try:
                state, message = kaggle.get_script_state(run.script)

                if state == ScriptState.DONE:
                    return kaggle.get_output(run.script, RESULTS_FILE)
            except KaggleError as e:
                # the script goes on without the connection here
                if e.problem != Problem.OFFLINE:
                    raise

            if state == ScriptState.FAILED:
                raise KaggleError(
                    Problem.FAILED, message or _get_last_words(run.script, kaggle)
                )

            if state == ScriptState.RUNNING:
                run.seen_at = run.seen_at or time.time()
                run.gpu_time = time.time() - run.seen_at

                if run.step != Step.LOOK:
                    self._enter(run, Step.LOOK)

            misses = misses + 1 if state == ScriptState.MISSING else 0

            if misses > MAX_MISSES:
                raise KaggleError(Problem.FAILED, "Somebody has deleted the script")

            self._pause(SCRIPT_PAUSE)

        raise KaggleError(Problem.LATE)

    def _take_in(self, run: Run, results: dict[str, Results]) -> int:
        """Save the objects that nobody knew before, if the results make sense."""
        self.second_look.connect()
        compared = recognized = 0

        for package, pictures in self._understand(run, results):
            if pictures:
                should, did = compare_with_known(package.camera, pictures)
                compared += should
                recognized += did

        if compared >= MIN_COMPARED and recognized < MIN_RECOGNIZED * compared:
            raise KaggleError(
                Problem.UNFIT, f"It has recognized {recognized} of {compared} objects"
            )

        found = 0

        for package, pictures in self._understand(run, results):
            if pictures:
                found += self.second_look.save(
                    self.get_config(), package, pictures, worklist.BEST_MODEL
                )
            else:
                # nobody will be able to decode these
                worklist.mark_done(package.recordings, worklist.BEST_MODEL)

        return found

    def _understand(
        self, run: Run, results: dict[str, Results]
    ) -> Iterator[tuple[Package, list[Picture]]]:
        """Go through what was found in the recordings that still exist."""
        for id, found in results.items():
            self._check()
            package, found = run.packages[id].restore(found)
            camera_config = self.get_config().cameras.get(package.camera)

            if camera_config is not None and package.pictures:
                yield package, understand(package, found, camera_config)

            # leaves some time for others, as nobody is waiting for this
            time.sleep(0.01)

    def _finish(
        self,
        problem: Problem | None = None,
        message: str = "",
        found: int = 0,
        was_stopped: bool = False,
    ) -> None:
        """Note how a run went, and let others look at what's left."""
        run = self.state.run
        assert run is not None
        self.second_look.take_back(_ids(run))
        self.is_unwanted = False
        self.next_clean_up = 0
        self.state.run = None
        self.state.report = Report(
            time.time(),
            run.recordings,
            found,
            run.gpu_time,
            problem,
            message,
            was_stopped,
        )
        self._save()

    def _clean_up(self, kaggle: Kaggle) -> None:
        """Delete what's still at Kaggle."""
        if not self.state.datasets and not self.state.scripts:
            return

        try:
            for things, delete in (
                (self.state.scripts, kaggle.delete_script),
                (self.state.datasets, kaggle.delete_dataset),
            ):
                for name, made_at in list(things.items()):
                    if name.partition("/")[0].lower() == kaggle.user.lower():
                        delete(name)
                    elif time.time() - made_at < FORGET_AFTER:
                        logger.warning("Kaggle still has %s, of another account", name)
                        continue

                    del things[name]
                    self._save()
        except KaggleError as e:
            logger.warning("Can't delete what was uploaded to Kaggle yet: %s", e)

        self.next_clean_up = time.time() + CLEAN_UP_PAUSE

    def _enter(self, run: Run, step: Step) -> None:
        run.step = step
        self._save()

    def _pause(self, seconds: float) -> None:
        """Wait, unless somebody wants something else."""
        self._check()
        self.wake.wait(seconds)
        self.wake.clear()
        self._check()

    def _check(self) -> None:
        """Find out whether a run may go on.

        Raises:
            _Interrupted: Frigate stops, or there mustn't be any contact for now
            _Stopped: Nobody wants it anymore
        """
        config = self.get_config()

        if self.is_closing or config.local_mode:
            raise _Interrupted

        if self.state.run and (self.is_unwanted or not _is_on(config)):
            raise _Stopped

    def _load(self) -> State:
        try:
            with open(STATE_FILE, "rb") as file:
                return _STATE.validate_json(file.read())
        except FileNotFoundError:
            return State()
        except (OSError, ValidationError) as e:
            logger.warning("Can't read what's going on at Kaggle: %s", e)
            return State()

    def _save(self) -> None:
        new_file = f"{STATE_FILE}.new"

        try:
            with open(new_file, "wb") as file:
                file.write(_STATE.dump_json(self.state))

            os.replace(new_file, STATE_FILE)
        except OSError as e:
            logger.error("Can't remember what's going on at Kaggle: %s", e)


def _is_on(config: FrigateConfig) -> bool:
    return bool(
        config.second_look.enabled
        and config.second_look.kaggle.enabled
        and config.second_look.kaggle.token
        and not config.local_mode
    )


def _ids(run: Run) -> list[str]:
    """Get the ids of all recordings that are part of a run."""
    return [id for package in run.packages.values() for id in package.ids]


def _share_quota(hours_per_week: float, quota: Quota | None) -> float:
    """Decide how many seconds a script may take tonight.

    Args:
        hours_per_week: What the user has allowed
        quota: What Kaggle allows

    Returns:
        An equal share of what may be used in a week

    Raises:
        KaggleError: There's nothing left
    """
    share = hours_per_week * HOUR / 7

    if quota is not None:
        left = quota.left * HOUR

        if left < MIN_GPU_TIME:
            raise KaggleError(Problem.QUOTA)

        nights = 1

        if quota.renewed_at is not None:
            nights = math.ceil((quota.renewed_at - time.time()) / DAY)
            nights = min(max(nights, 1), 7)

        # a short run is better than several that are too short
        share = min(share, max(left / nights, min(left, 2 * MIN_GPU_TIME)))

    return max(share, MIN_GPU_TIME)


def _read_results(run: Run, content: bytes | None, printed: str) -> dict[str, Results]:
    """Understand what the script has written.

    Args:
        run: What it was asked to look at
        content: The file with the results
        printed: What the script has printed

    Returns:
        What was found in each package

    Raises:
        KaggleError: It didn't work
    """
    if content is None:
        raise KaggleError(Problem.FAILED, _last_line(printed))

    try:
        answer = json.loads(content)

        if problem := answer.get("problem"):
            raise KaggleError(
                Problem.UNVERIFIED,
                "There was no GPU" if problem == "gpu" else "There was no connection",
            )

        packages = _RESULTS.validate_python(answer["packages"])
    except (AttributeError, KeyError, TypeError, ValueError) as e:
        raise KaggleError(Problem.FAILED, "The results are damaged") from e

    if not packages:
        raise KaggleError(Problem.FAILED, "There are no results")

    labels = load_coco_labels()
    return {
        id: [
            None
            if looks is None
            else [
                [
                    Detection(labels[label], score, (x1, y1, x2, y2))
                    for label, score, x1, y1, x2, y2 in look
                    if label in labels
                ]
                for look in looks
            ]
            for looks in pictures
        ]
        for id, pictures in packages.items()
        if id in run.packages and len(pictures) == run.packages[id].picture_count
    }


def _make_title(name: str) -> str:
    """Kaggle makes the name of a script out of its title, so they have to fit."""
    return name.replace("-", " ").capitalize()


def _get_last_words(script: str, kaggle: Kaggle) -> str:
    """Find out what a script has printed before it failed."""
    try:
        return _last_line(kaggle.get_output(script, RESULTS_FILE)[1])
    except KaggleError:
        return ""


def _last_line(printed: str) -> str:
    lines = printed.strip().splitlines()
    return lines[-1] if lines else ""
