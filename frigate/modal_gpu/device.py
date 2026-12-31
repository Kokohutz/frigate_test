"""The GPU at Modal as one of the devices that look at pictures for the cameras."""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Collection
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

import cv2
import numpy as np
import requests

from frigate.browser_detection import looks
from frigate.browser_detection.hub import (
    LOOK_HEADER,
    Answer,
    Device,
    Hello,
    LibraryModel,
)
from frigate.config.browser_detection import DetectionSourceEnum
from frigate.modal_gpu.server import CONNECTIONS, NotReady, Refused, Server

if TYPE_CHECKING:
    from frigate.browser_detection.hub import DeviceHub

logger = logging.getLogger(__name__)

# cameras have given up long before, but the connection may be of use again
TIMEOUT = 2.0
# how many requests may fail in a row
MAX_FAILURES = 5
# how many pictures it takes to find out how quick it is, after the first ones
TRIALS = 5
TRIAL_SIZE = 320


class RentedDevice(Device):
    """Asks the program at Modal instead of a browser."""

    is_rented = True
    source = DetectionSourceEnum.modal
    max_wait = looks.MAX_FAR_WAIT

    def __init__(
        self,
        number: int,
        server: Server,
        gpu: str,
        labels: dict[int, str],
        pay: Callable[[], bool],
        library: Collection[str] = (),
    ) -> None:
        """Get ready.

        Args:
            number: Tells it from other devices
            server: The program, which is awake
            gpu: What kind of GPU it is
            labels: The names of the labels that it knows
            pay: Counts what a request costs, and tells whether it may be made
            library: The models from the library that it has, by their keys
        """
        super().__init__(
            number,
            "",
            Hello(
                type="hello",
                kind="gpu",
                vendor=gpu,
                browser="",
                system="",
                share=1,
                page="",
                library=True,
            ),
        )
        self.server = server
        self.labels = labels
        self.pay = pay
        self.library = library
        self.pool = ThreadPoolExecutor(CONNECTIONS, "modal-live")
        self.sender: asyncio.Task[None] | None = None
        self.is_closed = False
        # there's no GPU anymore
        self.is_asleep = False
        self.failures = 0
        # why it can't be used
        self.problem: Exception | None = None

    def warm_up(self) -> None:
        """Connect, and find out how quick it is."""
        noise = np.random.default_rng(0).integers(0, 256, (20, 20, 3), np.uint8)
        picture = cv2.resize(noise, (TRIAL_SIZE, TRIAL_SIZE))
        jpeg = cv2.imencode(".jpg", picture)[1].tobytes()

        # all of the connections are made at first
        for _ in self.pool.map(self._try, [jpeg] * CONNECTIONS):
            pass

        for _ in range(TRIALS):
            self.answer_times.append(self._try(jpeg))

    def _try(self, jpeg: bytes) -> float:
        start = time.monotonic()
        self.pay()
        self.server.look_at_picture(jpeg, 0.5, 5 * TIMEOUT)
        return time.monotonic() - start

    def join(self, hub: "DeviceHub") -> None:
        """Start to help, in the event loop of the hub."""
        if not self.is_closed:
            self.sender = asyncio.create_task(self.send_questions())
            hub.join(self)

    def part(self, hub: "DeviceHub") -> None:
        """Stop helping, in the event loop of the hub."""
        if self.sender is not None:
            self.sender.cancel()

        hub.part(self)

    def close(self) -> None:
        """Make no more requests."""
        self.is_closed = True
        self.pool.shutdown(wait=False, cancel_futures=True)

    def can_run(self, model: LibraryModel) -> bool:
        """Whether it has a model from the library."""
        return (
            super().can_run(model)
            and model.key in self.library
            and not self.is_closed
            and not self.is_asleep
            and self.problem is None
        )

    @property
    def is_free(self) -> bool:
        """Whether it can be asked right now."""
        return (
            super().is_free
            and not self.is_closed
            and not self.is_asleep
            and self.problem is None
            and len(self.questions) < CONNECTIONS
        )

    async def send_questions(
        self, send: Callable[[bytes | str], Awaitable[None]] | None = None
    ) -> None:
        """Send what it's asked until cancelled, several pictures at once."""
        loop = asyncio.get_running_loop()

        def look(message: bytes) -> None:
            answer = self._look(message)

            if not self.is_closed:
                loop.call_soon_threadsafe(self.answer, answer)

        async def pass_on(message: bytes | str) -> None:
            # text is only for devices that show the live view
            if isinstance(message, bytes) and not self.is_closed:
                self.pool.submit(look, message)

        await super().send_questions(send or pass_on)

    def _look(self, message: bytes) -> Answer:
        """Ask for a look, and wait for the answer."""
        number, _, min_score, name_length = LOOK_HEADER.unpack_from(message)
        start = LOOK_HEADER.size + name_length
        library = message[LOOK_HEADER.size : start].decode() or None
        nothing = Answer(type="found", id=number, took=0, objects=None)

        if self.is_closed or not self.pay():
            return nothing

        try:
            answer = self.server.look_at_picture(
                message[start:], min_score / 255, TIMEOUT, library
            )
        except NotReady:
            self.is_asleep = True
            return nothing
        except (Refused, requests.RequestException) as e:
            if library is not None and isinstance(e, Refused) and not e.is_login:
                # that's about this model, the large one may be fine
                return nothing.model_copy(update={"is_unfit": True})

            self.failures += 1

            if self.failures >= MAX_FAILURES or (isinstance(e, Refused) and e.is_login):
                self.problem = e

            return nothing

        self.failures = 0

        if answer.found is None:
            return nothing

        return Answer(
            type="found",
            id=number,
            took=min(answer.took, 60_000),
            objects=[
                # the hub knows the names of what's from the library
                (name, score, (left, top, right, bottom))
                for label, score, left, top, right, bottom in answer.found
                if (name := self.labels.get(label) if library is None else str(label))
            ][:100],
        )
