"""Tests for how sounds that others have recognized become events."""

import json
import os
import time
from typing import Any
from unittest.mock import MagicMock

import cv2
import numpy as np

from frigate.comms.event_metadata_updater import EventMetadataTypeEnum
from frigate.models import Event, ReviewSegment, Timeline
from frigate.review import late
from frigate.sounds import keeper, save, worklist
from frigate.sounds.keeper import GIVE_UP_INTERVAL, HeardSound, SoundKeeper
from frigate.sounds.kinds import SoundEnum
from frigate.sounds.report import NamedSound
from frigate.test.http_api.base_sounds_test import SoundsTestCase

BARK = SoundEnum.bark
ALARM = SoundEnum.fire_alarm
SIREN = SoundEnum.siren
CAR_ALARM = SoundEnum.car_alarm


class KeeperTestCase(SoundsTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = self.configure()
        self.clips = os.path.join(self.directory, "clips")
        self.thumbs = os.path.join(self.directory, "thumbs")
        self.pictures = MagicMock(side_effect=self.get_picture)
        self.requestor = MagicMock()
        self.reporter = MagicMock(going_on={})
        self.teller = MagicMock()
        os.makedirs(self.clips)

        for what in (
            (save, "CLIPS_DIR", self.clips),
            (late, "CLIPS_DIR", self.clips),
            (save, "THUMB_DIR", self.thumbs),
            (late, "get_image_from_recording", self.pictures),
            (keeper, "InterProcessRequestor", MagicMock(return_value=self.requestor)),
            (keeper, "SoundReporter", MagicMock(return_value=self.reporter)),
            (keeper, "EventMetadataPublisher", MagicMock(return_value=self.teller)),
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

    def name(
        self,
        label: SoundEnum,
        age: float,
        end_age: float,
        score: float = 0.8,
        camera: str = "front_door",
        loudness: float = -20,
    ) -> HeardSound:
        """Make a sound that could be heard so many seconds ago."""
        sound = NamedSound(label, score, self.now - age, self.now - end_age)
        return HeardSound(camera, sound, loudness)

    def take(self, *found: HeardSound) -> None:
        """Take in what somebody has heard, and save it."""
        self.keeper.take(found)

        while not self.keeper.heard.empty():
            self.keeper.work(self.keeper.heard.get())

    def hear(self, *args: Any, **kwargs: Any) -> NamedSound:
        """Take in only one sound."""
        heard = self.name(*args, **kwargs)
        self.take(heard)
        return heard.sound

    def wait(self) -> None:
        """Let as much time pass as it takes others to save an event."""
        self.keeper.reported = [one._replace(at=0) for one in self.keeper.reported]
        self.keeper.work(None)

    def add_item(self, age: float, end_age: float | None, **more: Any) -> None:
        """Add something for review that somebody else has seen."""
        ReviewSegment.insert(
            **{
                "id": "item",
                "camera": "front_door",
                "start_time": self.now - age,
                "end_time": None if end_age is None else self.now - end_age,
                "severity": "detection",
                "thumb_path": os.path.join(self.clips, "thumb.webp"),
                "data": {"detections": ["1"], "objects": ["person"], "audio": []},
                **more,
            }
        ).execute()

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

    def get_reported(self) -> list[tuple[str, list[NamedSound]]]:
        """Get what others were asked to make events of."""
        return [call.args for call in self.reporter.make_events.call_args_list]

    def get_going_on(self) -> list[tuple[str, NamedSound, float]]:
        """Get what others were asked to show for review."""
        return [call.args for call in self.reporter.add_to_review.call_args_list]

    def get_told(self) -> list[dict[str, Any]]:
        """Get what everybody was told about the review list."""
        calls = self.requestor.send_data.call_args_list
        self.assertTrue(all(call.args[0] == "reviews" for call in calls))
        return [json.loads(call.args[1]) for call in calls]


class TestLongAgo(KeeperTestCase):
    """What was recorded so long ago that it's no news any more."""

    def test_becomes_an_event_right_away(self) -> None:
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

    def test_shows_its_moment(self) -> None:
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

    def test_only_rules_for_messages_hear_of_it(self) -> None:
        self.add_recording("one", 1000)
        sound = self.hear(ALARM, 996, 993)
        self.assertEqual(self.get_told(), [])
        self.teller.publish.assert_called_once_with(
            ("front_door", "fire_alarm", Event.get().id, sound.start),
            EventMetadataTypeEnum.late_sound.value,
        )

    def test_alarms_are_alerts_and_the_others_are_not(self) -> None:
        self.add_recording("one", 1000)
        self.add_recording("two", 900)
        alarm = self.hear(ALARM, 996, 993)
        bark = self.hear(BARK, 896, 893)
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
        # as long as it would still have been the same event
        self.add_item(1040, 1025)
        sound = self.hear(ALARM, 996, 993)
        item = ReviewSegment.get()
        self.assertEqual(item.severity, "alert")
        self.assertEqual((item.start_time, item.end_time), (self.now - 1040, sound.end))
        self.assertEqual(item.data["objects"], ["person"])
        self.assertEqual(item.data["audio"], ["fire_alarm"])
        self.assertEqual(len(item.data["detections"]), 2)

    def test_doesnt_join_what_came_later(self) -> None:
        self.add_recording("one", 1000)
        self.add_item(900, None)
        sound = self.hear(BARK, 996, 993)
        self.assertEqual(self.get_going_on(), [])
        item = ReviewSegment.get(ReviewSegment.start_time == sound.start)
        self.assertEqual((item.end_time, item.data["audio"]), (sound.end, ["bark"]))

    def test_may_belong_to_what_still_goes_on(self) -> None:
        self.add_recording("one", 1000)
        self.add_item(1100, None)
        sound = self.hear(BARK, 996, 993)
        self.assertEqual(self.get_going_on(), [("front_door", sound, -20)])
        self.assertEqual(ReviewSegment.select().count(), 1)

    def test_goes_on_with_an_event_that_has_ended(self) -> None:
        self.add_recording("one", 1000)
        self.add_event("known", "bark", 1010, 1002)
        self.add_item(1010, 1002)
        self.hear(BARK, 996, 993, 0.9)
        event = Event.get()
        self.assertEqual(event.start_time, self.now - 1010)
        self.assertEqual(event.end_time, self.now - 993)
        self.assertEqual((event.data["score"], event.data["top_score"]), (0.7, 0.9))
        self.assertEqual(self.pictures.call_count, 0)
        item = ReviewSegment.get()
        self.assertEqual(item.end_time, self.now - 993)
        self.assertEqual(item.data["detections"], ["1", "known"])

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
        self.teller.publish.assert_not_called()

    def test_cameras_may_be_gone(self) -> None:
        self.hear(BARK, 20, 18, camera="removed")
        self.assertEqual(self.get_reported(), [])


class TestNews(KeeperTestCase):
    """What was recorded a moment ago, so that somebody may still want to know."""

    def setUp(self) -> None:
        super().setUp()
        self.add_recording("one", 30)

    def hear_bark(self) -> NamedSound:
        """Hear something, and let others make an event of it."""
        sound = self.hear(BARK, 25.5, 21)
        self.assertEqual(self.get_reported(), [("front_door", [sound])])
        self.assertEqual(Event.select().count(), 0)
        self.add_event("saved", "bark", 25.5, None)
        return sound

    def test_takes_the_way_of_live_sounds(self) -> None:
        sound = self.hear_bark()
        self.assertEqual(self.keeper.reported[0].heard.sound, sound)
        self.assertEqual(self.get_going_on(), [])
        # it takes a while to save it
        self.keeper.work(None)
        self.assertEqual(self.pictures.call_count, 0)
        self.assertEqual(len(self.keeper.reported), 1)

        self.wait()
        self.assertEqual(self.keeper.reported, [])
        path = os.path.join(self.clips, "front_door-saved-clean.webp")
        self.assertAlmostEqual(float(cv2.imread(path).mean()), 80, delta=2)
        self.assertTrue(
            os.path.exists(os.path.join(self.thumbs, "front_door", "saved.webp"))
        )
        self.assertEqual(Event.get().data["snapshot_frame_time"], sound.start - 0.5)

    def test_gets_its_own_item(self) -> None:
        sound = self.hear_bark()
        self.wait()
        item = ReviewSegment.get()
        self.assertEqual(
            (item.start_time, item.end_time, item.severity, item.data["detections"]),
            (sound.start, sound.end, "detection", ["saved"]),
        )
        self.assertAlmostEqual(float(cv2.imread(item.thumb_path).mean()), 80, delta=2)
        first, last = self.get_told()
        self.assertEqual((first["type"], last["type"]), ("new", "end"))
        self.assertEqual(
            last["after"],
            {
                name: getattr(item, name)
                for name in (
                    "id",
                    "camera",
                    "start_time",
                    "end_time",
                    "severity",
                    "thumb_path",
                    "data",
                )
            },
        )
        self.assertEqual(self.get_going_on(), [])

    def test_joins_an_item_that_has_ended(self) -> None:
        self.add_item(50, 24)
        sound = self.hear_bark()
        self.wait()
        item = ReviewSegment.get()
        self.assertEqual(
            (item.end_time, item.data["audio"], item.data["detections"]),
            (sound.end, ["bark"], ["1", "saved"]),
        )
        [told] = self.get_told()
        self.assertEqual(told["type"], "update")
        self.assertEqual(
            (told["before"]["end_time"], told["before"]["data"]["audio"]),
            (self.now - 24, []),
        )
        self.assertEqual(
            (told["after"]["end_time"], told["after"]["data"]["audio"]),
            (sound.end, ["bark"]),
        )
        self.assertEqual(
            (told["after"]["id"], told["after"]["camera"], told["after"]["severity"]),
            ("item", "front_door", "detection"),
        )

    def test_joins_an_item_that_goes_on(self) -> None:
        self.add_item(20, None)
        sound = self.hear_bark()
        self.wait()
        self.assertEqual(self.get_going_on(), [("front_door", sound, -20)])
        self.assertEqual(self.get_told(), [])
        self.assertEqual(ReviewSegment.get().data["audio"], [])

    def test_others_make_the_item_without_a_picture(self) -> None:
        sound = self.hear_bark()
        self.pictures.side_effect = None
        self.pictures.return_value = None
        self.wait()
        self.assertEqual(self.get_going_on(), [("front_door", sound, -20)])
        self.assertEqual(ReviewSegment.select().count(), 0)

    def test_goes_on_over_several_recordings(self) -> None:
        """Somebody has listened to all of them at the same time."""
        self.add_recording("two", 40)
        self.add_recording("three", 50)
        self.take(
            self.name(SIREN, 31, 30, 0.9),
            self.name(SIREN, 30, 22, 0.7, loudness=-10),
            self.name(BARK, 28, 27),
            self.name(SIREN, 38, 31, 0.8),
            # too long ago to be the same
            self.name(SIREN, 200, 190, 0.8),
            self.name(SIREN, 30, 29, camera="garden"),
        )
        self.assertEqual(
            self.get_reported(),
            [
                (camera, [NamedSound(label, score, self.now - age, self.now - end)])
                for camera, label, score, age, end in (
                    ("front_door", SIREN, 0.8, 200, 190),
                    ("front_door", SIREN, 0.9, 38, 22),
                    ("garden", SIREN, 0.8, 30, 29),
                    ("front_door", BARK, 0.8, 28, 27),
                )
            ],
        )
        self.assertEqual(self.keeper.reported[1].heard.loudness, -10)

    def test_what_sounds_alike_gets_one_name(self) -> None:
        for expected, *sounds in (
            # that's only a siren, which is clear as soon as all of it is known
            (
                [SIREN],
                self.name(SIREN, 28, 27, 0.69),
                self.name(CAR_ALARM, 28, 26, 0.7),
                self.name(SIREN, 27, 20, 0.9),
            ),
            ([CAR_ALARM], self.name(SIREN, 26, 25, 0.6), self.name(CAR_ALARM, 28, 20)),
            # one of them goes on, and the other one is only there for a moment
            (
                [SIREN],
                self.name(SIREN, 28, 20, 0.7),
                self.name(CAR_ALARM, 26, 22, 0.79),
            ),
            # nobody knows
            (
                [SIREN, CAR_ALARM],
                self.name(SIREN, 28, 20, 0.7),
                self.name(CAR_ALARM, 27, 20, 0.61),
            ),
            (
                [SIREN, CAR_ALARM],
                self.name(SIREN, 28, 20, 0.7),
                self.name(CAR_ALARM, 26, 21, 0.79),
            ),
            # however short it is, this one is much surer
            (
                [CAR_ALARM],
                self.name(SIREN, 28, 20, 0.7),
                self.name(CAR_ALARM, 26, 24, 0.81),
            ),
            # one after the other
            (
                [SIREN, CAR_ALARM],
                self.name(SIREN, 28, 25, 0.9),
                self.name(CAR_ALARM, 23, 20, 0.6),
            ),
            # there are two cameras
            (
                [SIREN, CAR_ALARM],
                self.name(SIREN, 28, 20, 0.9),
                self.name(CAR_ALARM, 27, 20, 0.6, camera="garden"),
            ),
            # nothing else sounds like that
            (
                [SIREN, BARK],
                self.name(SIREN, 28, 20, 0.9),
                self.name(BARK, 27, 20, 0.6),
            ),
        ):
            with self.subTest(expected):
                self.reporter.make_events.reset_mock()
                self.keeper.reported = []
                self.take(*sounds)
                self.assertEqual(
                    [sounds[0].label for _, sounds in self.get_reported()], expected
                )

    def test_what_sounds_alike_may_be_known_already(self) -> None:
        """Others have listened to the next recording."""
        siren = self.name(SIREN, 20, 12, 0.9)

        for expected, label, age, end_age, score, camera in (
            # there may be a bit missing between two recordings
            ([], CAR_ALARM, 22.5, 20.5, 0.79, "front_door"),
            # that one goes on for longer
            ([], CAR_ALARM, 20, 18, 0.99, "front_door"),
            ([CAR_ALARM], CAR_ALARM, 20, 14, 0.81, "front_door"),
            # it was over by then
            ([CAR_ALARM], CAR_ALARM, 28, 22, 0.79, "front_door"),
            ([CAR_ALARM], CAR_ALARM, 22, 20, 0.79, "garden"),
            # nothing else sounds like that
            ([BARK], BARK, 22, 20, 0.6, "front_door"),
        ):
            for is_saved in (False, True):
                with self.subTest(label=label, score=score, is_saved=is_saved):
                    self.keeper.reported = []
                    Event.delete().execute()

                    if is_saved:
                        # the first score isn't the best one
                        self.add_event(
                            "siren", "siren", 20, 12, score=0.5, top_score=0.9
                        )
                    else:
                        self.take(siren)

                    self.reporter.make_events.reset_mock()
                    self.hear(label, age, end_age, score, camera)
                    self.assertEqual(
                        [sounds[0].label for _, sounds in self.get_reported()],
                        expected,
                    )

    def test_what_sounds_alike_may_still_go_on(self) -> None:
        self.add_event("siren", "siren", 35, None)
        self.hear(CAR_ALARM, 25, 15, 0.75)
        self.hear(CAR_ALARM, 4, 1, 0.75)
        self.assertEqual(self.get_reported(), [])
        self.reporter.report.assert_not_called()
        # and that's true for somebody who listens live
        self.hear(CAR_ALARM, 4, 1, 0.85)
        self.reporter.report.assert_called_once()

    def test_the_first_part_may_still_be_on_its_way(self) -> None:
        sound = self.hear_bark()
        Event.delete().execute()
        # others have listened to the next recording
        self.hear(BARK, 20, 15)
        self.hear(SIREN, 20, 15)
        self.assertEqual(
            [sounds[0].label for _, sounds in self.get_reported()], [BARK, SIREN]
        )
        self.assertEqual(len(self.keeper.early), 1)
        self.keeper.work(None)
        self.assertEqual(len(self.keeper.early), 1)

        # others had been ready to let it end
        self.add_event("saved", "bark", 25.5, 21)
        self.wait()
        self.assertEqual(self.keeper.early, [])
        event = Event.get()
        self.assertEqual(
            (event.start_time, event.end_time), (sound.start, self.now - 15)
        )
        # the same goes for the item
        item = ReviewSegment.get(ReviewSegment.start_time == sound.start)
        self.assertEqual(item.end_time, self.now - 15)
        self.assertEqual(
            [told["type"] for told in self.get_told()], ["new", "end", "update"]
        )

    def test_an_event_that_goes_on_stays_open(self) -> None:
        self.add_event("known", "bark", 40, None)
        sound = self.hear(BARK, 25, 21)
        # others have to know that it goes on
        self.assertEqual(self.get_reported(), [("front_door", [sound])])
        self.assertEqual(Event.get().start_time, self.now - 40)
        self.assertEqual(self.keeper.reported, [])
        self.assertEqual(self.get_going_on(), [("front_door", sound, -20)])

    def test_an_event_may_have_started_earlier(self) -> None:
        # the most recent recordings come first
        self.add_recording("two", 90)
        self.add_event("known", "bark", 60, None)
        Timeline.insert(
            timestamp=self.now - 60,
            camera="front_door",
            source="audio",
            source_id="known",
            class_type="heard",
            data={"label": "bark", "sub_label": None},
        ).execute()
        sound = self.hear(BARK, 87, 80)
        # that's too long ago to tell whether it goes on
        self.assertEqual(self.get_reported(), [])
        event = Event.get()
        # others decide when it ends
        self.assertEqual((event.start_time, event.end_time), (sound.start, None))
        self.assertEqual(self.get_timeline()[0]["timestamp"], sound.start)

    def test_may_belong_to_an_event_that_was_just_saved(self) -> None:
        self.hear(BARK, 25.5, 21)
        self.add_event("older", "bark", 50, None)
        self.wait()
        self.assertEqual(self.keeper.reported, [])
        # it has its own picture
        self.assertEqual(self.pictures.call_count, 0)

    def test_waits_for_a_busy_server_but_not_forever(self) -> None:
        self.hear(BARK, 25.5, 21)
        self.wait()
        self.assertEqual(len(self.keeper.reported), 1)
        since = time.time() - keeper.MAX_TIME_TO_SAVE
        self.keeper.reported = [self.keeper.reported[0]._replace(since=since)]
        self.wait()
        self.assertEqual(self.keeper.reported, [])
        self.assertEqual(ReviewSegment.select().count(), 0)

    def test_what_goes_on_right_now_needs_nobody_else(self) -> None:
        heard = self.name(ALARM, 4, 1)
        # that's all that one needs to know
        self.add_event("known", "fire_alarm", 10, None)
        self.take(heard)
        self.reporter.report.assert_called_once_with("front_door", [heard.sound], -20)
        self.assertEqual(self.get_reported(), [])
        self.assertEqual(self.keeper.reported, [])

    def test_doesnt_end_because_of_a_mistake(self) -> None:
        self.reporter.make_events.side_effect = [OSError("disk full"), None]
        self.keeper.start()
        self.addCleanup(self.keeper.close)

        with self.assertLogs(keeper.logger, "ERROR"):
            self.keeper.take([self.name(label, 15, 14) for label in (BARK, ALARM)])
            until = time.monotonic() + 5

            while len(self.get_reported()) < 2 and time.monotonic() < until:
                time.sleep(0.01)

        self.assertEqual(len(self.get_reported()), 2)
        thread = self.keeper.thread
        self.keeper.close()
        self.assertFalse(thread.is_alive())
        self.reporter.stop.assert_called_once()
        self.requestor.stop.assert_called_once()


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
