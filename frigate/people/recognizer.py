"""Lets others describe people, and finds out who they are."""

import logging
import threading
import time
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, NamedTuple, cast

from peewee import chunked

from frigate.config import FrigateConfig
from frigate.models import Event, KnownName
from frigate.names import changes, known
from frigate.names.kinds import PEOPLE, kind_of
from frigate.people import matching, store, worklist
from frigate.people.matching import Acquaintances, By, Description, Guess
from frigate.people.models import get_people_models
from frigate.people.package import Portraits, pack_somebody
from frigate.people.store import Looks, Stage
from frigate.second_look.time_shift import TimeShifts
from frigate.util.desk import Desk

logger = logging.getLogger(__name__)

# seconds after which a device that has said nothing has probably left
MAX_TIME = 300.0
# it takes a break of so many seconds at most between two people
MAX_BREAK = 15.0

# seconds that somebody waits at most, while there are only people of whom there's no
# picture left
MAX_SEARCH = 2.0

# those without a name that are compared with each other, and with somebody new
MAX_COMPARED = 5000
MAX_GROUPED = 1000
# so many whom nobody wants to know are kept in mind
MAX_IGNORED = 200

# counting takes a while if there are many
PROGRESS_AGE = 20.0

# What a device has seen live comes this many seconds after somebody has left at most. If
# somebody has just told their name, it may have taken a while to enter it
MAX_LATE = 15.0
MAX_LATE_NAME = 600.0

# so many strangers are remembered, which is more than there are in front of the cameras
MAX_STRANGERS = 1000

# How certain it is who somebody is whom a device has only followed after they were tapped,
# from 0 to 1. That's as much as for a face that's sure
FOLLOWED = 0.9

# what decoders call the kinds of video
ANY_CODEC = ("avc1", "hvc1")


class Reason(StrEnum):
    """Why somebody gets nothing to do."""

    OFF = "off"
    DONE = "done"
    # nobody was found yet, but there are more to look at
    LATER = "later"


class NotThere(LookupError):
    """There's no such person at the moment, as they may not be saved yet."""


class Group(NamedTuple):
    """Some of those without a name who are probably the same person."""

    # who it may be, or None if that's nobody with a name
    name: str | None
    # their tracked objects
    ids: list[str]
    # what tells who it may be
    by: list[By]


class Changed(NamedTuple):
    """Somebody whose name nobody has entered or taken away, but it's another one now."""

    event: Event
    name: str | None
    score: float | None
    # whether they were looked at just now, and not only compared once more after somebody
    # has given a name to others
    is_new: bool = False


class _Job(NamedTuple):
    """Somebody whom a device describes at the moment."""

    event: str
    # what's done after that
    stage: Stage
    # whether the first picture is the one that was saved of them
    has_saved: bool


@dataclass
class _Summary:
    made_at: float
    progress: worklist.Progress


class Recognizer:
    """Knows what people look like, and keeps track of who describes whom."""

    def __init__(
        self,
        time_shifts: TimeShifts,
        announce: Callable[[Changed], None],
        tell_stranger: Callable[[str, bool], None],
    ) -> None:
        """Set up without any work.

        Args:
            time_shifts: How far the time of recordings is from that of detection
            announce: Called for everybody who has got or lost a name
            tell_stranger: Called with the tracked object of somebody who was just looked
                at, if they are nobody with a name for sure, or if that was a mistake
        """
        self.time_shifts = time_shifts
        self.announce = announce
        self.tell_stranger = tell_stranger
        # who was told already, the last one at the end
        self.strangers: dict[str, None] = {}
        # two devices may have recognized the same person at the same moment
        self.name_lock = threading.Lock()
        self.desk: Desk[_Job] = Desk(MAX_TIME, MAX_BREAK)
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

        # somebody who asks again has given up on the one before
        self.desk.give_up(worker_id)

        with self._find(config, models["kind"], codecs) as found:
            if isinstance(found, Reason):
                self.let_go(worker_id)
                return found

            event, portraits = found
            id = self.desk.give(
                worker_id,
                [event],
                _Job(event, portraits.stage, portraits.has_saved),
            )

        return portraits.pack(id)

    def let_go(self, worker_id: str) -> None:
        """Let others describe whom a device has got, because it has stopped doing that.

        Args:
            worker_id: The device
        """
        self.desk.let_go(worker_id)

    def lend(
        self, config: FrigateConfig, max_search: float | None = None
    ) -> tuple[str, Portraits] | None:
        """Give away somebody for longer.

        Args:
            config: The whole config
            max_search: How many seconds it may take to find somebody

        Returns:
            The id of their tracked object and pictures of them, or None if nobody's left
        """
        models = get_people_models()

        if not config.people.enabled or models is None:
            return None

        with self._find(config, models["kind"], ANY_CODEC, max_search) as found:
            if isinstance(found, Reason):
                return None

            self.desk.lend([found[0]])
            return found

    def take_back(self, events: Collection[str]) -> None:
        """Let others describe those that were given away."""
        self.desk.take_back(events)

    @contextmanager
    def _find(
        self,
        config: FrigateConfig,
        models: str,
        codecs: Collection[str],
        max_search: float | None = None,
    ) -> Iterator[tuple[str, Portraits] | Reason]:
        """Choose somebody, and read pictures of them. Others don't get them meanwhile.

        Args:
            config: The whole config
            models: What will describe them
            codecs: The kinds of video that can be decoded
            max_search: How many seconds it may take to find somebody

        Yields:
            The id of their tracked object and the pictures, or why there's nobody
        """
        until = time.monotonic() + (MAX_SEARCH if max_search is None else max_search)
        # others could decode more than this one
        stage = Stage.EVERYTHING if set(ANY_CODEC) <= set(codecs) else Stage.SNAPSHOT

        while time.monotonic() < until:
            with self.desk.choose(
                lambda busy: worklist.choose(models, stage, busy)
            ) as chosen:
                if not chosen:
                    yield Reason.DONE
                    return

                [event] = chosen

                if portraits := self._read(config, event, codecs, models):
                    yield str(event.id), portraits
                    return

        yield Reason.LATER

    def _read(
        self, config: FrigateConfig, event: Event, codecs: Collection[str], models: str
    ) -> Portraits | None:
        """Read pictures of somebody, or note that there are none."""
        id = str(event.id)

        try:
            portraits = self._pack(config, event, codecs)

            if portraits.pictures:
                return portraits

            nothing = matching.combine(id, cast(float, event.start_time), [])

            with self.name_lock:
                self._keep(event, nothing._replace(stage=portraits.stage), models)
        except Exception:
            # otherwise, they would be the next one again, and nobody else ever is
            logger.exception("Leaving out person %s until the next start", id)
            self.desk.leave_out(id)

        return None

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
            camera.frame_shape if camera else None,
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

        if current is None or current["kind"] != models:
            return False

        job = self.desk.take(worker_id, id)

        if job is None:
            return False

        self.save(config, job.event, descriptions, job.stage, job.has_saved)
        return True

    def note_seen(
        self, config: FrigateConfig, id: str, descriptions: Sequence[Description]
    ) -> str | None:
        """Keep what a device tells about somebody whom it sees live.

        In a crowd, a tracked object may go over from one person to another. So the answer
        is about whoever is in these pictures, whatever the object is called.

        Args:
            config: The whole config
            id: Their tracked object
            descriptions: What they look like in each picture

        Returns:
            Who they are, or None if nobody knows

        Raises:
            NotThere: There's no such person at the moment
        """
        with self.name_lock:
            event, looks, models = _get_present(config, id, descriptions, MAX_LATE)

            if _is_given(event):
                return self._compare_given(config, event, looks, models)

            # the recordings have to be looked at anyway, as they may show more
            self._keep(event, looks, models)

            if config.people.name_by_face:
                self._name(models, [id])

            now: Any = Event.get_or_none(Event.id == id)
            name: str | None = now and now.sub_label
            return name

    def _compare_given(
        self, config: FrigateConfig, event: Event, looks: Looks, models: str
    ) -> str | None:
        """Find out whether somebody is still the one who was given a name.

        Returns:
            Who they are, or None if nobody knows
        """
        id = str(event.id)
        person = _find_person(event)
        own = next(iter(store.load([id], models)), None)
        is_other = own is not None and matching.are_others(looks, own)

        if not is_other:
            # nobody learns from them until it's certain whom the name is about
            looks = matching.add(looks, own) if own else looks
            store.save(looks, models)

        if config.people.name_by_face:
            [guess] = _load_acquaintances(models, [looks]).recognize([looks])

            if guess is not None and guess.is_sure:
                return _get_name(guess.person)

        tapped = store.load_tapped(id, models)

        if same := matching.find_alike(looks, tapped, matching.SAME_CLOTHES):
            return _get_name(same.person)

        is_about_tapped = any(other.person == person for other in tapped)
        return None if is_other or is_about_tapped else str(event.sub_label)

    def note_tapped(
        self,
        config: FrigateConfig,
        id: str,
        descriptions: Sequence[Description],
        name: str,
        former_name: str | None,
        is_followed: bool = False,
    ) -> None:
        """Learn what somebody looks like who was tapped in the live view to name them.

        Args:
            config: The whole config
            id: The tracked object that was there
            descriptions: What they look like in each picture
            name: Who it is, or empty to take their name away
            former_name: What they were called until then by mistake
            is_followed: Whether they were another tracked object when they were tapped.
                The device has followed them, as the server may lose people for a moment

        Raises:
            NotThere: There's no such person, or nobody is called that
        """
        person, mistaken = _find_name(name), _find_name(former_name)

        if name and person is None:
            raise NotThere(name)

        with self.name_lock:
            event, looks, models = _get_present(config, id, descriptions, MAX_LATE_NAME)
            looks = looks._replace(
                id=store.tapped(id, person),
                person=person,
                is_certain=person is not None and not is_followed,
                ruled_out=frozenset() if mistaken is None else frozenset([mistaken]),
                # there's nothing else to look at
                stage=Stage.EVERYTHING,
            )
            tapped = store.load_tapped(id, models)
            is_known = False

            if same := matching.find_alike(looks, tapped, matching.SAME_CLOTHES):
                # whatever they were called before
                looks = matching.add(looks, same)
                store.forget(same.id)

                if same.is_certain:
                    # somebody has tapped them there as well
                    looks = looks._replace(is_certain=person is not None)
                    is_known = same.person == person and len(same.faces) > 0

                if mistaken is not None and (
                    same.person == mistaken == _find_person(event)
                ):
                    # it only has that name since then
                    self._rename(event, person, looks.is_certain)

            is_new = looks.is_certain and len(looks.faces) > 0 and not is_known
            # somebody may have changed their mind
            wrong = frozenset(other for other in looks.ruled_out if other != person)

            # without either, there's nothing to learn from them
            if person is not None or wrong:
                store.save(looks._replace(ruled_out=wrong), models)

            if mistaken in wrong:
                # others may have got the same wrong name
                self._review(mistaken, models)

            for own in store.load([id], models):
                if own.stage > Stage.NOTHING:
                    # it took so long that somebody has looked at the recordings already
                    store.save(self._settle(event, own, models), models)

            if config.people.name_by_face:
                self._name(models, None if is_new else [id])

    def save(
        self,
        config: FrigateConfig,
        id: str,
        descriptions: Sequence[Description | None],
        stage: Stage,
        has_saved: bool,
    ) -> None:
        """Keep what somebody looks like, and find out who it is.

        Args:
            config: The whole config
            id: Their tracked object
            descriptions: What they look like in each picture, or None for those that
                couldn't be decoded
            stage: What was looked at for that
            has_saved: Whether the first one is the picture that was saved of them. If
                there are more, it only decides whom to look at in those
        """
        models = get_people_models()
        saved = None

        if has_saved and len(descriptions) > 1:
            saved, *descriptions = descriptions

        seen = [picture for picture in descriptions if picture is not None]

        with self.name_lock:
            event: Event | None = Event.get_or_none(Event.id == id)

            if event is None or models is None:
                return

            start = cast(float, event.start_time)

            if descriptions and not seen:
                store.note_failure(id, start)
                return

            looks = matching.combine(id, start, seen, saved and saved.clothes)
            is_new = self._keep(event, looks._replace(stage=stage), models["kind"])

            if config.people.name_by_face:
                # somebody who was named by hand may tell who others are
                self._name(models["kind"], None if is_new else [id])

    def _keep(self, event: Event, looks: Looks, models: str) -> bool:
        """Keep what somebody looks like.

        Returns:
            Whether others can be compared with them
        """
        person = _find_person(event) if _is_given(event) else None
        looks = looks._replace(
            person=person,
            is_certain=person is not None,
            ruled_out=store.load_ruled_out(looks.id),
        )

        own = store.load([looks.id], models)

        for former in own:
            if not matching.are_others(looks, former):
                # somebody has seen them live before
                looks = matching.add(looks, former)

                if not looks.is_certain:
                    looks = looks._replace(person=former.person)
            elif former.person is not None and not looks.is_certain:
                self._take_back(event, former.person)

        if looks.stage > Stage.NOTHING:
            seen = [former for former in own if former.stage == Stage.NOTHING]
            looks = self._settle(event, looks, models, seen)

        store.save(looks, models)
        self.summary = None
        return looks.is_certain and len(looks.faces) > 0

    def _settle(
        self, event: Event, looks: Looks, models: str, seen: Sequence[Looks] = ()
    ) -> Looks:
        """Decide whom the names are about that somebody has given in the live view.

        They have tapped somebody for that. The picture that's saved of the same tracked
        object may show somebody else, and in the history, it's about that one.

        Args:
            event: The tracked object, which is over
            looks: What whoever is in its saved picture looks like
            models: What has described them
            seen: Whoever was seen live at the same tracked object without a tap

        Returns:
            The same looks, with who it is
        """
        tapped = store.load_tapped(looks.id, models)
        # otherwise, somebody has given it in the history
        is_about_tapped = looks.is_certain and any(
            other.is_certain and other.person == looks.person for other in tapped
        )
        same = matching.find_alike(looks, tapped, matching.SAVED_CLOTHES)

        for other in tapped:
            if other is not same:
                # that was said about somebody else
                looks = looks._replace(ruled_out=looks.ruled_out - other.ruled_out)

        if same is not None:
            store.forget(same.id)
            looks = matching.add(looks, same)
            is_open = not looks.is_certain and same.person not in looks.ruled_out

            if same.person is None:
                pass
            elif is_about_tapped or is_open:
                self._rename(event, same.person, same.is_certain)
                looks = looks._replace(person=same.person, is_certain=same.is_certain)
            elif same.person != looks.person:
                # that was a mistake, as somebody has said in the history
                self._review(same.person, models)
        elif is_about_tapped and looks.person is not None:
            named = [other for other in tapped if other.person == looks.person]

            if _shows_another(looks, named, seen):
                self._take_back(event, looks.person)

            # if that isn't certain, at least nobody may learn from them
            looks = looks._replace(person=None, is_certain=False)

        return looks

    def _take_back(self, event: Event, person: int) -> None:
        """Take the name back that somebody has got by mistake."""
        # by now, they may have another one
        if _find_person(event) == person:
            self._change(event, None, None)

    def _rename(self, event: Event, person: int | None, is_certain: bool) -> None:
        """Give a tracked object the name that somebody has told, or none."""
        name = _get_name(person)

        if name is None:
            self._change(event, None, None)
        elif event.sub_label != name:
            self._change(event, name, changes.GIVEN if is_certain else FOLLOWED)
            known.keep(name, [event])

    def _change(self, event: Event, name: str | None, score: float | None) -> None:
        # until now, it may have been the best picture of somebody else
        known.forget_picture(str(event.id))
        changes.give([event], name, changes.GIVEN if score is None else score)
        self.announce(Changed(event, name, score))
        event.sub_label = cast(Any, name)

    def _name(self, models: str, ids: Collection[str] | None) -> None:
        """Give those a name whose face is clearly that of somebody.

        Args:
            models: What has described them
            ids: Only these, or None for everybody without a name
        """
        people = (
            store.load_unknown(models, MAX_COMPARED, is_live=True)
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

        if ids is not None:
            self._note_strangers(people, acquaintances)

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
                self.announce(Changed(event, name, score, is_new=ids is not None))

    def _note_strangers(
        self, people: Sequence[Looks], acquaintances: Acquaintances
    ) -> None:
        """Tell who of those that were just looked at is nobody with a name."""
        for looks, is_stranger in zip(people, acquaintances.find_strangers(people)):
            if is_stranger == (looks.id in self.strangers):
                continue

            if is_stranger:
                self.strangers[looks.id] = None

                if len(self.strangers) > MAX_STRANGERS:
                    del self.strangers[next(iter(self.strangers))]
            else:
                # in a better picture, they look like somebody with a name
                del self.strangers[looks.id]

            self.tell_stranger(looks.id, is_stranger)

    def find_strangers(self, ids: Collection[str]) -> set[str]:
        """Find out who of some people is nobody with a name for sure.

        Args:
            ids: Their tracked objects
        """
        models = get_people_models()
        strangers: set[str] = set()

        if models is None:
            return strangers

        with self.name_lock:
            for some in chunked(ids, MAX_GROUPED):
                people = [
                    looks
                    for looks in store.load(some, models["kind"])
                    if looks.person is None and len(looks.faces)
                ]

                if people:
                    known = _load_acquaintances(models["kind"], people)
                    found = known.find_strangers(people)
                    strangers |= {
                        looks.id for looks, is_one in zip(people, found) if is_one
                    }

        return strangers

    def _review(self, person: int, models: str, settled: Collection[str] = ()) -> None:
        """Take names back that are no longer certain, after somebody has corrected one.

        Args:
            person: Whose name it was
            models: What has described everybody
            settled: The tracked objects of whom somebody has just told who they are
        """
        people = store.load_known(models)
        acquaintances = Acquaintances(
            [looks for looks in people if looks.is_certain or looks.person != person],
            store.load_mistaken(models),
        )
        named = [
            looks
            for looks in people
            if looks.person == person
            and not looks.is_certain
            and looks.id not in settled
        ]
        wrong = [
            looks.id
            for looks, guess in zip(named, acquaintances.recognize(named))
            if guess is None or not guess.is_sure or guess.person != person
        ]

        for event in Event.select().where(Event.id << wrong):
            self._take_back(event, person)

        store.set_person(wrong, None, False)

    def note_names(
        self,
        config: FrigateConfig,
        former_names: Mapping[str, str | None],
        is_undo: bool = False,
    ) -> None:
        """Learn from names that somebody has just given or taken away.

        Args:
            config: The whole config
            former_names: What each tracked object was called before
            is_undo: Whether they only take back what they have just done. That doesn't
                mean that the name was wrong
        """
        models = get_people_models()

        if models is None:
            return

        with self.name_lock:
            for person in self._note_names(former_names, models["kind"], is_undo):
                self._review(person, models["kind"], former_names)

            if config.people.enabled and config.people.name_by_face:
                self._name(models["kind"], None)

    def _note_names(
        self, former_names: Mapping[str, str | None], models: str, is_undo: bool
    ) -> set[int]:
        """Note who some of them are now.

        Returns:
            Who isn't known as well any more, as some of them were somebody else, or as it
            isn't certain after all that it was them
        """
        described = {looks.id: looks for looks in store.load(former_names, models)}
        corrected = set()

        for event in Event.select().where(Event.id << list(former_names)):
            if kind_of(str(event.label)) != PEOPLE:
                continue

            id = str(event.id)
            person, former = _find_person(event), _find_name(former_names[id])
            looks = described.get(id)
            # A name is about whoever is in the saved picture. Until somebody has looked at
            # the recordings, these may be the looks of others
            is_final = looks is not None and looks.stage > Stage.NOTHING
            # those who aren't who it seemed tell something about others as well
            is_mistaken = is_final and looks is not None and not looks.is_certain

            if former is not None and former != person:
                corrected.add(former)

                if not is_undo and (person is None or is_mistaken):
                    store.rule_out(event, former)

            is_given = _is_given(event)

            if person is not None:
                # somebody may have changed their mind
                store.allow(id, person)

                if not is_given:
                    # they had got it by themselves, and somebody takes back that it's right
                    corrected.add(person)

            known_as = person if is_final else None
            store.set_person([id], known_as, known_as is not None and is_given)

        return corrected

    def refuse(self, ids: Collection[str], name: str, is_undo: bool = False) -> None:
        """Note that some of those without a name aren't who it seems.

        Args:
            ids: Their tracked objects
            name: Who they are not
            is_undo: Whether that was a mistake, and they may be this one after all
        """
        person = _find_name(name)

        if person is None:
            return

        with self.name_lock:
            for event in Event.select().where(Event.id << list(ids)):
                if is_undo:
                    store.allow(str(event.id), person)
                else:
                    store.rule_out(event, person)

    def ignore(self, ids: Collection[str], is_undo: bool = False) -> None:
        """Don't ask any more who some of them are, or others who are the same person.

        Args:
            ids: Their tracked objects
            is_undo: Whether that was a mistake, and somebody wants to know it after all
        """
        with self.name_lock:
            store.ignore(list(ids), not is_undo)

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
            looks
            for looks in store.load(ids, models["kind"])
            # until then, these may be the looks of somebody else
            if looks.person is None and looks.stage > Stage.NOTHING
        ]
        return self._guess(people, models["kind"])

    def _guess(self, people: Sequence[Looks], models: str) -> dict[str, dict[str, Any]]:
        if not people:
            return {}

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

    def group(self) -> list[Group]:
        """Put those without a name together that are probably the same person.

        Returns:
            First those who may be somebody with a name, then those who nobody knows. Of
            both, the most frequent ones come first
        """
        models = get_people_models()

        if models is None:
            return []

        kind = models["kind"]
        ignored = store.load_ignored(kind, MAX_IGNORED)
        people = [
            looks
            for looks in store.load_unknown(kind, MAX_GROUPED, is_live=False)
            if not looks.is_ignored
        ]
        guesses = self._guess(people, kind)
        named: dict[str, list[str]] = {}

        for id, guess in guesses.items():
            named.setdefault(guess["name"], []).append(id)

        others = [looks for looks in people if looks.id not in guesses]
        unwanted = {looks.id for looks in ignored}
        return [
            *(
                Group(name, ids, sorted({guesses[id]["by"] for id in ids}))
                for name, ids in sorted(named.items(), key=lambda item: -len(item[1]))
            ),
            *(
                Group(None, ids, [])
                for ids in matching.group([*others, *ignored])
                # they have come again since somebody has said that they don't matter
                if unwanted.isdisjoint(ids)
            ),
        ]

    def get_known(self) -> dict[str, dict[str, int]]:
        """Tell what there is to recognize everybody by who has a name.

        Returns:
            For each name, in how many of the sightings their face was seen, and how many
            of them were looked at. Only those count whose name somebody has told
        """
        models = get_people_models()

        if models is None:
            return {}

        counts = store.count_known(models["kind"])
        return {
            name: {"faces": counts[person][0], "sightings": counts[person][1]}
            for person, name in _get_names(counts).items()
        }

    def describe(self, config: FrigateConfig) -> dict[str, Any]:
        """Tell how far it has got.

        Args:
            config: The whole config

        Returns:
            Whether it's on, how many people were looked at, how many still wait, and who
            describes them at the moment
        """
        models = get_people_models()
        now = time.time()

        if models is not None and (
            self.summary is None or now - self.summary.made_at > PROGRESS_AGE
        ):
            self.summary = _Summary(now, worklist.get_progress(models["kind"]))

        progress = self.summary.progress if self.summary else worklist.Progress(0, 0)

        return {
            "enabled": config.people.enabled,
            "available": models is not None,
            "name_by_face": config.people.name_by_face,
            **progress._asdict(),
            "active": self.desk.get_helpers(),
            "lent": len(self.desk.lent),
        }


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


def _load_acquaintances(models: str, people: Sequence[Looks]) -> Acquaintances:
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


def _get_present(
    config: FrigateConfig, id: str, descriptions: Sequence[Description], late: float
) -> tuple[Event, Looks, str]:
    """Find somebody who's there at the moment.

    Args:
        config: The whole config
        id: Their tracked object
        descriptions: What they look like in each picture
        late: How many seconds ago they may have left

    Returns:
        Their tracked object, what they look like, and what has described them

    Raises:
        NotThere: There's no such person at the moment
    """
    models = get_people_models()
    event: Event | None = Event.get_or_none(
        Event.id == id,
        Event.label == worklist.LABEL,
        Event.end_time.is_null() | (Event.end_time > time.time() - late),
    )

    if not config.people.enabled or models is None or event is None:
        raise NotThere(id)

    looks = matching.combine(id, cast(float, event.start_time), descriptions)
    looks = looks._replace(ruled_out=store.load_ruled_out(id))
    return event, looks, models["kind"]


def _shows_another(
    looks: Looks, tapped: Collection[Looks], seen: Collection[Looks]
) -> bool:
    """Tell whether a saved picture certainly doesn't show whoever was tapped.

    Args:
        looks: What whoever is in the picture looks like
        tapped: Whoever was tapped to tell their name
        seen: Whoever was seen live at the same tracked object without a tap
    """
    rates = [matching.compare_clothes(looks, other) for other in tapped]

    if any(rate is not None and rate < matching.OTHER_CLOTHES for rate in rates):
        return True

    # the device may have lost whoever was tapped, and seen them once more
    others = [
        other
        for other in seen
        if not matching.find_alike(other, tapped, matching.SAME_CLOTHES)
    ]
    return matching.find_alike(looks, others, matching.SAME_CLOTHES) is not None


def _is_given(event: Event) -> bool:
    """Tell whether somebody has entered the name of a tracked object."""
    # models are never that certain
    score = (event.data or {}).get("sub_label_score")
    return bool(event.sub_label) and score == changes.GIVEN


def _find_person(event: Event) -> int | None:
    """Get the id of the name that somebody has."""
    return _find_name(event.sub_label)


def _find_name(name: str | None) -> int | None:
    """Get the id of a name, or None if nobody is called that."""
    if not name:
        return None

    row = KnownName.get_or_none(KnownName.kind == PEOPLE, KnownName.name == name)
    return None if row is None else int(row.id)


def _get_name(person: int | None) -> str | None:
    """Get what somebody is called, or None if nobody knows them."""
    return None if person is None else _get_names([person]).get(person)


def _get_names(people: Collection[int]) -> dict[int, str]:
    rows = KnownName.select(KnownName.id, KnownName.name).where(
        KnownName.id << list(people)
    )
    return {row.id: row.name for row in rows}
