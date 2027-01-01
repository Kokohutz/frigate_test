"""Tests for telling others about sounds, and for how they become events."""

import json
import unittest
from typing import Any
from unittest.mock import MagicMock, patch

from frigate.camera.activity_manager import AudioActivityManager
from frigate.comms.event_metadata_updater import EventMetadataTypeEnum
from frigate.config import FrigateConfig
from frigate.const import UPDATE_AUDIO_ACTIVITY
from frigate.sounds import report
from frigate.sounds.kinds import SoundEnum
from frigate.sounds.report import NamedSound, SoundReporter

NOW = 1_800_000_000.0
CONFIG = """
mqtt:
  enabled: false
cameras:
  door:
    ffmpeg:
      inputs:
        - path: rtsp://10.0.0.1/video
          roles: [detect]
"""


class TestReporter(unittest.TestCase):
    def setUp(self) -> None:
        for name in ("DetectionPublisher", "time"):
            patcher = patch.object(report, name)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)

        self.requestor = MagicMock()
        self.reporter = SoundReporter(self.requestor)

    def test_tells_when_sounds_began_and_ended(self) -> None:
        sounds = [
            NamedSound(SoundEnum.bark, 0.8, NOW, NOW + 2),
            NamedSound(SoundEnum.siren, 0.7, NOW + 1, NOW + 9),
        ]
        self.reporter.report("door", sounds, -23.5)

        self.assertEqual(
            [call.args[0] for call in self.reporter.publisher.publish.call_args_list],
            [
                ("door", NOW, -23.5, ["bark"]),
                ("door", NOW + 2, -23.5, ["bark"]),
                ("door", NOW + 1, -23.5, ["siren"]),
                ("door", NOW + 9, -23.5, ["siren"]),
            ],
        )
        [(topic, data)] = [c.args for c in self.requestor.send_data.call_args_list]
        self.assertEqual(topic, UPDATE_AUDIO_ACTIVITY)
        # it goes to another process
        self.assertEqual(
            json.loads(json.dumps(data)),
            {
                "door": {
                    "detections": [
                        ["bark", 0.8, NOW, NOW + 2],
                        ["siren", 0.7, NOW + 1, NOW + 9],
                    ]
                }
            },
        )

    def let_end(self, moment: float, config: FrigateConfig) -> list[Any]:
        """Let sounds end, and return what was sent for that."""
        self.requestor.reset_mock()
        self.time.time.return_value = moment
        self.reporter.let_end(config)
        return [call.args for call in self.requestor.send_data.call_args_list]

    def test_lets_sounds_end_once(self) -> None:
        config = FrigateConfig.parse_yaml(CONFIG)
        config.cameras["door"].audio.max_not_heard = 20
        self.assertEqual(self.let_end(NOW, config), [])

        bark = NamedSound(SoundEnum.bark, 0.8, NOW, NOW + 2)
        self.reporter.report("door", [bark], -20)
        self.assertEqual(self.let_end(NOW + 21, config), [])

        # an older one that comes later doesn't matter
        again = NamedSound(SoundEnum.bark, 0.8, NOW + 10, NOW + 15)
        self.reporter.report("door", [again], -20)
        self.reporter.report("door", [bark], -20)
        self.assertEqual(self.let_end(NOW + 34, config), [])
        over = [(UPDATE_AUDIO_ACTIVITY, {"door": {"detections": []}})]
        self.assertEqual(self.let_end(NOW + 36, config), over)
        self.assertEqual(self.let_end(NOW + 40, config), [])

    def test_end_depends_on_the_current_settings(self) -> None:
        config = FrigateConfig.parse_yaml(CONFIG)
        config.cameras["door"].audio.max_not_heard = 20
        sound = NamedSound(SoundEnum.siren, 0.8, NOW, NOW + 2)
        self.reporter.report("door", [sound], -20)
        config.cameras["door"].audio.max_not_heard = 60
        # the other side waits for so long, too
        self.assertEqual(self.let_end(NOW + 30, config), [])
        self.assertEqual(len(self.let_end(NOW + 63, config)), 1)

        # there's nothing to wait for if the camera has been removed
        self.reporter.report("gone", [sound], -20)
        self.assertEqual(
            self.let_end(NOW + 3, config),
            [(UPDATE_AUDIO_ACTIVITY, {"gone": {"detections": []}})],
        )

    def test_stop(self) -> None:
        self.reporter.stop()
        self.reporter.publisher.stop.assert_called_once()
        # it belongs to somebody else
        self.requestor.stop.assert_not_called()


class TestActivity(unittest.TestCase):
    """How sounds turn into events, both live ones and those from recordings."""

    def setUp(self) -> None:
        for name in ("EventMetadataPublisher", "datetime"):
            patcher = patch(f"frigate.camera.activity_manager.{name}")
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)

        self.sent: list[tuple[str, Any]] = []
        self.manager = AudioActivityManager(
            FrigateConfig.parse_yaml(CONFIG), lambda *args: self.sent.append(args)
        )

    def update(self, moment: float, *detections: tuple) -> None:
        self.datetime.datetime.now.return_value.timestamp.return_value = moment
        self.manager.update_activity({"door": {"detections": list(detections)}})

    def get_events(self, kind: EventMetadataTypeEnum) -> list[tuple]:
        publish = self.manager.event_metadata_publisher.publish
        return [c.args[0] for c in publish.call_args_list if c.args[1] == kind.value]

    def get_states(self, topic: str = "door/audio/bark") -> list[str]:
        return [value for name, value in self.sent if name == topic]

    def test_event_of_a_recorded_sound_has_its_real_times(self) -> None:
        self.update(NOW + 20, ("bark", 0.8, NOW, NOW + 5))
        [created] = self.get_events(EventMetadataTypeEnum.manual_event_create)
        start, camera, label, id, _, score, *_, kind, _, lead = created

        self.assertEqual((start, camera, label, score), (NOW, "door", "bark", 0.8))
        self.assertTrue(id.startswith(f"{NOW}-"))
        self.assertEqual(kind, "audio")
        # nothing has to be added in front of it
        self.assertEqual(lead, 0)
        self.assertEqual(self.get_states(), ["ON"])

        # it was last heard 30 seconds ago
        self.update(NOW + 34)
        self.assertEqual(self.get_states(), ["ON"])
        self.update(NOW + 36)
        self.assertEqual(self.get_states(), ["ON", "OFF"])
        self.assertEqual(
            self.get_events(EventMetadataTypeEnum.manual_event_end), [(id, NOW + 5)]
        )

    def test_recorded_sound_that_goes_on_is_one_event(self) -> None:
        self.update(NOW + 20, ("bark", 0.8, NOW, NOW + 5))
        self.update(NOW + 30, ("bark", 0.9, NOW + 12, NOW + 18))
        # an older one that was found later
        self.update(NOW + 31, ("bark", 0.7, NOW + 2, NOW + 4))
        self.update(NOW + 47)
        self.assertEqual(self.get_states(), ["ON"])
        self.update(NOW + 49)

        [created] = self.get_events(EventMetadataTypeEnum.manual_event_create)
        self.assertEqual(
            self.get_events(EventMetadataTypeEnum.manual_event_end),
            [(created[3], NOW + 18)],
        )

    def test_sound_from_a_minute_ago_ends_right_away(self) -> None:
        self.update(NOW + 60, ("bark", 0.8, NOW, NOW + 5))

        self.assertEqual(self.get_states(), ["ON", "OFF"])
        [created] = self.get_events(EventMetadataTypeEnum.manual_event_create)
        self.assertEqual(
            self.get_events(EventMetadataTypeEnum.manual_event_end),
            [(created[3], NOW + 5)],
        )
        self.assertEqual(self.get_states("door/audio/all"), ["OFF"])

    def test_live_sound_is_like_before(self) -> None:
        self.update(NOW, ("bark", 0.8))
        self.update(NOW + 10, ("bark", 0.9))
        self.update(NOW + 39)
        self.assertEqual(self.get_states(), ["ON"])
        self.update(NOW + 41)

        [created] = self.get_events(EventMetadataTypeEnum.manual_event_create)
        self.assertEqual(created[0], NOW)
        # as long as the camera's setting says
        self.assertIsNone(created[-1])
        self.assertEqual(
            self.get_events(EventMetadataTypeEnum.manual_event_end),
            [(created[3], NOW + 41)],
        )

    def test_all_end_when_the_live_detection_stops(self) -> None:
        self.update(NOW + 20, ("bark", 0.8, NOW, NOW + 5), ("siren", 0.8, NOW, NOW + 9))
        self.datetime.datetime.now.return_value.timestamp.return_value = NOW + 21
        self.manager.expire_all("door")

        self.assertEqual(self.get_states(), ["ON", "OFF"])
        self.assertEqual(self.get_states("door/audio/siren"), ["ON", "OFF"])
        self.assertEqual(self.manager.current_audio_detections["door"], {})


if __name__ == "__main__":
    unittest.main()
