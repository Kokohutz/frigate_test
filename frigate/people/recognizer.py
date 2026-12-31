"""Lets others describe people, and finds out who they are."""

import logging
import random
import string
import threading
import time
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, NamedTuple, cast

from frigate.config import FrigateConfig
from frigate.models import Event, KnownName
from frigate.names import changes
from frigate.names.kinds import PEOPLE, kind_of
from frigate.people import matching, store, worklist
from frigate.people.matching import Acquaintances, By, Description, Guess
from frigate.people.models import get_people_models
from frigate.people.package import Portraits, pack_somebody
from frigate.people.store import Stage
from frigate.second_look.time_shift import TimeShifts

logger = logging.getLogger(__name__)

# seconds after which a device that has said nothing has probably left
MAX_TIME = 300.0

# seconds that somebody waits at most, while there are only people of whom there's no
# picture left
MAX_SEARCH = 2.0

# those without a name that are compared with each other, and with somebody new
MAX_COMPARED = 5000
MAX_GROUPED = 1000

# counting takes a while if there are many
PROGRESS_AGE = 20.0

# what a device has seen live comes this many seconds after somebody has left at most
MAX_LATE = 15.0

# what decoders call the kinds of video
ANY_CODEC = ("avc1", "hvc1")


class Reason(StrEnum):
    """Why somebody gets nothing to do."""

    OFF = "off"
    DONE = "done"
    # nobody was found yet, but there are more to look at
    LATER = "later"


class Changed(NamedTuple):
    """Somebody who has got or lost a name by themselves."""

    event: Event
    name: str | None
    score: float | None


@dataclass
class _Job:
    """Somebody whom a device describes at the moment."""

    worker: str
    event: str
    # what's done after that
    stage: Stage
    until: float


@dataclass
class _Summary:
    made_at: float
    progress: worklist.Progress


class Recognizer:
    """Knows what people look like, and keeps track of who describes whom."""

    def __init__(
        self, time_shifts: TimeShifts, announce: Callable[[Changed], None]
    ) -> None:
        """Set up without any work.

        Args:
            time_shifts: How far the time of recordings is from that of detection
            announce: Called for everybody who has got or lost a name
        """
        self.time_shifts = time_shifts
        self.announce = announce
        self.lock = threading.Lock()
        # two devices may have recognized the same person at the same moment
        self.name_lock = threading.Lock()
        self.jobs: dict[str, _Job] = {}
        # those that are given away for longer
        self.lent: set[str] = set()
        self.summary: _Summary | None = None

    def hand_out(
        self, config: FrigateConfig, worker_id: str, codecs: Collection[str]
    ) -> bytes | Reason:
        """Give somebody pictures of a person to describe.

        Args:
            config: The whole config
            worker_id: Who wants to do it, for one person at a time
            codecs: The kinds of video that it can decode, "avc1" and "hvc1"

        Returns:
            Packed Portraits, or why there's nothing to do
        """
        models = get_people_models()

        if not config.people.enabled or models is None:
            return Reason.OFF

        with self.lock:
            # somebody who asks again has given up on the one before
            self.jobs = {
                id: job for id, job in self._active_jobs() if job.worker != worker_id
            }

        found = self._find(config, models["kind"], codecs)

        if isinstance(found, Reason):
            return found

        event, portraits = found
        id = "".join(random.choices(string.ascii_lowercase + string.digits, k=12))

        with self.lock:
            self.jobs[id] = _Job(
                worker_id, str(event.id), portraits.stage, time.time() + MAX_TIME
            )
            self.lent.discard(str(event.id))

        return portraits.pack(id)

    def lend(self, config: FrigateConfig) -> tuple[str, Portraits] | None:
        """Give away somebody for longer.

        Returns:
            The id of their tracked object and pictures of them, or None if nobody's left
        """
        models = get_people_models()

        if not config.people.enabled or models is None:
            return None

        found = self._find(config, models["kind"], ANY_CODEC)
        return None if isinstance(found, Reason) else (str(found[0].id), found[1])

    def take_back(self, events: Collection[str]) -> None:
        """Let others describe those that were given away."""
        with self.lock:
            self.lent.difference_update(events)

    def _find(
        self, config: FrigateConfig, models: str, codecs: Collection[str]
    ) -> tuple[Event, Portraits] | Reason:
        """Choose somebody, and read pictures of them. They are lent from then on."""
        until = time.monotonic() + MAX_SEARCH
        # others could decode more than this one
        stage = Stage.EVERYTHING if set(ANY_CODEC) <= set(codecs) else Stage.SNAPSHOT

        while time.monotonic() < until:
            with self.lock:
                busy = {job.event for _, job in self._active_jobs()} | self.lent
                event = worklist.choose(models, stage, busy)

                if event is None:
                    return Reason.DONE

                id = str(event.id)
                self.lent.add(id)

            portraits = self._pack(config, event, codecs)

            if portraits.pictures:
                return event, portraits

            with self.name_lock:
                self._keep(event, [], models, portraits.stage)

            self.take_back([id])

        return Reason.LATER

    def _pack(
        self, config: FrigateConfig, event: Event, codecs: Collection[str]
    ) -> Portraits:
        # what others have found in recordings has the time of the recordings
        if (event.data or {}).get("found_by") is not None:
            return pack_somebody(event, 0, codecs)

        shift = self.time_shifts.get(str(event.camera))
        camera = config.cameras.get(str(event.camera))
        return pack_somebody(
            event,
            shift.seconds if shift else 0,
            codecs,
            camera.detect.time_until_gone if camera else 0,
        )

    def take_in(
        self,
        config: FrigateConfig,
        worker_id: str,
        id: str,
        models: str,
        descriptions: Sequence[Description | None],
    ) -> bool:
        """Keep what a device tells about somebody, and find out who it is.

        Args:
            config: The whole config
            worker_id: Who has described them
            id: What it has described
            models: What it has described them with
            descriptions: What they look like in each picture, or None for those that
                couldn't be decoded

        Returns:
            Whether it was asked to do that
        """
        current = get_people_models()

        with self.lock:
            job = dict(self._active_jobs()).get(id)

            if (
                job is None
                or job.worker != worker_id
                or current is None
                or current["kind"] != models
            ):
                return False

            del self.jobs[id]

        self.save(config, job.event, descriptions, job.stage)
        return True

    def note_seen(
        self, config: FrigateConfig, id: str, descriptions: Sequence[Description]
    ) -> Event | None:
        """Keep what a device tells about somebody whom it sees live.

        Args:
            config: The whole config
            id: Their tracked object
            descriptions: What they look like in each picture

        Returns:
            Their tracked object, with the name that they may have by now. None if there's
            no such person at the moment, as they may not be saved yet
        """
        is_present = Event.end_time.is_null() | (
            Event.end_time > time.time() - MAX_LATE
        )
        wanted = (Event.id == id, Event.label == worklist.LABEL, is_present)

        if not config.people.enabled or Event.get_or_none(*wanted) is None:
            return None

        # the recordings have to be looked at anyway, as they may show more
        self.save(config, id, descriptions, Stage.NOTHING)
        return Event.get_or_none(Event.id == id)

    def save(
        self,
        config: FrigateConfig,
        id: str,
        descriptions: Sequence[Description | None],
        stage: Stage,
    ) -> None:
        """Keep what somebody looks like, and find out who it is.

        Args:
            config: The whole config
            id: Their tracked object
            descriptions: What they look like in each picture, or None for those that
                couldn't be decoded
            stage: What was looked at for that
        """
        event: Event | None = Event.get_or_none(Event.id == id)
        models = get_people_models()

        if event is None or models is None:
            return

        seen = [picture for picture in descriptions if picture is not None]

        if descriptions and not seen:
            store.note_failure(id, cast(float, event.start_time))
            return

        with self.name_lock:
            is_new = self._keep(event, seen, models["kind"], stage)

            if config.people.name_by_face:
                # somebody who was named by hand may tell who others are
                self._name(models["kind"], None if is_new else [id])

    def _keep(
        self, event: Event, seen: Sequence[Description], models: str, stage: Stage
    ) -> bool:
        """Keep what somebody looks like.

        Returns:
            Whether others can be compared with them
        """
        id = str(event.id)
        looks = matching.combine(id, cast(float, event.start_time), seen)
        is_certain = (event.data or {}).get("sub_label_score") == changes.GIVEN
        person = _find_person(event) if is_certain else None

        for former in store.load([id], models):
            if not matching.are_others(looks, former):
                # somebody has seen them live before
                looks = matching.add(looks, former)
                person = person if is_certain else former.person
            elif is_certain and stage == Stage.NOTHING:
                # they aren't who was given a name, so nobody may learn from them
                return False
            elif former.person is not None and not is_certain:
                self._take_back(event, former.person)

        is_certain = is_certain and person is not None
        store.save(looks._replace(person=person, is_certain=is_certain), models, stage)
        self.summary = None
        return is_certain and len(looks.faces) > 0

    def _take_back(self, event: Event, person: int) -> None:
        """Take the name back that somebody has got by themselves."""
        # by now, they may have another one
        if _find_person(event) == person:
            changes.give([event], None)
            self.announce(Changed(event, None, None))

    def _name(self, models: str, ids: Collection[str] | None) -> None:
        """Give those a name whose face is clearly that of somebody.

        Args:
            models: What has described them
            ids: Only these, or None for everybody without a name
        """
        people = (
            store.load_unknown(models, MAX_COMPARED, has_face=True)
            if ids is None
            else [
                looks
                for looks in store.load(ids, models)
                if looks.person is None and len(looks.faces)
            ]
        )

        if not people:
            return

        acquaintances = _load_acquaintances(models, people)

        if not acquaintances.have_faces:
            return

        sure = {
            looks.id: guess
            for looks, guess in zip(people, acquaintances.recognize(people))
            if guess is not None and guess.is_sure
        }

        if not sure:
            return

        names = _get_names({guess.person for guess in sure.values()})
        events = Event.select().where(
            Event.id << list(sure),
            # somebody may have given them a name in the meantime
            Event.sub_label.is_null(),
        )

        for event in events:
            guess = sure[str(event.id)]

            if name := names.get(guess.person):
                score = certainty(guess)
                changes.give([event], name, score)
                store.set_person([str(event.id)], guess.person, False)
                self.announce(Changed(event, name, score))

    def review(self, person: int) -> None:
        """Take names back that are no longer certain, after somebody has corrected one.

        Args:
            person: Whose name it was
        """
        models = get_people_models()

        if models is None:
            return

        with self.name_lock:
            known = store.load_known(models["kind"])
            acquaintances = Acquaintances(
                [
                    looks
                    for looks in known
                    if looks.is_certain or looks.person != person
                ],
                store.load_mistaken(models["kind"]),
            )
            named = [
                looks
                for looks in known
                if looks.person == person and not looks.is_certain
            ]
            wrong = [
                looks.id
                for looks, guess in zip(named, acquaintances.recognize(named))
                if guess is None or not guess.is_sure or guess.person != person
            ]

            for event in Event.select().where(Event.id << wrong):
                self._take_back(event, person)

            store.set_person(wrong, None, False)

    def note_names(self, config: FrigateConfig, ids: Collection[str]) -> None:
        """Learn from names that somebody has just given or taken away.

        Args:
            config: The whole config
            ids: The tracked objects, which have their new names already
        """
        models = get_people_models()

        if models is None:
            return

        former = {looks.id: looks for looks in store.load(ids, models["kind"])}
        corrected: set[int] = set()

        for event in Event.select().where(Event.id << list(ids)):
            if kind_of(str(event.label)) != PEOPLE:
                continue

            person = _find_person(event)
            looks = former.get(str(event.id))

            if looks and looks.person is not None and looks.person != person:
                corrected.add(looks.person)

                if not looks.is_certain:
                    store.rule_out(looks.id, looks.person)

            store.set_person([str(event.id)], person, person is not None)

        for person in corrected:
            self.review(person)

        if config.people.enabled and config.people.name_by_face:
            with self.name_lock:
                self._name(models["kind"], None)

    def refuse(self, ids: Collection[str], name: str) -> None:
        """Note that some of those without a name aren't who it seems.

        Args:
            ids: Their tracked objects
            name: Who they are not
        """
        person = KnownName.get_or_none(KnownName.kind == PEOPLE, KnownName.name == name)

        if person is not None:
            for id in ids:
                store.rule_out(id, person.id)

    def forget(self) -> None:
        """Delete what's known about how everybody looks."""
        with self.name_lock:
            store.forget_everything()
            self.summary = None

    def guess(self, ids: Collection[str]) -> dict[str, dict[str, Any]]:
        """Find out who some of those without a name may be.

        Args:
            ids: Their tracked objects

        Returns:
            For each one that's similar to somebody: the name, how certain that is, and
            whether it's by the face or only by the clothes
        """
        models = get_people_models()

        if models is None:
            return {}

        people = [
            looks for looks in store.load(ids, models["kind"]) if looks.person is None
        ]
        return self._guess(people, models["kind"]) if people else {}

    def _guess(
        self, people: Sequence[store.Looks], models: str
    ) -> dict[str, dict[str, Any]]:
        acquaintances = _load_acquaintances(models, people)
        guesses = {
            looks.id: guess
            for looks, guess in zip(people, acquaintances.recognize(people))
            if guess is not None
        }
        names = _get_names({guess.person for guess in guesses.values()})
        return {
            id: {
                "name": names[guess.person],
                "by": guess.by,
                "score": certainty(guess),
            }
            for id, guess in guesses.items()
            if guess.person in names
        }

    def group(self) -> list[dict[str, Any]]:
        """Put those without a name together that are probably the same person.

        Returns:
            The tracked objects of each one, and who it may be
        """
        models = get_people_models()

        if models is None:
            return []

        people = store.load_unknown(models["kind"], MAX_GROUPED)
        guesses = self._guess(people, models["kind"])
        named: dict[str, list[str]] = {}

        for id, guess in guesses.items():
            named.setdefault(guess["name"], []).append(id)

        others = [looks for looks in people if looks.id not in guesses]
        return [
            *(
                {
                    "name": name,
                    "ids": ids,
                    "by": sorted({guesses[id]["by"] for id in ids}),
                }
                for name, ids in sorted(named.items(), key=lambda item: -len(item[1]))
            ),
            *({"name": None, "ids": ids, "by": []} for ids in matching.group(others)),
        ]

    def describe(self, config: FrigateConfig) -> dict[str, Any]:
        """Tell how far it has got.

        Args:
            config: The whole config

        Returns:
            Whether it's on, how many people were looked at, and how many still wait
        """
        models = get_people_models()
        now = time.time()

        if models is not None and (
            self.summary is None or now - self.summary.made_at > PROGRESS_AGE
        ):
            self.summary = _Summary(now, worklist.get_progress(models["kind"]))

        progress = self.summary.progress if self.summary else worklist.Progress(0, 0)

        with self.lock:
            active = [job.worker for _, job in self._active_jobs()]

            return {
                "enabled": config.people.enabled,
                "available": models is not None,
                "name_by_face": config.people.name_by_face,
                **progress._asdict(),
                "active": active,
                "lent": len(self.lent),
            }

    def _active_jobs(self) -> list[tuple[str, _Job]]:
        """Get the work of those who probably haven't left."""
        now = time.time()
        return [(id, job) for id, job in self.jobs.items() if job.until > now]


def certainty(guess: Guess) -> float:
    """Tell how certain it is who somebody is, from 0 to 1. Only people are at 1."""
    low, high = (
        (matching.LIKELY_FACE, matching.SURE_FACE)
        if guess.by == By.FACE
        else (matching.LIKELY_CLOTHES, 1.0)
    )
    share = (guess.likeness - low) / (high - low)
    least = 0.9 if guess.is_sure else 0.5
    return round(min(0.99, max(least, 0.5 + 0.4 * share)), 2)


def _load_acquaintances(models: str, people: Sequence[store.Looks]) -> Acquaintances:
    """Get everybody who has a name, as far as it's of use to recognize some people."""
    times = [looks.time for looks in people]
    # it only matters what others wear if it may be the same as theirs
    same_day = (
        min(times) - matching.SAME_DAY,
        max(times) + matching.SAME_DAY,
    )
    return Acquaintances(
        store.load_known(models, same_day), store.load_mistaken(models)
    )


def _find_person(event: Event) -> int | None:
    """Get the id of the name that somebody has."""
    if not event.sub_label:
        return None

    row = KnownName.get_or_none(
        KnownName.kind == PEOPLE, KnownName.name == event.sub_label
    )
    return None if row is None else int(row.id)


def _get_names(people: Collection[int]) -> dict[int, str]:
    rows = KnownName.select(KnownName.id, KnownName.name).where(
        KnownName.id << list(people)
    )
    return {row.id: row.name for row in rows}
