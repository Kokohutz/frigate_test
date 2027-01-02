"""Decides when a GPU at Modal wakes up, what it does, and when there's no money left.

While somebody is watching, it takes over what the cameras need to have looked at, as
soon as it's awake. Until then, and whenever it's not there, others do that, see the
DeviceHub. While nobody is watching, it goes over recordings, many at once, so that it
doesn't have to wake up for each of them. With several accounts, all of them do their
part, so that each one lasts until its next credit. If somebody wants to know at once
what happens, it can also take over then, with a smaller share of the money.

At the end of each batch, it describes people, reads license plates and looks for packages,
see errands.py.

A second machine, without a GPU, listens to recordings. It doesn't wait for a batch, see
listening.py, but gets its money here.
"""

import hashlib
import json
import logging
import os
import statistics
import subprocess
import sys
import time
from bisect import bisect_left
from collections.abc import Callable, Container
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path
from threading import Event, Lock, Thread, Timer
from typing import Any

import requests
from pydantic import TypeAdapter, ValidationError

from frigate.browser_detection.hub import DeviceHub
from frigate.browser_detection.models import load_coco_labels
from frigate.browser_detection.trial import (
    MIN_SCORE,
    Trial,
    TrialProblem,
    TrialState,
    get_picture,
)
from frigate.config import FrigateConfig
from frigate.config.browser_detection import DetectionSourceEnum
from frigate.config.modal import ModalAccountConfig, ModalConfig
from frigate.const import BROWSER_MODELS_DIR, CONFIG_DIR
from frigate.modal_gpu import clips, publish
from frigate.modal_gpu.budget import (
    CONVERT_COSTS,
    DAY,
    LISTENER_IDLE_TIME,
    LISTENER_PRICE,
    LISTENER_TIME,
    MONTH,
    NO_LIMIT,
    PUBLISH_COSTS,
    SHARE_FOR_SOUNDS,
    START_TIME,
    Day,
    Meter,
    Statement,
    batch_pause,
    month_of,
    price_per_second,
)
from frigate.modal_gpu.clips import Clip, ClipProblem, ClipStatus, Unsuitable, Workbench
from frigate.modal_gpu.device import RentedDevice
from frigate.modal_gpu.errands import (
    DescribePeople,
    DescribePictures,
    Errand,
    FindPackages,
    Job,
    ReadPlates,
)
from frigate.modal_gpu.server import NotReady, Refused, Server
from frigate.model_library.library import JobError, Trouble
from frigate.model_library.store import DESCRIPTION_FILE, MODEL_FILE
from frigate.models import Export
from frigate.parcels.recognizer import PackageRecognizer
from frigate.parcels.recognizer import get_cameras as get_cameras_with_packages
from frigate.people.models import find_people_models, get_people_models
from frigate.people.recognizer import Recognizer
from frigate.pictures.describer import PictureDescriber
from frigate.pictures.describer import is_on as is_picture_search_on
from frigate.pictures.model import find_picture_model, get_picture_model
from frigate.plates.model import find_plate_models, get_plate_models
from frigate.plates.recognizer import PlateRecognizer
from frigate.plates.recognizer import get_cameras as get_cameras_with_plates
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
from frigate.second_look.objects import Detection
from frigate.second_look.package import Package
from frigate.sounds.model import find_sound_model, get_sound_model
from frigate.sounds.recognizer import get_cameras as get_cameras_with_sounds
from frigate.util.mp4 import UnreadableMovie

logger = logging.getLogger(__name__)

# what has to survive a restart, above all what was spent
STATE_FILE = os.path.join(CONFIG_DIR, "modal_gpu.json")

# seconds between two looks at what has to be done, with and without somebody watching
TICK = 1.0
IDLE_TICK = 10.0
# a live view tells that it's open more often than this
WATCHED_FOR = 45.0

# If devices go first, they can keep it asleep. It wakes up when they haven't managed
# alone for so many seconds, and goes when they have for longer
NEED_AFTER = 10.0
NEED_FOR = 60.0
# how many looks per second it has to take over to be of use then
MIN_NEEDED = 0.2

# seconds that a look at the test picture may take, and how many there are
TRIAL_TIMEOUT = 20.0
TRIAL_LOOKS = 5

# how often to ask whether the GPU is awake, and how long that may take
WAKE_PAUSE = 1.0
WAKE_TIMEOUT = 240.0
# there has to be enough money for so many seconds, or it's not worth to wake it up
MIN_LIVE_TIME = 90.0
MIN_BATCH_TIME = 120.0
# the longest that a request for a batch may take, and how many are on their way at once
PACKAGE_TIMEOUT = 60.0
PARALLEL_PACKAGES = 3

# If there are recordings to look at as well, they leave this share of the time to people,
# license plates and packages
SHARE_FOR_ERRANDS = 0.2
# before the GPU is awake, it costs nothing to search longer for somebody to describe
SEARCH_BEFORE = 20.0
# So many failures in a row aren't because of somebody's pictures. Then nobody is described
# for some hours, or else each batch would wake the GPU for nothing. The same goes for
# license plates
MAX_REFUSED = 3
ERRAND_REST = 6 * 60 * 60.0
# the most results that wait for something to compare them with, or a restart would lose
# too much of what was paid for
MAX_HELD = 20
# somebody who is always watching delays a batch by so many seconds at most
MAX_BATCH_DELAY = 6 * 60 * 60.0
# How often to ask how far a smooth copy is, and how long sending one may take
CLIP_PAUSE = 2.0
SEND_TIMEOUT = 120.0
# how much longer than expected it may take
CLIP_PATIENCE = 4.0
# seconds for getting started, whatever the length of the clip
CLIP_START = 20.0
# how many seconds of work a second of a clip takes, until it's known better
CLIP_PACE = 4.0
# a clip that fails this often is left alone
MAX_CLIP_ATTEMPTS = 3
# how much may be spent before it's noted in the file
SAVE_INTERVAL = 10.0

# seconds to leave it alone after something went wrong, which double each time
MIN_PAUSE = 60.0
MAX_PAUSE = 60 * 60.0

# building the image takes some minutes, the first time
PUBLISH_TIMEOUT = 30 * 60.0

# How often to ask Modal what an account has cost, also while somebody looks at it. That
# takes some seconds of a CPU
ASK_INTERVAL = 6 * 60 * 60.0
ASK_INTERVAL_SEEN = 10 * 60.0
ASK_TIMEOUT = 60.0
SEEN_FOR = 60.0


class Problem(StrEnum):
    """Why something didn't work."""

    # Modal doesn't accept the token
    LOGIN = "login"
    OFFLINE = "offline"
    FAILED = "failed"
    # the GPU didn't wake up
    LATE = "late"
    # it doesn't recognize what's known for certain
    UNFIT = "unfit"


# others may still work
PROBLEMS_OF_ONE = (Problem.LOGIN, Problem.FAILED, Problem.LATE)


class Phase(StrEnum):
    """What the GPU is doing."""

    ASLEEP = "asleep"
    WAKING = "waking"
    AWAKE = "awake"


@dataclass
class Service:
    """The program at Modal, in one account."""

    # which account it is there
    workspace: str
    # tells whether the login has changed
    login: str
    # where the GPU is, and the machine that listens, if there is one
    url: str = ""
    sounds_url: str = ""
    # opens the doors of both
    key_id: str = ""
    key_secret: str = ""
    # what was published
    version: str = ""
    region: str = ""
    # the models from the library that it has, by their keys
    library: list[str] = field(default_factory=list)


@dataclass
class Batch:
    """How a batch went."""

    started_at: float
    finished_at: float = 0
    recordings: int = 0
    pictures: int = 0
    found: int = 0
    # smooth copies
    clips: int = 0
    # those who were described, so that they can be recognized
    people: int = 0
    # whether that didn't work, while everything else did
    are_people_missing: bool = False
    # the same for vehicles whose license plate was read, if they have one
    plates: int = 0
    are_plates_missing: bool = False
    # and for visits after which it has looked for packages
    packages: int = 0
    are_packages_missing: bool = False
    # and for pictures that words can find from then on
    thumbnails: int = 0
    are_thumbnails_missing: bool = False
    dollars: float = 0
    problem: Problem | None = None
    # who has paid for it
    account: str = ""


@dataclass
class Rest:
    """An account that is left alone for a while, since something went wrong there."""

    problem: Problem
    failures: int
    until: float


@dataclass
class Listened:
    """What came out of listening to recordings on one day."""

    day: int = 0
    recordings: int = 0
    sounds: int = 0


@dataclass
class State:
    """What has to survive a restart."""

    # by the names of the accounts in the settings
    services: dict[str, Service] = field(default_factory=dict)
    # by their names at Modal, so that a new token or name changes nothing
    meters: dict[str, Meter] = field(default_factory=dict)
    batches: list[Batch] = field(default_factory=list)
    next_batch: float = 0
    # by the ids of the exports
    clips: dict[str, Clip] = field(default_factory=dict)
    # what they have cost, by the names of the accounts at Modal
    clip_meters: dict[str, Meter] = field(default_factory=dict)
    # automatic clips from before that don't get a copy, None while that's off
    clips_since: float | None = None
    clip_pace: float = CLIP_PACE
    # what it has cost to listen to recordings, by the names of the accounts at Modal
    sound_meters: dict[str, Meter] = field(default_factory=dict)
    listened: Listened = field(default_factory=Listened)


@dataclass
class Setup:
    """How it's going with publishing or removing the program."""

    action: str
    started_at: float
    step: str = ""
    finished_at: float | None = None
    problem: Problem | None = None
    message: str = ""


_STATE = TypeAdapter(State)

MAX_BATCHES_KEPT = 20


class _Stopped(Exception):
    """It has to stop what it's doing."""


class ModalRunner:
    """Takes care of the GPUs in the background."""

    def __init__(
        self,
        hub: DeviceHub,
        second_look: SecondLook,
        recognizer: Recognizer,
        plate_recognizer: PlateRecognizer,
        package_recognizer: PackageRecognizer,
        picture_describer: PictureDescriber,
        get_config: Callable[[], FrigateConfig],
        count_looks: Callable[[], float],
    ) -> None:
        """Get ready to start.

        Args:
            hub: Shares out what the cameras need to have looked at
            second_look: Decides which recordings need a second look
            recognizer: Decides who has to be described, to find out who they are
            plate_recognizer: Decides whose license plate has to be read
            package_recognizer: Decides after whose visit to look for packages
            picture_describer: Decides which saved pictures it describes
            get_config: Returns the current config
            count_looks: Tells how many looks per second the cameras need right now,
                whoever does them
        """
        self.hub = hub
        self.second_look = second_look
        # what comes first gets its time first
        self.errands: list[Errand] = [
            DescribePeople(recognizer),
            ReadPlates(plate_recognizer),
            FindPackages(package_recognizer),
            DescribePictures(picture_describer),
        ]
        self.get_config = get_config
        self.count_looks = count_looks
        # tells which models from the library are in use, and in which directories
        self.find_library: Callable[[], dict[str, Path]] = dict
        # guards the state, and the file it's in
        self.lock = Lock()
        self.state = State()
        self.saved_until: dict[str, float] = {}
        # the file is there, but can't be read
        self.is_count_lost = False

        self.wake = Event()
        self.is_closing = False
        self.watched_until = 0.0
        self.is_batch_wanted = False
        # something moves, but the money for when nobody watches is used up for now
        self.is_saving = False
        self.setups: dict[str, Setup] = {}
        self.publishers: dict[str, subprocess.Popen[str]] = {}

        self.phase = Phase.ASLEEP
        self.current: str | None = None
        self.gpu = ""
        self.device: RentedDevice | None = None
        # how it does with the test picture
        self.trial: Trial | None = None
        # since when devices that go first need help, or don't anymore
        self.is_needed = False
        self.changed_at: float | None = None
        self.batch: Batch | None = None
        # the clip that is worked on, and how far it is from 0 to 1
        self.clip: tuple[str, float] | None = None
        self.live_problem: Problem | None = None
        self.failures = 0
        self.paused_until = 0.0
        # by the names of the accounts, while there are others that work
        self.resting: dict[str, Rest] = {}
        # when Modal was last asked about each account, by their names there
        self.asked_at: dict[str, float] = {}
        self.question: Thread | None = None
        self.seen_at = 0.0

    # what others ask for

    def start(self) -> None:
        """Start working in the background."""
        self._load()
        clips.clean_up()
        Thread(target=self._work, name="modal", daemon=True).start()

    def close(self) -> None:
        """Stop working. The GPU falls asleep by itself."""
        self.is_closing = True
        self.wake.set()

        for process in list(self.publishers.values()):
            process.kill()

        with self.lock:
            self._save()

    def note_watching(self) -> None:
        """Take in that somebody is watching right now."""
        if not self.is_watched:
            self.wake.set()

        self.watched_until = time.monotonic() + WATCHED_FOR

    def request_batch(self) -> bool:
        """Go over recordings now instead of later, if that's possible."""
        config = self.get_config()

        if (
            _is_on(config)
            and (_uses_recordings(config) or self._waiting_clips())
            and self._find_account(config, MIN_BATCH_TIME, is_batch=False)
        ):
            self.is_batch_wanted = True
            self.wake.set()

        return self.is_batch_wanted

    def try_out(self) -> None:
        """Let it look at the test picture, as soon as it has nothing else to do."""
        if self.trial is not None and not self.trial.is_over:
            return

        self.trial = Trial(TrialState.WAITING, time.time())
        self.wake.set()

    def request_clip(self, id: str) -> bool:
        """Make a smooth copy of an export as soon as possible.

        Returns:
            Whether that's possible at all
        """
        if not self._can_make_clips(self.get_config()):
            return False

        if clips.get_clip(id) is None or clips.has_copy(id):
            return False

        existing = clips.find_existing(self.state.clips)

        with self.lock:
            self.state.clips = {
                other: clip
                for other, clip in self.state.clips.items()
                if other in existing
            }
            self.state.clips[id] = Clip(time.time(), is_wanted=True)
            self._save()

        self.wake.set()
        return True

    def cancel_clip(self, id: str) -> bool:
        """Do without a smooth copy, unless it's being made already."""
        with self.lock:
            clip = self.state.clips.get(id)

            if (
                clip is None
                or clip.status == ClipStatus.DONE
                or (self.clip and self.clip[0] == id)
            ):
                return False

            # remembered, or an automatic one would be back at once
            clip.status = ClipStatus.DONE
            self._save()
            return True

    def describe_clips(self) -> dict[str, Any]:
        """Tell which exports get smooth copies, and how far they are."""
        with self.lock:
            current = self.clip
            return {
                "available": self._can_make_clips(self.get_config()),
                "clips": {
                    id: {
                        "status": clip.status,
                        "problem": clip.problem,
                        "progress": (
                            round(current[1], 3)
                            if current and current[0] == id
                            else None
                        ),
                    }
                    for id, clip in self.state.clips.items()
                    if clip.status != ClipStatus.DONE
                },
            }

    def set_up(self, name: str) -> bool:
        """Publish the program in an account.

        Args:
            name: What the account is called in the settings

        Returns:
            Whether there is such an account with everything it takes
        """
        return self._start_publisher(name, "publish")

    def remove(self, name: str) -> bool:
        """Remove the program from an account."""
        return self._start_publisher(name, "remove")

    @property
    def is_watched(self) -> bool:
        """Whether somebody has a live view open."""
        return time.monotonic() < self.watched_until

    def describe(self) -> dict[str, Any]:
        """Tell what's going on, and what it costs."""
        config = self.get_config()
        now = time.time()
        price = price_per_second(config.modal.gpu)

        if time.monotonic() > self.seen_at + SEEN_FOR:
            # it may be time to ask how much is left
            self.wake.set()

        self.seen_at = time.monotonic()
        pause = self._batch_pause(config)

        with self.lock:
            accounts = [
                self._describe_account(account, config, price, now)
                for account in config.modal.accounts
            ]
            day = self._get_day(self.state.meters, config, now)
            share = min(self._sum_shares(config, now), day.usable)
            share *= self._share_for_pictures(config)
            batches = [asdict(batch) for batch in reversed(self.state.batches)]

        does_batches = config.modal.smooth_clips or (
            config.modal.recordings and _uses_recordings(config)
        )
        device = self.device
        return {
            "enabled": config.modal.enabled,
            "is_blocked": config.local_mode,
            "is_count_lost": self.is_count_lost,
            "phase": self.phase,
            "account": self.current,
            "gpu": self.gpu or config.modal.gpu,
            "is_watched": self.is_watched,
            "is_saving": self.is_saving,
            "price_per_hour": round(price * 3600, 3),
            # when there's new credit
            "renews_at": month_of(now)[1] * DAY,
            # what all accounts together may cost on one day, and what they have
            "daily_limit": config.modal.daily_limit,
            "spent_today": round(day.spent, 4),
            # what today is enough for, with what is used already
            "seconds_today": round(share / price),
            "batch_pause": round(pause),
            "problem": self.live_problem,
            "paused_until": (
                now + self.paused_until - time.monotonic()
                if self.paused_until > time.monotonic()
                else None
            ),
            "live": device
            and {
                "rate": round(device.looks.eps(), 2),
                "answers": device.answers,
                "misses": device.misses,
                "work_time": round(device.work_time * 1000, 1) or None,
                "answer_time": (
                    None
                    if device.answer_time is None
                    else round(device.answer_time * 1000, 1)
                ),
            },
            "accounts": accounts,
            "batch": self.batch and asdict(self.batch),
            "is_batch_wanted": self.is_batch_wanted,
            "next_batch": (
                self._find_batch_time(config, now)
                if does_batches and _is_on(config)
                else None
            ),
            "batches": batches,
        }

    def _describe_account(
        self,
        account: ModalAccountConfig,
        config: FrigateConfig,
        price: float,
        now: float,
    ) -> dict[str, Any]:
        service = self.state.services.get(account.name)
        workspace = service.workspace if service else ""
        meter = self.state.meters.get(workspace) or Meter()
        limit = self._limit_of(workspace, config) if service else None
        limit = limit or account.monthly_limit
        statement = meter.get_statement(now)
        rest = self.resting.get(account.name)
        setup = self.setups.get(account.name)
        return {
            "name": account.name,
            "enabled": account.enabled,
            "has_login": bool(account.token_id and account.token_secret),
            "workspace": workspace or None,
            "is_ready": _is_published(account, service),
            "is_outdated": bool(
                service and service.url and service.version != _version(config.modal)
            ),
            "limit": limit,
            "spent": round(meter.spent(now), 4),
            "spent_today": round(meter.spent_today(now), 4),
            "seconds_left_today": round(
                self._left(workspace, limit, config, now) / price
            ),
            # when Modal has told what it has cost, and what's more than the credit
            "checked_at": statement and statement.asked_at,
            "billed": round(statement.billed, 2) if statement else 0,
            "problem": rest and rest.problem,
            "setup": setup and asdict(setup),
        }

    # publishing

    def _start_publisher(self, name: str, action: str) -> bool:
        config = self.get_config()
        account = next((a for a in config.modal.accounts if a.name == name), None)

        if (
            config.local_mode
            or account is None
            or not (account.token_id and account.token_secret)
        ):
            return False

        with self.lock:
            setup = self.setups.get(name)

            if setup and setup.finished_at is None:
                return True

            setup = self.setups[name] = Setup(action, time.time())
            service = self.state.services.get(name)
            job = {
                "action": action,
                "token_id": str(account.token_id),
                "token_secret": str(account.token_secret),
                "gpu": config.modal.gpu,
                "region": config.modal.region,
                "is_moved": bool(service and service.region != config.modal.region),
                "key": (
                    {"id": service.key_id, "secret": service.key_secret}
                    if service and service.key_id and service.login == _login(account)
                    else None
                ),
                "models": [
                    *(
                        os.path.join(BROWSER_MODELS_DIR, file)
                        for file in clips.MODEL_FILES
                        if clips.are_models_there()
                    ),
                    *find_people_models(),
                    *find_plate_models(),
                    *find_picture_model(),
                ],
                "library": [
                    {"path": str(directory / name), "name": f"{key}{ending}"}
                    for key, directory in self.find_library().items()
                    for name, ending in (
                        (MODEL_FILE, ".onnx"),
                        (DESCRIPTION_FILE, ".json"),
                    )
                ],
                "sounds": find_sound_model(),
            }

        version = _version(config.modal)
        Thread(
            target=self._publish,
            args=(name, _login(account), version, setup, job),
            name="modal-publisher",
            daemon=True,
        ).start()
        return True

    def _publish(
        self, name: str, login: str, version: str, setup: Setup, job: dict[str, Any]
    ) -> None:
        """Let another process publish or remove the program, and note what it says."""
        try:
            result = self._run_publisher(name, login, setup, job)

            if result is None:
                setup.problem = setup.problem or Problem.FAILED
            elif setup.action == "remove":
                with self.lock:
                    self.state.services.pop(name, None)
                    self._save()
            else:
                with self.lock:
                    service = self.state.services[name]
                    service.url = str(result["url"]).rstrip("/")
                    service.sounds_url = str(result["sounds_url"]).rstrip("/")
                    service.version = version
                    service.region = job["region"]
                    service.library = sorted(
                        file["name"].removesuffix(".onnx")
                        for file in job["library"]
                        if file["name"].endswith(".onnx")
                    )
                    # whoever sets it up knows that it starts to count
                    self.is_count_lost = False
                    self._save()

                self.resting.pop(name, None)
                self.failures = 0
                self.paused_until = 0.0
                self.live_problem = None
        except Exception:
            logger.exception("Can't publish the program for Modal")
            setup.problem = Problem.FAILED
        finally:
            if setup.problem:
                logger.warning(
                    "It didn't work to %s the program at Modal: %s %s",
                    setup.action,
                    setup.problem,
                    setup.message,
                )

            setup.finished_at = time.time()
            self.publishers.pop(f"{name} {setup.action}", None)
            self.wake.set()

    def _run_publisher(
        self,
        name: str,
        login: str,
        setup: Setup,
        job: dict[str, Any],
        timeout: float = PUBLISH_TIMEOUT,
    ) -> dict[str, Any] | None:
        process = subprocess.Popen(
            [sys.executable, "-m", publish.__name__],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        self.publishers[f"{name} {setup.action}"] = process
        timer = Timer(timeout, process.kill)
        timer.start()

        try:
            assert process.stdin and process.stdout
            process.stdin.write(json.dumps(job))
            process.stdin.close()

            for line in process.stdout:
                message = json.loads(line)

                if "done" in message:
                    done: dict[str, Any] = message["done"]
                    return done

                self._hear_publisher(name, login, setup, message)
        finally:
            timer.cancel()
            try:
                process.wait(10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()

        return None

    def _hear_publisher(
        self, name: str, login: str, setup: Setup, message: dict[str, Any]
    ) -> None:
        setup.step = message.get("step", setup.step)

        if "problem" in message:
            setup.problem = Problem(message["problem"])
            setup.message = message["message"]

        if "workspace" in message:
            with self.lock:
                service = self.state.services.get(name)
                workspace = message["workspace"] or name

                if service is None or service.workspace != workspace:
                    service = self.state.services[name] = Service(workspace, login)

                service.login = login
                meter = self.state.meters.setdefault(workspace, Meter())
                meter.add(PUBLISH_COSTS, time.time())
                self._save()

        if "key" in message:
            with self.lock:
                service = self.state.services[name]
                service.key_id = message["key"]["id"]
                service.key_secret = message["key"]["secret"]
                self._save()

        if "balance" in message:
            self._note_balance(self.state.services[name].workspace, message["balance"])

    # converting models from the library

    def find_trouble(self) -> Trouble | None:
        """Tell why no model can be converted right now, None if one can."""
        config = self.get_config()

        if not _is_on(config) or not any(
            self._get_account(account.name, config) for account in config.modal.accounts
        ):
            return Trouble.NO_CONVERTER

        return None if self._find_converter(config) else Trouble.NO_MONEY

    def _find_converter(self, config: FrigateConfig) -> ModalAccountConfig | None:
        """Choose who pays for it, which is who has the most left for today."""
        if self.is_count_lost:
            return None

        now = time.time()
        left = [
            (self._time_left(account, config, False, now), account)
            for account in config.modal.accounts
            if self._get_account(account.name, config)
        ]
        time_left, best = max(left, key=lambda item: item[0], default=(0, None))
        dollars = time_left * price_per_second(config.modal.gpu)
        return best if dollars > CONVERT_COSTS else None

    def convert(
        self, source: Path, results: Path, may_go_on: Callable[[], bool]
    ) -> None:
        """Convert a model from the library at Modal, see ModelLibrary."""
        account = self._find_converter(self.get_config())

        if account is None:
            raise JobError(self.find_trouble() or Trouble.NO_MONEY)

        with self.lock:
            self._meter_of(account).add(CONVERT_COSTS, time.time())
            self._save()

        setup = Setup("convert", time.time())
        key = f"{account.name} {setup.action}"
        is_over = Event()

        def watch() -> None:
            while not is_over.wait(1):
                if (process := self.publishers.get(key)) and not may_go_on():
                    process.kill()

        Thread(target=watch, name="modal-converter", daemon=True).start()
        job = {
            "action": setup.action,
            "token_id": str(account.token_id),
            "token_secret": str(account.token_secret),
            "source": str(source),
            "results": str(results),
        }

        try:
            result = self._run_publisher(account.name, _login(account), setup, job)
        finally:
            is_over.set()
            self.publishers.pop(key, None)

        reason = results / "problem.txt"

        if result is None or reason.exists():
            message = reason.read_text() if reason.exists() else setup.message
            raise JobError(Trouble.CONVERSION, message)

    # what Modal says about the costs

    def _ask_balances(self, config: FrigateConfig) -> None:
        """Ask Modal what the accounts have cost, one after the other, if it's time."""
        if (
            not _is_on(config)
            or self.is_count_lost
            or (self.question and self.question.is_alive())
        ):
            return

        now = time.monotonic()
        interval = ASK_INTERVAL_SEEN if now < self.seen_at + SEEN_FOR else ASK_INTERVAL

        for account in config.modal.accounts:
            if self._get_account(account.name, config) is None:
                continue

            workspace = self.state.services[account.name].workspace
            statement = self._meter_of(account).get_statement(time.time())
            asked_at = self.asked_at.get(workspace)

            if (asked_at is not None and now < asked_at + interval) or (
                asked_at is None
                and statement
                and time.time() < statement.asked_at + interval
            ):
                continue

            self.asked_at[workspace] = now
            self.question = Thread(
                target=self._ask_balance,
                args=(account, workspace),
                name="modal-balance",
                daemon=True,
            )
            self.question.start()
            return

    def _ask_balance(self, account: ModalAccountConfig, workspace: str) -> None:
        setup = Setup("balance", time.time())
        job = {
            "action": setup.action,
            "token_id": str(account.token_id),
            "token_secret": str(account.token_secret),
        }

        try:
            balance = self._run_publisher(
                account.name, _login(account), setup, job, ASK_TIMEOUT
            )

            if balance is None:
                # Frigate goes on with its own count
                logger.debug("Modal doesn't tell what was spent: %s", setup.message)
            else:
                self._note_balance(workspace, balance)
        except Exception:
            logger.exception("Can't ask Modal what was spent")
        finally:
            self.publishers.pop(f"{account.name} {setup.action}", None)
            self.wake.set()

    def _note_balance(self, workspace: str, balance: dict[str, Any]) -> None:
        with self.lock:
            meter = self.state.meters.setdefault(workspace, Meter())
            meter.statement = Statement(
                time.time(), max(0, balance["dollars"]), max(0, balance["billed"])
            )
            self._save()

    # working

    def _work(self) -> None:
        while not self.is_closing:
            try:
                self._ask_balances(self.get_config())
                self._tick()
            except _Stopped:
                pass
            except Refused as e:
                self._fail(Problem.LOGIN if e.is_login else Problem.FAILED, str(e))
            except (NotReady, TimeoutError) as e:
                self._fail(Problem.LATE, str(e))
            except requests.RequestException as e:
                # the whole text would contain the address
                self._fail(Problem.OFFLINE, type(e).__name__)
            except Exception:
                logger.exception("The GPU at Modal can't be used for now")
                self._fail(Problem.FAILED, "")

            if not self.is_batch_wanted:
                self.wake.wait(
                    TICK if self._may_help_live(self.get_config()) else IDLE_TICK
                )
                self.wake.clear()

        self._let_go()

    def _tick(self) -> None:
        """Do whatever has to be done now."""
        config = self.get_config()
        self.is_saving = False

        if not _is_on(config):
            self.is_batch_wanted = False
            self._let_go()

            if self.trial is not None and not self.trial.is_over:
                self.trial.fail(
                    TrialProblem.BLOCKED if config.local_mode else TrialProblem.OFF
                )

            return

        self._note_need()

        if self.trial is not None and not self.trial.is_over:
            self._look_at_test_picture(self.trial, config)

        if self.device is not None:
            self._keep_going(self.device, config)

        if time.monotonic() < self.paused_until and not self.is_batch_wanted:
            return

        self._find_clips(config)
        is_due = self._is_batch_due(config)

        if is_due or self._waiting_clips(only_wanted=True):
            self._run_batches(config, are_recordings_due=is_due)

        if self.device is None and self._is_live_wanted(config):
            self._help_live(config)

    def _may_help_live(self, config: FrigateConfig) -> bool:
        """Whether anybody wants to know at once what happens."""
        return (
            config.modal.live if self.is_watched else config.modal.unwatched
        ) and _is_on(config)

    def _is_live_wanted(self, config: FrigateConfig) -> bool:
        return self._may_help_live(config) and self.is_needed and self.count_looks() > 0

    def _note_need(self) -> None:
        """Find out whether those who go first can do without it."""
        if not self.hub.may_look(DetectionSourceEnum.modal):
            self.is_needed = False
            self.changed_at = None
            return

        if not self.hub.are_devices_first():
            self.is_needed = True
            self.changed_at = None
            return

        now = time.monotonic()
        is_of_use = (
            self.hub.is_wanted
            or not self.hub.can_devices_look()
            or (self.device is not None and self.device.looks.eps() > MIN_NEEDED)
        )

        if is_of_use == self.is_needed:
            self.changed_at = None
        elif self.changed_at is None:
            self.changed_at = now
        elif now - self.changed_at >= (NEED_AFTER if is_of_use else NEED_FOR):
            self.is_needed = is_of_use
            self.changed_at = None

    def _look_at_test_picture(self, trial: Trial, config: FrigateConfig) -> None:
        """Show what it finds, and how quickly."""
        account = self._find_account(config, MIN_LIVE_TIME, is_batch=False)

        if account is None:
            has_account = any(
                self._get_account(account.name, config)
                for account in config.modal.accounts
            )
            trial.fail(TrialProblem.MONEY if has_account else TrialProblem.OFF)
            return

        trial.state = TrialState.STARTING
        labels = load_coco_labels()

        try:
            server = self._wake_up(account, config, lambda: True)
            trial.state = TrialState.LOOKING
            times = []

            # connecting takes a while the first time
            for _ in range(TRIAL_LOOKS):
                self._check(self.get_config())
                self._pay(account)
                start = time.monotonic()
                answer = server.look_at_picture(get_picture(), MIN_SCORE, TRIAL_TIMEOUT)
                times.append(time.monotonic() - start)
        except _Stopped:
            trial.fail(TrialProblem.OFF)
            raise
        except Exception as e:
            problem = find_problem(e)
            logger.warning(
                "The GPU at Modal can't look at the test picture: %s", problem
            )
            trial.fail(TrialProblem(problem.value))
        else:
            trial.found = [
                (labels[label], score, (left, top, right, bottom))
                for label, score, left, top, right, bottom in answer.found or ()
                if label in labels
            ]
            trial.took = round(statistics.median(times[1:]) * 1000, 1)
            trial.state = TrialState.DONE
        finally:
            if self.device is None:
                self.phase = Phase.ASLEEP

            with self.lock:
                self._save()

    def _help_live(self, config: FrigateConfig) -> None:
        """Wake the GPU, and let it take over from the devices of the viewers."""
        # whoever watches in the evening should still find some money
        account = self._find_account(
            config, MIN_LIVE_TIME, is_batch=not self.is_watched
        )

        if account is None or self.hub.loop is None:
            self.is_saving = account is None and not self.is_watched
            return

        server = self._wake_up(
            account,
            config,
            lambda: self._is_live_wanted_still(self.get_config()),
        )
        device = RentedDevice(
            next(self.hub.device_numbers),
            server,
            self.gpu,
            load_coco_labels(),
            lambda: self._pay(account),
            self.state.services[account.name].library,
        )
        # nobody has to find out how quick it is
        device.warm_up()
        self.device = device
        self.hub.loop.call_soon_threadsafe(device.join, self.hub)
        self.failures = 0
        self.live_problem = None

    def _is_live_wanted_still(self, config: FrigateConfig) -> bool:
        self._note_need()
        return self._may_help_live(config) and self.is_needed

    def _keep_going(self, device: RentedDevice, config: FrigateConfig) -> None:
        """Find out whether the GPU can go on with helping."""
        account = self._get_account(self.current, config)

        if device.problem is not None:
            raise device.problem

        if (
            account is None
            # Modal has taken it away, which happens
            or device.is_asleep
            or not self._may_help_live(config)
            or not self.is_needed
            or self._time_left(account, config, is_batch=not self.is_watched) <= 0
            # nothing has moved for a while, so it has fallen asleep
            or not self._is_awake(account)
        ):
            self._let_go()
            return

        # it goes on with the old version until the new one is there
        if self.state.services[account.name].library != device.library:
            self._let_go()
        elif self._lacks_models(account.name):
            self._renew(account, config)

    def _lacks_models(self, name: str) -> bool:
        """Whether an account doesn't have all models from the library that are in use."""
        return not self.find_library().keys() <= set(self.state.services[name].library)

    def _renew(self, account: ModalAccountConfig, config: FrigateConfig) -> None:
        """Publish the program again, unless that has just failed or costs too much."""
        setup = self.setups.get(account.name)
        time_left = self._time_left(account, config, is_batch=False)

        if (
            setup is None or setup.finished_at is None or not setup.problem
        ) and time_left * price_per_second(config.modal.gpu) > PUBLISH_COSTS:
            self.set_up(account.name)

    def _let_go(self) -> None:
        """Do without the GPU, which then falls asleep."""
        device, self.device = self.device, None
        self.phase = Phase.ASLEEP

        if device is not None:
            device.close()

            if self.hub.loop is not None:
                self.hub.loop.call_soon_threadsafe(device.part, self.hub)

        with self.lock:
            self._save()

    def _is_batch_due(self, config: FrigateConfig) -> bool:
        if not _uses_recordings(config) and not self._waiting_clips():
            self.is_batch_wanted = False
            return False

        if self.is_batch_wanted:
            return True

        now = time.time()
        # the clock, the settings, or what's left may have changed
        latest = now + self._batch_pause(config)
        self.state.next_batch = min(self.state.next_batch or latest, latest)
        return (
            (config.modal.recordings or config.modal.smooth_clips)
            and now >= self.state.next_batch
            and (not self.is_watched or now >= self.state.next_batch + MAX_BATCH_DELAY)
        )

    def _batch_pause(self, config: FrigateConfig) -> float:
        """Tell how many seconds there are between batches, as the money allows it."""
        now = time.time()

        with self.lock:
            share = self._share_for_pictures(config) * min(
                self._sum_shares(config, now),
                self._get_day(self.state.meters, config, now).share,
            )

        price = price_per_second(config.modal.gpu)
        return max(config.modal.batch_minutes * 60, batch_pause(price, share))

    def _find_batch_time(self, config: FrigateConfig, now: float) -> float | None:
        """Tell when the next batch can start, if nothing else needs its money."""
        accounts = [
            account
            for account in config.modal.accounts
            if self._get_account(account.name, config)
            and not self._is_resting(account.name)
        ]
        earliest = int(max(self.state.next_batch, now))
        today = earliest // DAY

        def can_pay(time: float) -> bool:
            return any(
                self._time_left(account, config, is_batch=True, now=time)
                >= MIN_BATCH_TIME
                for account in accounts
            )

        for day in range(today, today + MONTH + 1):
            # the money becomes available little by little on each day
            times = range(max(earliest, day * DAY), (day + 1) * DAY)

            if can_pay(times[-1]):
                return times[bisect_left(times, True, key=can_pay)]

        return None

    def _run_batches(self, config: FrigateConfig, are_recordings_due: bool) -> None:
        """Do what can wait, on one account after the other.

        Args:
            config: The current config
            are_recordings_due: Whether it's not only about clips that somebody wants
        """
        is_wanted = self.is_batch_wanted or not are_recordings_due
        self.is_batch_wanted = False
        used: set[str] = set()

        while account := self._find_account(
            config, MIN_BATCH_TIME, is_batch=not is_wanted, without=used
        ):
            if are_recordings_due and not used:
                self.state.next_batch = time.time() + self._batch_pause(config)

            used.add(self.state.services[account.name].workspace)

            try:
                if not self._run_batch(config, account, are_recordings_due, is_wanted):
                    return
            except _Stopped:
                raise
            except Exception as e:
                if not self._rest(find_problem(e), str(e)):
                    raise

    def _run_batch(
        self,
        config: FrigateConfig,
        account: ModalAccountConfig,
        are_recordings_due: bool,
        is_wanted: bool,
    ) -> bool:
        """Work until nothing or no money is left, or somebody watches.

        Args:
            config: The current config
            account: Who pays for it
            are_recordings_due: Whether it's not only about clips that somebody wants
            is_wanted: Whether somebody has asked for it, so that it may use more than
                the share of the day so far

        Returns:
            Whether there's more to do that others could pay for
        """
        # whoever wants a batch right now may still want to watch later
        time_left = self._time_left(account, config, is_batch=False)
        reserve = min(time_left / 2, time_left - 2 * MIN_BATCH_TIME) if is_wanted else 0

        if not is_wanted and self._waiting_clips():
            # automatic clips have a share of their own
            reserve = self._time_for_clips(account, config)

        # it's only worth to wake the GPU if there's something to do
        labels = load_coco_labels()
        first = None
        jobs: dict[str, Job] = {}
        errands = [
            errand for errand in self.errands if time.monotonic() >= errand.paused_until
        ]

        if (
            are_recordings_due
            and (is_wanted or config.modal.recordings)
            and self._time_left(account, config, not is_wanted) - reserve
            >= MIN_BATCH_TIME
        ):
            if config.second_look.enabled:
                first = self.second_look.lend(config, labels.values())

            for errand in errands:
                if job := errand.lend(config, SEARCH_BEFORE):
                    jobs[errand.name] = job

        if first is None and not jobs and self._choose_clip(account, config) is None:
            # there may be clips that are too long for what's left here
            return bool(self._waiting_clips(only_wanted=not config.modal.smooth_clips))

        is_there_more = False
        batch = self.batch = Batch(time.time(), account=account.name)
        spent = self._meter_of(account).spent(time.time())
        lent = set(first.recordings) if first else set()
        was_watched = self.is_watched

        def may_go_on() -> bool:
            # whoever starts to watch gets the GPU to themselves
            return is_wanted or was_watched or not self.is_watched

        def may_send(reserve: float) -> bool:
            config = self.get_config()
            self._check(config)
            return (
                may_go_on()
                and self._time_left(account, config, not is_wanted) - reserve
                > PACKAGE_TIMEOUT
            )

        try:
            server = self._wake_up(account, config, may_go_on)

            if first is not None:
                time_left = self._time_left(account, config, not is_wanted) - reserve
                share = max(0, time_left * SHARE_FOR_ERRANDS) if jobs else 0
                is_there_more = self._send_packages(
                    batch,
                    server,
                    account,
                    first,
                    lent,
                    labels,
                    lambda: may_send(reserve + share),
                )

            self._make_clips(batch, server, account, may_go_on)

            # that includes what was just found in recordings
            due = [errand for errand in errands if errand.name in jobs or batch.found]

            for errand in due:
                others = sum(
                    other.name in jobs for other in due[due.index(errand) + 1 :]
                )
                time_left = self._time_left(account, config, not is_wanted) - reserve
                share = max(0, time_left * others / (others + 1))
                is_there_more |= self._run_errand(
                    errand,
                    batch,
                    server,
                    account,
                    jobs.get(errand.name),
                    labels,
                    lambda: may_send(reserve + share),
                )

            self.failures = 0
            self.resting.pop(account.name, None)
        except _Stopped:
            raise
        except Exception as e:
            batch.problem = find_problem(e)
            raise
        finally:
            self.second_look.take_back(lent)

            for errand in self.errands:
                errand.give_back()

            batch.finished_at = time.time()
            batch.dollars = max(0, self._meter_of(account).spent(time.time()) - spent)
            self.batch = None

            with self.lock:
                self.state.batches = [*self.state.batches, batch][-MAX_BATCHES_KEPT:]
                self._save()

            if self.device is None:
                self.phase = Phase.ASLEEP

        return may_go_on() and (
            is_there_more
            or bool(self._waiting_clips(only_wanted=not config.modal.smooth_clips))
        )

    def _send_packages(
        self,
        batch: Batch,
        server: Server,
        account: ModalAccountConfig,
        first: Package,
        lent: set[str],
        labels: dict[int, str],
        may_send: Callable[[], bool],
    ) -> bool:
        """Let the GPU look at recordings, and save what's new.

        Args:
            batch: Notes how it goes
            server: The program
            account: Who pays for it
            first: The first recordings
            lent: Remembers the ids of all that it gets
            labels: The names of the labels that it knows
            may_send: Whether there's money left, and nothing else is more important

        Returns:
            Whether there are more, but no money
        """
        self.second_look.connect()
        is_there_more = True
        is_proven = False
        compared = recognized = 0
        # nothing is saved before it's clear that the results make sense
        held: list[tuple[Package, Results]] = []
        waiting = [first]

        with ThreadPoolExecutor(PARALLEL_PACKAGES, "modal-batch") as pool:
            running: dict[Future[Results], Package] = {}

            try:
                while True:
                    config = self.get_config()
                    is_free = may_send()

                    while is_free and len(running) < PARALLEL_PACKAGES:
                        package = (
                            waiting.pop()
                            if waiting
                            else self.second_look.lend(config, labels.values())
                        )

                        if package is None:
                            is_free = is_there_more = False
                        elif package.camera not in config.cameras:
                            self.second_look.take_back(package.recordings)
                        elif not self._pay(account):
                            is_free = False
                            self.second_look.take_back(package.recordings)
                        else:
                            lent.update(package.recordings)
                            packed = package.pack(
                                "0",
                                lowest_score(config.cameras[package.camera]),
                                is_anonymous=True,
                            )
                            running[
                                pool.submit(self._look, server, account, packed, labels)
                            ] = package.without_pictures()

                    if not running:
                        break

                    done, _ = wait(running, timeout=5, return_when=FIRST_COMPLETED)

                    for future in done:
                        package = running.pop(future)
                        results = future.result()

                        if len(results) != len(package.pictures):
                            raise Refused("The results don't fit")

                        batch.recordings += len(package.recordings)
                        batch.pictures += len(package.pictures)
                        should, did = self._compare(config, package, results)
                        compared += should
                        recognized += did
                        held.append((package, results))

                    if compared >= MIN_COMPARED:
                        is_proven = recognized >= MIN_RECOGNIZED * compared

                        if not is_proven:
                            raise _Unfit(recognized, compared)

                    if is_proven or len(held) >= MAX_HELD:
                        batch.found += self._save_results(held)
            finally:
                for future in running:
                    future.cancel()

        # there may have been nothing to compare with
        batch.found += self._save_results(held)

        if batch.recordings:
            logger.info(
                "The GPU at Modal has looked at %s recordings again and found %s objects",
                batch.recordings,
                batch.found,
            )

        return is_there_more

    def _look(
        self,
        server: Server,
        account: ModalAccountConfig,
        packed: bytes,
        labels: dict[int, str],
    ) -> Results:
        """Let the GPU look at a package."""
        try:
            found = server.look_at_package(packed, PACKAGE_TIMEOUT).found
        finally:
            # it stays awake from the end on
            self._pay(account)

        return [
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
            for looks in found
        ]

    def _compare(
        self, config: FrigateConfig, package: Package, results: Results
    ) -> tuple[int, int]:
        camera_config = config.cameras.get(package.camera)

        if camera_config is None:
            return 0, 0

        pictures = understand(package, results, camera_config)
        return compare_with_known(package.camera, pictures) if pictures else (0, 0)

    def _save_results(self, held: list[tuple[Package, Results]]) -> int:
        """Save the objects that nobody knew before."""
        config = self.get_config()
        found = 0

        while held:
            package, results = held.pop(0)
            camera_config = config.cameras.get(package.camera)

            if camera_config is None:
                continue

            pictures = understand(package, results, camera_config)

            if pictures:
                found += self.second_look.save(
                    config, package, pictures, worklist.BEST_MODEL
                )
            else:
                # nobody will be able to decode these
                worklist.mark_done(package.recordings, worklist.BEST_MODEL)

        return found

    # people, license plates and packages

    def _run_errand(
        self,
        errand: Errand,
        batch: Batch,
        server: Server,
        account: ModalAccountConfig,
        first: Job | None,
        labels: dict[int, str],
        may_send: Callable[[], bool],
    ) -> bool:
        """Let the GPU look at people or vehicles.

        If that doesn't work, only this has to wait, and nothing else.

        Args:
            errand: What it's about
            batch: Notes how it goes
            server: The program
            account: Who pays for it
            first: The first object, if that's known already
            labels: The names of the labels that it knows
            may_send: Whether there's money left, and nothing else is more important

        Returns:
            Whether there are more, but no money
        """
        try:
            is_there_more = self._send_jobs(
                errand, batch, server, account, first, labels, may_send
            )
        except _Stopped:
            raise
        except Exception as e:
            # the whole text could contain the address
            reason = str(e) if isinstance(e, Refused) else type(e).__name__
            logger.warning(
                "The GPU at Modal can't take care of %s for now: %s",
                errand.name,
                reason,
            )
            errand.paused_until = time.monotonic() + ERRAND_REST
            setattr(batch, f"are_{errand.name}_missing", True)
            is_there_more = False

        if count := getattr(batch, errand.name):
            logger.info("The GPU at Modal has looked at %s %s", count, errand.name)

        return is_there_more

    def _send_jobs(
        self,
        errand: Errand,
        batch: Batch,
        server: Server,
        account: ModalAccountConfig,
        first: Job | None,
        labels: dict[int, str],
        may_send: Callable[[], bool],
    ) -> bool:
        waiting = [first] if first else []
        is_there_more = True
        refused = 0

        def look(job: Job) -> Any:
            try:
                return errand.look(server, job, labels, PACKAGE_TIMEOUT)
            finally:
                # it stays awake from the end on
                self._pay(account)

        with ThreadPoolExecutor(PARALLEL_PACKAGES, f"modal-{errand.name}") as pool:
            running: dict[Future[Any], Job] = {}

            try:
                while True:
                    is_free = may_send()

                    while is_free and len(running) < PARALLEL_PACKAGES:
                        job = (
                            waiting.pop() if waiting else errand.lend(self.get_config())
                        )

                        if job is None:
                            is_free = is_there_more = False
                            continue

                        if not self._pay(account):
                            break

                        running[pool.submit(look, job)] = job

                    if not running:
                        break

                    done, _ = wait(running, timeout=5, return_when=FIRST_COMPLETED)

                    for future in done:
                        job = running.pop(future)

                        try:
                            result = future.result()
                        except Refused as e:
                            refused += 1

                            if e.is_login or refused >= MAX_REFUSED:
                                raise

                            # It has to be because of the pictures. They stay lent, so
                            # that they aren't next again.
                            errand.save(self.get_config(), job, None)
                            continue

                        refused = 0
                        count = getattr(batch, errand.name) + len(job.ids)
                        setattr(batch, errand.name, count)
                        errand.save(self.get_config(), job, result)

                        # otherwise, it would be next again, with the same result
                        if result is not None:
                            errand.give_back(job.ids)
            finally:
                for future in running:
                    future.cancel()

        return is_there_more

    # smooth copies

    def _can_make_clips(self, config: FrigateConfig) -> bool:
        return (
            _is_on(config)
            and clips.are_models_there()
            and any(
                self._get_account(account.name, config)
                for account in config.modal.accounts
            )
        )

    def _waiting_clips(self, only_wanted: bool = False) -> list[tuple[str, Clip]]:
        """What still has to be done: what somebody wants first, then the newest."""
        return sorted(
            (
                (id, clip)
                for id, clip in list(self.state.clips.items())
                if clip.status == ClipStatus.WAITING
                and (clip.is_wanted or not only_wanted)
            ),
            key=lambda item: (not item[1].is_wanted, -item[1].added_at),
        )

    def _find_clips(self, config: FrigateConfig) -> None:
        """Add the clips that rules have saved, and forget those that are gone."""
        since = self.state.clips_since

        if not config.modal.smooth_clips:
            if since is not None:
                with self.lock:
                    self.state.clips_since = None
                    self._save()
            return

        if not self._can_make_clips(config):
            return

        if since is None:
            # there may be thousands from before
            since = time.time()

        found = [id for id in clips.find_automatic(since) if id not in self.state.clips]

        if not found and self.state.clips_since is not None:
            return

        existing = clips.find_existing(self.state.clips)

        with self.lock:
            self.state.clips_since = since
            self.state.clips = {
                id: clip for id, clip in self.state.clips.items() if id in existing
            } | {id: Clip(time.time()) for id in found}
            self._save()

    def _time_for_clips(
        self, account: ModalAccountConfig, config: FrigateConfig
    ) -> float:
        """Tell how many seconds are kept for automatic clips so far today."""
        if not config.modal.smooth_clips:
            return 0

        with self.lock:
            service = self.state.services[account.name]
            clip_meter = self.state.clip_meters.get(service.workspace) or Meter()
            meter = self.state.meters.get(service.workspace) or Meter()
            limit = self._limit_of(service.workspace, config) or 0
            now = time.time()
            part = config.modal.smooth_share / 100
            day = self._get_day(self.state.clip_meters, config, now, part)

        share = meter.share(limit, now) * part
        dollars = max(0, share * (now % DAY / DAY) - clip_meter.spent_today(now))
        return min(dollars, day.left_for_batches(now)) / price_per_second(
            config.modal.gpu
        )

    def _choose_clip(
        self, account: ModalAccountConfig, config: FrigateConfig
    ) -> tuple[str, Clip, Export, float] | None:
        """Find the next clip that there is enough money for.

        Returns:
            Its id, what's known about it, the export and how long it is
        """
        for id, clip in self._waiting_clips():
            if not clip.is_wanted and not config.modal.smooth_clips:
                continue

            export = clips.get_clip(id)

            if export is None or clips.has_copy(id):
                self._finish_clip(id, ClipStatus.DONE)
                continue

            try:
                duration = clips.get_duration(export)
            except Unsuitable as e:
                self._finish_clip(id, ClipStatus.FAILED, e.problem)
                continue

            seconds = CLIP_START + duration * self.state.clip_pace

            # whoever wants one may still want to watch later
            left = (
                self._time_left(account, config, is_batch=False) / 2
                if clip.is_wanted
                else min(
                    self._time_left(account, config, is_batch=True),
                    self._time_for_clips(account, config),
                )
            )

            if seconds <= left:
                return id, clip, export, duration

        return None

    def _finish_clip(
        self, id: str, status: ClipStatus, problem: ClipProblem | None = None
    ) -> None:
        with self.lock:
            if clip := self.state.clips.get(id):
                clip.status = status
                clip.problem = problem
                self._save()

    def _make_clips(
        self,
        batch: Batch,
        server: Server,
        account: ModalAccountConfig,
        may_go_on: Callable[[], bool],
    ) -> None:
        """Make smooth copies as long as there's money and nothing more important."""
        while may_go_on():
            config = self.get_config()
            self._check(config)
            chosen = self._choose_clip(account, config)

            if chosen is None:
                break

            id, clip, export, duration = chosen
            clip.attempts += 1

            if clip.attempts > MAX_CLIP_ATTEMPTS:
                self._finish_clip(id, ClipStatus.FAILED, ClipProblem.FAILED)
                continue

            spent = self._meter_of(account).spent(time.time())
            self.clip = (id, 0.0)

            try:
                self._make_clip(server, account, export, duration)
            except Unsuitable as e:
                self._finish_clip(id, ClipStatus.FAILED, e.problem)
            except UnreadableMovie as e:
                logger.warning("There's no smooth copy of a clip: %s", e)
                self._finish_clip(id, ClipStatus.FAILED, ClipProblem.FAILED)
            else:
                batch.clips += 1
                self._finish_clip(id, ClipStatus.DONE)
            finally:
                self.clip = None

                with self.lock:
                    service = self.state.services.get(account.name)
                    now = time.time()

                    if service:
                        self.state.clip_meters.setdefault(
                            service.workspace, Meter()
                        ).add(max(0, self._meter_of(account).spent(now) - spent), now)

                    self._save()

    def _make_clip(
        self,
        server: Server,
        account: ModalAccountConfig,
        export: Export,
        duration: float,
    ) -> None:
        with Workbench(export) as workbench:
            video = workbench.pack()

            if not self._pay(account, SEND_TIMEOUT):
                raise _Stopped

            started = time.monotonic()
            job = server.start_video(video, SEND_TIMEOUT)
            self._settle(account)
            expected = CLIP_START + duration * self.state.clip_pace
            deadline = started + CLIP_PATIENCE * expected

            while True:
                self._check(self.get_config())

                if not self._pay(account):
                    raise _Stopped

                answer = server.ask_about_video(job)

                if answer.problem == "unusable":
                    raise Unsuitable(ClipProblem.UNUSABLE)
                if answer.problem:
                    raise UnreadableMovie("The program at Modal has failed")
                if answer.progress is None:
                    break
                if time.monotonic() > deadline:
                    raise UnreadableMovie("It takes too long")

                self.clip = (str(export.id), answer.progress)
                time.sleep(CLIP_PAUSE)

            pace = (time.monotonic() - started) / max(1, duration)
            self.state.clip_pace = (self.state.clip_pace + pace) / 2
            self._pay(account, SEND_TIMEOUT)
            copy = server.fetch_video(job, SEND_TIMEOUT)
            self._settle(account)
            workbench.save(copy)

    # listening to recordings, see listening.py

    def may_listen(self, config: FrigateConfig) -> bool:
        """Whether a part of the money is kept for listening to recordings."""
        return (
            _is_on(config)
            and config.modal.sounds
            and get_sound_model() is not None
            and bool(get_cameras_with_sounds(config))
        )

    def _share_for_pictures(self, config: FrigateConfig) -> float:
        return 1 - SHARE_FOR_SOUNDS * self.may_listen(config)

    def find_listener(
        self, config: FrigateConfig, without: Container[str]
    ) -> tuple[ModalAccountConfig, Server] | None:
        """Choose who pays for listening to recordings now.

        Args:
            config: The current config
            without: The names of accounts that don't come into question

        Returns:
            The account, and its machine, which may be asleep. None if there's no money
            for it at the moment
        """
        now = time.time()

        def count_left(account: ModalAccountConfig) -> float:
            with self.lock:
                workspace = self.state.services[account.name].workspace
                return self._left_for_sounds(workspace, config, now)

        account = self._choose_account(
            config,
            count_left,
            LISTENER_TIME * LISTENER_PRICE,
            lambda account: account.name not in without,
        )

        if account is None:
            return None

        service = self.state.services[account.name]
        return account, Server(service.sounds_url, service.key_id, service.key_secret)

    def pay_for_sounds(self, account: ModalAccountConfig, seconds: float) -> bool:
        """Count what listening costs, before that happens.

        Args:
            account: Who pays for it
            seconds: How long it may take

        Returns:
            Whether it may happen
        """
        config = self.get_config()

        with self.lock:
            service = self.state.services.get(account.name)
            now = time.time()

            # there's nothing left for it either if it mustn't listen anymore
            if (
                service is None
                or self._left_for_sounds(service.workspace, config, now) <= 0
            ):
                return False

            meter = self.state.sound_meters.setdefault(service.workspace, Meter())
            dollars = meter.use(LISTENER_PRICE, now, seconds, LISTENER_IDLE_TIME)
            self.state.meters.setdefault(service.workspace, Meter()).add(dollars, now)
            return True

    def settle_sounds(self, account: ModalAccountConfig, seconds: float) -> None:
        """Take back what was counted for the longest time that listening could take."""
        with self.lock:
            service = self.state.services.get(account.name)

            if service and (meter := self.state.sound_meters.get(service.workspace)):
                now = time.time()
                dollars = meter.settle(LISTENER_PRICE, now, seconds, LISTENER_IDLE_TIME)
                self.state.meters[service.workspace].take_back(dollars, now)

    def note_listened(self, recordings: int, sounds: int) -> None:
        """Note how many recordings were listened to, and how much was heard in them."""
        with self.lock:
            listened = self._get_listened(time.time())
            listened.recordings += recordings
            listened.sounds += sounds
            self.state.listened = listened
            self._save()

    def describe_listening(self) -> dict[str, Any]:
        """Tell what came out of it today, and what that has cost."""
        now = time.time()

        with self.lock:
            return {
                "recordings": self._get_listened(now).recordings,
                "sounds": self._get_listened(now).sounds,
                "spent": round(
                    self._get_day(
                        self.state.sound_meters, self.get_config(), now
                    ).spent,
                    4,
                ),
            }

    def _get_listened(self, now: float) -> Listened:
        today = int(now // DAY)
        listened = self.state.listened
        return listened if listened.day == today else Listened(today)

    def _keep_for_sounds(
        self,
        workspace: str,
        limit: float,
        config: FrigateConfig,
        now: float,
        passed: float,
    ) -> tuple[float, float]:
        """Tell how many dollars are kept for listening, without what it has used.

        Args:
            workspace: What the account is called at Modal
            limit: The most that it may cost in a month
            config: The current config
            now: The current time
            passed: How much of the day it's about, from 0 to 1

        Returns:
            Those of the account, and those of all accounts together
        """
        if not self.may_listen(config):
            return 0, 0

        meter = self.state.meters.get(workspace) or Meter()
        used = self.state.sound_meters.get(workspace) or Meter()
        share = SHARE_FOR_SOUNDS * meter.share(limit, now)
        day = self._get_day(self.state.sound_meters, config, now, SHARE_FOR_SOUNDS)
        return (
            max(0, share * passed - used.spent_today(now)),
            max(0, day.share * passed - day.spent),
        )

    def _left_for_sounds(
        self, workspace: str, config: FrigateConfig, now: float
    ) -> float:
        """Tell how many dollars may be spent on listening, as of what's released so far."""
        if self.is_count_lost:
            return 0

        meter = self.state.meters.get(workspace) or Meter()
        limit = self._limit_of(workspace, config) or 0
        day = self._get_day(self.state.meters, config, now)
        return min(
            meter.left(limit, now),
            day.left(),
            *self._keep_for_sounds(workspace, limit, config, now, now % DAY / DAY),
        )

    # the GPU

    def _wake_up(
        self,
        account: ModalAccountConfig,
        config: FrigateConfig,
        may_go_on: Callable[[], bool],
    ) -> Server:
        """Wait until the GPU is awake.

        Args:
            account: Who pays for it
            config: The current config
            may_go_on: Whether somebody still needs it

        Returns:
            The program that runs there
        """
        with self.lock:
            service = self.state.services[account.name]

        server = Server(service.url, service.key_id, service.key_secret)

        if self.phase != Phase.AWAKE or self.current != account.name:
            self.phase = Phase.WAKING

        self.current = account.name
        deadline = time.monotonic() + WAKE_TIMEOUT
        # from now on, it costs something, even if it never answers
        self._pay(account, START_TIME)

        try:
            while True:
                self._check(self.get_config())
                self._pay(account)

                try:
                    self.gpu = _shorten(server.get_ready()) or config.modal.gpu
                    self._pay(account)
                    self.phase = Phase.AWAKE
                    return server
                except NotReady:
                    if time.monotonic() > deadline:
                        raise

                if (
                    not may_go_on()
                    or self._time_left(account, self.get_config(), False) <= 0
                ):
                    raise _Stopped

                self.wake.wait(WAKE_PAUSE)
                self.wake.clear()
        except BaseException:
            self.phase = Phase.ASLEEP
            raise

    def _check(self, config: FrigateConfig) -> None:
        if self.is_closing or not _is_on(config):
            raise _Stopped

    def _fail(self, problem: Problem, message: str) -> None:
        """Leave it alone for a while, or only the account, if there are others."""
        self._let_go()

        if self._rest(problem, message):
            return

        self.is_batch_wanted = False
        self.live_problem = problem
        pause = min(MAX_PAUSE, MIN_PAUSE * 2**self.failures)
        self.failures += 1
        self.paused_until = time.monotonic() + pause
        logger.warning(
            "The GPU at Modal can't be used for %s minutes: %s %s",
            round(pause / 60),
            problem,
            message,
        )

    def _rest(self, problem: Problem, message: str) -> bool:
        """Do without the current account for a while.

        Returns:
            Whether another one can take over
        """
        config = self.get_config()
        now = time.monotonic()
        name = self.current

        if (
            name is None
            or problem not in PROBLEMS_OF_ONE
            or not any(
                account.name != name
                and self._get_account(account.name, config)
                and not self._is_resting(account.name)
                for account in config.modal.accounts
            )
        ):
            return False

        failures = self.resting[name].failures + 1 if name in self.resting else 1
        pause = min(MAX_PAUSE, MIN_PAUSE * 2 ** (failures - 1))
        self.resting[name] = Rest(problem, failures, now + pause)
        logger.warning(
            "The account %s at Modal rests for %s minutes, others take over: %s %s",
            name,
            round(pause / 60),
            problem,
            message,
        )
        return True

    def _is_resting(self, name: str) -> bool:
        rest = self.resting.get(name)
        return rest is not None and time.monotonic() < rest.until

    # the money

    def _pay(self, account: ModalAccountConfig, seconds: float = 0) -> bool:
        """Count what a request costs, before it's made.

        Args:
            account: Whose request it is
            seconds: How long it may take

        Returns:
            Whether it may be made
        """
        config = self.get_config()

        # there mustn't be any contact from now on
        if not _is_on(config):
            return False

        with self.lock:
            service = self.state.services.get(account.name)

            if service is None:
                return False

            now = time.time()
            meter = self.state.meters.setdefault(service.workspace, Meter())
            meter.use(price_per_second(config.modal.gpu), now, seconds)

            if (
                meter.paid_until - self.saved_until.get(service.workspace, 0)
                >= SAVE_INTERVAL
            ):
                self._save()

            limit = self._limit_of(service.workspace, config) or 0
            return self._left(service.workspace, limit, config, now) > 0

    def _meter_of(self, account: ModalAccountConfig) -> Meter:
        service = self.state.services.get(account.name)
        return (
            self.state.meters.get(service.workspace) if service else None
        ) or Meter()

    def _is_awake(self, account: ModalAccountConfig) -> bool:
        return self._meter_of(account).is_awake(time.time())

    def _settle(self, account: ModalAccountConfig) -> None:
        """Take back what was counted for the longest time a request could take."""
        with self.lock:
            price = price_per_second(self.get_config().modal.gpu)
            self._meter_of(account).settle(price, time.time(), SEND_TIMEOUT)

    def _limit_of(self, workspace: str, config: FrigateConfig) -> float | None:
        """Find the limit of an account, which could be in the settings twice."""
        return min(
            (
                account.monthly_limit
                for account in config.modal.accounts
                if (service := self.state.services.get(account.name))
                and service.workspace == workspace
            ),
            default=None,
        )

    def _sum_shares(self, config: FrigateConfig, now: float) -> float:
        """Tell how many dollars are meant for today in all accounts that are ready.

        This needs the lock, as do those below.
        """
        workspaces = {
            self.state.services[account.name].workspace
            for account in config.modal.accounts
            if self._get_account(account.name, config)
        }
        return sum(
            self.state.meters.get(workspace, Meter()).share(
                self._limit_of(workspace, config) or 0, now
            )
            for workspace in workspaces
        )

    def _get_day(
        self,
        meters: dict[str, Meter],
        config: FrigateConfig,
        now: float,
        part: float = 1,
    ) -> Day:
        """Tell what all accounts together may cost today, and what they have so far.

        Args:
            meters: What they were used for
            config: The current config
            now: The current time
            part: How much of the daily limit that may use
        """
        limit = config.modal.daily_limit
        return Day(
            (NO_LIMIT if limit is None else limit) * part,
            # also those that aren't in the settings anymore
            sum(meter.spent_today(now) for meter in meters.values()),
        )

    def _left(
        self,
        workspace: str,
        limit: float,
        config: FrigateConfig,
        now: float,
        is_batch: bool = False,
    ) -> float:
        """Tell how many dollars the GPU of an account may still cost today."""
        meter = self.state.meters.get(workspace) or Meter()
        day = self._get_day(self.state.meters, config, now)
        mine, everybodys = (
            (meter.left_for_batches(limit, now), day.left_for_batches(now))
            if is_batch
            else (meter.left(limit, now), day.left())
        )
        kept, kept_by_all = self._keep_for_sounds(
            workspace, limit, config, now, now % DAY / DAY if is_batch else 1
        )
        return max(0, min(mine - kept, everybodys - kept_by_all))

    def _time_left(
        self,
        account: ModalAccountConfig,
        config: FrigateConfig,
        is_batch: bool,
        now: float | None = None,
    ) -> float:
        """Tell for how many seconds an account can pay today."""
        with self.lock:
            service = self.state.services.get(account.name)

            if service is None or self.is_count_lost:
                return 0

            workspace = service.workspace
            limit = self._limit_of(workspace, config) or 0
            left = self._left(workspace, limit, config, now or time.time(), is_batch)
            return left / price_per_second(config.modal.gpu)

    def _get_account(
        self, name: str | None, config: FrigateConfig
    ) -> ModalAccountConfig | None:
        return next(
            (
                account
                for account in config.modal.accounts
                if account.name == name
                and account.is_usable
                and _is_published(account, self.state.services.get(account.name))
            ),
            None,
        )

    def _find_account(
        self,
        config: FrigateConfig,
        seconds: float,
        is_batch: bool,
        without: Container[str] = (),
    ) -> ModalAccountConfig | None:
        """Choose who pays.

        Args:
            config: The current config
            seconds: How much time there has to be at least
            is_batch: Whether it has to be content with the share of the day so far
            without: What accounts are called at Modal that don't come into question

        Returns:
            The account that is awake already, or else the one with the most money left
            for today, so that all of them last until the end of the month
        """
        # the same for all, or else the last one would always seem to have a bit more
        now = time.time()
        return self._choose_account(
            config,
            lambda account: self._time_left(account, config, is_batch, now),
            seconds,
            lambda account: (
                not self._is_resting(account.name)
                and self.state.services[account.name].workspace not in without
            ),
            self._is_awake,
        )

    def _choose_account(
        self,
        config: FrigateConfig,
        count_left: Callable[[ModalAccountConfig], float],
        least: float,
        is_suitable: Callable[[ModalAccountConfig], bool],
        is_preferred: Callable[[ModalAccountConfig], bool] = lambda account: False,
    ) -> ModalAccountConfig | None:
        """Choose the account with the most left, if its program is up to date.

        Args:
            config: The current config
            count_left: Tells how much an account has left
            least: How much that has to be at least
            is_suitable: Whether an account comes into question
            is_preferred: Whether it comes before others, whatever they have left
        """
        version = _version(config.modal)
        ready = []

        for account in config.modal.accounts:
            if (
                self._get_account(account.name, config) is None
                or not is_suitable(account)
                or (left := count_left(account)) < least
            ):
                continue

            if self.state.services[
                account.name
            ].version != version or self._lacks_models(account.name):
                # there's a new version of Frigate, or something else was chosen
                self._renew(account, config)
                continue

            ready.append((is_preferred(account), left, account))

        best = max(ready, key=lambda item: item[:2], default=None)
        return best and best[2]

    # the file

    def _load(self) -> None:
        try:
            with open(STATE_FILE, "rb") as file:
                self.state = _STATE.validate_json(file.read())
        except FileNotFoundError:
            pass
        except (OSError, ValidationError) as e:
            # never spend anything without knowing what was spent before
            self.is_count_lost = True
            logger.error("Can't read what the GPUs at Modal have cost: %s", type(e))

    def _save(self) -> None:
        """Note everything, with the lock held."""
        if self.is_count_lost:
            return

        if self.state == State() and not os.path.exists(STATE_FILE):
            # there's nothing to note for those who have never used it
            return

        new_file = f"{STATE_FILE}.new"

        # there's a key in it
        with open(
            os.open(new_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb"
        ) as file:
            file.write(_STATE.dump_json(self.state))

        os.replace(new_file, STATE_FILE)
        self.saved_until = {
            workspace: meter.paid_until
            for workspace, meter in self.state.meters.items()
        }


class _Unfit(Exception):
    """The results don't fit to what's known for certain."""

    def __init__(self, recognized: int, compared: int) -> None:
        super().__init__(f"It has recognized {recognized} of {compared} objects")


def _is_on(config: FrigateConfig) -> bool:
    return config.modal.enabled and not config.local_mode


def _uses_recordings(config: FrigateConfig) -> bool:
    """Whether there's any use in going over recordings."""
    return (
        config.second_look.enabled
        or config.people.enabled
        or bool(get_cameras_with_plates(config))
        or bool(get_cameras_with_packages(config))
        or is_picture_search_on(config)
    )


def _is_published(account: ModalAccountConfig, service: Service | None) -> bool:
    """Whether the program was published with the login that's in the settings."""
    return bool(
        service
        and service.url
        and service.key_id
        and account.token_id
        and service.login == _login(account)
    )


def _login(account: ModalAccountConfig) -> str:
    """Tell a login from others, without giving it away."""
    text = f"{account.token_id} {account.token_secret}"
    return hashlib.sha256(text.encode()).hexdigest()


def _version(config: ModalConfig) -> str:
    """Tell what would be published now."""
    content = b"".join(
        file.read_bytes()
        for file in (
            *publish.FILES,
            *publish.LISTENER_FILES,
            publish.HERE / "publish.py",
        )
    )

    if clips.are_models_there():
        # it has the id of the large file
        for name in ("motion.json", "motion_painter.onnx"):
            with open(os.path.join(BROWSER_MODELS_DIR, name), "rb") as file:
                content += file.read()

    for models in (
        get_people_models(),
        get_plate_models(),
        get_picture_model(),
        get_sound_model(),
    ):
        content += str(models and models["id"]).encode()

    text = f"{config.gpu} {config.region} {publish.PYTHON} {publish.SIZES}"
    return hashlib.sha256(content + text.encode()).hexdigest()[:16]


def _shorten(gpu: str) -> str:
    """Leave out what everybody knows."""
    return gpu.removeprefix("NVIDIA ").removeprefix("Tesla ")[:40]


def find_problem(error: Exception) -> Problem:
    match error:
        case _Unfit():
            return Problem.UNFIT
        case Refused():
            return Problem.LOGIN if error.is_login else Problem.FAILED
        case NotReady():
            return Problem.LATE
        case requests.RequestException():
            return Problem.OFFLINE
        case _:
            return Problem.FAILED
