"""Tests for letting devices listen to recordings, and for taking in what they hear."""

import json
import os
import struct
import time
from typing import Any
from unittest.mock import patch

from peewee import SQL

from frigate.models import Event, Recordings
from frigate.sounds import recognizer, worklist
from frigate.sounds.kinds import SoundEnum
from frigate.sounds.recognizer import Reason
from frigate.sounds.worklist import Scope
from frigate.test.http_api.base_sounds_test import MODEL, PAGE, SoundsTestCase

CAMERAS = ["front_door", "garden"]
DAY = 86400


def unpack(content: bytes) -> tuple[dict[str, Any], list[bytes]]:
    """Take a package apart like the web app does."""
    [length] = struct.unpack("<I", content[:4])
    header = json.loads(content[4 : 4 + length])
    position = 4 + length
    sounds = []

    for recording in header["recordings"]:
        sounds.append(content[position : position + recording["size"]])
        position += recording["size"]

    assert position == len(content)
    return header, sounds


class TestWorklist(SoundsTestCase):
    def choose(self, count: int = 10, busy: tuple[str, ...] = ()) -> list[str]:
        return [str(r.id) for r in worklist.choose(CAMERAS, count, busy, Scope.ALL)]

    def test_news_come_first_then_what_stands_out_the_most(self) -> None:
        self.add_recording("now", 15, 0.4)
        self.add_recording("a minute ago", 60, 0.001)
        self.add_recording("other camera", 30, 0.2, "garden")
        self.add_recording("hour ago", 3600, 3.1)
        self.add_recording("yesterday", DAY, 9.5)
        self.assertEqual(
            self.choose(),
            ["now", "other camera", "a minute ago", "yesterday", "hour ago"],
        )
        self.assertEqual(self.choose(2), ["now", "other camera"])
        self.assertEqual(
            self.choose(busy=("now", "yesterday")),
            ["other camera", "a minute ago", "hour ago"],
        )
        self.assertEqual(worklist.count_waiting(CAMERAS), 5)

    def test_only_what_matters_the_most(self) -> None:
        self.add_recording("now", 15, 1.9)
        self.add_recording("a minute ago", 60, 3.1)
        self.add_recording("before that", 70, 2.1)
        self.add_recording("hour ago", 3600, 2.1)
        self.add_recording("yesterday", DAY, 9.5)

        for scope, expected in (
            (Scope.URGENT, ["a minute ago"]),
            (
                Scope.UNUSUAL,
                ["a minute ago", "before that", "yesterday", "hour ago"],
            ),
        ):
            with self.subTest(scope):
                chosen = worklist.choose(CAMERAS, 10, (), scope)
                self.assertEqual([recording.id for recording in chosen], expected)

    def test_tells_how_remarkable_it_gets(self) -> None:
        self.assertEqual(worklist.find_rating(CAMERAS, ()), 0)
        self.add_recording("done", 15, 0)
        self.add_recording("silent", 15, None)
        self.add_recording("too old", 2 * DAY + 60, 9)
        self.add_recording("not wanted", 15, 8, "flo")
        self.assertEqual(worklist.find_rating(CAMERAS, ()), 0)
        self.add_recording("now", 15, 2.5)
        self.add_recording("hour ago", 3600, 3.5)
        self.assertEqual(worklist.find_rating(CAMERAS, ()), 3.5)
        self.assertEqual(worklist.find_rating(CAMERAS, ("hour ago",)), 2.5)

    def test_leaves_out_what_nobody_has_to_listen_to(self) -> None:
        self.add_recording("done", 15, 0)
        self.add_recording("silent", 15, None)
        self.add_recording("ordinary", 3600, 1.9)
        self.add_recording("too old", 2 * DAY + 60, 9)
        self.add_recording("not wanted", 15, 9, "flo")
        self.assertEqual(self.choose(), [])
        self.assertEqual(worklist.count_waiting(CAMERAS), 0)
        self.assertEqual(worklist.count_waiting([]), 0)

    def test_looks_up_what_waits_instead_of_reading_everything(self) -> None:
        since = time.time() - DAY
        query = Recordings.select(Recordings.id).where(
            worklist.IS_WAITING, Recordings.start_time > since
        )
        sql, params = query.sql()
        [*_, plan] = self.db.execute_sql(f"EXPLAIN QUERY PLAN {sql}", params).fetchone()
        self.assertIn("recordings_sound", plan)
        # the order of the two decides what the database can use
        self.assertEqual(query.order_by(SQL("sound")).count(), 0)

    def test_notes_what_was_heard(self) -> None:
        for id in ("nothing", "something", "faint", "measured", "measured nothing"):
            self.add_recording(id, 60, 3.5, level=-28)

        worklist.finish("nothing", None, False)
        worklist.finish("something", -21.6, False)
        worklist.finish("faint", -0.2, False)
        worklist.finish("measured", -21.6, True)
        worklist.finish("measured nothing", None, True)
        self.assertEqual(
            self.get_levels(),
            {
                # nothing keeps it if nothing moves, either
                "nothing": (0, 0),
                "something": (0, -22),
                "faint": (0, -1),
                # the server has measured that itself
                "measured": (0, -28),
                "measured nothing": (0, -28),
            },
        )

    def test_keeps_recordings_with_a_sound_that_others_know(self) -> None:
        self.add_recording("with alarm", 60, 3.5, level=-28)
        self.add_recording("with end of it", 50, 3.5, level=-28)
        self.add_recording("later", 40, 3.5, level=-28)
        self.add_recording("elsewhere", 60, 3.5, "garden", level=-28)
        self.add_event("alarm", "fire_alarm", 55, 42)

        for id in ("with alarm", "with end of it", "later", "elsewhere"):
            worklist.finish(id, None, False)

        self.assertEqual(
            self.get_levels(),
            {
                "with alarm": (0, -28),
                "with end of it": (0, -28),
                "later": (0, 0),
                "elsewhere": (0, 0),
            },
        )

    def test_an_object_is_no_sound(self) -> None:
        self.add_recording("with person", 60, 3.5, level=-28)
        self.add_event("person", "person", 55, 42, type="object")
        worklist.finish("with person", None, False)
        self.assertEqual(self.get_levels(), {"with person": (0, 0)})

    def test_gives_up_in_time(self) -> None:
        self.add_recording("fresh", 300, 0.5)
        self.add_recording("ordinary", 700, 1.9)
        self.add_recording("unusual", DAY, 2.1, level=-30)
        self.add_recording("old", 2 * DAY + 60, 3.1, level=-30)
        self.add_recording("old and measured", 2 * DAY + 60, 3.1, "flo", level=-30)
        self.add_recording("old with a sound", 2 * DAY + 90, 3.1, "garden", level=-30)
        self.add_recording("old and done", 2 * DAY + 60, 0, level=-25)
        self.add_event("alarm", "fire_alarm", 2 * DAY + 85, 2 * DAY + 70, "garden")
        worklist.tidy_up(["flo"])
        self.assertEqual(
            self.get_levels(),
            {
                "fresh": (0.5, 0),
                "ordinary": (0, 0),
                "unusual": (2.1, -30),
                "old": (0, 0),
                "old and measured": (0, -30),
                "old with a sound": (0, -30),
                "old and done": (0, -25),
            },
        )

    def test_keeps_nothing_else_once_a_sound_is_over(self) -> None:
        self.add_event("alarm", "fire_alarm", 1015, None)
        self.add_recording("with alarm", 1020, 3.5, level=-28)
        self.add_recording("later", 1010, 3.5, level=-29)
        self.add_recording("nobody has heard it", 1000, 3.5, level=-29)
        self.add_recording("measured", 1010, 0, "flo", level=-50)
        self.add_event("bark", "bark", 1015, 1012, "flo")
        # others have measured that when they were still allowed to
        self.add_recording("on its own", 5000, 0, level=-50)
        kept = {
            "with alarm": (0, -28),
            "later": (0, -29),
            "nobody has heard it": (3.5, -29),
            "measured": (0, -50),
            "on its own": (0, -50),
        }

        for id in ("with alarm", "later"):
            # as far as anybody knows, it still goes on
            worklist.finish(id, None, False)

        worklist.tidy_up(["flo"])
        self.assertEqual(self.get_levels(), kept)
        Event.update(end_time=Event.start_time + 3).execute()
        worklist.tidy_up(["flo"])
        self.assertEqual(self.get_levels(), kept | {"later": (0, 0)})


class TestHttpSounds(SoundsTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.client = self.open_app(listen=["bark", "siren", "shatter", "co_alarm"])

    def get_next(self, page: str = "phone") -> tuple[dict[str, Any], list[bytes]]:
        response = self.client.post("/sounds/next", json={"page": page})
        self.assertEqual(response.status_code, 200)
        return unpack(response.content)

    def assert_nothing_to_do(self, reason: Reason, page: str = "phone") -> None:
        response = self.client.post("/sounds/next", json={"page": page})
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.headers["X-Reason"], reason)

    def answer(
        self, id: str, *recordings: Any, page: str = "phone", **body: Any
    ) -> int:
        return self.client.post(
            f"/sounds/{id}",
            json={"page": page, "model": "abc", "recordings": recordings, **body},
        ).status_code

    def test_hands_out_sound_without_telling_where_and_when_it_was(self) -> None:
        self.add_recording("one", 30)
        self.add_recording("two", 20)
        header, sounds = self.get_next()
        self.assertEqual(
            header,
            {
                "id": header["id"],
                "classes": {
                    "bark": [75, 76, 77, 78],
                    "siren": [323, 324, 325, 396, 397],
                    "shatter": [443],
                },
                "recordings": [
                    {
                        "size": len(sound),
                        "limits": {"bark": 0.12, "siren": 0.3, "shatter": 0.02},
                    }
                    for sound in sounds
                ],
            },
        )
        # both start with a frame of AAC
        self.assertEqual([sound[:2] for sound in sounds], [b"\xff\xf1"] * 2)
        self.assertGreater(len(sounds[0]), 1000)

    def test_hands_out_less_to_who_has_little_time(self) -> None:
        self.add_recording("one", 30)
        brief = {"page": "phone", "brief": True}
        response = self.client.post("/sounds/next", json=brief)
        self.assertEqual(response.headers["X-Reason"], "done")
        self.add_recording("two", 20, 4)
        response = self.client.post("/sounds/next", json=brief)
        self.assertEqual(len(unpack(response.content)[0]["recordings"]), 1)

    def test_dull_microphones_have_their_own_limits(self) -> None:
        self.add_recording("like a telephone", 30, sound_rate=8000)
        header, _ = self.get_next()
        self.assertEqual(header["recordings"][0]["limits"]["shatter"], 0.005)

    def test_turns_answers_into_sounds_in_the_order_of_their_time(self) -> None:
        self.add_recording("older", 40, 2)
        self.add_recording("newer", 30, 1)
        header, _ = self.get_next()
        status = self.answer(
            header["id"],
            {
                "loudness": -18.2,
                "sounds": {
                    "siren": [0.65, 4, 9],
                    "bark": [0.9, 1.5, 3],
                    # too unlikely
                    "shatter": [0.01, 2, 3],
                    # nobody wants to know that
                    "speech": [1, 0, 10],
                },
            },
            {"loudness": -50, "sounds": {}},
        )
        self.assertEqual(status, 200)
        [found] = self.kept
        start = self.now - 40
        self.assertEqual(
            [
                (camera, loudness, sound.label, sound.start - start, sound.end - start)
                for camera, sound, loudness in found
            ],
            [
                ("front_door", -18.2, "bark", 1.5, 3.0),
                ("front_door", -18.2, "siren", 4.0, 9.0),
            ],
        )
        bark, siren = (heard.sound.score for heard in found)
        self.assertTrue(0.6 < siren < bark < 1)
        self.assertEqual(self.get_levels(), {"older": (0, -18), "newer": (0, 0)})
        # it has listened to everything
        self.assert_nothing_to_do(Reason.DONE)

    def test_sounds_end_with_the_recording(self) -> None:
        self.add_recording("one", 30)
        header, _ = self.get_next()
        self.answer(
            header["id"], {"loudness": -18, "sounds": {"bark": [0.9, 9.5, 12.5]}}
        )
        [[(_, sound, _)]] = self.kept
        self.assertAlmostEqual(sound.end - sound.start, 10.176 - 9.5, 3)

    def test_recordings_that_cant_be_decoded_dont_come_again(self) -> None:
        self.add_recording("one", 30)
        header, _ = self.get_next()
        self.assertEqual(self.answer(header["id"], None), 200)
        self.assertEqual(self.kept, [])
        self.assertEqual(self.get_levels(), {"one": (0, 0)})

    def test_keeps_the_loudness_that_the_server_has_measured(self) -> None:
        self.app.frigate_config.cameras["front_door"].audio.enabled = True
        self.add_recording("one", 30, level=-33)
        header, _ = self.get_next()
        self.answer(header["id"], {"loudness": -18, "sounds": {"bark": [0.9, 1, 2]}})
        self.assertEqual(self.get_levels(), {"one": (0, -33)})

    def test_each_recording_goes_to_one_device(self) -> None:
        for number in range(recognizer.MAX_RECORDINGS + 2):
            self.add_recording(str(number), 20 + 10 * number)

        phone, _ = self.get_next("phone")
        tablet, _ = self.get_next("tablet")
        self.assertEqual(len(phone["recordings"]), recognizer.MAX_RECORDINGS)
        self.assertEqual(len(tablet["recordings"]), 2)
        self.assert_nothing_to_do(Reason.DONE, "desk")

        # nobody can answer for somebody else
        nothing = {"loudness": -50, "sounds": {}}
        self.assertEqual(self.answer(phone["id"], *[nothing] * 6, page="desk"), 404)
        # somebody who leaves gives back what they have got
        self.client.post("/sounds/leave", json={"page": "phone"})
        self.assertEqual(self.answer(phone["id"], *[nothing] * 6), 404)
        desk, _ = self.get_next("desk")
        self.assertEqual(len(desk["recordings"]), recognizer.MAX_RECORDINGS)
        # and so does somebody who asks for more without an answer
        again, _ = self.get_next("tablet")
        self.assertEqual(len(again["recordings"]), 2)
        self.assertEqual(
            self.answer(tablet["id"], nothing, nothing, page="tablet"), 404
        )
        self.assertEqual(self.answer(again["id"], nothing, nothing, page="tablet"), 200)

    def test_others_take_over_after_a_while(self) -> None:
        self.add_recording("one", 30)
        nothing = {"loudness": -50, "sounds": {}}

        with patch.object(self.app.sound_recognizer.desk, "max_time", -1):
            header, _ = self.get_next()

        other, _ = self.get_next("tablet")
        self.assertEqual(self.answer(header["id"], nothing), 404)
        self.assertEqual(self.answer(other["id"], nothing, page="tablet"), 200)

    def test_only_takes_what_it_has_asked_for(self) -> None:
        self.add_recording("one", 30)
        header, _ = self.get_next()
        nothing = {"loudness": -50, "sounds": {}}
        id = header["id"]
        self.assertEqual(self.answer("another", nothing), 404)
        self.assertEqual(self.answer(id, nothing, nothing), 404)
        self.assertEqual(self.answer(id, nothing, model="old"), 404)

        for wrong in (
            {"loudness": -50},
            {"loudness": -50, "sounds": {"music": [1, 0, 1]}},
            {"loudness": -50, "sounds": {"bark": [1.1, 0, 1]}},
            {"loudness": -50, "sounds": {"bark": [1, 3, 1]}},
            {"loudness": -50, "sounds": {"bark": [1, -1, 1]}},
            {"loudness": -50, "sounds": {"bark": [1, 0]}},
            {"loudness": 90, "sounds": {}},
        ):
            self.assertEqual(self.answer(id, wrong), 422, wrong)

        self.assertEqual(self.answer(id, *[nothing] * 7), 422)
        # that hasn't done any harm
        self.assertEqual(self.answer(id, nothing), 200)
        self.assertEqual(self.answer(id, nothing), 404)

    def test_skips_recordings_without_readable_sound(self) -> None:
        os.remove(self.add_recording("deleted", 20, 3.5, level=-30))
        self.add_recording("incomplete", 30, sound_rate=None)

        with open(self.add_recording("cut off", 40), "r+b") as file:
            file.truncate(300)

        self.add_recording("good", 50)
        header, _ = self.get_next()
        self.assertEqual(len(header["recordings"]), 1)
        self.answer(header["id"], {"loudness": -50, "sounds": {}})
        self.assertEqual(set(self.get_levels().values()), {(0, 0)})

    def test_goes_on_if_a_whole_package_is_unreadable(self) -> None:
        for number in range(recognizer.MAX_RECORDINGS):
            os.remove(self.add_recording(f"deleted {number}", 20 + number))

        self.add_recording("good", 50)
        header, _ = self.get_next()
        self.assertEqual(len(header["recordings"]), 1)

    def test_cameras_that_are_off_or_need_no_model(self) -> None:
        self.add_recording("one", 30)
        self.add_recording("two", 30, camera="garden")
        cameras = self.app.frigate_config.cameras
        cameras["front_door"].sounds.enabled = False
        header, _ = self.get_next()
        self.assertEqual(len(header["recordings"]), 1)
        self.answer(header["id"], {"loudness": -18, "sounds": {"bark": [0.9, 1, 2]}})
        self.assertEqual(self.kept[0][0].camera, "garden")

        # the server knows the rhythm of this one by itself
        for name in ("garden", "flo"):
            cameras[name].sounds.listen = [SoundEnum.co_alarm]

        self.assert_nothing_to_do(Reason.OFF)
        self.assertFalse(self.client.get("/sounds").json()["enabled"])

    def test_nothing_to_do_without_a_model(self) -> None:
        self.add_recording("one", 30)
        self.model.return_value = None
        self.assert_nothing_to_do(Reason.OFF)
        self.assertFalse(self.client.get("/sounds").json()["available"])

    def test_tells_who_listens(self) -> None:
        self.add_recording("one", 30)
        self.add_recording("two", 3600, 5)
        expected = {
            "enabled": True,
            "available": True,
            "waiting": 2,
            "active": [],
            "lent": 0,
            "microphones": {"front_door": True, "garden": None, "flo": None},
        }
        self.assertEqual(self.client.get("/sounds").json(), expected)
        self.get_next()
        expected["active"] = ["phone"]
        self.assertEqual(self.client.get("/sounds").json(), expected)
        self.client.post("/sounds/leave", json=PAGE)
        expected["active"] = []
        self.assertEqual(self.client.get("/sounds").json(), expected)

    def test_tells_which_cameras_have_a_microphone(self) -> None:
        # somebody has turned it off in the camera, and on in the other one
        self.add_recording("one", 3600)
        self.add_recording("two", 30, None, sound_rate=None)
        self.add_recording("three", 3600, None, "garden", sound_rate=None)
        self.add_recording("four", 30, 1, "garden")
        self.assertEqual(
            self.client.get("/sounds").json()["microphones"],
            {"front_door": False, "garden": True, "flo": None},
        )
        # the small stream may come without sound
        self.add_recording("five", 10, None, "garden", sound_rate=None)
        Recordings.update(stream_type="sub").where(Recordings.id == "five").execute()
        self.assertTrue(self.client.get("/sounds").json()["microphones"]["garden"])

    def test_tells_about_the_model(self) -> None:
        with patch("frigate.api.sounds.get_sound_model", return_value=MODEL):
            self.assertEqual(self.client.get("/sounds/model").json(), MODEL)

        with patch("frigate.api.sounds.get_sound_model", return_value=None):
            self.assertEqual(self.client.get("/sounds/model").status_code, 404)

    def test_lends_recordings_for_longer(self) -> None:
        config = self.app.frigate_config
        sounds = self.app.sound_recognizer
        self.add_recording("one", 30, 3.5)
        self.add_recording("two", 20, 3.5)
        self.add_recording("bad", 15, 4.5)
        # that's only for devices
        self.add_recording("usual", 10, 1.0)
        self.assertEqual(sounds.find_rating(config), 4.5)
        self.assertEqual(sounds.find_rating(config, ["bad"]), 3.5)
        lent = sounds.lend(config, 10, ["bad"])
        self.assertEqual([wanted.recording for wanted in lent], ["one", "two"])
        # the others are taken
        self.assertEqual(sounds.find_rating(config, ["bad"]), 1)
        self.assertEqual(self.client.get("/sounds").json()["lent"], 2)
        # it only gets those that nobody has
        header, _ = self.get_next()
        self.assertEqual(len(header["recordings"]), 2)
        sounds.take_back(["one"])
        header, _ = self.get_next()
        self.assertEqual(len(header["recordings"]), 3)

        self.model.return_value = None
        self.assertEqual(sounds.lend(config, 10), [])
        self.assertEqual(sounds.find_rating(config), 0)

    def test_only_for_admins(self) -> None:
        headers = {"remote-user": "guest", "remote-role": "viewer"}

        for method, path, body in (
            ("GET", "/sounds", None),
            ("GET", "/sounds/model", None),
            ("POST", "/sounds/next", PAGE),
            ("POST", "/sounds/leave", PAGE),
            ("POST", "/sounds/abc", {**PAGE, "model": "abc", "recordings": []}),
        ):
            response = self.client.request(method, path, json=body, headers=headers)
            self.assertEqual(response.status_code, 403, path)
