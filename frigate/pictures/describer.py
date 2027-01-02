"""Lets others tell what pictures show, so that somebody can search for it by words."""

import json
import logging
import struct
import time
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from enum import StrEnum
from typing import Any, NamedTuple

from frigate.config import FrigateConfig
from frigate.models import Event
from frigate.pictures import looks, store, worklist
from frigate.pictures.model import get_picture_model
from frigate.pictures.words import get_word_model
from frigate.util.desk import Desk
from frigate.util.file import get_event_thumbnail_bytes

logger = logging.getLogger(__name__)

# seconds after which a device that has said nothing has probably left
MAX_TIME = 120.0
# it takes a break of so many seconds at most between two packages
MAX_BREAK = 30.0
# It takes a device without a GPU about a second to look at so many pictures
COUNT = 8
# the GPU at Modal gets more at once
COUNT_LENT = 32
# counting takes a while if there are many
COUNT_AGE = 20.0
# larger ones aren't saved by Frigate
MAX_BYTES = 1024 * 1024


class Reason(StrEnum):
    """Why somebody gets nothing to do."""

    OFF = "off"
    DONE = "done"


class Pictures(NamedTuple):
    """Small pictures of tracked objects, as they were saved."""

    ids: list[str]
    # WebP or JPEG, which any browser can open
    pictures: list[bytes]

    def pack(self, id: str) -> bytes:
        """Put everything together for somebody who looks at them.

        Args:
            id: What this package is called in the answer

        Returns:
            The length of the header, the header as JSON, and then all pictures
        """
        header = json.dumps(
            {"id": id, "pictures": [len(picture) for picture in self.pictures]},
            separators=(",", ":"),
        ).encode()
        return b"".join((struct.pack("<I", len(header)), header, *self.pictures))


class PictureDescriber:
    """Keeps track of who looks at which pictures, and keeps what comes out of it."""

    def __init__(self, announce: Callable[[list[str]], None]) -> None:
        """Set up without any work.

        Args:
            announce: Lets others know of which tracked objects it's known now what they
                look like
        """
        self.announce = announce
        self.desk: Desk[list[str]] = Desk(MAX_TIME, MAX_BREAK)
        self.waiting = 0
        self.done = 0
        self.counted_at = 0.0

    def hand_out(self, config: FrigateConfig, worker_id: str) -> bytes | Reason:
        """Give somebody pictures.

        Args:
            config: The whole config
            worker_id: Who wants to look at them

        Returns:
            Packed Pictures, or why there's nothing to do
        """
        # somebody who asks again has given up on the ones before
        self.desk.give_up(worker_id)
        model = get_picture_model()

        if not is_on(config) or model is None:
            self.desk.let_go(worker_id)
            return Reason.OFF

        with self._find(config, model["kind"], COUNT) as found:
            if found is None:
                # it asks again soon, so it's still there
                self.desk.note_helper(worker_id)
                return Reason.DONE

            return found.pack(self.desk.give(worker_id, found.ids, found.ids))

    def let_go(self, worker_id: str) -> None:
        """Let others do what a device has got, because it has stopped doing that."""
        self.desk.let_go(worker_id)

    def take_in(
        self, worker_id: str, id: str, kind: str, meanings: Sequence[bytes | None]
    ) -> bool:
        """Keep what a device has found out.

        Args:
            worker_id: Who has looked at the pictures
            id: The package that it was about
            kind: The model that has looked at them
            meanings: The numbers of each picture, or None if it can't be opened

        Returns:
            Whether it was asked to do that
        """
        model = get_picture_model()

        if model is None or model["kind"] != kind:
            return False

        ids = self.desk.take(worker_id, id, lambda ids: len(ids) == len(meanings))

        if ids is None:
            return False

        self.save(ids, meanings)
        return True

    def lend(self, config: FrigateConfig) -> Pictures | None:
        """Give away pictures until they're taken back, or None if there are none."""
        model = get_picture_model()

        if not is_on(config) or model is None:
            return None

        with self._find(config, model["kind"], COUNT_LENT) as found:
            if found is not None:
                self.desk.lend(found.ids)

            return found

    def take_back(self, ids: Collection[str]) -> None:
        """Let others look at those that were given away."""
        self.desk.take_back(ids)

    def save(self, ids: Sequence[str], meanings: Sequence[bytes | None]) -> None:
        """Keep what somebody has found out.

        Args:
            ids: The tracked objects
            meanings: The numbers of their pictures, or None if one can't be opened
        """
        model = get_picture_model()

        if model is not None:
            found = dict(zip(ids, meanings, strict=True))
            store.keep_meanings(model["kind"], found)
            self.counted_at = 0.0

            if changed := _tell_looks(found):
                self.announce(changed)

    @contextmanager
    def _find(
        self, config: FrigateConfig, kind: str, count: int
    ) -> Iterator[Pictures | None]:
        """Choose tracked objects, and read their pictures. Others don't get them."""
        cameras = list(config.cameras)

        while True:
            with self.desk.choose(
                lambda busy: worklist.choose(cameras, kind, busy, count)
            ) as events:
                if not events:
                    yield None
                    return

                pictures = {str(event.id): _read(event) for event in events}
                # otherwise, they would be the next ones again
                store.keep_meanings(
                    kind, {id: None for id, data in pictures.items() if data is None}
                )
                readable = {id: data for id, data in pictures.items() if data}

                if readable:
                    yield Pictures(list(readable), list(readable.values()))
                    return

    def describe(self, config: FrigateConfig) -> dict[str, Any]:
        """Tell how far it has got.

        Returns:
            Whether it's on, how many pictures can be found and how many still wait, and
            who looks at them at the moment
        """
        model = get_picture_model()
        now = time.time()

        if now - self.counted_at > COUNT_AGE:
            cameras = list(config.cameras)
            is_wanted = is_on(config) and model is not None
            kind = model["kind"] if model else ""
            self.waiting = worklist.count_waiting(cameras, kind) if is_wanted else 0
            self.done = worklist.count_done(cameras, kind) if is_wanted else 0
            self.counted_at = now

        return {
            "enabled": is_on(config),
            "available": get_word_model() is not None,
            "waiting": self.waiting,
            "done": self.done,
            "active": self.desk.get_helpers(),
            "lent": len(self.desk.lent),
        }

    def get_helpers(self) -> list[str]:
        """Get the devices that look at pictures at the moment."""
        return self.desk.get_helpers()


def is_on(config: FrigateConfig) -> bool:
    """Whether somebody wants to search by words."""
    return config.picture_search.enabled


def _tell_looks(meanings: Mapping[str, bytes | None]) -> list[str]:
    """Write down the looks of vehicles and animals, and get those that have some."""
    changed = []

    for event in Event.select().where(Event.id << list(meanings)):
        numbers = meanings[event.id]

        if numbers is None or not looks.groups_for(event.label):
            continue

        if found := looks.tell(event.label, numbers, _read(event)):
            Event.update(data=Event.data.update({"looks": found})).where(
                Event.id == event.id
            ).execute()
            changed.append(event.id)

    return changed


def _read(event: Event) -> bytes | None:
    """Get the small picture of a tracked object, or None if there's none."""
    picture = get_event_thumbnail_bytes(event)
    return picture if picture and len(picture) <= MAX_BYTES else None
