"""Models from Hugging Face.

https://huggingface.co/docs/hub/api
"""

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote

from frigate.model_library.hubs.base import (
    MAX_TEXT_SIZE,
    Companions,
    Format,
    FoundModel,
    Hub,
    HubError,
    HubName,
    ModelDetails,
    ModelFile,
    Problem,
    Progress,
    find_format,
    sort_files,
)

SITE_URL = "https://huggingface.co"
PAGE_SIZE = 24
# many don't say what kind they are, so this also asks for those of the usual tools
KINDS = (
    {"pipeline_tag": "object-detection"},
    {"filter": "ultralytics"},
    {"filter": "onnx"},
)
MAX_PER_KIND = 200
# seconds
KEEP_FOR = 600
FIELDS = (
    "author",
    "cardData",
    "downloads",
    "gated",
    "likes",
    "pipeline_tag",
    "siblings",
    "tags",
)

# the ones that to_onnx.py can turn into ONNX
CONVERTIBLE = {
    "conditional_detr",
    "d_fine",
    "detr",
    "rt_detr",
    "rt_detr_v2",
    "table-transformer",
    "yolos",
}
WEIGHTS = "model.safetensors"
# lists of labels, by how likely it is that they are what they look like
NAME_FILES = (
    "classes.txt",
    "class_names.txt",
    "labels.txt",
    "names.txt",
    "obj.names",
    "label_map.json",
    "labels.json",
    "classes.json",
)


class HuggingFace(Hub):
    """The largest site for models. Everything public can be had without an account."""

    name = HubName.HUGGING_FACE

    def __init__(self, login: str | None = None) -> None:
        """Get ready, with the token of an account if there is one."""
        super().__init__(login)
        # what was found, and until when that counts
        self.known: dict[str, tuple[float, list[FoundModel]]] = {}

    def search(self, words: str, page: int) -> tuple[list[FoundModel], bool]:
        """Look for models that find objects."""
        models = self._find_all(words)
        start = PAGE_SIZE * page
        return models[start : start + PAGE_SIZE], len(models) > start + PAGE_SIZE

    def _find_all(self, words: str) -> list[FoundModel]:
        # it wants a break after too many questions, so this asks once for all pages
        now = time.monotonic()
        self.known = {key: value for key, value in self.known.items() if value[0] > now}

        if (known := self.known.get(words)) is not None:
            return known[1]

        with ThreadPoolExecutor(len(KINDS)) as pool:
            answers = list(pool.map(lambda kind: self._find(words, kind), KINDS))

        found = {
            str(model.get("id")): model
            for answer in answers
            for model in answer
            # others say that they do something else
            if model.get("pipeline_tag") in (None, "object-detection")
        }
        models = [_read_model(model) for model in found.values()]
        # those that can't be used are only of interest if there's nothing else
        models.sort(key=lambda m: (not m.formats, -(m.downloads or 0), m.id))
        self.known[words] = (now + KEEP_FOR, models)
        return models

    def _find(self, words: str, kind: dict[str, str]) -> list[dict[str, Any]]:
        answer = self._ask(
            f"{SITE_URL}/api/models",
            search=words,
            sort="downloads",
            limit=MAX_PER_KIND,
            expand=list(FIELDS),
            **kind,
        )

        if not isinstance(answer, list):
            raise HubError(Problem.DAMAGED)

        return answer

    def describe(self, id: str) -> ModelDetails:
        """Find out which files a model has."""
        _check_id(id)
        # with the size and the checksum of each file
        answer = self._ask(f"{SITE_URL}/api/models/{id}", blobs="true")
        model = _read_model(answer)
        files = []
        sizes = {}

        for file in answer.get("siblings") or []:
            name = str(file.get("rfilename"))
            large = file.get("lfs") or {}
            size = large.get("size") or file.get("size")
            sizes[name] = size

            if (format := find_format(name)) is not None:
                files.append(ModelFile(name, format, size, large.get("sha256")))

        kind = (answer.get("config") or {}).get("model_type")

        if WEIGHTS in sizes and "config.json" in sizes and kind in CONVERTIBLE:
            files.append(ModelFile(WEIGHTS, Format.TRANSFORMERS, sizes[WEIGHTS]))

        model.formats = _formats_of(files)
        return ModelDetails(
            model,
            sort_files(files),
            revision=answer.get("sha"),
            names=frozenset(sizes),
        )

    def get_file(
        self, details: ModelDetails, file: ModelFile, target: Path, progress: Progress
    ) -> None:
        """Download a file of a model."""
        self._save(
            self._address_of(details, file.name),
            target,
            progress,
            size=file.size,
            sha256=file.sha256,
        )

    def get_companions(self, details: ModelDetails, file: ModelFile) -> Companions:
        """Download what explains a model, as far as there is something."""
        # it's next to the model, or at the top if the model is in a directory
        places = list(PurePosixPath(file.name).parents)
        config = self._find_json(details, places, "config.json")
        preprocessor = self._find_json(details, places, "preprocessor_config.json")
        names = None

        if not (config or {}).get("id2label"):
            for name in NAME_FILES:
                if names := self._find_names(details, places, name):
                    break

        return Companions(config, preprocessor, names)

    def _find_text(
        self, details: ModelDetails, places: list[PurePosixPath], name: str
    ) -> str | None:
        for place in places:
            # each question counts, and it wants a break after too many
            if str(place / name) not in details.names:
                continue

            address = self._address_of(details, str(place / name))

            try:
                return self._read(address, MAX_TEXT_SIZE).decode()
            except UnicodeDecodeError:
                return None
            except HubError as e:
                if e.problem not in (Problem.MISSING, Problem.TOO_LARGE):
                    raise

        return None

    def _find_json(
        self, details: ModelDetails, places: list[PurePosixPath], name: str
    ) -> dict[str, Any] | None:
        text = self._find_text(details, places, name)

        try:
            content = json.loads(text) if text else None
        except ValueError:
            return None

        return content if isinstance(content, dict) else None

    def _find_names(
        self, details: ModelDetails, places: list[PurePosixPath], name: str
    ) -> list[str] | None:
        text = self._find_text(details, places, name)
        return read_names(text, name) if text else None

    @staticmethod
    def _address_of(details: ModelDetails, name: str) -> str:
        # always the same version, even if somebody changes something meanwhile
        revision = quote(details.revision or "main", safe="")
        return f"{SITE_URL}/{details.model.id}/resolve/{revision}/{quote(name)}"


def read_names(text: str, file_name: str) -> list[str] | None:
    """Read a list of labels.

    Args:
        text: The content of the file
        file_name: What it's called, which tells how to read it
    """
    if not file_name.endswith(".json"):
        lines = [line.strip() for line in text.splitlines()]
        return [line for line in lines if line] or None

    try:
        content = json.loads(text)
    except ValueError:
        return None

    if isinstance(content, dict):
        if all(key.isdecimal() for key in content):
            content = {int(key): name for key, name in content.items()}
        elif all(isinstance(value, int) for value in content.values()):
            content = {number: name for name, number in content.items()}
        else:
            return None

        if sorted(content) != list(range(len(content))):
            return None

        content = [content[number] for number in range(len(content))]

    if not isinstance(content, list) or not all(isinstance(n, str) for n in content):
        return None

    return content or None


def _check_id(id: str) -> None:
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", id, re.ASCII) or ".." in id:
        raise HubError(Problem.MISSING)


def _formats_of(files: list[ModelFile]) -> list[Format]:
    present = {file.format for file in files}
    return [format for format in Format if format in present]


def _read_model(answer: dict[str, Any]) -> FoundModel:
    id = str(answer.get("id"))
    author, _, title = id.rpartition("/")
    card = answer.get("cardData") or {}
    license = card.get("license")
    names = [str(file.get("rfilename")) for file in answer.get("siblings") or []]
    files = [ModelFile(name, format) for name in names if (format := find_format(name))]
    tags = set(answer.get("tags") or [])

    if WEIGHTS in names and tags & CONVERTIBLE:
        files.append(ModelFile(WEIGHTS, Format.TRANSFORMERS))

    if license is None:
        license = next(
            (
                tag.removeprefix("license:")
                for tag in tags
                if tag.startswith("license:")
            ),
            None,
        )

    # "other" stands for one that has a name of its own
    if license == "other":
        license = card.get("license_name") or license

    return FoundModel(
        hub=HubName.HUGGING_FACE,
        id=id,
        title=title,
        author=str(answer.get("author") or author),
        url=f"{SITE_URL}/{id}",
        license=str(license) if license else None,
        downloads=answer.get("downloads"),
        likes=answer.get("likes"),
        formats=_formats_of(files),
    )
