"""Tests for the smooth copies of clips, from the program at Modal to the export."""

import os
import subprocess
import tempfile
import unittest
from datetime import datetime
from fractions import Fraction
from typing import Any
from unittest.mock import patch

import av
import numpy as np

from frigate.assistants import clips as automatic
from frigate.modal_gpu import clips, runner, smooth
from frigate.modal_gpu.budget import DAY, MAX_DAY, RESERVE, Meter
from frigate.modal_gpu.clips import ClipProblem, ClipStatus
from frigate.models import Export, ExportCase
from frigate.test.fake_modal import Blender
from frigate.test.http_api.base_http_test import AuthTestClient
from frigate.test.test_modal import ACCOUNT, OTHER, PRICE, ModalTest
from frigate.util.media import REMUX_FFMPEG_PATH

ADMIN = {"remote-user": "admin", "remote-role": "admin"}
VIEWER = {"remote-user": "viewer", "remote-role": "viewer"}


def make_video(path: str, times: list[float], size: tuple[int, int] = (96, 64)) -> None:
    """Make a video that gets brighter by one in each hundredth of a second."""
    with av.open(path, "w") as video:
        stream = video.add_stream("libx264", rate=25)
        stream.width, stream.height = size
        stream.pix_fmt = "yuv420p"
        stream.codec_context.options = {"crf": "1", "bf": "0"}
        stream.codec_context.time_base = Fraction(1, 1000)

        for time in times:
            shape = (size[1] * 3 // 2, size[0])
            picture = np.full(shape, 40 + round(time * 100) % 160, np.uint8)
            picture[size[1] :] = 128
            frame = av.VideoFrame.from_ndarray(picture, format="yuv420p")
            frame.pts = round(time * 1000)
            frame.time_base = Fraction(1, 1000)
            video.mux(stream.encode(frame))

        video.mux(stream.encode(None))


def read_video(path: str) -> list[tuple[float, float]]:
    """Tell when each picture is shown, and how bright it is."""
    with av.open(path) as video:
        return [
            (float(frame.time or 0), float(frame.to_ndarray()[:64].mean()))
            for frame in video.decode(video=0)
        ]


class TestMakeSmooth(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.source = os.path.join(directory.name, "source.mp4")
        self.target = os.path.join(directory.name, "target.mp4")
        self.blender = Blender()

    def make(self, times: list[float]) -> list[tuple[float, float]]:
        make_video(self.source, times)
        self.notes: list[float] = []
        self.result = smooth.make_smooth(
            self.blender, self.source, self.target, self.notes.append
        )
        return read_video(self.target)

    def check_pace(self, pictures: list[tuple[float, float]]) -> None:
        steps = np.diff([time for time, _ in pictures])
        np.testing.assert_allclose(steps, 1 / 60, atol=0.001)

    def test_puts_pictures_in_between(self) -> None:
        pictures = self.make([i / 10 for i in range(11)])
        self.check_pace(pictures)
        self.assertEqual(len(pictures), 61)
        self.assertEqual(self.result["pictures"], 61)

        for time, brightness in pictures:
            self.assertAlmostEqual(brightness, 40 + time * 100, delta=2.5)

        # one of the camera, and five that are new
        self.assertEqual(len(self.blender.shares), 50)
        self.assertTrue(all(0 < share < 1 for share in self.blender.shares))
        self.assertTrue(all(0 <= note <= 1 for note in self.notes))

    def test_uneven_times(self) -> None:
        pictures = self.make([0, 0.07, 0.21, 0.26, 0.4])
        self.check_pace(pictures)

        for time, brightness in pictures:
            self.assertAlmostEqual(brightness, 40 + time * 100, delta=3)

    def test_invents_nothing_in_a_gap(self) -> None:
        pictures = self.make([0, 0.1, 1.1, 1.2])
        self.check_pace(pictures)
        # nobody knows what has happened, so the last picture stays
        for time, brightness in pictures:
            if 0.11 < time < 1.08:
                self.assertAlmostEqual(brightness, 50, delta=1.5)

    def test_another_scene_begins_at_once(self) -> None:
        # it starts at the darkest again after 1.6 seconds
        pictures = self.make([1.2, 1.3, 1.4, 1.5, 1.6, 1.7])
        levels = [brightness for _, brightness in pictures]
        self.assertFalse([level for level in levels if 70 < level < 155])

    def test_smooth_already(self) -> None:
        with self.assertRaises(smooth.Unusable):
            self.make([i / 50 for i in range(20)])

    def test_no_video(self) -> None:
        with open(self.source, "wb") as file:
            file.write(b"nonsense")

        with self.assertRaises(av.FFmpegError):
            smooth.make_smooth(self.blender, self.source, self.target, print)

    def test_full_range_of_colors(self) -> None:
        make_video(self.source, [0, 0.1, 0.2])
        full = f"{self.source}.full.mp4"
        subprocess.run(
            [REMUX_FFMPEG_PATH, "-v", "error", "-i", self.source]
            + ["-vf", "scale=out_range=full", "-pix_fmt", "yuvj420p", full],
            check=True,
        )
        smooth.make_smooth(self.blender, full, self.target, lambda _: None)
        self.assertAlmostEqual(read_video(self.target)[0][1], 40, delta=2)

    def test_size_for_the_model(self) -> None:
        for width, height in ((1920, 1080), (3840, 2160), (640, 480), (480, 1920)):
            size = smooth.choose_size(width, height)
            self.assertFalse(size[0] % 32 or size[1] % 32)
            self.assertLess(size[0] * size[1], smooth.AREA * 1.1)
            self.assertAlmostEqual(size[0] / size[1], width / height, delta=0.2)


class TestSmoothClips(ModalTest):
    def setUp(self) -> None:
        super().setUp()
        self.enterContext(self.db.bind_ctx([Export, ExportCase]))
        self.exports = os.path.join(self.directory, "exports")
        os.makedirs(self.exports)

        for patcher in (
            patch.object(clips, "EXPORT_DIR", self.exports),
            patch.object(clips, "are_models_there", lambda: True),
            patch.object(runner, "_version", lambda _: "1"),
            patch.object(runner, "CLIP_PAUSE", 0.02),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

        self.set_up()

    def configure(self, *args: Any, **options: Any) -> Any:
        return super().configure(*args, **{"recordings": False, **options})

    def add_export(
        self, id: str, case: str | None = None, sound: bool = False, late: float = 0
    ) -> Export:
        path = os.path.join(self.exports, f"{id}.mp4")
        make_video(path, [late + i / 10 for i in range(21)])

        if sound:
            subprocess.run(
                [REMUX_FFMPEG_PATH, "-v", "error", "-y", "-copyts", "-i", path]
                + ["-f", "lavfi", "-t", str(2 + late), "-i", "sine"]
                + ["-c:v", "copy", "-c:a", "aac", f"{path}.mp4"],
                check=True,
            )
            os.replace(f"{path}.mp4", path)

        thumb = os.path.join(self.exports, f"{id}.webp")

        with open(thumb, "w") as file:
            file.write("picture")

        export: Export = Export.create(
            id=id,
            camera="front",
            name="At the door",
            date=self.tell_time(),
            video_path=path,
            thumb_path=thumb,
            in_progress=False,
            export_case=case,
        )
        return export

    def status(self, id: str = "a") -> dict[str, Any] | None:
        status: dict[str, Any] | None = self.runner.describe_clips()["clips"].get(id)
        return status

    def test_makes_a_copy(self) -> None:
        ExportCase.create(
            id="case", name="Case", created_at=datetime.now(), updated_at=datetime.now()
        )
        original = self.add_export("a", "case", sound=True)
        before = os.path.getsize(str(original.video_path))
        self.assertTrue(self.runner.describe_clips()["available"])
        self.assertTrue(self.runner.request_clip("a"))
        self.assertEqual((self.status() or {})["status"], ClipStatus.WAITING)
        self.tick()

        copy = Export.get_by_id("a_60fps")
        self.assertEqual(copy.name, "At the door (60 FPS)")
        self.assertEqual(
            (copy.camera, copy.date, copy.export_case_id, copy.in_progress),
            (original.camera, original.date, "case", False),
        )
        self.assertTrue(os.path.exists(copy.thumb_path))
        self.assertNotEqual(copy.thumb_path, original.thumb_path)
        self.assertEqual(os.path.getsize(str(original.video_path)), before)

        with av.open(copy.video_path) as video:
            self.assertEqual(float(video.streams.video[0].average_rate or 0), 60)
            self.assertEqual(len(video.streams.audio), 1)

        self.assertIsNone(self.status())
        (batch,) = self.runner.describe()["batches"]
        self.assertEqual((batch["clips"], batch["problem"]), (1, None))
        # nothing is left behind, and it's not made twice
        self.assertEqual(len(os.listdir(self.exports)), 4)
        self.assertFalse(self.runner.request_clip("a"))
        self.assertFalse(self.runner.request_clip("a_60fps"))
        self.assertFalse(self.runner.request_clip("unknown"))

    def test_sound_still_fits(self) -> None:
        self.add_export("a", sound=True, late=0.3)
        self.runner.request_clip("a")
        self.tick()

        def starts(id: str) -> list[float]:
            with av.open(os.path.join(self.exports, f"{id}.mp4")) as video:
                return [
                    float(next(video.decode(stream)).time or 0)
                    for stream in (video.streams.video[0], video.streams.audio[0])
                ]

        original, copy = starts("a"), starts("a_60fps")
        self.assertAlmostEqual(original[0] - original[1], copy[0] - copy[1], delta=0.03)

    def test_sends_nothing_but_pictures(self) -> None:
        export = self.add_export("a", sound=True)
        sent = []
        start = self.modal.workshop.start

        def take(video: bytes) -> str | None:
            sent.append(video)
            return start(video)

        with patch.object(self.modal.workshop, "start", take):
            self.runner.request_clip("a")
            self.tick()

        path = os.path.join(self.directory, "sent.mp4")

        with open(path, "wb") as file:
            file.write(sent[0])

        with av.open(path) as video:
            self.assertEqual([stream.type for stream in video.streams], ["video"])

        self.assertNotIn(str(export.camera).encode(), sent[0])

    def test_costs_what_it_takes(self) -> None:
        self.add_export("a")
        self.runner.request_clip("a")
        self.tick()
        (batch,) = self.runner.describe()["batches"]
        # some seconds, and until the GPU is asleep, but not as long as it could take
        self.assertLess(batch["dollars"], 0.025)
        self.assertGreater(batch["dollars"], 0)

    def test_automatic_clips(self) -> None:
        old = self.add_export("old", automatic.open_case())
        old.date = self.tell_time() - DAY  # type: ignore[assignment]
        old.save()
        self.config = self.configure(smooth_clips=True)
        self.tick()
        self.add_export("a", automatic.CASE_ID)
        self.add_export("other")
        self.tick()
        self.assertEqual((self.status() or {})["status"], ClipStatus.WAITING)
        self.assertIsNone(self.status("old"))
        self.assertIsNone(self.status("other"))
        self.assertFalse(Export.get_or_none(Export.id == "a_60fps"))

        self.runner.state.next_batch = 1
        self.tick()
        self.assertTrue(Export.get_or_none(Export.id == "a_60fps"))

        # somebody has deleted it, so it doesn't come back
        Export.delete().where(Export.id == "a_60fps").execute()
        self.runner.state.next_batch = 1
        self.tick()
        self.assertFalse(Export.get_or_none(Export.id == "a_60fps"))

    def test_has_a_share_of_its_own(self) -> None:
        self.config = self.configure(smooth_clips=True, smooth_share=5)
        self.tick()

        for i in range(12):
            self.add_export(f"a{i}", automatic.open_case())

        self.tick()
        self.runner.state.next_batch = 1
        start = self.modal.workshop.start

        def take(video: bytes) -> str | None:
            # as if it took a while
            self.spend(0.004)
            return start(video)

        with patch.object(self.modal.workshop, "start", take):
            self.tick()

        done = Export.select().where(Export.id.endswith("_60fps")).count()
        self.assertGreater(done, 0)
        self.assertLess(done, 12)
        spent = self.runner.state.clip_meters["somebody"].spent(self.tell_time())
        self.assertLess(spent, 30 / 31 * 0.05)

    def test_has_a_share_of_the_daily_limit(self) -> None:
        self.config = self.configure(
            [ACCOUNT, OTHER], smooth_clips=True, smooth_share=30, daily_limit=0.6
        )
        self.set_up("other")
        meters = self.runner.state.clip_meters
        accounts = self.config.modal.accounts

        def tell_time_left() -> list[float]:
            return [
                self.runner._time_for_clips(account, self.config)
                for account in accounts
            ]

        # half of the day is over
        share = 0.3 * 0.6 * (1 - RESERVE) / MAX_DAY / 2 / PRICE

        for seconds in tell_time_left():
            self.assertAlmostEqual(seconds, share, delta=1)

        # both have the same one
        meters["ak-other"] = Meter()
        meters["ak-other"].add(share * PRICE / 4, self.tell_time())

        for seconds in tell_time_left():
            self.assertAlmostEqual(seconds, 0.75 * share, delta=1)

    def test_no_money_left(self) -> None:
        self.add_export("a")
        self.spend(5)
        self.runner.request_clip("a")
        self.tick()
        self.assertEqual(self.modal.requests, [])
        self.assertEqual((self.status() or {})["status"], ClipStatus.WAITING)
        # not wanted any more
        self.assertTrue(self.runner.cancel_clip("a"))
        self.assertFalse(self.runner.cancel_clip("a"))
        self.assertIsNone(self.status())

    def test_what_cannot_be_done(self) -> None:
        export = self.add_export("a")
        self.runner.request_clip("a")

        with patch.object(clips, "MAX_DURATION", 1):
            self.tick()

        self.assertEqual((self.status() or {})["problem"], ClipProblem.TOO_LONG)
        self.assertEqual(self.modal.requests, [])

        make_video(str(export.video_path), [i / 50 for i in range(60)])
        self.runner.request_clip("a")
        self.tick()
        self.assertEqual((self.status() or {})["problem"], ClipProblem.UNUSABLE)

        with open(str(export.video_path), "w") as file:
            file.write("nonsense")

        self.runner.request_clip("a")
        self.tick()
        self.assertEqual((self.status() or {})["problem"], ClipProblem.UNUSABLE)
        self.assertFalse(
            [name for name in os.listdir(self.exports) if "smooth" in name]
        )

    def test_program_that_fails(self) -> None:
        self.add_export("a")

        with (
            patch.object(Blender, "draw", side_effect=RuntimeError),
            patch("builtins.print"),
        ):
            self.runner.request_clip("a")
            self.tick()

        self.assertEqual((self.status() or {})["problem"], ClipProblem.FAILED)
        # it can be tried again
        self.assertTrue(self.runner.request_clip("a"))
        self.tick()
        self.assertIsNone(self.status())

    def test_does_not_believe_another_video(self) -> None:
        self.add_export("a")
        path = os.path.join(self.directory, "other.mp4")
        make_video(path, [i / 10 for i in range(60)])

        with (
            open(path, "rb") as file,
            patch.object(self.modal.workshop, "fetch", return_value=file.read()),
        ):
            self.runner.request_clip("a")
            self.tick()

        self.assertEqual((self.status() or {})["problem"], ClipProblem.FAILED)
        self.assertFalse(Export.get_or_none(Export.id == "a_60fps"))

    def test_local_mode(self) -> None:
        self.add_export("a")
        self.runner.request_clip("a")
        self.config.local_mode = True
        self.tick()
        self.assertEqual(self.modal.requests, [])
        self.assertFalse(self.runner.describe_clips()["available"])
        self.assertFalse(self.runner.request_clip("a"))

    def test_survives_a_restart(self) -> None:
        self.add_export("a")
        self.runner.request_clip("a")
        os.makedirs(os.path.join(self.exports, ".smooth-left"))
        self.restart()
        clips.clean_up()
        self.assertEqual((self.status() or {})["status"], ClipStatus.WAITING)
        self.assertEqual(len(os.listdir(self.exports)), 2)
        self.tick()
        self.assertTrue(Export.get_or_none(Export.id == "a_60fps"))

    def test_api(self) -> None:
        self.add_export("a")
        self.app = super().create_app()
        self.app.modal = self.runner  # type: ignore[attr-defined]

        with (
            # the app would start it, and it might take the clip at any moment
            patch.object(self.runner, "start"),
            AuthTestClient(self.app) as client,
        ):
            self.assertEqual(
                client.post("/modal/clips/a", headers=VIEWER).status_code, 403
            )
            self.assertEqual(
                client.get("/modal/clips", headers=VIEWER).status_code, 403
            )
            answer = client.post("/modal/clips/a", headers=ADMIN)
            self.assertEqual(answer.status_code, 200)
            self.assertEqual(
                client.get("/modal/clips", headers=ADMIN).json(),
                {
                    "available": True,
                    "clips": {
                        "a": {"status": "waiting", "problem": None, "progress": None}
                    },
                },
            )
            self.assertEqual(
                client.delete("/modal/clips/a", headers=ADMIN).status_code, 200
            )
            self.assertEqual(
                client.delete("/modal/clips/a", headers=ADMIN).status_code, 409
            )
            self.assertEqual(
                client.post("/modal/clips/b", headers=ADMIN).status_code, 409
            )
