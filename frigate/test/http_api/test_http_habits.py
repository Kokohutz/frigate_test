"""Tests for telling the web app what's usual, and for calling something normal."""

import time
from typing import Any
from unittest.mock import Mock

from frigate.api.auth import get_allowed_cameras_for_filter
from frigate.habits.habits import DAYS, MIN_DAYS
from frigate.habits.keeper import Visit
from frigate.models import Event
from frigate.test.http_api.base_http_test import AuthTestClient, BaseTestHttp

HOUR = 3600.0
DAY = 24 * HOUR
VIEWER = {"remote-user": "guest", "remote-role": "viewer"}


class TestHabits(BaseTestHttp):
    def setUp(self) -> None:
        super().setUp([Event])
        front = self.minimal_config["cameras"]["front_door"]
        front["objects"] = {"track": ["person", "dog"]}
        self.minimal_config["cameras"]["yard"] = front
        self.app = self.create_app(enforce_default_admin=True)
        self.keeper = self.app.habits
        self.keeper.catch_up()

        # Somebody has passed by every day at 2, and today it's 8 in the evening
        self.today = time.time() // DAY * DAY - DAY
        self.evening = self.today + 20 * HOUR

        for day in range(1, DAYS + 1):
            start = self.today - day * DAY

            for hour in range(24):
                self.keeper.habits.watch("front_door", ["person"], start + hour * HOUR)

            self.keeper.habits.learn("front_door", *self.visit(start + 14 * HOUR))

    @staticmethod
    def visit(start: float) -> Visit:
        path = [[[0.2 * i, 0.5], start + 2 * i] for i in range(6)]
        return Visit("person", start, start + 10, path)

    def judge(self) -> dict[str, Any] | None:
        """Get what's unusual about somebody who comes now."""
        camera = self.app.frigate_config.cameras["front_door"]
        return self.keeper._judge(camera, self.visit(self.evening))

    def know(self, id: str = "1", **data: Any) -> None:
        """Have somebody in the database who came this evening."""
        path = self.visit(self.evening).path
        self.insert_mock_event(
            id, self.evening, self.evening + 10, data={"path_data": path, **data}
        )
        Event.update(label="person").where(Event.id == id).execute()

    def request(
        self, method: str, path: str, status: int = 200, **options: Any
    ) -> dict[str, Any]:
        with AuthTestClient(self.app) as client:
            response = client.request(method, path, **options)

        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def test_tells_what_is_usual(self) -> None:
        habits = self.request("GET", "/habits", headers=VIEWER)

        self.assertEqual(set(habits), {"front_door", "yard"})
        front = habits["front_door"]
        self.assertTrue(front["enabled"] and front["ready"])
        self.assertEqual(front["days_needed"], MIN_DAYS)
        self.assertEqual(set(front["objects"]), {"person", "dog"})
        person = front["objects"]["person"]
        # the days that are more than four weeks ago now don't count
        self.assertEqual(person["watched"], [DAYS - 1] * 24)
        self.assertEqual(
            person["seen"], [DAYS - 1 if 13 <= hour <= 15 else 0 for hour in range(24)]
        )
        self.assertEqual(front["objects"]["dog"]["watched"], [0] * 24)

    def test_only_about_cameras_that_somebody_may_see(self) -> None:
        self.app.dependency_overrides[get_allowed_cameras_for_filter] = lambda: ["yard"]

        self.assertEqual(set(self.request("GET", "/habits", headers=VIEWER)), {"yard"})

    def test_something_is_normal(self) -> None:
        unusual = self.judge()
        self.assertIsNotNone(unusual)
        self.know(unusual=unusual)
        self.know("2", unusual=unusual)
        self.know("3")

        self.app.frigate_config.semantic_search.enabled = True
        self.app.embeddings = Mock()
        self.app.embeddings.search_thumbnail.return_value = [
            (id, 0.1) for id in ("1", "2", "3")
        ]
        alike = {"search_type": "similarity", "event_id": "3"}

        def list_unusual() -> set[str]:
            events = self.request("GET", "/events", params={"unusual": 1})
            self.assertEqual(events[0]["data"]["unusual"], unusual)
            ids = {event["id"] for event in events}
            found = self.request(
                "GET", "/events/search", params={"unusual": 1, **alike}
            )
            self.assertEqual({event["id"] for event in found}, ids)
            return ids

        self.assertEqual(list_unusual(), {"1", "2"})

        self.request("POST", "/habits/accepted", json={"id": "1"})
        self.assertIsNone(self.judge())
        self.assertEqual(list_unusual(), {"2"})
        [accepted] = self.request("GET", "/habits")["front_door"]["objects"]["person"][
            "accepted"
        ]
        self.assertEqual((accepted["id"], accepted["reason"]), ("1", "time"))
        self.assertAlmostEqual(accepted["until"], time.time() + DAYS * DAY, delta=60)

        self.request("DELETE", "/habits/accepted/1")
        self.assertEqual(self.judge(), unusual)
        self.assertEqual(list_unusual(), {"1", "2"})
        self.request("DELETE", "/habits/accepted/1", 404)

    def test_somebody_who_is_still_there(self) -> None:
        self.know(
            unusual={
                "reason": "stay",
                "time": 1.0,
                "days": 28,
                "seen": None,
                "usual": 20.0,
            }
        )
        Event.update(start_time=time.time() - 500, end_time=None).execute()

        self.request("POST", "/habits/accepted", json={"id": "1"})

        [accepted] = self.keeper.habits.of("front_door", "person").accepted.values()
        self.assertAlmostEqual(accepted.stay, 500, delta=60)

    def test_only_what_is_unusual_can_be_normal(self) -> None:
        self.know()

        self.request("POST", "/habits/accepted", 400, json={"id": "1"})
        self.request("POST", "/habits/accepted", 404, json={"id": "2"})
        self.request("POST", "/habits/accepted", 422, json={"id": "1" * 31})
        self.assertEqual(self.keeper.accepted_ids(), set())

    def test_starts_anew(self) -> None:
        self.request("DELETE", "/habits/front_door")

        self.assertIsNone(self.judge())
        habits = self.request("GET", "/habits")
        self.assertEqual(habits["front_door"]["objects"]["person"]["watched"], [0] * 24)
        self.request("DELETE", "/habits/nowhere", 404)

    def test_only_admins_change_something(self) -> None:
        self.know(unusual=self.judge())

        for method, path, options in (
            ("POST", "/habits/accepted", {"json": {"id": "1"}}),
            ("DELETE", "/habits/accepted/1", {}),
            ("DELETE", "/habits/front_door", {}),
        ):
            with self.subTest(method=method, path=path):
                self.request(method, path, 403, headers=VIEWER, **options)

        self.assertIsNotNone(self.judge())

    def test_lists_keep_it(self) -> None:
        self.know(unusual=self.judge(), attributes=[], region=[], box=[], score=0.5)

        [event] = self.request("GET", "/events/explore")
        self.assertEqual(event["data"]["unusual"]["reason"], "time")
