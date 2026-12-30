"""Keeps the models that were downloaded, each in a directory of its own."""

import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from threading import Lock
from typing import Any

from frigate.config.model_library import ID_PATTERN
from frigate.const import MODEL_LIBRARY_DIR
from frigate.model_library.kinds import Spec, to_label

logger = logging.getLogger(__name__)

MODEL_FILE = "model.onnx"
DESCRIPTION_FILE = "model.json"
# directories with work that isn't finished
WORK_PREFIX = ".work-"
MAX_ID_LENGTH = 40


@dataclass
class StoredModel:
    """A model that is ready for use."""

    id: str
    title: str
    # where it's from: a HubName, or "upload"
    source: str
    source_id: str
    url: str | None
    license: str | None
    # which of the files it was, and from which version
    file: str
    revision: str | None
    # whether it had to be converted first
    is_converted: bool
    # changes whenever the file does, or how it's used
    version: str
    size: int
    added_at: float
    # how to use it, see kinds.Spec
    spec: dict[str, Any]


class ModelStore:
    """The directory with the models."""

    def __init__(self, directory: str = MODEL_LIBRARY_DIR) -> None:
        """Set up without reading anything.

        Args:
            directory: Where everything is, which needn't exist yet
        """
        self.directory = Path(directory)
        self.lock = Lock()
        self.models: dict[str, StoredModel] | None = None

    def list(self) -> list[StoredModel]:
        """Return all models, the newest first."""
        return sorted(self._read().values(), key=lambda model: -model.added_at)

    def get(self, id: str) -> StoredModel | None:
        """Return a model, None if there's no such thing."""
        return self._read().get(id)

    def file_of(self, model: StoredModel) -> Path:
        """Tell where the file of a model is."""
        return self.directory / model.id / MODEL_FILE

    def clean_up(self) -> None:
        """Remove what an interrupted download has left behind."""
        for path in self.directory.glob(f"{WORK_PREFIX}*"):
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
            else:
                path.unlink(missing_ok=True)

    @contextmanager
    def workplace(self) -> Iterator[Path]:
        """Provide a directory for work, which is gone afterwards."""
        self.directory.mkdir(parents=True, exist_ok=True)
        path = Path(tempfile.mkdtemp(prefix=WORK_PREFIX, dir=self.directory))

        try:
            yield path
        finally:
            shutil.rmtree(path, ignore_errors=True)

    def add(self, path: Path, spec: Spec, **about: Any) -> StoredModel:
        """Take in a model.

        Args:
            path: The finished file, which is moved
            spec: How to use it
            about: The rest of what is noted, see StoredModel
        """
        description = spec.to_dict()

        with path.open("rb") as content:
            checksum = hashlib.file_digest(content, "sha256")

        checksum.update(json.dumps(description, sort_keys=True).encode())

        with self.lock:
            model = StoredModel(
                id=self._find_id(about["title"]),
                version=checksum.hexdigest()[:12],
                size=path.stat().st_size,
                spec=description,
                **about,
            )
            # it appears at once, with everything that belongs to it
            place = path.parent / "ready"
            place.mkdir()
            path.rename(place / MODEL_FILE)
            (place / DESCRIPTION_FILE).write_text(json.dumps(asdict(model), indent=1))
            # the web server has its own user
            place.chmod(0o755)
            (place / MODEL_FILE).chmod(0o644)
            place.rename(self.directory / model.id)
            self.models = None

        return model

    def remove(self, id: str) -> bool:
        """Delete a model.

        Returns:
            Whether it was there
        """
        if self.get(id) is None:
            return False

        with self.lock:
            shutil.rmtree(self.directory / id, ignore_errors=True)
            self.models = None

        return True

    def _read(self) -> dict[str, StoredModel]:
        with self.lock:
            if self.models is None:
                self.models = {
                    model.id: model
                    for path in self.directory.glob(f"[!.]*/{DESCRIPTION_FILE}")
                    if (model := _read_description(path)) is not None
                }

            return self.models

    def _find_id(self, title: str) -> str:
        """Make up an id that isn't taken yet, which is also the directory's name."""
        name = re.sub(r"[^a-z0-9_-]", "", to_label(title, MAX_ID_LENGTH - 4).lower())
        name = name.lstrip("_-") or "model"

        if not name[0].isalpha():
            name = f"model_{name}"[: MAX_ID_LENGTH - 4]

        id = name
        number = 2

        while (self.directory / id).exists():
            id = f"{name}-{number}"
            number += 1

        return id


def _read_description(path: Path) -> StoredModel | None:
    try:
        content: Mapping[str, Any] = json.loads(path.read_text())
        model = StoredModel(**content)

        if model.id != path.parent.name or not re.fullmatch(ID_PATTERN, model.id):
            raise ValueError("It has the id of another one")

        if not os.path.exists(path.parent / MODEL_FILE):
            raise ValueError("Its file is missing")
    except (OSError, TypeError, ValueError) as e:
        logger.warning("Can't use the model in %s: %s", path.parent, e)
        return None

    return model
