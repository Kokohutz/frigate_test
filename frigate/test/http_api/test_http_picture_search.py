"""Tests for finding pictures by words: who looks at them, and what's found."""

import base64
import json
import os
import re
import sqlite3
import struct
import time
from unittest.mock import MagicMock, patch

import numpy as np

from frigate.api import event as event_api
from frigate.api import picture_search as api
from frigate.models import Event, KnownWords, PictureMeaning
from frigate.pictures import describer, meaning, store, words, worklist
from frigate.pictures.describer import PictureDescriber, Reason
from frigate.test.http_api.test_http_names import VIEWER, NamesTest

KIND = "pictures-1"
PICTURES = {"id": "abc", "kind": KIND, "scale": 100.0, "bias": -16.0}
WORDS = {"id": "def", "kind": KIND, "pieces": "words.sqlite", "length": 8}
ADMIN = {"remote-user": "admin", "remote-role": "admin"}


def numbers(**shares: float) -> bytes:
    """Get a direction, which is a mix of some things that don't have to do with others."""
    things = ("red", "car", "fox", "rest")
    direction = np.zeros(meaning.NUMBERS, np.int8)

    for thing, share in shares.items():
        direction[things.index(thing)] = round(100 * share)

    return direction.tobytes()


def pack(stored: bytes | None) -> str | None:
    return None if stored is None else base64.b64encode(stored).decode()


class PictureSearchTest(NamesTest):
    def setUp(self) -> None:
        super().setUp()
        self.enterContext(self.db.bind_ctx([KnownWords, PictureMeaning]))
        # like frigate/db/sqlitevecq.py
        self.db.register_function(
            lambda pattern, text: bool(re.search(pattern, text)), "REGEXP", 2
        )
        self.config = self.make_config(picture_search={"enabled": True})
        self.minimal_config["picture_search"] = {"enabled": True}
        self.describer = PictureDescriber(MagicMock())

        for module, name, model in (
            (describer, "get_picture_model", PICTURES),
            (meaning, "get_picture_model", PICTURES),
            (describer, "get_word_model", WORDS),
            (api, "get_word_model", WORDS),
            (event_api, "get_word_model", WORDS),
        ):
            patcher = patch.object(module, name, lambda model=model: model)
            patcher.start()
            self.addCleanup(patcher.stop)

    def create_app(self, *args, **options):
        app = super().create_app(*args, **options)
        app.picture_describer = self.describer
        return app

    def come(self, id: str, after: float = 0, picture=b"webp", **fields) -> None:
        """Something is there for five seconds."""
        start = self.start + after
        camera = fields.setdefault("camera", "front")
        self.know(id, start, **{"end_time": start + 5, **fields})

        if picture is not None:
            directory = os.path.join(self.thumbs, camera)
            os.makedirs(directory, exist_ok=True)

            with open(os.path.join(directory, f"{id}.webp"), "wb") as file:
                file.write(picture)

    def see(self, **seen: bytes | None) -> None:
        store.keep_meanings(KIND, seen)


class TestWork(PictureSearchTest):
    def ask(self, page: str = "one") -> tuple[str, list[str]] | Reason:
        """Get pictures like a device does. Their content tells whose they are."""
        package = self.describer.hand_out(self.config, page)

        if isinstance(package, Reason):
            return package

        (size,) = struct.unpack("<I", package[:4])
        header = json.loads(package[4 : 4 + size])
        rest, pictures = package[4 + size :], []

        for length in header["pictures"]:
            pictures.append(rest[:length].decode())
            rest = rest[length:]

        self.assertEqual(rest, b"")
        return header["id"], pictures

    def test_the_latest_first(self) -> None:
        for i in range(10):
            self.come(f"car{i}", i, f"{i}".encode())

        self.come("now", 999, end_time=None)
        self.come("just", 0, end_time=time.time() - worklist.MIN_AGE / 2)
        self.come("bark", 20, label="bark", data={"type": "audio"})
        # that camera doesn't exist any more
        self.come("old", 30, camera="attic")

        id, pictures = self.ask()
        self.assertEqual(pictures, list("98765432"))
        # others don't get the same ones
        other_id, others = self.ask("two")
        self.assertEqual(others, list("10"))
        self.assertEqual(self.ask("three"), Reason.DONE)
        self.assertEqual(len(self.describer.get_helpers()), 3)

        meanings = [numbers(car=1)] * 7 + [None]
        self.assertFalse(self.describer.take_in("two", id, KIND, meanings))
        self.assertFalse(self.describer.take_in("one", id, "other", meanings))
        # it doesn't tell which one is missing
        self.assertFalse(self.describer.take_in("one", id, KIND, meanings[:7]))
        self.assertTrue(self.describer.take_in("one", id, KIND, meanings))
        self.assertFalse(self.describer.take_in("one", id, KIND, meanings))

        # whoever leaves doesn't keep others from it
        self.describer.let_go("two")
        self.assertEqual(self.ask("three")[1], list("10"))
        state = self.describer.describe(self.config)
        self.assertEqual((state["done"], state["waiting"]), (7, 2))

    def test_without_a_picture(self) -> None:
        """Those that have none don't come up again and again."""
        for i in range(20):
            self.come(f"gone{i}", 100 + i, None)

        self.come("car")
        self.assertEqual(self.ask()[1], ["webp"])
        self.assertEqual(PictureMeaning.select().count(), 20)
        self.assertEqual(self.describer.describe(self.config)["done"], 0)

    def test_another_model(self) -> None:
        """Numbers of different models can't be compared, so it looks at all again."""
        self.come("car")
        store.keep_meanings("pictures-0", {"car": numbers(car=1)})
        id, _ = self.ask()
        self.describer.take_in("one", id, KIND, [numbers(fox=1)])
        self.assertEqual(PictureMeaning.get().kind, KIND)
        self.assertEqual(self.ask(), Reason.DONE)

    def test_switched_off(self) -> None:
        self.come("car")
        self.config = self.make_config()
        self.assertEqual(self.ask(), Reason.OFF)
        self.assertIsNone(self.describer.lend(self.config))
        self.assertEqual(self.describer.describe(self.config)["waiting"], 0)

    def test_lends(self) -> None:
        for i in range(describer.COUNT_LENT + 1):
            self.come(f"car{i}", i)

        lent = self.describer.lend(self.config)
        self.assertEqual(len(lent.ids), describer.COUNT_LENT)
        self.assertEqual(self.ask()[1], ["webp"])
        self.describer.save(lent.ids, [numbers(car=1)] * len(lent.ids))
        self.describer.take_back(lent.ids)
        self.assertEqual(self.describer.describe(self.config)["waiting"], 1)

    def test_over_http(self) -> None:
        self.come("car")
        body = {"page": "one"}
        for path in ("next", "leave", "x/answer"):
            response = self.call(
                "POST", f"/picture_search/{path}", VIEWER, json={**body, "kind": KIND}
            )
            self.assertEqual(response.status_code, 403, path)

        package = self.call("POST", "/picture_search/next", ADMIN, json=body).content
        id = json.loads(package[4 : 4 + struct.unpack("<I", package[:4])[0]])["id"]
        path = f"/picture_search/{id}/answer"
        answer = {**body, "kind": KIND, "meanings": [pack(numbers(car=1))]}

        for wrong in ("x", pack(b"abc"), pack(bytes(meaning.NUMBERS))):
            response = self.call(
                "POST", path, ADMIN, json={**answer, "meanings": [wrong]}
            )
            self.assertEqual(response.status_code, 422, wrong)

        self.assertEqual(self.call("POST", path, ADMIN, json=answer).status_code, 200)
        self.assertEqual(self.call("POST", path, ADMIN, json=answer).status_code, 404)
        response = self.call("POST", "/picture_search/next", ADMIN, json=body)
        self.assertEqual(
            (response.status_code, response.headers["x-reason"]), (204, "done")
        )
        state = self.call("GET", "/picture_search", ADMIN).json()
        self.assertEqual(
            state,
            {
                **{"enabled": True, "available": True, "waiting": 0, "done": 1},
                **{"active": ["one"], "lent": 0},
            },
        )
        self.call("POST", "/picture_search/leave", ADMIN, json=body)
        self.assertEqual(self.describer.get_helpers(), [])

    def test_forgets_what_is_gone(self) -> None:
        self.come("car")
        self.see(car=numbers(car=1), gone=numbers(car=1))
        store.clean_up()
        self.assertEqual([row.event for row in PictureMeaning.select()], ["car"])


class TestSearch(PictureSearchTest):
    def setUp(self) -> None:
        super().setUp()
        self.come("red_car", 1, label="car")
        self.come("car", 2, label="car")
        self.come("sam", 3)
        self.come("hidden", 4, label="car", camera="back")
        self.come("unseen", 5, label="car")
        self.come("broken", 6, label="car")
        self.see(
            red_car=numbers(red=0.2, car=0.2, rest=0.95),
            car=numbers(car=0.2, rest=0.97),
            sam=numbers(red=0.01, rest=1),
            hidden=numbers(red=0.2, car=0.2, rest=0.95),
            broken=None,
        )

    def search(self, **params) -> list[str] | int:
        response = self.call("GET", "/events/search", params=params)

        if response.status_code != 200:
            return response.status_code

        self.found = response.json()
        return [event["id"] for event in self.found]

    def say(self, text: str, by_admin: bool = False, **shares: float) -> None:
        store.keep_words(text, KIND, numbers(**shares), by_admin)

    def test_by_words(self) -> None:
        # nobody's device has looked at the words yet
        self.assertEqual(self.search(query="Red  Car"), 409)
        self.say("red car", red=0.7, car=0.7)
        self.assertEqual(self.search(query="Red  Car"), ["red_car", "car"])
        best, other = (event["search_distance"] for event in self.found)
        self.assertLess(0, best)
        self.assertLess(best, other)
        self.assertLess(other, 1)
        self.assertEqual(self.found[0]["search_source"], "thumbnail")

        # other filters count as well
        for filters, expected in (
            ({"labels": "person"}, []),
            ({"before": self.start + 1.5}, ["red_car"]),
            ({"sort": "date_desc"}, ["car", "red_car"]),
            ({"limit": 1}, ["red_car"]),
        ):
            self.assertEqual(self.search(query="red car", **filters), expected)

    def test_nothing_fits(self) -> None:
        self.say("a fox", fox=1)
        self.assertEqual(self.search(query="a fox"), [])

    def test_by_description(self) -> None:
        event = Event.get_by_id("sam")
        event.data = {**event.data, "description": "Sam carries a FOX costume."}
        event.save()
        self.say("a fox", fox=1)
        self.assertEqual(self.search(query="a fox", search_type="thumbnail"), [])
        self.assertEqual(
            self.search(query="a fox", search_type="thumbnail,description"), ["sam"]
        )
        self.assertEqual(self.found[0]["search_source"], "description")
        self.assertEqual(
            self.search(query="A fox costume", search_type="description"), 409
        )
        self.say("foxes", fox=1)
        self.assertEqual(self.search(query="foxes", search_type="description"), [])
        self.say("fox car", fox=1)
        self.assertEqual(self.search(query="fox car", search_type="description"), [])
        self.say("a", fox=1)
        self.assertEqual(self.search(query="a", search_type="description"), [])

    def test_similar_ones(self) -> None:
        similar = {"search_type": "similarity"}
        self.assertEqual(self.search(event_id="red_car", **similar), ["car", "sam"])
        self.assertEqual(
            self.search(event_id="red_car", labels="person", **similar), ["sam"]
        )
        self.assertEqual(self.search(event_id="unseen", **similar), 409)
        self.assertEqual(self.search(event_id="broken", **similar), 409)
        self.assertEqual(self.search(event_id="hidden", **similar), 404)
        self.assertEqual(self.search(event_id="nobody", **similar), 404)

    def test_switched_off(self) -> None:
        self.say("red car", red=0.7, car=0.7)
        del self.minimal_config["picture_search"]
        self.assertEqual(self.search(query="red car"), 400)

    def test_only_the_best_of_many(self) -> None:
        likeness = np.linspace(0.1, 0.89, 80)
        many = {
            f"many{i}": numbers(fox=share, rest=(1 - share**2) ** 0.5)
            for i, share in enumerate(likeness)
        }

        for i, id in enumerate(many):
            self.come(id, 10 + i, None)

        self.see(**many)
        # so that it takes several turns
        with (
            patch.object(meaning, "CHUNK", 7),
            patch.object(meaning, "MAX_FOUND", 30),
        ):
            found = meaning.find_by_words(numbers(fox=1), KIND, [])

        self.assertEqual(
            [other.event for other in found],
            [f"many{i}" for i in range(79, 49, -1)],
        )
        self.assertEqual(meaning.find_by_words(numbers(fox=1), "other", []), [])


class TestWords(PictureSearchTest):
    def setUp(self) -> None:
        super().setUp()
        # the lower the number, the more common it is
        pieces = ["ed", "red", "▁car", "▁c", "ar", *"redca▁", "<0xC3>", "<0xA4>"]
        database = sqlite3.connect(os.path.join(self.directory, "words.sqlite"))
        database.execute("CREATE TABLE piece (text PRIMARY KEY, number, meaning)")

        for i, piece in enumerate([*pieces, "<end>", "<padding>"]):
            # twice the block, each of them with its scale before all numbers
            stored = struct.pack("<2e", 0.5, 0.25) + bytes([0x98, i] + [0x88] * 30)
            database.execute("INSERT INTO piece VALUES (?, ?, ?)", (piece, i, stored))

        database.commit()
        database.close()

        for name, value in (
            ("BROWSER_MODELS_DIR", self.directory),
            ("get_word_model", lambda: WORDS),
        ):
            patcher = patch.object(words, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def look_up(self, text: str) -> list[int]:
        """Get the numbers of the pieces."""
        rows = np.frombuffer(words.look_up(text), "<f4").reshape(-1, 64)

        for row in rows:
            self.assertEqual(row[:2].tolist(), [0, 0.5])
            self.assertFalse(row[4:].any())

        return [round((low + 4) * 2 + (high + 4) * 32) for low, high in rows[:, 2:4]]

    def test_splits_words(self) -> None:
        end = [13, 14]
        self.assertEqual(self.look_up("red car"), [1, 2, *end])
        self.assertEqual(self.look_up("  RED\n car "), [1, 2, *end])
        # what it doesn't know is spelled out in bytes
        self.assertEqual(self.look_up("cär"), [8, 11, 12, 5, *end])
        # it never looks at more
        self.assertEqual(self.look_up("red car " * 9), [1, 2, 10] + [1, 2, 10, 1] + end)

    def test_over_http(self) -> None:
        def ask(text: str = "red car", headers=VIEWER):
            return self.call("POST", "/words/pieces", headers, json={"text": text})

        def tell(text: str = "Red car", headers=VIEWER, kind=KIND, **shares):
            body = {"text": text, "kind": kind, "numbers": pack(numbers(**shares))}
            return self.call("POST", "/words", headers, json=body).status_code

        self.assertEqual(len(ask().content), 4 * 64 * 4)
        self.assertEqual(ask(" ").status_code, 400)
        self.assertEqual(ask("").status_code, 422)
        self.assertEqual(tell(" ", car=1), 400)
        self.assertEqual(tell(car=1, kind="other"), 409)
        self.assertEqual(tell(car=1), 200)
        self.assertEqual(ask().status_code, 204)
        self.assertEqual(store.find_words("red car", KIND), numbers(car=1))
        # messages may not rely on that
        self.assertIsNone(store.find_words("red car", KIND, by_admin=True))
        self.assertEqual(tell(headers=ADMIN, red=1), 200)
        # from now on, nobody else can change it
        self.assertEqual(tell(car=1), 200)
        self.assertEqual(
            store.find_words("red car", KIND, by_admin=True), numbers(red=1)
        )
        self.assertEqual(self.call("GET", "/words/model", VIEWER).json()["kind"], KIND)

    def test_forgets_old_ones(self) -> None:
        with patch.object(store, "MAX_WORDS", 3):
            for i, text in enumerate("abcde"):
                with patch.object(store.time, "time", lambda i=i: 1000.0 + i):
                    store.keep_words(text, KIND, numbers(car=1), True)

                if text == "c":
                    with patch.object(store.time, "time", lambda: 1002.5):
                        store.note_use("A")

        self.assertEqual(
            sorted(known.text for known in KnownWords.select()), ["a", "d", "e"]
        )
