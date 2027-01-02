"""Shows what a rule would have told people about in the last days."""

import time
from collections import Counter
from collections.abc import Callable, Collection
from datetime import datetime, timedelta
from operator import itemgetter
from typing import Any

from peewee import fn

from frigate.config import FrigateConfig
from frigate.config.messages import MessageRuleConfig
from frigate.messages.findings import Finding
from frigate.messages.history import get_cameras, load_sightings
from frigate.messages.rules import Quiets, Rule, Sighting, get_timezone
from frigate.messages.texts import tell_finding
from frigate.models import Event
from frigate.sounds.kinds import SoundEnum

# how many days it looks back, with today
DAYS = 7
# This also runs on small servers, so it doesn't go on forever if there's a lot
MOST_OBJECTS = 5000
LONGEST = 3.0
# how many messages it shows
MOST_SHOWN = 12

PERSON = "person"


def preview(
    config: FrigateConfig,
    settings: MessageRuleConfig,
    find_strangers: Callable[[Collection[str]], set[str]],
) -> dict[str, Any]:
    """Apply a rule to what's stored.

    Args:
        config: The settings of everything else
        settings: The rule, which may not be saved yet
        find_strangers: Tells who of some tracked objects is nobody with a name

    Returns:
        How many messages there would have been on each day, and the last ones
    """
    timezone = get_timezone(config)
    rule = Rule(settings, timezone)
    cameras = get_cameras(config, rule)
    now = time.time()
    today = datetime.fromtimestamp(now, timezone).date()
    days = [today - timedelta(days=ago) for ago in reversed(range(DAYS))]
    midnight = datetime.min.time()
    since = datetime.combine(days[0], midnight, timezone).timestamp()

    sightings: list[Sighting] = []
    deadline = time.monotonic() + LONGEST

    for sighting in load_sightings(config, rule, since, now):
        if len(sightings) >= MOST_OBJECTS or time.monotonic() > deadline:
            # everything before is missing
            since = sightings[-1].start
            break

        sightings.append(sighting)

    if settings.strangers:
        unnamed = [one.id for one in sightings if one.label == PERSON and not one.name]
        strangers = find_strangers(unnamed)
        sightings = [one._replace(is_stranger=one.id in strangers) for one in sightings]

    judge = _find_absences if settings.nobody else _find_messages
    found, messages = judge(config, rule, sightings, since, now)

    def count(moments: list[float]) -> Counter[str]:
        return Counter(
            datetime.fromtimestamp(moment, timezone).date().isoformat()
            for moment in moments
        )

    found_by_day = count(found)
    messages_by_day = count([message["time"] for message in messages])
    return {
        "since": since,
        # there may be nothing older because the cameras are new
        "known_since": Event.select(fn.MIN(Event.start_time))
        .where(
            Event.camera << cameras,
            # or because nobody has listened to them before
            *(_is_sound() if settings.sounds else ()),
        )
        .scalar(),
        "days": [
            {
                "date": day.isoformat(),
                "found": found_by_day[day.isoformat()],
                "messages": messages_by_day[day.isoformat()],
            }
            for day in days
        ],
        "count": len(messages),
        "messages": messages[: -MOST_SHOWN - 1 : -1],
    }


def _is_sound() -> tuple[Any, ...]:
    return (
        # there are far fewer of them, and this is faster
        Event.label << [sound.value for sound in SoundEnum],
        fn.json_extract(Event.data, "$.type") == "audio",
    )


def _find_messages(
    config: FrigateConfig,
    rule: Rule,
    sightings: list[Sighting],
    since: float,
    now: float,
) -> tuple[list[float], list[dict[str, Any]]]:
    """Get when the rule would have had something to tell, and the messages about it."""
    moments = [
        (moment, sighting)
        for sighting in sightings
        for moment in rule.moments_of(sighting, config.cameras[sighting.camera])
        if since <= moment <= now
    ]
    moments.sort(key=itemgetter(0))
    quiets = Quiets(rule.config)
    first: dict[str, float] = {}
    told: set[str] = set()
    messages = []

    for moment, sighting in moments:
        first.setdefault(sighting.id, moment)

        if sighting.id in told:
            continue

        quiet = quiets.get(sighting.label)
        more = quiet.ask(sighting.camera, sighting.id, moment)

        if more is not None:
            told.add(sighting.id)
            messages.append(_describe(config, rule, sighting, moment, more))

    return list(first.values()), messages


def _describe(
    config: FrigateConfig, rule: Rule, sighting: Sighting, moment: float, more: int
) -> dict[str, Any]:
    finding = Finding(
        rule=rule.config,
        camera=sighting.camera,
        object_id=sighting.id,
        label=sighting.label,
        name=sighting.name,
        plate=sighting.plate,
        time=moment,
        unusual=sighting.unusual,
        looks=sighting.looks,
        more=more,
    )
    return {
        "time": moment,
        "id": sighting.id,
        "camera": sighting.camera,
        "label": sighting.label,
        "name": sighting.name,
        "plate": sighting.plate,
        "text": tell_finding(config, finding),
    }


def _find_absences(
    config: FrigateConfig,
    rule: Rule,
    sightings: list[Sighting],
    since: float,
    now: float,
) -> tuple[list[float], list[dict[str, Any]]]:
    """Get when the rule's time ended, and each time that nobody had come."""
    times = [
        (start, end) for start, end in rule.hours.between(since, now) if start >= since
    ]
    # who was there at some time, apart from what they did
    relevant = [
        sighting
        for sighting in sightings
        if rule.is_for(config.cameras[sighting.camera], sighting.label)
    ]
    absences = [
        {"time": end, "start": start}
        for start, end in times
        if not any(
            sighting.start < end
            and sighting.end >= start
            and rule.was_there(sighting, config.cameras[sighting.camera], start, end)
            for sighting in relevant
        )
    ]
    return [end for _, end in times], absences
