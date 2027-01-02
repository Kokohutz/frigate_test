"""Tests for what Home Assistant gets to know."""

import json
import os
import tempfile
import threading
import time
import unittest
from datetime import datetime
from typing import Any
from unittest.mock import MagicMock, patch

import numpy as np

from frigate.comms.mqtt import MqttClient, MqttSession
from frigate.comms.mqtt_keeper import MqttKeeper
from frigate.config import FrigateConfig
from frigate.home_assistant.bridge import (
    MICROPHONE_INTERVAL,
    SHORTEST_SOUND,
    HomeAssistantBridge,
)
from frigate.home_assistant.entities import (
    describe_devices,
    describe_places,
    discovery_message,
    slug,
)
from frigate.home_assistant.presence import GRACE, Presence

START = 1_000_000.0


def make_config(home_assistant: dict[str, Any] | None = None, **more) -> FrigateConfig:
    door = {
        "ffmpeg": {
            "inputs": [{"path": "rtsp://10.0.0.1/a", "roles": ["detect", "audio"]}]
        },
        "detect": {"width": 1280, "height": 720},
        "objects": {"track": ["person", "traffic light"]},
        "zones": {
            "steps": {
                "coordinates": "0,0,0,1,1,1",
                "objects": ["person"],
                "friendly_name": "Front steps",
            }
        },
    }
    return FrigateConfig(
        **{
            "mqtt": {"host": "broker"},
            "home_assistant": {"enabled": True, **(home_assistant or {})},
            "cameras": {"front_door": door, "Yard-2": {**door, "zones": {}}},
            **more,
        }
    )


def make_object(id: str = "a", start: float = START, **more) -> dict[str, Any]:
    return {
        "id": id,
        "label": "person",
        "start_time": start,
        "current_zones": [],
        **more,
    }


class TestPresence(unittest.TestCase):
    def setUp(self) -> None:
        self.presence = Presence()

    def get(self, after: float, zone: str | None = None, long: int = 30):
        return self.presence.get("person", zone, START + after, long)

    def test_tells_for_how_long(self) -> None:
        self.assertEqual(self.get(0).count, 0)
        self.assertTrue(self.presence.update([make_object()], START))

        for after, seconds, is_long in (
            (0, 0, False),
            (4.9, 0, False),
            (5, 5, False),
            (29.9, 25, False),
            (30, 30, True),
            (74, 60, True),
            (700, 660, True),
            (4000, 3600, True),
        ):
            stay = self.get(after)
            self.assertEqual((stay.seconds, stay.is_long), (seconds, is_long), after)

    def test_says_at_least_the_time_that_was_asked_for(self) -> None:
        self.presence.update([make_object()], START)
        stay = self.get(37, long=37)
        self.assertEqual((stay.seconds, stay.is_long), (37, True))
        self.assertEqual(self.get(41, long=37).seconds, 40)

    def test_a_short_gap_does_not_count(self) -> None:
        self.presence.update([make_object()], START)
        self.presence.update([], START + 40)
        stay = self.get(41)
        # nobody is seen, but that doesn't have to mean that they've left
        self.assertEqual((stay.count, stay.is_long), (0, True))
        self.presence.update([make_object("b", START + 43)], START + 43)
        self.assertEqual(self.get(50).seconds, 50)

    def test_a_long_gap_starts_anew(self) -> None:
        self.presence.update([make_object()], START)
        self.presence.update([], START + 40)
        self.assertFalse(self.get(41 + GRACE).is_long)
        self.assertTrue(self.presence.is_idle)
        late = START + 60
        self.presence.update([make_object("b", late)], late)
        self.assertEqual(self.get(70).seconds, 10)

    def test_goes_on_with_whoever_is_left(self) -> None:
        first, second = make_object(), make_object("b", START + 20)
        self.presence.update([first], START)
        self.presence.update([first, second], START + 20)
        self.assertEqual(self.get(25).count, 2)
        self.presence.update([second], START + 30)
        self.assertEqual(self.get(35).seconds, 15)

    def test_whoever_is_found_again_is_no_new_one(self) -> None:
        there = {"box": (100, 100, 140, 200), "current_zones": ["steps"]}
        passer = make_object("p", START + 18, box=(400, 100, 440, 200))
        self.presence.update([make_object(**there)], START)
        self.presence.update([passer], START + 20)
        # it takes a moment until the detection is sure of them
        again = make_object("b", START + 22, **there | {"box": (130, 105, 170, 210)})
        self.assertTrue(self.presence.update([passer, again], START + 23))
        self.assertEqual(self.get(30).seconds, 30)
        self.assertEqual(self.get(30, "steps").seconds, 30)
        # and once more, also after a moment with both at the same place
        self.assertFalse(self.presence.update([passer, again], START + 40))
        third = make_object("c", START + 41, **there)
        self.presence.update([passer, third], START + 41)
        self.assertEqual(self.get(50).seconds, 50)

    def test_whoever_became_a_new_one_goes_on(self) -> None:
        """The tracking still waits for the old one for a few seconds then."""
        there = {"box": (100, 100, 140, 200), "current_zones": ["steps"]}
        old, new = make_object(**there), make_object("b", START + 20, **there)
        self.presence.update([old], START)
        self.presence.update([old, new], START + 20)
        self.presence.update([new], START + 24)
        self.presence.update([new], START + 25)
        self.assertEqual(self.get(40).seconds, 40)
        self.assertEqual(self.get(40, "steps").seconds, 40)

    def test_others_are_no_reason_to_go_on(self) -> None:
        place = (100, 100, 140, 200)
        self.presence.update([make_object(box=place)], START)
        others = [
            make_object("far", START + 20, box=(200, 100, 240, 200)),
            make_object("car", START + 20, label="car", box=place),
        ]
        self.presence.update(others, START + 20)
        self.assertEqual(self.get(40).seconds, 20)
        self.assertEqual(self.presence.get("car", None, START + 40, 30).seconds, 20)
        # only one of them can be the one from before
        self.presence.update([], START + 41)
        late = START + 60
        self.presence.update([make_object("b", late, box=place)], late)
        self.assertEqual(self.get(70).seconds, 10)

    def test_only_one_can_be_the_one_who_was_lost(self) -> None:
        place = {"box": (100, 100, 140, 200)}
        self.presence.update([make_object(**place)], START)
        self.presence.update([], START + 40)
        both = [make_object("b", START + 41, box=(130, 100, 170, 200))]
        both.append(make_object("c", START + 41, **place))
        self.presence.update(both, START + 41)
        self.assertEqual(self.get(50).seconds, 50)
        # the other one walks away from there, and then is the only one left
        other = both[1] | {"box": (300, 100, 340, 200)}
        self.presence.update([both[0], other], START + 49)
        self.presence.update([other], START + 50)
        self.assertEqual(self.get(55).seconds, 10)

    def test_zones_count_from_when_somebody_got_there(self) -> None:
        self.presence.update([make_object()], START)
        there = make_object(current_zones=["steps"])
        self.assertTrue(self.presence.update([there], START + 20))
        # moving around within it is nothing new
        self.assertFalse(self.presence.update([there], START + 25))
        self.assertEqual(self.get(40, "steps").seconds, 20)
        self.assertEqual(self.get(40).seconds, 40)

    def test_names_do_not_matter(self) -> None:
        self.presence.update([make_object(label="person-verified")], START)
        self.assertEqual(self.get(1).count, 1)


class TestEntities(unittest.TestCase):
    def test_every_camera_is_a_device(self) -> None:
        config = make_config({"address": "https://nvr:8971/"})
        system, door, yard = describe_devices(config)
        self.assertEqual(system.about["name"], "Frigate")
        self.assertEqual(door.about["name"], "Front Door")
        self.assertEqual(door.about["via_device"], system.id)
        self.assertEqual(
            door.about["configuration_url"], "https://nvr:8971/#front_door"
        )
        self.assertEqual(
            yard.components["person_stays"]["default_entity_id"],
            "binary_sensor.yard_2_person_stays",
        )
        self.assertIn("zone_steps_person_time", door.components)
        self.assertNotIn("zone_steps_traffic_light_time", door.components)

        for device in (system, door, yard):
            message = json.loads(json.dumps(discovery_message(config, device)))
            ids = [one["unique_id"] for one in message["components"].values()]
            self.assertEqual(len(ids), len(set(ids)))

            for key, component in message["components"].items():
                self.assertEqual(key, slug(key))
                self.assertIn("platform", component)

    def test_shows_only_what_is_wanted(self) -> None:
        self.assertEqual(describe_devices(make_config({"enabled": False})), [])
        config = make_config({"cameras": ["Yard-2"], "pictures": False})
        devices = describe_devices(config)
        self.assertEqual([one.id for one in devices][1:], ["frigate_nvr_Yard-2"])
        self.assertNotIn("picture", devices[1].components)

    def test_has_no_switch_that_does_nothing(self) -> None:
        config = make_config(record={"enabled": False})
        self.assertNotIn("recordings", describe_devices(config)[1].components)
        config = make_config(record={"enabled": True})
        self.assertIn("recordings", describe_devices(config)[1].components)

    def test_hears_what_anybody_listens_for(self) -> None:
        def get_heard(**settings) -> dict[str, str]:
            door = describe_devices(make_config(**settings))[1]
            return {
                key: component["name"]
                for key, component in door.components.items()
                if component.get("device_class") == "sound"
            }

        self.assertEqual(
            get_heard(sounds={"listen": ["fire_alarm", "shatter", "bark"]}),
            {
                "sound_fire_alarm": "Smoke alarm heard",
                "sound_shatter": "Breaking glass heard",
                "sound_bark": "Barking dog heard",
            },
        )
        # the server may listen live as well, also for something that only it knows
        self.assertEqual(
            get_heard(
                sounds={"listen": ["bark"]},
                audio={"enabled": True, "listen": ["bark", "chainsaw"]},
            ),
            {
                "sound_bark": "Barking dog heard",
                "sound_chainsaw": "Chainsaw heard",
            },
        )
        self.assertEqual(
            get_heard(sounds={"enabled": False}, audio={"enabled": False}), {}
        )

    def test_nothing_to_hear_without_a_microphone(self) -> None:
        def get_sounds(*silent: str) -> list[list[str]]:
            return [
                [key for key in device.components if key.startswith("sound_")]
                for device in describe_devices(make_config(**settings), silent)[1:]
            ]

        settings: dict[str, Any] = {"sounds": {"listen": ["bark"]}}
        self.assertEqual(get_sounds(), [["sound_bark"], ["sound_bark"]])
        self.assertEqual(get_sounds("front_door"), [[], ["sound_bark"]])
        # somebody has turned this on for the camera, so it's likely to have one
        settings["audio"] = {"enabled": True, "listen": ["yell"]}
        self.assertEqual(
            get_sounds("front_door"), [["sound_yell"], ["sound_yell", "sound_bark"]]
        )

    def test_names_the_entities_even_if_it_is_off(self) -> None:
        places = describe_places(make_config({"enabled": False}))
        self.assertEqual(
            [(one["camera"], one["label"], one["zone"]) for one in places][:3],
            [
                ("front_door", "person", None),
                ("front_door", "traffic light", None),
                ("front_door", "person", "steps"),
            ],
        )
        self.assertEqual(
            places[2]["stays"], "binary_sensor.front_door_zone_steps_person_stays"
        )
        self.assertEqual(places[0]["picture"], "camera.front_door")


class FakeBroker:
    """Keeps what's sent to it, like a real one."""

    def __init__(self) -> None:
        self.session: MqttSession | None = MqttSession(1, "broker:1883")
        self.sent: list[tuple[str, Any, bool]] = []
        self.kept: dict[str, Any] = {}

    def get_mqtt_session(self) -> MqttSession | None:
        return self.session

    def publish_mqtt_absolute(self, topic: str, payload: Any, retain: bool = False):
        self.sent.append((topic, payload, retain))

        if retain and payload == "":
            self.kept.pop(topic, None)
        elif retain:
            self.kept[topic] = payload


class TestBridge(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "memory.json")
        self.config = make_config()
        self.broker = FakeBroker()
        self.frame_time = 0.0
        self.now = START
        self.microphones: dict[str, bool | None] = {}
        self.find_microphones = MagicMock(
            side_effect=lambda cameras: {
                camera: self.microphones.get(camera) for camera in cameras
            }
        )

        for name, replacement in (
            ("time.time", lambda: self.now),
            ("find_microphones", self.find_microphones),
        ):
            patcher = patch(f"frigate.home_assistant.bridge.{name}", replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.bridge = self.make_bridge()

    def make_bridge(self) -> HomeAssistantBridge:
        def get_frame(camera: str, taken: float):
            if self.frame_time <= taken:
                return None

            return self.frame_time, np.zeros((720, 1280, 3), np.uint8)

        bridge = HomeAssistantBridge(lambda: self.config, get_frame, self.path)
        bridge.attach_dispatcher(self.broker)
        return bridge

    def state(self, camera: str = "front_door") -> dict[str, Any]:
        return json.loads(self.broker.kept[f"frigate/home_assistant/{camera}/state"])

    def announced(self, id: str) -> dict[str, Any]:
        topic = f"homeassistant/device/frigate_nvr{id}/config"
        return json.loads(self.broker.kept[topic])

    def come(self, *objects: dict[str, Any]) -> None:
        self.bridge.note_activity({"front_door": {"objects": list(objects)}})
        self.bridge.look()

    def test_every_entity_has_a_value(self) -> None:
        self.bridge.look()

        for camera in ("front_door", "Yard-2"):
            state = self.state(camera)

            for component in self.announced(f"_{camera}")["components"].values():
                if template := component.get("value_template"):
                    self.assertIn(template.split("'")[1], state)

    def test_tells_who_is_there_and_for_how_long(self) -> None:
        self.come(make_object(current_zones=["steps"]))
        self.assertEqual(self.state()["person_occupancy"], "ON")
        self.assertEqual(self.state()["zone_steps_person_count"], 1)
        self.assertEqual(self.state()["person_stays"], "OFF")
        self.now += 30
        self.bridge.look()
        self.assertEqual(self.state()["person_stays"], "ON")
        self.assertEqual(self.state()["person_time"], 30)
        self.assertEqual(self.state("Yard-2")["person_occupancy"], "OFF")
        self.come()
        self.assertEqual(self.state()["person_occupancy"], "OFF")
        self.now += GRACE + 1
        self.bridge.look()
        self.assertEqual(self.state()["person_stays"], "OFF")
        self.assertEqual(self.state()["person_time"], 0)

    def test_sends_nothing_if_nothing_changes(self) -> None:
        self.come(make_object())
        self.broker.sent.clear()
        self.now += 1
        self.come(make_object())
        self.assertEqual(self.broker.sent, [])

    def test_sends_everything_again_after_a_new_connection(self) -> None:
        self.bridge.look()
        kept = dict(self.broker.kept)
        self.broker.kept.clear()
        self.broker.session = None
        self.bridge.look()
        self.assertEqual(self.broker.kept, {})
        self.broker.session = MqttSession(2, "broker:1883")
        self.bridge.look()
        self.assertEqual(self.broker.kept, kept)

    def test_takes_note_of_everything_else(self) -> None:
        self.bridge.look()

        for topic, payload in (
            ("front_door/motion", "ON"),
            ("front_door/person", 1),
            ("unknown/motion", "ON"),
            (
                "stats",
                json.dumps(
                    {
                        "cpu_usages": {
                            "frigate.full_system": {"cpu": "12.5", "mem": "40"}
                        },
                        "cameras": {
                            "front_door": {"camera_fps": 5},
                            "Yard-2": {"camera_fps": 0},
                        },
                        "service": {
                            "storage": {
                                "/media/frigate/recordings": {"used": 1, "total": 4}
                            }
                        },
                    }
                ),
            ),
        ):
            self.bridge.publish(topic, payload)

        self.bridge.look()
        self.assertEqual(self.state()["motion"], "ON")
        self.assertEqual(self.state()["online"], "ON")
        self.assertEqual(self.state("Yard-2")["online"], "OFF")
        system = json.loads(self.broker.kept["frigate/home_assistant/state"])
        self.assertEqual(
            (system["cpu"], system["memory"], system["disk"]), (12.5, 40, 25)
        )

    def test_sounds_show_long_enough(self) -> None:
        self.bridge.look()
        self.assertEqual(self.state()["sound_bark"], "OFF")
        # somebody has heard it in a recording, and it's over by now
        self.bridge.publish("front_door/audio/bark", "ON")
        self.bridge.publish("front_door/audio/bark", "OFF")
        self.bridge.look()
        self.assertEqual(self.state()["sound_bark"], "ON")
        self.assertEqual(self.state()["sound_siren"], "OFF")
        self.assertEqual(self.state("Yard-2")["sound_bark"], "OFF")
        self.now += SHORTEST_SOUND - 1
        self.bridge.look()
        self.assertEqual(self.state()["sound_bark"], "ON")
        self.now += 1
        self.bridge.look()
        self.assertEqual(self.state()["sound_bark"], "OFF")

        # one that goes on lasts as long as it does
        self.bridge.publish("front_door/audio/siren", "ON")
        self.now += 60
        self.bridge.look()
        self.assertEqual(self.state()["sound_siren"], "ON")
        self.bridge.publish("front_door/audio/siren", "OFF")
        self.bridge.publish("front_door/audio/all", "-32.5")
        self.bridge.look()
        self.assertEqual(self.state()["sound_siren"], "OFF")

    def test_sounds_need_a_microphone(self) -> None:
        def get_sounds(camera: str) -> list[str]:
            components = self.announced(f"_{camera}")["components"]
            return [key for key in components if key.startswith("sound_")]

        self.microphones = {"front_door": False, "Yard-2": True}
        self.bridge.look()
        self.assertEqual(get_sounds("front_door"), [])
        self.assertIn("sound_siren", get_sounds("Yard-2"))

        # somebody turns both around in the cameras
        self.microphones = {"front_door": True, "Yard-2": False}
        self.now += MICROPHONE_INTERVAL - 1
        self.bridge.look()
        self.assertEqual(get_sounds("front_door"), [])
        self.assertEqual(self.find_microphones.call_count, 1)
        self.now += 1
        self.bridge.look()
        self.assertIn("sound_siren", get_sounds("front_door"))
        self.assertEqual(self.state()["sound_siren"], "OFF")
        self.assertEqual(get_sounds("Yard-2"), [])

        # a new camera doesn't have to wait
        self.config = make_config()
        self.microphones["front_door"] = False
        self.bridge.look()
        self.assertEqual(get_sounds("front_door"), [])

        # it would be gone for a moment whenever the recordings can't be read
        self.find_microphones.side_effect = OSError("busy")
        self.now += MICROPHONE_INTERVAL

        with self.assertRaises(OSError):
            self.bridge.look()

        self.bridge.look()
        self.assertEqual(get_sounds("front_door"), [])

    def test_names_need_a_good_score(self) -> None:
        self.config = make_config(face_recognition={"enabled": True})

        for score, name in ((0.5, "Kim"), (0.95, "Sam"), (0.99, None)):
            self.bridge.publish(
                "tracked_object_update",
                json.dumps(
                    {
                        "type": "face",
                        "camera": "front_door",
                        "name": name,
                        "score": score,
                    }
                ),
            )

        self.bridge.look()
        self.assertEqual(self.state()["face"], "Sam")

    def test_names_are_those_of_the_last_ones(self) -> None:
        """Others find out who it was later, and the last ones first."""
        self.config = make_config(people={"enabled": True}, plates={"enabled": True})

        def name(type: str, ago: float, **changes: Any) -> None:
            update = {
                "type": type,
                "camera": "front_door",
                "name": None,
                # that isn't the score of a face
                "score": 0.6,
                "last_seen": self.now - ago,
            }
            self.bridge.publish("tracked_object_update", json.dumps(update | changes))

        name("face", 4 * 3600, name="Yesterday")
        name("lpr", 4 * 3600, plate="OLD1")
        self.bridge.look()
        self.assertEqual((self.state()["face"], self.state()["plate"]), (None, None))

        name("face", 60, name="Sam")
        name("face", 120, name="Kim")
        name("lpr", 300, plate="ABC123")
        name("lpr", 200, plate="XYZ9", name="Anna's car")
        name("lpr", 250, plate="ABC123")
        self.bridge.look()
        self.assertEqual(
            (self.state()["face"], self.state()["plate"]), ("Sam", "Anna's car")
        )

    def test_names_only_if_somebody_finds_out(self) -> None:
        """Whether it's the server, or devices and Modal."""

        def get_sensors(**settings: Any) -> set[str]:
            devices = describe_devices(make_config(**settings))
            return {"face", "plate", "package_left", "package_taken"} & {
                key for device in devices for key in device.components
            }

        on = {"enabled": True}
        self.assertEqual(get_sensors(), set())
        self.assertEqual(get_sensors(people=on), {"face"})
        self.assertEqual(get_sensors(plates=on), {"plate"})
        self.assertEqual(get_sensors(lpr=on), {"plate"})
        self.assertEqual(get_sensors(packages=on), {"package_left", "package_taken"})

    def test_when_packages_were_left(self) -> None:
        self.config = make_config(packages={"enabled": True})

        def find(label: str, ago: float) -> None:
            update = {
                **{"type": "package", "label": label, "camera": "front_door"},
                **{"score": 0.9, "last_seen": self.now - ago},
            }
            self.bridge.publish("tracked_object_update", json.dumps(update))

        find("package_left", 300)
        # that one was found later, but it's older
        find("package_left", 600)
        self.bridge.look()
        state = self.state()
        self.assertEqual(
            datetime.fromisoformat(state["package_left"]).timestamp(),
            int(self.now - 300),
        )
        self.assertIsNone(state["package_taken"])
        find("package_taken", 400)
        self.bridge.look()
        self.assertIsNotNone(self.state()["package_taken"])

    def review(self, type: str, before: str, after: str) -> str:
        def make(severity: str) -> dict[str, Any]:
            return {
                "id": "r",
                "camera": "front_door",
                "start_time": START,
                "severity": severity,
                "data": {
                    "objects": ["person", "person-verified"],
                    "sub_labels": [],
                    "zones": ["steps", "gone"],
                    "audio": [],
                },
            }

        return json.dumps({"type": type, "before": make(before), "after": make(after)})

    def alerts(self) -> list[dict[str, Any]]:
        return [
            json.loads(payload)
            for topic, payload, retain in self.broker.sent
            if topic == "frigate/home_assistant/front_door/alert" and not retain
        ]

    def test_alerts_come_once(self) -> None:
        self.config = make_config({"address": "https://nvr:8971"})

        for args in (
            ("new", "detection", "detection"),
            ("update", "detection", "alert"),
            ("update", "alert", "alert"),
            ("end", "alert", "alert"),
        ):
            self.bridge.publish("reviews", self.review(*args))

        self.bridge.look()
        first, second = self.alerts()
        self.assertEqual(first["event_type"], "detection")
        self.assertEqual(second["event_type"], "alert")
        self.assertEqual(second["title"], "Person at Front Door")
        self.assertEqual(second["zones"], ["Front steps"])
        self.assertTrue(second["link"].startswith("https://nvr:8971/moment?camera="))

    def test_old_alerts_are_no_news(self) -> None:
        self.broker.session = None
        self.bridge.publish("reviews", self.review("new", "alert", "alert"))
        self.bridge.look()
        self.now += 600
        self.broker.session = MqttSession(2, "broker:1883")
        self.bridge.look()
        self.assertEqual(self.alerts(), [])

    def test_sounds_may_be_known_late(self) -> None:
        self.now += 300

        for sounds, title in (
            (["siren", "fire_alarm"], "Smoke alarm and siren heard at Front Door"),
            (["co_alarm", "bark"], "Barking dog and CO alarm heard at Front Door"),
        ):
            with self.subTest(title):
                review = json.loads(self.review("new", "alert", "alert"))
                review["after"]["data"] |= {"objects": [], "audio": sounds}
                self.broker.sent.clear()
                self.bridge.publish("reviews", json.dumps(review))
                self.bridge.look()
                [alert] = self.alerts()
                self.assertEqual(alert["title"], title)
                self.assertEqual(alert["sounds"], sorted(sounds))

    def pictures(self) -> list[bytes]:
        return [
            payload
            for topic, payload, _ in self.broker.sent
            if topic == "frigate/home_assistant/front_door/picture"
        ]

    def test_pictures_come_now_and_then(self) -> None:
        self.bridge.look()
        self.assertEqual(self.pictures(), [])

        for passed, count in ((0, 1), (30, 1), (61, 2)):
            self.now = self.frame_time = START + passed
            self.bridge.look()
            self.assertEqual(len(self.pictures()), count, passed)

        self.assertEqual(self.pictures()[0][:2], b"\xff\xd8")
        # the camera hasn't sent anything else
        self.now += 300
        self.bridge.look()
        self.assertEqual(len(self.pictures()), 2)

    def test_there_is_a_new_picture_before_an_alert(self) -> None:
        self.frame_time = START
        self.bridge.look()
        self.broker.sent.clear()
        self.now = self.frame_time = START + 1
        self.bridge.publish("reviews", self.review("new", "alert", "alert"))
        self.bridge.look()
        topics = [topic.rsplit("/", 1)[1] for topic, _, _ in self.broker.sent]
        self.assertEqual(topics, ["picture", "alert"])

    def test_there_is_a_new_picture_if_somebody_comes(self) -> None:
        self.frame_time = START
        self.bridge.look()
        self.now = self.frame_time = START + 3
        self.come(make_object())
        self.assertEqual(len(self.pictures()), 2)

    def test_takes_back_what_is_gone(self) -> None:
        self.frame_time = START
        self.bridge.look()
        self.config = make_config({"cameras": ["front_door"], "pictures": False})
        self.broker.sent.clear()
        # also if that has been changed while Frigate was off
        self.bridge = self.make_bridge()
        self.bridge.look()
        self.assertFalse([topic for topic in self.broker.kept if "Yard-2" in topic])
        self.assertNotIn("frigate/home_assistant/front_door/picture", self.broker.kept)
        topic = "homeassistant/device/frigate_nvr_front_door/config"
        first, second = [
            json.loads(payload)["components"]
            for sent, payload, _ in self.broker.sent
            if sent == topic
        ]
        self.assertEqual(first["picture"], {"platform": "camera"})
        self.assertNotIn("picture", second)

        self.config = make_config({"enabled": False})
        self.bridge.look()
        self.assertEqual(self.broker.kept, {})

    def test_leaves_nothing_at_the_old_broker(self) -> None:
        self.bridge.look()
        self.bridge.leave()
        self.assertEqual(self.broker.kept, {})
        # it's still connected for a moment
        self.bridge.look()
        self.assertEqual(self.broker.kept, {})
        self.broker.session = MqttSession(2, "other:1883")
        self.bridge.look()
        self.assertTrue(self.broker.kept)

    def test_remembers_that_home_assistant_was_there(self) -> None:
        self.bridge.look()
        self.bridge.note_hello("offline")
        self.assertIsNone(self.bridge.describe()["said_hello"])
        self.bridge.note_hello("online")
        self.bridge = self.make_bridge()
        self.bridge.look()
        self.assertEqual(self.bridge.describe()["said_hello"], START)
        self.assertEqual(self.bridge.describe()["devices"], 3)

    def test_does_nothing_while_it_is_off(self) -> None:
        self.config = make_config({"enabled": False})
        self.bridge.publish("reviews", "not even read")
        self.come(make_object())
        self.assertEqual(self.broker.sent, [])
        self.assertFalse(os.path.exists(self.path))


class TestKeeper(unittest.TestCase):
    def setUp(self) -> None:
        self.config = make_config()
        self.dispatcher = MagicMock()
        self.events: list[str] = []
        self.dispatcher.replace_mqtt.side_effect = lambda client: self.events.append(
            "none" if client is None else client.mqtt_config.host
        )
        self.keeper = MqttKeeper(
            self.config,
            lambda: self.config,
            self.dispatcher,
            lambda: self.events.append("goodbye"),
        )

    def test_changes_the_broker(self) -> None:
        self.config = make_config({"cameras": ["Yard-2"]})
        self.keeper.update()
        self.assertEqual(self.events, [])
        self.config = make_config(mqtt={"host": "other"})
        self.keeper.update()
        self.keeper.update()
        self.assertEqual(self.events, ["goodbye", "other"])
        self.config = make_config(mqtt={"host": "other", "user": "a", "password": "b"})
        self.keeper.update()
        self.assertEqual(self.events[2:], ["other"])
        self.config = make_config(mqtt={"enabled": False})
        self.keeper.update()
        self.assertEqual(self.events[3:], ["goodbye", "none"])

    def test_nobody_waits_for_it(self) -> None:
        is_free = threading.Event()
        self.dispatcher.replace_mqtt.side_effect = lambda _: is_free.wait(5)
        self.config = make_config(mqtt={"host": "other"})
        start = time.monotonic()
        self.keeper.wake()
        self.assertLess(time.monotonic() - start, 1)
        is_free.set()


class TestHello(unittest.TestCase):
    def test_hears_home_assistant(self) -> None:
        client = MqttClient(make_config())
        self.addCleanup(client._wake_recv.close)
        self.addCleanup(client._wake_send.close)
        router = MagicMock()
        client.attach_dispatcher(router)
        client._on_message(
            MagicMock(),
            None,
            MagicMock(topic="homeassistant/status", payload=b"online"),
        )
        client._drain_callback_queue()
        router.note_home_assistant.assert_called_once_with("online")


if __name__ == "__main__":
    unittest.main()
