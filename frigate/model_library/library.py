"""Downloads models from the internet, converts them if necessary, and lends them out."""

import json
import logging
import shutil
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol

from frigate.browser_detection.hub import LibraryModel
from frigate.config import FrigateConfig
from frigate.model_library.hubs import Hub, HubError, HubName, open_hub
from frigate.model_library.hubs.base import (
    Companions,
    Format,
    ModelDetails,
    ModelFile,
    find_format,
)
from frigate.model_library.kinds import Misfit, Unusable, find_side, understand
from frigate.model_library.onnx_file import BrokenFile, Outline, read_outline
from frigate.model_library.store import MODEL_FILE, ModelStore, StoredModel

logger = logging.getLogger(__name__)

UPLOAD = "upload"
MAX_JOBS_KEPT = 10
# the disk also has the database on it, and maybe the recordings
MIN_FREE_SPACE = 500 * 1024 * 1024


class Step(StrEnum):
    """What a job is busy with."""

    WAIT = "wait"
    DOWNLOAD = "download"
    CONVERT = "convert"
    CHECK = "check"
    DONE = "done"
    FAILED = "failed"


class Trouble(StrEnum):
    """What can go wrong here. There are also those of the sites and of the models."""

    LOCAL_MODE = "local_mode"
    DISK_FULL = "disk_full"
    # it has to be converted, and there's nobody who could
    NO_CONVERTER = "no_converter"
    # there's no money left at Modal for today
    NO_MONEY = "no_money"
    CONVERSION = "conversion"
    CANCELLED = "cancelled"
    UNKNOWN = "unknown"


class JobError(Exception):
    """A job can't go on."""

    def __init__(self, trouble: Trouble, detail: str = "") -> None:
        """Remember what went wrong.

        Args:
            trouble: The kind of problem
            detail: What there is to say about it
        """
        super().__init__(f"{trouble}: {detail}" if detail else str(trouble))
        self.trouble = trouble
        self.detail = detail


@dataclass
class Job:
    """How a model gets here."""

    id: str
    source: str
    source_id: str
    file: str
    title: str
    needs_conversion: bool
    started_at: float
    step: Step = Step.WAIT
    # bytes
    done: int = 0
    total: int | None = None
    # one of Trouble, hubs.Problem or kinds.Misfit
    problem: str | None = None
    detail: str = ""
    # what it's called here in the end
    model: str | None = None
    is_cancelled: bool = field(default=False, repr=False)

    @property
    def is_over(self) -> bool:
        """Whether nothing happens anymore."""
        return self.step in (Step.DONE, Step.FAILED)


class Converter(Protocol):
    """Runs to_onnx.py somewhere else, as that means to run what's in the file."""

    def find_trouble(self) -> Trouble | None:
        """Tell why that isn't possible right now, None if it is."""

    def convert(
        self, source: Path, results: Path, may_go_on: Callable[[], bool]
    ) -> None:
        """Convert what's in a directory.

        Args:
            source: Has the files, and job.json
            results: Where to put model.onnx
            may_go_on: Whether somebody still wants it

        Raises:
            JobError: If that isn't possible
        """


class ModelLibrary:
    """All models that aren't Frigate's own."""

    def __init__(
        self,
        get_config: Callable[[], FrigateConfig],
        converter: Converter,
        store: ModelStore | None = None,
    ) -> None:
        """Get ready.

        Args:
            get_config: Returns the current config
            converter: Turns models that were made with PyTorch into others
            store: Where the models are
        """
        self.get_config = get_config
        self.converter = converter
        self.store = store or ModelStore()
        self.jobs: list[Job] = []
        self.hubs: dict[HubName, tuple[str | None, Hub]] = {}
        # one after the other, as they are large
        self.pool = ThreadPoolExecutor(1, "model-library")
        # what the hub asks for with every picture, and what that was made from
        self.lent: dict[str, list[LibraryModel]] = {}
        self.lent_from: tuple[object, object] | None = None

    def close(self) -> None:
        """Give up on everything that isn't finished."""
        for job in self.jobs:
            job.is_cancelled = True

        self.pool.shutdown(wait=False, cancel_futures=True)

    def open_hub(self, name: HubName) -> Hub:
        """Get ready to talk to a site, with the login from the settings.

        Raises:
            JobError: If nothing may leave this network
        """
        config = self.get_config()

        if config.local_mode:
            raise JobError(Trouble.LOCAL_MODE)

        login = self.login_for(name)
        used, hub = self.hubs.get(name, (None, None))

        # one that is there already may remember what it was asked before
        if hub is None or used != login:
            hub = open_hub(name, login)
            self.hubs[name] = (login, hub)

        return hub

    def login_for(self, name: HubName) -> str | None:
        """Return the token or key for a site."""
        config = self.get_config()
        logins: dict[HubName, Any] = {
            HubName.HUGGING_FACE: config.model_library.huggingface_token,
            HubName.KAGGLE: config.second_look.kaggle.token,
            HubName.ROBOFLOW: config.model_library.roboflow_key,
        }
        return str(logins[name]) if logins[name] else None

    # lending models out

    def models_for(self, camera: str) -> list[LibraryModel]:
        """Tell which models look at a camera, and what for."""
        config = self.get_config()
        models = self.store.list()
        # both are replaced when something changes
        key = (config, self.store.models)

        if self.lent_from is None or any(
            old is not new for old, new in zip(self.lent_from, key)
        ):
            self.lent = {
                str(name): self._find_models(config, name, models)
                for name in config.cameras
            }
            self.lent_from = key

        return self.lent.get(camera, [])

    @staticmethod
    def _find_models(
        config: FrigateConfig, camera: str, models: list[StoredModel]
    ) -> list[LibraryModel]:
        known = set(config.model_for_camera(camera).merged_labelmap.values())
        library = config.model_library
        found = []

        for model in models:
            use = library.models.get(model.id)

            if use is None or not use.is_for(camera):
                continue

            if labels := library.labels_of(model.id, known):
                found.append(
                    LibraryModel(model.id, model.version, use.min_score, labels)
                )

        return found

    def find_used(self) -> dict[str, Path]:
        """Tell which models look at any camera, by their keys, and where they are."""
        return {
            model.key: self.store.directory / model.id
            for camera in self.get_config().cameras
            for model in self.models_for(camera)
        }

    # getting models

    def download(self, hub: HubName, id: str, file: str) -> Job:
        """Get a model from a site, in the background.

        Args:
            hub: Which site
            id: What it's called there
            file: Which of its files
        """
        is_ready = find_format(file.rpartition("::")[2]) == Format.ONNX
        job = self._note(hub, id, file, id.rpartition("/")[2], not is_ready)
        self.pool.submit(self._run, job, lambda place: self._fetch(job, hub, place))
        return job

    def upload(self, path: Path, name: str) -> Job:
        """Take in a file that somebody has uploaded.

        Args:
            path: Where it is, from where it's moved
            name: What it was called
        """
        format = find_format(name)
        job = self._note(UPLOAD, name, name, Path(name).stem, format is not Format.ONNX)
        job.done = job.total = path.stat().st_size
        self.pool.submit(
            self._run, job, lambda place: self._unpack(job, path, format, place)
        )
        return job

    def cancel(self, id: str) -> bool:
        """Stop a job, or forget about one that is over.

        Returns:
            Whether there was one
        """
        job = next((job for job in self.jobs if job.id == id), None)

        if job is None:
            return False

        job.is_cancelled = True

        if job.is_over:
            self.jobs.remove(job)

        return True

    def _note(
        self, source: str, source_id: str, file: str, title: str, needs_conversion: bool
    ) -> Job:
        job = Job(
            uuid.uuid4().hex[:12],
            str(source),
            source_id,
            file,
            title,
            needs_conversion,
            time.time(),
        )
        over = [job for job in self.jobs if job.is_over]

        for old in over[: max(0, len(over) + 1 - MAX_JOBS_KEPT)]:
            self.jobs.remove(old)

        self.jobs.append(job)
        return job

    def _run(self, job: Job, get: Callable[[Path], StoredModel]) -> None:
        """Do a job, whatever comes out of it."""
        try:
            self._check(job)

            with self.store.workplace() as place:
                job.model = get(place).id

            job.step = Step.DONE
            return
        except (HubError, JobError, Unusable) as e:
            job.problem = str(
                e.problem
                if isinstance(e, HubError)
                else e.trouble
                if isinstance(e, JobError)
                else e.reason
            )
            job.detail = e.message if isinstance(e, HubError) else e.detail
        except OSError as e:
            job.problem = str(Trouble.UNKNOWN)
            job.detail = e.strerror or type(e).__name__
        except Exception:
            logger.exception("Can't get the model %s", job.source_id)
            job.problem = str(Trouble.UNKNOWN)

        job.step = Step.FAILED

    def _check(self, job: Job) -> None:
        if job.is_cancelled:
            raise JobError(Trouble.CANCELLED)

        if self.get_config().local_mode and job.source != UPLOAD:
            raise JobError(Trouble.LOCAL_MODE)

    def _fetch(self, job: Job, name: HubName, place: Path) -> StoredModel:
        hub = self.open_hub(name)
        job.step = Step.DOWNLOAD
        details = hub.describe(job.source_id)
        file = next((file for file in details.files if file.name == job.file), None)

        if file is None:
            raise JobError(Trouble.UNKNOWN, "This file doesn't exist anymore")

        job.title = details.model.title
        job.total = file.size
        job.needs_conversion = file.format is not Format.ONNX

        if job.needs_conversion and (trouble := self.converter.find_trouble()):
            raise JobError(trouble)

        self._check_space(file.size or 0)

        def note(done: int, total: int | None) -> None:
            job.done, job.total = done, total
            self._check(job)

        source = place / "source"
        source.mkdir()
        # what it's called there, instead of what the site says
        weights = {
            Format.ONNX: MODEL_FILE,
            Format.PYTORCH: "model.pt",
            Format.TRANSFORMERS: "model.safetensors",
        }[file.format]
        hub.get_file(details, file, source / weights, note)
        companions = hub.get_companions(details, file)

        if details.labels and not companions.names:
            companions.names = details.labels

        return self._finish(job, source, file.format, companions, details, file)

    def _unpack(
        self, job: Job, path: Path, format: Format | None, place: Path
    ) -> StoredModel:
        source = place / "source"
        source.mkdir()

        if format is None:
            path.unlink(missing_ok=True)
            raise JobError(Trouble.UNKNOWN, "This kind of file isn't supported")

        shutil.move(
            path, source / (MODEL_FILE if format == Format.ONNX else "model.pt")
        )

        if job.needs_conversion and (trouble := self.converter.find_trouble()):
            raise JobError(trouble)

        return self._finish(job, source, format, Companions())

    def _finish(
        self,
        job: Job,
        source: Path,
        format: Format,
        companions: Companions,
        details: ModelDetails | None = None,
        file: ModelFile | None = None,
    ) -> StoredModel:
        """Turn what has arrived into a model that's ready for use."""
        self._check(job)
        path = source / MODEL_FILE

        if format is not Format.ONNX:
            job.step = Step.CONVERT
            path = self._convert(job, source, format, companions)

        job.step = Step.CHECK
        spec = understand(
            _read(path),
            companions.config,
            companions.preprocessor,
            companions.names,
        )
        self._check(job)
        return self.store.add(
            path,
            spec,
            title=job.title,
            source=job.source,
            source_id=job.source_id,
            url=details and details.model.url,
            license=details and details.model.license,
            file=job.file,
            revision=details and details.revision,
            is_converted=format is not Format.ONNX,
            added_at=time.time(),
        )

    def _convert(
        self, job: Job, source: Path, format: Format, companions: Companions
    ) -> Path:
        results = source.parent / "results"
        results.mkdir()
        about: dict[str, Any] = {"format": str(format)}

        if format == Format.TRANSFORMERS:
            about["side"] = find_side(companions.preprocessor or {})
            (source / "config.json").write_text(json.dumps(companions.config or {}))

        (source / "job.json").write_text(json.dumps(about))
        self.converter.convert(source, results, lambda: not job.is_cancelled)
        self._check(job)
        path = results / MODEL_FILE

        if not path.exists():
            raise JobError(Trouble.CONVERSION)

        return path

    def _check_space(self, size: int) -> None:
        self.store.directory.mkdir(parents=True, exist_ok=True)

        # the original and the converted one are there at the same time
        if shutil.disk_usage(self.store.directory).free < 2 * size + MIN_FREE_SPACE:
            raise JobError(Trouble.DISK_FULL)

    def describe_jobs(self) -> list[dict[str, Any]]:
        """Tell what's going on, the latest first."""
        return [
            {key: value for key, value in asdict(job).items() if key != "is_cancelled"}
            for job in reversed(self.jobs)
        ]


def _read(path: Path) -> Outline:
    try:
        return read_outline(path)
    except BrokenFile as e:
        raise Unusable(Misfit.BROKEN, str(e)) from None
