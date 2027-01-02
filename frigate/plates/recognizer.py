"""Lets others read license plates, and finds out whose they are."""

import logging
import re
import threading
import time
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from enum import StrEnum
from typing import Any, NamedTuple, cast

from peewee import fn

from frigate.config import FrigateConfig
from frigate.const import DEFAULT_ATTRIBUTE_LABEL_MAP
from frigate.models import Event, KnownName
from frigate.names import changes, known
from frigate.names.kinds import VEHICLES, kind_of
from frigate.plates import reading, store, worklist
from frigate.plates.model import get_plate_models
from frigate.plates.package import Runs, UnknownCodec, pack_vehicle
from frigate.plates.reading import MAX_LENGTH, Look, Reading, normalize, pool
from frigate.plates.store import Note, Stage
from frigate.second_look.time_shift import TimeShifts
from frigate.util.desk import Desk

logger = logging.getLogger(__name__)

# seconds after which a device that has said nothing has probably left
MAX_TIME = 180.0
# it takes a break of so many seconds at most between two vehicles
MAX_BREAK = 30.0
# seconds that somebody waits at most, while there are only vehicles without pictures
MAX_SEARCH = 2.0
# counting takes a while if there are many
COUNT_AGE = 20.0
# what a device has seen live comes this many seconds after a vehicle has left at most
MAX_LATE = 15.0
# for so many seconds, a camera probably still sends the same kind of video
CODEC_AGE = 600.0

# what decoders call the kinds of video
ANY_CODEC = ("avc1", "hvc1")

# what's noted about a tracked object
FIELD = "recognized_license_plate"

# these are noted in the same place as names
LOGOS = frozenset(
    logo for logos in DEFAULT_ATTRIBUTE_LABEL_MAP.values() for logo in logos
)

# a plate that's off by more characters than that can't be the same
MAX_DIFFERENT = 3


class Reason(StrEnum):
    """Why somebody gets nothing to do."""

    OFF = "off"
    DONE = "done"
    # no pictures were found yet, but there are more vehicles to look at
    LATER = "later"


class NotThere(LookupError):
    """There's no such vehicle, or not at the moment."""


class Changed(NamedTuple):
    """A vehicle of which it's news what its plate says, or whose it is."""

    event: Event
    # None if it isn't known any more
    plate: str | None
    # how certain the plate is, from 0 to 1
    certainty: float | None
    # whether its name is another one as well
    has_new_name: bool
    name: str | None
    # how certain the name is
    score: float | None
    # whether somebody has looked at it just now, and not only entered something
    is_new: bool = False


class Seen(NamedTuple):
    """What's known about a vehicle that is there right now."""

    plate: str | None
    certainty: float
    is_sure: bool
    name: str | None


class PlateRecognizer:
    """Keeps track of who reads which plate, and knows whose they are."""

    def __init__(
        self, time_shifts: TimeShifts, announce: Callable[[Changed], None]
    ) -> None:
        """Set up without any work.

        Args:
            time_shifts: How far the time of recordings is from that of detection
            announce: Called for every vehicle whose plate or name has changed
        """
        self.time_shifts = time_shifts
        self.announce = announce
        # two devices may have seen the same vehicle at the same moment
        self.lock = threading.Lock()
        self.desk: Desk[str] = Desk(MAX_TIME, MAX_BREAK)
        # the kind of video that cameras send, and when that was found out
        self.codecs: dict[str, tuple[str, float]] = {}
        self.waiting = 0
        self.counted_at = 0.0

    # Handing out work

    def hand_out(
        self, config: FrigateConfig, worker_id: str, codecs: Collection[str]
    ) -> bytes | Reason:
        """Give somebody pictures of a vehicle to read its plate.

        Args:
            config: The whole config
            worker_id: Who wants to do it, for one vehicle at a time
            codecs: The kinds of video that it can decode, "avc1" and "hvc1"

        Returns:
            Packed Runs, or why there's nothing to do
        """
        # somebody who asks again has given up on the one before
        self.desk.give_up(worker_id)
        models = get_plate_models()

        if not get_cameras(config) or models is None:
            self.let_go(worker_id)
            return Reason.OFF

        with self._find(config, models["kind"], codecs) as found:
            if isinstance(found, Reason):
                # it asks again soon, so it's still there
                self.desk.note_helper(worker_id)
                return found

            event, runs = found
            id = self.desk.give(worker_id, [event], event)

        return runs.pack(id)

    def let_go(self, worker_id: str) -> None:
        """Let others do what a device has got, because it has stopped doing that."""
        self.desk.let_go(worker_id)

    def lend(
        self, config: FrigateConfig, max_search: float | None = None
    ) -> tuple[str, Runs] | None:
        """Give away a vehicle until it's taken back.

        Args:
            config: The whole config
            max_search: How many seconds it may take to find one

        Returns:
            The id of its tracked object and the pictures, or None if there's none
        """
        models = get_plate_models()

        if not get_cameras(config) or models is None:
            return None

        with self._find(config, models["kind"], ANY_CODEC, max_search) as found:
            if isinstance(found, Reason):
                return None

            self.desk.lend([found[0]])
            return found

    def take_back(self, events: Collection[str]) -> None:
        """Let others look at those that were given away."""
        self.desk.take_back(events)

    @contextmanager
    def _find(
        self,
        config: FrigateConfig,
        models: str,
        codecs: Collection[str],
        max_search: float | None = None,
    ) -> Iterator[tuple[str, Runs] | Reason]:
        """Choose a vehicle, and read pictures of it. Others don't get it meanwhile."""
        until = time.monotonic() + (max_search or MAX_SEARCH)

        while time.monotonic() < until:
            cameras = [
                name for name in get_cameras(config) if self._can_decode(name, codecs)
            ]

            with self.desk.choose(
                lambda busy: worklist.choose(cameras, models, busy)
            ) as chosen:
                if not chosen:
                    yield Reason.DONE
                    return

                [event] = chosen

                if runs := self._read(config, event, codecs, models):
                    yield str(event.id), runs
                    return

        yield Reason.LATER

    def _can_decode(self, camera: str, codecs: Collection[str]) -> bool:
        codec, found_at = self.codecs.get(camera, ("", 0.0))
        return not codec or codec in codecs or time.monotonic() - found_at > CODEC_AGE

    def _read(
        self, config: FrigateConfig, event: Event, codecs: Collection[str], models: str
    ) -> Runs | None:
        """Read pictures of a vehicle, or note that there are none."""
        id, name = str(event.id), str(event.camera)

        try:
            # what others have found in recordings has the time of the recordings
            is_late = (event.data or {}).get("found_by") is not None
            shift = None if is_late else self.time_shifts.get(name)
            gone = 0 if is_late else config.cameras[name].detect.time_until_gone
            runs = pack_vehicle(event, shift.seconds if shift else 0, codecs, gone)

            if runs is None:
                self.save(config, id, [], None)
                return None
        except UnknownCodec as e:
            self.codecs[name] = (str(e).partition(".")[0], time.monotonic())
            return None
        except Exception:
            # otherwise, it would be the next one again, and no other ever is
            logger.exception("Leaving out vehicle %s until the next start", id)
            self.desk.leave_out(id)
            return None

        return runs

    # Taking in what somebody has read

    def take_in(
        self,
        config: FrigateConfig,
        worker_id: str,
        id: str,
        models: str,
        looks: Sequence[Look] | None,
        picture: bytes | None,
    ) -> bool:
        """Keep what a device has read, and find out whose plate it is.

        Args:
            config: The whole config
            worker_id: Who has read it
            id: The package that it was about
            models: What has read it
            looks: What each picture with a plate says, or None if nothing could be decoded
            picture: The plate itself

        Returns:
            Whether it was asked to do that
        """
        current = get_plate_models()

        if current is None or current["kind"] != models:
            return False

        event = self.desk.take(worker_id, id)

        if event is None:
            return False

        self.save(config, event, looks, picture)
        return True

    def save(
        self,
        config: FrigateConfig,
        id: str,
        looks: Sequence[Look] | None,
        picture: bytes | None,
    ) -> None:
        """Keep what the recordings of a vehicle say about its plate.

        Args:
            config: The whole config
            id: Its tracked object
            looks: What each picture with a plate says, or None if nothing could be decoded
            picture: The plate itself
        """
        with self.lock:
            event: Event | None = Event.get_or_none(Event.id == id)
            self.counted_at = 0.0

            if event is None:
                return

            if looks is None:
                store.note_failure(id, cast(float, event.start_time))
            else:
                self._keep(config, event, looks, picture, Stage.RECORDINGS)

    def note_seen(
        self,
        config: FrigateConfig,
        id: str,
        looks: Sequence[Look],
        picture: bytes | None,
    ) -> Seen:
        """Keep what a device has read on a vehicle that it sees live.

        Args:
            config: The whole config
            id: Its tracked object
            looks: What each picture with a plate says
            picture: The plate itself

        Returns:
            What's known about it by now

        Raises:
            NotThere: There's no such vehicle at the moment
        """
        with self.lock:
            event: Event | None = Event.get_or_none(
                Event.id == id,
                Event.label << worklist.LABELS,
                Event.end_time.is_null() | (Event.end_time > time.time() - MAX_LATE),
            )

            if event is None or str(event.camera) not in get_cameras(config):
                raise NotThere(id)

            note = self._keep(config, event, looks, picture, Stage.LIVE)
            found = note.reading
            return Seen(
                note.text,
                1.0 if note.is_by_hand else found.certainty if found else 0.0,
                note.is_by_hand or (found is not None and found.is_sure),
                event.sub_label,
            )

    def _keep(
        self,
        config: FrigateConfig,
        event: Event,
        looks: Sequence[Look],
        picture: bytes | None,
        stage: Stage,
    ) -> Note:
        """Keep what somebody has read, and tell everybody if that's news."""
        models = get_plate_models()
        kind = models["kind"] if models else None
        former = store.load(str(event.id))

        if former is not None and former.is_by_hand:
            # somebody knows better
            return former

        # others have other opinions, which can't be compared
        before = former.reading if former and former.models == kind else None
        found = reading.read(looks, before)
        note = Note(
            str(event.id),
            found and found.text,
            found,
            max(stage, former.stage) if former and former.models == kind else stage,
            kind,
            ruled_out=former and former.ruled_out,
        )
        is_better = before is None or (found is not None and found.width > before.width)
        store.save(note, cast(float, event.start_time), picture if is_better else None)

        if found is not None:
            self._tell(config, event, found, note.ruled_out, is_new=True)

        return note

    def _tell(
        self,
        config: FrigateConfig,
        event: Event,
        found: Reading,
        ruled_out: int | None,
        is_new: bool,
    ) -> None:
        """Note what a plate says and whose it is, as far as that's certain."""
        owners = _get_owners(config, ruled_out)

        if (plate := reading.find_known(found, {text: text for text in owners})) or (
            found.is_sure and (plate := _check(config, found.text))
        ):
            name = owners.get(plate) or _find_pattern(config, plate)
            self._change(event, plate, min(0.99, found.certainty), name, is_new)

    def _change(
        self,
        event: Event,
        plate: str | None,
        certainty: float | None,
        name: str | None,
        is_new: bool = False,
    ) -> None:
        """Note the plate of a vehicle and its name, unless somebody has entered that one.

        Args:
            event: Its tracked object
            plate: What the plate says, or None to take it away
            certainty: How certain that is, from 0 to 1
            name: Whose it is, or None if nobody knows
            is_new: Whether somebody has looked at it just now
        """
        data = event.data or {}
        has_new_plate = data.get(FIELD) != plate
        # a name that somebody has entered stays, and so does the logo of a delivery service
        is_free = event.sub_label is None or _has_name_by_itself(event)
        has_new_name = is_free and event.sub_label != name

        if not has_new_plate and not has_new_name:
            return

        if has_new_plate:
            values = {FIELD: plate, f"{FIELD}_score": certainty}
            Event.update(data=Event.data.update(values)).where(
                Event.id == event.id
            ).execute()
            event.data = cast(Any, {**data, **values})

        # people are never surpassed by a model
        score = None if name is None else min(0.99, max(0.9, certainty or 0))

        if has_new_name:
            # until now, it may have been the best picture of another one
            known.forget_picture(str(event.id))
            changes.give([event], name, changes.GIVEN if score is None else score)
            event.sub_label = cast(Any, name)

        self.announce(
            Changed(event, plate, certainty, has_new_name, name, score, is_new)
        )

    # Taking in what somebody has entered

    def correct(self, config: FrigateConfig, id: str, plate: str | None) -> None:
        """Note what somebody has read on a plate themselves.

        Args:
            config: The whole config
            id: The tracked object
            plate: What it says, or None if it can't be read

        Raises:
            NotThere: There's no such vehicle
            ValueError: No plate looks like that
        """
        text = normalize(plate) if plate else None

        if plate and not text:
            raise ValueError("It needs letters or digits")

        if text and len(text) > MAX_LENGTH:
            raise ValueError(f"It can't have more than {MAX_LENGTH} characters")

        with self.lock:
            event: Event | None = Event.get_or_none(Event.id == id)

            if event is None:
                raise NotThere(id)

            former = store.load(id)
            store.save(
                Note(
                    id,
                    text,
                    # nobody compares it any more, but it still has the picture's size
                    former and former.reading,
                    former.stage if former else Stage.LIVE,
                    former and former.models,
                    is_by_hand=True,
                ),
                cast(float, event.start_time),
                None,
            )

            if text and _is_given(event) and (vehicle := _find_vehicle(event)):
                # somebody has said whose it is as well
                store.link(text, vehicle)

            owners = _get_owners(config, None)
            owner = text and _find_same(text, owners)
            name = (
                owners[owner]
                if owner
                else _find_pattern(config, text)
                if text
                else None
            )
            self._change(event, text, changes.GIVEN if text else None, name)

            if text and owner:
                self._name_others(config, text)

    def note_names(
        self,
        config: FrigateConfig,
        former_names: Mapping[str, str | None],
    ) -> None:
        """Learn whose plates they are from names that were just given or taken away.

        Args:
            config: The whole config
            former_names: What each tracked object was called before
        """
        with self.lock:
            for event in Event.select().where(Event.id << list(former_names)):
                if kind_of(str(event.label)) != VEHICLES:
                    continue

                plate = (event.data or {}).get(FIELD)

                if not plate:
                    continue

                vehicle = _find_vehicle(event)
                former = _find_name(former_names[str(event.id)])
                owner = store.find_owner(plate)

                if vehicle is not None:
                    store.link(plate, vehicle)
                    store.rule_out(str(event.id), None)
                elif former is not None and former == owner:
                    note = store.load(str(event.id))

                    if note and note.text and pool(note.text) != pool(plate):
                        # it only looked similar, so the others still have their name
                        store.rule_out(str(event.id), former)
                        self._change(event, None, None, None)
                        continue

                    store.unlink(plate)

                self._name_others(config, plate)

    def _name_others(self, config: FrigateConfig, plate: str) -> None:
        """Give all vehicles with a plate the name that it has now, or none."""
        owners = _get_owners(config, None)
        known_as = _find_same(plate, owners)
        name = owners[known_as] if known_as else _find_pattern(config, plate)
        plate_of: Any = fn.json_extract(Event.data, f"$.{FIELD}")
        rows = (
            Event.select(Event.id, plate_of)
            .where(Event.label << worklist.LABELS, plate_of.is_null(False))
            .tuples()
        )
        ids = {
            str(id) for id, text in cast(Any, rows) if pool(str(text)) == pool(plate)
        }

        for event in Event.select().where(Event.id << list(ids)):
            data = event.data
            self._change(event, data[FIELD], data.get(f"{FIELD}_score"), name)

        if not known_as:
            return

        # some were too unclear to tell, unless one knows which plates there are
        unclear = {
            note.id: note
            for note in store.load_readings()
            if note.id not in ids
            and note.reading is not None
            and not note.is_by_hand
            and _is_similar(str(note.text), known_as)
        }

        for event in Event.select().where(
            Event.id << list(unclear), Event.sub_label.is_null()
        ):
            note = unclear[str(event.id)]
            self._tell(
                config, event, cast(Reading, note.reading), note.ruled_out, False
            )

    def add(self, config: FrigateConfig, plate: str, name: str) -> None:
        """Note whose plate it is, even if it was never seen.

        Args:
            config: The whole config
            plate: What it says
            name: What the vehicle is called

        Raises:
            ValueError: No plate looks like that, or there's no name
        """
        text, name = normalize(plate), name.strip()

        if not text or len(text) > MAX_LENGTH:
            raise ValueError(f"It needs 1 to {MAX_LENGTH} letters or digits")

        if not name:
            raise ValueError("It needs a name")

        with self.lock:
            KnownName.insert(
                kind=VEHICLES, name=name, created_at=time.time()
            ).on_conflict_ignore().execute()
            store.link(text, cast(int, _find_name(name)))
            self._name_others(config, text)

    def remove(self, config: FrigateConfig, plate: str) -> None:
        """Forget whose plate it is. Vehicles that somebody has named keep their name."""
        with self.lock:
            store.unlink(plate)
            self._name_others(config, plate)

    def forget(self) -> None:
        """Delete what was read on all plates."""
        with self.lock:
            store.forget_everything()
            self.counted_at = 0.0

    def get_owned(self, config: FrigateConfig) -> set[str]:
        """Get all plates that belong to somebody."""
        return set(_get_owners(config, None))

    def describe(self, config: FrigateConfig) -> dict[str, Any]:
        """Tell how far it has got.

        Returns:
            Whether it's on at a camera, how many vehicles still wait, and who looks at
            them at the moment
        """
        models = get_plate_models()
        cameras = get_cameras(config)
        now = time.time()

        if now - self.counted_at > COUNT_AGE:
            self.waiting = (
                worklist.count_waiting(cameras, models["kind"])
                if models and cameras
                else 0
            )
            self.counted_at = now

        return {
            "enabled": bool(cameras),
            "available": models is not None,
            "waiting": self.waiting,
            "active": self.desk.get_helpers(),
            "lent": len(self.desk.lent),
        }

    def get_helpers(self) -> list[str]:
        """Get the devices that read plates in recordings at the moment."""
        return self.desk.get_helpers()


def get_cameras(config: FrigateConfig) -> list[str]:
    """Get the cameras at which plates are read."""
    return [name for name, camera in config.cameras.items() if camera.plates.enabled]


def _get_owners(config: FrigateConfig, ruled_out: int | None) -> dict[str, str]:
    """Get the name for each plate that belongs to somebody.

    Args:
        config: The whole config. Plates in there count as well
        ruled_out: The id of a name that doesn't come into question
    """
    written = {
        normalize(plate): name
        for name, plates in (config.lpr.known_plates or {}).items()
        for plate in plates
        # others are patterns
        if re.fullmatch("[0-9A-Za-z -]+", plate)
    }
    entered = {
        text: name
        for text, (vehicle, name) in store.load_known().items()
        if vehicle != ruled_out
    }
    others = {
        text: name for text, name in written.items() if not _find_same(text, entered)
    }
    return {**others, **entered}


def _find_same(plate: str, owners: Mapping[str, str]) -> str | None:
    """Find the plate that can't be told apart from this one."""
    return next((text for text in owners if pool(text) == pool(plate)), None)


def _find_pattern(config: FrigateConfig, plate: str) -> str | None:
    """Find out whether a plate fits one of the patterns in the config."""
    for name, patterns in (config.lpr.known_plates or {}).items():
        for pattern in patterns:
            try:
                if re.fullmatch(pattern, plate):
                    return name
            except re.error:
                logger.warning("The plate of %s isn't a valid pattern", name)

    return None


def _check(config: FrigateConfig, text: str) -> str | None:
    """Apply the rules of the config to what a plate says.

    Returns:
        The plate, or None if it can't be one
    """
    rules = config.lpr

    try:
        for rule in rules.replace_rules:
            text = re.sub(rule.pattern, rule.replacement, text)

        if rules.format and not re.fullmatch(rules.format, text):
            return None
    except re.error:
        logger.warning("A rule for license plates isn't a valid pattern")

    return text if len(text) >= rules.min_plate_length else None


def _is_similar(text: str, other: str) -> bool:
    """Tell quickly whether it's worth it to compare two plates closely."""
    if abs(len(text) - len(other)) > 1:
        return False

    if len(text) != len(other):
        # a character is missing somewhere, so it's about what comes before and after it
        short, long = sorted((pool(text), pool(other)), key=len)
        return (
            sum(min(a != b, a != c) for a, b, c in zip(short, long, long[1:]))
            <= MAX_DIFFERENT
        )

    return sum(a != b for a, b in zip(pool(text), pool(other))) <= MAX_DIFFERENT


def _is_given(event: Event) -> bool:
    """Tell whether somebody has entered the name of a vehicle."""
    score = (event.data or {}).get("sub_label_score")
    return bool(event.sub_label) and score == changes.GIVEN


def _has_name_by_itself(event: Event) -> bool:
    """Tell whether a vehicle has got its name because of its plate."""
    return bool(event.sub_label) and not (_is_given(event) or event.sub_label in LOGOS)


def _find_vehicle(event: Event) -> int | None:
    """Get the id of the name that a vehicle has."""
    return _find_name(event.sub_label)


def _find_name(name: str | None) -> int | None:
    if not name:
        return None

    row = KnownName.get_or_none(KnownName.kind == VEHICLES, KnownName.name == name)
    return None if row is None else int(row.id)
