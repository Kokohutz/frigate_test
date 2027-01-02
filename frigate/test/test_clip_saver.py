"""Tests for the clips that rules save by themselves."""

import os
import tempfile
import threading
import unittest
from typing import Any
from unittest.mock import MagicMock, patch

from peewee import SqliteDatabase

from frigate.assistants import clips
from frigate.assistants.clip_saver import (
    HOUR,
    MOST_PER_HOUR,
    PART,
    SETTLE,
    STAYS,
    ClipSaver,
)
from frigate.assistants.clips import CASE_ID, Clips
from frigate.assistants.service import AssistantsService
from frigate.config import FrigateConfig
from frigate.jobs.export import ExportJob, ExportQueueFullError
from frigate.models import Event, Export, ExportCase, Recordings
from frigate.types import JobStatusTypesEnum

NOW = 1_800_000_000.0
MINUTE = 60
DAY = 24 * HOUR


def make_config(rules: list[dict[str, Any]], **auto_clips: Any) -> FrigateConfig:
    return FrigateConfig(
        **{
            "mqtt": {"enabled": False},
            "ui": {"timezone": "UTC", "time_format": "24hour"},
            "cameras": {
                name: {
                    "ffmpeg": {
                        "inputs": [
                            {"path": "rtsp://10.0.0.1:554/video", "roles": ["detect"]}
                        ]
                    },
                    "detect": {"enabled": True, "height": 1080, "width": 1920},
                }
                for name in ("front_door", "driveway")
            },
            "assistants": {
                "enabled": True,
                "auto_clips": {"enabled": True, "rules": rules, **auto_clips},
            },
        }
    )


class ClipTest(unittest.TestCase):
    def setUp(self):
        # only Frigate's own tables allow open events
        may_be_null = patch.object(Event.end_time, "null", True)
        may_be_null.start()
        self.addCleanup(may_be_null.stop)

        models = [Event, Export, ExportCase, Recordings]
        self.db = SqliteDatabase(":memory:")
        self.enterContext(self.db.bind_ctx(models))
        self.db.create_tables(models)
        self.addCleanup(self.db.close)

        for camera in ("front_door", "driveway"):
            self.record(camera, NOW - 2 * DAY, NOW)

        starting = patch("frigate.assistants.clip_saver.start_export_job")
        self.start_export = starting.start()
        self.addCleanup(starting.stop)

        self.notes: list[tuple[Any, ...]] = []
        self.use([{"name": "people", "labels": ["person"]}])

    def use(self, rules: list[dict[str, Any]], **auto_clips: Any) -> None:
        self.config = make_config(rules, **auto_clips)
        self.saver = ClipSaver(
            lambda: self.config, lambda *note: self.notes.append(note)
        )

    def record(self, camera: str, start: float, end: float) -> None:
        Recordings.create(
            id=f"{camera}{start}",
            camera=camera,
            path=f"/media/{camera}/{start}.mp4",
            start_time=start,
            end_time=end,
            duration=end - start,
        )

    def add(self, start: float, end: float | None, **values: Any) -> None:
        """Let somebody be there, from so many seconds before now."""
        Event.create(
            **{
                "id": f"{start}-{end}-{len(Event.select())}",
                "label": "person",
                "camera": "front_door",
                "start_time": NOW - start,
                "end_time": None if end is None else NOW - end,
                "false_positive": False,
                "zones": [],
                "thumbnail": "",
                "has_clip": True,
                "has_snapshot": False,
                "top_score": 0.9,
                "score": 0.9,
                "region": [],
                "box": [],
                "area": 1,
                "plus_id": "",
                "model_hash": "",
                "detector_type": "",
                "model_type": "",
                "data": {},
                **values,
            }
        )

    @property
    def jobs(self) -> list[ExportJob]:
        return [call.args[1] for call in self.start_export.call_args_list]

    @property
    def names(self) -> list[str]:
        return [str(job.name) for job in self.jobs]


class TestWhatIsSaved(ClipTest):
    def test_a_visit(self):
        self.add(120, 100.5)
        self.saver.look(NOW - 10 * MINUTE, NOW)

        [job] = self.jobs
        self.assertEqual(job.name, "Person at Front Door, Jan 15 07:58")
        self.assertEqual(job.camera, "front_door")
        self.assertEqual(job.export_case_id, CASE_ID)
        self.assertEqual(ExportCase.get().id, CASE_ID)
        # with five seconds more on both sides, and nothing is cut off
        self.assertEqual(job.request_start_time, NOW - 125)
        self.assertEqual(job.request_end_time, NOW - 95)

    def test_who_it_was(self):
        self.use([{"name": "all"}])
        self.add(120, 100, sub_label="anna")
        self.add(
            110, 90, label="car", data={"recognized_license_plate": "ABC 123"}, id="car"
        )
        self.saver.look(NOW - 10 * MINUTE, NOW)
        self.assertEqual(
            self.names,
            [
                "anna at Front Door, Jan 15 07:58",
                "Car (ABC 123) at Front Door, Jan 15 07:58",
            ],
        )

    def test_only_what_the_rules_ask_for(self):
        self.use(
            [
                {"name": "off", "enabled": False},
                {"name": "yard", "labels": ["person"], "zones": ["yard", "gate"]},
                {"name": "cars", "labels": ["car"], "cameras": ["driveway"]},
            ]
        )
        self.add(100, 90)
        self.add(200, 190, zones=["gate"])
        self.add(300, 290, zones=["porch"])
        self.add(400, 390, label="car")
        self.add(500, 490, label="car", camera="driveway")
        self.add(600, 590, label="car", camera="driveway", has_clip=False)
        self.saver.look(NOW - HOUR, NOW)
        self.assertEqual(
            [(job.camera, job.request_end_time) for job in self.jobs],
            [("driveway", NOW - 485), ("front_door", NOW - 185)],
        )

    def test_each_visit_once(self):
        self.use([{"name": "one", "labels": ["person"]}, {"name": "two", "labels": []}])
        self.add(120, 100)
        seen_until = self.saver.look(NOW - 10 * MINUTE, NOW)
        self.add(200, 20)

        for seconds in range(30, 300, 30):
            seen_until = self.saver.look(seen_until, NOW + seconds)

        self.assertEqual(
            [job.request_end_time for job in self.jobs], [NOW - 95, NOW - 15]
        )

    def test_waits_until_the_end_is_recorded(self):
        self.use([{"name": "people", "padding_seconds": 20}])
        self.add(60, 0)
        seen_until = self.saver.look(NOW - MINUTE, NOW + 20 + SETTLE - 1)
        self.assertEqual(self.jobs, [])
        self.saver.look(seen_until, NOW + 20 + SETTLE)
        self.assertEqual(len(self.jobs), 1)

    def test_no_old_visits_after_a_long_break(self):
        self.add(HOUR + 200, HOUR + 100)
        self.add(HOUR + 20, HOUR - 100)
        self.saver.look(NOW - DAY, NOW)
        self.assertEqual([job.request_end_time for job in self.jobs], [NOW - 3495])

    def test_not_too_many(self):
        for number in range(MOST_PER_HOUR + 5):
            self.add(400 + number, 390, id=str(number))

        self.saver.look(NOW - 10 * MINUTE, NOW)
        self.assertEqual(len(self.jobs), MOST_PER_HOUR)
        self.assertEqual(
            self.notes,
            [("clip", "skipped", "30 clips an hour is the limit", "people")] * 5,
        )

        # an hour later there's room again
        self.record("front_door", NOW, NOW + DAY)
        self.add(-HOUR, -HOUR - 10)
        self.saver.look(NOW + HOUR - 10, NOW + HOUR + 60)
        self.assertEqual(len(self.jobs), MOST_PER_HOUR + 1)

    def test_nothing_was_recorded(self):
        Recordings.delete().execute()
        self.record("driveway", NOW - DAY, NOW)
        self.add(120, 100)
        self.saver.look(NOW - 10 * MINUTE, NOW)
        self.assertEqual(self.jobs, [])
        self.assertEqual(
            self.notes,
            [
                (
                    "clip",
                    "skipped",
                    "Not recorded: Person at Front Door, Jan 15 07:58",
                    "people",
                    "front_door",
                )
            ],
        )

    def test_the_camera_is_gone(self):
        self.add(120, 100, camera="old_camera")
        self.saver.look(NOW - 10 * MINUTE, NOW)
        self.assertEqual(self.jobs, [])

    def test_exports_can_not_take_more(self):
        self.start_export.side_effect = ExportQueueFullError("full")
        self.add(120, 100)
        self.saver.look(NOW - 10 * MINUTE, NOW)
        self.assertEqual(self.notes[0][:2], ("clip", "error"))
        self.assertFalse(self.saver.is_busy)


class TestLongVisits(ClipTest):
    """A parked car can be the same object for days."""

    def setUp(self):
        super().setUp()
        self.use([{"name": "cars", "labels": ["car"], "padding_seconds": 0}])

    def look_all_day(self, start: float, hours: float) -> None:
        seen_until = start

        for number in range(int(hours * HOUR / 30)):
            seen_until = self.saver.look(seen_until, start + 30 * number)

    def test_arrives_and_leaves(self):
        start, end = NOW - DAY, NOW - HOUR
        self.add(DAY, HOUR, label="car", data={"path_data": [[[0.1, 0.2], end - 4]]})
        self.look_all_day(start - HOUR, 25)
        self.assertEqual(
            [
                (job.name, job.request_start_time, job.request_end_time)
                for job in self.jobs
            ],
            [
                ("Car arrives at Front Door, Jan 14 08:00", start, start + PART),
                ("Car leaves at Front Door, Jan 15 06:55", end - PART, end),
            ],
        )

    def test_saves_the_arrival_while_it_is_still_there(self):
        self.add(STAYS + SETTLE - 1, None, label="car")
        seen_until = self.saver.look(NOW - MINUTE, NOW)
        self.assertEqual(self.jobs, [])
        seen_until = self.saver.look(seen_until, NOW + 1)
        self.assertEqual(self.names, ["Car arrives at Front Door, Jan 15 07:49"])
        self.saver.look(seen_until, NOW + 60)
        self.assertEqual(len(self.jobs), 1)

    def test_did_not_leave_when_frigate_stopped(self):
        self.add(
            DAY, 100, label="car", data={"path_data": [[[0.1, 0.2], NOW - DAY + 9]]}
        )
        self.saver.look(NOW - 10 * MINUTE, NOW)
        self.assertEqual(self.jobs, [])

    def test_just_short_enough(self):
        self.add(STAYS + 100, 100, label="car")
        self.look_all_day(NOW - HOUR, 2)
        self.assertEqual(self.names, ["Car at Front Door, Jan 15 07:48"])
        self.assertEqual(self.jobs[0].request_end_time, NOW - 100)


class TestWhatBecomesOfThem(ClipTest):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def start(self, count: int = 1) -> None:
        for number in range(count):
            self.add(120 + number, 100)

        self.saver.look(NOW - 10 * MINUTE, NOW)

    def finish(self, job: ExportJob, megabytes: int = 1) -> None:
        path = os.path.join(self.folder, f"{job.id}.mp4")

        with open(path, "wb") as file:
            file.truncate(megabytes * 1024**2)

        Export.create(
            id=job.id,
            camera=job.camera,
            name=job.name,
            date=job.request_start_time,
            video_path=path,
            thumb_path=f"{path}.webp",
            in_progress=False,
            export_case=job.export_case_id,
        )
        job.status = JobStatusTypesEnum.success

    def test_tells_how_it_went(self):
        self.start(4)
        good, bad, given_up, slow = self.jobs
        self.saver.follow()
        self.assertEqual(self.notes, [])

        self.finish(good)
        bad.status = JobStatusTypesEnum.failed
        given_up.status = JobStatusTypesEnum.cancelled
        slow.status = JobStatusTypesEnum.running
        self.saver.follow()
        self.assertEqual(
            self.notes,
            [
                ("clip", "ok", f"Saved: {good.name}", "people", "front_door"),
                ("clip", "error", f"Couldn't save: {bad.name}", "people", "front_door"),
            ],
        )
        self.assertTrue(self.saver.is_busy)

        self.finish(slow)
        self.saver.follow()
        self.assertEqual(len(self.notes), 3)
        self.assertFalse(self.saver.is_busy)

    def test_makes_room(self):
        self.use([{"name": "people"}], max_gb=2.5 / 1024)
        self.start(4)
        self.saver.tidy(NOW)

        for left, job in zip((1, 2, 2, 2), reversed(self.jobs), strict=True):
            self.finish(job)
            self.saver.follow()
            self.saver.tidy(NOW)
            self.assertEqual(self.saver.get_use(), Clips(left, left * 1024**2))

    def test_new_limits_count_at_once(self):
        self.start(3)

        for job in self.jobs:
            self.finish(job)

        self.saver.follow()
        self.saver.tidy(NOW)
        self.assertEqual(self.saver.get_use().count, 3)

        self.config = make_config([], max_gb=2.5 / 1024)
        self.saver.tidy(NOW + 2)
        self.assertEqual(self.saver.get_use().count, 2)

        self.config = make_config([], keep_days=1)
        self.saver.tidy(NOW + DAY)
        self.assertEqual(self.saver.get_use().count, 0)

    def test_looks_after_old_ones_once_an_hour(self):
        self.use([], keep_days=1)

        with patch.object(clips, "tidy", return_value=Clips(0, 0)) as tidy:
            for seconds in range(0, 2 * HOUR, 2):
                self.saver.follow()
                self.saver.tidy(NOW + seconds)

        self.assertEqual(
            [call.args[2] - NOW for call in tidy.call_args_list], [0, HOUR]
        )

    def test_measures_only_now_and_then(self):
        with patch.object(clips, "measure", return_value=Clips(1, 2)) as measure:
            for _ in range(20):
                self.assertEqual(self.saver.get_use(), Clips(1, 2))

        self.assertEqual(measure.call_count, 1)


class TestSwitchingOff(ClipTest):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.service = AssistantsService(
            lambda: self.config,
            None,
            MagicMock(),
            MagicMock(),
            threading.Event(),
            state_file=os.path.join(folder.name, "state.json"),
        )
        self.service.clip_saver = self.saver
        self.service._save_state = MagicMock()

    def check_off(self) -> None:
        """Switch on again what is off now, and look at which clips come of it."""
        self.service.state["last_event_end"] = NOW - DAY
        self.record("front_door", NOW, NOW + DAY)
        self.add(120, 100)

        with patch.object(self.saver, "tidy") as tidy:
            self.service._save_clips(NOW)

        tidy.assert_not_called()
        self.config.assistants.enabled = True
        self.config.assistants.auto_clips.enabled = True
        self.add(-10, -20)

        for seconds in range(2, 180, 2):
            self.service._last_clip_poll = 0
            self.service._save_clips(NOW + seconds)

        self.assertEqual([job.request_end_time for job in self.jobs], [NOW + 25])

    def test_nothing_from_the_time_when_the_clips_were_off(self):
        self.config.assistants.auto_clips.enabled = False
        self.check_off()

    def test_nothing_from_the_time_when_all_assistants_were_off(self):
        self.config.assistants.enabled = False
        self.check_off()

    def test_a_crash_does_not_save_them_again(self):
        self.service.state["last_event_end"] = NOW - 10 * MINUTE
        self.add(120, 100)
        self.service._save_clips(NOW)
        self.assertEqual(self.service.state["last_event_end"], NOW - 5 - SETTLE)
        self.service._save_state.assert_called_once()
