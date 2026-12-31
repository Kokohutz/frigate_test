"""Remembers what the tune-up has changed, to show what came of it and to go back."""

import copy
import logging
import os
import threading
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from frigate.const import CONFIG_DIR
from frigate.tune_up.advice import Kind
from frigate.tune_up.streams import smaller_streams, stream_name, stream_source
from frigate.util.builtin import flatten_config_data, split_config_key_path

logger = logging.getLogger(__name__)

STATE_FILE = os.path.join(CONFIG_DIR, "tune_up.json")

MAX_CHANGES = 50

# what ffmpeg has to know about streams that aren't RTSP
INPUT_PRESETS = {
    "http": "preset-http-reolink",
    "https": "preset-http-reolink",
    "rtmp": "preset-rtmp-generic",
}


class Change(BaseModel):
    """Something that was changed to save CPU time."""

    id: str
    kind: Kind
    camera: str
    params: dict[str, float]
    needs_restart: bool
    # seconds since 1970
    changed_at: float
    # percent of a core that the camera took before, and whether a device followed what
    # moves there for the server all that time, so that it took next to nothing
    cost_before: float
    was_followed: bool = False
    # settings by their path in the configuration, None for what isn't there. These can
    # contain a camera's password, so they aren't for anybody else
    before: dict[str, Any]
    after: dict[str, Any]


class State(BaseModel):
    """What has to survive a restart."""

    changes: list[Change] = Field(default_factory=list)
    # advice that somebody doesn't want to see again
    hidden: list[str] = Field(default_factory=list)


_STATE = TypeAdapter(State)


class ChangeLog:
    """Keeps the changes in a file."""

    def __init__(self, path: str | None = None) -> None:
        self.path = path or STATE_FILE
        self.lock = threading.Lock()
        self.state = self._load()

    def get(self, id: str) -> Change | None:
        """Get a change that can be taken back."""
        return next((c for c in self.state.changes if c.id == id), None)

    def add(self, change: Change) -> None:
        """Remember a change."""
        with self.lock:
            others = [c for c in self.state.changes if c.id != change.id]
            self.state.changes = [*others, change][-MAX_CHANGES:]
            self._save()

    def remove(self, id: str) -> None:
        """Forget a change."""
        with self.lock:
            self.state.changes = [c for c in self.state.changes if c.id != id]
            self._save()

    def hide(self, id: str, hidden: bool) -> None:
        """Remember whether somebody doesn't want to see an advice again."""
        with self.lock:
            others = [other for other in self.state.hidden if other != id]
            self.state.hidden = [*others, id] if hidden else others
            self._save()

    def _load(self) -> State:
        try:
            with open(self.path, "rb") as file:
                return _STATE.validate_json(file.read())
        except FileNotFoundError:
            return State()
        except (OSError, ValidationError) as e:
            logger.warning("Can't read what was tuned up: %s", type(e).__name__)
            return State()

    def _save(self) -> None:
        new_file = f"{self.path}.new"

        try:
            # nobody else has to read it
            handle = os.open(new_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)

            with open(handle, "wb") as file:
                file.write(_STATE.dump_json(self.state))

            os.replace(new_file, self.path)
        except OSError as e:
            logger.error("Can't remember what was tuned up: %s", e)


def values_at(saved: Mapping[str, Any], settings: dict[str, Any]) -> dict[str, Any]:
    """Get what the configuration has at the places that settings would change.

    Args:
        saved: The configuration as it's in the file
        settings: The settings

    Returns:
        The values by path, None for what isn't there
    """
    return {path: value_at(saved, path) for path in flatten_config_data(settings)}


def value_at(saved: Mapping[str, Any], path: str) -> Any:
    """Get what the configuration has at a path, None if there's nothing."""
    value: Any = saved

    for key in split_config_key_path(path):
        if not isinstance(value, Mapping) or key not in value:
            return None

        value = value[key]

    return value


def nested(values: Mapping[str, Any]) -> dict[str, Any]:
    """Turn values by path into nested settings."""
    settings: dict[str, Any] = {}

    for path, value in values.items():
        *parents, name = split_config_key_path(path)
        place = settings

        for parent in parents:
            place = place.setdefault(parent, {})

        place[name] = value

    return settings


def use_smaller_stream(
    saved: Mapping[str, Any],
    camera: str,
    attempt: int,
    stream_size: tuple[int, int],
    detect_size: tuple[int, int],
) -> dict[str, Any] | None:
    """Get the settings that make detection use a smaller stream of a camera.

    Everything is taken from the file instead of from the running configuration, where
    names of secrets have been replaced by the secrets themselves.

    Args:
        saved: The configuration as it's in the file
        camera: The camera's name
        attempt: Which one of the addresses that there could be is the right one
        stream_size: Width and height of the smaller stream
        detect_size: Width and height of the pictures that detection looks at so far

    Returns:
        The camera's new settings, None if it isn't clear how to do it
    """
    config = (saved.get("cameras") or {}).get(camera) or {}
    inputs = copy.deepcopy((config.get("ffmpeg") or {}).get("inputs") or [])
    current = next((i for i in inputs if "detect" in (i.get("roles") or [])), None)

    if current is None or _has_pixel_coordinates(config):
        return None

    streams = (saved.get("go2rtc") or {}).get("streams") or {}
    path = str(current["path"])
    source = stream_source(streams, path)
    addresses = smaller_streams(source)

    if attempt >= len(addresses):
        return None

    address = addresses[attempt]
    smaller = {"path": address, "roles": ["detect"]}
    known = stream_name(streams, address) if source != path else None
    preset = INPUT_PRESETS.get(address.partition("://")[0])

    if known is not None:
        # go2rtc gets it from the camera already
        smaller["path"] = path.rpartition("/")[0] + f"/{known}"

    if source == path or known is not None:
        # it comes from the same place
        options = {"input_args", "hwaccel_args"}
    else:
        options = {"hwaccel_args"}

        if preset is not None:
            smaller["input_args"] = preset

    smaller |= {name: current[name] for name in options if name in current}
    existing = next((i for i in inputs if i.get("path") == smaller["path"]), None)
    current["roles"] = [role for role in current["roles"] if role != "detect"]

    if existing is not None:
        existing["roles"] = [*(existing.get("roles") or []), "detect"]
    elif current["roles"]:
        inputs.append(smaller)
    else:
        inputs[inputs.index(current)] = smaller

    inputs = [i for i in inputs if i["roles"]]

    settings: dict[str, Any] = {"ffmpeg": {"inputs": inputs}}
    detect = {**(saved.get("detect") or {}), **(config.get("detect") or {})}
    # without a size in the configuration, it's that of the stream
    new_size = stream_size

    if detect.get("width") and detect.get("height"):
        new_size = detect_size

        if stream_size[0] < detect_size[0]:
            # some cameras squeeze the picture into a small stream, so the proportions
            # are those that it had before
            height = detect_size[1] * stream_size[0] / detect_size[0]
            new_size = stream_size[0], 2 * round(height / 2)
            settings["detect"] = {"width": new_size[0], "height": new_size[1]}

    if new_size != detect_size:
        factor = new_size[0] * new_size[1] / (detect_size[0] * detect_size[1])
        _scale_filters(saved, config, factor, settings)

    return settings


def _scale_filters(
    saved: Mapping[str, Any],
    config: Mapping[str, Any],
    factor: float,
    settings: dict[str, Any],
) -> None:
    """Add a camera's limits for the size of objects for pictures of another size."""
    # those that are for all cameras stay right for the others
    everywhere = (saved.get("objects") or {}).get("filters") or {}
    own = (config.get("objects") or {}).get("filters") or {}
    filters = _scaled(
        {
            label: {**(everywhere.get(label) or {}), **(own.get(label) or {})}
            for label in {**everywhere, **own}
        },
        factor,
    )

    if filters:
        settings["objects"] = {"filters": filters}

    for name, zone in (config.get("zones") or {}).items():
        filters = _scaled((zone or {}).get("filters") or {}, factor)

        if filters:
            settings.setdefault("zones", {})[name] = {"filters": filters}


def _scaled(filters: Mapping[str, Any], factor: float) -> dict[str, Any]:
    """Get those limits for the size of objects that depend on the size of the picture."""
    scaled: dict[str, Any] = {}

    for label, limits in filters.items():
        for name in ("min_area", "max_area"):
            area = (limits or {}).get(name)

            # up to one it's a share of the picture
            if isinstance(area, int | float) and area > 1:
                scaled.setdefault(label, {})[name] = round(area * factor)

    return scaled


def _has_pixel_coordinates(config: Mapping[str, Any]) -> bool:
    """Whether a zone or a mask was drawn on a picture of a certain size."""

    def is_in_pixels(value: Any) -> bool:
        if isinstance(value, str):
            value = value.split(",")

        if not isinstance(value, list):
            return False

        try:
            return any(float(number) > 1 for number in value)
        except (TypeError, ValueError):
            return any(is_in_pixels(item) for item in value)

    def look(section: Any) -> bool:
        if isinstance(section, Mapping):
            return any(
                is_in_pixels(value)
                if key in ("coordinates", "mask") and not isinstance(value, Mapping)
                else look(value)
                for key, value in section.items()
            )

        return False

    return any(look(config.get(name)) for name in ("zones", "motion", "objects"))
