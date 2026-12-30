"""What all sites with models have in common."""

import hashlib
import json
import re
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlsplit

import requests

# seconds to connect, and to wait for more
TIMEOUT = (10, 30)
FILE_TIMEOUT = (10, 60)
MAX_FILE_SIZE = 600 * 1024 * 1024
# descriptions and lists of labels
MAX_TEXT_SIZE = 2 * 1024 * 1024
CHUNK = 256 * 1024
MAX_MESSAGE_LENGTH = 300

# smaller versions that calculate with whole numbers, which browsers can't do on GPUs,
# or that take pictures in another form
REDUCED = re.compile(
    r"(int8|uint8|quant|bnb4|q4|q8|fp16|f16|half|qdq|_float16)", re.IGNORECASE
)


class HubName(StrEnum):
    HUGGING_FACE = "huggingface"
    KAGGLE = "kaggle"
    ROBOFLOW = "roboflow"


class Problem(StrEnum):
    """What can go wrong with a site, each with another way out."""

    # it can't be reached
    OFFLINE = "offline"
    # it wants to know who's asking
    LOGIN = "login"
    # it doesn't hand this out to this account
    REFUSED = "refused"
    # there's no such thing, or not anymore
    MISSING = "missing"
    # too many questions in a short time
    BUSY = "busy"
    TOO_LARGE = "too_large"
    # something else arrived than was announced
    DAMAGED = "damaged"


class HubError(Exception):
    """A site can't or doesn't want to help."""

    def __init__(self, problem: Problem, message: str = "") -> None:
        """Remember what went wrong.

        Args:
            problem: The kind of problem
            message: What the site says about it
        """
        super().__init__(f"{problem}: {message}" if message else str(problem))
        self.problem = problem
        self.message = message[:MAX_MESSAGE_LENGTH]


class Format(StrEnum):
    """What it takes to use a file."""

    # nothing
    ONNX = "onnx"
    # from a program called Ultralytics, or anything else that was made with PyTorch
    PYTORCH = "pytorch"
    # a whole repository that Transformers can load
    TRANSFORMERS = "transformers"


@dataclass
class ModelFile:
    """A file with a model."""

    name: str
    format: Format
    size: int | None = None
    # to make sure that the right thing arrives, if the site tells
    sha256: str | None = None


@dataclass
class FoundModel:
    """A model as it appears in a search."""

    hub: HubName
    id: str
    title: str
    author: str
    # where to read more about it
    url: str
    license: str | None = None
    downloads: int | None = None
    likes: int | None = None
    # what is known without a look at the files
    formats: list[Format] = field(default_factory=list)
    # how many pictures it has learned from
    pictures: int | None = None


@dataclass
class ModelDetails:
    """What there is to know before a download."""

    model: FoundModel
    files: list[ModelFile] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)
    # the version that all of it is from
    revision: str | None = None
    # everything else that's there, as far as it's known
    names: frozenset[str] = frozenset()


@dataclass
class Companions:
    """Files that explain a model."""

    config: dict[str, Any] | None = None
    preprocessor: dict[str, Any] | None = None
    names: list[str] | None = None


# gets how many bytes there are so far, and how many there will be if that's known. It
# may raise an exception to give up
Progress = Callable[[int, int | None], None]


class Hub(ABC):
    """A site that has models."""

    name: HubName
    # whether it only answers to those with an account
    needs_login = False

    def __init__(self, login: str | None = None) -> None:
        """Get ready.

        Args:
            login: The token or key, which is only sent to this site
        """
        self.login = (login or "").strip() or None

        # anything else can't be sent as a header
        if self.login and not re.fullmatch(r"[\x20-\x7e]+", self.login):
            raise HubError(Problem.LOGIN)

    @abstractmethod
    def search(self, words: str, page: int) -> tuple[list[FoundModel], bool]:
        """Look for models that find objects.

        Args:
            words: What the user has typed
            page: Starts with 0

        Returns:
            The models, and whether there are more
        """

    @abstractmethod
    def describe(self, id: str) -> ModelDetails:
        """Find out which files a model has."""

    @abstractmethod
    def get_file(
        self, details: ModelDetails, file: ModelFile, target: Path, progress: Progress
    ) -> None:
        """Download a file of a model."""

    def get_companions(self, details: ModelDetails, file: ModelFile) -> Companions:
        """Download what explains a model, as far as there is something."""
        return Companions()

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.login}"} if self.login else {}

    def _ask(self, address: str, **params: Any) -> Any:
        """Ask for something that fits into JSON."""
        content = self._read(address, MAX_TEXT_SIZE * 4, **params)

        try:
            return json.loads(content)
        except ValueError:
            raise HubError(Problem.DAMAGED, "It has sent something else") from None

    def _read(self, address: str, max_size: int, **params: Any) -> bytes:
        content = bytearray()

        for chunk in self._stream(address, TIMEOUT, max_size, params=params)[1]:
            content += chunk

        return bytes(content)

    def _save(
        self,
        address: str,
        target: Path,
        progress: Progress,
        size: int | None = None,
        sha256: str | None = None,
        **options: Any,
    ) -> None:
        """Download a file, and make sure that it's the right one.

        Args:
            address: Where it is
            target: Where to put it
            progress: Hears how far it is
            size: How many bytes it should have
            sha256: What its checksum should be
        """
        announced, chunks = self._stream(
            address, FILE_TIMEOUT, MAX_FILE_SIZE, **options
        )
        total = size or announced
        checksum = hashlib.sha256()
        done = 0

        with target.open("wb") as file:
            for chunk in chunks:
                file.write(chunk)
                checksum.update(chunk)
                done += len(chunk)
                progress(done, total)

        if (size and done != size) or (
            sha256 and checksum.hexdigest() != sha256.lower()
        ):
            raise HubError(Problem.DAMAGED, "The file isn't complete")

    def _stream(
        self,
        address: str,
        timeout: tuple[int, int],
        max_size: int,
        **options: Any,
    ) -> tuple[int | None, "_Chunks"]:
        """Open an address.

        Returns:
            How many bytes there are, if that's known, and the bytes
        """
        options.setdefault("headers", self._headers())

        try:
            response = requests.get(address, stream=True, timeout=timeout, **options)
        except requests.RequestException as e:
            # its message could contain a key
            reason = "No answer" if isinstance(e, requests.Timeout) else ""
            raise HubError(Problem.OFFLINE, reason) from None

        if urlsplit(response.url).scheme != urlsplit(address).scheme:
            response.close()
            raise HubError(Problem.REFUSED, "It has led to an unsafe address")

        if response.status_code != 200:
            error = _explain(response)
            response.close()
            raise error

        length = response.headers.get("content-length", "")
        # what is counted is what arrives after unpacking
        is_packed = "content-encoding" in response.headers
        size = int(length) if length.isdecimal() and not is_packed else None

        if size is not None and size > max_size:
            response.close()
            raise HubError(Problem.TOO_LARGE)

        return size, _Chunks(response, max_size)


class _Chunks:
    """The content of an answer, which mustn't be too large."""

    def __init__(self, response: requests.Response, max_size: int) -> None:
        self.response = response
        self.left = max_size

    def __iter__(self) -> "_Chunks":
        self.iterator = self.response.iter_content(CHUNK)
        return self

    def __next__(self) -> bytes:
        try:
            chunk: bytes = next(self.iterator)
        except StopIteration:
            self.response.close()
            raise
        except requests.RequestException:
            raise HubError(Problem.OFFLINE, "The connection broke off") from None

        self.left -= len(chunk)

        if self.left < 0:
            self.response.close()
            raise HubError(Problem.TOO_LARGE)

        return chunk


def _explain(response: requests.Response) -> HubError:
    """Find out why a site doesn't answer as it should."""
    status = response.status_code
    message = ""

    try:
        answer = response.json()
        text = answer.get("message") or answer.get("error") or ""
        # some put it one level deeper
        message = str(text.get("message") if isinstance(text, dict) else text)
    except (AttributeError, ValueError, requests.RequestException):
        pass

    problems = {
        401: Problem.LOGIN,
        402: Problem.REFUSED,
        403: Problem.REFUSED,
        404: Problem.MISSING,
        429: Problem.BUSY,
    }

    if status >= 500:
        return HubError(Problem.OFFLINE, f"Error {status}")

    return HubError(problems.get(status, Problem.REFUSED), message or f"Error {status}")


def find_format(name: str) -> Format | None:
    """Tell what a file is from its name, None if it's of no use."""
    path = PurePosixPath(name)
    ending = path.suffix.lower()

    if ending == ".onnx" and not REDUCED.search(path.stem):
        return Format.ONNX

    # what's needed to go on with the training is of no use here
    if ending in (".pt", ".pth") and not re.search(
        r"optimizer|scheduler|rng|training", path.stem, re.IGNORECASE
    ):
        return Format.PYTORCH

    return None


def sort_files(files: list[ModelFile]) -> list[ModelFile]:
    """Put first what is the easiest to use, the best, and the lightest."""
    order = list(Format)

    def rank(file: ModelFile) -> tuple[int, bool, int, str]:
        # next to the best there's often the last one of the training
        is_last = PurePosixPath(file.name.rpartition("::")[2]).stem.lower() == "last"
        return order.index(file.format), is_last, file.size or 0, file.name

    return sorted(files, key=rank)
