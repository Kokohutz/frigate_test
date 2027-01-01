"""Tests for how sounds that others have recognized become events."""

import os
import time
from typing import Any
from unittest.mock import MagicMock

import cv2
import numpy as np

from frigate.models import Event, ReviewSegment, Timeline
from frigate.review import late
from frigate.sounds import keeper, save, worklist
from frigate.sounds.keeper import GIVE_UP_INTERVAL, SoundKeeper
from frigate.sounds.kinds import SoundEnum
from frigate.sounds.report import NamedSound
from frigate.test.http_api.base_sounds_test import SoundsTestCase

BARK = SoundEnum.bark
ALARM = SoundEnum.fire_alarm


class KeeperTestCase(SoundsTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = self.configure()
        self.clips = os.path.join(self.directory, "clips")
        self.thumbs = os.path.join(self.directory, "thumbs")
        self.pictures = MagicMock(side_effect=self.get_picture)
        self.reporter = MagicMock(going_on={})
        os.makedirs(self.clips)

        for what in (
            (save, "CLIPS_DIR", self.clips),
            (late, "CLIPS_DIR", self.clips),
            (save, "THUMB_DIR", self.thumbs),
            (late, "get_image_from_recording", self.pictures),
            (keeper, "InterProcessRequestor", MagicMock()),
            (keeper, "SoundReporter", MagicMock(return_value=self.reporter)),
        ):
            self.replace(*what)

        self.keeper = SoundKeeper(lambda: self.config)

    def get_picture(
        self, ffmpeg: Any, path: str, offset: float, codec: str, height: int | None
    ) -> bytes | None:
        """Return a picture whose brightness tells from which second it is."""
        if not os.path.exists(path):
            return None

        size = (height, height * 16 // 9) if height else (360, 640)
        picture = np.full((*size, 3), 20 * int(offset), np.uint8)
        return cv2.imencode(".bmp", picture)[1].tobytes()

    def hear(
        self,
        label: SoundEnum,
        age: float,
        end_age: float,
        score: float = 0.8,
        camera: str = "front_door",
    ) -> NamedSound:
        """Take in a sound that could be heard so many seconds ago, and save it."""
        sound = NamedSound(label, score, self.now - age, self.now - end_age)
        self.keeper.take(camera, [sound], -20)

        while not self.keeper.heard.empty():
            self.keeper.work(self.keeper.heard.get())

        return sound

    def get_timeline(self) -> list[dict[str, Any]]:
        return list(
            Timeline.select(
                Timeline.source_id,
                Timeline.class_type,
                Timeline.source,
                Timeline.camera,
                Timeline.timestamp,
                Timeline.data,
            ).dicts()
        )

    def get_reported(self) -> list[tuple[str, list[NamedSound], float]]:
        return [call.args for call in self.reporter.report.call_args_list]


class TestKeeper(KeeperTestCase):
    def test_news_take_the_way_of_live_sounds(self) -> None:
        self.add_recording("one", 30)
        sound = self.hear(ALARM, 25, 21)
        self.assertEqual(self.get_reported(), [("front_door", [sound], -20)])
        # somebody else makes the event
        self.assertEqual(Event.select().count(), 0)

    def test_older_sounds_become_events_right_away(self) -> None:
        self.add_recording("one", 1000)
        sound = self.hear(ALARM, 996.5, 993, 0.83)
        self.assertEqual(self.get_reported(), [])
        event = Event.get()
        self.assertEqual(
            (event.label, event.camera, event.start_time, event.end_time),
            ("fire_alarm", "front_door", sound.start, sound.end),
        )
        self.assertTrue(event.id.startswith(f"{sound.start}-"))
        self.assertTrue(event.has_clip and event.has_snapshot)
        self.assertEqual(
            event.data,
            {
                "type": "audio",
                "score": 0.83,
                "top_score": 0.83,
                "snapshot_clean": True,
                # there's one every two seconds that's easy to decode
                "snapshot_frame_time": self.now - 996,
            },
        )
        self.assertEqual(
            self.get_timeline(),
            [
                {
                    "source_id": event.id,
                    "class_type": "heard",
                    "source": "audio",
                    "camera": "front_door",
                    "timestamp": sound.start,
                    "data": {"label": "fire_alarm", "sub_label": None},
                }
            ],
        )

    def test_events_show_their_moment(self) -> None:
        self.add_recording("one", 1000)
        self.hear(ALARM, 996.5, 993)
        event = Event.get()
        picture = cv2.imread(
            os.path.join(self.clips, f"front_door-{event.id}-clean.webp")
        )
        small = cv2.imread(os.path.join(self.thumbs, "front_door", f"{event.id}.webp"))
        self.assertEqual(picture.shape, (720, 1280, 3))
        self.assertEqual(small.shape[0], save.THUMB_HEIGHT)
        # the fifth second
        self.assertAlmostEqual(float(picture.mean()), 80, delta=2)
        # ffmpeg has to decode two pictures instead of all since the last keyframe
        self.assertEqual(self.pictures.call_args.args[2], 4.001)

    def test_alarms_are_alerts_and_the_others_are_not(self) -> None:
        self.add_recording("one", 1000)
        self.add_recording("two", 600)
        alarm = self.hear(ALARM, 996, 993)
        bark = self.hear(BARK, 596, 593)
        items = list(ReviewSegment.select().order_by(ReviewSegment.start_time))
        self.assertEqual(
            [(i.severity, i.data["audio"], i.start_time, i.end_time) for i in items],
            [
                ("alert", ["fire_alarm"], alarm.start, alarm.end),
                ("detection", ["bark"], bark.start, bark.end),
            ],
        )
        self.assertEqual(
            [item.data["detections"] for item in items],
            [[e.id] for e in Event.select().order_by(Event.start_time)],
        )
        self.assertTrue(all(os.path.exists(item.thumb_path) for item in items))

    def test_joins_what_has_happened_at_the_same_time(self) -> None:
        self.add_recording("one", 1000)
        self.insert_mock_review_segment(
            "person",
            self.now - 1010,
            self.now - 998,
            "detection",
            {"detections": ["1"], "objects": ["person"], "audio": []},
        )
        sound = self.hear(ALARM, 996, 993)
        item = ReviewSegment.get()
        self.assertEqual(item.severity, "alert")
        self.assertEqual(item.end_time, sound.end)
        self.assertEqual(item.data["objects"], ["person"])
        self.assertEqual(item.data["audio"], ["fire_alarm"])
        self.assertEqual(len(item.data["detections"]), 2)

    def test_goes_on_with_an_event_that_has_ended(self) -> None:
        self.add_recording("one", 1000)
        self.add_event("known", "bark", 1010, 1002)
        self.hear(BARK, 996, 993, 0.9)
        event = Event.get()
        self.assertEqual(event.start_time, self.now - 1010)
        self.assertEqual(event.end_time, self.now - 993)
        self.assertEqual((event.data["score"], event.data["top_score"]), (0.7, 0.9))
        self.assertEqual(self.pictures.call_count, 0)

    def test_an_event_may_have_started_earlier(self) -> None:
        # the most recent recordings come first
        self.add_recording("one", 60)
        self.add_event("known", "bark", 40, None)
        Timeline.insert(
            timestamp=self.now - 40,
            camera="front_door",
            source="audio",
            source_id="known",
            class_type="heard",
            data={"label": "bark", "sub_label": None},
        ).execute()
        sound = self.hear(BARK, 57, 50)
        self.assertEqual(self.get_reported(), [])
        event = Event.get()
        # others decide when it ends
        self.assertEqual((event.start_time, event.end_time), (sound.start, None))
        self.assertEqual(self.get_timeline()[0]["timestamp"], sound.start)

    def test_an_event_that_goes_on_stays_open(self) -> None:
        self.add_recording("one", 30)
        self.add_event("known", "bark", 40, None)
        sound = self.hear(BARK, 25, 21)
        self.assertEqual(self.get_reported(), [("front_door", [sound], -20)])
        self.assertEqual(Event.get().start_time, self.now - 40)
        self.assertEqual(self.keeper.reported, [])

    def test_other_events_dont_matter(self) -> None:
        self.add_recording("one", 1000)
        self.add_event("other sound", "siren", 1000, 990)
        self.add_event("other camera", "bark", 1000, 990, "garden")
        self.add_event("long ago", "bark", 1100, 1050)
        self.add_event("later", "bark", 900, 890)
        # somebody has called it that
        self.add_event("by hand", "bark", 1000, 990, type="api")
        self.hear(BARK, 996, 993)
        self.assertEqual(Event.select().count(), 6)

    def test_recordings_may_be_gone(self) -> None:
        os.remove(self.add_recording("one", 1000))
        self.hear(BARK, 996, 993)
        self.hear(BARK, 696, 693)
        self.assertEqual(Event.select().count(), 0)
        self.assertEqual(ReviewSegment.select().count(), 0)
        self.assertEqual(Timeline.select().count(), 0)

    def test_cameras_may_be_gone(self) -> None:
        self.hear(BARK, 20, 18, camera="removed")
        self.assertEqual(self.get_reported(), [])

    def test_doesnt_end_because_of_a_mistake(self) -> None:
        self.reporter.report.side_effect = [OSError("disk full"), None]
        self.keeper.start()
        self.addCleanup(self.keeper.close)
        sounds = [
            NamedSound(label, 0.8, self.now - 5, self.now - 4)
            for label in (BARK, ALARM)
        ]

        with self.assertLogs(keeper.logger, "ERROR"):
            self.keeper.take("front_door", sounds, -20)
            until = time.monotonic() + 5

            while len(self.get_reported()) < 2 and time.monotonic() < until:
                time.sleep(0.01)

        self.assertEqual(len(self.get_reported()), 2)
        thread = self.keeper.thread
        self.keeper.close()
        self.assertFalse(thread.is_alive())
        self.reporter.stop.assert_called_once()


class TestMoments(KeeperTestCase):
    """What's news gets the picture of its moment as soon as there's an event."""

    def setUp(self) -> None:
        super().setUp()
        self.add_recording("one", 30)
        self.sound = self.hear(BARK, 25.5, 21)
        self.thumbnail = os.path.join(self.clips, "review", "thumb.webp")
        os.makedirs(os.path.dirname(self.thumbnail))

    def add_saved(self, **data: Any) -> None:
        """Pretend that others have made the event and something for review."""
        self.add_event("saved", "bark", 25.5, None)
        ReviewSegment.insert(
            id="item",
            camera="front_door",
            start_time=self.sound.start,
            end_time=None,
            severity="detection",
            thumb_path=self.thumbnail,
            data={"audio": ["bark"], "objects": [], "detections": ["saved"], **data},
        ).execute()

    def show(self) -> None:
        """Wait until the event should be there."""
        [(at, heard)] = self.keeper.reported
        self.assertGreater(at, time.time())
        self.keeper.work(None)
        self.assertEqual(self.pictures.call_count, 0)
        self.keeper.reported = [(0, heard)]
        self.keeper.work(None)
        self.assertEqual(self.keeper.reported, [])

    def test_shows_who_was_there(self) -> None:
        self.add_saved()
        self.show()
        path = os.path.join(self.clips, "front_door-saved-clean.webp")
        self.assertAlmostEqual(float(cv2.imread(path).mean()), 80, delta=2)
        self.assertTrue(
            os.path.exists(os.path.join(self.thumbs, "front_door", "saved.webp"))
        )
        self.assertEqual(
            Event.get().data["snapshot_frame_time"], self.sound.start - 0.5
        )
        self.assertAlmostEqual(float(cv2.imread(self.thumbnail).mean()), 80, delta=2)

    def test_an_object_is_the_better_picture_for_review(self) -> None:
        self.add_saved(objects=["person"])
        self.show()
        self.assertFalse(os.path.exists(self.thumbnail))
        self.assertTrue(
            os.path.exists(os.path.join(self.clips, "front_door-saved-clean.webp"))
        )

    def test_it_may_belong_to_an_older_event(self) -> None:
        self.add_event("older", "bark", 50, None)
        self.show()
        self.assertEqual(self.pictures.call_count, 0)

    def test_the_recording_may_come_later(self) -> None:
        # whoever listens live is faster
        self.add_saved()
        self.sound = self.sound._replace(start=self.now - 5, end=self.now - 4)
        Event.update(start_time=self.sound.start).execute()
        self.keeper.reported = [
            (at, heard._replace(sound=self.sound)) for at, heard in self.keeper.reported
        ]
        self.show()
        self.assertEqual(self.pictures.call_count, 0)


class TestHousekeeping(KeeperTestCase):
    def test_gives_up_every_hour(self) -> None:
        give_up = self.replace(worklist, "give_up")
        self.config.cameras["garden"].audio.enabled = True
        self.keeper.work(None)
        give_up.assert_not_called()
        self.keeper.given_up_at -= GIVE_UP_INTERVAL
        self.keeper.work(None)
        self.keeper.work(None)
        give_up.assert_called_once_with(["garden"])

    def test_lets_sounds_end_only_if_there_were_any(self) -> None:
        self.keeper.work(None)
        self.reporter.let_end.assert_not_called()
        self.hear(BARK, 20, 18)
        self.reporter.let_end.assert_called_with(self.config)
