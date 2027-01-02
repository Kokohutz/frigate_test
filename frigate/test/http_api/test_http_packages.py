"""Tests for noticing packages: whose visit is next, what's compared, and what's saved."""

import json
import os
import struct
import time
from unittest.mock import Mock, patch

from frigate.api import packages as packages_api
from frigate.comms.event_metadata_updater import EventMetadataTypeEnum
from frigate.messages.history import load_sighting
from frigate.models import Event, Recordings, ReviewSegment
from frigate.parcels import package, recognizer, worklist
from frigate.parcels.answers import PlaceBody
from frigate.parcels.package import UnknownCodec, pack_visit
from frigate.parcels.recognizer import PackageRecognizer, Reason
from frigate.test.http_api.base_http_test import AuthTestClient
from frigate.test.http_api.test_http_names import NamesTest
from frigate.test.http_api.test_http_people import HEVC_PARAMETERS
from frigate.test.recordings import make_recording

MODEL = {"id": "abc", "kind": "pictures-1", "file": "pictures.onnx?v=abc"}
ALL = ("avc1", "hvc1")
# where something may lie
BOX = (0.4, 0.6, 0.5, 0.75)

# five pictures a second, and every fifth is a whole one
STEP = 0.2
PICTURES = [bytes([i]) * (400 if i % 5 == 0 else 40) for i in range(50)]
WHOLE = range(0, 50, 5)


def place(before: float = 0.1, after: float = 0.9, box=BOX) -> PlaceBody:
    return PlaceBody(box=box, before=before, after=after)


class PackagesTest(NamesTest):
    """Somebody comes by every now and then."""

    def setUp(self) -> None:
        super().setUp()
        Recordings.delete().execute()
        self.config = self.make_config(packages={"enabled": True})
        self.announced: list[str] = []
        self.recognizer = PackageRecognizer(self.time_shifts, self.announced.extend)
        self.start = self.now - 1000

        for module, name in (
            (recognizer, "get_picture_model"),
            (packages_api, "get_picture_model"),
        ):
            patcher = patch.object(module, name, lambda: MODEL)
            patcher.start()
            self.addCleanup(patcher.stop)

    def come(self, id: str, after: float = 0, **fields) -> None:
        """Somebody walks from left to right within nine seconds."""
        start = fields.pop("start", self.start) + after
        data = {
            "type": "object",
            "box": [0.3, 0.3, 0.1, 0.4],
            "path_data": [[[0.2 + 0.05 * i, 0.7], start + i] for i in range(10)],
            **fields.pop("data", {}),
        }
        self.know(id, start, **{"data": data, "end_time": start + 14, **fields})

    def film(
        self, id: str, start: float, size=(1920, 1080), pictures=PICTURES, **options
    ) -> str:
        fields = {k: options.pop(k) for k in ("camera", "stream_type") if k in options}
        self.record(id, self.now - start, **fields)
        path = os.path.join(self.directory, f"{id}.mp4")
        make_recording(path, pictures, WHOLE, duration=STEP, size=size, **options)
        return path

    def film_everything(self, **options) -> None:
        """Record from half a minute before somebody comes until after that."""
        for i in range(8):
            self.film(f"film{i}", self.start - 30 + 10 * i, **options)

    def pack(self, id: str = "sam", others=(), shift: float = 0, codecs=ALL):
        gone = self.config.cameras["front"].detect.time_until_gone
        events = {row.id: row for row in Event.select()}
        return pack_visit(
            events[id], [events[other] for other in others], shift, codecs, gone
        )

    def notes(self, id: str) -> dict:
        data = Event.get_by_id(id).data
        return {key: data.get(key) for key in (worklist.CHECKED, worklist.TRIES)}

    def find(self, id: str, *places: PlaceBody) -> None:
        """Somebody compares the pictures of a visit."""
        visit = recognizer.Visit(id, self.start - 1, self.start + 12)
        self.recognizer.lent[id] = recognizer._Job("front", visit)
        self.recognizer.save(self.config, id, places)

    def found(self) -> list[Event]:
        query = Event.select().where(Event.label.startswith("package"))
        return list(query.order_by(Event.start_time, Event.label))


class TestOrder(PackagesTest):
    def order(self) -> list[str]:
        """Get the order in which visits are looked at."""
        order: list[str] = []
        pictures = Mock()
        pictures.before.times = pictures.after.times = [0.0]

        with patch.object(recognizer, "pack_visit", lambda *_: pictures):
            while found := self.recognizer.lend(self.config):
                order.append(found[0])
                self.assertLess(len(order), 50)

        self.recognizer.take_back(order)
        return order

    def test_the_latest_first(self) -> None:
        for i in range(3):
            self.come(f"sam{i}", 100 * i)

        self.assertEqual(self.order(), ["sam2", "sam1", "sam0"])
        self.find("sam1")
        self.assertEqual(self.order(), ["sam2", "sam0"])

    def test_leaves_out_what_nobody_has_to_look_at(self) -> None:
        self.come("sam")
        self.come("car", label="car")
        self.come("still there", end_time=None)
        # the recordings of afterwards aren't complete yet
        self.come("just gone", 1000 - 60)
        self.come("old", start=self.now - 4 * 24 * 3600)
        self.come("all day", -3000, end_time=self.start - 3000 + 1900)
        self.come("made by hand", data={"box": None})
        self.come("tried", data={worklist.TRIES: worklist.MAX_TRIES})
        self.come("known", data={worklist.CHECKED: "pictures-1"})
        self.come("known by another model", -5, data={worklist.CHECKED: "pictures-0"})
        self.assertEqual(self.order(), ["sam", "known by another model"])

    def test_only_where_it_is_wanted(self) -> None:
        self.come("sam")
        self.come("kim", camera="back")
        self.config.cameras["front"].packages.enabled = False
        self.assertEqual(self.order(), ["kim"])
        self.config.cameras["back"].packages.enabled = False
        self.assertEqual(self.order(), [])
        self.assertIs(self.recognizer.hand_out(self.config, "page", ALL), Reason.OFF)
        self.assertFalse(self.recognizer.describe(self.config)["enabled"])

    def test_without_the_model(self) -> None:
        self.come("sam")

        with patch.object(recognizer, "get_picture_model", lambda: None):
            self.assertIsNone(self.recognizer.lend(self.config))
            state = self.recognizer.describe(self.config)

        self.assertEqual((state["available"], state["waiting"]), (False, 0))

    def test_visits_without_pictures_are_done(self) -> None:
        for i in range(3):
            self.come(f"sam{i}", 100 * i)

        self.assertEqual(self.recognizer.describe(self.config)["waiting"], 3)
        self.assertIsNone(self.recognizer.lend(self.config))
        self.assertEqual(self.recognizer.describe(self.config)["waiting"], 0)
        self.assertEqual(self.notes("sam0")[worklist.CHECKED], "pictures-1")

    def test_a_broken_one_keeps_nobody_from_the_others(self) -> None:
        self.come("sam")
        self.come("kim", 100)

        def read(event, *_):
            if event.id == "kim":
                raise RuntimeError("That's odd")

            pictures = Mock()
            pictures.before.times = pictures.after.times = [0.0]
            return pictures

        with (
            patch.object(recognizer, "pack_visit", read),
            self.assertLogs(recognizer.logger, "ERROR"),
        ):
            self.assertEqual(self.recognizer.lend(self.config)[0], "sam")

        # after the next start, somebody tries again
        self.assertIsNone(self.notes("kim")[worklist.CHECKED])


class TestPackage(PackagesTest):
    def test_the_closest_whole_pictures(self) -> None:
        self.come("sam")
        self.film_everything()
        pictures = self.pack()
        # nobody knows exactly when somebody came into the picture
        before = [self.start - 1 - i for i in range(5)]
        self.assertEqual([round(t, 2) for t in pictures.before.times], before)
        # they weren't seen anymore for a while until they were gone
        gone = self.config.cameras["front"].detect.time_until_gone
        first = pictures.after.times[0]
        self.assertGreaterEqual(first, self.start + 14 - gone + 0.5)
        self.assertLess(first, self.start + 14 - gone + 1.5)
        self.assertEqual(
            [round(t - first, 2) for t in pictures.after.times], [0, 1, 2, 3, 4]
        )
        self.assertEqual({len(picture) for picture in pictures.before.pictures}, {400})

    def test_time_of_recordings(self) -> None:
        self.come("sam")
        self.film_everything()
        self.assertEqual(
            [round(t - self.start, 2) for t in self.pack(shift=3).before.times],
            [2, 1, 0, -1, -2],
        )

    def test_where_somebody_could_reach_to(self) -> None:
        self.come("sam")
        self.come("kim", 5, data={"path_data": [[[0.9, 1.0], self.start + 5]]})
        self.film_everything()
        alone, together = self.pack(), self.pack(others=["kim"])
        self.assertAlmostEqual(alone.height, 0.4)

        def holds(pictures, x: float, y: float) -> bool:
            return any(
                left <= x <= right and top <= y <= bottom
                for left, top, right, bottom in pictures.areas
            )

        for x, y, is_there in (
            (0.2, 0.5, True),
            # between two places that were noted
            (0.425, 0.72, True),
            # they are 0.1 wide, and may hold something beside them
            (0.1, 0.5, True),
            (0.05, 0.5, False),
            (0.4, 0.79, True),
            (0.4, 0.85, False),
            (0.9, 0.95, False),
        ):
            self.assertEqual(holds(alone, x, y), is_there, (x, y))

        self.assertTrue(holds(together, 0.9, 0.95))
        self.assertEqual(
            {side for area in together.areas for side in area if not 0 <= side <= 1},
            set(),
        )

    def test_a_long_way(self) -> None:
        path = [[[0.2 + 0.6 * (i % 2), 0.7], self.start + i / 10] for i in range(90)]
        self.come("sam", data={"path_data": path})
        self.film_everything()
        self.assertLessEqual(len(self.pack().areas), package.MAX_AREAS)

    def test_message(self) -> None:
        self.come("sam")
        self.film_everything()
        pictures = self.pack()
        packed = pictures.pack("x1")
        length = struct.unpack("<I", packed[:4])[0]
        header = json.loads(packed[4 : 4 + length])
        self.assertEqual(header["id"], "x1")
        self.assertEqual(header["before"], [400] * 5)
        self.assertEqual(
            packed[4 + length :],
            b"".join([*pictures.before.pictures, *pictures.after.pictures]),
        )
        text = json.dumps(header)

        for secret in ("front", "sam", str(int(self.start))[:6]):
            self.assertNotIn(secret, text)

    def test_the_small_stream_is_enough(self) -> None:
        self.come("sam")
        self.film_everything()

        for size, width in (((640, 360), 640), ((320, 180), 1920)):
            with self.subTest(size=size):
                Recordings.delete().where(Recordings.stream_type == "sub").execute()

                for i in range(8):
                    self.film(
                        f"sub{i}",
                        self.start - 30 + 10 * i,
                        size=size,
                        stream_type="sub",
                    )

                self.assertEqual(self.pack().video.width, width)

    def test_too_few_pictures(self) -> None:
        self.come("sam")
        self.film("before", self.start - 10)
        self.assertIsNone(self.pack())
        # two whole pictures of afterwards
        self.film("after", self.start + 11)
        Recordings.update(end_time=self.start + 12).where(
            Recordings.id == "after"
        ).execute()
        pictures = self.pack()
        self.assertTrue(pictures is None or len(pictures.after.times) >= 3)

    def test_settings_that_have_changed(self) -> None:
        self.come("sam")
        self.film("before", self.start - 10)
        self.film("after", self.start + 10, parameters=b"\x01\x4d\x00\x1f\xff")
        self.assertIsNone(self.pack())

    def test_codecs(self) -> None:
        self.come("sam")
        self.film_everything(parameters=HEVC_PARAMETERS, is_hevc=True)

        with self.assertRaises(UnknownCodec):
            self.pack(codecs=["avc1"])

        self.assertIs(
            self.recognizer.hand_out(self.config, "phone", ["avc1"]), Reason.DONE
        )
        # others can do that
        self.assertIsInstance(
            self.recognizer.hand_out(self.config, "computer", ALL), bytes
        )

    def test_large_pictures(self) -> None:
        self.come("sam")
        self.film_everything()

        with patch.object(package, "MAX_BYTES", 2 * 400 * 3):
            pictures = self.pack()

        self.assertEqual(
            (len(pictures.before.pictures), len(pictures.after.pictures)), (3, 3)
        )


class TestSaving(PackagesTest):
    def setUp(self) -> None:
        super().setUp()
        self.film_everything()

    def test_what_has_happened(self) -> None:
        self.come("sam")
        taken = (0.1, 0.2, 0.2, 0.3)
        self.find(
            "sam",
            place(),
            place(0.95, 0.2, taken),
            # it has only become darker there
            place(0.3, 0.7, (0.7, 0.7, 0.8, 0.8)),
            place(0.9, 0.95, (0.8, 0.1, 0.9, 0.2)),
        )
        left, gone = self.found()
        self.assertEqual((left.label, gone.label), ("package_left", "package_taken"))
        self.assertEqual(self.announced, [left.id, gone.id])
        self.assertEqual(self.notes("sam")[worklist.CHECKED], "pictures-1")

        for event, box, score in ((left, BOX, 0.9), (gone, taken, 0.95)):
            self.assertEqual(event.camera, "front")
            self.assertEqual(
                (event.start_time, event.end_time), (self.start - 1, self.start + 12)
            )
            self.assertTrue(event.has_snapshot and event.has_clip)
            self.assertEqual(event.data["found_by"], "packages")
            self.assertEqual(event.data["visitor"], "sam")
            self.assertEqual(event.data["type"], "object")
            self.assertAlmostEqual(event.data["score"], score)
            self.assertAlmostEqual(event.data["top_score"], score)
            self.assertAlmostEqual(event.data["box"][0], box[0], 2)

        item = ReviewSegment.get()
        self.assertEqual(set(item.data["objects"]), {"package_left", "package_taken"})

    def test_picture_of_the_right_moment(self) -> None:
        self.come("sam")
        self.find("sam", place())
        self.assertIn("film4.mp4", str(self.pictures.call_args))
        self.find("sam", place(0.9, 0.1, (0.1, 0.1, 0.2, 0.2)))
        self.assertIn("film2.mp4", str(self.pictures.call_args))

    def test_belongs_to_what_happened_there(self) -> None:
        self.come("sam")
        ReviewSegment.insert(
            {
                "id": "item",
                "camera": "front",
                "start_time": self.start,
                "end_time": self.start + 9,
                "severity": "alert",
                "thumb_path": "",
                "data": {"detections": ["sam"], "objects": ["person"]},
            }
        ).execute()
        self.find("sam", place())
        item = ReviewSegment.get()
        self.assertEqual(item.data["objects"], ["person", "package_left"])
        self.assertEqual(item.severity, "alert")

    def test_people_who_were_there_together(self) -> None:
        self.come("sam")
        self.come("kim", 2)
        self.find("sam", place())
        # a bit differently measured
        self.find("kim", place(box=(0.41, 0.61, 0.52, 0.76)))
        self.assertEqual(len(self.found()), 1)
        self.find("kim", place(box=(0.7, 0.6, 0.8, 0.75)))
        self.assertEqual(len(self.found()), 2)
        # somebody takes it again within the same time
        self.find("kim", place(0.9, 0.1))
        self.assertEqual(len(self.found()), 3)

    def test_zones(self) -> None:
        self.config = self.make_config(packages={"enabled": True})
        camera = self.config.cameras["front"]
        config = self.make_config(
            packages={"enabled": True},
            cameras={
                "front": {
                    "ffmpeg": camera.ffmpeg.model_dump(include={"inputs"}, mode="json"),
                    "detect": {"width": 640, "height": 360},
                    "record": {"enabled": True},
                    "zones": {
                        "porch": {"coordinates": "0.3,0.5,0.6,0.5,0.6,0.9,0.3,0.9"},
                        "street": {"coordinates": "0.7,0.5,0.9,0.5,0.9,0.9,0.7,0.9"},
                    },
                }
            },
        )
        self.config = config
        self.come("sam")
        self.find("sam", place())
        self.assertEqual(self.found()[0].zones, ["porch"])

    def test_without_the_recording(self) -> None:
        self.come("sam")
        Recordings.delete().execute()

        with self.assertLogs(recognizer.logger, "WARNING"):
            self.find("sam", place())

        self.assertEqual(self.found(), [])
        self.assertEqual(self.announced, [])
        # nobody has to compare them again, as that wouldn't change anything
        self.assertEqual(self.notes("sam")[worklist.CHECKED], "pictures-1")

    def test_who_is_gone(self) -> None:
        self.come("sam")
        self.find("nobody", place())
        self.assertEqual(self.found(), [])

    def test_messages_know_when_it_was(self) -> None:
        self.come("sam")
        self.find("sam", place())
        sighting = load_sighting(self.config, self.announced[0])
        self.assertEqual(sighting.label, "package_left")
        self.assertEqual(sighting.start, self.start - 1)


class TestApi(PackagesTest):
    def call(self, method: str, path: str = "/packages", headers=None, **options):
        app = self.create_app()
        app.frigate_config = self.config
        app.package_recognizer = self.recognizer

        with AuthTestClient(app) as client:
            return client.request(method, path, headers=headers or {}, **options)

    def next(self, page: str = "page", codecs=ALL):
        response = self.call(
            "POST", "/packages/next", json={"page": page, "codecs": list(codecs)}
        )

        if response.status_code == 204:
            return response.headers["x-reason"]

        self.assertEqual(response.status_code, 200, response.text)
        length = struct.unpack("<I", response.content[:4])[0]
        return json.loads(response.content[4 : 4 + length])

    def answer(self, id: str, places, page="page", models="pictures-1") -> int:
        return self.call(
            "POST",
            f"/packages/{id}/answer",
            json={"page": page, "models": models, "places": places},
        ).status_code

    def test_from_the_recording_to_the_package(self) -> None:
        self.come("sam")
        self.film_everything()
        state = self.call("GET").json()
        self.assertEqual((state["enabled"], state["waiting"]), (True, 1))
        header = self.next()
        self.assertEqual(self.next("other"), "done")
        places = [place().model_dump(mode="json")]
        self.assertEqual(self.answer(header["id"], places, page="other"), 404)
        self.assertEqual(self.answer(header["id"], places, models="old"), 404)
        self.assertEqual(self.answer(header["id"], places), 200)
        self.assertEqual(self.answer(header["id"], places), 404)
        (event,) = self.found()
        self.assertEqual(event.label, "package_left")
        # the pictures that were compared are from then
        self.assertEqual(event.start_time, self.start - 1)
        self.assertEqual(self.next(), "done")

    def test_leaves(self) -> None:
        self.come("sam")
        self.film_everything()
        self.next()
        self.call("POST", "/packages/leave", json={"page": "page"})
        self.assertIn("id", self.next("other"))

    def test_cant_be_decoded(self) -> None:
        self.come("sam")
        self.film_everything()

        for tries in range(1, worklist.MAX_TRIES + 1):
            self.assertEqual(self.answer(self.next()["id"], None), 200)
            self.assertEqual(self.notes("sam")[worklist.TRIES], tries)

        self.assertEqual(self.next(), "done")

    def test_wrong_answers(self) -> None:
        good = place().model_dump(mode="json")

        for places in (
            [{**good, "after": 1.1}],
            [{**good, "box": [0.5, 0.6, 0.4, 0.7]}],
            [{**good, "box": [0.5, 0.6, 1.4, 0.7]}],
            [good] * 13,
            "nothing",
        ):
            self.assertEqual(self.answer("id", places), 422)

    def test_only_for_admins(self) -> None:
        for method, path in (("GET", "/packages"), ("GET", "/pictures/model")):
            response = self.call(
                method, path, headers={"remote-user": "v", "remote-role": "viewer"}
            )
            self.assertEqual(response.status_code, 403)

    def test_model(self) -> None:
        self.assertEqual(self.call("GET", "/pictures/model").json(), MODEL)

        with patch.object(packages_api, "get_picture_model", lambda: None):
            self.assertEqual(self.call("GET", "/pictures/model").status_code, 404)

    def test_tells_others(self) -> None:
        self.come("sam")
        self.film_everything()
        self.find("sam", place())
        dispatcher = Mock()
        packages_api.announce(self.announced, self.publisher, dispatcher)
        (id,) = self.announced
        self.assertEqual(
            self.published(), [(id, EventMetadataTypeEnum.late_object.value)]
        )
        topic, payload = dispatcher.publish.call_args.args
        self.assertEqual(topic, "tracked_object_update")
        news = json.loads(payload)
        self.assertLess(abs(news.pop("timestamp") - time.time()), 10)
        self.assertEqual(
            news,
            {
                **{"type": "package", "label": "package_left", "score": 0.9},
                **{"id": id, "camera": "front", "zones": []},
                **{"last_seen": self.start + 12},
            },
        )
