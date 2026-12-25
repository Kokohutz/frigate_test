"""Tests for the objects in recordings: which are known, and saving more of them."""

import os

import cv2

from frigate.models import Event, Recordings, ReviewSegment
from frigate.test.http_api.base_http_test import AuthTestClient
from frigate.test.http_api.base_second_look_test import SecondLookTest

VIEWER = {"remote-user": "guest", "remote-role": "viewer"}


class ObjectsTest(SecondLookTest):
    def setUp(self) -> None:
        super().setUp()
        self.start = self.record("a", 1000)

    def request(self, method: str, camera: str = "front", headers=None, **options):
        app = self.create_app()
        app.second_look = self.second_look

        with AuthTestClient(app) as client:
            return client.request(
                method, f"/{camera}/objects", headers=headers or {}, **options
            )


class TestKnownObjects(ObjectsTest):
    def get(self, after: float, before: float, **options):
        return self.request("GET", params={"after": after, "before": before}, **options)

    def test_tells_where_objects_went(self) -> None:
        self.know("walker", self.start, sub_label="Sam")
        self.know("elsewhere", self.start, camera="back")
        self.know("before", self.start - 100)
        self.know(
            "sound", self.start, label="bark", data={"type": "audio", "score": 0.9}
        )

        response = self.get(self.start + 5, self.start + 60)

        self.assertEqual(response.status_code, 200)
        [walker] = response.json()
        path = walker.pop("path")
        self.assertEqual(
            walker,
            {
                "id": "walker",
                "label": "person",
                "name": "Sam",
                "start_time": self.start,
                "end_time": self.start + 9,
                "found_by": None,
                "unusual": None,
            },
        )
        self.assertEqual(path[0], [[0.1, 0.5], self.start])
        self.assertEqual(len(path), 10)

    def test_tells_what_was_unusual(self) -> None:
        unusual = {
            "reason": "stay",
            "time": 5.0,
            "days": 28,
            "seen": None,
            "usual": 20.5,
        }
        self.know("waits", self.start, data={"type": "object", "unusual": unusual})

        [waits] = self.get(self.start, self.start + 1).json()

        self.assertEqual(waits["unusual"], unusual)

    def test_recognizes_license_plates(self) -> None:
        self.know(
            "car",
            self.start,
            label="car",
            data={"type": "object", "recognized_license_plate": "ABC123"},
        )

        [car] = self.get(self.start, self.start + 1).json()

        self.assertEqual((car["name"], car["path"]), ("ABC123", []))

    def test_still_there(self) -> None:
        self.know("parked", self.start - 5000, end_time=None)

        [parked] = self.get(self.start, self.start + 10).json()

        self.assertIsNone(parked["end_time"])

    def test_has_never_moved(self) -> None:
        self.know(
            "statue",
            self.start,
            data={"type": "object", "box": [0.2, 0.3, 0.1, 0.4], "path_data": []},
        )

        [statue] = self.get(self.start, self.start + 1).json()

        [[place, time]] = statue["path"]
        self.assertEqual(time, self.start)
        self.assertAlmostEqual(place[0], 0.25)
        self.assertAlmostEqual(place[1], 0.7)

    def test_refuses_impossible_times(self) -> None:
        for after, before in (
            (self.start, self.start - 1),
            (self.start - 90_001, self.start),
        ):
            self.assertEqual(self.get(after, before).status_code, 400)

        self.assertEqual(self.get("nan", self.start).status_code, 422)

    def test_viewers_only_see_their_cameras(self) -> None:
        self.minimal_config["auth"] = {"roles": {"garden": ["back"]}}

        for role, status in (("viewer", 200), ("garden", 403)):
            response = self.get(
                self.start,
                self.start + 1,
                headers={"remote-user": "guest", "remote-role": role},
            )
            self.assertEqual(response.status_code, status)


class TestSaveObject(ObjectsTest):
    def save(
        self,
        label="person",
        y=0.5,
        start=None,
        seconds=range(10),
        id=None,
        **options,
    ):
        start = self.start if start is None else start
        sightings = [
            [start + i, 0.6, 0.07 + 0.08 * i, y - 0.3, 0.13 + 0.08 * i, y]
            for i in seconds
        ]
        return self.request(
            "POST", json={"label": label, "sightings": sightings, "id": id}, **options
        )

    def test_saves_an_object(self) -> None:
        response = self.save()

        self.assertEqual(response.status_code, 200)
        event = Event.get()
        self.assertEqual(response.json(), {"success": True, "id": event.id})
        self.assertEqual((event.camera, event.label), ("front", "person"))
        self.assertEqual(
            (event.start_time, event.end_time), (self.start, self.start + 9)
        )
        self.assertTrue(event.has_clip and event.has_snapshot)
        self.assertEqual(event.data["found_by"], "second_look")
        self.assertEqual(ReviewSegment.get().data["detections"], [event.id])
        self.assertEqual(Recordings.get().objects, 1)
        picture = cv2.imread(
            os.path.join(self.directory, "clips", f"front-{event.id}-clean.webp")
        )
        self.assertEqual(picture.shape, (360, 640, 3))
        self.second_look.publisher.publish.assert_called_once_with(
            (event.id, "front", True)
        )

    def test_saves_whatever_the_settings_say(self) -> None:
        # nothing at the front is worth an alert, a detection or a snapshot
        review = {"enabled": False}
        self.minimal_config["review"] = {"alerts": review, "detections": review}
        self.minimal_config["snapshots"] = {"enabled": False}

        self.assertEqual(self.save().status_code, 200)

        event = Event.get()
        self.assertTrue(event.has_clip and event.has_snapshot)
        self.assertEqual(ReviewSegment.select().count(), 0)

    def test_saves_only_once(self) -> None:
        first = self.save().json()
        self.assertEqual(self.save().json(), first)
        self.assertEqual(Event.select().count(), 1)

        # somebody else at the same time
        self.assertNotEqual(self.save(y=0.9).json(), first)
        self.assertEqual(Event.select().count(), 2)

    def test_goes_on_after_it_was_saved(self) -> None:
        first = self.save(seconds=range(4, 6)).json()

        self.assertEqual(self.save(seconds=range(2, 10)).json(), first)

        event = Event.get()
        self.assertEqual(
            (event.start_time, event.end_time), (self.start + 2, self.start + 9)
        )
        self.assertEqual(
            [time for _, time in event.data["path_data"]],
            [self.start + i for i in range(2, 10)],
        )
        review = ReviewSegment.get()
        self.assertEqual(
            (review.start_time, review.end_time), (self.start + 2, self.start + 9)
        )

    def test_adds_to_a_known_object(self) -> None:
        # noticed only when it was in the middle of the picture
        self.record("b", 990)
        path = [[[0.9 + 0.01 * i, 0.5], self.start + 11 + i] for i in range(9)]
        self.know(
            "late",
            self.start + 11,
            data={"type": "object", "path_data": path, "top_score": 0.9},
        )

        self.assertEqual(self.save().json()["id"], "late")
        self.assertEqual(Event.get().start_time, self.start)

    def test_goes_on_as_the_same_one(self) -> None:
        # somebody else is at the very same place, just a bit later
        for id, end in (("lost", 3), ("other", 9)):
            path = [
                [[0.1 + 0.08 * i, 0.5], self.start + i + 0.5 * (id == "other")]
                for i in range(end + 1)
            ]
            self.know(
                id,
                self.start,
                end_time=self.start + end,
                data={"type": "object", "path_data": path, "top_score": 0.9},
            )

        self.assertEqual(self.save(id="lost").json()["id"], "lost")

        self.assertEqual(Event.get_by_id("lost").end_time, self.start + 9)
        self.assertEqual(Event.select().count(), 2)

    def test_does_not_bring_back_what_was_deleted(self) -> None:
        self.know("elsewhere", self.start, camera="back")

        for id in ("deleted", "elsewhere"):
            response = self.save(id=id)
            self.assertEqual(response.status_code, 404)
            self.assertIn("deleted", response.json()["message"])

        self.assertEqual(Event.select().count(), 1)

    def test_needs_a_recording(self) -> None:
        Recordings.delete().execute()

        response = self.save()

        self.assertEqual(response.status_code, 404)
        self.assertIn("no recording", response.json()["message"])
        self.assertEqual(Event.select().count(), 0)

    def test_refuses_what_cannot_be(self) -> None:
        self.assertEqual(self.save("dragon").status_code, 400)
        self.assertEqual(self.save(start=self.now + 1000).status_code, 400)
        self.assertEqual(self.save(camera="nowhere").status_code, 404)

        for sightings in (
            [],
            # not in the order of time
            [[2.0, 0.5, 0, 0, 1, 1], [1.0, 0.5, 0, 0, 1, 1]],
            # empty
            [[1.0, 0.5, 0.5, 0, 0.5, 1]],
            # outside of the picture
            [[1.0, 0.5, 0.5, 0, 1.5, 1]],
        ):
            response = self.request(
                "POST", json={"label": "person", "sightings": sightings}
            )
            self.assertEqual(response.status_code, 422, sightings)

        self.assertEqual(Event.select().count(), 0)

    def test_only_for_admins(self) -> None:
        self.assertEqual(self.save(headers=VIEWER).status_code, 403)
