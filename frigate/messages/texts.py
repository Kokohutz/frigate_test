"""Says in words what has happened."""

from collections.abc import Collection, Mapping, Sequence
from datetime import datetime

from titlecase import titlecase

from frigate.config import CameraConfig, FrigateConfig
from frigate.config.ui import TimeFormatEnum
from frigate.habits.keeper import tell as tell_unusual
from frigate.messages.findings import Absence, Finding
from frigate.messages.rules import DAY, HOUR, MINUTE, get_timezone
from frigate.parcels.kinds import LEFT, TAKEN
from frigate.pictures.kinds import ANIMAL, COLOR, TYPE
from frigate.sounds.kinds import get_name

# a camera that didn't work for less than this share of the time doesn't matter
SMALL_GAP = 0.05

PACKAGES = {LEFT: "Package left", TAKEN: "Package taken"}


def format_label(label: str) -> str:
    return str(titlecase(label.replace("_", " ")))


def format_time(config: FrigateConfig, moment: float) -> str:
    """Write a time of the day the way people are used to."""
    local = datetime.fromtimestamp(moment, get_timezone(config))

    if config.ui.time_format == TimeFormatEnum.hours12:
        return local.strftime("%I:%M %p").lstrip("0")

    return local.strftime("%H:%M")


def format_duration(seconds: float) -> str:
    """Write how long something takes, in the largest unit that fits."""
    for unit, name in ((DAY, "day"), (HOUR, "hour"), (MINUTE, "minute")):
        if seconds >= 2 * unit or seconds == unit:
            return _count(int(seconds // unit), name)

    return _count(int(seconds), "second")


def _count(number: int, name: str) -> str:
    return f"{number} {name}{'' if number == 1 else 's'}"


def _join(names: Sequence[str], word: str) -> str:
    return f" {word} ".join(filter(None, [", ".join(names[:-1]), *names[-1:]]))


def tell_kind(label: str, looks: Mapping[str, str]) -> str:
    """Say what it is, like a red pickup."""
    kind = looks.get(TYPE) or looks.get(ANIMAL) or label.replace("_", " ")
    return f"{looks[COLOR]} {kind}" if COLOR in looks else kind


def tell_who(
    label: str,
    name: str | None,
    plate: str | None,
    logos: Collection[str],
    looks: Mapping[str, str] | None = None,
) -> str:
    """Say who or what it is.

    Args:
        label: What was detected
        name: Who was recognized, or the logo on it
        plate: Its number plate
        logos: The names that are logos, such as those of delivery services
        looks: Its color and type, or what kind of animal it is, if that's known
    """
    who = tell_kind(label, looks).capitalize() if looks else format_label(label)
    more = [plate] if plate else []

    if name in logos:
        more.append(format_label(str(name)))
    elif name:
        who = name.replace("_", " ")

    more = [one for one in more if one.casefold() != who.casefold()]
    return f"{who} ({', '.join(more)})" if more else who


def tell_where(camera: CameraConfig, zones: Collection[str]) -> str:
    """Say where that is."""
    names = [
        camera.zones[zone].get_formatted_name(zone)
        for zone in zones
        if zone in camera.zones
    ]
    where = camera.get_formatted_name()
    return f"{where} ({', '.join(names)})" if names else where


def tell_finding(config: FrigateConfig, finding: Finding) -> str:
    """Say who did what a rule is about, or what could be heard."""
    rule = finding.rule

    if rule.sounds:
        who = f"{get_name(finding.label)} heard"
    elif finding.label in PACKAGES:
        who = PACKAGES[finding.label]
    elif rule.strangers and finding.label == "person":
        who = "Somebody unknown"
    elif rule.strangers:
        kind = tell_kind(finding.label, finding.looks).lower()
        who = f"Unknown {kind}" + (f" ({finding.plate})" if finding.plate else "")
    else:
        who = tell_who(
            finding.label,
            finding.name,
            finding.plate,
            config.all_attribute_logos,
            finding.looks,
        )

    where = tell_where(config.cameras[finding.camera], finding.zones)
    stays = f" for {format_duration(rule.stays)}" if rule.stays else ""
    lines = [f"{who} at {where}{stays}, {format_time(config, finding.time)}"]

    if finding.unusual:
        lines.append(f"{tell_unusual({'label': finding.label, **finding.unusual})}.")

    if finding.more:
        lines.append(f"{finding.more} more since the last message.")

    return "\n".join(lines)


def tell_absence(config: FrigateConfig, absence: Absence) -> str:
    """Say that nobody did what a rule is about."""
    rule = absence.rule
    cameras = [config.cameras[name] for name in rule.cameras if name in config.cameras]

    if rule.line:
        did, did_not = "crossed the line", "didn't cross the line"
    elif rule.area:
        did, did_not = "was in the marked area", "wasn't in the marked area"
    else:
        did, did_not = "was seen", "wasn't seen"

    if absence.nameless:
        # they may have been there, so only this is certain
        did, did_not = "was recognized", "wasn't recognized"

    match rule.names, rule.objects:
        case [name], _:
            who = f"{name} {did_not}"
        case [_, *_], _:
            who = f"Neither {_join(rule.names, 'nor')} {did}"
        case _, [] | ["person"]:
            who = f"Nobody {did}"
        case _, labels:
            who = f"No {_join([one.replace('_', ' ') for one in labels], 'or')} {did}"

    if len(cameras) == 1:
        where = f" at {tell_where(cameras[0], rule.zones)}"
    elif cameras:
        names = [camera.get_formatted_name() for camera in cameras]
        where = f" at {_join(names, 'or')}"
    else:
        where = ""

    stays = f" for {format_duration(rule.stays)}" if rule.stays else ""
    start, end = (format_time(config, time) for time in (absence.start, absence.end))
    text = f"{who}{where}{stays} between {start} and {end}."

    if absence.nameless:
        *others, last = absence.nameless
        often = {0: "", 1: " twice"}.get(len(others), f" {len(others) + 1} times")
        when = f"{'the last time ' if others else ''}at {format_time(config, last)}"
        text += f"\nSomebody without a name was there{often}, {when}."

    if absence.gap > SMALL_GAP * (absence.end - absence.start):
        what = "The camera was" if len(cameras) == 1 else "Cameras were"
        text += f"\n{what} off for {format_duration(absence.gap)} of that time."

    return text
