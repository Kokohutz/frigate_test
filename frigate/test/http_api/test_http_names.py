"""Tests for the names of people: which there are, and giving them to several at once."""

from unittest.mock import Mock

from frigate.comms.event_metadata_updater import EventMetadataTypeEnum
from frigate.test.http_api.base_http_test import AuthTestClient
from frigate.test.http_api.base_second_look_test import SecondLookTest

VIEWER = {"remote-user": "guest", "remote-role": "viewer"}


class NamesTest(SecondLookTest):
    def setUp(self) -> None:
        super().setUp()
        self.start = self.record("a", 1000)
        self.publisher = Mock()

    def request(self, method: str, headers=None, **options):
        app = self.create_app()
        app.event_metadata_updater = self.publisher

        with AuthTestClient(app) as client:
            return client.request(method, "/names", headers=headers or {}, **options)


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

        response = self.request("GET")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            [
                {
                    "name": "Sam",
                    "count": 2,
                    "last_seen": self.start + 50,
                    "last_id": "sam2",
                    "camera": "front",
                },
                {
                    "name": "Kim",
                    "count": 1,
                    "last_seen": self.start + 20,
                    "last_id": "kim",
                    "camera": "front",
                },
            ],
        )
        dogs = self.request("GET", params={"label": "dog"}).json()
        self.assertEqual([dog["name"] for dog in dogs], ["Rex"])


class TestGivingNames(NamesTest):
    def give(self, ids: list[str], name: str, **options):
        return self.request("POST", json={"ids": ids, "name": name}, **options)

    def published(self) -> list[tuple]:
        return [call.args for call in self.publisher.publish.call_args_list]

    def test_names_several_at_once(self) -> None:
        self.know("a", self.start)
        self.know("b", self.start, camera="back")

        # one was deleted since, and one is there twice
        response = self.give(["a", "b", "gone", "a"], "  Sam ")

        self.assertEqual(response.json(), {"success": True, "count": 2})
        kind = EventMetadataTypeEnum.sub_label.value
        self.assertCountEqual(
            self.published(), [(("a", "Sam", 1.0), kind), (("b", "Sam", 1.0), kind)]
        )

    def test_takes_a_name_away(self) -> None:
        self.know("a", self.start, sub_label="Sam")
        self.assertEqual(self.give(["a"], " ").status_code, 200)
        self.assertEqual(self.published()[0][0], ("a", None, None))

    def test_refuses_what_cannot_be(self) -> None:
        self.assertEqual(self.give(["gone"], "Sam").status_code, 404)
        self.assertEqual(self.give([], "Sam").status_code, 422)
        self.assertEqual(self.give(["a"], "x" * 101).status_code, 422)
        self.assertEqual(self.give(["a"] * 201, "Sam").status_code, 422)
        self.publisher.publish.assert_not_called()

    def test_is_only_for_admins(self) -> None:
        self.know("a", self.start)
        self.assertEqual(self.give(["a"], "Sam", headers=VIEWER).status_code, 403)
        self.publisher.publish.assert_not_called()
