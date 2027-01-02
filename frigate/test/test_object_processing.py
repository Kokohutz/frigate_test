"""Tests for what happens to tracked objects in the main process."""

import json
import queue
import unittest
from collections import defaultdict
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, call, patch

from peewee import SqliteDatabase

from frigate.camera.state import CameraState
from frigate.config import FrigateConfig
from frigate.models import Event, ReviewSegment, Timeline
from frigate.review.types import SeverityEnum
from frigate.track import Step, object_processing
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


def _make_processor(test: unittest.TestCase, config: FrigateConfig) -> Any:
    """Make one without sockets."""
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
        test.addCleanup(patcher.stop)

    return TrackedObjectProcessor(
        config,
        dispatcher=MagicMock(),
        tracked_objects_queue=MagicMock(),
        ptz_autotracker_thread=MagicMock(),
        habits=MagicMock(),
        watcher=MagicMock(),
        stop_event=MagicMock(),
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
        self.config = _make_config()
        self.processor = _make_processor(self, self.config)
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


class TestUncertainObjects(unittest.TestCase):
    """What might only look like a person."""

    def test_nothing_is_done_with_them(self) -> None:
        processor = _make_processor(self, _make_config())
        camera = processor.camera_states["front_door"].camera_config

        for false_positive in (True, False):
            obj = _make_object()
            obj.false_positive = false_positive
            is_real = not false_positive

            for is_wanted in (
                processor.should_save_snapshot(camera, obj),
                processor.should_retain_recording(camera, obj),
                # Home Assistant shows these
                processor.should_mqtt_snapshot(camera.mqtt, obj),
            ):
                self.assertEqual(is_wanted, is_real)


class TestUnusualObjects(unittest.TestCase):
    def setUp(self) -> None:
        self.processor = _make_processor(self, _make_config())
        self.obj = MagicMock(
            false_positive=False,
            entered_zones=[],
            max_severity=SeverityEnum.alert,
            obj_data={"id": "1234.5-abcdef", "position_changes": 1},
            unusual=None,
            previous={"false_positive": False, "unusual": None},
        )
        self.obj.to_dict = lambda: {"unusual": self.obj.unusual}
        self.processor.habits.check.side_effect = self._check
        self.processor.habits.learn.side_effect = lambda obj: self.done.append("learn")
        self.done: list[str] = []

    def _check(self, obj: Any, now: float) -> None:
        # it needs to know whether anybody will hear about it
        self.assertIs(obj.has_snapshot, True)
        self.assertEqual(now, 7.0)
        obj.unusual = {"reason": "time"}
        self.done.append("check")

    def _tell(self, what: str) -> dict[str, Any]:
        """Something happens to the object. Returns what others are told."""
        for callback in self.processor.camera_states["front_door"].callbacks[what]:
            callback("front_door", self.obj, "front_door_7", 7.0)

        [event] = self.processor.event_sender.publish.call_args.args
        [topic, message] = self.processor.dispatcher.publish.call_args.args
        self.assertEqual(topic, "events")
        after = json.loads(message)["after"]
        self.assertEqual(after, event[4])
        return after

    def test_are_told_about_right_away(self) -> None:
        self.assertEqual(self._tell("update"), {"unusual": {"reason": "time"}})
        self.assertEqual(self.done, ["check"])

    def test_nothing_is_learned_before_they_were_judged(self) -> None:
        self.assertEqual(self._tell("end"), {"unusual": {"reason": "time"}})
        self.assertEqual(self.done, ["check", "learn"])

    def test_notes_when_a_camera_is_watched(self) -> None:
        self.processor.camera_states["front_door"] = MagicMock(tracked_objects={})
        self.processor.tracked_objects_queue.get.side_effect = [
            ("front_door", "front_door_7", 7.0, {}, [], [], [])
        ]
        self.processor.stop_event.is_set.side_effect = [False, True, True]
        self.processor.camera_config_subscriber = MagicMock()
        self.processor.sub_label_subscriber = MagicMock()
        self.processor.sub_label_subscriber.check_for_update.return_value = None

        self.processor.run()

        self.processor.habits.watch.assert_called_once_with("front_door", 7.0)

    def test_who_was_recognized_after_they_had_left(self) -> None:
        self.processor.tracked_objects_queue.get.side_effect = queue.Empty
        self.processor.stop_event.is_set.side_effect = [False, True]
        self.processor.camera_config_subscriber = MagicMock()
        self.processor.sub_label_subscriber = MagicMock()
        self.processor.sub_label_subscriber.check_for_update.side_effect = [
            ("event_metadata/late_name", "1234.5-abcdef"),
            None,
        ]

        self.processor.run()

        self.processor.watcher.recognize.assert_called_once_with("1234.5-abcdef")

    def test_who_is_a_stranger(self) -> None:
        self.processor.tracked_objects_queue.get.side_effect = queue.Empty
        self.processor.stop_event.is_set.side_effect = [False, True]
        self.processor.camera_config_subscriber = MagicMock()
        self.processor.sub_label_subscriber = MagicMock()
        self.processor.sub_label_subscriber.check_for_update.side_effect = [
            # the way it arrives
            ("event_metadata/stranger", ["1234.5-abcdef", True]),
            None,
        ]

        self.processor.run()

        self.processor.watcher.meet_stranger.assert_called_once_with(
            "1234.5-abcdef", True
        )

    def test_what_could_be_heard_long_ago(self) -> None:
        self.processor.tracked_objects_queue.get.side_effect = queue.Empty
        self.processor.stop_event.is_set.side_effect = [False, True]
        self.processor.camera_config_subscriber = MagicMock()
        self.processor.sub_label_subscriber = MagicMock()
        self.processor.sub_label_subscriber.check_for_update.side_effect = [
            # the way it arrives
            ("event_metadata/late_sound", ["front_door", "bark", "1234.5-abcdef", 1.5]),
            None,
        ]

        self.processor.run()

        self.processor.watcher.hear.assert_called_once_with(
            "front_door", "bark", "1234.5-abcdef", 1.5
        )

    def test_what_can_be_heard_right_now(self) -> None:
        config = self.processor.config.cameras["front_door"]
        self.processor.camera_states["front_door"] = MagicMock(camera_config=config)

        for source, lead in (("audio", 0), ("audio", None), ("api", 0)):
            self.processor.create_manual_event(
                (20, "front_door", "bark", source, True, 1, "", None, source, {}, lead)
            )

        # not when its recording starts
        self.assertEqual(
            self.processor.watcher.hear.call_args_list,
            [call("front_door", "bark", "audio", 20)] * 2,
        )


class TestFramesThatWereLeftOut(unittest.TestCase):
    """A viewing device tells where objects were while the camera rested."""

    PASSED = {"severity": "alert", "since": 8.4, "zones": [], "boxes": [(1, 2, 3, 4)]}

    def setUp(self) -> None:
        self.processor = _make_processor(self, _make_config())
        self.obj = MagicMock()
        self.obj.to_dict.return_value = {"id": "a"}
        self.obj.take_passed.side_effect = [self.PASSED, None, None]
        self.state = MagicMock(tracked_objects={"a": self.obj})
        self.processor.camera_states["front_door"] = self.state
        self.processor.camera_config_subscriber = MagicMock()
        self.processor.sub_label_subscriber = MagicMock()
        self.processor.sub_label_subscriber.check_for_update.return_value = None
        self.published = self.processor.detection_publisher.publish

    def _run(self, *items: tuple[str | None, float, list[Step]]) -> None:
        """Take these out of the queue: name of the picture, its time, and steps."""
        self.processor.tracked_objects_queue.get.side_effect = [
            ("front_door", name, time, {}, [], [], steps) for name, time, steps in items
        ]
        # it's asked in the loop, and also before each look for events that have ended
        ended = self.processor.event_end_subscriber.check_for_update
        ended.side_effect = [("a", "front_door", True), None] * len(items)
        turns = iter([False, False, False] * len(items))
        self.processor.stop_event.is_set.side_effect = lambda: next(turns, True)
        self.processor.run()

    def test_there_is_no_picture_of_them(self) -> None:
        steps = [Step("a", 8.4, (1, 2, 3, 4), 0, 1)]

        self._run((None, 8.4, steps))

        self.state.follow.assert_called_once_with(steps)
        self.state.update.assert_not_called()
        # nobody else can do anything with it
        self.published.assert_not_called()
        self.obj.take_passed.assert_not_called()
        # but messages about somebody who is somewhere, and what has ended, don't wait
        self.processor.watcher.watch.assert_called_once_with(self.state, 8.4)
        self.state.finished.assert_called_once_with("a")

    def test_they_come_along_with_the_next_picture(self) -> None:
        steps = [Step("a", 9.8, (1, 2, 3, 4), 0, 1)]

        self._run((None, 8.4, []), ("front_door_7", 10.0, steps), ("frame", 10.2, []))

        self.assertEqual(
            [call.args for call in self.state.update.call_args_list],
            [
                ("front_door_7", 10.0, {}, [], [], steps),
                ("frame", 10.2, {}, [], [], []),
            ],
        )
        messages = [call.args[0] for call in self.published.call_args_list]
        self.assertEqual([message[2] for message in messages], [10.0, 10.2])
        # once, as text, and only for those who look at frames
        self.assertEqual(
            [message[3] for message in messages],
            [[{"id": "a", "passed": self.PASSED}], [{"id": "a", "passed": None}]],
        )
        self.assertNotIn("passed", self.obj.to_dict.return_value)


class TestNames(unittest.TestCase):
    """Somebody tells who it was."""

    def setUp(self) -> None:
        self.db = SqliteDatabase(":memory:")
        self.enterContext(self.db.bind_ctx([Event, ReviewSegment, Timeline]))
        self.db.create_tables([Event, ReviewSegment, Timeline])
        self.addCleanup(self.db.close)
        self.processor = _make_processor(self, _make_config())

    def _event(self, id: str, start: float, end: float) -> None:
        Event.insert(
            id=id,
            label="person",
            camera="front_door",
            start_time=start,
            end_time=end,
            top_score=0.8,
            score=0.8,
            false_positive=False,
            zones=[],
            thumbnail="",
            region=[],
            box=[],
            area=0,
            has_clip=True,
            has_snapshot=True,
            ratio=1.0,
            plus_id="",
            model_hash="",
            detector_type="",
            model_type="",
            data={},
        ).execute()

    def _review(self, id: str, start: float, end: float, *ids: str) -> None:
        ReviewSegment.insert(
            id=id,
            camera="front_door",
            start_time=start,
            end_time=end,
            severity="alert",
            thumb_path=id,
            data={"detections": ids, "objects": ["person"] * len(ids)},
        ).execute()

    def _changed(self) -> list[dict[str, Any]]:
        calls = self.processor.requestor.send_data.call_args_list
        return [call.args[1] for call in calls]

    def test_get_into_the_review_item_with_all_of_them(self) -> None:
        # items start and end somewhat before and after what's in them
        self._event("a", 1000, 1010)
        self._event("b", 1050, 1060)
        self._review("early", 100, 900, "x")
        self._review("item", 995, 1070, "a", "b")

        self.processor.set_sub_label("b", "Sam", 1.0)

        self.assertEqual(Event.get_by_id("b").sub_label, "Sam")
        [changed] = self._changed()
        self.assertEqual(changed["id"], "item")
        self.assertEqual(changed["data"]["sub_labels"], ["Sam"])
        self.assertEqual(
            sorted(changed["data"]["objects"]), ["person", "person-verified"]
        )

    def test_can_be_taken_away(self) -> None:
        self._event("a", 1000, 1010)
        self._review("item", 995, 1020, "a")
        self.processor.set_sub_label("a", "Sam", 1.0)
        self.processor.set_sub_label("a", None, None)
        self.assertIsNone(Event.get_by_id("a").sub_label)
        self.assertEqual(self._changed()[-1]["data"]["sub_labels"], [])
        self.assertEqual(self._changed()[-1]["data"]["objects"], ["person"])

    def test_of_somebody_who_is_still_there(self) -> None:
        somebody = MagicMock(
            obj_data={"id": "a", "sub_label": None}, last_published=1000
        )
        self.processor.camera_states = {
            "front": MagicMock(tracked_objects={"a": somebody}),
        }
        self.processor.set_sub_label("a", "Sam", 0.9)
        self.assertEqual(somebody.obj_data["sub_label"], ("Sam", 0.9))
        # so the next frame tells everybody
        self.assertEqual(somebody.last_published, 0)
        self.processor.set_sub_label("a", None, None)
        self.assertIsNone(somebody.obj_data["sub_label"])

    def test_plates(self) -> None:
        car = MagicMock(
            obj_data={"id": "a", "recognized_license_plate": None}, last_published=1000
        )
        self.processor.camera_states = {"front": MagicMock(tracked_objects={"a": car})}
        self._event("a", 1000, 1010)
        field = "recognized_license_plate"

        self.processor.set_object_attribute("a", field, "AB12CDE", 0.9)
        self.assertEqual(car.obj_data[field], ("AB12CDE", 0.9))
        # so the next frame tells everybody
        self.assertEqual(car.last_published, 0)
        self.assertEqual(
            Event.get_by_id("a").data, {field: "AB12CDE", f"{field}_score": 0.9}
        )

        self.processor.set_object_attribute("a", field, None, None)
        self.assertIsNone(car.obj_data[field])
        self.assertEqual(Event.get_by_id("a").data, {})

    def test_everybody_who_watches_learns_the_plate(self) -> None:
        state = CameraState.__new__(CameraState)
        state.name = "front"
        state.model = MagicMock(all_attributes=[])
        told: list[dict[str, Any]] = []
        state.callbacks = {"camera_activity": [lambda _, news: told.append(news)]}

        for plate in (None, ("AB12CDE", 0.9)):
            car = MagicMock(
                false_positive=False,
                obj_data=defaultdict(
                    int, label="car", sub_label=None, recognized_license_plate=plate
                ),
            )
            state._tell_activity({"a": car}, True)

        self.assertEqual(
            [news["objects"][0]["plate"] for news in told], [None, "AB12CDE"]
        )

    def test_keeps_what_others_write_at_the_same_moment(self) -> None:
        for change in (
            lambda: self.processor.set_sub_label("a", "Sam", 0.9),
            lambda: self.processor.set_object_attribute(
                "a", "recognized_license_plate", "AB12CDE", 0.9
            ),
        ):
            Event.delete().execute()
            self._event("a", 1000, 1010)
            event = Event.get_by_id("a")

            def get(*_: Any) -> Event:
                # right after this, somebody else saves something
                Event.update(
                    data=Event.data.update({"path": [1]}), end_time=1020
                ).execute()
                return event

            with patch.object(Event, "get", get):
                change()

            saved = Event.get(Event.id == "a")
            self.assertEqual(saved.data.pop("path"), [1])
            self.assertEqual(len(saved.data), 1 + ("recognized" in str(saved.data)))
            self.assertEqual(saved.end_time, 1020)


if __name__ == "__main__":
    unittest.main()
