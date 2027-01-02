"""Tests for reading license plates: who is next, what the plates say, and whose they are."""

import base64
import json
import os
import struct
import time
from unittest.mock import Mock, patch

import numpy as np

from frigate.api import plates as plates_api
from frigate.models import Event, KnownName, PlateReading, Recordings
from frigate.names import changes, known
from frigate.names.kinds import VEHICLES
from frigate.plates import package, recognizer, store
from frigate.plates.package import UnknownCodec, pack_vehicle
from frigate.plates.reading import Look
from frigate.plates.recognizer import FIELD, NotThere, PlateRecognizer, Reason
from frigate.plates.store import MAX_TRIES, Stage
from frigate.test.http_api.base_http_test import AuthTestClient
from frigate.test.http_api.test_http_names import NamesTest
from frigate.test.plates import look
from frigate.test.recordings import make_recording

MODELS = {
    "id": "abc",
    "kind": "plates-1",
    "finder": {"file": "finder.onnx?v=abc"},
    "reader": {"file": "reader.onnx?v=abc"},
}
ALL = ("avc1", "hvc1")
WEBP = b"RIFF1234WEBP"
JPEG = b"\xff\xd8\xff\xe0"

# five pictures a second, and every tenth is a whole one
STEP = 0.2
PICTURES = [bytes([i]) * (400 if i % 10 == 0 else 40) for i in range(50)]
WHOLE = range(0, 50, 10)


class PlatesTest(NamesTest):
    """A car passes every now and then."""

    def setUp(self) -> None:
        super().setUp()
        Recordings.delete().execute()
        self.config = self.make_config(plates={"enabled": True})
        self.announced: list[recognizer.Changed] = []
        self.recognizer = PlateRecognizer(self.time_shifts, self.announced.append)
        self.start = self.now - 1000

        for module in (recognizer, plates_api):
            patcher = patch.object(module, "get_plate_models", lambda: MODELS)
            patcher.start()
            self.addCleanup(patcher.stop)

    def come(self, id: str, after: float = 0, **fields) -> None:
        """A car comes closer for nine seconds, and leaves."""
        start = fields.pop("start", self.start) + after
        data = {
            "type": "object",
            "box": [0.3, 0.4, 0.4, 0.4],
            "path_data": [[[0.5, 0.4 + 0.05 * i], start + i] for i in range(10)],
            **fields.pop("data", {}),
        }
        self.know(id, start, **{"label": "car", "data": data, **fields})

    def film(self, id: str, start: float, size=(1920, 1080), **options) -> str:
        self.record(id, self.now - start)
        path = os.path.join(self.directory, f"{id}.mp4")
        make_recording(path, PICTURES, WHOLE, duration=STEP, size=size, **options)
        return path

    def read(self, id: str, *texts: str, **options) -> None:
        """Somebody looks at the recordings."""
        looks = [look(text, **options) for text in texts]
        self.recognizer.save(self.config, id, looks, WEBP)

    def see(self, id: str, text: str, **options) -> recognizer.Seen:
        """A device sees the car live."""
        looks = [look(text, **options)]
        return self.recognizer.note_seen(self.config, id, looks, WEBP)

    def name(self, id: str, name: str | None, is_undo: bool = False) -> None:
        """Tell what a car is called, like in the web app."""
        events = list(Event.select().where(Event.id == id))
        former_names = {event.id: event.sub_label for event in events}
        changes.give(events, name)

        if name is not None:
            known.keep(name, events)

        self.recognizer.note_names(self.config, former_names)

        if is_undo:
            known.drop({name for name in former_names.values() if name})

    def plates(self) -> dict[str, str]:
        return {
            row.id: row.data[FIELD]
            for row in Event.select(Event.id, Event.data)
            if (row.data or {}).get(FIELD)
        }

    def names(self) -> dict[str, str]:
        rows = Event.select(Event.id, Event.sub_label)
        return {row.id: row.sub_label for row in rows if row.sub_label}

    def owners(self) -> dict[str, str]:
        return {plate: name for plate, (_, name) in store.load_known().items()}


class TestOrder(PlatesTest):
    def order(self) -> list[str]:
        """Get the order in which cars are looked at."""
        order: list[str] = []

        with patch.object(
            recognizer, "pack_vehicle", lambda event, *_: Mock(name=event.id)
        ):
            while found := self.recognizer.lend(self.config):
                order.append(found[0])
                self.assertLess(len(order), 50)

        self.recognizer.take_back(order)
        return order

    def test_the_latest_first(self) -> None:
        for i in range(3):
            self.come(f"car{i}", 100 * i)

        self.assertEqual(self.order(), ["car2", "car1", "car0"])
        self.read("car1", "ABC1234")
        self.read("car2")
        self.assertEqual(self.order(), ["car0"])

    def test_leaves_out_what_nobody_can_look_at(self) -> None:
        self.come("car")
        self.come("bus", 1, label="bus")
        self.come("person", label="person")
        self.come("bicycle", label="bicycle")
        # still there, or just gone
        self.come("here", end_time=None)
        self.come("fresh", end_time=self.now - 5)
        self.come("old", start=self.now - 31 * 86400)
        self.come("yesterday", start=self.now - 90000)
        # the server itself has read it
        self.come("read", data={FIELD: "ABC1234"})
        self.assertEqual(self.order(), ["bus", "car", "yesterday"])
        self.assertEqual(self.recognizer.describe(self.config)["waiting"], 3)

    def test_only_cameras_at_which_its_on(self) -> None:
        self.come("front")
        self.come("back", camera="back")
        self.config.cameras["back"].plates.enabled = False
        self.assertEqual(self.order(), ["front"])
        self.config.cameras["front"].plates.enabled = False
        self.assertEqual(self.order(), [])
        self.assertEqual(self.recognizer.hand_out(self.config, "a", ALL), Reason.OFF)

    def test_seen_live(self) -> None:
        """If it was close enough then, its recordings don't tell anything new."""
        for id, options in (
            ("clear", {}),
            ("small", {"width": 40}),
            ("unclear", {"sure": 0.5}),
        ):
            self.come(id, end_time=None)
            self.see(id, "ABC1234", **options)

        Event.update(end_time=self.now - 60).execute()
        self.assertEqual(sorted(self.order()), ["small", "unclear"])

    def test_gives_up_on_broken_ones(self) -> None:
        self.come("car")

        for _ in range(MAX_TRIES):
            self.assertEqual(self.order(), ["car"])
            self.recognizer.save(self.config, "car", None, None)

        self.assertEqual(self.order(), [])

    def test_other_models_look_again(self) -> None:
        self.come("car")
        self.read("car", "ABC1234")
        self.come("corrected")
        self.recognizer.correct(self.config, "corrected", "XYZ 1")
        self.assertEqual(self.order(), [])

        with patch.object(
            recognizer, "get_plate_models", lambda: {**MODELS, "kind": "plates-2"}
        ):
            self.assertEqual(self.order(), ["car"])

            # what the former ones said can't be compared
            self.read("car", "XBC1234")

        note = store.load("car")
        self.assertEqual((note.text, note.models), ("XBC1234", "plates-2"))


class TestPackage(PlatesTest):
    def pack(self, id: str = "car", codecs=ALL, shift: float = 0):
        return pack_vehicle(Event.get_by_id(id), shift, codecs)

    def test_closest_moments(self) -> None:
        self.come("car")
        self.film("video", self.start)
        runs = self.pack()
        looks = [look for run in runs.runs for look in run.looks]
        self.assertEqual(len(looks), package.MAX_LOOKS)
        # it's the closest in the last ones
        self.assertGreater(min(look.place.y for look in looks), 0.6)

        for run in runs.runs:
            # nothing comes after the last one that somebody has to look at
            self.assertEqual(len(run.pictures), run.looks[-1].number + 1)
            self.assertEqual(len(run.pictures[0]), 400)
            self.assertTrue(all(len(one) == 40 for one in run.pictures[1:]))

    def test_message(self) -> None:
        self.come("car")
        self.film("video", self.start)
        runs = self.pack()
        message = runs.pack("some-id")
        length = struct.unpack("<I", message[:4])[0]
        header = json.loads(message[4 : 4 + length])
        self.assertEqual(header["id"], "some-id")
        self.assertEqual(header["video"]["width"], 1920)
        pictures = b"".join(one for run in runs.runs for one in run.pictures)
        self.assertEqual(message[4 + length :], pictures)
        self.assertEqual(
            sum(sum(run["sizes"]) for run in header["runs"]), len(pictures)
        )
        # others don't get to know where and when it was
        self.assertNotIn("front", str(header))
        self.assertNotIn(str(int(self.start))[:6], str(header))

    def test_time_of_recordings(self) -> None:
        self.come("car")
        self.film("video", self.start)
        places = [
            [look.place.y for run in self.pack(shift=shift).runs for look in run.looks]
            for shift in (0, 2)
        ]
        # two seconds later in the recordings, so the end isn't in this one
        self.assertGreater(max(places[0]), max(places[1]))

    def test_too_small(self) -> None:
        self.come("car")
        self.film("video", self.start, size=(480, 270))
        self.assertIsNone(self.pack())

    def test_no_recordings(self) -> None:
        self.come("car")
        self.assertIsNone(self.pack())
        self.come("other", data={"box": None})
        self.assertIsNone(self.pack("other"))

    def test_broken_recording(self) -> None:
        self.come("car")
        path = self.film("video", self.start)

        with open(path, "wb") as f:
            f.write(b"nothing")

        self.assertIsNone(self.pack())

    def test_expensive_pictures(self) -> None:
        self.come("car")
        self.film("video", self.start)
        everything = sum(len(run.pictures) for run in self.pack().runs)

        with patch.object(package, "MAX_BYTES", 500):
            [run] = self.pack().runs

        # the best one is worth it, and others only if they come before it anyway
        self.assertLess(len(run.pictures), everything)
        self.assertGreater(run.looks[-1].place.y, 0.7)

    def test_partly_out_of_the_picture(self) -> None:
        """The plate is the first thing that can't be seen any more."""
        path = [[[0.5, 0.64 + 0.04 * i], self.start + i] for i in range(10)]
        self.come("car", data={"path_data": path})
        self.film("video", self.start)

        with patch.object(package, "MAX_LOOKS", 1):
            [run] = self.pack().runs

        self.assertLess(run.looks[-1].place.y, 0.99)
        self.assertGreater(run.looks[-1].place.y, 0.9)

    def test_other_codec(self) -> None:
        self.come("car")
        self.film("video", self.start)

        with self.assertRaises(UnknownCodec):
            self.pack(codecs=("hvc1",))

        self.assertEqual(
            self.recognizer.hand_out(self.config, "a", ("hvc1",)), Reason.DONE
        )
        # others can do it
        self.assertIsInstance(self.recognizer.hand_out(self.config, "b", ALL), bytes)

    def test_asks_again(self) -> None:
        """A device that asks for more without an answer has given up on the one before."""
        self.come("car")
        self.film("video", self.start)

        for _ in range(2):
            self.assertIsInstance(
                self.recognizer.hand_out(self.config, "a", ALL), bytes
            )

        # others don't get the same one
        self.assertEqual(self.recognizer.hand_out(self.config, "b", ALL), Reason.DONE)

    def test_goes_on_after_a_fault(self) -> None:
        self.come("car")
        self.come("strange", 100)

        def pack(event, *_):
            if event.id == "strange":
                raise RuntimeError("nobody has thought of that")

            return Mock()

        with (
            patch.object(recognizer, "pack_vehicle", pack),
            self.assertLogs(recognizer.logger, "ERROR"),
        ):
            self.assertEqual(self.recognizer.lend(self.config)[0], "car")

    def test_without_pictures_its_done(self) -> None:
        self.come("car")
        self.assertEqual(self.recognizer.hand_out(self.config, "a", ALL), Reason.DONE)
        note = store.load("car")
        self.assertEqual((note.stage, note.text), (Stage.RECORDINGS, None))


class TestReadings(PlatesTest):
    def test_certain(self) -> None:
        self.come("car")
        self.read("car", "ABC1234", "ABC1234")
        self.assertEqual(self.plates(), {"car": "ABC1234"})
        [changed] = self.announced
        self.assertEqual((changed.plate, changed.name), ("ABC1234", None))
        self.assertTrue(changed.is_new)
        self.assertEqual(store.load_picture("car"), WEBP)
        # the same again isn't news
        self.read("car", "ABC1234")
        self.assertEqual(len(self.announced), 1)

    def test_uncertain(self) -> None:
        self.come("car")
        self.read("car", "ABC1234", width=40)
        self.assertEqual(self.plates(), {})
        self.assertEqual(self.announced, [])
        self.assertEqual(store.load("car").text, "ABC1234")

    def test_comes_closer(self) -> None:
        self.come("car", end_time=None)
        seen = self.see("car", "ABC1284", width=30, sure=0.6)
        self.assertEqual((seen.plate, seen.is_sure), ("ABC1284", False))
        # there was another opinion, so one picture isn't enough
        seen = self.see("car", "ABC1234")
        self.assertEqual((seen.plate, seen.is_sure), ("ABC1234", False))
        seen = self.see("car", "ABC1234")
        self.assertEqual((seen.plate, seen.is_sure), ("ABC1234", True))
        self.assertEqual(self.plates(), {"car": "ABC1234"})

        with self.assertRaises(NotThere):
            self.see("nobody", "ABC1234")

        self.come("gone")

        with self.assertRaises(NotThere):
            self.see("gone", "ABC1234")

        self.config.cameras["front"].plates.enabled = False

        with self.assertRaises(NotThere):
            self.see("car", "ABC1234")

    def test_keeps_the_closest_picture(self) -> None:
        self.come("car")

        for width, picture, kept in (
            (80, WEBP, WEBP),
            (60, JPEG, WEBP),
            (120, JPEG, JPEG),
        ):
            looks = [look("ABC1234", width=width)]
            self.recognizer.save(self.config, "car", looks, picture)
            self.assertEqual(store.load_picture("car"), kept)

    def test_kept_numbers_mean_the_same(self) -> None:
        self.come("car")
        self.read("car", "ABC1234", sure=0.8)
        before = recognizer.reading.read([look("ABC1234", sure=0.8)])
        after = store.load("car").reading
        np.testing.assert_allclose(after.evidence, before.evidence, atol=0.012)
        self.assertEqual(after[:2], before[:2])

    def test_rules_of_the_config(self) -> None:
        self.config.lpr.min_plate_length = 5
        self.config.lpr.format = "^[A-Z0-9]+$"
        self.come("short")
        self.read("short", "AB12")
        self.assertEqual(self.plates(), {})
        self.come("car")
        self.read("car", "AB123")
        self.assertEqual(self.plates(), {"car": "AB123"})

    def test_keeps_other_changes(self) -> None:
        """Somebody else may write down something about it at the same moment."""
        self.come("car")
        tell = self.recognizer._tell

        def be_late(config, event, *args, **options) -> None:
            Event.update(data=Event.data.update({"description": "red"})).execute()
            tell(config, event, *args, **options)

        with patch.object(self.recognizer, "_tell", be_late):
            self.read("car", "ABC1234")

        data = Event.get_by_id("car").data
        self.assertEqual((data["description"], data[FIELD]), ("red", "ABC1234"))


class TestNames(PlatesTest):
    def setUp(self) -> None:
        super().setUp()

        for i, id in enumerate(("mon", "tue", "wed")):
            self.come(id, 100 * i)

        self.read("mon", "ABC1234")
        self.read("tue", "ABC1234")
        self.read("wed", "XYZ777")

    def test_same_plate_same_name(self) -> None:
        self.name("mon", "Sam's van")
        self.assertEqual(self.names(), {"mon": "Sam's van", "tue": "Sam's van"})
        self.assertEqual(self.owners(), {"ABC1234": "Sam's van"})
        # they know that it wasn't entered by somebody
        self.assertLess(Event.get_by_id("tue").data["sub_label_score"], 1)

        self.come("thu", 300)
        self.read("thu", "ABC1234")
        self.assertEqual(self.names()["thu"], "Sam's van")
        self.assertEqual(self.announced[-1].name, "Sam's van")

    def test_unclear_ones_are_found_afterwards(self) -> None:
        self.come("blurred", 300)
        unclear = look("ABC1284", p5=("3", 0.4))
        self.recognizer.save(self.config, "blurred", [unclear], None)
        self.assertNotIn("blurred", self.plates())
        self.name("mon", "Sam's van")
        self.assertEqual(self.names()["blurred"], "Sam's van")
        self.assertEqual(self.plates()["blurred"], "ABC1234")

        # but that one wasn't it, and the others still are
        self.name("blurred", None)
        self.assertEqual(self.names(), {"mon": "Sam's van", "tue": "Sam's van"})
        self.assertNotIn("blurred", self.plates())
        self.recognizer.save(self.config, "blurred", [unclear], None)
        self.assertNotIn("blurred", self.names())

        # a better picture shows that it's another plate, but of the same one after all
        self.read("blurred", "ABC1284", "ABC1284", width=150)
        self.assertEqual(self.plates()["blurred"], "ABC1284")
        self.name("blurred", "Sam's van")
        self.assertIsNone(store.load("blurred").ruled_out)

    def test_unclear_ones_that_somebody_knows_better(self) -> None:
        unclear = look("ABC1284", p5=("3", 0.4))

        for id in ("corrected", "named"):
            self.come(id, 300)
            self.recognizer.save(self.config, id, [unclear], None)

        self.recognizer.correct(self.config, "corrected", "ABC1284")
        self.name("named", "Kim's van")
        self.name("mon", "Sam's van")
        self.assertEqual(self.plates()["corrected"], "ABC1284")
        self.assertNotIn("corrected", self.names())
        self.assertNotIn("named", self.plates())
        self.assertEqual(self.names()["named"], "Kim's van")

    def test_other_name(self) -> None:
        self.name("mon", "Sam's van")
        self.name("tue", "Kim's van")
        self.assertEqual(self.owners(), {"ABC1234": "Kim's van"})
        # what somebody has entered stays
        self.assertEqual(self.names(), {"mon": "Sam's van", "tue": "Kim's van"})

    def test_undo(self) -> None:
        self.name("mon", "Sam's van")
        self.name("mon", None, is_undo=True)
        self.assertEqual((self.names(), self.owners()), ({}, {}))

    def test_renamed_and_forgotten(self) -> None:
        self.name("mon", "Sam's van")
        known.rename(VEHICLES, "Sam's van", "Van")
        self.assertEqual(self.owners(), {"ABC1234": "Van"})
        self.name("wed", "Truck")
        known.rename(VEHICLES, "Truck", "Van")
        self.assertEqual(self.owners(), {"ABC1234": "Van", "XYZ777": "Van"})

    def test_name_from_somebody_isnt_replaced(self) -> None:
        self.name("wed", "Truck")
        self.recognizer.add(self.config, "xyz-777", "Van")
        self.assertEqual(self.names()["wed"], "Truck")
        self.assertEqual(self.owners(), {"XYZ777": "Van"})

    def test_delivery_service(self) -> None:
        """Its logo is noted in the same place as a name."""
        self.come("parcel", 300, sub_label="ups", data={"sub_label_score": 0.8})
        self.name("mon", "Sam's van")
        self.read("parcel", "ABC1234")
        self.assertEqual(self.names()["parcel"], "ups")
        self.assertEqual(self.plates()["parcel"], "ABC1234")

    def test_enter_plates(self) -> None:
        self.recognizer.add(self.config, "abc 1234", " Van ")
        self.assertEqual(self.names(), {"mon": "Van", "tue": "Van"})
        self.recognizer.remove(self.config, "ABC1234")
        self.assertEqual((self.names(), self.owners()), ({}, {}))

        for plate, name in (("-", "Van"), ("ABCDEFGHIJK", "Van"), ("ABC", " ")):
            with self.assertRaises(ValueError):
                self.recognizer.add(self.config, plate, name)

    def test_plates_in_the_config(self) -> None:
        self.config.lpr.known_plates = {"Van": ["ABC-1234"], "Taxi": ["TX[0-9]+"]}
        self.come("thu", 300)
        self.read("thu", "ABC1234")
        self.come("fri", 400)
        self.read("fri", "TX55")
        self.assertEqual(self.names(), {"thu": "Van", "fri": "Taxi"})
        # what somebody has entered in the web app counts more
        self.recognizer.add(self.config, "ABC1234", "Sam")
        self.assertEqual(self.names()["thu"], "Sam")
        # also if it's spelled another way, as nobody can tell a 0 from an O
        self.config.lpr.known_plates["Van"].append("AB0123")
        self.recognizer.add(self.config, "ABO123", "Kim")
        self.come("sat", 500)
        self.read("sat", "AB0123")
        self.assertEqual(self.names()["sat"], "Kim")

    def test_correct(self) -> None:
        self.name("mon", "Sam's van")
        self.announced.clear()
        self.recognizer.correct(self.config, "wed", "abc 1234")
        self.assertEqual(self.plates()["wed"], "ABC1234")
        self.assertEqual(self.names()["wed"], "Sam's van")
        self.assertFalse(self.announced[0].is_new)
        # nobody reads it again
        self.read("wed", "XYZ777")
        self.assertEqual(self.plates()["wed"], "ABC1234")

        self.recognizer.correct(self.config, "wed", None)
        self.assertNotIn("wed", self.plates())
        self.assertNotIn("wed", self.names())

        # the one that somebody has named has another plate, so it's known by that now
        self.come("thu", 300)
        self.read("thu", "ABC1235")
        self.assertNotIn("thu", self.names())
        self.recognizer.correct(self.config, "mon", "ABC1235")
        self.assertEqual(self.owners()["ABC1235"], "Sam's van")
        # and so are others with that one
        self.assertEqual(self.names()["thu"], "Sam's van")

        with self.assertRaises(ValueError):
            self.recognizer.correct(self.config, "wed", "--")

        with self.assertRaises(NotThere):
            self.recognizer.correct(self.config, "nobody", "ABC")

    def test_picture_of_another_one(self) -> None:
        """The best picture of a vehicle can't be from one that it wasn't."""
        self.name("mon", "Sam's van")
        KnownName.update(picture=WEBP, picture_of="tue").execute()
        self.recognizer.correct(self.config, "tue", "XYZ777")
        self.assertNotIn("tue", self.names())
        self.assertIsNone(KnownName.get().picture_of)

    def test_people_dont_have_plates(self) -> None:
        self.come("sam", 300, label="person", data={FIELD: "ABC1234"})
        self.name("sam", "Sam")
        self.assertEqual(self.owners(), {})
        self.assertEqual(self.names(), {"sam": "Sam"})


class TestCleanup(PlatesTest):
    def test_forgets_what_is_gone(self) -> None:
        for i in range(4):
            self.come(f"car{i}", 10 * i)
            self.read(f"car{i}", "ABC1234")

        Event.delete().where(Event.id == "car3").execute()

        with patch.object(store, "MAX_PICTURES", 2):
            store.clean_up()

        self.assertIsNone(store.load("car3"))
        self.assertIsNone(store.load_picture("car0"))
        self.assertEqual(store.load_picture("car1"), WEBP)
        self.assertEqual(store.load("car0").text, "ABC1234")


def encode(one: Look) -> dict:
    shares = (one.shares * 255).round().astype(np.uint8).tobytes()
    return {"shares": base64.b64encode(shares).decode(), "width": one.width}


class TestApi(PlatesTest):
    def call(self, method: str, path: str = "/plates", headers=None, **options):
        app = self.create_app()
        app.frigate_config = self.config
        app.plate_recognizer = self.recognizer
        app.event_metadata_updater = self.publisher

        with AuthTestClient(app) as client:
            return client.request(method, path, headers=headers or {}, **options)

    def next(self, page: str = "page", codecs=ALL):
        response = self.call(
            "POST", "/plates/next", json={"page": page, "codecs": list(codecs)}
        )

        if response.status_code == 204:
            return response.headers["x-reason"]

        self.assertEqual(response.status_code, 200, response.text)
        length = struct.unpack("<I", response.content[:4])[0]
        return json.loads(response.content[4 : 4 + length])

    @staticmethod
    def plate(*looks: Look, picture: bytes | None = WEBP) -> dict:
        encoded = None if picture is None else base64.b64encode(picture).decode()
        return {"looks": [encode(one) for one in looks], "picture": encoded}

    def answer(self, id: str, plate, page="page", models="plates-1") -> int:
        return self.call(
            "POST",
            f"/plates/{id}/answer",
            json={"page": page, "models": models, "plate": plate},
        ).status_code

    def test_from_the_recording_to_the_plate(self) -> None:
        self.come("car")
        self.film("video", self.start)
        state = self.call("GET").json()
        self.assertEqual((state["enabled"], state["waiting"]), (True, 1))
        package = self.next()
        # nobody else gets the same one
        self.assertEqual(self.next("other"), "done")
        plate = self.plate(look("ABC1234"), look("ABC1234", 60))
        self.assertEqual(self.answer(package["id"], plate, page="other"), 404)
        self.assertEqual(self.answer(package["id"], plate, models="old"), 404)
        self.assertEqual(self.answer(package["id"], plate), 200)
        self.assertEqual(self.plates(), {"car": "ABC1234"})
        self.assertEqual(self.next(), "done")

        picture = self.call("GET", "/plates/sightings/car/picture")
        self.assertEqual(picture.headers["content-type"], "image/webp")
        self.assertEqual(picture.content, WEBP)
        self.assertEqual(
            self.call("GET", "/plates/sightings/other/picture").status_code, 404
        )

    def test_leaves(self) -> None:
        self.come("car")
        self.film("video", self.start)
        self.next()
        self.call("POST", "/plates/leave", json={"page": "page"})
        self.assertIn("id", self.next("other"))

    def test_cant_be_decoded(self) -> None:
        self.come("car")
        self.film("video", self.start)
        self.assertEqual(self.answer(self.next()["id"], None), 200)
        self.assertEqual(PlateReading.get_by_id("car").tries, 1)
        self.assertIn("id", self.next())

    def test_wrong_answers(self) -> None:
        good = encode(look("ABC"))

        for plate in (
            {"looks": [{**good, "shares": "abc"}]},
            {"looks": [{**good, "shares": base64.b64encode(b"short").decode()}]},
            {"looks": [{**good, "width": 0}]},
            {"looks": [good] * 13},
            {"looks": [], "picture": base64.b64encode(b"<svg>").decode()},
        ):
            self.assertEqual(self.answer("id", plate), 422)

    def test_live(self) -> None:
        self.come("car", end_time=None)
        body = {"models": "plates-1", "plate": self.plate(look("ABC1234"))}
        seen = self.call("POST", "/plates/seen/car", json=body).json()
        self.assertEqual((seen["plate"], seen["is_sure"]), ("ABC1234", True))
        self.assertIsNone(seen["name"])

        for path, models, status in (("nobody", "plates-1", 404), ("car", "old", 409)):
            response = self.call(
                "POST", f"/plates/seen/{path}", json={**body, "models": models}
            )
            self.assertEqual(response.status_code, status)

    def test_list(self) -> None:
        for i, (text, width) in enumerate(
            (("ABC1234", 80), ("XYZ0B7", 80), ("QRS55", 40))
        ):
            self.come(f"car{i}", 100 * i)
            self.read(f"car{i}", text, width=width)

        self.come("nothing")
        self.read("nothing")

        def find(**params) -> list[str]:
            rows = self.call("GET", "/plates/sightings", params=params).json()
            return [row["id"] for row in rows]

        self.assertEqual(find(), ["car2", "car1", "car0"])
        self.assertEqual(find(search="c-12"), ["car0"])
        # nobody can tell them apart
        self.assertEqual(find(search="zo8"), ["car1"])
        self.assertEqual(find(search="%"), ["car2", "car1", "car0"])
        self.assertEqual(find(unsure=True), ["car2"])
        self.assertEqual(find(before=self.start + 100), ["car0"])
        self.assertEqual(find(limit=1), ["car2"])
        rows = self.call("GET", "/plates/sightings").json()
        self.assertEqual([row["is_sure"] for row in rows], [False, True, True])
        self.assertTrue(rows[0]["has_plate_picture"])
        self.assertEqual(rows[1]["plate"], "XYZ0B7")

    def test_correct(self) -> None:
        self.come("car")

        for plate, status in (("abc 12", 200), ("-", 422), ("A" * 21, 422)):
            response = self.call("PUT", "/plates/sightings/car", json={"plate": plate})
            self.assertEqual(response.status_code, status, plate)

        self.assertEqual(self.plates(), {"car": "ABC12"})
        response = self.call("PUT", "/plates/sightings/no", json={"plate": "A1"})
        self.assertEqual(response.status_code, 404)

    def test_regulars(self) -> None:
        day = 24 * 3600
        # on three days, one of them twice
        for i, days in enumerate((3, 2, 1, 1.01)):
            self.come(f"regular{i}", -days * day)
            self.read(f"regular{i}", "ABC1234")

        for i in range(4):
            self.come(f"van{i}", -i * day - 50)
            self.read(f"van{i}", "XYZ0B7")
            # all on one day
            self.come(f"guest{i}", i)
            self.read(f"guest{i}", "QRS555")
            # nobody can say for certain
            self.come(f"unclear{i}", -i * day - 100)
            self.read(f"unclear{i}", "MNO777", width=40)

        def find() -> list[tuple]:
            return [
                (row["plate"], row["days"], row["count"], row["latest"]["id"])
                for row in self.call("GET", "/plates/regulars").json()
            ]

        van, regular = ("XYZ0B7", 4, 4, "van0"), ("ABC1234", 3, 4, "regular2")
        self.assertEqual(find(), [van, regular])
        latest = self.call("GET", "/plates/regulars").json()[0]["latest"]
        self.assertTrue(latest["has_plate_picture"])

        self.recognizer.add(self.config, "XYZ0B7", "Van")
        self.assertEqual(find(), [regular])
        # somebody has written it into the config file
        self.config.lpr.known_plates = {"Ann": ["abc 1234"]}
        self.assertEqual(find(), [])

    def test_known(self) -> None:
        body = {"plate": "abc 1234", "name": "Van"}
        self.assertEqual(self.call("POST", "/plates/known", json=body).status_code, 200)
        self.assertEqual(
            self.call("GET", "/plates/known").json(),
            [{"plate": "ABC1234", "name": "Van"}],
        )
        self.call("DELETE", "/plates/known/ABC1234")
        self.assertEqual(self.call("GET", "/plates/known").json(), [])

        body = {"plate": "--", "name": "Van"}
        self.assertEqual(self.call("POST", "/plates/known", json=body).status_code, 422)

    def test_forget(self) -> None:
        self.come("car")
        self.read("car", "ABC1234")
        self.recognizer.add(self.config, "ABC1234", "Van")
        self.call("DELETE")
        self.assertIsNone(store.load("car"))
        self.assertEqual(self.owners(), {"ABC1234": "Van"})

    def test_only_for_admins(self) -> None:
        headers = {"remote-user": "guest", "remote-role": "viewer"}

        for method, path in (
            ("GET", "/plates"),
            ("GET", "/plates/sightings"),
            ("GET", "/plates/known"),
            ("GET", "/plates/regulars"),
            ("DELETE", "/plates"),
        ):
            response = self.call(method, path, headers=headers)
            self.assertEqual(response.status_code, 403, path)

    def test_tells_others(self) -> None:
        dispatcher, updater = Mock(), Mock()

        for end_time, count in ((None, 2), (self.now - 600, 1)):
            self.come(f"car{count}", end_time=end_time)
            event = Event.get_by_id(f"car{count}")
            changed = recognizer.Changed(event, "AB1", 0.9, True, "Van", 0.9, True)
            plates_api.announce(changed, updater, dispatcher)
            self.assertEqual(updater.publish.call_count, count)
            topic, text = dispatcher.publish.call_args.args
            self.assertEqual(topic, "tracked_object_update")
            news = json.loads(text)
            self.assertEqual(
                (news["type"], news["plate"], news["name"]), ("lpr", "AB1", "Van")
            )
            self.assertAlmostEqual(news["last_seen"], end_time or time.time(), delta=5)
            updater.reset_mock()
