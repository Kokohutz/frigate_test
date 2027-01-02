"""Tests for the names of people: which there are, giving and changing them."""

import os
from unittest.mock import Mock, patch

import cv2
import numpy as np

from frigate.comms.event_metadata_updater import EventMetadataTypeEnum
from frigate.models import (
    Appearance,
    Event,
    KnownName,
    KnownPlate,
    PlateReading,
    ReviewSegment,
    Timeline,
)
from frigate.test.http_api.base_http_test import AuthTestClient
from frigate.test.http_api.base_second_look_test import SecondLookTest
from frigate.util import file

VIEWER = {"remote-user": "guest", "remote-role": "viewer"}
KIND = EventMetadataTypeEnum.sub_label.value


class NamesTest(SecondLookTest):
    def setUp(self) -> None:
        super().setUp()
        self.enterContext(
            self.db.bind_ctx([Appearance, KnownName, KnownPlate, PlateReading])
        )
        self.start = self.record("a", 1000)
        self.publisher = Mock()
        self.clips = os.path.join(self.directory, "clips")
        self.thumbs = os.path.join(self.directory, "thumbs")
        self.cameras = ["front"]

        for name, value in (("CLIPS_DIR", self.clips), ("THUMB_DIR", self.thumbs)):
            patcher = patch.object(file, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def call(self, method: str, path: str = "/names", headers=None, **options):
        from frigate.api.auth import get_allowed_cameras_for_filter

        app = self.create_app()
        app.event_metadata_updater = self.publisher
        app.dependency_overrides[get_allowed_cameras_for_filter] = lambda: self.cameras

        with AuthTestClient(app) as client:
            return client.request(method, path, headers=headers or {}, **options)

    def known(self, **params) -> list[dict]:
        return self.call("GET", params=params).json()

    def published(self) -> list[tuple]:
        return [call.args for call in self.publisher.publish.call_args_list]

    def photograph(self, id: str, camera: str = "front", color: int = 200) -> None:
        """Save a picture in which everybody is of some color."""
        picture = np.zeros((360, 640, 3), np.uint8)
        picture[90:270, 280:350] = color
        cv2.imwrite(os.path.join(self.clips, f"{camera}-{id}-clean.webp"), picture)

    def remember(self, name: str, **fields) -> int:
        return KnownName.insert(
            {"kind": "people", "name": name, "created_at": self.now, **fields}
        ).execute()


BOX = [280 / 640, 0.25, 70 / 640, 0.5]


class TestKnownNames(NamesTest):
    def test_tells_who_was_seen_last(self) -> None:
        self.know("sam1", self.start, sub_label="Sam")
        self.know("sam2", self.start + 50, sub_label="Sam")
        # somebody at a camera that this user may not see
        self.know("ann", self.start + 90, sub_label="Ann", camera="back")
        self.know("kim", self.start + 20, sub_label="Kim")
        self.know("stranger", self.start + 60)
        self.know("rex", self.start + 70, label="dog", sub_label="Rex")
        # that's a logo, not a name
        self.know("parcel", self.start + 80, sub_label="ups")

        response = self.call("GET")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            [
                {
                    **{"kind": "people", "label": "person", "name": "Sam"},
                    **{"count": 2, "last_seen": self.start + 50, "last_id": "sam2"},
                    **{"camera": "front", "picture": None},
                },
                {
                    **{"kind": "people", "label": "person", "name": "Kim"},
                    **{"count": 1, "last_seen": self.start + 20, "last_id": "kim"},
                    **{"camera": "front", "picture": None},
                },
            ],
        )

    def test_knows_that_a_dog_can_be_taken_for_a_cat(self) -> None:
        self.know("a", self.start, label="dog", sub_label="Rex")
        self.know("b", self.start + 10, label="cat", sub_label="Rex")
        self.know("c", self.start + 20, sub_label="Sam")

        for label in ("dog", "cat", "bird"):
            (rex,) = self.known(label=label)
            self.assertEqual(
                [rex[key] for key in ("name", "kind", "count", "last_id", "label")],
                ["Rex", "animals", 2, "b", "cat"],
            )

        self.assertEqual(
            [name["name"] for name in self.known(label="all")], ["Sam", "Rex"]
        )

    def test_keeps_names_without_recordings(self) -> None:
        self.know("sam", self.start, sub_label="Sam")
        self.remember("Ann", camera="front", picture=b"x", picture_of="ann")
        self.remember("Kim", camera="back", picture=b"x", picture_of="kim")

        # what happens at the back isn't of their business
        sam, ann = self.known()
        self.assertEqual((sam["name"], ann["name"]), ("Sam", "Ann"))
        self.assertEqual(
            (ann["count"], ann["last_seen"], ann["last_id"]), (0,) + 2 * (None,)
        )
        self.assertTrue(ann["picture"].endswith("-ann"))

        # that's all there are
        self.cameras = ["front", "back"]
        self.minimal_config["cameras"] = {
            "back": self.minimal_config["cameras"].pop("front_door")
        }
        self.assertEqual([name["name"] for name in self.known()], ["Sam", "Ann", "Kim"])

    def test_makes_a_picture_of_those_from_before(self) -> None:
        self.know("sam", self.start, sub_label="Sam", data={"box": BOX})
        self.photograph("sam")
        self.remember("Sam")
        (sam,) = self.known()
        self.assertTrue(sam["picture"].endswith("-sam"))


class TestSightings(NamesTest):
    def look(self, **params) -> tuple[int, list[str]]:
        found = self.call("GET", "/names/sightings", params=params).json()
        return found["total"], [sighting["id"] for sighting in found["sightings"]]

    def test_tells_when_somebody_was_there(self) -> None:
        for i in range(5):
            self.know(f"sam{i}", self.start + i, sub_label="Sam")

        self.know("ann", self.start + 9, sub_label="Ann, Sam")
        self.know("stranger", self.start + 7)
        self.know("hidden", self.start + 8, camera="back")
        self.know("car", self.start + 6, label="car")

        self.assertEqual(self.look(name="Sam", limit=2), (5, ["sam4", "sam3"]))
        self.assertEqual(
            self.look(name="Sam", limit=9, before=self.start + 3),
            (5, ["sam2", "sam1", "sam0"]),
        )
        self.assertEqual(self.look(name="Ann, Sam"), (1, ["ann"]))
        # those without a name
        self.assertEqual(self.look(), (1, ["stranger"]))
        self.assertEqual(self.look(label="truck"), (1, ["car"]))
        self.assertEqual(
            self.call("GET", "/names/sightings", params={"limit": 0}).status_code, 422
        )

    def test_tells_who_got_the_name_by_themselves(self) -> None:
        for i, score in enumerate((1.0, 0.93, None)):
            data = {} if score is None else {"sub_label_score": score}
            self.know(f"sam{i}", self.start + i, sub_label="Sam", data=data)

        self.know("ann", self.start, sub_label="Ann", data={"sub_label_score": 0.9})
        self.assertEqual(self.look(name="Sam", by_itself=True), (1, ["sam1"]))
        found = self.call("GET", "/names/sightings", params={"name": "Sam"}).json()
        self.assertEqual(
            [(one["id"], one["score"]) for one in found["sightings"]],
            [("sam2", None), ("sam1", 0.93), ("sam0", 1.0)],
        )

    def test_hands_them_out_one_part_after_another(self) -> None:
        # the last two of the first part came with somebody else
        for i, moment in enumerate([9, 8, 7, 7, 7, 3, 2]):
            self.know(f"id{i}", self.start + moment)

        parts = []
        before = None

        while not parts or before is not None:
            params = {"limit": 3} | ({} if before is None else {"before": before})
            found = self.call("GET", "/names/sightings", params=params).json()
            self.assertEqual(found["total"], 7)
            parts.append([sighting["id"] for sighting in found["sightings"]])
            before = found["next"]

        self.assertEqual(parts, [["id0", "id1", "id2", "id3", "id4"], ["id5", "id6"]])


class TestGivingNames(NamesTest):
    def give(self, ids: list[str], name: str, headers=None, **more):
        body = {"ids": ids, "name": name, **more}
        return self.call("POST", json=body, headers=headers)

    def test_names_several_at_once(self) -> None:
        self.know("a", self.start)
        self.know("b", self.start, camera="back")

        # still in the picture
        self.know("c", self.start, end_time=None)

        # one was deleted since, and one is there twice
        response = self.give(["a", "b", "gone", "a", "c"], "  Sam ")

        answer = response.json()
        [former] = answer.pop("former")
        self.assertEqual(answer, {"success": True, "count": 3})
        self.assertEqual(sorted(former.pop("ids")), ["a", "b", "c"])
        self.assertEqual(former, {"name": "", "scores": {}})
        self.assertEqual(self.published(), [(("c", "Sam", 1.0), KIND)])
        self.assertEqual(KnownName.get().name, "Sam")
        # that's already saved
        self.assertEqual(
            (self.known()[0]["name"], self.known()[0]["count"]), ("Sam", 2)
        )

        for event in Event.select():
            self.assertEqual(event.sub_label, "Sam")
            self.assertEqual(event.data["sub_label_score"], 1.0)
            self.assertEqual(event.data["type"], "object")

    def test_shows_them_where_they_are_largest(self) -> None:
        self.know("small", self.start, data={"box": [0.1, 0.1, 0.05, 0.1]})
        self.know("large", self.start, data={"box": BOX})
        self.know("nothing", self.start, data={"box": [0, 0, 1, 1]}, has_snapshot=False)
        self.photograph("small", color=50)
        self.photograph("large")
        self.give(["small", "nothing", "large"], "Sam")

        sam = KnownName.get()
        self.assertEqual((sam.picture_of, sam.camera), ("large", "front"))
        # another day, another place
        self.know("later", self.start, camera="back", data={"box": [0, 0, 1, 1]})
        self.photograph("later", "back")
        self.give(["later"], "Sam")
        self.assertEqual(KnownName.get().picture_of, "large")

        picture = self.known()[0]["picture"] if self.known() else f"{sam.id}-large"
        path = f"/names/{picture}/picture.webp"
        response = self.call("GET", path)
        self.assertEqual(response.headers["content-type"], "image/webp")
        head = cv2.imdecode(np.frombuffer(response.content, np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(head.shape, (192, 192, 3))
        # the head is at the top, with a bit of what's next to it
        self.assertGreater(head[100, 96].min(), 150)
        self.assertLess(head[100, 3].max(), 60)

        for wrong in ("99-large", "x", "-", "1.5"):
            self.assertEqual(
                self.call("GET", f"/names/{wrong}/picture.webp").status_code, 404
            )

        self.cameras = ["other"]
        self.assertEqual(self.call("GET", path).status_code, 404)

    def test_takes_a_name_away(self) -> None:
        self.know("a", self.start, sub_label="Sam", data={"sub_label_score": 0.8})
        self.know("b", self.start, sub_label="Sam", end_time=None)
        self.assertEqual(self.give(["a", "b"], " ").status_code, 200)
        self.assertEqual(self.published(), [(("b", None, None), KIND)])
        self.assertEqual(KnownName.select().count(), 0)
        event = Event.get_by_id("a")
        self.assertEqual((event.sub_label, event.data), (None, {}))

    def test_a_name_can_be_less_certain(self) -> None:
        """They had got it by themselves, and somebody has changed it by mistake."""
        for id in ("sam1", "sam2"):
            self.know(id, self.start, sub_label="Ben")

        scores = {"sam1": 0.93, "other": 0.5}
        response = self.give(["sam1", "sam2"], "Sam", is_undo=True, scores=scores)
        self.assertEqual(response.status_code, 200)
        found = self.call("GET", "/names/sightings", params={"name": "Sam"}).json()
        self.assertEqual(
            {one["id"]: one["score"] for one in found["sightings"]},
            {"sam1": 0.93, "sam2": 1.0},
        )

        for score in (0, 1.1):
            response = self.give(["sam1"], "Sam", scores={"sam1": score})
            self.assertEqual(response.status_code, 422)

    def test_tells_how_to_take_it_back(self) -> None:
        self.know("a", self.start, sub_label="Ben", data={"sub_label_score": 0.93})
        self.know("b", self.start, sub_label="Ben", data={"sub_label_score": 1.0})
        self.know("c", self.start, sub_label="Kim", data={"sub_label_score": 1.0})
        self.know("d", self.start)
        before = self.describe_all()

        former = self.give(["a", "b", "c", "d"], "Sam").json()["former"]
        self.assertEqual(
            {one["name"]: (sorted(one["ids"]), one["scores"]) for one in former},
            {"Ben": (["a", "b"], {"a": 0.93}), "Kim": (["c"], {}), "": (["d"], {})},
        )
        self.assertNotEqual(self.describe_all(), before)

        for one in former:
            self.assertEqual(self.give(**one, is_undo=True).status_code, 200)

        self.assertEqual(self.describe_all(), before)

    def describe_all(self) -> dict[str, tuple[str | None, float | None]]:
        """Get the name of each tracked object, and how certain that is."""
        found = {}

        for name in ("Ben", "Kim", "Sam", ""):
            params = {"name": name}
            answer = self.call("GET", "/names/sightings", params=params).json()
            found.update(
                {one["id"]: (name, one["score"]) for one in answer["sightings"]}
            )

        return found

    def test_refuses_what_cannot_be(self) -> None:
        self.assertEqual(self.give(["gone"], "Sam").status_code, 404)
        self.assertEqual(self.give([], "Sam").status_code, 422)
        self.assertEqual(self.give(["a"], "x" * 101).status_code, 422)
        self.assertEqual(self.give(["a"] * 1001, "Sam").status_code, 422)
        self.publisher.publish.assert_not_called()

    def test_is_only_for_admins(self) -> None:
        self.know("a", self.start, sub_label="Kim")
        self.assertEqual(self.give(["a"], "Sam", headers=VIEWER).status_code, 403)

        for path, body in (
            ("rename", {"new_name": "Sam"}),
            ("forget", {}),
            ("picture", {"id": "a"}),
        ):
            body = {"label": "person", "name": "Kim", **body}
            response = self.call("POST", f"/names/{path}", json=body, headers=VIEWER)
            self.assertEqual(response.status_code, 403, path)

        self.publisher.publish.assert_not_called()
        self.assertEqual(Event.get().sub_label, "Kim")

    def test_remembers_names_from_elsewhere(self) -> None:
        self.know("a", self.start)

        for name, score in (("Sam", None), ("Kim", 0.7), ("ups", None), ("", None)):
            body = {"subLabel": name, **({"subLabelScore": score} if score else {})}
            response = self.call("POST", "/events/a/sub_label", json=body)
            self.assertEqual(response.status_code, 200)

        # a model has recognized Kim
        self.assertEqual([row.name for row in KnownName.select()], ["Sam"])


class TestChangingNames(NamesTest):
    def setUp(self) -> None:
        super().setUp()
        given = {"type": "object", "sub_label_score": 1.0}
        self.know("sam1", self.start, sub_label="Sam", data=given)
        # still in the picture
        still = {"end_time": None, "data": {**given, "box": BOX}}
        self.know("sam2", self.start + 5, sub_label="Sam", **still)
        self.know("dog", self.start, sub_label="Sam", label="dog", data=given)
        self.know("ann", self.start, sub_label="Ann", data=given)

        for id in ("sam1", "dog"):
            Timeline.insert(
                timestamp=self.start,
                camera="front",
                source="tracked_object",
                source_id=id,
                class_type="visible",
                data={"label": "person", "sub_label": ["Sam", 0.8]},
            ).execute()

        self.review("both", ["sam1", "ann"], ["Sam", "Ann"])
        self.review("dog", ["sam2", "dog"], ["Sam"])
        self.review("old", ["sam1", "gone"], ["Sam", "Kim"])
        self.review("other", ["ann"], ["Ann"])

    def review(self, id: str, ids: list[str], names: list[str]) -> None:
        ReviewSegment.insert(
            id=id,
            camera="front",
            start_time=self.start,
            end_time=self.start + 20,
            severity="alert",
            thumb_path=id,
            data={
                "detections": ids,
                "objects": ["person-verified"],
                "sub_labels": names,
            },
        ).execute()

    def test_corrects_a_mistake(self) -> None:
        # it wasn't Sam, but Ann
        response = self.call("POST", json={"ids": ["sam1"], "name": "Ann"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.names()["sam1"], "Ann")
        self.assertEqual(self.timeline()["sam1"]["sub_label"], ["Ann", 1.0])
        self.assertEqual(
            self.reviews(),
            {"both": ["Ann"], "dog": ["Sam"], "old": ["Ann", "Kim"], "other": ["Ann"]},
        )

        # nobody knows them
        self.call("POST", json={"ids": ["sam1", "ann"], "name": ""})
        self.assertEqual(self.reviews()["both"], [])
        self.assertEqual(self.objects()["both"], ["person", "person"])
        self.assertEqual(self.reviews()["old"], ["Kim"])
        self.assertNotIn("sub_label", self.timeline()["sam1"])

    def test_shows_nobody_as_somebody_else(self) -> None:
        """The picture of somebody has turned out to be one of somebody else."""

        def pictures() -> dict[str, str | None]:
            return {row.name: row.picture_of for row in KnownName.select()}

        for i, id in enumerate(("sam3", "sam4")):
            self.know(id, self.start + 9 + i, sub_label="Sam", data={"box": BOX})
            self.photograph(id)

        self.remember("Sam", picture=b"ann", picture_of="sam3")
        self.call("POST", json={"ids": ["sam3"], "name": "Ann"})
        self.assertEqual(pictures(), {"Sam": None, "Ann": "sam3"})
        # there's another one where they were seen
        self.known()
        self.assertEqual(pictures(), {"Sam": "sam4", "Ann": "sam3"})

    def test_somebody_takes_a_mistake_back(self) -> None:
        def give(name: str, **more) -> None:
            body = {"ids": ["sam1"], "name": name, **more}
            self.assertEqual(self.call("POST", json=body).status_code, 200)

        def known() -> set[str]:
            return {row.name for row in KnownName.select()}

        self.remember("Kim", created_at=self.now - 3600)
        give("Sma")
        self.assertEqual(known(), {"Kim", "Sma"})
        # nobody was ever called that
        give("Sam", is_undo=True)
        self.assertEqual(known(), {"Kim", "Sam"})
        self.assertEqual(self.names()["sam1"], "Sam")
        # she wasn't seen for a long time, but she's known
        give("Kim")
        give("Sam", is_undo=True)
        self.assertEqual(known(), {"Kim", "Sam"})
        # somebody has given two of them the name
        give("Ann")
        give("Sam", is_undo=True)
        self.assertEqual(known(), {"Kim", "Sam", "Ann"})
        # that's no mistake, only one of them was somebody else
        give("Tim")
        give("Sam")
        self.assertEqual(known(), {"Kim", "Sam", "Ann", "Tim"})

    def change(self, path: str, name: str, label: str = "person", **more):
        return self.call(
            "POST", f"/names/{path}", json={"label": label, "name": name, **more}
        )

    def names(self) -> dict[str, str | None]:
        return {event.id: event.sub_label for event in Event.select()}

    def objects(self) -> dict[str, list[str]]:
        return {row.id: row.data["objects"] for row in ReviewSegment.select()}

    def timeline(self) -> dict[str, dict]:
        rows = Timeline.select(Timeline.source_id, Timeline.data).tuples()
        return {id: data for id, data in rows}

    def reviews(self) -> dict[str, list[str]]:
        rows = ReviewSegment.select()
        return {row.id: sorted(row.data["sub_labels"]) for row in rows}

    def test_renames_somebody_everywhere(self) -> None:
        self.remember("Sam", picture=b"x", picture_of="sam1")
        response = self.change("rename", "Sam", new_name=' Zoë "Z" ')

        self.assertEqual(response.json(), {"success": True, "count": 2})
        new = 'Zoë "Z"'
        self.assertEqual(
            self.names(), {"sam1": new, "sam2": new, "dog": "Sam", "ann": "Ann"}
        )
        self.assertEqual(
            self.reviews(),
            {
                "both": ["Ann", new],
                # that's also the name of the dog
                "dog": ["Sam", new],
                "old": ["Kim", new],
                "other": ["Ann"],
            },
        )
        self.assertEqual(
            {id: data["sub_label"] for id, data in self.timeline().items()},
            {"sam1": [new, 0.8], "dog": ["Sam", 0.8]},
        )
        self.assertEqual(Event.get_by_id("sam1").data["sub_label_score"], 1.0)
        # only the one that's still there is known elsewhere
        self.assertEqual(self.published(), [(("sam2", new, 1.0), KIND)])
        self.assertEqual([row.name for row in KnownName.select()], [new])
        # and once more
        self.assertEqual(self.change("rename", new, new_name="Sam").status_code, 200)
        self.assertEqual(self.reviews()["dog"], ["Sam"])

    def test_makes_one_out_of_two(self) -> None:
        self.remember("Sam", picture=b"sam", picture_of="sam1", camera="front")
        self.remember("Ann")
        self.assertEqual(self.change("rename", "Sam", new_name="Ann").status_code, 200)
        self.assertEqual(self.names()["sam1"], "Ann")
        self.assertEqual(self.reviews()["both"], ["Ann"])
        (row,) = KnownName.select()
        self.assertEqual(
            (row.name, bytes(row.picture), row.picture_of, row.camera),
            ("Ann", b"sam", "sam1", "front"),
        )

    def test_keeps_the_picture_of_the_other_one(self) -> None:
        self.remember("Sam", picture=b"sam", picture_of="sam1")
        self.remember("Ann", picture=b"ann", picture_of="ann")
        self.change("rename", "Sam", new_name="Ann")
        self.assertEqual(KnownName.get().picture_of, "ann")

    def test_forgets_somebody(self) -> None:
        self.remember("Sam")
        self.assertEqual(self.change("forget", "Sam").json()["count"], 2)
        self.assertEqual(
            self.names(), {"sam1": None, "sam2": None, "dog": "Sam", "ann": "Ann"}
        )
        self.assertEqual(
            self.reviews(),
            {"both": ["Ann"], "dog": ["Sam"], "old": ["Kim"], "other": ["Ann"]},
        )
        objects = self.objects()
        self.assertCountEqual(objects["both"], ["person", "person-verified"])
        self.assertCountEqual(objects["dog"], ["person", "dog-verified"])
        # nobody knows what the one was that's gone
        self.assertEqual(objects["old"], ["person-verified"])
        self.assertNotIn("sub_label_score", Event.get_by_id("sam1").data)
        self.assertEqual(Event.get_by_id("sam1").data["type"], "object")
        self.assertNotIn("sub_label", self.timeline()["sam1"])
        self.assertEqual(self.published(), [(("sam2", None, None), KIND)])
        self.assertEqual(KnownName.select().count(), 0)

    def test_knows_whom_it_does_not_know(self) -> None:
        self.assertEqual(self.change("forget", "Kim").status_code, 404)
        self.assertEqual(self.change("rename", "Kim", new_name="Sam").status_code, 404)
        self.assertEqual(self.change("rename", "Sam", new_name=" ").status_code, 422)
        self.assertEqual(self.change("rename", "Sam", new_name="").status_code, 422)
        # nothing is left of their recordings
        self.remember("Kim")
        self.assertEqual(
            self.change("rename", "Kim", new_name="Tim").json(),
            {"success": True, "count": 0},
        )
        self.assertEqual(KnownName.get().name, "Tim")
        self.assertEqual(self.change("rename", "Tim", new_name="Tim").status_code, 200)
        self.assertEqual(self.change("forget", "Tim").status_code, 200)

    def test_shows_them_the_way_somebody_likes(self) -> None:
        self.remember("Sam", picture=b"sam", picture_of="sam1")

        def choose(id: str):
            return self.call("POST", "/names/picture", json={"id": id})

        self.assertEqual(choose("gone").status_code, 404)
        # there's no picture
        self.assertEqual(choose("sam2").status_code, 404)
        self.photograph("sam2")
        self.assertEqual(choose("sam2").status_code, 200)
        self.assertEqual(KnownName.get().picture_of, "sam2")
        self.know("stranger", self.start)
        self.photograph("stranger")
        self.assertEqual(choose("stranger").status_code, 404)
