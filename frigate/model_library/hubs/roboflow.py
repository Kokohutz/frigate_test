"""Models from Roboflow Universe.

https://github.com/roboflow/roboflow-python has the addresses. Roboflow only hands out the
files of models to those whose plan includes that, and this leaves that decision to them.
"""

import re
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from frigate.model_library.hubs.base import (
    Format,
    FoundModel,
    Hub,
    HubError,
    HubName,
    ModelDetails,
    ModelFile,
    Problem,
    Progress,
)

API_URL = "https://api.roboflow.com"
SITE_URL = "https://universe.roboflow.com"
PAGE_SIZE = 24
MAX_PAGES = 20
KIND = "object-detection"


class Roboflow(Hub):
    """Has models that somebody has trained for one purpose."""

    name = HubName.ROBOFLOW
    needs_login = True

    def _headers(self) -> dict[str, str]:
        # it wants the key as a part of the address
        return {}

    def _ask(self, address: str, **params: Any) -> Any:
        if not self.login:
            raise HubError(Problem.LOGIN)

        return super()._ask(address, api_key=self.login, **params)

    def search(self, words: str, page: int) -> tuple[list[FoundModel], bool]:
        """Look for models that find objects."""
        answer = self._ask(
            f"{API_URL}/universe/search",
            q=words,
            type=KIND,
            limit=PAGE_SIZE,
            page=page + 1,
        )
        results = answer.get("results") if isinstance(answer, dict) else None

        if not isinstance(results, list):
            raise HubError(Problem.DAMAGED)

        models = [
            model
            for result in results
            if result.get("type") in (KIND, None) and (model := _read_model(result))
        ]
        return models, len(results) >= PAGE_SIZE and page + 1 < MAX_PAGES

    def describe(self, id: str) -> ModelDetails:
        """Find out which trained versions a model has."""
        _check_id(id)
        answer = self._ask(f"{API_URL}/{id}")
        project = answer.get("project") or {}
        labels = project.get("classes")
        model = _read_model({**project, "id": id}) or FoundModel(
            HubName.ROBOFLOW, id, id, id.partition("/")[0], f"{SITE_URL}/{id}"
        )
        files = []

        for version in answer.get("versions") or []:
            # without a model, it's only a collection of pictures
            if not version.get("model"):
                continue

            number = str(version.get("id") or "").rpartition("/")[2]

            if number.isdecimal():
                files.append(ModelFile(number, Format.PYTORCH))

        # the latest one is the best one, usually
        files.sort(key=lambda file: -int(file.name))
        return ModelDetails(
            model, files, [str(label) for label in labels] if labels else []
        )

    def get_file(
        self, details: ModelDetails, file: ModelFile, target: Path, progress: Progress
    ) -> None:
        """Download the weights of a trained version."""
        if not file.name.isdecimal():
            raise HubError(Problem.MISSING)

        answer = self._ask(f"{API_URL}/{details.model.id}/{file.name}/ptFile")
        address = str(answer.get("weightsUrl") or "")

        if urlsplit(address).scheme != "https":
            raise HubError(Problem.REFUSED)

        # the address is signed, so nothing else has to be sent along
        self._save(address, target, progress)


def _check_id(id: str) -> None:
    if not re.fullmatch(r"[\w-]+/[\w-]+", id, re.ASCII):
        raise HubError(Problem.MISSING)


def _read_model(answer: dict[str, Any]) -> FoundModel | None:
    """Read a project, whose address tells its id."""
    url = str(answer.get("url") or "")
    path = urlsplit(url).path.strip("/") if "/" in url else str(answer.get("id") or "")
    id = "/".join(path.split("/")[:2])

    try:
        _check_id(id)
    except HubError:
        return None

    images = answer.get("images")
    license = answer.get("license")
    return FoundModel(
        hub=HubName.ROBOFLOW,
        id=id,
        title=str(answer.get("name") or id),
        author=id.partition("/")[0],
        url=f"{SITE_URL}/{id}",
        license=str(license) if license and isinstance(license, str) else None,
        pictures=images if isinstance(images, int) else None,
        # whether there's really a trained one turns out later
        formats=[Format.PYTORCH],
    )
