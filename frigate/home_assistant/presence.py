"""Keeps track of who is in front of the cameras, and since when."""

from collections.abc import Collection, Iterator
from dataclasses import dataclass
from typing import Any

# Seconds that somebody may be out of sight and still counts as having stayed. The
# detection can lose sight of them for a moment
GRACE = 5.0

# If somebody comes into sight then who's no further away than so many times their size,
# it's the same one again
_REACH = 0.6

# Until how many seconds, which steps are fine enough. Each value is kept in Home
# Assistant's history, and a car can be parked for weeks
_STEPS = ((60, 5), (600, 15), (3600, 60))
_LONG_STEP = 600


@dataclass(frozen=True)
class Stay:
    """Whether a kind of object is somewhere at a certain moment."""

    count: int
    # for how many seconds one of them has been there
    seconds: int
    # whether that's long
    is_long: bool


@dataclass
class _Spell:
    since: float
    # when the last one was seen, None while somebody is there
    gone: float | None = None


@dataclass
class _Visitor:
    label: str
    since: float
    zones: dict[str, float]
    # left, top, right and bottom
    box: tuple[float, float, float, float] | None


class Presence:
    """Who is in front of one camera."""

    def __init__(self) -> None:
        self._visitors: dict[str, _Visitor] = {}
        # those who are out of sight, and since when
        self._lost: list[tuple[float, _Visitor]] = []
        # by label and zone, None for the whole picture
        self._spells: dict[tuple[str, str | None], _Spell] = {}

    @property
    def is_idle(self) -> bool:
        """Tell whether nothing changes unless somebody comes."""
        return not self._spells

    def update(self, objects: Collection[dict[str, Any]], now: float) -> bool:
        """Take note of who is there now, and tell whether that has changed."""
        visitors: dict[str, _Visitor] = {}
        has_changed = len(objects) != len(self._visitors)
        ids = {one["id"] for one in objects}
        self._lost = [(at, who) for at, who in self._lost if now - at <= GRACE] + [
            (now, who) for id, who in self._visitors.items() if id not in ids
        ]

        for one in objects:
            label = one["label"].replace("-verified", "")
            box = tuple(one["box"]) if one.get("box") else None
            since = min(now, one.get("start_time") or now)
            before = self._visitors.get(one["id"])

            if before is None and (again := self._find(label, box)):
                before = again
                since = min(since, again.since)
            elif before is not None:
                since = min(since, before.since)

            known = before.zones if before else {}
            zones = {zone: known.get(zone, now) for zone in one["current_zones"]}
            visitors[one["id"]] = _Visitor(label, since, zones, box)

            if (
                one["id"] not in self._visitors
                or before is None
                or before.label != label
                or before.zones.keys() != zones.keys()
            ):
                has_changed = True

        self._visitors = visitors
        self._hand_over(now)

        if has_changed:
            self._note(now)

        return has_changed

    def _find(
        self, label: str, box: tuple[float, float, float, float] | None
    ) -> _Visitor | None:
        """Find who was lost at a place, as the detection can take them for new ones."""
        if box is None:
            return None

        distance, index = min(
            (
                (_get_distance(who.box, box), index)
                for index, (_, who) in enumerate(self._lost)
                if who.label == label and who.box is not None
            ),
            default=(_REACH, -1),
        )
        return self._lost.pop(index)[1] if distance < _REACH else None

    def _hand_over(self, now: float) -> None:
        """Go on with those who already stand where others were lost just now.

        The tracking can wait for somebody for a while who has long become a new one.
        """
        for at, who in list(self._lost):
            if at != now or who.box is None:
                continue

            for other in self._visitors.values():
                if (
                    other.label == who.label
                    and other.since > who.since
                    and other.box is not None
                    and _get_distance(who.box, other.box) < _REACH
                ):
                    other.since = who.since
                    other.zones = {
                        zone: min(since, who.zones.get(zone, since))
                        for zone, since in other.zones.items()
                    }
                    self._lost.remove((at, who))
                    break

    def _note(self, now: float) -> None:
        there: dict[tuple[str, str | None], float] = {}

        for label, zone, since in self._list():
            place = label, zone
            there[place] = min(since, there.get(place, since))

        for place, since in there.items():
            spell = self._spells.get(place)

            if spell is None or _is_over(spell, now):
                self._spells[place] = _Spell(since)
            elif spell.gone is None:
                # if the first one leaves, it goes on with the next one
                spell.since = since
            else:
                spell.since, spell.gone = min(since, spell.since), None

        for place, spell in self._spells.items():
            if place not in there and spell.gone is None:
                spell.gone = now

    def _list(self) -> Iterator[tuple[str, str | None, float]]:
        for visitor in self._visitors.values():
            yield visitor.label, None, visitor.since

            for zone, since in visitor.zones.items():
                yield visitor.label, zone, since

    def get(self, label: str, zone: str | None, now: float, long: int) -> Stay:
        """Get whether somebody is there, or in one of the zones.

        Args:
            label: What kind of object
            zone: Which zone, None for the whole picture
            now: The time
            long: After how many seconds they count as staying
        """
        spell = self._spells.get((label, zone))

        if spell is not None and _is_over(spell, now):
            del self._spells[label, zone]
            spell = None

        if spell is None:
            return Stay(0, 0, False)

        passed = max(0.0, now - spell.since)
        is_long = passed >= long
        return Stay(
            count=sum(
                1
                for visitor in self._visitors.values()
                if visitor.label == label and (zone is None or zone in visitor.zones)
            ),
            # so it says at least that as soon as they count as staying
            seconds=max(_round(passed), long if is_long else 0),
            is_long=is_long,
        )


def _get_distance(
    a: tuple[float, float, float, float], b: tuple[float, float, float, float]
) -> float:
    """Get how far apart two boxes are, as a multiple of their size."""
    size = max(1, *(box[i + 2] - box[i] for box in (a, b) for i in (0, 1)))
    # the lower edge is where somebody stands
    return max(abs(a[0] + a[2] - b[0] - b[2]) / 2, abs(a[3] - b[3])) / size


def _is_over(spell: _Spell, now: float) -> bool:
    return spell.gone is not None and now - spell.gone > GRACE


def _round(seconds: float) -> int:
    step = next((step for limit, step in _STEPS if seconds < limit), _LONG_STEP)
    return int(seconds // step) * step
