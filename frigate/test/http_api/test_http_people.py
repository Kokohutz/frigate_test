"""Tests for recognizing people: who is next, with which pictures, and who gets a name."""

import base64
import itertools
import json
import os
import struct
import time
from unittest.mock import Mock, patch

import cv2
import numpy as np

from frigate.api import people as people_api
from frigate.events import cleanup
from frigate.models import (
    Appearance,
    Event,
    KnownName,
    Recordings,
    ReviewSegment,
    Timeline,
)
from frigate.names import changes, known
from frigate.people import package, recognizer, store
from frigate.people.package import pack_somebody
from frigate.people.recognizer import NotThere, Recognizer
from frigate.people.store import CLOTHES_LENGTH, FACE_LENGTH, Stage
from frigate.second_look.keyframes import read_video
from frigate.test.http_api.base_http_test import AuthTestClient
from frigate.test.http_api.base_second_look_test import PICTURES, STEP
from frigate.test.http_api.test_http_names import NamesTest
from frigate.test.recordings import make_recording
from frigate.test.test_people_matching import SOMEWHERE, Maker
from frigate.util.image import get_snapshot_bytes

KIND = "face-1+body-1"
MODELS = {"id": "abc", "kind": KIND}
ALL = ("avc1", "hvc1")
# main profile, level 3
HEVC_PARAMETERS = bytes([1, 1, 0x60, 0, 0, 0, 0x90, 0, 0, 0, 0, 0, 90])


class PeopleTest(NamesTest):
    """Somebody walks past every now and then."""

    def setUp(self) -> None:
        super().setUp()
        Recordings.delete().execute()
        self.config = self.make_config(people={"enabled": True})
        self.announced: list[tuple] = []
        self.strangers: list[tuple[str, bool]] = []
        self.recognizer = Recognizer(
            self.time_shifts,
            self.announced.append,
            lambda *stranger: self.strangers.append(stranger),
        )
        self.make = Maker()
        self.anna, self.ben = (self.make.new(FACE_LENGTH) for _ in range(2))
        self.red, self.blue = (self.make.new(CLOTHES_LENGTH) for _ in range(2))
        self.start = self.now - 1000

        for module, name, value in (
            (recognizer, "get_people_models", lambda: MODELS),
            (cleanup, "get_people_models", lambda: MODELS),
            (people_api, "get_people_models", lambda: MODELS),
        ):
            patcher = patch.object(module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def come(self, id: str, after: float = 0, height: float = 0.5, **fields) -> None:
        """Somebody walks to the right for nine seconds."""
        start = fields.pop("start", self.start) + after
        data = {
            "type": "object",
            # when they were the closest
            "box": [0.4, 0.9 - height, 0.1, height],
            "path_data": [
                [[0.1 + 0.08 * i, 0.5 + 0.04 * i], start + i] for i in range(10)
            ],
            **fields.pop("data", {}),
        }
        self.know(id, start, data=data, **fields)

    def film(self, id: str, start: float, size=(1920, 1080), **options) -> str:
        """Record ten seconds, with a keyframe every second."""
        self.record(id, self.now - start)
        path = os.path.join(self.directory, f"{id}.mp4")
        make_recording(path, PICTURES, range(10), duration=STEP, size=size, **options)
        return path

    def name(self, id: str, name: str | None, is_undo: bool = False) -> None:
        """Tell who somebody is, like in the web app."""
        events = list(Event.select().where(Event.id == id))
        former_names = {event.id: event.sub_label for event in events}
        changes.give(events, name)

        if name is not None:
            known.keep(name, events)

        self.recognizer.note_names(self.config, former_names, is_undo)

    def names(self) -> dict[str, str]:
        rows = Event.select(Event.id, Event.sub_label).where(
            Event.sub_label.is_null(False)
        )
        return {row.id: row.sub_label for row in rows}

    def looks(self, face=None, clothes=None, width=60.0) -> recognizer.Description:
        """What a device tells about one picture."""
        return recognizer.Description(
            clothes,
            None
            if face is None
            else recognizer.matching.Face(face * 11, width, 0.3, SOMEWHERE),
        )

    def describe(self, id: str, face=None, clothes=None) -> None:
        """Somebody looks at the recordings."""
        looks = [self.looks(face, clothes)]
        self.recognizer.save(self.config, id, looks, Stage.EVERYTHING, False)

    def see(self, id: str, face=None, clothes=None) -> str | None:
        """A device sees somebody live."""
        return self.recognizer.note_seen(self.config, id, [self.looks(face, clothes)])

    def tap(self, id: str, name: str, face=None, clothes=None, former=None) -> None:
        """Tell who somebody is after tapping them in the live view."""
        self.name(id, name or None)
        looks = [self.looks(face, clothes)]
        self.recognizer.note_tapped(self.config, id, looks, name, former)

    def follow(self, id: str, name: str, face=None, clothes=None, former=None) -> None:
        """Tell that whoever was tapped is another tracked object by now."""
        looks = [self.looks(face, clothes)]
        self.recognizer.note_tapped(self.config, id, looks, name, former, True)

    def lend_everybody(self) -> list[str]:
        """Get the order in which people are looked at."""
        order = []

        while found := self.recognizer.lend(self.config):
            order.append(found[0])
            self.assertLess(len(order), 50)

        self.recognizer.take_back(order)
        return order


class TestOrder(PeopleTest):
    def setUp(self) -> None:
        super().setUp()
        os.makedirs(self.thumbs, exist_ok=True)

    def come(self, id: str, after: float = 0, **fields) -> None:
        super().come(id, after, **fields)
        self.photograph(id)

    def test_named_ones_come_first_then_the_latest(self) -> None:
        for i in range(3):
            self.come(f"stranger{i}", 100 * i)

        self.come("anna1", 10)
        self.come("anna2", 20)
        self.come("ben", 5)

        for id, name in (("anna1", "Anna"), ("anna2", "Anna"), ("ben", "Ben")):
            self.name(id, name)

        # Anna's second one is worth less than the first one of Ben
        self.describe("anna2", self.anna)
        self.assertEqual(
            self.lend_everybody(),
            ["ben", "anna1", "stranger2", "stranger1", "stranger0"],
        )

    def test_recognized_live_comes_before_those_without_a_name(self) -> None:
        """Somebody else may be in the picture that was saved of them since then."""
        self.come("anna")
        self.name("anna", "Anna")
        self.describe("anna", self.anna)
        self.come("visit", 100, end_time=None)
        self.come("stranger", 200)
        self.assertEqual(self.see("visit", self.anna, self.red), "Anna")
        self.assertEqual(self.lend_everybody(), ["stranger"])

        # she has left
        Event.update(end_time=self.now - 60).where(Event.id == "visit").execute()
        self.assertEqual(self.lend_everybody(), ["visit", "stranger"])
        self.assertEqual(recognizer.worklist.get_progress(KIND), (1, 2))
        self.describe("visit", clothes=self.blue)
        self.assertEqual(self.names(), {"anna": "Anna"})
        self.assertEqual(self.lend_everybody(), ["stranger"])

    def test_leaves_out_whom_nobody_can_look_at(self) -> None:
        self.come("person")
        # still there, or just gone
        self.come("here", end_time=None)
        self.come("fresh", end_time=self.now - 5)
        self.come("dog", label="dog")
        self.come("old", start=self.now - 31 * 24 * 3600)
        # recognized by something else
        self.come("known", sub_label="Kim", data={"sub_label_score": 0.9})
        self.assertEqual(self.lend_everybody(), ["person"])

    def test_nobody_has_to_wait_for_somebody_who_makes_trouble(self) -> None:
        self.come("fine")
        self.come("strange", 100)

        def pack(event: Event, *args):
            if event.id == "strange":
                raise KeyError("Something that nobody has thought of")

            return pack_somebody(event, *args)

        with (
            patch.object(recognizer, "pack_somebody", pack),
            self.assertLogs(recognizer.logger, "ERROR"),
        ):
            self.assertEqual(self.lend_everybody(), ["fine"])
            self.assertEqual(self.lend_everybody(), ["fine"])

        # it's tried again after the next start
        self.assertEqual(recognizer.worklist.get_progress(KIND), (0, 2))

    def test_nobody_is_looked_at_twice(self) -> None:
        self.come("a")
        self.come("b", 100)
        self.assertEqual(self.recognizer.lend(self.config)[0], "b")
        self.assertEqual(self.recognizer.lend(self.config)[0], "a")
        self.assertIsNone(self.recognizer.lend(self.config))

        self.assertEqual(self.recognizer.describe(self.config)["lent"], 2)

        # one is returned, and the other one described
        self.recognizer.take_back(["a", "b"])
        self.describe("b")
        self.assertEqual(self.lend_everybody(), ["a"])

        # another model starts all over again
        with patch.object(
            recognizer, "get_people_models", lambda: {**MODELS, "kind": "new"}
        ):
            self.assertEqual(self.lend_everybody(), ["b", "a"])

    def test_gives_up_after_some_attempts(self) -> None:
        self.come("broken")

        for _ in range(store.MAX_TRIES):
            self.assertEqual(self.lend_everybody(), ["broken"])
            self.recognizer.save(self.config, "broken", [None], Stage.EVERYTHING, False)

        self.assertEqual(self.lend_everybody(), [])

    def test_enough_of_the_same_person(self) -> None:
        with patch.object(recognizer.worklist, "MAX_PER_PERSON", 2):
            for i in range(4):
                # two days ago
                self.come(f"anna{i}", 100 * i, start=self.now - 48 * 3600)
                self.name(f"anna{i}", "Anna")

            self.come("today")
            self.name("today", "Anna")
            self.assertEqual(self.lend_everybody()[0], "today")
            self.describe("today", self.anna)
            self.describe("anna3", self.anna)
            self.assertEqual(self.lend_everybody(), [])
            # what she wears today is new
            self.come("tonight", 100)
            self.name("tonight", "Anna")
            self.assertEqual(self.lend_everybody(), ["tonight"])

    def test_does_not_search_forever(self) -> None:
        """Nothing is left of thousands of people, and somebody waits for an answer."""
        for i in range(5):
            Event.insert(
                {
                    **{"id": f"gone{i}", "camera": "front", "label": "person"},
                    **{"start_time": self.start + i, "end_time": self.start + i + 1},
                    **{"zones": [], "has_clip": True, "has_snapshot": False},
                    "data": {"box": [0, 0, 1, 1]},
                }
            ).execute()

        with patch.object(recognizer, "MAX_SEARCH", 0):
            self.assertEqual(
                self.recognizer.hand_out(self.config, "page", ALL), "later"
            )

        self.assertEqual(self.recognizer.hand_out(self.config, "page", ALL), "done")
        self.assertEqual(Appearance.select().count(), 5)


class TestPictures(PeopleTest):
    def pack(self, id: str = "a", shift: float = 0, codecs=ALL, frame_shape=None):
        event = Event.get(Event.id == id)
        return pack_somebody(event, shift, codecs, frame_shape=frame_shape)

    def cut_out(self, id: str, frame_shape: tuple[int, int]) -> None:
        """Save the small picture that there is of everybody, who's white all over."""
        height, width = frame_shape
        x, y, w, h = Event.get(Event.id == id).data["box"]
        box = [
            round(side * size)
            for side, size in ((x, width), (y, height), (x + w, width), (y + h, height))
        ]
        picture = np.zeros((height, width, 3), np.uint8)
        picture[box[1] : box[3], box[0] : box[2]] = 255
        data, _ = get_snapshot_bytes(
            picture,
            self.start,
            "webp",
            crop=True,
            height=175,
            **{"label": "", "box": box, "score": None, "area": None},
            **{"attributes": None, "color": (0, 0, 0)},
        )
        folder = os.path.join(self.thumbs, "front")
        os.makedirs(folder, exist_ok=True)

        with open(os.path.join(folder, f"{id}.webp"), "wb") as f:
            f.write(data)

    def test_takes_those_in_which_somebody_is_close(self) -> None:
        self.film("one", self.start - 2)
        self.film("two", self.start + 8)
        self.come("a")
        portraits = self.pack()

        self.assertEqual(portraits.video.width, 1920)
        self.assertEqual(portraits.stage, Stage.EVERYTHING)
        self.assertEqual(len(portraits.pictures), 5)
        # one a second, up to the last one, which is the second one of the second file
        self.assertEqual(portraits.pictures[-1].data, PICTURES[1])
        self.assertEqual([picture.box for picture in portraits.pictures], [None] * 5)

        for picture in portraits.pictures:
            left, top, right, bottom = picture.look
            self.assertGreaterEqual(min(left, top), 0)
            self.assertLessEqual(max(right, bottom), 1)
            x, y, height = picture.place
            self.assertAlmostEqual(height, 0.5)
            # they are in the middle, as far as that's possible
            self.assertTrue(left < x < right and top < y - height / 2 < bottom)

        # where they were at that moment
        last = portraits.pictures[-1].place
        self.assertAlmostEqual(last.x, 0.1 + 0.08 * 9, places=5)
        self.assertAlmostEqual(last.y, 0.5 + 0.04 * 9, places=5)

    def test_different_moments_show_more(self) -> None:
        """Somebody waits at the same place, and turns around at some time."""
        for i in range(3):
            self.film(f"part{i}", self.start + 10 * i)

        path = [[[0.5, 0.8], self.start + i] for i in range(28)]
        self.come("a", end_time=self.start + 28, data={"path_data": path})
        times = [
            10 * i + PICTURES.index(picture.data)
            for i, picture in enumerate(self.pack().pictures)
        ]
        self.assertEqual(len(times), 5)
        self.assertEqual(times, sorted(times))

    def test_recordings_can_be_late(self) -> None:
        self.film("one", self.start)
        self.come("a")

        for delay in (0, 3):
            pictures = self.pack(shift=delay).pictures
            seconds = [PICTURES.index(picture.data) for picture in pictures]
            # they are the closest at the end
            self.assertEqual(seconds[-1], 9)

            for second, picture in zip(seconds, pictures):
                wanted = 0.1 + 0.08 * (second - delay)
                self.assertAlmostEqual(picture.place.x, wanted, places=5)

    def test_leaves_out_when_nobody_was_there_any_more(self) -> None:
        """It takes five seconds until it's certain that somebody has left."""
        self.film("one", self.start)
        self.film("two", self.start + 10)

        def look(id: str, steps: int) -> list[tuple[int, float]]:
            """Somebody walks past, and may stand still for the rest of nine seconds."""
            path = [[[0.05 * i, 0.9], self.start + i] for i in range(steps)]
            end = self.start + 9 + 5
            self.come(id, end_time=end, data={"path_data": path})
            _, portraits = self.recognizer.lend(self.config)
            return [
                (PICTURES.index(data), round(place.x / 0.05))
                for data, _, place, _ in portraits.pictures
            ]

        for second, place in look("walks", 10):
            self.assertEqual(second, place)

        seconds, places = zip(*look("waits", 4))
        # all of them are from the first recording
        self.assertEqual(list(seconds), sorted(seconds))
        self.assertGreater(seconds[-1], 3)
        self.assertEqual(places[-1], 3)

    def test_somebody_far_away(self) -> None:
        """Nobody can recognize their face, so their snapshot is good enough."""
        self.film("one", self.start)
        self.come("a", height=0.2)
        self.assertEqual(len(self.pack().pictures), 2)

        self.photograph("a")
        portraits = self.pack()
        self.assertIsNone(portraits.video)
        self.assertEqual(portraits.stage, Stage.EVERYTHING)
        self.assertEqual(portraits.pictures[0].data[8:12], b"WEBP")
        for value, wanted in zip(portraits.pictures[0].box, (0.4, 0.7, 0.5, 0.9)):
            self.assertAlmostEqual(value, wanted)

    def test_the_saved_picture_comes_first(self) -> None:
        """It tells which one of several people it's about."""
        self.film("one", self.start)
        self.come("a")
        self.assertFalse(self.pack().has_saved)

        self.photograph("a")
        portraits = self.pack()
        self.assertTrue(portraits.has_saved)
        saved, *others = portraits.pictures
        self.assertEqual(saved.data[8:12], b"WEBP")
        self.assertEqual((saved.look, saved.place), (None, None))
        self.assertEqual(len(others), 5)
        self.assertTrue(all(picture.box is None for picture in others))
        self.assertEqual(portraits.stage, Stage.EVERYTHING)

    def test_most_cameras_only_save_a_small_picture(self) -> None:
        self.film("one", self.start)
        self.film("other", self.start + 100)
        shapes = (360, 640), (720, 1280), (480, 640)
        boxes = (
            [0.4, 0.4, 0.1, 0.5],
            # it's larger than what's cut out of it
            [0.2, 0.0, 0.7, 1.0],
            # at the edge
            [0.0, 0.1, 0.05, 0.1],
            [0.9, 0.5, 0.1, 0.5],
        )

        for number, (shape, box) in enumerate(itertools.product(shapes, boxes)):
            with self.subTest(shape=shape, box=box):
                id = f"seen{number}"
                self.come(id, data={"box": box})
                self.cut_out(id, shape)
                saved = self.pack(id, frame_shape=shape).pictures[0]
                picture = cv2.imdecode(np.frombuffer(saved.data, np.uint8), 0)
                height, width = picture.shape
                left, top, right, bottom = saved.box
                rows, columns = np.nonzero(picture > 127)
                found = (columns.min(), rows.min(), columns.max() + 1, rows.max() + 1)
                wanted = (left * width, top * height, right * width, bottom * height)

                for value, side in zip(found, wanted):
                    self.assertAlmostEqual(value, side, delta=2)

        # what others have found in the recordings was cut out of these
        self.come("later", 100, data={"found_by": "x", "box": boxes[0]})
        self.cut_out("later", (1080, 1920))
        given = Event.get(Event.id == "later")
        portraits = self.recognizer._pack(self.config, given, ALL)
        self.assertEqual(portraits, self.pack("later", frame_shape=(1080, 1920)))
        self.assertTrue(portraits.has_saved)

    def test_without_recordings_the_small_picture_is_all_there_is(self) -> None:
        self.come("a")
        shape = self.config.cameras["front"].frame_shape
        self.cut_out("a", shape)
        _, portraits = self.recognizer.lend(self.config)
        self.assertEqual(portraits, self.pack(frame_shape=shape))
        self.assertEqual((portraits.video, len(portraits.pictures)), (None, 1))
        self.assertEqual(portraits.stage, Stage.EVERYTHING)

        # nobody knows where they are in it
        self.assertEqual(self.pack().pictures, [])

        # this one can't open the recordings
        self.film("one", self.start, parameters=HEVC_PARAMETERS, is_hevc=True)
        portraits = self.pack(codecs=("avc1",), frame_shape=shape)
        self.assertEqual((portraits.video, len(portraits.pictures)), (None, 1))
        self.assertEqual(portraits.stage, Stage.SNAPSHOT)

    def test_who_cannot_decode_it_gets_the_snapshot(self) -> None:
        self.film("one", self.start, parameters=HEVC_PARAMETERS, is_hevc=True)
        self.come("a")
        self.photograph("a")
        self.assertEqual(self.pack(codecs=("avc1",)).stage, Stage.SNAPSHOT)
        self.assertIsNone(self.pack(codecs=("avc1",)).video)
        self.assertEqual(self.pack().video.codec[:4], "hvc1")

        # that's enough for this one, but others can do better
        for codecs, answer in ((["avc1"], bytes), (["avc1"], str), (ALL, bytes)):
            handed_out = self.recognizer.hand_out(self.config, "page", codecs)
            self.assertIsInstance(handed_out, answer)

            if answer is bytes:
                id = next(iter(self.recognizer.desk.jobs))
                self.recognizer.take_in(
                    self.config, "page", id, KIND, [self.looks(clothes=self.red)]
                )

        self.assertEqual(self.recognizer.hand_out(self.config, "page", ALL), "done")

    def test_a_long_visit(self) -> None:
        """Only some of many recordings are read."""
        for i in range(30):
            self.film(f"part{i}", self.start + 10 * i)

        path = [
            # stands around far away, and comes to the door after 200 seconds
            [[0.5, 0.9 if 200 <= i <= 210 else 0.55], self.start + i]
            for i in range(0, 300, 2)
        ]
        self.come("a", end_time=self.start + 299, data={"path_data": path})

        with patch.object(package, "read_video", side_effect=read_video) as read:
            portraits = self.pack()

        self.assertLessEqual(read.call_count, 8)
        self.assertEqual(
            sum(picture.place.y > 0.85 for picture in portraits.pictures), 5
        )

    def test_when_recordings_are_damaged_or_gone(self) -> None:
        path = self.film("one", self.start)
        self.come("a")

        with open(path, "wb") as recording:
            recording.write(b"nothing")

        self.assertEqual(self.pack().pictures, [])
        os.remove(path)
        self.assertEqual(self.pack(), (None, [], Stage.EVERYTHING))
        self.photograph("a")
        self.assertEqual(len(self.pack().pictures), 1)

    def test_tells_nothing_about_who_and_where(self) -> None:
        self.film("one", self.start)
        self.come("secret-id")
        packed = self.pack("secret-id").pack("x")
        length = struct.unpack("<I", packed[:4])[0]
        header = json.loads(packed[4 : 4 + length])
        self.assertEqual(set(header), {"id", "video", "pictures"})
        self.assertEqual(
            {key for picture in header["pictures"] for key in picture},
            {"size", "look", "place", "box"},
        )
        self.assertNotIn(b"front", packed)
        self.assertNotIn(b"secret", packed)
        self.assertEqual(
            len(packed),
            4 + length + sum(picture["size"] for picture in header["pictures"]),
        )


class TestRecognizing(PeopleTest):
    def setUp(self) -> None:
        super().setUp()

        for i, id in enumerate(("a1", "a2", "b1", "x")):
            self.come(id, 100 * i)

    def like(self, face, likeness=0.75):
        return self.make.like(face, likeness)

    def test_whoever_comes_later_gets_the_name(self) -> None:
        self.name("a1", "Anna")
        self.describe("a1", self.anna)
        self.describe("a2", self.like(self.anna))
        self.describe("x", self.make.new(FACE_LENGTH))

        self.assertEqual(self.names(), {"a1": "Anna", "a2": "Anna"})
        event = Event.get(Event.id == "a2")
        self.assertGreater(event.data["sub_label_score"], 0.8)
        # only people are certain
        self.assertLess(event.data["sub_label_score"], 1)
        [(changed, name, score, is_new)] = self.announced
        self.assertEqual((changed.id, name, is_new), ("a2", "Anna", True))
        self.assertEqual(score, event.data["sub_label_score"])

    def test_whoever_came_before_gets_it_too(self) -> None:
        self.describe("a2", self.like(self.anna))
        self.describe("b1", self.ben)
        self.describe("a1", self.anna)
        self.assertEqual(self.names(), {})

        self.name("a1", "Anna")
        self.assertEqual(self.names(), {"a1": "Anna", "a2": "Anna"})
        self.name("b1", "Ben")
        self.assertEqual(self.names(), {"a1": "Anna", "a2": "Anna", "b1": "Ben"})

    def test_history_and_reviews_change_too(self) -> None:
        Timeline.insert(
            {
                **{"camera": "front", "source": "tracked_object", "source_id": "a2"},
                **{"timestamp": self.start + 100, "class_type": "visible"},
                "data": {"label": "person", "sub_label": None},
            }
        ).execute()
        ReviewSegment.insert(
            {
                **{"id": "review", "camera": "front", "severity": "alert"},
                **{"start_time": self.start + 95, "end_time": self.start + 115},
                **{"thumb_path": "", "data": {"detections": ["a2"], "objects": []}},
            }
        ).execute()
        self.name("a1", "Anna")
        self.describe("a1", self.anna)
        self.describe("a2", self.like(self.anna))

        review = ReviewSegment.get(ReviewSegment.id == "review")
        self.assertEqual(review.data["sub_labels"], ["Anna"])
        [entry] = Timeline.select(Timeline.data)
        self.assertEqual(entry.data["sub_label"][0], "Anna")

    def test_only_asks_if_somebody_wants_that(self) -> None:
        self.config = self.make_config(people={"enabled": True, "name_by_face": False})
        self.name("a1", "Anna")
        self.describe("a1", self.anna)
        self.describe("a2", self.like(self.anna))
        self.assertEqual(self.names(), {"a1": "Anna"})
        guess = self.recognizer.guess(["a1", "a2", "x"])
        self.assertEqual(set(guess), {"a2"})
        self.assertEqual((guess["a2"]["name"], guess["a2"]["by"]), ("Anna", "face"))

    def test_asks_if_it_is_not_certain(self) -> None:
        self.name("a1", "Anna")
        self.describe("a1", self.anna, self.red)
        self.describe("a2", self.like(self.anna, 0.42))
        self.describe("x", clothes=self.like(self.red, 0.8))
        self.assertEqual(self.names(), {"a1": "Anna"})
        guess = self.recognizer.guess(["a2", "x"])
        self.assertEqual([guess[id]["by"] for id in ("a2", "x")], ["face", "clothes"])

        # yes
        self.name("a2", "Anna")
        # no
        self.recognizer.refuse(["x"], "Anna")
        self.assertEqual(self.recognizer.guess(["a2", "x"]), {})
        self.recognizer.refuse(["x"], "Nobody")

    def test_a_wrong_name_is_taken_back(self) -> None:
        """Somebody corrects one, and the others of the same stranger lose it too."""
        self.name("a1", "Anna")
        self.describe("a1", self.anna)
        stranger = self.like(self.anna, 0.65)
        self.describe("a2", self.like(stranger, 1))
        self.describe("b1", self.like(stranger, 1))
        self.describe("x", self.like(self.anna, 0.8))
        self.assertEqual(set(self.names()), {"a1", "a2", "b1", "x"})
        self.announced.clear()

        self.name("a2", None)
        self.assertEqual(self.names(), {"a1": "Anna", "x": "Anna"})
        self.assertEqual(
            [(changed.event.id, changed.name) for changed in self.announced],
            [("b1", None)],
        )
        # and it stays like that
        self.describe("a2", self.like(stranger, 1))
        self.assertNotIn("a2", self.names())

        # it was Ben
        self.name("a2", "Ben")
        self.assertEqual(
            self.names(), {"a1": "Anna", "x": "Anna", "a2": "Ben", "b1": "Ben"}
        )

    def test_a_wrong_example_is_corrected(self) -> None:
        self.name("a1", "Anna")
        self.describe("a1", self.ben)
        self.describe("b1", self.like(self.ben))
        self.assertEqual(self.names(), {"a1": "Anna", "b1": "Anna"})
        self.name("a1", "Ben")
        self.assertEqual(self.names(), {"a1": "Ben", "b1": "Ben"})

    def test_two_become_one(self) -> None:
        self.name("a1", "Anna")
        self.describe("a1", self.anna)
        self.name("b1", "Anne")
        self.describe("b1", self.ben)
        changes.rename("people", "Anne", "Anna")
        self.describe("x", self.like(self.ben))
        self.assertEqual(self.names()["x"], "Anna")
        self.assertEqual(
            {row.person for row in Appearance.select()},
            {KnownName.get(KnownName.name == "Anna").id},
        )

        # it stays the same person under another name
        changes.rename("people", "Anna", "Annabel")
        self.describe("a2", self.like(self.anna))
        self.assertEqual(self.names()["a2"], "Annabel")

        changes.rename("people", "Annabel", None)
        self.assertEqual(self.names(), {})
        self.assertEqual(
            Appearance.select().where(Appearance.person.is_null(False)).count(), 0
        )

    def test_finds_out_who_is_the_same(self) -> None:
        self.come("a3", 400)
        self.name("b1", "Ben")
        self.describe("b1", self.ben)

        for id in ("a1", "a2", "a3"):
            self.describe(id, self.like(self.anna, 0.85))

        self.describe("x", self.like(self.ben, 0.42))
        ben, others = self.recognizer.group()
        self.assertEqual(ben, ("Ben", ["x"], ["face"]))
        self.assertEqual((others.name, sorted(others.ids)), (None, ["a1", "a2", "a3"]))

    def test_nobody_wants_to_know_who_that_is(self) -> None:
        """Somebody delivers something every day."""
        self.assertEqual(self.recognizer.group(), [])
        self.come("a3", 400)
        self.come("b2", 500)

        for id in ("a1", "a2"):
            self.describe(id, self.like(self.anna, 0.85))

        self.assertEqual([len(group.ids) for group in self.recognizer.group()], [2])
        self.recognizer.ignore(["a1", "a2"])
        self.assertEqual(self.recognizer.group(), [])

        # they come again, and so does somebody else
        self.describe("a3", self.like(self.anna, 0.85))
        self.describe("b1", self.like(self.ben, 0.85))
        self.describe("b2", self.like(self.ben, 0.85))
        [others] = self.recognizer.group()
        self.assertEqual(sorted(others.ids), ["b1", "b2"])

        # not even if there have been many others since then
        with patch.object(recognizer, "MAX_GROUPED", 1):
            self.name("b1", "Ben")
            self.assertEqual(self.recognizer.group(), [])

        # it was a mistake
        self.recognizer.ignore(["a1", "a2"], is_undo=True)
        self.assertEqual(sorted(self.recognizer.group()[0].ids), ["a1", "a2", "a3"])

        # somebody knows them after all, and that's worth something later as well
        self.recognizer.ignore(["a1"])
        self.name("a1", "Anna")
        self.assertEqual(
            {id for id in self.names() if id[0] == "a"}, {"a1", "a2", "a3"}
        )
        self.name("a1", None)
        self.assertFalse(Appearance.get_by_id("a1").ignored)

    def test_what_somebody_takes_back_is_no_answer(self) -> None:
        """They have tapped the wrong name, which tells nothing about who it is."""
        self.name("a1", "Anna")
        self.describe("a1", self.anna)
        self.describe("a2", self.like(self.anna, 0.42))
        self.describe("b1", self.ben)
        self.describe("x", self.like(self.ben))
        self.assertEqual(self.names(), {"a1": "Anna"})
        guess = self.recognizer.guess(["a2"])

        for id in ("a2", "b1"):
            self.name(id, "Anna")
            self.name(id, None, is_undo=True)

        # those who had the name because of that have lost it as well
        self.assertEqual(self.names(), {"a1": "Anna"})
        self.assertEqual(self.recognizer.guess(["a2", "b1", "x"]), guess)
        self.assertEqual(
            Appearance.select().where(Appearance.ruled_out.is_null(False)).count(), 0
        )

        # that's also true for a "no"
        self.recognizer.refuse(["a2"], "Anna")
        self.assertEqual(self.recognizer.guess(["a2"]), {})
        self.recognizer.refuse(["a2"], "Anna", is_undo=True)
        self.assertEqual(self.recognizer.guess(["a2"]), guess)

    def test_how_well_somebody_is_known(self) -> None:
        self.assertEqual(self.recognizer.get_known(), {})
        self.name("a1", "Anna")
        self.name("a2", "Anna")
        self.name("b1", "Ben")
        # nobody has looked at them
        self.assertEqual(self.recognizer.get_known(), {})
        self.describe("a1", self.anna, self.red)
        self.describe("a2", clothes=self.red)
        # she gets the name by herself, which doesn't tell more about her
        self.describe("x", self.like(self.anna))
        self.assertEqual(self.names()["x"], "Anna")
        self.assertEqual(
            self.recognizer.get_known(), {"Anna": {"faces": 1, "sightings": 2}}
        )

    def test_a_name_from_elsewhere_stays(self) -> None:
        self.name("a1", "Anna")
        self.describe("a1", self.anna)
        self.come("known", 500, sub_label="Kim", data={"sub_label_score": 0.9})
        self.describe("known", self.like(self.anna))
        self.assertEqual(self.names()["known"], "Kim")

    def test_seen_live_and_later_in_the_recordings(self) -> None:
        self.come("now", 600, end_time=None)
        self.see("now", self.anna, self.red)
        # with each new picture, a device tells the former ones again
        self.recognizer.note_seen(
            self.config,
            "now",
            [self.looks(self.anna, self.red), self.looks(self.ben, self.red)],
        )
        [looks] = store.load(["now"], KIND)
        self.assertEqual(len(looks.faces), 2)

        Event.update(end_time=self.now - 60).where(Event.id == "now").execute()
        self.film("one", self.start + 600)
        # there may be more to see in the recordings
        self.assertEqual(self.recognizer.lend(self.config)[0], "now")
        self.describe("now", self.like(self.anna))
        [looks] = store.load(["now"], KIND)
        self.assertEqual(len(looks.faces), 3)
        self.assertIsNotNone(looks.clothes)

    def test_the_saved_picture_decides_who_it_is(self) -> None:
        """Somebody else was followed most of the time."""
        self.name("a1", "Anna")
        self.describe("a1", self.anna)
        self.name("b1", "Ben")
        self.describe("b1", self.ben)
        pictures = [
            # that's how blurred they are if they are small
            self.looks(None, self.like(self.blue, 0.5)),
            self.looks(self.like(self.anna), self.red),
            self.looks(self.like(self.anna), self.like(self.red, 0.9)),
            None,
            self.looks(self.like(self.ben), self.blue),
        ]
        self.recognizer.save(self.config, "x", pictures, Stage.EVERYTHING, True)
        self.assertEqual(self.names()["x"], "Ben")
        [looks] = store.load(["x"], KIND)
        self.assertEqual(len(looks.faces), 1)
        self.assertGreater(float(looks.clothes @ self.blue), 0.9999)

        # if it can't be opened, it's whoever is there the most
        pictures[0] = None
        self.recognizer.save(self.config, "a2", pictures, Stage.EVERYTHING, True)
        self.assertEqual(self.names()["a2"], "Anna")
        # and that's all there is without any recordings
        self.come("later", 500)
        alone = [self.looks(self.like(self.anna), self.red)]
        self.recognizer.save(self.config, "later", alone, Stage.EVERYTHING, True)
        self.assertEqual(self.names()["later"], "Anna")

        # it can be opened, but nothing else
        self.come("broken", 600)
        pictures = [self.looks(None, self.red), None, None]
        self.recognizer.save(self.config, "broken", pictures, Stage.EVERYTHING, True)
        self.assertEqual(store.load(["broken"], KIND), [])

    def test_who_is_there_right_now(self) -> None:
        self.name("a1", "Anna")
        self.describe("a1", self.anna)
        self.come("now", end_time=None)
        self.assertIsNone(self.see("now", self.like(self.anna, 0.3), self.red))
        self.assertEqual(self.see("now", self.like(self.anna), self.red), "Anna")
        [(changed, name, *_)] = self.announced
        self.assertEqual((changed.id, name), ("now", "Anna"))

        # the recordings only show them from behind
        self.describe("now", None, self.like(self.red))
        self.assertEqual(self.names(), {"a1": "Anna", "now": "Anna"})
        [looks] = store.load(["now"], KIND)
        self.assertEqual(len(looks.faces), 2)
        self.assertFalse(looks.is_certain)

    def test_a_device_took_somebody_else_for_them(self) -> None:
        self.name("a1", "Anna")
        self.describe("a1", self.anna)
        self.name("b1", "Ben")
        self.describe("b1", self.ben)
        people = (
            ("x", self.make.new(FACE_LENGTH), None),
            ("a2", self.like(self.ben), "Ben"),
            # nobody sees their face
            ("later", None, None),
        )
        self.come("later", 500)

        for id, face, who in people:
            with self.subTest(id=id):
                Event.update(end_time=None).where(Event.id == id).execute()
                self.announced.clear()
                self.assertEqual(self.see(id, self.like(self.anna), self.red), "Anna")
                self.describe(id, face, self.blue)
                self.assertEqual(self.names().get(id), who)
                self.assertEqual(
                    [changed.name for changed in self.announced],
                    ["Anna", None, *([who] if who else [])],
                )
                [looks] = store.load([id], KIND)
                self.assertEqual(len(looks.faces), 0 if face is None else 1)

        # what somebody has said is certain, but at the moment, that's not who it's about
        self.come("named", end_time=None)
        self.name("named", "Ben")
        self.assertEqual(self.see("named", self.like(self.anna), self.red), "Anna")
        self.assertEqual(self.names()["named"], "Ben")
        self.describe("named", self.like(self.ben), self.blue)
        self.assertEqual(self.names()["named"], "Ben")
        [looks] = store.load(["named"], KIND)
        self.assertTrue(looks.is_certain)
        self.assertEqual(len(looks.faces), 1)

    def test_nobody_learns_from_somebody_else(self) -> None:
        stranger = self.make.new(FACE_LENGTH)
        self.come("now", end_time=None)
        self.see("now", self.anna, self.red)
        self.assertEqual(self.names(), {})
        # in the history, which only shows the picture that was saved
        self.name("now", "Anna")
        self.assertEqual(self.see("now", None, self.red), "Anna")
        # they passed each other, and the wrong one is followed from then on
        self.assertIsNone(self.see("now", stranger, self.blue))
        self.assertEqual(self.names(), {"now": "Anna"})

        # until it's certain who that was, nobody learns from anybody
        [looks] = store.load(["now"], KIND)
        self.assertEqual((len(looks.faces), looks.person), (1, None))
        self.describe("x", self.like(stranger), self.blue)
        self.describe("a2", self.like(self.anna), self.red)
        self.assertEqual(self.names(), {"now": "Anna"})
        self.describe("now", None, self.like(self.red))
        self.assertEqual(self.names(), {"now": "Anna", "a2": "Anna"})

    def test_named_while_others_were_followed(self) -> None:
        """The saved picture shows Anna, but only the stranger came close."""
        stranger = self.make.new(FACE_LENGTH)
        self.come("now", end_time=None)
        self.see("now", stranger, self.blue)
        self.name("now", "Anna")
        self.describe("now", self.anna, self.red)
        [looks] = store.load(["now"], KIND)
        self.assertEqual((len(looks.faces), looks.is_certain), (1, True))
        self.describe("x", self.like(stranger))
        self.describe("a1", self.like(self.anna))
        self.assertEqual(self.names(), {"now": "Anna", "a1": "Anna"})

    def test_somebody_changes_their_mind(self) -> None:
        self.name("a1", "Anna")
        self.describe("a1", self.anna)
        self.name("a1", None)
        self.describe("a2", self.like(self.anna, 0.9))
        self.assertEqual(self.names(), {})
        self.name("a1", "Anna")
        self.assertEqual(self.names(), {"a1": "Anna", "a2": "Anna"})

    def test_who_is_not_there(self) -> None:
        self.come("car", end_time=None, label="car")
        self.come("just-left", start=time.time() - 14)

        for id in ("a1", "car", "new"):
            with self.subTest(id=id), self.assertRaises(NotThere):
                self.see(id, self.anna)

        self.assertEqual(Appearance.select().count(), 0)
        self.assertIsNone(self.see("just-left", self.anna))
        self.assertEqual(Appearance.select().count(), 1)
        self.config.people.enabled = False

        with self.assertRaises(NotThere):
            self.see("just-left", self.anna)

    def test_old_ones_are_cleaned_up(self) -> None:
        self.name("a1", "Anna")
        self.describe("a1", self.anna, self.red)
        # only their clothes are known
        self.name("a2", "Anna")
        self.describe("a2", clothes=self.red)
        # named by itself
        self.describe("b1", self.like(self.anna))
        self.describe("x", self.ben)
        Event.delete().where(Event.id << ["a1", "a2", "b1"]).execute()
        store.clean_up(KIND)

        self.assertEqual({row.event for row in Appearance.select()}, {"a1", "x"})
        [looks] = store.load(["a1"], KIND)
        self.assertIsNone(looks.clothes)
        # she's still recognized
        self.come("later", 600)
        self.describe("later", self.like(self.anna))
        self.assertEqual(self.names()["later"], "Anna")

        # only the latest ones of many
        with patch.object(store, "MAX_KEPT", 2):
            for i in range(4):
                self.come(f"more{i}", 700 + i)
                self.name(f"more{i}", "Anna")
                self.describe(f"more{i}", self.like(self.anna))

            Event.delete().where(Event.id.startswith("more")).execute()
            store.clean_up(KIND)
            self.assertEqual(
                {row.event for row in Appearance.select()},
                {"more2", "more3", "x", "later"},
            )

        # numbers of a former model are of no use
        store.clean_up("new")
        self.assertEqual({row.event for row in Appearance.select()}, {"x", "later"})

    def test_numbers_do_not_change_when_they_are_stored(self) -> None:
        self.describe("a1", self.anna, self.red)
        [looks] = store.load(["a1"], KIND)
        self.assertGreater(float(looks.faces[0] @ self.anna), 0.9999)
        np.testing.assert_allclose(looks.places, [SOMEWHERE], atol=1e-4)
        np.testing.assert_allclose(looks.quality, [0.75], atol=0.001)
        np.testing.assert_allclose(looks.detail, [0.3], atol=0.001)
        self.assertGreater(float(looks.clothes @ self.red), 0.9999)


class TestStrangers(PeopleTest):
    """Somebody may want to know when somebody comes who has no name."""

    def setUp(self) -> None:
        super().setUp()
        self.carl = self.make.new(FACE_LENGTH)
        self.come("home", -500)
        self.name("home", "Anna")
        self.describe("home", self.anna, self.red)

    def blurred(self, face) -> recognizer.Description:
        """A picture in which hardly anybody could be recognized."""
        face = recognizer.matching.Face(face * 9, 60.0, 0.3, SOMEWHERE)
        return recognizer.Description(self.blue, face)

    def test_tells_as_soon_as_it_is_certain(self) -> None:
        self.come("visit", end_time=None)
        self.recognizer.note_seen(self.config, "visit", [self.blurred(self.ben)])
        self.see("visit", clothes=self.blue)
        self.assertEqual(self.strangers, [])

        for _ in range(3):
            self.see("visit", self.ben, self.blue)

        self.assertEqual(self.strangers, [("visit", True)])
        # the recordings show the same
        Event.update(end_time=self.now - 60).where(Event.id == "visit").execute()
        self.describe("visit", self.ben, self.blue)
        self.assertEqual(self.strangers, [("visit", True)])

    def test_nobody_with_a_name_is_one(self) -> None:
        likely = self.make.like(self.anna, 0.35)

        for id, face, clothes in (
            ("anna", self.anna, self.make.new(CLOTHES_LENGTH)),
            # somebody should be asked
            ("maybe", likely, self.blue),
            # the same clothes on the same day, although she has changed since then
            ("dressed", self.ben, self.make.like(self.red, 0.7)),
            ("behind", None, self.blue),
        ):
            with self.subTest(id):
                self.come(id)
                self.describe(id, face, clothes)
                self.assertEqual(self.strangers, [])
                self.assertEqual(self.recognizer.find_strangers([id]), set())

    def test_takes_it_back(self) -> None:
        self.come("visit", end_time=None)
        self.see("visit", self.ben, self.blue)
        self.see("visit", self.anna, self.blue)
        self.assertEqual(self.strangers, [("visit", True), ("visit", False)])

    def test_somebody_has_to_have_a_name(self) -> None:
        """Otherwise, everybody would be a stranger."""
        self.name("home", None)
        self.come("visit")
        self.describe("visit", self.ben, self.blue)
        self.assertEqual(self.strangers, [])
        self.assertEqual(self.recognizer.find_strangers(["visit"]), set())

    def test_who_came_long_ago_is_no_news(self) -> None:
        """Somebody gets the first name, and everybody is compared with them."""
        self.name("home", None)

        for i in range(3):
            self.come(f"visit{i}", i)
            self.describe(f"visit{i}", self.ben, self.blue)

        self.name("home", "Anna")
        self.assertEqual(self.strangers, [])
        self.assertEqual(len(self.recognizer.find_strangers(["visit0", "visit1"])), 2)

    def test_looks_back(self) -> None:
        for id, face, clothes in (
            ("ben", self.ben, self.blue),
            ("carl", self.carl, self.make.new(CLOTHES_LENGTH)),
            ("anna", self.anna, self.red),
        ):
            self.come(id)
            self.describe(id, face, clothes)

        ids = ["ben", "carl", "anna", "home", "never seen"]
        self.assertEqual(self.recognizer.find_strangers(ids), {"ben", "carl"})

        with patch.object(recognizer, "MAX_GROUPED", 1):
            self.assertEqual(self.recognizer.find_strangers(ids), {"ben", "carl"})

        # by now, one of them has a name
        self.name("ben", "Ben")
        self.assertEqual(self.recognizer.find_strangers(ids), {"carl"})

        with patch.object(recognizer, "get_people_models", lambda: None):
            self.assertEqual(self.recognizer.find_strangers(ids), set())

    def test_does_not_remember_everybody(self) -> None:
        with patch.object(recognizer, "MAX_STRANGERS", 2):
            for i in range(4):
                self.come(f"visit{i}", i)
                self.describe(f"visit{i}", self.ben, self.blue)

        self.assertEqual(list(self.recognizer.strangers), ["visit2", "visit3"])
        self.assertEqual(len(self.strangers), 4)

    def test_tells_who_sends_messages(self) -> None:
        updater = Mock()
        people_api.announce_stranger("visit", True, updater)
        updater.publish.assert_called_once_with(("visit", True), "stranger")


class TestLiveView(PeopleTest):
    """Somebody is tapped to tell their name, while others walk past them."""

    def setUp(self) -> None:
        super().setUp()
        self.come("now", 600, end_time=None)

        for i, id in enumerate(("anna-later", "ben-later")):
            self.come(id, 100 * i)

        self.describe("anna-later", self.make.like(self.anna, 0.75))
        self.describe("ben-later", self.make.like(self.ben, 0.75))

    def load(self) -> tuple[store.Looks | None, list[store.Looks]]:
        """Get what's known about whoever is in the saved picture, and who was tapped."""
        own = store.load(["now"], KIND)
        return (own[0] if own else None), store.load_tapped("now", KIND)

    def test_they_are_in_the_saved_picture(self) -> None:
        self.see("now", None, self.red)
        self.tap("now", "Anna", self.anna, self.red)
        # everybody else gets it at once
        self.assertEqual(self.names(), {"now": "Anna", "anna-later": "Anna"})
        own, (tapped,) = self.load()
        self.assertEqual((own.person, own.is_certain), (None, False))
        self.assertEqual((len(tapped.faces), tapped.is_certain), (1, True))
        # those aren't more people
        self.assertEqual(self.recognizer.describe(self.config)["done"], 2)

        # there's only a small picture of them from behind
        self.describe("now", None, self.make.like(self.red, 0.4))
        own, tapped = self.load()
        self.assertEqual((len(own.faces), own.is_certain), (1, True))
        self.assertEqual(tapped, [])
        self.assertEqual(self.names(), {"now": "Anna", "anna-later": "Anna"})

    def test_somebody_else_is_in_the_saved_picture(self) -> None:
        self.photograph("now")
        self.tap("now", "Anna", self.anna, self.red)
        self.assertEqual(KnownName.get(KnownName.name == "Anna").picture_of, "now")
        self.announced.clear()
        self.describe("now", self.ben, self.blue)

        # in the history, that would be a wrong name
        self.assertEqual(self.names(), {"anna-later": "Anna"})
        [changed] = self.announced
        self.assertEqual((changed.event.id, changed.name), ("now", None))
        self.assertIsNone(KnownName.get(KnownName.name == "Anna").picture_of)
        own, (tapped,) = self.load()
        self.assertEqual((own.person, len(own.faces)), (None, 1))
        self.assertEqual(len(tapped.faces), 1)

        # and they get their own
        self.name("ben-later", "Ben")
        self.assertEqual(self.names()["now"], "Ben")

        # Anna is still known when all of that is gone
        self.come("again", 700)
        Event.delete().where(Event.id << ["now", "anna-later"]).execute()
        store.clean_up(KIND)
        self.describe("again", self.make.like(self.anna, 0.75))
        self.assertEqual(self.names()["again"], "Anna")

    def test_they_may_be_in_the_saved_picture(self) -> None:
        self.tap("now", "Anna", self.anna, self.red)
        self.describe("now", self.ben, self.make.like(self.red, 0.28))
        # it probably is Anna, but that's not enough to learn from it
        self.assertEqual(self.names(), {"now": "Anna", "anna-later": "Anna"})
        own, (tapped,) = self.load()
        self.assertEqual((own.person, own.is_certain), (None, False))
        self.assertEqual(len(tapped.faces), 1)

    def test_somebody_else_was_seen_there_as_well(self) -> None:
        """His clothes are a bit like hers, so it takes more to tell them apart."""
        self.tap("now", "Anna", self.anna, self.red)
        coat = self.make.like(self.red, 0.28)
        # the tracked object has gone over to him
        self.assertIsNone(self.see("now", None, coat))
        self.assertEqual(self.names(), {"now": "Anna", "anna-later": "Anna"})
        self.describe("now", None, self.make.mix(coat, self.blue, 0.9))
        self.assertEqual(self.names(), {"anna-later": "Anna"})
        own, (tapped,) = self.load()
        self.assertEqual((own.person, own.is_certain), (None, False))
        self.assertEqual(len(tapped.faces), 1)

    def test_whoever_was_tapped_was_seen_once_more(self) -> None:
        """The device had lost her, so it had to ask who that is."""
        self.tap("now", "Anna", self.anna, self.red)
        from_behind = self.make.like(self.red, 0.5)
        self.assertEqual(self.see("now", None, from_behind), "Anna")
        # in the saved picture, she looks even more different
        shown = self.make.mix(from_behind, -self.red, 0.97)
        self.assertAlmostEqual(float(shown @ self.red), 0.27, places=2)
        self.describe("now", None, shown)
        self.assertEqual(self.names(), {"now": "Anna", "anna-later": "Anna"})

    def test_nothing_is_left_to_look_at(self) -> None:
        self.tap("now", "Anna", self.anna, self.red)
        Event.update(end_time=self.now - 60).where(Event.id == "now").execute()
        self.assertIsNone(self.recognizer.lend(self.config))
        self.assertEqual(self.names()["now"], "Anna")
        own, tapped = self.load()
        self.assertEqual((own.is_certain, own.stage), (False, Stage.EVERYTHING))
        self.assertEqual(len(tapped), 1)

    def test_a_typo_is_corrected_later(self) -> None:
        self.tap("now", "Ana", self.anna, self.red)
        # tapped once more
        self.tap("now", "Anne", self.anna, self.red, former="Ana")
        self.assertEqual(self.names(), {"now": "Anne", "anna-later": "Anne"})
        self.assertEqual(len(self.load()[1]), 1)
        # or in the history
        self.name("now", "Anna")
        self.describe("now", None, self.red)
        self.assertEqual(self.names(), {"now": "Anna", "anna-later": "Anna"})
        own, tapped = self.load()
        self.assertEqual((len(own.faces), own.is_certain), (1, True))
        self.assertEqual(tapped, [])

    def test_a_wrong_name_is_taken_away(self) -> None:
        self.come("anna", 200)
        self.name("anna", "Anna")
        self.describe("anna", self.anna)
        stranger = self.make.like(self.anna, 0.65)
        self.come("stranger-later", 300)
        self.describe("stranger-later", stranger)
        self.assertEqual(self.see("now", stranger, self.red), "Anna")
        self.assertEqual(self.names()["stranger-later"], "Anna")

        self.tap("now", "", stranger, self.red, former="Anna")
        right = {"anna": "Anna", "anna-later": "Anna"}
        self.assertEqual(self.names(), right)
        self.assertIsNone(self.see("now", self.make.like(stranger, 0.9), self.red))
        self.describe("now", stranger, self.red)
        self.assertEqual(self.names(), right)
        own, tapped = self.load()
        self.assertEqual((len(own.ruled_out), tapped), (1, []))

        # the same as somebody else who's tapped for that
        self.name("now", "Kim")
        self.assertEqual(self.names(), {**right, "now": "Kim", "stranger-later": "Kim"})

    def test_the_name_of_somebody_else_is_taken_away(self) -> None:
        """Anna is recognized, but her box has gone over to somebody else by now."""
        self.name("anna-later", "Anna")
        self.assertEqual(self.see("now", self.anna, self.red), "Anna")
        self.tap("now", "", self.ben, self.blue, former="Anna")
        self.assertNotIn("now", self.names())
        # and the saved picture shows her
        self.describe("now", self.make.like(self.anna, 0.8), self.red)
        self.assertEqual(self.names()["now"], "Anna")
        own, (tapped,) = self.load()
        self.assertEqual(own.ruled_out, frozenset())
        self.assertEqual(len(tapped.ruled_out), 1)

    def test_a_name_is_taken_away_and_given_again(self) -> None:
        self.tap("now", "Anna", self.anna, self.red)
        self.tap("now", "", self.anna, self.red, former="Anna")
        self.assertEqual(self.names(), {})
        self.tap("now", "Anna", self.anna, self.red)
        self.assertEqual(self.names(), {"now": "Anna", "anna-later": "Anna"})
        _, (tapped,) = self.load()
        self.assertEqual(tapped.ruled_out, frozenset())

        for id in ("now", "anna-later"):
            self.describe(id, self.make.like(self.anna, 0.8), self.red)

        self.assertEqual(self.names(), {"now": "Anna", "anna-later": "Anna"})

    def test_two_are_tapped_one_after_the_other(self) -> None:
        self.tap("now", "Anna", self.anna, self.red)
        self.tap("now", "Ben", self.ben, self.blue)
        everybody = {"now": "Ben", "anna-later": "Anna", "ben-later": "Ben"}
        self.assertEqual(self.names(), everybody)
        green = self.make.new(CLOTHES_LENGTH)

        # the next pictures only show clothes
        for clothes, who in ((self.red, "Anna"), (self.blue, "Ben"), (green, None)):
            self.assertEqual(self.see("now", None, clothes), who)

        self.assertEqual(self.names(), everybody)
        self.describe("now", None, self.red)
        self.assertEqual(self.names(), {**everybody, "now": "Anna"})
        self.assertEqual(Event.get(Event.id == "now").data["sub_label_score"], 1)
        own, (tapped,) = self.load()
        self.assertEqual((own.is_certain, len(own.faces)), (True, 1))
        self.assertGreater(float(tapped.clothes @ self.blue), 0.9999)

    def test_tapped_after_that_was_named_in_the_history(self) -> None:
        """Who's in the saved picture has nothing to do with whoever is there now."""
        self.see("now", None, self.red)
        self.name("now", "Anna")
        self.tap("now", "Ben", self.ben, self.blue)
        self.name("now", "Anna")
        self.describe("now", self.make.like(self.anna, 0.8), self.red)
        self.assertEqual(
            self.names(), {"now": "Anna", "anna-later": "Anna", "ben-later": "Ben"}
        )

        # tapped by mistake, as somebody says who sees the picture
        self.come("other", 800, end_time=None)
        self.tap("other", "Kim", self.make.new(FACE_LENGTH), self.blue)
        self.name("other", None)
        self.describe("other", None, self.blue)
        self.assertNotIn("other", self.names())
        self.assertEqual(store.load_tapped("other", KIND), [])

    def test_it_took_a_while_to_enter_the_name(self) -> None:
        self.name("ben-later", "Ben")
        now = time.time()

        def leave(ago: float) -> None:
            Event.update(end_time=now - ago).where(Event.id == "now").execute()

        leave(100)
        self.describe("now", self.ben, self.blue)
        self.assertEqual(self.names()["now"], "Ben")
        self.tap("now", "Anna", self.anna, self.red, former="Ben")
        self.assertEqual(
            self.names(), {"now": "Ben", "anna-later": "Anna", "ben-later": "Ben"}
        )

        leave(700)

        with self.assertRaises(NotThere):
            self.tap("now", "Anna", self.anna, self.red)

    def test_somebody_is_followed(self) -> None:
        """The server has lost them for a moment, but the device hasn't."""
        self.come("again", 610, end_time=None)
        self.tap("now", "Anna", self.anna, self.red)
        self.follow("again", "Anna", self.ben, self.red)
        right = {"now": "Anna", "anna-later": "Anna"}
        # that's only certain once it's known who's in the saved picture, and nobody
        # learns from their face
        self.assertEqual(self.names(), right)
        self.describe("ben-later", self.ben)
        self.assertEqual(self.names(), right)

        self.describe("again", None, self.make.like(self.red, 0.4))
        self.assertEqual(self.names(), {**right, "again": "Anna"})
        self.assertEqual(Event.get(Event.id == "again").data["sub_label_score"], 0.9)
        [own] = store.load(["again"], KIND)
        self.assertEqual((len(own.faces), own.is_certain), (1, False))
        self.assertEqual(store.load_tapped("again", KIND), [])
        self.describe("ben-later", self.ben)
        self.assertNotIn("ben-later", self.names())

    def test_somebody_else_is_there_after_they_were_followed(self) -> None:
        self.come("again", 610, end_time=None)
        self.tap("now", "Anna", None, self.red)
        self.follow("again", "Anna", None, self.red)
        self.describe("again", None, self.blue)
        self.assertEqual(self.names(), {"now": "Anna"})

    def test_nobody_has_no_name_by_mistake(self) -> None:
        """Somebody has only said who it isn't, but that doesn't make it certain."""
        self.come("again", 610, end_time=None)
        self.tap("now", "Anna", None, self.red)
        self.name("ben-later", "Ben")
        self.tap("again", "", None, self.red, former="Ben")
        self.follow("again", "Anna", None, self.red)
        self.assertNotIn("again", self.names())
        self.describe("again", None, self.red)
        self.assertEqual(self.names()["again"], "Anna")

    def test_a_name_from_the_history_counts_more(self) -> None:
        self.tap("now", "Anna", None, self.red)

        for id, name in (("again", "Anna"), ("other", "Ben")):
            with self.subTest(name=name):
                self.come(id, 610, end_time=None)
                self.follow(id, "Anna", None, self.red)
                self.name(id, name)
                self.describe(id, None, self.red)
                self.assertEqual(self.names()[id], name)
                self.assertTrue(store.load([id], KIND)[0].is_certain)

    def test_a_typo_is_corrected_after_they_were_followed(self) -> None:
        for i, (name, score) in enumerate((("Anna", 1), ("", None))):
            with self.subTest(name=name):
                first, second = f"first{i}", f"second{i}"
                self.come(first, 600, end_time=None)
                self.come(second, 610, end_time=None)
                self.tap(first, "Ana", None, self.red)
                self.follow(second, "Ana", None, self.red)
                self.tap(second, name, None, self.red, former="Ana")
                self.follow(first, name, None, self.red, former="Ana")
                # everywhere at once
                expected = {first: name, second: name} if name else {}
                self.assertEqual(self.names(), expected)
                data = Event.get(Event.id == first).data
                self.assertEqual(data.get("sub_label_score"), score)

                for id in (first, second):
                    self.describe(id, None, self.red)
                    self.assertEqual(store.load([id], KIND)[0].is_certain, bool(name))

                self.assertEqual(self.names(), expected)
                changes.rename("people", "Anna", None)

    def test_two_names_are_the_same_person(self) -> None:
        self.come("again", 610, end_time=None)
        self.tap("now", "Anna", None, self.red)
        self.follow("again", "Anna", None, self.red)
        self.name("ben-later", "Annabel")
        changes.rename("people", "Anna", "Annabel")
        self.assertEqual(self.names(), {"now": "Annabel", "ben-later": "Annabel"})

        for id, is_certain in (("now", True), ("again", False)):
            [looks] = store.load_tapped(id, KIND)
            self.assertEqual(looks.is_certain, is_certain)

    def test_nobody_is_called_that(self) -> None:
        with self.assertRaises(NotThere):
            self.recognizer.note_tapped(
                self.config, "now", [self.looks(self.anna)], "Anna", None
            )

        # nobody knows them, and nobody has said who they aren't
        self.tap("now", "", self.anna, self.red, former="Nobody")
        self.assertEqual(self.load(), (None, []))

    def test_another_name_for_somebody(self) -> None:
        self.tap("now", "Anna", self.anna, self.red)
        changes.rename("people", "Anna", "Annabel")
        self.tap("now", "Annabel", self.anna, self.red)
        self.assertEqual(len(self.load()[1]), 1)
        changes.rename("people", "Annabel", None)
        self.assertEqual(self.names(), {})
        self.describe("now", None, self.red)
        own, tapped = self.load()
        self.assertEqual((own.person, tapped), (None, []))

    def test_they_go_with_their_tracked_object(self) -> None:
        self.come("anna", 200)
        self.name("anna", "Anna")
        self.tap("now", "", self.ben, self.blue, former="Anna")
        self.come("other", 800, end_time=None)
        self.tap("other", "Kim", None, self.red)
        store.clean_up(KIND)
        ids = {row.event for row in Appearance.select()}
        self.assertEqual(len(ids - {"now", "anna-later", "ben-later", "other"}), 2)

        Event.delete().where(Event.id << ["now", "other"]).execute()
        store.clean_up(KIND)
        self.assertEqual(
            {row.event for row in Appearance.select()}, {"anna-later", "ben-later"}
        )


class TestApi(PeopleTest):
    def call(self, method: str, path: str, headers=None, **options):
        app = self.create_app()
        app.frigate_config = self.config
        app.recognizer = self.recognizer
        app.event_metadata_updater = self.publisher

        with AuthTestClient(app) as client:
            return client.request(method, path, headers=headers or {}, **options)

    def next(self, page: str = "page", codecs=ALL):
        response = self.call(
            "POST", "/people/next", json={"page": page, "codecs": list(codecs)}
        )

        if response.status_code == 204:
            return response.headers["x-reason"]

        self.assertEqual(response.status_code, 200, response.text)
        length = struct.unpack("<I", response.content[:4])[0]
        return json.loads(response.content[4 : 4 + length])

    @staticmethod
    def encode(numbers: np.ndarray) -> str:
        return base64.b64encode(numbers.astype("<f4").tobytes()).decode()

    def report(self, id: str, *pictures, page: str = "page", models: str = KIND):
        return self.call(
            "POST",
            f"/people/{id}/description",
            json={"page": page, "models": models, "pictures": list(pictures)},
        )

    def face(self, numbers: np.ndarray, **fields) -> dict:
        numbers = self.encode(numbers * 11)
        box = [0.4, 0.1, 0.45, 0.2]
        face = {"numbers": numbers, "width": 50, "detail": 0.3, "box": box, **fields}
        return {"box": [0.35, 0.1, 0.5, 0.9], "face": face}

    def test_from_the_picture_to_the_name(self) -> None:
        for i, id in enumerate(("a1", "a2")):
            self.come(id, 100 * i)
            self.film(id, self.start + 100 * i)

        self.name("a1", "Anna")
        state = self.call("GET", "/people").json()
        self.assertEqual((state["done"], state["waiting"]), (0, 1))
        self.assertTrue(state["enabled"] and state["available"])

        first = self.next()
        self.assertEqual(self.call("GET", "/people").json()["active"], ["page"])
        answer = self.report(
            first["id"],
            self.face(self.anna),
            None,
            {"clothes": self.encode(self.red)},
        )
        self.assertEqual(answer.status_code, 200, answer.text)

        second = self.next()
        self.assertNotEqual(first["id"], second["id"])
        self.report(second["id"], self.face(self.make.like(self.anna, 0.7)))
        self.assertEqual(self.names(), {"a1": "Anna", "a2": "Anna"})
        self.assertEqual(self.next(), "done")

        # somebody else has done it already
        self.assertEqual(self.report(second["id"], None).status_code, 404)

    def test_tells_who_is_at_work(self) -> None:
        for i in range(4):
            self.come(f"person{i}", 100 * i)
            self.film(f"person{i}", self.start + 100 * i)

        def active() -> list[str]:
            return self.call("GET", "/people").json()["active"]

        self.assertEqual(active(), [])
        packages = {page: self.next(page) for page in ("phone", "tablet", "desk")}
        self.assertEqual(active(), ["desk", "phone", "tablet"])

        # one was closed, so somebody else gets whom it had
        self.call("POST", "/people/leave", json={"page": "phone"})
        self.assertEqual(active(), ["desk", "tablet"])
        answer = self.report(packages["phone"]["id"], None, page="phone")
        self.assertEqual(answer.status_code, 404)
        self.assertEqual(len(self.recognizer.desk.jobs), 2)

        # one takes a break before it asks for the next one, and one has a lot to do
        self.report(packages["desk"]["id"], None, page="desk")
        self.assertEqual(active(), ["desk", "tablet"])
        now = time.time()

        with patch.object(recognizer.time, "time", lambda: now + 20):
            self.assertEqual(active(), ["tablet"])

        # and that one hasn't said goodbye
        with patch.object(recognizer.time, "time", lambda: now + 400):
            self.assertEqual(active(), [])
            self.next("desk")
            self.assertEqual(set(self.recognizer.desk.helpers), {"desk"})

    def test_whoever_finds_nobody_is_not_at_work(self) -> None:
        self.come("person")
        self.film("person", self.start)
        self.report(self.next()["id"], {})
        self.assertEqual(self.next(), "done")
        self.assertEqual(self.call("GET", "/people").json()["active"], [])

    def test_nobody_is_at_modal_while_a_device_gets_somebody(self) -> None:
        self.come("person")
        self.film("person", self.start)
        states = []

        def pack(*args):
            states.append(self.recognizer.describe(self.config))
            # nor does anybody else get the same one meanwhile
            self.assertIsNone(self.recognizer.lend(self.config))
            return pack_somebody(*args)

        with patch.object(recognizer, "pack_somebody", pack):
            self.next()

        self.assertEqual([state["lent"] for state in states], [0])
        self.assertEqual(self.recognizer.desk.reserved, set())

    def test_somebody_is_seen_live(self) -> None:
        self.come("a1")
        self.name("a1", "Anna")
        self.describe("a1", self.anna)
        self.come("now", end_time=None)
        looks = {"clothes": self.encode(self.red), **self.face(self.anna)}

        def see(id: str, *pictures, models: str = KIND):
            body = {"models": models, "pictures": list(pictures)}
            return self.call("POST", f"/people/seen/{id}", json=body)

        response = see("now", looks)
        self.assertEqual(response.json(), {"success": True, "name": "Anna"})
        self.assertEqual(self.names(), {"a1": "Anna", "now": "Anna"})
        self.assertEqual(see("not-saved-yet", looks).status_code, 404)
        self.assertEqual(see("now", looks, models="former").status_code, 409)
        self.assertEqual(see("now").status_code, 422)
        self.assertEqual(see("now", None).status_code, 422)

    def test_somebody_is_tapped_live(self) -> None:
        self.come("now", end_time=None)
        self.come("later", 100)
        self.describe("later", self.make.like(self.anna, 0.8))
        pictures = [{"clothes": self.encode(self.red), **self.face(self.anna)}]

        def tap(name: str, former_name: str | None = None):
            body = {"models": KIND, "pictures": pictures, "name": name}
            body["former_name"] = former_name
            return self.call("POST", "/people/seen/now", json=body)

        # first, they get the name
        self.assertEqual(tap("Anna").status_code, 404)
        self.call("POST", "/names", json={"ids": ["now"], "name": " Anna "})
        self.assertEqual(tap(" Anna ").json(), {"success": True, "name": "Anna"})
        self.assertEqual(self.names(), {"now": "Anna", "later": "Anna"})

        self.call("POST", "/names", json={"ids": ["now"], "name": ""})
        self.assertEqual(tap("", "Anna").json(), {"success": True, "name": None})
        self.assertEqual(self.names(), {})
        self.assertEqual(tap("x" * 101).status_code, 422)

        # the same person is another tracked object by now
        self.call("POST", "/names", json={"ids": ["later"], "name": "Ben"})
        self.come("again", end_time=None)
        body = {
            "models": KIND,
            "pictures": pictures,
            "name": "Ben",
            "is_followed": True,
        }
        answer = self.call("POST", "/people/seen/again", json=body)
        self.assertEqual(answer.json(), {"success": True, "name": "Ben"})
        self.assertEqual(self.names(), {"later": "Ben"})
        [looks] = store.load_tapped("again", KIND)
        self.assertFalse(looks.is_certain)

    def test_somebody_walks_past_a_poster_live(self) -> None:
        self.come("a1")
        self.name("a1", "Anna")
        # that's the face on it, and she has her back to the camera
        poster = self.make.new(FACE_LENGTH)
        self.describe("a1", poster)
        self.come("now", end_time=None)

        for left in (0.3, 0.42):
            looks = {**self.face(poster), "box": [left, 0.1, left + 0.15, 0.9]}
            body = {"models": KIND, "pictures": [looks]}
            answer = self.call("POST", "/people/seen/now", json=body).json()
            self.assertEqual(answer, {"success": True, "name": None})

        (looks,) = store.load(["now"], KIND)
        self.assertEqual(len(looks.faces), 0)

    def test_two_devices_share_the_work(self) -> None:
        for i in range(3):
            self.come(f"p{i}", 100 * i)
            self.photograph(f"p{i}")

        one, two = self.next("one"), self.next("two")
        self.assertNotEqual(one["id"], two["id"])
        self.assertEqual(self.report(two["id"], None, page="one").status_code, 404)
        # one asks again, as its page was loaded anew
        again = self.next("one")
        self.assertEqual(self.report(one["id"], None, page="one").status_code, 404)
        self.assertEqual(self.report(again["id"], {}, page="one").status_code, 200)
        self.assertEqual(self.report(two["id"], {}, page="two").status_code, 200)
        self.assertIsInstance(self.next("one"), dict)
        self.assertEqual(self.next("two"), "done")

        # one has left without a word
        with patch.object(time, "time", lambda now=time.time: now() + 1000):
            self.assertIsInstance(self.next("two"), dict)

    def test_a_device_with_former_models(self) -> None:
        self.come("a")
        self.photograph("a")
        job = self.next()
        self.assertEqual(self.report(job["id"], {}, models="old").status_code, 404)

    def test_refuses_what_makes_no_sense(self) -> None:
        self.come("a")
        self.photograph("a")
        id = self.next()["id"]
        numbers = self.anna.copy()
        numbers[3] = np.nan

        for bad in (
            {"clothes": "?"},
            {"clothes": self.encode(self.anna)},
            {"clothes": self.encode(np.zeros(CLOTHES_LENGTH))},
            self.face(numbers),
            self.face(self.red),
            self.face(self.anna, detail=None),
            self.face(self.anna, detail=-0.1),
            self.face(self.anna, box=None),
            self.face(self.anna, box=[0.4, 0.1, 1.1, 0.2]),
            {**self.face(self.anna), "box": None},
            {**self.face(self.anna), "box": [0.4, 0.1, 0.5]},
        ):
            self.assertEqual(self.report(id, bad).status_code, 422, bad)

        self.assertEqual(self.report(id, *[{}] * 21).status_code, 422)
        self.assertEqual(self.report(id, {}).status_code, 200)

    def test_when_it_is_off(self) -> None:
        self.config = self.make_config()
        self.come("a")
        self.photograph("a")
        self.assertEqual(self.next(), "off")
        self.assertFalse(self.call("GET", "/people").json()["enabled"])
        self.assertIsNone(self.recognizer.lend(self.config))
        self.assertEqual(self.call("GET", "/people/guesses?ids=a").json(), {})
        self.assertEqual(self.call("GET", "/people/groups").json(), [])

    def test_answers_and_corrections(self) -> None:
        for i, id in enumerate(("a1", "a2", "x", "y")):
            self.come(id, 100 * i)

        self.name("a1", "Anna")
        self.describe("a1", self.anna)
        self.describe("a2", self.make.like(self.anna, 0.42))
        self.describe("x", self.ben)
        self.describe("y", self.make.like(self.ben, 0.9))
        guesses = self.call("GET", "/people/guesses?ids=a1,a2,x,,nobody").json()
        self.assertEqual(guesses.keys(), {"a2"})
        self.assertEqual(guesses["a2"]["name"], "Anna")
        anna, others = self.call("GET", "/people/groups").json()
        self.assertEqual((anna["name"], anna["by"]), ("Anna", ["face"]))
        self.assertEqual((others["name"], others["by"]), (None, []))
        self.assertEqual([one["id"] for one in anna["sightings"]], ["a2"])
        self.assertEqual({one["id"] for one in others["sightings"]}, {"x", "y"})
        # that's all it takes to show them
        self.assertEqual(
            anna["sightings"][0],
            {
                "id": "a2",
                "label": "person",
                "camera": "front",
                "start_time": self.start + 100,
                "end_time": self.start + 109,
                "has_clip": True,
                "has_snapshot": True,
            },
        )
        known = {"Anna": {"faces": 1, "sightings": 1}}
        self.assertEqual(self.call("GET", "/people/known").json(), known)

        def ask(path: str, **body) -> list[str | None]:
            response = self.call("POST", path, json=body)
            self.assertEqual(response.status_code, 200)
            groups = self.call("GET", "/people/groups").json()
            return [group["name"] for group in groups]

        self.assertEqual(ask("/people/not", ids=["a2"], name="Anna"), [None])
        self.assertEqual(self.call("GET", "/people/guesses?ids=a2").json(), {})
        self.assertEqual(
            ask("/people/not", ids=["a2"], name="Anna", is_undo=True), ["Anna", None]
        )
        self.assertEqual(ask("/people/ignore", ids=["x"]), ["Anna"])
        self.assertEqual(ask("/people/ignore", ids=["x"], is_undo=True), ["Anna", None])

        # it was a mistake, which nobody should learn from
        self.assertEqual(ask("/names", ids=["y"], name="Bon"), ["Anna"])
        self.assertEqual(self.names(), {"a1": "Anna", "x": "Bon", "y": "Bon"})
        self.assertEqual(
            ask("/names", ids=["y"], name="", is_undo=True), ["Anna", None]
        )
        self.assertEqual([row.name for row in KnownName.select()], ["Anna"])

        self.assertEqual(self.call("DELETE", "/people").status_code, 200)
        self.assertEqual(Appearance.select().count(), 0)
        # names stay
        self.assertEqual(self.names(), {"a1": "Anna"})

    def test_taking_back_that_names_are_right(self) -> None:
        """Somebody has said that about all of them, although one is somebody else."""
        for i, id in enumerate(("a1", "a2", "b1", "b2")):
            self.come(id, 100 * i)

        def give(ids: list[str], name: str, **more) -> None:
            body = {"ids": ids, "name": name, **more}
            response = self.call("POST", "/names", json=body)
            self.assertEqual(response.status_code, 200)

        def scores() -> dict[str, float]:
            events = Event.select().where(Event.sub_label == "Anna")
            return {event.id: event.data["sub_label_score"] for event in events}

        self.describe("a1", self.anna)
        give(["a1"], "Anna")
        self.describe("a2", self.make.like(self.anna, 0.9))
        # a device has followed the wrong one
        self.describe("b1", self.ben)
        changes.give([Event.get_by_id("b1")], "Anna", 0.9)
        person = KnownName.get(KnownName.name == "Anna").id
        store.set_person(["b1"], person, False)
        self.describe("b2", self.make.like(self.ben, 0.9))
        before = scores()
        self.assertEqual(before.keys(), {"a1", "a2", "b1"})
        self.assertLess(before["a2"], 1)
        known = {"Anna": {"faces": 1, "sightings": 1}}
        self.assertEqual(self.recognizer.get_known(), known)

        # Ben is known by her name now, and gets it all the time
        give(["a2", "b1"], "Anna")
        self.assertEqual(scores().keys(), {"a1", "a2", "b1", "b2"})
        self.assertEqual(self.recognizer.get_known()["Anna"]["faces"], 3)

        those = {id: before[id] for id in ("a2", "b1")}
        give(["a2", "b1"], "Anna", is_undo=True, scores=those)
        self.assertEqual(scores(), before)
        self.assertEqual(self.recognizer.get_known(), known)

        # the same if it was right, and somebody has only changed their mind
        give(["a2"], "Anna")
        give(["b1"], "")
        self.assertEqual(scores().keys(), {"a1", "a2"})
        self.assertEqual(Appearance.get_by_id("b1").ruled_out, [person])
        give(["a2", "b1"], "Anna", is_undo=True, scores=those)
        self.assertEqual(scores(), before)
        self.assertIsNone(Appearance.get_by_id("b1").ruled_out)

    def test_giving_a_name_in_the_web_app(self) -> None:
        for i, id in enumerate(("a1", "a2")):
            self.come(id, 100 * i)
            self.describe(id, self.make.like(self.anna, 0.9))

        response = self.call("POST", "/names", json={"ids": ["a1"], "name": "Anna"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.names(), {"a1": "Anna", "a2": "Anna"})

    def test_only_for_admins(self) -> None:
        viewer = {"remote-user": "guest", "remote-role": "viewer"}

        for method, path in (
            ("GET", "/people"),
            ("GET", "/people/models"),
            ("POST", "/people/next"),
            ("POST", "/people/x/description"),
            ("POST", "/people/seen/x"),
            ("GET", "/people/guesses?ids=a"),
            ("GET", "/people/groups"),
            ("GET", "/people/known"),
            ("POST", "/people/not"),
            ("POST", "/people/ignore"),
            ("DELETE", "/people"),
        ):
            response = self.call(method, path, headers=viewer)
            self.assertEqual(response.status_code, 403, path)

    def test_tells_others_who_it_is(self) -> None:
        self.come("here", end_time=None)
        self.come("gone")
        updater, dispatcher = Mock(), Mock()

        for id, name, score, is_new in (
            ("here", "Anna", 0.9, True),
            ("gone", "Anna", 0.9, True),
            # somebody has just told who others are
            ("gone", "Anna", 0.9, False),
            ("here", None, None, False),
        ):
            event = Event.get(Event.id == id)
            changed = recognizer.Changed(event, name, score, is_new)
            people_api.announce(changed, updater, dispatcher)

        # Only those who are still there are kept track of. Of the others, somebody may
        # want to know that they were there
        self.assertEqual(
            [call.args for call in updater.publish.call_args_list],
            [
                (("here", "Anna", 0.9), "sub_label"),
                ("gone", "late_name"),
                (("here", None, None), "sub_label"),
            ],
        )
        messages = [json.loads(call.args[1]) for call in dispatcher.publish.mock_calls]
        self.assertEqual(
            [message["id"] for message in messages], ["here", "gone", "gone"]
        )
        self.assertEqual(messages[0]["type"], "face")
        self.assertEqual(messages[0]["camera"], "front")
        # others may have been there since
        self.assertAlmostEqual(messages[0]["last_seen"], time.time(), delta=5)
        end_time = Event.get(Event.id == "gone").end_time
        self.assertEqual(messages[1]["last_seen"], end_time)


class TestModels(PeopleTest):
    def test_reads_them_from_the_image(self) -> None:
        from frigate.people import models

        with open(os.path.join(self.directory, "people.json"), "w") as f:
            json.dump(
                {
                    "finder": {"file": "f.onnx"},
                    "face": {"file": "a.onnx", "kind": "sface-1"},
                    "body": {"file": "b.onnx", "kind": "reid-1"},
                    "id": "1234",
                },
                f,
            )

        for folder, kind in ((self.directory, "sface-1+reid-1"), ("/dev/null", None)):
            models.get_people_models.cache_clear()
            self.addCleanup(models.get_people_models.cache_clear)

            with patch.object(models, "BROWSER_MODELS_DIR", folder):
                found = models.get_people_models()

            self.assertEqual(found and found["kind"], kind)

            if found:
                self.assertEqual(found["face"]["file"], "a.onnx?v=1234")


# the ones of the names were run already
del NamesTest
