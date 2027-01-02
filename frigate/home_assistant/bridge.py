"""Tells Home Assistant what happens, in messages that it understands by itself."""

import json
import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Protocol

import cv2
import numpy as np

from frigate.comms.base_communicator import Communicator
from frigate.comms.mqtt import MqttSession
from frigate.config import FrigateConfig
from frigate.const import RECORD_DIR
from frigate.home_assistant import memory as memory_file
from frigate.home_assistant.entities import (
    ALERT_KINDS,
    Device,
    base_topic,
    camera_topic,
    describe_devices,
    discovery_message,
    discovery_topic,
    get_address,
    shown_cameras,
    slug,
)
from frigate.home_assistant.memory import SentDevice
from frigate.home_assistant.presence import Presence
from frigate.messages.messenger import get_page
from frigate.parcels.kinds import LEFT, TAKEN
from frigate.sounds.kinds import get_name
from frigate.sounds.microphones import find_microphones

logger = logging.getLogger(__name__)

# seconds between two looks at whether something has changed by itself
TICK = 1.0
# seconds that changes are collected for
SHORT_WAIT = 0.2
# There's a new picture if something happens, but not more often than that
PICTURE_PAUSE = 2.0
PICTURE_WIDTH = 960
PICTURE_QUALITY = 75
MOST_ALERTS = 20
# seconds after which an alert that still waits for a connection isn't news any more
OLD_ALERT = 120.0
# A sound shows for so many seconds at least. Those that were found in a recording may be
# over by the time anybody knows about them, and nobody would see them otherwise
SHORTEST_SOUND = 10.0
# who was there longer ago than this isn't news any more, the same as for messages
LATE_NEWS = 3 * 3600.0
# seconds until it's checked again which cameras have a microphone
MICROPHONE_INTERVAL = 300.0


class Broker(Protocol):
    """The part of the dispatcher that sends messages by MQTT."""

    def get_mqtt_session(self) -> MqttSession | None:
        """Get the connection to the MQTT broker, None without one."""

    def publish_mqtt_absolute(
        self, full_topic: str, payload: Any, retain: bool = False
    ) -> None:
        """Send a message."""


class HomeAssistantBridge(Communicator):
    """Gets everything that Frigate publishes, and passes on what matters."""

    def __init__(
        self,
        get_config: Callable[[], FrigateConfig],
        get_frame: Callable[[str, float], tuple[float, np.ndarray] | None],
        path: str | None = None,
    ) -> None:
        """Get ready.

        Args:
            get_config: Gets the current settings
            get_frame: Gets a camera's last picture and when it was taken, None if
                there's none that was taken after a certain moment
            path: The file that remembers what has been sent
        """
        self.get_config = get_config
        self.get_frame = get_frame
        self.path = path or memory_file.MEMORY_FILE
        self.memory = memory_file.load(self.path)
        self.broker: Broker | None = None
        self.started = datetime.now(UTC).replace(microsecond=0).isoformat()

        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._is_stopped = threading.Event()
        self._thread: threading.Thread | None = None

        # what's going on, by camera
        self._presence: dict[str, Presence] = {}
        self._values: dict[str, dict[str, Any]] = {}
        # until when a sound shows at least
        self._heard: dict[str, dict[str, float]] = {}
        # when somebody with a name was seen last, by camera and kind
        self._named: dict[tuple[str, str], float] = {}
        self._system: dict[str, Any] = {"started": self.started}
        # with the time at which they were told
        self._alerts: deque[tuple[float, dict[str, Any]]] = deque(maxlen=MOST_ALERTS)

        # what Home Assistant knows
        self._session: MqttSession | None = None
        # nothing more goes to this one, since everything has been taken back
        self._left: MqttSession | None = None
        self._devices: list[Device] = []
        self._described: FrigateConfig | None = None
        # cameras without a microphone, and when to find out about that again
        self._silent: set[str] = set()
        self._next_check = 0.0
        self._sent: dict[str, str] = {}
        # when the picture was taken, and when it was sent
        self._pictures: dict[str, tuple[float, float]] = {}
        self._wants_picture: set[str] = set()
        # where somebody stays
        self._staying: set[str] = set()

    # As one of those that get everything

    def attach_dispatcher(self, dispatcher: Any) -> None:
        self.broker = dispatcher

    def subscribe(self, receiver: Callable) -> None:
        # commands come by MQTT, like all others
        return None

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._run, name="home_assistant", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._is_stopped.set()
        self._wake.set()

        if self._thread is not None:
            self._thread.join(5)

    def wake(self) -> None:
        """Look at the settings again."""
        self._wake.set()

    def publish(self, topic: str, payload: Any, retain: bool = False) -> None:
        """Take note of what matters. This must be quick, others are waiting."""
        if not self.get_config().home_assistant.enabled:
            return

        match topic:
            case "reviews":
                self._note_review(json.loads(payload))
            case "tracked_object_update":
                self._note_name(json.loads(payload))
            case "stats":
                self._note_stats(json.loads(payload))
            case _:
                camera, _, rest = topic.partition("/")

                if rest == "motion":
                    self._note_value(camera, "motion", payload)
                elif rest.startswith("audio/") and payload in ("ON", "OFF"):
                    key = f"sound_{slug(rest.removeprefix('audio/'))}"

                    if payload == "ON":
                        with self._lock:
                            until = time.time() + SHORTEST_SOUND
                            self._heard.setdefault(camera, {})[key] = until

                    self._note_value(camera, key, payload)

    def note_activity(self, activity: dict[str, dict[str, Any]]) -> None:
        """Take note of who is in front of the cameras."""
        if not self.get_config().home_assistant.enabled:
            return

        now = time.time()
        has_changed = False

        with self._lock:
            for camera, status in activity.items():
                presence = self._presence.setdefault(camera, Presence())

                if presence.update(status.get("objects", []), now):
                    self._wants_picture.add(camera)
                    has_changed = True

        if has_changed:
            self._wake.set()

    def note_hello(self, payload: str) -> None:
        """Take note that Home Assistant has started, or stopped."""
        if payload == "online":
            with self._lock:
                self.memory.said_hello = time.time()
                memory_file.save(self.path, self.memory)

    def _note_value(self, camera: str, key: str, value: Any) -> None:
        with self._lock:
            values = self._values.setdefault(camera, {})

            if values.get(key) == value:
                return

            values[key] = value

        self._wake.set()

    def _note_review(self, review: dict[str, Any]) -> None:
        before, after = review["before"], review["after"]
        severity = after["severity"]
        is_news = review["type"] == "new" or (
            review["type"] == "update" and before["severity"] != severity
        )

        if not is_news or severity not in ALERT_KINDS:
            return

        with self._lock:
            self._alerts.append((time.time(), after))

        self._wake.set()

    def _note_name(self, update: dict[str, Any]) -> None:
        camera = update.get("camera")
        config = self.get_config()

        if camera not in config.cameras:
            return

        if update.get("type") == "face":
            threshold = config.face_recognition.recognition_threshold

            # devices and Modal only tell names that they're sure about
            is_sure = "last_seen" in update or (update.get("score") or 0) >= threshold

            if update.get("name") and is_sure and self._is_news(camera, update):
                self._note_value(camera, "face", update["name"])
        elif update.get("type") == "lpr" and (
            plate := update.get("name") or update.get("plate")
        ):
            if self._is_news(camera, update):
                self._note_value(camera, "plate", plate)
        elif update.get("type") == "package" and self._is_news(
            camera, update, update["label"]
        ):
            moment = datetime.fromtimestamp(update["last_seen"], UTC)
            self._note_value(
                camera, update["label"], moment.isoformat(timespec="seconds")
            )

    def _is_news(
        self, camera: str, update: dict[str, Any], kind: str | None = None
    ) -> bool:
        """Tell whether nobody else was seen there since then. Devices and Modal often
        find out who it was much later, and not in the order in which they came."""
        now = time.time()
        # the server itself does that while they are there
        last_seen = float(update.get("last_seen") or now)
        key = (camera, kind or update["type"])

        with self._lock:
            if last_seen < max(now - LATE_NEWS, self._named.get(key, 0.0)):
                return False

            self._named[key] = last_seen
            return True

    def _note_stats(self, stats: dict[str, Any]) -> None:
        usage = stats.get("cpu_usages", {}).get("frigate.full_system", {})
        disk = stats.get("service", {}).get("storage", {}).get(RECORD_DIR, {})
        cameras = self.get_config().cameras

        with self._lock:
            self._system |= {
                "cpu": _read_number(usage.get("cpu")),
                "memory": _read_number(usage.get("mem")),
                "disk": (
                    round(disk["used"] / disk["total"] * 100)
                    if disk.get("total")
                    else None
                ),
            }

            for name, one in stats.get("cameras", {}).items():
                if name in cameras:
                    is_online = one.get("camera_fps", 0) >= 0.1
                    self._values.setdefault(name, {})["online"] = (
                        ("ON" if is_online else "OFF")
                        if cameras[name].enabled
                        else None
                    )

        self._wake.set()

    # Sending

    def _run(self) -> None:
        while not self._is_stopped.is_set():
            self._wake.wait(TICK)

            if self._wake.is_set():
                self._wake.clear()
                self._is_stopped.wait(SHORT_WAIT)

            if self._is_stopped.is_set():
                break

            try:
                self.look()
            except Exception:
                logger.exception("Unable to tell Home Assistant what's going on")
                self._is_stopped.wait(TICK * 10)

    def look(self) -> None:
        """Send what has changed since the last time."""
        session = self.broker.get_mqtt_session() if self.broker else None

        if session is None or session == self._left:
            self._session = None
            return

        config = self.get_config()

        if session != self._session:
            # The broker may have lost everything, or it's another one
            self._session = session
            self._described = None
            self._sent = {}
            self._pictures = {}
            self._wants_picture = set(config.cameras)

        silent = self._find_silent(config)

        with self._lock:
            if config is not self._described or silent != self._silent:
                self._silent = silent
                self._announce(config, session.broker)

            if not config.home_assistant.enabled:
                self._alerts.clear()
                return

            now = time.time()
            is_staying = self._send_states(config, now)

        self._send_pictures(config, now, is_staying)
        self._send_alerts(config, now)

    def _find_silent(self, config: FrigateConfig) -> set[str]:
        """Find out which cameras send no sound. Somebody can change that in the camera."""
        now = time.time()

        if now < self._next_check and config is self._described:
            return self._silent

        self._next_check = now + MICROPHONE_INTERVAL
        microphones = find_microphones(config.cameras)
        return {
            camera for camera, has_sound in microphones.items() if has_sound is False
        }

    def _send(self, topic: str, payload: Any, retain: bool = True) -> None:
        assert self.broker is not None
        self.broker.publish_mqtt_absolute(topic, payload, retain)

    def _announce(self, config: FrigateConfig, broker: str) -> None:
        """Tell which devices there are, and take back what's gone."""
        self._devices = describe_devices(config, self._silent)
        self._described = config
        known = self.memory.devices

        if broker != self.memory.broker:
            # it has never heard of them
            known = {}
            self.memory.said_hello = None

        devices = {
            device.id: SentDevice(
                topic=discovery_topic(config, device.id),
                components={
                    key: component["platform"]
                    for key, component in device.components.items()
                },
                topics=list(device.topics),
            )
            for device in self._devices
        }

        for id, old in known.items():
            new = devices.get(id)

            if new is None or new.topic != old.topic:
                self._send(old.topic, "")
                self._sent.pop(old.topic, None)

            for topic in old.topics:
                if new is None or topic not in new.topics:
                    self._send(topic, "")
                    self._sent.pop(topic, None)
                    self._pictures = {}

        for device in self._devices:
            message = discovery_message(config, device)
            new = devices[device.id]
            old_device = known.get(device.id)
            gone = {
                key: {"platform": platform}
                for key, platform in (
                    old_device.components.items() if old_device else ()
                )
                if new.components.get(key) != platform
            }

            if gone:
                # Only what's in the message without anything else gets removed
                kept = {
                    key: component
                    for key, component in device.components.items()
                    if key not in gone
                }
                self._send(new.topic, json.dumps(message | {"components": kept | gone}))
                self._sent.pop(new.topic, None)

            self._send_changed(new.topic, message)

        has_changed = devices != self.memory.devices
        self.memory.devices = devices
        self.memory.broker = broker

        if has_changed:
            memory_file.save(self.path, self.memory)

    def _send_changed(self, topic: str, content: dict[str, Any]) -> None:
        message = json.dumps(content)

        if self._sent.get(topic) != message:
            self._sent[topic] = message
            self._send(topic, message)

    def _send_states(self, config: FrigateConfig, now: float) -> set[str]:
        """Send what the entities show, and get where somebody has begun to stay."""
        long = config.home_assistant.stays
        staying = set()
        self._send_changed(
            f"{base_topic(config)}/state",
            {"cpu": None, "memory": None, "disk": None} | self._system,
        )

        for name, device in zip(shown_cameras(config), self._devices[1:]):
            presence = self._presence.setdefault(name, Presence())
            state: dict[str, Any] = {
                "motion": "OFF",
                "online": None,
                "face": None,
                "plate": None,
                LEFT: None,
                TAKEN: None,
            }
            state |= {
                key: "OFF"
                for key, component in device.components.items()
                if key.startswith("sound_") and component["platform"] == "binary_sensor"
            }
            state |= self._values.get(name, {})
            state |= {
                key: "ON"
                for key, until in self._heard.get(name, {}).items()
                if now < until
            }

            for key, (label, zone) in device.watched.items():
                stay = presence.get(label, zone, now, long)
                state[f"{key}_occupancy"] = "ON" if stay.count else "OFF"
                state[f"{key}_stays"] = "ON" if stay.is_long else "OFF"
                state[f"{key}_time"] = stay.seconds
                state[f"{key}_count"] = stay.count

                if stay.is_long:
                    staying.add(f"{name}/{key}")

            self._send_changed(f"{camera_topic(config, name)}/state", state)

        begun = staying - self._staying
        self._staying = staying
        return {place.split("/")[0] for place in begun}

    def _send_pictures(
        self, config: FrigateConfig, now: float, urgent: set[str]
    ) -> None:
        if not config.home_assistant.pictures:
            return

        with self._lock:
            urgent = urgent | {review["camera"] for _, review in self._alerts}
            wanted = self._wants_picture

        for name in shown_cameras(config):
            taken, sent = self._pictures.get(name, (0.0, 0.0))
            pause = (
                0.0
                if name in urgent
                else PICTURE_PAUSE
                if name in wanted
                else config.home_assistant.picture_interval
            )

            if now - sent < pause or not config.cameras[name].enabled:
                continue

            found = self.get_frame(name, taken)

            if found is None:
                continue

            picture = _shrink(found[1])

            if picture is not None:
                with self._lock:
                    self._wants_picture.discard(name)

                self._pictures[name] = (found[0], now)
                self._send(f"{camera_topic(config, name)}/picture", picture)

    def _send_alerts(self, config: FrigateConfig, now: float) -> None:
        shown = shown_cameras(config)

        while True:
            with self._lock:
                if not self._alerts:
                    return

                told_at, review = self._alerts.popleft()

            camera = review["camera"]

            if camera in shown and now - told_at < OLD_ALERT:
                self._send(
                    f"{camera_topic(config, camera)}/alert",
                    json.dumps(_describe_alert(config, camera, review)),
                    retain=False,
                )

    # For the web app, and before there's another broker

    def leave(self) -> None:
        """Take everything back that the broker has kept, as it isn't used any more."""
        with self._lock:
            for device in self.memory.devices.values():
                for topic in (device.topic, *device.topics):
                    self._send(topic, "")

            self.memory.devices = {}
            memory_file.save(self.path, self.memory)
            self._left = self.broker.get_mqtt_session() if self.broker else None
            self._session = None

    def describe(self) -> dict[str, Any]:
        """Get what's in Home Assistant right now."""
        with self._lock:
            devices = self._devices if self._session is not None else []
            return {
                "devices": len(devices),
                "entities": sum(len(device.components) for device in devices),
                "said_hello": self.memory.said_hello,
            }


def _read_number(value: Any) -> float | None:
    try:
        return round(float(value), 1)
    except (TypeError, ValueError):
        return None


def _shrink(frame: np.ndarray) -> bytes | None:
    height, width = frame.shape[:2]

    if width > PICTURE_WIDTH:
        size = PICTURE_WIDTH, round(height * PICTURE_WIDTH / width)
        frame = cv2.resize(frame, size, interpolation=cv2.INTER_AREA)

    is_done, picture = cv2.imencode(
        ".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, PICTURE_QUALITY]
    )
    return picture.tobytes() if is_done else None


def _describe_alert(
    config: FrigateConfig, camera: str, review: dict[str, Any]
) -> dict[str, Any]:
    data = review["data"]
    settings = config.cameras[camera]
    objects = sorted({one.replace("-verified", "") for one in data["objects"]})
    names = sorted(set(data["sub_labels"]))
    sounds = sorted(data.get("audio", []))

    if who := names or objects:
        text = ", ".join(one.replace("_", " ") for one in who)
    elif sounds:
        first, *others = [get_name(sound) for sound in sounds]
        # all but abbreviations are ordinary words in the middle of a text
        others = [name if name[:2].isupper() else name.lower() for name in others]
        text = f"{' and '.join([first, *others])} heard"
    else:
        text = "Something"

    address = get_address(config)
    return {
        "event_type": review["severity"],
        "title": f"{text[:1].upper()}{text[1:]} at {settings.get_formatted_name()}",
        "camera": camera,
        "objects": objects,
        "names": names,
        "sounds": sounds,
        "zones": [
            settings.zones[zone].get_formatted_name(zone)
            for zone in data["zones"]
            if zone in settings.zones
        ],
        "unusual": bool(data.get("unusual")),
        "link": f"{address}{get_page(camera, review['start_time'])}" if address else "",
        "id": review["id"],
    }
