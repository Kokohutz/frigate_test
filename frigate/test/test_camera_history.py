"""Tests for moving the history of a camera to another one."""

import errno
import os
import time
from pathlib import Path
from unittest.mock import patch

from frigate.camera_history import current_job, make_plan, start_job
from frigate.camera_history import job as job_module
from frigate.camera_history.files import renaming
from frigate.camera_history.periods import Periods
from frigate.const import SUB_CACHE_TAG
from frigate.jobs.manager import clear_current_job
from frigate.models import (
    Event,
    Export,
    KnownName,
    Previews,
    Recordings,
    ReviewSegment,
    Timeline,
)
from frigate.test.two_disks import DAY, HOUR, TwoDisks

OLD, NEW = "back_door", "front_door"


class TestPeriods(TwoDisks):
    def test_overlaps(self) -> None:
        periods = Periods([(10, 20), (15, 30), (31, 40), (60, 70)], gap=5)
        self.assertEqual(list(periods), [(10, 40), (60, 70)])

        for start, end, expected in (
            (0, 10, False),
            (0, 11, True),
            (30, 31, True),
            (40, 60, False),
            (39, 60, True),
            (0, 100, True),
            (69, 80, True),
            (70, 80, False),
            # a moment
            (30, 30, True),
            (50, 50, False),
        ):
            self.assertEqual(periods.overlaps(start, end), expected, (start, end))

        self.assertFalse(Periods([]).overlaps(0, 100))


class CameraHistory(TwoDisks):
    """The back door has a history, and the front door takes its place."""

    def setUp(self) -> None:
        super().setUp()
        self.clips = f"{self.root}/clips"
        self.thumbs = f"{self.clips}/thumbs"

        for name, value in {
            "frigate.camera_history.job.CLIPS_DIR": self.clips,
            "frigate.camera_history.job.THUMB_DIR": self.thumbs,
        }.items():
            patcher = patch(name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.addCleanup(clear_current_job, job_module.JOB_TYPE)

    def file(self, path: str) -> str:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        Path(path).write_text(path)
        return path

    def event(self, id: str, age: float, camera: str = OLD, is_over: bool = True):
        start = time.time() - age
        Event.insert(
            id=id,
            label="person",
            camera=camera,
            start_time=start,
            end_time=start + 5 if is_over else None,
            top_score=1,
            score=1,
            false_positive=False,
            zones=[],
            thumbnail="",
            has_clip=True,
            has_snapshot=True,
            region=[],
            box=[],
            area=0,
            data={},
        ).execute()
        Timeline.insert(
            timestamp=start,
            camera=camera,
            source="tracked_object",
            source_id=id,
            class_type="visible",
            data={"camera": camera},
        ).execute()
        self.file(f"{self.thumbs}/{camera}/{id}.webp")
        self.file(f"{self.clips}/{camera}-{id}.jpg")
        self.file(f"{self.clips}/{camera}-{id}-clean.webp")

    def review(self, id: str, age: float, is_over: bool = True) -> None:
        start = time.time() - age
        ReviewSegment.insert(
            id=id,
            camera=OLD,
            start_time=start,
            end_time=start + 5 if is_over else None,
            severity="alert",
            thumb_path=self.file(f"{self.clips}/review/thumb-{OLD}-{id}.webp"),
            data={},
        ).execute()

    def run_job(self):
        job = start_job(OLD, NEW)
        self.assertIsNotNone(job)
        job_module._mover.join(20)
        self.assertFalse(job_module._mover.is_alive())
        return job

    def camera_of(self, table, id: str) -> str:
        return table.get(table.id == id).camera


class TestMoving(CameraHistory):
    def test_recordings(self) -> None:
        ids = [
            self.record(age, camera=OLD) for age in (10 * DAY, 9 * DAY, 9 * DAY - 10)
        ]
        self.move()
        self.later(700)
        ids += [self.record(age, camera=OLD) for age in (3 * DAY, 2 * DAY)]
        own = self.record(HOUR)
        before = [self.path_of(id) for id in ids]
        job = self.run_job()

        self.assertEqual(job.status, "success")
        self.assertEqual(job.moved["recordings"], 5)
        self.assertEqual(job.skipped, 0)
        self.assertEqual(self.places(ids), ["second"] * 3 + ["first"] * 2)

        for id, path in zip(ids, before):
            self.assertEqual(self.path_of(id), path.replace(OLD, NEW))
            self.assertEqual(self.camera_of(Recordings, id), NEW)
            self.assertEqual(Recordings.get(Recordings.id == id).moved_from, OLD)
            # nor is there an empty folder left
            self.assertFalse(os.path.exists(os.path.dirname(path)))

        self.assertIsNone(Recordings.get(Recordings.id == own).moved_from)
        self.assertEqual(job.progress, 1)

    def test_sub_stream(self) -> None:
        id = self.record(DAY, camera=f"{OLD}{SUB_CACHE_TAG}", stream_type="sub")
        Recordings.update(camera=OLD).execute()
        path = self.path_of(id)
        self.run_job()
        self.assertEqual(
            self.path_of(id),
            path.replace(f"{OLD}{SUB_CACHE_TAG}", f"{NEW}{SUB_CACHE_TAG}"),
        )
        self.place_of(id)

    def test_people_that_have_a_name(self) -> None:
        for name, camera in (("Sam", OLD), ("Ann", "garage")):
            KnownName.insert(
                kind="people", name=name, created_at=0, camera=camera
            ).execute()

        self.run_job()
        self.assertEqual(
            {row.name: row.camera for row in KnownName.select()},
            {"Sam": NEW, "Ann": "garage"},
        )

    def test_the_new_camera_has_recorded_as_well(self) -> None:
        both = self.record(DAY, camera=OLD), self.record(DAY + 1800, camera=OLD)
        before = self.record(DAY + 5 * HOUR, camera=OLD)
        own = self.record(DAY), self.record(DAY + 3000)
        self.event("both", DAY + 900)
        self.event("before", DAY + 5 * HOUR)
        self.review("both", DAY + 900)
        self.review("before", DAY + 5 * HOUR)
        job = self.run_job()

        self.assertEqual(job.moved["recordings"], 1)
        self.assertEqual([self.camera_of(Recordings, id) for id in both], [OLD] * 2)
        self.assertEqual([self.camera_of(Recordings, id) for id in own], [NEW] * 2)
        self.assertEqual(self.camera_of(Recordings, before), NEW)

        for table in (Event, ReviewSegment):
            self.assertEqual(self.camera_of(table, "both"), OLD)
            self.assertEqual(self.camera_of(table, "before"), NEW)

        self.places([*both, *own, before])

        # once more doesn't change anything, as the ones that moved don't count
        near = self.record(DAY + 5 * HOUR + 60, camera=OLD)
        self.assertEqual(self.run_job().moved["recordings"], 1)
        self.assertEqual(self.camera_of(Recordings, near), NEW)

    def test_everything_else(self) -> None:
        self.event("a", DAY)
        self.event("now", 5, is_over=False)
        self.event("other", DAY, camera="garage")
        self.review("a", DAY)
        self.review("now", 5, is_over=False)
        start = time.time() - DAY
        Previews.insert(
            id="a",
            camera=OLD,
            path=self.file(f"{self.clips}/previews/{OLD}/1-2.mp4"),
            start_time=start,
            end_time=start + HOUR,
            duration=HOUR,
        ).execute()
        Export.insert(
            id=f"{OLD}_a",
            camera=OLD,
            name="Fox",
            date=start,
            video_path=f"/exports/{OLD}_a.mp4",
            thumb_path="",
            in_progress=False,
        ).execute()
        self.file(f"{self.clips}/lpr/{OLD}/a/1.jpg")
        job = self.run_job()

        self.assertEqual(
            job.moved,
            {"recordings": 0, "previews": 1, "reviews": 1, "objects": 1, "exports": 1},
        )

        for table in (Event, ReviewSegment, Previews):
            self.assertEqual(self.camera_of(table, "a"), NEW)

        self.assertEqual(self.camera_of(Export, f"{OLD}_a"), NEW)
        self.assertEqual(self.camera_of(Event, "now"), OLD)
        self.assertEqual(self.camera_of(ReviewSegment, "now"), OLD)
        self.assertEqual(self.camera_of(Event, "other"), "garage")
        self.assertEqual(
            dict(Timeline.select(Timeline.source_id, Timeline.camera).tuples()),
            {"a": NEW, "now": OLD, "other": "garage"},
        )
        self.assertEqual(
            self.files(self.clips),
            sorted(
                [
                    f"lpr/{NEW}/a/1.jpg",
                    f"previews/{NEW}/1-2.mp4",
                    f"review/thumb-{NEW}-a.webp",
                    f"review/thumb-{OLD}-now.webp",
                ]
                + [
                    file
                    for camera, id in ((NEW, "a"), (OLD, "now"), ("garage", "other"))
                    for file in (
                        f"{camera}-{id}.jpg",
                        f"{camera}-{id}-clean.webp",
                        f"thumbs/{camera}/{id}.webp",
                    )
                ]
            ),
        )

        for table, field in ((ReviewSegment, "thumb_path"), (Previews, "path")):
            path = getattr(table.get(table.id == "a"), field)
            self.assertTrue(os.path.exists(path), path)

    def test_a_disk_that_isnt_connected(self) -> None:
        there = self.record(10 * DAY, camera=OLD)
        self.move()
        self.later(700)
        here = self.record(DAY, camera=OLD)
        self.unplug()
        self.disk.check()
        self.assertEqual(make_plan(self.config, OLD, NEW).unreachable, 1)
        self.run_job()
        self.assertEqual(self.camera_of(Recordings, there), OLD)
        self.assertEqual(self.camera_of(Recordings, here), NEW)

        self.plug_in()
        self.disk.check()
        self.run_job()
        self.assertEqual(self.camera_of(Recordings, there), NEW)
        self.assertEqual(self.place_of(there), "second")

    def test_a_file_that_is_missing_or_in_the_way(self) -> None:
        ids = [self.record(days * DAY, camera=OLD) for days in (5, 4, 3)]
        os.unlink(self.path_of(ids[0]))
        in_the_way = self.file(self.path_of(ids[1]).replace(OLD, NEW))

        with self.assertLogs("frigate.camera_history.files", "WARNING"):
            job = self.run_job()

        self.assertEqual(job.skipped, 2)
        self.assertEqual(
            [self.camera_of(Recordings, id) for id in ids], [OLD, OLD, NEW]
        )
        self.assertEqual(Path(in_the_way).read_text(), in_the_way)
        self.places(ids[1:])
        # there's nothing to keep in it
        folder = os.path.dirname(self.path_of(ids[0])).replace(OLD, NEW)
        self.assertFalse(os.path.exists(folder))


class TestTrouble(CameraHistory):
    def test_interrupted(self) -> None:
        """Frigate was stopped before the database knew about the new names."""
        ids = [self.record(days * DAY, camera=OLD) for days in (5, 4)]
        old = [self.path_of(id) for id in ids]
        new = [path.replace(OLD, NEW) for path in old]

        for path in new:
            os.makedirs(os.path.dirname(path))

        os.link(old[0], new[0])
        os.rename(old[1], new[1])
        job = self.run_job()
        self.assertEqual(job.moved["recordings"], 2)
        self.assertEqual([self.path_of(id) for id in ids], new)
        self.places(ids)
        self.assertFalse(any(map(os.path.exists, old)))

    def test_the_database_fails(self) -> None:
        ids = [self.record(days * DAY, camera=OLD) for days in (5, 4)]
        before = self.files(self.first)

        with (
            patch.object(Recordings, "update", side_effect=OSError("disk I/O error")),
            self.assertLogs("frigate.camera_history.job", "ERROR"),
        ):
            job = self.run_job()

        self.assertEqual(job.status, "failed")
        self.assertIn("disk I/O error", job.error_message)
        self.assertEqual(self.files(self.first), before)
        self.places(ids)
        self.assertEqual(self.run_job().moved["recordings"], 2)

    def test_a_disk_without_second_names(self) -> None:
        ids = [self.record(days * DAY, camera=OLD) for days in (5, 4)]

        with patch("os.link", side_effect=OSError(errno.EPERM, "not permitted")):
            self.assertEqual(self.run_job().moved["recordings"], 2)

        self.places(ids)
        self.assertEqual(len(self.files(self.first)), 2)

    def test_taking_back(self) -> None:
        paths = [self.file(f"{self.root}/old/{name}") for name in "abc"]

        with patch("os.link", side_effect=OSError(errno.EPERM, "not permitted")):
            with renaming() as files:
                files.add(paths[0], f"{self.root}/new/a")
                files.add(paths[1], f"{self.root}/new/b")
                files.done([paths[1]])

        with renaming() as files:
            files.add(paths[2], f"{self.root}/new/c")

        self.assertEqual(sorted(os.listdir(f"{self.root}/old")), ["a", "c"])
        self.assertEqual(os.listdir(f"{self.root}/new"), ["b"])

    def test_cancel(self) -> None:
        ids = [self.record(days * DAY, camera=OLD) for days in range(9, 1, -1)]
        go_on = job_module.HistoryMover._go_on

        def cancel_soon(mover) -> None:
            if mover.job.moved["recordings"] >= 3:
                self.assertTrue(job_module.is_moving_history_of(OLD))
                self.assertIsNone(start_job(OLD, NEW))
                job_module.cancel_job()

            go_on(mover)

        with patch.object(job_module.HistoryMover, "_go_on", cancel_soon):
            self.assertEqual(self.run_job().status, "cancelled")

        self.assertEqual(
            [self.camera_of(Recordings, id) for id in ids], [NEW] * 3 + [OLD] * 5
        )
        self.places(ids)
        self.assertFalse(job_module.cancel_job())
        self.assertFalse(job_module.is_moving_history_of(OLD))
        self.assertEqual(current_job().status, "cancelled")
        self.assertEqual(self.run_job().moved["recordings"], 5)

    def test_waits_for_those_who_delete(self) -> None:
        id = self.record(DAY, camera=OLD)

        with self.disk.deleting():
            start_job(OLD, NEW)
            time.sleep(0.3)
            self.assertEqual(self.camera_of(Recordings, id), OLD)

        job_module._mover.join(20)
        self.assertEqual(self.camera_of(Recordings, id), NEW)


class TestPlan(CameraHistory):
    def test_plan(self) -> None:
        self.record(5 * DAY, camera=OLD, size=0.5)
        last = self.record(3 * DAY, camera=OLD, size=0.25)
        self.record(DAY, camera=OLD)
        self.record(DAY)
        self.event("a", 3 * DAY)
        self.event("b", DAY)
        self.review("a", 3 * DAY)
        self.review("now", 5, is_over=False)
        plan = make_plan(self.config, OLD, NEW)
        self.assertEqual((plan.recordings, plan.size), (2, 0.75))
        self.assertEqual(plan.end, Recordings.get(Recordings.id == last).end_time)
        self.assertEqual(plan.staying, 10)
        self.assertEqual((plan.objects, plan.reviews, plan.exports), (1, 1, 0))
        self.assertEqual(plan.unreachable, 0)
        self.assertEqual(plan.shorter, {})

        job = self.run_job()
        self.assertEqual(job.moved["recordings"], plan.recordings)
        self.assertEqual(job.moved["objects"], plan.objects)

    def test_kept_for_fewer_days(self) -> None:
        self.record(DAY, camera=OLD)
        self.record(DAY, camera="gone")
        self.config.cameras[NEW].record.continuous.days = 3
        self.config.cameras[OLD].record.continuous.days = 30
        self.config.record.continuous.days = 7
        self.assertEqual(
            make_plan(self.config, OLD, NEW).shorter, {"continuous": (3, 30)}
        )
        # what counts for a camera that isn't in the config any more
        self.assertEqual(
            make_plan(self.config, "gone", NEW).shorter, {"continuous": (3, 7)}
        )


del TwoDisks, CameraHistory
