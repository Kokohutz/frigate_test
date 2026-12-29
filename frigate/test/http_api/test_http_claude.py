"""Tests for what the settings of Claude need."""

from typing import Any
from unittest.mock import patch

from frigate.api import claude
from frigate.config import GenAIConfig
from frigate.const import REDACTED_CREDENTIAL_SENTINEL
from frigate.test.http_api.base_http_test import AuthTestClient, BaseTestHttp
from frigate.util.network import Place

VIEWER = {"remote-user": "viewer", "remote-role": "viewer"}
SAVED = {
    "claude": {"provider": "anthropic", "model": "m", "api_key": "saved"},
    "pool": {
        "provider": "router",
        "roles": [],
        "router": {
            "accounts": [
                {"provider": "anthropic", "model": "m", "api_key": "first"},
                {
                    "name": "mine",
                    "provider": "anthropic",
                    "model": "m",
                    "api_key": "second",
                },
            ]
        },
    },
}


class FakeClient:
    configs: list[GenAIConfig] = []
    answer: str | Exception = "A red circle."

    def __init__(self, config: GenAIConfig, timeout: int, validate_model: bool) -> None:
        self.configs.append(config)

    def try_out(self, prompt: str, picture: bytes) -> str:
        assert picture.startswith(b"\xff\xd8")

        if isinstance(self.answer, Exception):
            raise self.answer

        return self.answer


class TestClaude(BaseTestHttp):
    def setUp(self) -> None:
        super().setUp([])
        self.minimal_config["genai"] = SAVED
        self.app = self.create_app()
        FakeClient.configs = []

        for patcher in (
            patch.object(claude, "get_provider", lambda key: FakeClient),
            patch.object(claude, "find_model", lambda config: Place.internet),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def ask(self, **body: Any) -> dict[str, Any]:
        with AuthTestClient(self.app) as client:
            answer = client.post("/genai/try_claude", json={"model": "m", **body})

        self.assertEqual(answer.status_code, 200)
        return answer.json()

    def test_only_admins(self) -> None:
        with AuthTestClient(self.app) as client:
            for method, path in (
                ("GET", "agent_sdk"),
                ("POST", "agent_sdk"),
                ("POST", "try_claude"),
            ):
                answer = client.request(
                    method, f"/genai/{path}", json={"model": "m"}, headers=VIEWER
                )
                self.assertEqual(answer.status_code, 403)

    def test_it_works(self) -> None:
        answer = self.ask(anthropic_api="agent_sdk", api_key="k", base_url="http://x")
        self.assertTrue(answer["success"])
        self.assertEqual(answer["answer"], "A red circle.")
        [config] = FakeClient.configs
        self.assertEqual(config.anthropic_api, "agent_sdk")
        self.assertEqual((config.api_key, config.base_url), ("k", "http://x"))

    def test_saved_keys(self) -> None:
        masked = REDACTED_CREDENTIAL_SENTINEL

        for name, account, expected in (
            ("claude", None, "saved"),
            ("pool", "anthropic-1", "first"),
            ("pool", "mine", "second"),
            ("pool", "gone", None),
            ("gone", None, None),
        ):
            self.ask(name=name, account=account, api_key=masked)
            self.assertEqual(FakeClient.configs[-1].api_key, expected)

    def test_problems_without_the_key(self) -> None:
        with patch.object(FakeClient, "answer", RuntimeError("Wrong key: abc")):
            answer = self.ask(api_key="abc")

        self.assertEqual(answer, {"success": False, "message": "Wrong key: ***"})

    def test_local_mode(self) -> None:
        self.app.frigate_config.local_mode = True
        self.assertIn("Local mode is on", self.ask()["message"])
        self.assertEqual(FakeClient.configs, [])

    def test_install(self) -> None:
        with (
            patch.object(claude.installer, "start") as start,
            patch.object(claude.installer, "describe", lambda: {"state": "missing"}),
            AuthTestClient(self.app) as client,
        ):
            self.assertEqual(
                client.get("/genai/agent_sdk").json(), {"state": "missing"}
            )
            start.assert_not_called()
            client.post("/genai/agent_sdk")
            start.assert_called_once()
