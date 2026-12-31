"""Tests for recognizing people: who is next, with which pictures, and who gets a name."""

import base64
import json
import os
import struct
import time
from unittest.mock import Mock, patch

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
from frigate.people.recognizer import Recognizer
from frigate.people.store import CLOTHES_LENGTH, FACE_LENGTH, Stage
from frigate.second_look.keyframes import read_video
from frigate.test.http_api.base_http_test import AuthTestClient
from frigate.test.http_api.base_second_look_test import PICTURES, STEP
from frigate.test.http_api.test_http_names import NamesTest
from frigate.test.recordings import make_recording
from frigate.test.test_people_matching import SOMEWHERE, Maker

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
        self.recognizer = Recognizer(self.time_shifts, self.announced.append)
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

    def name(self, id: str, name: str | None) -> None:
        """Tell who somebody is, like in the web app."""
        events = list(Event.select().where(Event.id == id))
        changes.give(events, name)

        if name is not None:
            known.keep(name, events)

        self.recognizer.note_names(self.config, [id])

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
        self.recognizer.save(
            self.config, id, [self.looks(face, clothes)], Stage.EVERYTHING
        )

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

    def test_nobody_is_looked_at_twice(self) -> None:
        self.come("a")
        self.come("b", 100)
        self.assertEqual(self.recognizer.lend(self.config)[0], "b")
        self.assertEqual(self.recognizer.lend(self.config)[0], "a")
        self.assertIsNone(self.recognizer.lend(self.config))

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
            self.recognizer.save(self.config, "broken", [None], Stage.EVERYTHING)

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
    def pack(self, id: str = "a", shift: float = 0, codecs=ALL):
        return pack_somebody(Event.get(Event.id == id), shift, codecs)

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
                id = next(iter(self.recognizer.jobs))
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
        [(changed, name, score)] = self.announced
        self.assertEqual((changed.id, name), ("a2", "Anna"))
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
        self.assertEqual((ben["name"], ben["ids"], ben["by"]), ("Ben", ["x"], ["face"]))
        self.assertEqual(
            (others["name"], sorted(others["ids"])), (None, ["a1", "a2", "a3"])
        )

    def test_a_name_from_elsewhere_stays(self) -> None:
        self.name("a1", "Anna")
        self.describe("a1", self.anna)
        self.come("known", 500, sub_label="Kim", data={"sub_label_score": 0.9})
        self.describe("known", self.like(self.anna))
        self.assertEqual(self.names()["known"], "Kim")

    def test_seen_live_and_later_in_the_recordings(self) -> None:
        self.recognizer.save(
            self.config, "a1", [self.looks(self.anna, self.red)], Stage.NOTHING
        )
        self.film("one", self.start)
        # there may be more to see in the recordings
        self.assertEqual(self.recognizer.lend(self.config)[0], "a1")
        self.recognizer.save(
            self.config, "a1", [self.looks(self.like(self.anna))], Stage.EVERYTHING
        )
        [looks] = store.load(["a1"], KIND)
        self.assertEqual(len(looks.faces), 2)
        self.assertIsNotNone(looks.clothes)

    def see(self, id: str, face, clothes) -> str | None:
        """A device sees somebody live."""
        event = self.recognizer.note_seen(self.config, id, [self.looks(face, clothes)])
        return event and event.sub_label

    def test_who_is_there_right_now(self) -> None:
        self.name("a1", "Anna")
        self.describe("a1", self.anna)
        self.come("now", end_time=None)
        self.assertIsNone(self.see("now", self.like(self.anna, 0.3), self.red))
        self.assertEqual(self.see("now", self.like(self.anna), self.red), "Anna")
        [(changed, name, _)] = self.announced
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

        # what somebody has said is certain
        self.come("named", end_time=None)
        self.name("named", "Ben")
        self.assertEqual(self.see("named", self.like(self.anna), self.red), "Ben")
        self.describe("named", self.like(self.ben), self.blue)
        self.assertEqual(self.names()["named"], "Ben")
        [looks] = store.load(["named"], KIND)
        self.assertTrue(looks.is_certain)
        self.assertEqual(len(looks.faces), 1)

    def test_nobody_learns_from_somebody_else(self) -> None:
        self.come("now", end_time=None)
        self.see("now", self.anna, self.red)
        self.name("now", "Anna")
        # they passed each other, and the wrong one was followed from then on
        stranger = self.make.new(FACE_LENGTH)
        self.assertEqual(self.see("now", stranger, self.blue), "Anna")

        [looks] = store.load(["now"], KIND)
        self.assertEqual(len(looks.faces), 1)
        self.describe("x", self.like(stranger), self.blue)
        self.describe("a2", self.like(self.anna), self.red)
        self.assertEqual(self.names(), {"now": "Anna", "a2": "Anna"})

    def test_who_is_not_there(self) -> None:
        self.come("car", end_time=None, label="car")
        self.come("just-left", start=time.time() - 14)
        self.assertIsNone(self.recognizer.note_seen(self.config, "a1", []))

        for id, is_there in (("a1", 0), ("car", 0), ("new", 0), ("just-left", 1)):
            with self.subTest(id=id):
                event = self.recognizer.note_seen(
                    self.config, id, [self.looks(self.anna)]
                )
                self.assertEqual(event is not None, bool(is_there))

        self.config.people.enabled = False
        self.assertIsNone(
            self.recognizer.note_seen(self.config, "just-left", [self.looks(self.anna)])
        )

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
        groups = self.call("GET", "/people/groups").json()
        self.assertEqual([group["name"] for group in groups], ["Anna", None])

        body = {"ids": ["a2"], "name": "Anna"}
        self.assertEqual(self.call("POST", "/people/not", json=body).status_code, 200)
        self.assertEqual(self.call("GET", "/people/guesses?ids=a2").json(), {})

        self.assertEqual(self.call("DELETE", "/people").status_code, 200)
        self.assertEqual(Appearance.select().count(), 0)
        # names stay
        self.assertEqual(self.names(), {"a1": "Anna"})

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
            ("POST", "/people/not"),
            ("DELETE", "/people"),
        ):
            response = self.call(method, path, headers=viewer)
            self.assertEqual(response.status_code, 403, path)

    def test_tells_others_who_it_is(self) -> None:
        self.come("here", end_time=None)
        self.come("gone")
        updater, dispatcher = Mock(), Mock()

        for id, name, score in (
            ("here", "Anna", 0.9),
            ("gone", "Anna", 0.9),
            ("here", None, None),
        ):
            changed = recognizer.Changed(Event.get(Event.id == id), name, score)
            people_api.announce(changed, updater, dispatcher)

        # only those who are still there are kept track of
        self.assertEqual(
            [call.args[0] for call in updater.publish.call_args_list],
            [("here", "Anna", 0.9), ("here", None, None)],
        )
        messages = [json.loads(call.args[1]) for call in dispatcher.publish.mock_calls]
        self.assertEqual([message["id"] for message in messages], ["here", "gone"])
        self.assertEqual(messages[0]["type"], "face")
        self.assertEqual(messages[0]["camera"], "front")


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
