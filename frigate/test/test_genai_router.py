"""Tests for the GenAI router that spreads requests over several accounts."""

import asyncio
import os
import tempfile
import unittest
from unittest.mock import patch

from pydantic import ValidationError

from frigate.config.camera.genai import GenAIConfig, GenAIProviderEnum
from frigate.genai import PROVIDERS, GenAIClient
from frigate.genai.router import UsageStore

CALLS: list[str] = []
FAILING: set[str] = set()


class FakeClient(GenAIClient):
    """Answers with its own model name, or fails when listed in FAILING."""

    vision = True

    def _init_provider(self):
        return object()

    def _send(self, prompt, images, *args, **kwargs):
        CALLS.append(self.genai_config.model)
        if self.genai_config.model in FAILING:
            return None
        return f"answer from {self.genai_config.model}"

    @property
    def supports_vision(self):
        return not self.genai_config.model.startswith("text")

    @property
    def supports_embeddings(self):
        return True

    def embed(self, texts=None, images=None):
        CALLS.append(self.genai_config.model)
        return [] if self.genai_config.api_key in FAILING else [[0.0]]

    def chat_with_tools(self, messages, tools=None, tool_choice="auto", *args, **kw):
        CALLS.append(self.genai_config.model)
        if self.genai_config.model in FAILING:
            return {"finish_reason": "error"}
        return {"content": self.genai_config.model, "finish_reason": "stop"}

    async def chat_with_tools_stream(self, messages, tools=None, *args, **kwargs):
        CALLS.append(self.genai_config.model)
        if self.genai_config.model in FAILING:
            yield ("message", {"finish_reason": "error"})
            return
        yield ("content_delta", self.genai_config.model)
        yield ("message", {"content": self.genai_config.model, "finish_reason": "stop"})


def router_config(accounts, **router):
    return GenAIConfig(
        provider="router",
        roles=["descriptions", "chat"],
        router={"accounts": accounts, **router},
    )


def account(model, provider="openai", **extra):
    return {"provider": provider, "model": model, "api_key": f"key-{model}", **extra}


class RouterTestCase(unittest.TestCase):
    def setUp(self):
        CALLS.clear()
        FAILING.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = UsageStore(os.path.join(self.tmp.name, "usage.json"))

        from frigate.genai.plugins.router import RouterClient

        self.enterContext(patch.object(RouterClient, "store", self.store))
        self.enterContext(
            patch.dict(
                PROVIDERS,
                {
                    GenAIProviderEnum.openai: FakeClient,
                    GenAIProviderEnum.ollama: FakeClient,
                },
            )
        )
        self.RouterClient = RouterClient

    def client(self, accounts, **router):
        return self.RouterClient(router_config(accounts, **router))


class TestPicking(RouterTestCase):
    def test_priority_uses_the_first_account_until_its_limit(self):
        router = self.client(
            [
                account("local", provider="ollama", limits={"requests_per_day": 2}),
                account("cloud"),
            ]
        )

        answers = [router.ask("hi") for _ in range(4)]

        self.assertEqual(
            answers,
            [
                "answer from local",
                "answer from local",
                "answer from cloud",
                "answer from cloud",
            ],
        )

    def test_per_minute_limit_moves_on(self):
        router = self.client(
            [account("a", limits={"requests_per_minute": 1}), account("b")]
        )

        self.assertEqual(
            [router.ask("x"), router.ask("x")], ["answer from a", "answer from b"]
        )

    def test_round_robin_takes_turns(self):
        router = self.client(
            [account("a"), account("b"), account("c")], strategy="round_robin"
        )

        answers = [router.ask("x") for _ in range(4)]

        self.assertEqual(
            answers,
            ["answer from a", "answer from b", "answer from c", "answer from a"],
        )

    def test_least_used_spreads_by_share_of_daily_limit(self):
        router = self.client(
            [
                account("small", limits={"requests_per_day": 2}),
                account("big", limits={"requests_per_day": 100}),
            ],
            strategy="least_used",
        )

        answers = [router.ask("x") for _ in range(3)]

        self.assertEqual(answers.count("answer from big"), 2)

    def test_disabled_accounts_are_skipped(self):
        router = self.client([account("off", enabled=False), account("on")])

        self.assertEqual(router.ask("x"), "answer from on")

    def test_everything_used_up_returns_nothing(self):
        router = self.client([account("a", limits={"requests_per_day": 1})])

        self.assertEqual(router.ask("x"), "answer from a")
        self.assertIsNone(router.ask("x"))


class TestFailover(RouterTestCase):
    def test_failed_account_cools_down_and_request_moves_on(self):
        FAILING.add("a")
        router = self.client([account("a"), account("b")])

        self.assertEqual(router.ask("x"), "answer from b")
        CALLS.clear()
        self.assertEqual(router.ask("x"), "answer from b")
        # a is skipped while it cools down
        self.assertEqual(CALLS, ["b"])

        status = {row["name"]: row for row in router.status()}
        self.assertFalse(status["openai-1"]["available"])
        self.assertEqual(status["openai-1"]["reason"], "cooling down after errors")
        self.assertEqual(status["openai-1"]["failures"], 1)

    def test_cooldown_doubles_and_success_resets_it(self):
        FAILING.add("a")
        router = self.client([account("a")], cooldown_seconds=10)

        router.ask("x")
        first = router.status()[0]["cooldown_until"]
        # expire the cooldown and fail again
        with self.store._locked() as data:
            for entry in data["accounts"].values():
                entry["cooldown_until"] = 0
        router.ask("x")
        second = router.status()[0]
        self.assertEqual(second["failures"], 2)
        self.assertGreater(second["cooldown_until"] - first, 9)

        FAILING.clear()
        with self.store._locked() as data:
            for entry in data["accounts"].values():
                entry["cooldown_until"] = 0
        self.assertEqual(router.ask("x"), "answer from a")
        self.assertEqual(router.status()[0]["failures"], 0)

    def test_max_attempts_bounds_one_request(self):
        FAILING.update({"a", "b", "c"})
        router = self.client([account("a"), account("b"), account("c")], max_attempts=2)

        self.assertIsNone(router.ask("x"))
        self.assertEqual(CALLS, ["a", "b"])

    def test_chat_with_tools_fails_over(self):
        FAILING.add("a")
        router = self.client([account("a"), account("b")])

        self.assertEqual(router.chat_with_tools([])["content"], "b")

    def test_stream_fails_over_before_any_output(self):
        FAILING.add("a")
        router = self.client([account("a"), account("b")])

        async def collect():
            return [e async for e in router.chat_with_tools_stream([])]

        events = asyncio.run(collect())
        self.assertEqual(events[0], ("content_delta", "b"))
        self.assertEqual(events[-1][1]["finish_reason"], "stop")


class TestCapabilities(RouterTestCase):
    def test_image_requests_skip_text_only_accounts_without_counting(self):
        router = self.client(
            [account("text-only", limits={"requests_per_day": 5}), account("vision")]
        )

        self.assertEqual(router.ask("x", images=[b"jpg"]), "answer from vision")
        self.assertEqual(router.status()[0]["requests_today"], 0)
        self.assertEqual(router.ask("x"), "answer from text-only")

    def test_embeddings_never_mix_models(self):
        FAILING.add("key-embed-a")
        router = self.client(
            [
                account("embed-a"),
                account("embed-a", name="same-model", api_key="second-key"),
                account("other"),
            ]
        )

        self.assertEqual(router.embed(texts=["x"]), [[0.0]])
        # the second account runs the same model; "other" is never used
        self.assertNotIn("other", CALLS)


class TestSharedUsage(RouterTestCase):
    def test_two_clients_share_one_account_budget(self):
        accounts = [account("a", limits={"requests_per_day": 2}), account("b")]
        first = self.client(accounts)
        second = self.client(accounts)

        answers = [first.ask("x"), second.ask("x"), first.ask("x")]

        self.assertEqual(answers, ["answer from a", "answer from a", "answer from b"])

    def test_usage_file_never_holds_keys(self):
        router = self.client([account("a")])
        router.ask("x")

        with open(self.store.path) as f:
            self.assertNotIn("key-a", f.read())

    def test_daily_count_resets_on_a_new_day(self):
        router = self.client([account("a", limits={"requests_per_day": 1})])
        router.ask("x")
        with self.store._locked() as data:
            for entry in data["accounts"].values():
                entry["day"] = "2000-01-01"

        self.assertEqual(router.ask("x"), "answer from a")


class TestRouterConfig(unittest.TestCase):
    def test_accounts_get_unique_default_names(self):
        cfg = router_config(
            [account("a"), account("b"), account("c", provider="ollama")]
        )

        self.assertEqual(
            [a.name for a in cfg.router.accounts], ["openai-1", "openai-2", "ollama-1"]
        )

    def test_rejects_bad_setups(self):
        cases = [
            dict(provider="router", router={"accounts": []}),
            dict(provider="router", router={"accounts": [account("a", enabled=False)]}),
            dict(
                provider="router",
                router={"accounts": [account("a", provider="router")]},
            ),
            dict(
                provider="router",
                router={"accounts": [account("a", name="x"), account("b", name="x")]},
            ),
            dict(provider="openai", model="m", router={"accounts": [account("a")]}),
            dict(
                provider="router",
                roles=["transcribe"],
                router={"accounts": [account("a", provider="ollama")]},
            ),
        ]
        for case in cases:
            with self.subTest(case=case), self.assertRaises(ValidationError):
                GenAIConfig(**case)


if __name__ == "__main__":
    unittest.main()
