"""Models from Kaggle.

https://github.com/Kaggle/kaggle-cli has the addresses.
"""

import base64
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

from frigate.model_library.hubs.base import (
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

SITE_URL = "https://www.kaggle.com"
API_URL = f"{SITE_URL}/api/v1/models"
PAGE_SIZE = 20
MAX_PAGES = 20
# data for the training can be next to a model
MAX_FILE_PAGES = 5
# of one model, each can have a version for every framework
MAX_VARIATIONS = 12
FRAMEWORKS = ("onnx", "pytorch", "other")


class KaggleModels(Hub):
    """Needs no account for most of them."""

    name = HubName.KAGGLE

    def _headers(self) -> dict[str, str]:
        """Log in with whatever Kaggle has handed out."""
        login = self.login

        if not login:
            return {}

        if login.startswith("{"):
            try:
                file = json.loads(login)
                login = f"{file['username']}:{file['key']}"
            except (KeyError, TypeError, ValueError):
                raise HubError(Problem.LOGIN) from None

        if ":" in login:
            return {
                "Authorization": f"Basic {base64.b64encode(login.encode()).decode()}"
            }

        return {"Authorization": f"Bearer {login}"}

    def search(self, words: str, page: int) -> tuple[list[FoundModel], bool]:
        """Look for models that find objects."""
        token = ""
        answer: dict[str, Any] = {}

        # it doesn't know kinds of models, and tells only where the next page is
        for _ in range(page + 1):
            answer = self._ask(
                f"{API_URL}/list",
                search=f"{words} detection".strip(),
                pageSize=PAGE_SIZE,
                **({"pageToken": token} if token else {}),
            )
            token = _get(answer, "nextPageToken") or ""

            if not token:
                break

        models = [_read_model(model) for model in _get(answer, "models") or []]
        # there's nothing in it that could be of use
        useful = [model for model in models if model.formats]
        return useful, bool(token) and page + 1 < MAX_PAGES

    def describe(self, id: str) -> ModelDetails:
        """Find out which files a model has."""
        if not re.fullmatch(r"[\w-]+/[\w.-]+", id, re.ASCII) or ".." in id:
            raise HubError(Problem.MISSING)

        answer = self._ask(f"{API_URL}/{id}/get")
        model = _read_model(answer)
        files = []

        for variation in _useful_variations(answer)[:MAX_VARIATIONS]:
            address = _find_address(model.id, variation)

            if address is None:
                continue

            for file in self._list_files(address):
                name = str(file.get("name"))

                if (format := find_format(name)) is not None:
                    place = urlsplit(address).path.removeprefix("/api/v1/models/")
                    files.append(ModelFile(f"{place}::{name}", format, _size(file)))

        return ModelDetails(model, sort_files(files))

    def _list_files(self, address: str) -> Iterator[dict[str, Any]]:
        token = ""

        for _ in range(MAX_FILE_PAGES):
            listed = self._ask(
                f"{address}/files",
                pageSize=100,
                **({"pageToken": token} if token else {}),
            )
            yield from _get(listed, "files") or []
            token = _get(listed, "nextPageToken") or ""

            if not token:
                return

    def get_file(
        self, details: ModelDetails, file: ModelFile, target: Path, progress: Progress
    ) -> None:
        """Download a file of a model."""
        place, _, name = file.name.partition("::")

        if not place.startswith(f"{details.model.id}/") or ".." in place:
            raise HubError(Problem.MISSING)

        self._save(
            f"{API_URL}/{quote(place)}/download/{quote(name)}",
            target,
            progress,
            size=file.size,
        )


def _get(answer: Any, name: str) -> Any:
    """Look something up, however the names are written."""
    if not isinstance(answer, dict):
        return None

    snake = re.sub(r"[A-Z]", lambda letter: f"_{letter[0].lower()}", name)
    value = answer.get(name)
    return answer.get(snake) if value is None else value


def _size(file: dict[str, Any]) -> int | None:
    size = _get(file, "size") or _get(file, "totalBytes")
    return int(size) if str(size or "").isdecimal() and int(size) > 0 else None


def _framework(variation: dict[str, Any]) -> str:
    name = str(_get(variation, "framework") or "").lower()
    return re.sub(r"[^a-z0-9]", "", name.removeprefix("model_framework_"))


def _useful_variations(answer: dict[str, Any]) -> list[dict[str, Any]]:
    variations = [
        variation
        for variation in _get(answer, "instances") or []
        if _framework(variation) in FRAMEWORKS
    ]
    return sorted(variations, key=lambda v: FRAMEWORKS.index(_framework(v)))


def _find_address(id: str, variation: dict[str, Any]) -> str | None:
    """Tell where a variation is, from the address that Kaggle has for its download."""
    # which is only there in a list, but not in the details
    framework, slug, version = (
        str(_get(variation, name) or "")
        for name in ("framework", "slug", "versionNumber")
    )

    if (
        re.fullmatch(r"\w+", framework, re.ASCII)
        and re.fullmatch(r"[\w.-]+", slug, re.ASCII)
        and ".." not in slug
        and version.isdecimal()
    ):
        return f"{API_URL}/{id}/{framework}/{slug}/{version}"

    address = str(_get(variation, "downloadUrl") or "")
    path = urlsplit(address).path.rstrip("/")
    match = re.fullmatch(r"/api/v1/models/([\w./-]+)/download", path, re.ASCII)
    return f"{API_URL}/{match[1]}" if match and ".." not in path else None


def _read_model(answer: dict[str, Any]) -> FoundModel:
    id = str(answer.get("ref") or "").strip("/")
    variations = _useful_variations(answer)
    license = next((name for v in variations if (name := _get(v, "licenseName"))), None)
    formats = []

    for variation in variations:
        format = find_format({"onnx": "m.onnx"}.get(_framework(variation), "m.pt"))

        if format is not None and format not in formats:
            formats.append(format)

    return FoundModel(
        hub=HubName.KAGGLE,
        id=id,
        title=str(answer.get("title") or id),
        author=str(answer.get("author") or id.partition("/")[0]),
        url=f"{SITE_URL}/models/{quote(id)}",
        license=str(license) if license else None,
        likes=_get(answer, "voteCount"),
        formats=formats,
    )
