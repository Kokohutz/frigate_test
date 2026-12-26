"""Tests for what the chat's tools find, which AI agents use over MCP, too."""

import time
from typing import Any

from frigate.models import Event, Recordings, ReviewSegment
from frigate.test.http_api.base_http_test import AuthTestClient, BaseTestHttp

NOW = 1_780_000_000


class TestSearchObjects(BaseTestHttp):
    def setUp(self) -> None:
        super().setUp([Event, Recordings, ReviewSegment])
        backyard = {
            "detect": {"height": 1080, "width": 1920, "fps": 5},
            "ffmpeg": {
                "inputs": [{"path": "rtsp://10.0.0.2:554/video", "roles": ["detect"]}]
            },
        }
        self.minimal_config["cameras"]["backyard"] = backyard
        browser = AuthTestClient(self.create_app())
        browser.__enter__()
        self.addCleanup(browser.__exit__, None, None, None)
        self.browser = browser

        for id, camera, label, age in (
            ("old", "front_door", "person", 7200),
            ("person", "front_door", "person", 600),
            ("car", "front_door", "car", 300),
            ("dog", "backyard", "dog", 60),
        ):
            self.insert_mock_event(id, NOW - age, camera=camera)
            Event.update(label=label).where(Event.id == id).execute()

    def search(self, **arguments: Any) -> list[str]:
        body = {"tool_name": "search_objects", "arguments": arguments}
        response = self.browser.post("/chat/execute", json=body)
        self.assertEqual(response.status_code, 200, response.text)
        return [found["id"] for found in response.json()]

    def test_finds_what_was_seen(self) -> None:
        self.assertEqual(self.search(), ["dog", "car", "person", "old"])
        self.assertEqual(self.search(label="person"), ["person", "old"])
        self.assertEqual(self.search(camera="backyard"), ["dog"])
        self.assertEqual(self.search(limit=1), ["dog"])

        # in the server's time
        after = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(NOW - 3600))
        self.assertEqual(self.search(after=after), ["dog", "car", "person"])
        self.assertEqual(self.search(before=after), ["old"])
