"""Tests for what happens to tracked objects in the main process."""

import unittest
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

from frigate.config import FrigateConfig
from frigate.review.types import SeverityEnum
from frigate.track import object_processing
from frigate.track.object_processing import TrackedObjectProcessor


def _make_config(**camera: Any) -> FrigateConfig:
    return FrigateConfig(
        mqtt={"host": "mqtt"},
        cameras={
            "front_door": {
                "ffmpeg": {
                    "inputs": [
                        {
                            "path": "rtsp://10.0.0.1:554/video",
                            "roles": ["detect", "record"],
                        }
                    ]
                },
                "detect": {"height": 720, "width": 1280, "fps": 5},
                "record": {"enabled": True},
                "snapshots": {"enabled": True},
                **camera,
            }
        },
    )


def _make_object(**data: Any) -> SimpleNamespace:
    return SimpleNamespace(
        false_positive=False,
        entered_zones=[],
        max_severity=SeverityEnum.detection,
        obj_data={"id": "1234.5-abcdef", "position_changes": 1, **data},
        is_stationary=lambda: False,
    )


class TestSettingsThatChange(unittest.TestCase):
    """The settings page replaces the whole config when something is saved, so what
    changes from then on only gets here if this listens to it."""

    def setUp(self) -> None:
        # no sockets
        for target in (
            "frigate.config.camera.updater.ConfigSubscriber",
            *(
                f"{object_processing.__name__}.{name}"
                for name in (
                    "DetectionPublisher",
                    "EventEndSubscriber",
                    "EventMetadataSubscriber",
                    "EventUpdatePublisher",
                    "InterProcessRequestor",
                )
            ),
        ):
            patcher = patch(target)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.config = _make_config()
        self.processor = TrackedObjectProcessor(
            self.config, MagicMock(), MagicMock(), MagicMock(), MagicMock()
        )
        self.camera = self.processor.camera_states["front_door"].camera_config

    def _change(self, section: str, **camera: Any) -> None:
        """Save one section, as the settings page does."""
        changed = _make_config(**camera).cameras["front_door"]
        subscriber: Any = self.processor.camera_config_subscriber.subscriber
        subscriber.check_for_update.side_effect = [
            (f"config/cameras/front_door/{section}", getattr(changed, section)),
            (None, None),
        ]
        self.processor.camera_config_subscriber.check_for_updates()

    def test_snapshots_can_be_switched_off(self) -> None:
        obj = _make_object()
        self.assertTrue(self.processor.should_save_snapshot(self.camera, obj))

        self._change("snapshots", snapshots={"enabled": False})

        self.assertFalse(self.processor.should_save_snapshot(self.camera, obj))

    def test_recording_can_be_switched_off(self) -> None:
        obj = _make_object()
        self.assertTrue(self.processor.should_retain_recording(self.camera, obj))

        self._change("record", record={"enabled": False})

        self.assertFalse(self.processor.should_retain_recording(self.camera, obj))

    def test_other_objects_can_become_alerts(self) -> None:
        self.assertNotIn("dog", self.camera.review.alerts.labels)

        self._change("review", review={"alerts": {"labels": ["person", "dog"]}})

        self.assertIn("dog", self.camera.review.alerts.labels)

    def test_pictures_for_mqtt_can_be_limited_to_a_zone(self) -> None:
        obj = _make_object()
        self.assertTrue(self.processor.should_mqtt_snapshot(self.camera.mqtt, obj))

        self._change(
            "mqtt",
            mqtt={"required_zones": ["porch"]},
            zones={"porch": {"coordinates": "0,0,1,0,1,1,0,1"}},
        )

        self.assertFalse(self.processor.should_mqtt_snapshot(self.camera.mqtt, obj))


if __name__ == "__main__":
    unittest.main()
