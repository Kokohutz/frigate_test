"""What the GPU at Modal does at the end of a batch, about one tracked object at a time.

It describes people, so that those with a name can be recognized, reads license plates,
and looks for packages that somebody has left or taken. Devices do the same while
somebody watches.
"""

from abc import ABC, abstractmethod
from collections.abc import Collection
from typing import Any, NamedTuple, cast

from frigate.config import FrigateConfig
from frigate.modal_gpu.server import Refused, Server
from frigate.parcels.package import Comparison
from frigate.parcels.recognizer import PackageRecognizer
from frigate.people.package import Portraits
from frigate.people.recognizer import Recognizer
from frigate.people.worklist import LABEL as PERSON
from frigate.plates.recognizer import PlateRecognizer
from frigate.plates.worklist import LABELS as VEHICLES


class Job(NamedTuple):
    """An object that it has to look at."""

    id: str
    package: bytes
    # what one has to know to keep the result
    details: Any = None


class Errand(ABC):
    """A kind of work. Whatever goes wrong with it doesn't keep others from theirs."""

    # how logs and the web app call what it's about
    name: str

    def __init__(
        self, recognizer: Recognizer | PlateRecognizer | PackageRecognizer
    ) -> None:
        """Set up without any work.

        Args:
            recognizer: Decides what comes next, and takes in what came out of it
        """
        self.recognizer = recognizer
        # the ids of those that nobody else gets for now
        self.lent: set[str] = set()
        # until then, it doesn't work
        self.paused_until = 0.0

    def lend(
        self, config: FrigateConfig, max_search: float | None = None
    ) -> Job | None:
        """Get the next one that nobody has looked at yet.

        Args:
            config: The current config
            max_search: How many seconds it may take to find it
        """
        found = self.recognizer.lend(config, max_search)

        if found is None:
            return None

        id, pictures = found
        self.lent.add(id)
        return self.pack(id, pictures)

    def give_back(self, ids: Collection[str] | None = None) -> None:
        """Let others look at some of them, or at all that are left."""
        ids = set(self.lent if ids is None else ids)
        self.recognizer.take_back(ids)
        self.lent -= ids

    @abstractmethod
    def pack(self, id: str, pictures: Any) -> Job:
        """Get the pictures of an object ready for the GPU."""

    @abstractmethod
    def look(
        self, server: Server, job: Job, labels: dict[int, str], timeout: float
    ) -> Any:
        """Let the GPU look at an object.

        Args:
            server: The program
            job: The object
            labels: The names of the labels that the program knows
            timeout: How many seconds it may take

        Returns:
            What it has found out, as save expects it
        """

    @abstractmethod
    def save(self, config: FrigateConfig, job: Job, result: Any) -> None:
        """Keep what was found out, which is None if the program can't stand it."""


class DescribePeople(Errand):
    """Tells what people look like."""

    name = "people"

    def pack(self, id: str, pictures: Portraits) -> Job:
        count = len(pictures.pictures)
        details = (count, pictures.stage, pictures.has_saved)
        return Job(id, pictures.pack("0"), details)

    def look(
        self, server: Server, job: Job, labels: dict[int, str], timeout: float
    ) -> Any:
        [label] = (number for number, name in labels.items() if name == PERSON)
        found = server.look_at_somebody(job.package, label, timeout).found

        if len(found) != job.details[0]:
            raise Refused("The results don't fit")

        return [None if answer is None else answer.unpack() for answer in found]

    def save(self, config: FrigateConfig, job: Job, result: Any) -> None:
        _, stage, has_saved = job.details
        cast(Recognizer, self.recognizer).save(
            config, job.id, [None] if result is None else result, stage, has_saved
        )


class ReadPlates(Errand):
    """Tells what the license plates of vehicles say."""

    name = "plates"

    def pack(self, id: str, pictures: Any) -> Job:
        return Job(id, pictures.pack("0"))

    def look(
        self, server: Server, job: Job, labels: dict[int, str], timeout: float
    ) -> Any:
        numbers = [number for number, name in labels.items() if name in VEHICLES]
        found = server.look_at_vehicle(job.package, numbers, timeout).found
        return None if found is None else found.unpack()

    def save(self, config: FrigateConfig, job: Job, result: Any) -> None:
        # None means that nothing could be decoded
        cast(PlateRecognizer, self.recognizer).save(
            config, job.id, *(result or (None, None))
        )


class FindPackages(Errand):
    """Tells whether somebody has left or taken a package."""

    name = "packages"

    def pack(self, id: str, pictures: Comparison) -> Job:
        return Job(id, pictures.pack("0"))

    def look(
        self, server: Server, job: Job, labels: dict[int, str], timeout: float
    ) -> Any:
        return server.compare(job.package, timeout).found

    def save(self, config: FrigateConfig, job: Job, result: Any) -> None:
        # None means that nothing could be decoded
        cast(PackageRecognizer, self.recognizer).save(config, job.id, result)
