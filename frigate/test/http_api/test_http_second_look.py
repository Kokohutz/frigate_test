"""Tests for handing out recordings and saving what was found in them."""

import json
import os
import struct
import tempfile
import time
from unittest.mock import Mock, patch

import cv2
import numpy as np

from frigate.config import FrigateConfig
from frigate.models import Event, Recordings, ReviewSegment, Timeline
from frigate.review.types import SeverityEnum
from frigate.second_look import jobs, save, worklist
from frigate.second_look.jobs import Reason, SecondLook
from frigate.second_look.looks import GRID
from frigate.test.http_api.base_http_test import AuthTestClient, BaseTestHttp
from frigate.test.recordings import make_recording

LABELS = {0: "person", 1: "car"}
MODELS = {"gpu": {"labels": LABELS}, "cpu": {"labels": LABELS}}

# one each second, like the pictures in each recording
STEP = 1.0
PICTURES = [bytes([i]) * 40 for i in range(10)]
EVERYWHERE = {str(cell): 100 for cell in range(GRID * GRID)}


class SecondLookTest(BaseTestHttp):
    def setUp(self) -> None:
        super().setUp([Event, Recordings, ReviewSegment, Timeline])
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.pictures = Mock(return_value=self.draw_picture())

        for module, name, value in (
            (jobs, "get_browser_models", lambda: MODELS),
            (jobs, "EventEndPublisher", Mock()),
            (save, "CLIPS_DIR", os.path.join(self.directory, "clips")),
            (save, "THUMB_DIR", os.path.join(self.directory, "thumbs")),
            (save, "get_image_from_recording", self.pictures),
        ):
            patcher = patch.object(module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

        os.makedirs(os.path.join(self.directory, "clips"))
        # exact times, that the database can hold as they are
        self.now = float(int(time.time()))
        self.second_look = SecondLook()
        self.config = self.make_config()

    @staticmethod
    def draw_picture() -> bytes:
        return cv2.imencode(".bmp", np.full((360, 640, 3), 90, np.uint8))[1].tobytes()

    def make_config(self, **options: dict) -> FrigateConfig:
        camera = {
            "ffmpeg": {
                "inputs": [{"path": "rtsp://10.0.0.1/video", "roles": ["detect"]}]
            },
            "detect": {"width": 640, "height": 360, "fps": 5},
            "objects": {"track": ["person", "car"]},
            "record": {"enabled": True},
            "snapshots": {"enabled": True},
        }
        return FrigateConfig(
            **{
                "mqtt": {"enabled": False},
                "cameras": {"front": camera, "back": camera},
                **options,
            }
        )

    def record(self, id: str, age: float, camera: str = "front", **fields) -> float:
        """Add a recording of ten seconds that started some time ago."""
        path = os.path.join(self.directory, f"{id}.mp4")
        make_recording(path, PICTURES, range(10), duration=STEP, size=(640, 360))
        start = self.now - age
        Recordings.insert(
            {
                "id": id,
                "camera": camera,
                "path": path,
                "start_time": start,
                "end_time": start + 10,
                "duration": 10,
                "motion": 1000,
                "objects": 0,
                "motion_heatmap": EVERYWHERE,
                "video_codec": "h264",
                "stream_type": "main",
                **fields,
            }
        ).execute()
        return start

    def know(self, id: str, start: float, camera: str = "front", **fields) -> None:
        """Add somebody whom the live detection saw walking for ten seconds."""
        Event.insert(
            {
                "id": id,
                "camera": camera,
                "label": "person",
                "start_time": start,
                "end_time": start + 9,
                "zones": [],
                "has_clip": True,
                "has_snapshot": True,
                "data": {
                    "type": "object",
                    "path_data": [
                        [[0.1 + 0.08 * i, 0.5], start + i] for i in range(10)
                    ],
                },
                **fields,
            }
        ).execute()

    def hand_out(self, worker: str = "page", kind: str = "gpu", codecs=("avc1",)):
        """Get the header of a package, or note why there's none."""
        package = self.second_look.hand_out(self.config, worker, kind, codecs)

        if isinstance(package, Reason):
            self.reason = package
            return None

        length = struct.unpack("<I", package[:4])[0]
        return json.loads(package[4 : 4 + length])

    def take_in(self, header: dict, find=None, worker: str = "page"):
        """Report somebody who walks along, or something else."""
        return self.second_look.take_in(
            self.config,
            worker,
            header["id"],
            [
                [find(i, picture["time"])] if find else [[]]
                for i, picture in enumerate(header["pictures"])
            ],
        )

    def look_at_everything(self, find=None, worker: str = "page") -> list[str]:
        """Look at one package after the other, and tell which cameras they were from."""
        cameras = []

        while header := self.hand_out(worker):
            cameras.append(header["camera"])
            self.assertIsNotNone(self.take_in(header, find, worker))
            self.assertLess(len(cameras), 50)

        return cameras

    def trust(self, worker: str = "page") -> None:
        """Skip the comparison with what's known."""
        self.second_look.workers[worker] = jobs._Worker(
            time.time(), compared=1, recognized=1
        )


def walk(i: int, _time: float, y: float = 0.5, score: float = 0.8):
    """Somebody who walks through the picture."""
    x = 0.1 + 0.08 * (i % 10)
    return [jobs.Detection("person", score, (x - 0.03, y - 0.3, x + 0.03, y))]


class TestWorklist(SecondLookTest):
    def choose(self, model: int = 1, **options) -> list[str] | None:
        stretch = worklist.choose_stretch(
            worklist.Wanted(
                **{"cameras": ["front"], "days": 7, "codecs": ["avc1"], **options}
            ),
            model,
        )
        return stretch and [recording.id for recording in stretch.recordings]

    def test_unexplained_motion_comes_first(self) -> None:
        self.record("known", 1000, objects=5)
        self.record("older", 3000)
        self.record("newer", 2000)

        done = []

        while chosen := self.choose():
            done += chosen
            worklist.mark_done(chosen, 1)

        self.assertEqual(done, ["newer", "older", "known"])
        # another model starts over
        self.assertEqual(self.choose(2), ["known"])

    def test_takes_what_belongs_together(self) -> None:
        for i in range(20):
            self.record(f"r{i}", 1000 - i * 10, objects=i % 2)

        self.assertEqual(self.choose(), [f"r{i}" for i in range(7, 19)])

        worklist.mark_done(["r12"], 1)
        self.assertEqual(self.choose(), [f"r{i}" for i in range(13, 19)])

    def test_leaves_out_what_does_not_count(self) -> None:
        self.record("no motion", 1000, motion=0)
        self.record("sub", 1000, stream_type="sub")
        self.record("too new", 60)
        self.record("too old", 8 * 86400)
        self.record("other codec", 1000, video_codec="hevc")
        self.record("other camera", 1000, camera="back")
        self.record("busy", 1000)

        self.assertIsNone(self.choose(busy=["busy"]))
        self.assertEqual(self.choose(busy=["busy"], codecs=["hvc1"]), ["other codec"])

        self.record("old", 2000, video_codec=None)
        self.assertEqual(self.choose(busy=["busy"]), ["old"])

    def test_waits_for_complete_stretches(self) -> None:
        self.record("latest", 150)
        self.assertIsNone(self.choose())

        for i in range(11):
            self.record(f"r{i}", 160 + i * 10)

        self.assertEqual(len(self.choose()), 12)

        worklist.mark_done([f"r{i}" for i in range(11)], 1)
        self.record("settled", 500)
        self.assertEqual(self.choose(), ["settled"])

    def test_progress(self) -> None:
        self.record("a", 1000)
        self.record("b", 2000, second_look=1)
        self.record("c", 1000, camera="back", second_look=2)
        self.record("no motion", 3000, motion=0)
        self.record("old", 8 * 86400)

        self.assertEqual(worklist.get_progress(7), {"front": (1, 2), "back": (1, 1)})

    def test_better_results_stay(self) -> None:
        self.record("a", 1000, second_look=2)

        worklist.mark_done(["a"], 1)
        self.assertEqual(Recordings.get_by_id("a").second_look, 2)

        worklist.mark_done(["a"], 3)
        self.assertEqual(Recordings.get_by_id("a").second_look, 3)


class TestHandingOut(SecondLookTest):
    def test_each_camera_gets_its_turn(self) -> None:
        for i in range(3):
            self.record(f"front{i}", 1000 + 100 * i)
            self.record(f"back{i}", 5000 + 100 * i, camera="back")

        self.trust()

        self.assertEqual(self.look_at_everything(), ["front", "back"] * 3)

    def test_nobody_looks_at_the_same_recordings(self) -> None:
        self.record("a", 1000)
        self.record("b", 2000)
        self.trust("first")
        self.trust("second")

        first, second = self.hand_out("first"), self.hand_out("second")

        self.assertNotEqual(first["pictures"], second["pictures"])
        # asking again means that it has given up on the other ones
        self.assertEqual(self.hand_out("first")["pictures"], first["pictures"])
        # these can't be taken in anymore, and neither can those of somebody else
        self.assertIsNone(self.take_in(first, worker="first"))
        self.assertIsNone(self.take_in(second, worker="first"))
        self.assertEqual(self.take_in(second, worker="second"), 0)

    def test_others_take_over_from_those_who_left(self) -> None:
        self.record("a", 1000)
        self.trust("first")
        self.trust("second")
        self.assertIsNotNone(self.hand_out("first"))
        self.assertIsNone(self.hand_out("second"))

        with patch.object(
            jobs.time, "time", return_value=time.time() + jobs.MAX_LOOK_TIME + 1
        ):
            self.assertIsNotNone(self.hand_out("second"))

    def test_tells_why_there_is_nothing_to_do(self) -> None:
        def refuse(reason: Reason, **options) -> None:
            self.assertIsNone(self.hand_out(**options))
            self.assertEqual(self.reason, reason)

        refuse(Reason.DONE)
        self.record("a", 1000)

        self.config.second_look.enabled = False
        refuse(Reason.OFF)
        self.config.second_look.enabled = True
        refuse(Reason.CODEC, codecs=())
        refuse(Reason.CODEC, codecs=("hvc1",))
        self.assertIsNotNone(self.hand_out())
        # somebody else is at it
        refuse(Reason.DONE, worker="other")

    def test_light_models_only_help_where_the_server_has_none_better(self) -> None:
        self.record("a", 1000)

        with patch.object(FrigateConfig, "model_for_camera") as model:
            model.return_value.elastic = False
            self.assertIsNone(self.hand_out(kind="cpu"))
            self.assertEqual(self.reason, Reason.GPU)
            self.assertIsNotNone(self.hand_out(kind="gpu"))
            model.return_value.elastic = True
            self.assertIsNotNone(self.hand_out(kind="cpu"))

            # a better model could do it again, but it isn't needed for that
            worklist.mark_done(["a"], worklist.LIGHT_MODEL)
            self.assertIsNone(self.hand_out(kind="cpu"))
            self.assertEqual(self.reason, Reason.DONE)
            self.assertIsNotNone(self.hand_out(kind="gpu"))

    def test_damaged_recordings(self) -> None:
        self.record("fine", 2000)
        self.record("damaged", 1000)

        with open(os.path.join(self.directory, "damaged.mp4"), "wb") as file:
            file.write(b"nothing")

        self.trust()

        self.assertEqual(self.look_at_everything(), ["front"])
        self.assertEqual(Recordings.get_by_id("damaged").second_look, worklist.GIVEN_UP)

    def test_missing_recordings(self) -> None:
        self.record("fine", 2000)
        self.record("missing", 1000)
        os.remove(os.path.join(self.directory, "missing.mp4"))
        self.trust()

        self.assertEqual(self.look_at_everything(), ["front"])
        # it may only be the storage that's gone for a while
        self.assertIsNone(Recordings.get_by_id("missing").second_look)

    def test_waits_if_the_storage_is_missing(self) -> None:
        for i in range(3):
            self.record(f"r{i}", 1000 + 100 * i)
            os.rename(
                os.path.join(self.directory, f"r{i}.mp4"),
                os.path.join(self.directory, f"r{i}.away"),
            )

        self.trust()

        with patch.object(jobs, "MAX_MISSING", 1):
            self.assertIsNone(self.hand_out())

        self.assertEqual(self.reason, Reason.MISSING)

        for i in range(3):
            os.rename(
                os.path.join(self.directory, f"r{i}.away"),
                os.path.join(self.directory, f"r{i}.mp4"),
            )

        self.assertIsNone(self.hand_out())

        with patch.object(
            jobs.time, "time", return_value=time.time() + jobs.MISSING_PAUSE + 1
        ):
            self.assertIsNotNone(self.hand_out())

    def test_notes_the_kind_of_old_recordings(self) -> None:
        self.record("old", 1000, video_codec=None)

        self.assertIsNone(self.hand_out(codecs=("hvc1",)))
        self.assertEqual(Recordings.get_by_id("old").video_codec, "h264")

    def test_devices_that_cannot_decode(self) -> None:
        for i in range(6):
            self.record(f"r{i}", 1000 + 100 * i)

        self.trust()

        for _ in range(jobs.MAX_FAILURES):
            header = self.hand_out()
            self.second_look.take_in(
                self.config, "page", header["id"], [None] * len(header["pictures"])
            )

        self.assertIsNone(self.hand_out())
        self.assertEqual(self.reason, Reason.CODEC)
        self.assertEqual(worklist.get_progress(7)["front"].done, 0)

    def test_devices_that_cannot_decode_everything(self) -> None:
        self.record("a", 1000)
        self.record("b", 2000)
        self.trust()
        header = self.hand_out()
        self.second_look.take_in(
            self.config, "page", header["id"], [None] * len(header["pictures"])
        )

        self.assertEqual(self.take_in(self.hand_out()), 0)

        self.assertIsNone(self.hand_out())
        self.assertEqual(self.reason, Reason.CODEC)
        self.assertEqual(worklist.get_progress(7)["front"].done, 1)


class TestTrust(SecondLookTest):
    def setUp(self) -> None:
        super().setUp()

        for i in range(8):
            start = self.record(f"known{i}", 5000 + 100 * i, objects=10)
            self.know(f"event{i}", start)

        self.start = self.record("unknown", 1000)

    def test_starts_with_what_is_known(self) -> None:
        header = self.hand_out()

        self.assertEqual(header["pictures"][0]["time"], self.now - 5000)
        self.assertEqual(self.take_in(header, walk), 0)
        # that was fine, so it gets what matters
        header = self.hand_out()
        self.assertEqual(header["pictures"][0]["time"], self.start)
        self.assertEqual(self.take_in(header, walk), 1)

    def test_does_not_rely_on_those_who_find_nothing(self) -> None:
        with self.assertLogs(jobs.logger, "INFO"):
            tried = self.look_at_everything()

        self.assertEqual(len(tried), jobs.MIN_COMPARED + 1)
        self.assertEqual(self.reason, Reason.UNFIT)
        self.assertEqual(worklist.get_progress(7)["front"].done, 0)

    def test_gives_up_on_those_who_do_not_get_better(self) -> None:
        Event.delete().where(Event.id != "event0").execute()

        with self.assertLogs(jobs.logger, "INFO"):
            tried = self.look_at_everything()

        # there's always something else to look at
        self.assertEqual(len(tried), 9)
        self.assertEqual(worklist.get_progress(7)["front"].done, 0)

    def test_does_not_rely_on_those_who_make_things_up(self) -> None:
        with self.assertLogs(jobs.logger, "INFO"):
            self.look_at_everything(lambda i, time: walk(i, time, 0.99))

        self.assertEqual(Event.select().count(), 8)

    def test_finds_of_others_prove_nothing(self) -> None:
        Event.update(data={"type": "object", "found_by": "second_look"}).execute()

        self.assertEqual(self.take_in(self.hand_out(), walk), 0)
        self.assertEqual(self.second_look.workers["page"].compared, 0)

    def test_starts_anyway_if_nothing_is_known(self) -> None:
        Event.delete().execute()
        Recordings.update(objects=0).execute()

        self.assertGreater(len(self.look_at_everything(walk)), 9)
        self.assertEqual(Event.select().count(), 9)


class TestSaving(SecondLookTest):
    def setUp(self) -> None:
        super().setUp()
        self.trust()
        self.start = self.record("a", 1000)

    def find(self, find=walk) -> int | None:
        return self.take_in(self.hand_out(), find)

    def test_saves_like_live_detection(self) -> None:
        self.assertEqual(self.find(), 1)

        event = Event.get()
        self.assertTrue(event.id.startswith(f"{self.start}-"))
        self.assertEqual((event.camera, event.label), ("front", "person"))
        self.assertEqual(event.start_time, self.start)
        self.assertEqual(event.end_time, self.start + 9)
        self.assertTrue(event.has_clip and event.has_snapshot)
        self.assertEqual(event.data["type"], "object")
        self.assertEqual(event.data["found_by"], "second_look")
        self.assertEqual(event.data["max_severity"], "alert")
        self.assertEqual(len(event.data["path_data"]), 10)
        self.assertEqual(event.data["path_data"][0], [[0.1, 0.5], self.start])
        self.assertEqual(event.data["box"][2:], [0.06, 0.3])
        self.assertEqual(event.data["top_score"], 0.8)

        picture = cv2.imread(
            os.path.join(self.directory, "clips", f"front-{event.id}-clean.webp")
        )
        self.assertEqual(picture.shape, (360, 640, 3))
        thumbnail = cv2.imread(
            os.path.join(self.directory, "thumbs", "front", f"{event.id}.webp")
        )
        self.assertEqual(thumbnail.shape[0], save.THUMB_HEIGHT)

        self.assertEqual(
            [
                (row.timestamp, row.class_type, row.source_id)
                for row in Timeline.select(
                    Timeline.timestamp, Timeline.class_type, Timeline.source_id
                ).order_by(Timeline.timestamp)
            ],
            [
                (self.start, "visible", event.id),
                (self.start + 9, "gone", event.id),
            ],
        )

        review = ReviewSegment.get()
        self.assertEqual(
            (review.start_time, review.end_time), (self.start, self.start + 9)
        )
        self.assertEqual(review.severity, "alert")
        self.assertEqual(review.data["detections"], [event.id])
        self.assertEqual(review.data["objects"], ["person"])
        self.assertEqual(
            cv2.imread(review.thumb_path).shape[0], save.REVIEW_THUMB_HEIGHT
        )

        # keeps the recording, and doesn't look at it again
        recording = Recordings.get()
        self.assertEqual((recording.objects, recording.second_look), (1, 2))
        self.assertIsNone(self.hand_out())
        # the search and the descriptions get to know about it
        self.second_look.publisher.publish.assert_called_once_with(
            (event.id, "front", True)
        )

    def test_joins_a_review_item(self) -> None:
        self.insert_mock_review_segment(
            "other",
            self.start - 30,
            self.start - 5,
            SeverityEnum.detection,
            {"detections": ["x"], "objects": ["car"], "zones": []},
            "front",
        )

        self.find()

        review = ReviewSegment.get()
        self.assertEqual(review.id, "other")
        self.assertEqual(
            (review.start_time, review.end_time), (self.start - 30, self.start + 9)
        )
        self.assertEqual(review.severity, "alert")
        self.assertEqual(review.data["detections"], ["x", Event.get().id])
        self.assertEqual(review.data["objects"], ["car", "person"])

    def test_known_objects_were_there_for_longer(self) -> None:
        # noticed only when it was in the middle of the picture
        self.record("b", 990, objects=9)
        path = [[[0.9 + 0.01 * i, 0.5], self.start + 11 + i] for i in range(9)]
        self.know(
            "late",
            self.start + 11,
            data={"type": "object", "path_data": path, "top_score": 0.9},
        )
        Timeline.insert(
            {
                "timestamp": self.start + 11,
                "camera": "front",
                "source": "tracked_object",
                "source_id": "late",
                "class_type": "visible",
                "data": {},
            }
        ).execute()

        def find(i: int, time: float):
            return walk(i, time) if i < 10 else []

        self.assertEqual(self.find(find), 0)

        event = Event.get()
        self.assertEqual(event.id, "late")
        self.assertEqual(
            (event.start_time, event.end_time), (self.start, self.start + 20)
        )
        times = [time for _, time in event.data["path_data"]]
        self.assertEqual(times, sorted(times))
        self.assertEqual(len(times), 19)
        self.assertEqual(event.data["top_score"], 0.9)
        self.assertEqual(Timeline.select(Timeline.timestamp).scalar(), self.start)
        self.assertGreater(Recordings.get_by_id("a").objects, 0)
        self.pictures.assert_not_called()

    def test_says_nothing_about_what_is_known(self) -> None:
        self.know("known", self.start)

        self.assertEqual(self.find(), 0)
        self.assertEqual(Event.select().count(), 1)

    def test_only_where_something_moved(self) -> None:
        Recordings.update(motion_heatmap={"0": 100}).execute()

        self.assertEqual(self.find(), 0)
        self.assertEqual(Recordings.get().second_look, 2)

    def test_only_what_is_clear_enough(self) -> None:
        self.assertEqual(self.find(lambda i, time: walk(i, time, score=0.5)), 0)

    def test_a_long_way_makes_up_for_unclear_pictures(self) -> None:
        self.assertEqual(self.find(lambda i, time: walk(i, time, score=0.6)), 1)
        self.assertEqual(Event.get().data["top_score"], 0.6)

    def test_recordings_that_are_gone_by_now(self) -> None:
        self.pictures.return_value = None

        with self.assertLogs(jobs.logger, "WARNING"):
            self.assertEqual(self.find(), 0)

        self.assertEqual(Event.select().count(), 0)

    def test_cameras_that_are_gone_by_now(self) -> None:
        header = self.hand_out()
        del self.config.cameras["front"]

        self.assertEqual(self.take_in(header, walk), 0)

    def test_describes_how_far_it_is(self) -> None:
        self.record("b", 2000, camera="back")
        self.assertEqual(self.find(), 1)
        self.trust("other")
        self.hand_out("other")

        state = self.second_look.describe(self.config)

        self.assertEqual(
            state["cameras"],
            {"front": {"done": 1, "total": 1}, "back": {"done": 0, "total": 1}},
        )
        self.assertEqual(state["total_found"], 1)
        self.assertEqual(
            state["active"],
            [
                {
                    "page": "other",
                    "camera": "back",
                    "start_time": self.now - 2000,
                    "end_time": self.now - 1991,
                }
            ],
        )


class TestApi(SecondLookTest):
    def setUp(self) -> None:
        super().setUp()
        self.minimal_config["cameras"]["front"] = self.config.cameras[
            "front"
        ].model_dump(include={"detect"}, mode="json") | {
            "ffmpeg": {
                "inputs": [{"path": "rtsp://10.0.0.1/video", "roles": ["detect"]}]
            },
            "record": {"enabled": True},
        }
        self.app = self.create_app()
        self.start = self.record("a", 1000)

    def request(self, method: str, path: str, body=None, **headers: str):
        with AuthTestClient(self.app) as client:
            return client.request(method, path, json=body, headers=headers)

    def next(self, **headers: str):
        return self.request(
            "POST",
            "/second_look/next",
            {"page": "abc", "kind": "gpu", "codecs": ["avc1"]},
            **headers,
        )

    def test_from_recording_to_event(self) -> None:
        response = self.next()

        self.assertEqual(response.status_code, 200)
        length = struct.unpack("<I", response.content[:4])[0]
        header = json.loads(response.content[4 : 4 + length])
        self.assertEqual(header["camera"], "front")
        self.assertEqual(header["recordings"], 1)
        self.assertEqual(response.content[4 + length :], b"".join(PICTURES))

        self.app.second_look.workers["abc"].tests = jobs.TESTS_WITHOUT_COMPARISON
        response = self.request(
            "POST",
            f"/second_look/{header['id']}/results",
            {
                "page": "abc",
                "pictures": [
                    [[["person", 0.8, 0.1 * i, 0.2, 0.1 * i + 0.05, 0.5]]]
                    for i in range(10)
                ],
            },
        )

        self.assertEqual(response.json(), {"success": True, "found": 1})
        response = self.next()
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.headers["x-reason"], "done")
        state = self.request("GET", "/second_look").json()
        self.assertTrue(state["enabled"])
        self.assertEqual(state["total_found"], 1)
        self.assertEqual(state["cameras"], {"front": {"done": 1, "total": 1}})

    def test_only_for_admins(self) -> None:
        viewer = {"remote-user": "guest", "remote-role": "viewer"}

        self.assertEqual(self.next(**viewer).status_code, 403)
        self.assertEqual(self.request("GET", "/second_look", **viewer).status_code, 403)
        self.assertEqual(
            self.request(
                "POST",
                "/second_look/abc/results",
                {"page": "abc", "pictures": []},
                **viewer,
            ).status_code,
            403,
        )

    def test_can_be_turned_off(self) -> None:
        for section, option in (
            ("second_look", "enabled"),
            ("browser_detection", "enabled"),
            ("browser_detection", "save"),
        ):
            with self.subTest(section=section, option=option):
                settings = getattr(self.app.frigate_config, section)
                setattr(settings, option, False)

                self.assertEqual(self.next().headers["x-reason"], "off")
                self.assertFalse(self.request("GET", "/second_look").json()["enabled"])
                setattr(settings, option, True)

    def test_refuses_nonsense(self) -> None:
        header = self.next().content
        id = json.loads(header[4 : 4 + struct.unpack("<I", header[:4])[0]])["id"]

        def send(pictures) -> int:
            with AuthTestClient(self.app) as client:
                return client.post(
                    f"/second_look/{id}/results",
                    content=json.dumps({"page": "abc", "pictures": pictures}),
                    headers={"content-type": "application/json"},
                ).status_code

        for name, detection in (
            ("too much", ["person", 1.5, 0, 0, 1, 1]),
            ("not a number", ["person", None, 0, 0, 1, 1]),
            ("outside", ["person", 0.5, -1, 0, 1, 1]),
            ("too short", ["person", 0.5]),
            ("too long", ["x" * 21, 0.5, 0, 0, 1, 1]),
        ):
            with self.subTest(name):
                self.assertEqual(send([[[detection]]] * 10), 422)

        self.assertEqual(send([]), 404)
        self.assertEqual(send([None] * 10), 200)
        self.assertEqual(send([None] * 10), 404)
