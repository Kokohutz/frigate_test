"""Tests for what local mode means for the API."""

import json
from typing import Any
from unittest.mock import MagicMock, patch

from frigate.models import Event, Recordings, ReviewSegment, Trigger, User
from frigate.test.http_api.base_http_test import AuthTestClient, BaseTestHttp
from frigate.util.network import Place

HOME = "http://user:secret@192.168.1.20:11434/v1?key=secret"
VIEWER = {"remote-user": "viewer", "remote-role": "viewer"}


def make_provider(
    provider: str, *roles: str, address: str | None = None, **others: Any
) -> dict[str, Any]:
    return {
        "provider": provider,
        "model": "m",
        "api_key": "secret",
        "base_url": address,
        "roles": list(roles),
        **others,
    }


class LocalModeTest(BaseTestHttp):
    def setUp(self) -> None:
        super().setUp([Event, Recordings, ReviewSegment, Trigger, User])
        self.minimal_config["mqtt"] = {"enabled": False}
        # nothing gets looked up for these tests
        self.places = {"mqtt.example.com": Place.internet, "gone.lan": Place.unknown}

        for name in ("frigate.genai.local", "frigate.api.local_mode"):
            patcher = patch(f"{name}.find_place", self.find_place)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.client = MagicMock(spec=["ensure_provider", "chat_with_tools"])
        patcher = patch("frigate.genai.get_provider", lambda key: lambda _: self.client)
        patcher.start()
        self.addCleanup(patcher.stop)

    def find_place(self, address: str) -> Place:
        if "192.168." in address:
            return Place.home

        return self.places.get(address, Place.internet)

    def start(self, local_mode: bool = True, **config: Any) -> AuthTestClient:
        self.minimal_config |= {"local_mode": local_mode, **config}
        self.app = self.create_app(enforce_default_admin=True)
        client = AuthTestClient(self.app)
        self.addCleanup(client.__exit__, None, None, None)
        return client.__enter__()

    def switch(self, local_mode: bool) -> None:
        self.app.frigate_config.local_mode = local_mode
        self.app.genai_manager.update_config(self.app.frigate_config)


class TestOverview(LocalModeTest):
    def get(self, client: AuthTestClient) -> dict[tuple, dict]:
        response = client.get("/local_mode")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("secret", response.text)
        return {
            (one["kind"], one["pool"], one["name"]): one
            for one in response.json()["connections"]
        }

    def test_nothing_is_set_up(self) -> None:
        telemetry = {"version_check": False}
        client = self.start(telemetry=telemetry)
        self.assertEqual(
            client.get("/local_mode").json(), {"enabled": True, "connections": []}
        )

    def test_only_for_admins(self) -> None:
        client = self.start()
        self.assertEqual(client.get("/local_mode", headers=VIEWER).status_code, 403)

    def test_models(self) -> None:
        client = self.start(
            local_mode=False,
            genai={
                "home": make_provider("ollama", "chat", address=HOME),
                "cloud": make_provider("gemini", "descriptions"),
                "lost": make_provider("llamacpp"),
                "pool": {
                    "provider": "router",
                    "roles": [],
                    "router": {
                        "accounts": [
                            {"name": "a", **self.account("openai")},
                            {"name": "b", **self.account("ollama", HOME)},
                            {"name": "c", **self.account("openai"), "enabled": False},
                        ]
                    },
                },
            },
        )
        self.assertFalse(client.get("/local_mode").json()["enabled"])
        found = self.get(client)
        # what it would do is known before somebody turns it on
        self.assertEqual(
            {
                key[1:]: (one["is_blocked"], one["place"], one["host"])
                for key, one in found.items()
                if key[0] == "genai"
            },
            {
                (None, "home"): (False, "home", "192.168.1.20"),
                (None, "cloud"): (True, "internet", None),
                (None, "lost"): (True, "unknown", None),
                ("pool", "a"): (True, "internet", None),
                ("pool", "b"): (False, "home", "192.168.1.20"),
            },
        )

    def account(self, provider: str, address: str | None = None) -> dict[str, Any]:
        provider = make_provider(provider, address=address)
        del provider["roles"]
        return provider

    def test_detectors(self) -> None:
        away = "tcp://gpu.example.com:5555"
        devices = ["zmq", f"zmq:{away}", f"zmq:{away}", "zmq:tcp://192.168.1.20:5555"]
        client = self.start(
            models=[{"devices": devices}], telemetry={"version_check": False}
        )
        found = client.get("/local_mode").json()["connections"]

        self.assertEqual({one["kind"] for one in found}, {"detector"})
        self.assertEqual(
            [(one["is_blocked"], one["place"], one["host"]) for one in found],
            [
                (False, "home", "192.168.1.20"),
                (True, "internet", "gpu.example.com"),
            ],
        )

    def test_everything_else(self) -> None:
        self.minimal_config["mqtt"] = {"host": "mqtt.example.com"}
        client = self.start(
            messages={
                "channels": {
                    "telegram": {"bot_token": "1:secret", "chat_id": "7"},
                    "discord": {"webhook_url": "https://discord.com/api/secret"},
                    "slack": {"webhook_url": "https://hooks.slack.com/secret"},
                    "ntfy": {"url": "http://192.168.1.5/", "topic": "secret"},
                    "webhook": {"url": "http://gone.lan/secret"},
                }
            },
            notifications={"email": "secret@example.invalid"},
            second_look={"kaggle": {"enabled": True}},
            telemetry={"analytics": True},
        )
        self.places["http://gone.lan/secret"] = Place.unknown

        self.app.frigate_config._plus_api = MagicMock()
        found = {key[0]: one for key, one in self.get(client).items()}

        self.assertEqual(
            {kind: one["is_blocked"] for kind, one in found.items()},
            {
                "ntfy": False,
                "webhook": True,
                "mqtt": True,
                "plus": True,
                "kaggle": True,
                "telegram": True,
                "discord": True,
                "slack": True,
                "analytics": True,
                "push": False,
                "version_check": False,
            },
        )
        self.assertEqual(found["ntfy"]["host"], "192.168.1.5")
        self.assertEqual(found["mqtt"]["host"], "mqtt.example.com")
        self.assertEqual(found["webhook"]["place"], "unknown")


class TestModels(LocalModeTest):
    def setUp(self) -> None:
        super().setUp()
        self.genai = {"cloud": make_provider("openai", "chat", "descriptions")}
        self.answer = "Local mode is on, and cloud isn't in your network"

    def ask(self, client: AuthTestClient, stream: bool = False) -> Any:
        question = {"role": "user", "content": "Is anybody there?"}
        return client.post(
            "/chat/completion", json={"messages": [question], "stream": stream}
        )

    def test_a_question(self) -> None:
        client = self.start(genai=self.genai)

        for stream in (False, True):
            response = self.ask(client, stream)
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.json(), {"error": self.answer})

        self.client.chat_with_tools.assert_not_called()

        self.app.frigate_config.genai = {}
        self.switch(True)
        self.assertIn("not configured", self.ask(client).json()["error"])

    def test_a_switch_between_two_rounds(self) -> None:
        """The second round would hand out what the first one has asked for."""
        client = self.start(local_mode=False, genai=self.genai)
        tool = {"id": "1", "name": "get_live_context", "arguments": {}}

        def request_tool(**kwargs: Any) -> dict[str, Any]:
            return {"content": None, "tool_calls": [tool], "finish_reason": "stop"}

        async def run_tool(*args: Any, **kwargs: Any) -> tuple[list, list, list]:
            self.switch(True)
            result = {"role": "tool", "tool_call_id": "1", "content": "Somebody"}
            return [], [result], []

        self.client.chat_with_tools.side_effect = request_tool

        with patch("frigate.api.chat._execute_pending_tools", run_tool):
            response = self.ask(client)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {"error": self.answer})
        self.client.chat_with_tools.assert_called_once()

        # and while the answer comes in one piece after the other
        self.switch(False)
        rounds = []

        async def request_tool_bit_by_bit(**kwargs: Any) -> Any:
            rounds.append(kwargs["messages"])
            yield "message", request_tool()

        self.client.mock_add_spec(["ensure_provider", "chat_with_tools_stream"])
        self.client.chat_with_tools_stream = request_tool_bit_by_bit

        with patch("frigate.api.chat._execute_pending_tools", run_tool):
            lines = [json.loads(line) for line in self.ask(client, True).iter_lines()]

        self.assertEqual(lines[-1], {"type": "error", "error": self.answer})
        self.assertEqual(len(rounds), 1)

    def test_descriptions_of_reviews(self) -> None:
        client = self.start(genai=self.genai)
        self.app.embeddings = MagicMock()
        self.insert_mock_review_segment("a")
        camera = self.app.frigate_config.cameras["front_door"]
        camera.review.genai.enabled = True

        for method, address in (
            ("PUT", "/review/a/regenerate_description"),
            ("POST", "/review/summarize/start/1/end/2"),
        ):
            response = client.request(method, address)
            self.assertEqual(response.status_code, 400, response.text)
            self.assertEqual(response.json()["message"], self.answer)

    def test_the_accounts_of_a_pool(self) -> None:
        accounts = [
            {"name": "a", "provider": "openai", "model": "m"},
            {"name": "b", "provider": "ollama", "model": "m", "base_url": HOME},
            {"name": "c", "provider": "openai", "model": "m", "enabled": False},
        ]
        router = {"accounts": accounts}
        client = self.start(genai={"pool": {"provider": "router", "router": router}})

        def get_reasons() -> list[tuple[bool, str | None]]:
            accounts = client.get("/genai/router").json()["pool"]["accounts"]
            return [(one["available"], one.get("reason")) for one in accounts]

        reasons = get_reasons()
        self.assertEqual(reasons[0], (False, "local mode is on"))
        self.assertTrue(reasons[1][0])
        # that one has another reason
        self.assertFalse(reasons[2][0])
        self.assertNotEqual(reasons[2][1], "local mode is on")

        self.switch(False)
        self.assertTrue(get_reasons()[0][0])

    def test_trying_a_provider(self) -> None:
        client = self.start()
        provider = MagicMock()
        provider.return_value.list_models.return_value = ["llava"]

        def probe(address: str) -> dict[str, Any]:
            body = {"provider": "openai", "api_key": "k", "base_url": address}
            return client.post("/genai/probe", json=body).json()

        with patch("frigate.api.app.get_provider", lambda key: provider):
            answer = probe("https://api.example.com/v1")
            self.assertFalse(answer["success"])
            self.assertIn("Local mode is on", answer["message"])
            provider.assert_not_called()

            self.assertEqual(probe(HOME), {"success": True, "models": ["llava"]})


class TestSearch(LocalModeTest):
    def setUp(self) -> None:
        super().setUp()
        self.genai = {
            "cloud": make_provider("openai", "embeddings"),
            "home": make_provider("ollama", "chat", address=HOME),
        }
        self.answer = (
            "Local mode is on, and cloud, which semantic search uses, isn't in your "
            "network"
        )
        self.browser = self.start(
            genai=self.genai, semantic_search={"enabled": True, "model": "cloud"}
        )
        self.context = self.app.embeddings = MagicMock()
        self.context.search_thumbnail.return_value = [("a", 0.1)]
        self.context.search_description.return_value = []
        self.insert_mock_event("a", data={"type": "object"})

    def test_only_words_need_the_provider(self) -> None:
        response = self.browser.get("/events/search", params={"query": "a red car"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["message"], self.answer)
        self.context.search_thumbnail.assert_not_called()

        # an object has been compared with everything when it was saved
        alike = {"search_type": "similarity", "event_id": "a"}
        response = self.browser.get("/events/search", params=alike)
        self.assertEqual([one["id"] for one in response.json()], ["a"])

        self.switch(False)
        response = self.browser.get("/events/search", params={"query": "a red car"})
        self.assertEqual(response.status_code, 200)

    def test_the_chat_does_not_think_that_there_is_nothing(self) -> None:
        def execute(tool: str, **arguments: Any) -> Any:
            body = {"tool_name": tool, "arguments": arguments}
            return self.browser.post("/chat/execute", json=body)

        response = execute("search_objects", semantic_query="a red car")
        self.assertEqual(response.status_code, 400)
        self.assertIn(self.answer, response.json()["error"])
        self.assertEqual(execute("search_objects").status_code, 200)

        for mode, status in (("semantic", 400), ("visual", 200), ("fused", 200)):
            response = execute(
                "find_similar_objects", event_id="a", similarity_mode=mode
            )
            self.assertEqual(response.status_code, status, response.text)

    def test_the_index_stays(self) -> None:
        response = self.browser.put("/reindex")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["message"], self.answer)
        self.context.reindex_embeddings.assert_not_called()

    def test_a_trigger_with_words(self) -> None:
        self.context.generate_description_embedding.return_value = []
        body = {"type": "description", "data": "a red car", "threshold": 0.5}

        for method, address in (
            ("POST", "/trigger/embedding?camera_name=front_door&name=red"),
            ("PUT", "/trigger/embedding/front_door/red"),
        ):
            response = self.browser.request(method, address, json=body)
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.json()["message"], self.answer)


class TestPlus(LocalModeTest):
    def setUp(self) -> None:
        super().setUp()
        self.browser = self.start()
        self.plus = self.app.frigate_config._plus_api = MagicMock()
        self.insert_mock_event("a", data={"box": [0, 0, 1, 1]})
        self.requests = [
            ("POST", "/events/a/plus"),
            ("PUT", "/events/a/false_positive"),
            ("POST", "/front_door/plus/1750000000"),
        ]

    def test_no_picture_gets_out(self) -> None:
        for method, address in self.requests:
            with self.subTest(address):
                response = self.browser.request(method, address, json={})
                self.assertEqual(response.status_code, 400)
                self.assertEqual(
                    response.json()["message"],
                    "Local mode is on, so no pictures are sent to Frigate+",
                )

        # its models are still there
        models = [{"id": "m", "trainDate": "2026-01-01"}]
        self.plus.get_models.return_value = {"list": models}
        self.assertEqual(self.browser.get("/plus/models").json(), models)

        self.plus.upload_image.assert_not_called()
        self.plus.add_annotation.assert_not_called()
        self.plus.add_false_positive.assert_not_called()

    def test_without_a_key(self) -> None:
        self.plus.is_active.return_value = False

        self.switch(False)

        for method, address in self.requests:
            with self.subTest(address):
                response = self.browser.request(method, address, json={})
                self.assertEqual(response.status_code, 400)
                self.assertIn("PLUS_API_KEY", response.json()["message"])
