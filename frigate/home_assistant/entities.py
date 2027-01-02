"""Describes the cameras in the way that Home Assistant expects.

There's one message for each device, which lists all of its entities. What they show is
in a second message, as JSON with one value for each entity.
See https://www.home-assistant.io/integrations/mqtt/#mqtt-discovery
"""

import re
from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

from frigate.config import CameraConfig, FrigateConfig
from frigate.detectors.detector_config import NON_LOGO_ATTRIBUTES
from frigate.messages.texts import PACKAGES
from frigate.sounds.kinds import get_name
from frigate.version import VERSION

Component = dict[str, Any]

ALERT_KINDS = ("alert", "detection")

# which sign says that something is there. The others get a plain one
_ICONS = {
    "person": "mdi:human",
    "car": "mdi:car",
    "truck": "mdi:truck",
    "bus": "mdi:bus",
    "bicycle": "mdi:bicycle",
    "motorcycle": "mdi:motorbike",
    "dog": "mdi:dog",
    "cat": "mdi:cat",
    "bird": "mdi:bird",
    "package": "mdi:package-variant-closed",
}


@dataclass(frozen=True)
class Device:
    """Something that appears as a device in Home Assistant."""

    id: str
    about: dict[str, Any]
    components: dict[str, Component]
    # which topics keep their last message, so they have to be emptied to remove it
    topics: tuple[str, ...] = ()
    # by the key of the component, which kind of object it's about, and in which zone
    watched: dict[str, tuple[str, str | None]] = field(default_factory=dict)


def slug(text: str) -> str:
    """Turn a name into one that ids can have."""
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_") or "x"


def base_topic(config: FrigateConfig) -> str:
    return f"{config.mqtt.topic_prefix}/home_assistant"


def camera_topic(config: FrigateConfig, camera: str) -> str:
    return f"{base_topic(config)}/{camera}"


def discovery_topic(config: FrigateConfig, device_id: str) -> str:
    return f"{config.home_assistant.discovery_prefix}/device/{device_id}/config"


def get_address(config: FrigateConfig) -> str:
    """Get where the web app is, empty if nobody has said that."""
    return config.home_assistant.address or config.messages.address


def shown_cameras(config: FrigateConfig) -> list[str]:
    chosen = config.home_assistant.cameras
    return [
        name
        for name, camera in config.cameras.items()
        if camera.enabled_in_config and (not chosen or name in chosen)
    ]


def tracked_labels(camera: CameraConfig) -> list[str]:
    return [label for label in camera.objects.track if label not in NON_LOGO_ATTRIBUTES]


def get_sounds(camera: CameraConfig, has_microphone: bool = True) -> list[str]:
    """Get what somebody listens for at a camera: the server, or others for it.

    Args:
        camera: Its settings
        has_microphone: Whether it sends sound. Others listen to every camera unless
            somebody turns that off, so without this, there would be many without any use
    """
    return list(
        dict.fromkeys(
            [
                *(camera.audio.listen if camera.audio.enabled_in_config else []),
                *(
                    camera.sounds.listen
                    if camera.sounds.enabled and has_microphone
                    else []
                ),
            ]
        )
    )


def describe_places(config: FrigateConfig) -> list[dict[str, Any]]:
    """Get what cameras look for and where, and the entities that tell about it."""
    places = []

    for name in shown_cameras(config):
        device = _describe_camera(config, name)

        for key, (label, zone) in device.watched.items():
            places.append(
                {
                    "camera": name,
                    "label": label,
                    "zone": zone,
                    **{
                        part: device.components[f"{key}_{part}"]["default_entity_id"]
                        for part in ("occupancy", "stays", "time")
                    },
                    "picture": (
                        device.components["picture"]["default_entity_id"]
                        if "picture" in device.components
                        else None
                    ),
                }
            )

    return places


def describe_devices(
    config: FrigateConfig, silent: Collection[str] = ()
) -> list[Device]:
    """Get everything that should be in Home Assistant right now.

    Args:
        config: The whole config
        silent: The names of cameras without a microphone
    """
    if not config.home_assistant.enabled:
        return []

    return [
        _describe_system(config),
        *(
            _describe_camera(config, name, name not in silent)
            for name in shown_cameras(config)
        ),
    ]


def discovery_message(config: FrigateConfig, device: Device) -> dict[str, Any]:
    prefix = config.mqtt.topic_prefix
    return {
        "device": device.about,
        "origin": {"name": "Frigate", "sw_version": VERSION},
        "availability": [
            {
                "topic": f"{prefix}/available",
                # "stopped" is said there, too
                "value_template": "{{ 'online' if value == 'online' else 'offline' }}",
            }
        ],
        "components": device.components,
    }


class _Builder:
    """Collects the entities of a device."""

    def __init__(self, device_id: str, name: str, state_topic: str) -> None:
        self.device_id = device_id
        self.name = name
        self.state_topic = state_topic
        self.components: dict[str, Component] = {}

    def add(
        self, platform: str, key: str, name: str | None, **options: Any
    ) -> Component:
        """Add an entity.

        Without a name, it's called like the device.
        """
        entity = f"{self.name}_{key}" if name else self.name
        component = {
            "platform": platform,
            "unique_id": f"{self.device_id}_{key}",
            "default_entity_id": f"{platform}.{entity}",
            "name": name,
            **options,
        }
        self.components[key] = component
        return component

    def add_state(self, platform: str, key: str, name: str, **options: Any) -> None:
        """Add an entity that shows a value of the device's state."""
        self.add(
            platform,
            key,
            name,
            state_topic=self.state_topic,
            value_template=f"{{{{ value_json['{key}'] }}}}",
            **options,
        )


def _system_id(config: FrigateConfig) -> str:
    # there can be more than one Frigate, but each one has its own prefix
    return f"{slug(config.mqtt.topic_prefix)}_nvr"


def _describe_system(config: FrigateConfig) -> Device:
    prefix = config.mqtt.topic_prefix
    device_id = _system_id(config)
    topic = f"{base_topic(config)}/state"
    builder = _Builder(device_id, slug(prefix), topic)
    diagnostic: dict[str, Any] = {"entity_category": "diagnostic"}
    percent = {
        "unit_of_measurement": "%",
        "state_class": "measurement",
        "suggested_display_precision": 0,
        **diagnostic,
    }
    builder.add_state("sensor", "cpu", "CPU", icon="mdi:cpu-64-bit", **percent)
    builder.add_state("sensor", "memory", "Memory", icon="mdi:memory", **percent)
    builder.add_state("sensor", "disk", "Disk", icon="mdi:harddisk", **percent)
    builder.add_state(
        "sensor",
        "started",
        "Running since",
        device_class="timestamp",
        **diagnostic,
    )
    builder.add(
        "button",
        "restart",
        "Restart",
        command_topic=f"{prefix}/restart",
        payload_press="restart",
        device_class="restart",
        entity_category="config",
        # nobody should do that by accident
        enabled_by_default=False,
    )

    if config.notifications.enabled_in_config or any(
        camera.notifications.enabled_in_config for camera in config.cameras.values()
    ):
        _add_switch(builder, f"{prefix}/notifications", "notifications", "Messages")

    about: dict[str, Any] = {
        "identifiers": [device_id],
        "name": "Frigate" if prefix == "frigate" else f"Frigate ({prefix})",
        "manufacturer": "Frigate",
        "model": "NVR",
        "sw_version": VERSION,
    }

    if address := get_address(config):
        about["configuration_url"] = address

    return Device(device_id, about, builder.components, (topic,))


def _describe_camera(
    config: FrigateConfig, name: str, has_microphone: bool = True
) -> Device:
    camera = config.cameras[name]
    prefix = config.mqtt.topic_prefix
    topic = camera_topic(config, name)
    device_id = f"{_system_id(config)}_{name}"
    builder = _Builder(device_id, slug(name), f"{topic}/state")
    topics = [f"{topic}/state"]
    watched: dict[str, tuple[str, str | None]] = {}

    if config.home_assistant.pictures:
        builder.add("camera", "picture", None, topic=f"{topic}/picture")
        topics.append(f"{topic}/picture")

    builder.add(
        "event",
        "alert",
        "Alert",
        state_topic=f"{topic}/alert",
        event_types=list(ALERT_KINDS),
        icon="mdi:bell-alert",
    )
    builder.add_state("binary_sensor", "motion", "Motion", device_class="motion")
    builder.add_state(
        "binary_sensor",
        "online",
        "Online",
        device_class="connectivity",
        entity_category="diagnostic",
    )

    for label in tracked_labels(camera):
        _add_presence(builder, watched, label, None, _speak(label), slug(label))

        if camera.mqtt.enabled:
            builder.add(
                "image",
                f"{slug(label)}_picture",
                f"Last {label}",
                image_topic=f"{prefix}/{name}/{label}/snapshot",
                content_type="image/jpeg",
            )

    for zone_name, zone in camera.zones.items():
        labels = [label for label in zone.objects if label in camera.objects.track]

        for label in labels or tracked_labels(camera):
            if label not in NON_LOGO_ATTRIBUTES:
                _add_presence(
                    builder,
                    watched,
                    label,
                    zone_name,
                    f"{zone.get_formatted_name(zone_name)}: {label}",
                    f"zone_{slug(zone_name)}_{slug(label)}",
                )

    for label in get_sounds(camera, has_microphone):
        builder.add_state(
            "binary_sensor",
            f"sound_{slug(label)}",
            f"{get_name(label)} heard",
            device_class="sound",
        )

    if camera.face_recognition.enabled or config.people.enabled:
        builder.add_state(
            "sensor", "face", "Last known face", icon="mdi:face-recognition"
        )

    if camera.lpr.enabled or camera.plates.enabled:
        builder.add_state(
            "sensor", "plate", "Last number plate", icon="mdi:card-text-outline"
        )

    if camera.packages.enabled:
        for label, title in PACKAGES.items():
            builder.add_state(
                "sensor",
                label,
                f"Last {title.lower()}",
                device_class="timestamp",
                icon=_ICONS["package"],
            )

    commands = f"{prefix}/{name}"
    _add_switch(builder, f"{commands}/enabled", "enabled", "Camera", "mdi:cctv")
    _add_switch(builder, f"{commands}/detect", "detect", "Detection", "mdi:motion")
    _add_switch(
        builder, f"{commands}/snapshots", "snapshots", "Snapshots", "mdi:image-multiple"
    )

    # What's off in the settings can't be turned on from outside
    if camera.record.enabled_in_config:
        _add_switch(
            builder,
            f"{commands}/recordings",
            "recordings",
            "Recording",
            "mdi:record-rec",
        )

    if camera.review.alerts.enabled_in_config:
        _add_switch(
            builder, f"{commands}/review_alerts", "alerts", "Alerts", "mdi:bell"
        )

    if camera.audio.enabled_in_config:
        _add_switch(
            builder, f"{commands}/audio", "audio", "Listening", "mdi:microphone"
        )

    if camera.onvif.autotracking.enabled_in_config:
        _add_switch(
            builder,
            f"{commands}/ptz_autotracker",
            "autotracker",
            "Follow by itself",
            "mdi:target-account",
        )

    if camera.notifications.enabled_in_config:
        _add_switch(
            builder,
            f"{commands}/notifications",
            "notifications",
            "Messages",
            "mdi:cellphone-message",
        )

    about: dict[str, Any] = {
        "identifiers": [device_id],
        "name": camera.get_formatted_name(),
        "manufacturer": "Frigate",
        "model": "Camera",
        "via_device": _system_id(config),
    }

    if address := get_address(config):
        about["configuration_url"] = f"{address}/#{quote(name)}"

    return Device(device_id, about, builder.components, tuple(topics), watched)


def _add_presence(
    builder: _Builder,
    watched: dict[str, tuple[str, str | None]],
    label: str,
    zone: str | None,
    title: str,
    key: str,
) -> None:
    """Add whether somebody is there, how many, for how long and if they stay."""
    icon = _ICONS.get(label, "mdi:eye")
    watched[key] = (label, zone)
    builder.add_state(
        "binary_sensor", f"{key}_occupancy", title, device_class="occupancy"
    )
    builder.add_state("binary_sensor", f"{key}_stays", f"{title} stays", icon=icon)
    builder.add_state(
        "sensor",
        f"{key}_time",
        f"{title} there for",
        device_class="duration",
        unit_of_measurement="s",
        suggested_display_precision=0,
        icon="mdi:timer-outline",
    )
    builder.add_state(
        "sensor",
        f"{key}_count",
        f"{title} count",
        state_class="measurement",
        icon=icon,
    )


def _add_switch(
    builder: _Builder, topic: str, key: str, name: str, icon: str = "mdi:bell"
) -> None:
    builder.add(
        "switch",
        key,
        name,
        state_topic=f"{topic}/state",
        command_topic=f"{topic}/set",
        icon=icon,
        entity_category="config",
    )


def _speak(label: str) -> str:
    text = label.replace("_", " ")
    return text[:1].upper() + text[1:]
