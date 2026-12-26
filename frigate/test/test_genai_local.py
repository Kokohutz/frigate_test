"""Tests for the AI providers that go on working in local mode."""

import threading
import unittest
from typing import Any
from unittest.mock import MagicMock, patch

from frigate.config import FrigateConfig
from frigate.config.camera.genai import GenAIRoleEnum
from frigate.genai import GenAIClientManager
from frigate.genai.local import explain_no_search, find_model, without_cloud
from frigate.util.network import Place

HOME = "http://192.168.1.20:11434"
CLOUD = "https://api.example.com/v1"


def make_config(genai: dict[str, Any], **others: Any) -> FrigateConfig:
    # each role can only have one of them
    genai = {name: {"roles": [], **provider} for name, provider in genai.items()}
    return FrigateConfig(mqtt={"enabled": False}, cameras={}, genai=genai, **others)


def make_provider(provider: str, base_url: str | None = None, **others: Any) -> dict:
    return {"provider": provider, "base_url": base_url, "model": "m", **others}


class LocalTest(unittest.TestCase):
    def setUp(self) -> None:
        patcher = patch("frigate.genai.local.find_place", self.find_place)
        patcher.start()
        self.addCleanup(patcher.stop)

    def find_place(self, address: str) -> Place:
        return {HOME: Place.home, CLOUD: Place.internet}.get(address, Place.unknown)


class TestWhereModelsRun(LocalTest):
    def test_each_kind_of_provider(self) -> None:
        for provider, address, place in (
            # these only run at their makers', even if a server at home hands it on
            ("gemini", None, Place.internet),
            ("azure_openai", HOME, Place.internet),
            # these are their makers' ones as long as there's no other address
            ("openai", None, Place.internet),
            ("openai", CLOUD, Place.internet),
            ("openai", HOME, Place.home),
            ("anthropic", None, Place.internet),
            ("anthropic", HOME, Place.home),
            ("glm", None, Place.internet),
            ("qwen", None, Place.internet),
            ("zai", None, Place.internet),
            # nobody knows where these are without an address
            ("ollama", None, Place.unknown),
            ("ollama", HOME, Place.home),
            ("ollama", CLOUD, Place.internet),
            ("ollama", "http://gone.lan", Place.unknown),
            ("llamacpp", None, Place.unknown),
            ("llamacpp", HOME, Place.home),
        ):
            with self.subTest(provider=provider, address=address):
                config = make_config({"one": make_provider(provider, address)})
                self.assertEqual(find_model(config.genai["one"]), place)

    def test_an_address_among_the_options(self) -> None:
        config = make_config(
            {"one": make_provider("openai", provider_options={"base_url": HOME})}
        )
        self.assertEqual(find_model(config.genai["one"]), Place.home)

    def test_a_server_at_home_that_hands_it_on(self) -> None:
        for model, place in (
            ("gpt-oss:120b-cloud", Place.internet),
            ("qwen3-vl:cloud", Place.internet),
            ("cloudy:7b", Place.home),
            ("qwen3-vl:8b", Place.home),
        ):
            with self.subTest(model):
                provider = make_provider("ollama", HOME) | {"model": model}
                config = make_config({"one": provider})
                self.assertEqual(find_model(config.genai["one"]), place)


def make_pool(*accounts: dict) -> dict:
    return {"provider": "router", "router": {"accounts": list(accounts)}}


class TestWhatIsLeft(LocalTest):
    def test_a_provider(self) -> None:
        config = make_config(
            {
                "home": make_provider("ollama", HOME),
                "cloud": make_provider("openai"),
                "lost": make_provider("ollama", "http://gone.lan"),
            }
        )
        self.assertIs(without_cloud(config.genai["home"]), config.genai["home"])
        self.assertIsNone(without_cloud(config.genai["cloud"]))
        self.assertIsNone(without_cloud(config.genai["lost"]))

    def test_a_pool(self) -> None:
        nearby = make_provider("ollama", HOME)
        config = make_config(
            {
                "mixed": make_pool(
                    {"name": "a", **make_provider("openai")},
                    {"name": "b", **nearby},
                    {"name": "c", **nearby, "enabled": False},
                    {"name": "d", **nearby},
                ),
                "cloud": make_pool({"name": "a", **make_provider("openai")}),
            }
        )
        left = without_cloud(config.genai["mixed"])
        self.assertEqual([account.name for account in left.router.accounts], ["b", "d"])
        # the settings themselves stay as they are
        self.assertEqual(len(config.genai["mixed"].router.accounts), 4)
        self.assertIsNone(without_cloud(config.genai["cloud"]))


class TestManager(LocalTest):
    def setUp(self) -> None:
        super().setUp()
        self.made: list[str] = []
        patcher = patch("frigate.genai.get_provider", lambda key: self.make_client)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.genai = {
            "home": make_provider("ollama", HOME, roles=["descriptions"]),
            "cloud": make_provider("openai", roles=["chat", "embeddings"]),
        }

    def make_client(self, config: Any) -> MagicMock:
        self.made.append(config.provider.value)
        return MagicMock(genai_config=config)

    def test_only_what_is_nearby(self) -> None:
        with self.assertLogs("frigate.genai.manager", "INFO") as logs:
            manager = GenAIClientManager(make_config(self.genai, local_mode=True))

            for _ in range(3):
                self.assertIsNotNone(manager.description_client)
                self.assertIsNone(manager.chat_client)
                self.assertIsNone(manager.embeddings_client)
                self.assertIsNone(manager.transcribe_client)

        # a camera asks for one again and again
        self.assertEqual(len(logs.output), 1)
        self.assertIn("cloud", logs.output[0])
        self.assertEqual(self.made, ["ollama"])
        self.assertEqual(list(manager.role_info()), ["descriptions"])
        self.assertEqual(list(manager.list_models()), ["home"])

    def test_a_pool_names_the_models_it_can_use(self) -> None:
        accounts = [
            {"provider": "openai", "model": "big"},
            {"provider": "openai", "model": "small", "base_url": HOME},
        ]
        genai = {
            "pool": make_provider(
                "router", roles=["chat"], model="", router={"accounts": accounts}
            )
        }
        manager = GenAIClientManager(make_config(genai))
        self.assertEqual(manager.role_info()["chat"]["model"], "big, small")

        manager.update_config(make_config(genai, local_mode=True))
        self.assertEqual(manager.role_info()["chat"]["model"], "small")

    def test_explains_only_what_it_blocks(self) -> None:
        manager = GenAIClientManager(make_config(self.genai))
        self.assertIsNone(manager.explain_blocked(GenAIRoleEnum.chat))

        manager.update_config(make_config(self.genai, local_mode=True))
        self.assertEqual(
            manager.explain_blocked(GenAIRoleEnum.chat),
            "Local mode is on, and cloud isn't in your network",
        )
        self.assertIsNone(manager.explain_blocked(GenAIRoleEnum.descriptions))
        # nobody has been given this one
        self.assertIsNone(manager.explain_blocked(GenAIRoleEnum.transcribe))

    def test_the_switch_counts_at_once(self) -> None:
        manager = GenAIClientManager(make_config(self.genai))
        self.assertIsNotNone(manager.chat_client)

        manager.update_config(make_config(self.genai, local_mode=True))
        self.assertIsNone(manager.chat_client)
        self.assertIsNotNone(manager.description_client)

        manager.update_config(make_config(self.genai))
        self.assertIsNotNone(manager.chat_client)

    def test_a_pool_without_its_accounts_in_the_cloud(self) -> None:
        pool = make_pool(
            {"name": "a", **make_provider("openai")},
            {"name": "b", **make_provider("ollama", HOME)},
        )
        genai = {"pool": {**pool, "roles": ["chat"]}}
        manager = GenAIClientManager(make_config(genai, local_mode=True))
        accounts = manager.chat_client.genai_config.router.accounts
        self.assertEqual([account.name for account in accounts], ["b"])

    def test_a_switch_while_a_client_is_being_made(self) -> None:
        """Some ask their server something first, and that can take seconds."""
        manager = GenAIClientManager(make_config(self.genai))
        has_begun, may_end = threading.Event(), threading.Event()

        def make_slowly(config: Any) -> MagicMock:
            has_begun.set()
            may_end.wait(5)
            return self.make_client(config)

        got: list[Any] = []

        with patch("frigate.genai.get_provider", lambda key: make_slowly):
            thread = threading.Thread(target=lambda: got.append(manager.chat_client))
            thread.start()
            self.assertTrue(has_begun.wait(5))
            manager.update_config(make_config(self.genai, local_mode=True))
            may_end.set()
            thread.join(5)

        self.assertEqual(got, [None])
        self.assertIsNone(manager.chat_client)


class TestSearch(LocalTest):
    def explain(self, local_mode: bool = True, **search: Any) -> str | None:
        genai = {
            "home": make_provider("ollama", HOME, roles=["embeddings"]),
        }

        if search.get("model") == "cloud":
            genai = {"cloud": make_provider("openai", roles=["embeddings"])}

        return explain_no_search(
            make_config(
                genai,
                local_mode=local_mode,
                semantic_search={"enabled": True, **search},
            )
        )

    def test_only_a_model_in_the_cloud_is_blocked(self) -> None:
        self.assertIsNone(self.explain())
        self.assertIsNone(self.explain(model="jinav2"))
        self.assertIsNone(self.explain(model="home"))
        self.assertIsNone(self.explain(model="cloud", local_mode=False))
        self.assertIn("cloud", self.explain(model="cloud"))


if __name__ == "__main__":
    unittest.main()
