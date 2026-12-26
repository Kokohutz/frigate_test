"""Tests for the fork's extra GenAI providers (Anthropic, GLM, Qwen, Z.AI).

These providers used to live outside ``frigate/genai/plugins`` and imported a
module that no longer exists, so they were never registered, and selecting one in
the config silently did nothing. The tests pin down that they load, and that they
speak the current ``GenAIClient`` interface (image
captions, per-request thinking, async streaming) that the review and chat code
call with.
"""

import asyncio
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

from frigate.config import GenAIConfig, GenAIProviderEnum
from frigate.genai import PROVIDERS, get_provider


def _make_client(provider: str, **cfg):
    config = GenAIConfig(provider=provider, api_key="k", **cfg)
    return get_provider(config.provider)(config, timeout=5, validate_model=False)


def _completion(content: str):
    message = SimpleNamespace(
        content=content, tool_calls=None, reasoning_content=None, reasoning=None
    )
    return SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason="stop")]
    )


class _FakeStream:
    def __init__(self, chunks):
        self._chunks = chunks

    async def __aiter__(self):
        for chunk in self._chunks:
            yield chunk

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None


class _FakeAsyncClient:
    def __init__(self, calls):
        self.calls = calls

        async def create(**params):
            calls.append(params)
            delta = SimpleNamespace(
                content="hi", tool_calls=None, reasoning_content=None, reasoning=None
            )
            choice = SimpleNamespace(delta=delta, finish_reason="stop")
            return _FakeStream([SimpleNamespace(choices=[choice], usage=None)])

        self.chat = SimpleNamespace(completions=SimpleNamespace(create=create))

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None


def _drain(client, **kwargs):
    async def run():
        return [
            event
            async for event in client.chat_with_tools_stream(
                [{"role": "user", "content": "hi"}], None, "auto", **kwargs
            )
        ]

    return asyncio.run(run())


class TestForkProvidersRegister(unittest.TestCase):
    def test_every_provider_in_the_enum_can_be_used(self):
        for provider in GenAIProviderEnum:
            with self.subTest(provider=provider.value):
                cls = get_provider(provider)
                self.assertTrue(cls.__module__.startswith("frigate.genai.plugins."))
                self.assertIs(PROVIDERS[provider], cls)

    def test_only_the_one_that_is_used_is_loaded(self):
        """The libraries of all of them take a lot of memory in each process."""
        script = """
import sys
from types import SimpleNamespace

from frigate.config import GenAIConfig
from frigate.genai import GenAIClientManager

libraries = ("openai", "google.genai", "ollama")
router = {"accounts": [{"name": "home", "provider": "ollama", "model": "m"}]}
manager = GenAIClientManager(
    SimpleNamespace(
        genai={
            "cloud": GenAIConfig(provider="gemini", api_key="k", roles=["chat"]),
            "pool": GenAIConfig(
                provider="router", roles=["descriptions"], router=router
            ),
        },
        local_mode=False,
    )
)
print([name for name in libraries if name in sys.modules])
manager.description_client
print([name for name in libraries if name in sys.modules])
manager.description_client._member(manager.description_client.router.accounts[0])
print([name for name in libraries if name in sys.modules])
"""
        result = subprocess.run(
            [sys.executable, "-c", script], capture_output=True, text=True, check=True
        )
        self.assertEqual(result.stdout.splitlines(), ["[]", "[]", "['ollama']"])


class TestOpenAICompatibleDefaults(unittest.TestCase):
    def test_default_endpoints_apply_to_sync_and_async_clients(self):
        expected = {
            "glm": "https://open.bigmodel.cn/api/paas/v4/",
            "qwen": "https://dashscope.aliyuncs.com/compatible-mode/v1/",
            "zai": "https://api.z.ai/api/coding/paas/v4/",
        }
        for provider, url in expected.items():
            with self.subTest(provider=provider):
                client = _make_client(provider, model="m")
                async_client = client._init_async_provider()
                try:
                    self.assertEqual(str(client.provider.base_url), url)
                    self.assertEqual(str(async_client.base_url), url)
                finally:
                    asyncio.run(async_client.close())

    def test_configured_base_url_wins(self):
        client = _make_client("qwen", model="m", base_url="http://vllm:8000/v1")
        self.assertEqual(str(client.provider.base_url), "http://vllm:8000/v1/")

    def test_send_accepts_captions_and_interleaves_them(self):
        client = _make_client("glm", model="glm-4v-flash")
        client.provider = MagicMock()
        client.provider.chat.completions.create.return_value = _completion(" ok ")

        result = client._send(
            "describe", [b"a", b"b"], image_captions=["Frame 1", "Frame 2"]
        )

        self.assertEqual(result, "ok")
        content = client.provider.chat.completions.create.call_args.kwargs["messages"][
            0
        ]["content"]
        self.assertEqual(
            [part["type"] for part in content],
            ["text", "text", "image_url", "text", "image_url"],
        )
        self.assertEqual(content[1]["text"], "Frame 1")


class TestZAIThinking(unittest.TestCase):
    def _sync_params(self, client, **kwargs):
        client.provider = MagicMock()
        client.provider.chat.completions.create.return_value = _completion("x")
        client.chat_with_tools([{"role": "user", "content": "hi"}], **kwargs)
        return client.provider.chat.completions.create.call_args.kwargs

    def test_thinking_option_is_never_sent_as_a_raw_parameter(self):
        client = _make_client("zai", model="glm-5", provider_options={"thinking": True})
        self.assertNotIn("thinking", client._client_options())

        params = self._sync_params(client)
        self.assertNotIn("thinking", params)
        self.assertEqual(params["extra_body"], {"thinking": {"type": "enabled"}})

    def test_request_toggle_overrides_config(self):
        client = _make_client("zai", model="glm-5", provider_options={"thinking": True})
        params = self._sync_params(client, enable_thinking=False)
        self.assertEqual(params["extra_body"], {"thinking": {"type": "disabled"}})

    def test_descriptions_run_without_thinking(self):
        client = _make_client(
            "zai", model="glm-4.6", provider_options={"thinking": True}
        )
        client.provider = MagicMock()
        client.provider.chat.completions.create.return_value = _completion("x")
        client._send("describe", [b"a"])
        params = client.provider.chat.completions.create.call_args.kwargs
        self.assertEqual(params["extra_body"], {"thinking": {"type": "disabled"}})

    def test_vision_models_without_hybrid_thinking_get_no_toggle(self):
        client = _make_client("zai", model="glm-4v-plus")
        self.assertFalse(client.supports_toggleable_thinking)
        params = self._sync_params(client, enable_thinking=True)
        self.assertNotIn("extra_body", params)

    def test_extra_body_from_runtime_options_is_kept(self):
        client = _make_client(
            "zai",
            model="glm-5",
            runtime_options={"extra_body": {"do_sample": False}},
        )
        params = self._sync_params(client, enable_thinking=True)
        self.assertEqual(
            params["extra_body"],
            {"do_sample": False, "thinking": {"type": "enabled"}},
        )

    def test_stream_is_async_and_sends_thinking(self):
        client = _make_client("zai", model="glm-5")
        calls: list[dict] = []
        client._init_async_provider = MagicMock(return_value=_FakeAsyncClient(calls))

        events = _drain(client, enable_thinking=True)

        self.assertEqual(events[0], ("content_delta", "hi"))
        self.assertEqual(events[-1][1]["content"], "hi")
        self.assertEqual(calls[0]["extra_body"], {"thinking": {"type": "enabled"}})
        self.assertTrue(calls[0]["stream"])


class TestAnthropicInterface(unittest.TestCase):
    def _client(self, **cfg):
        client = _make_client("anthropic", model="claude-test", **cfg)
        client.provider = MagicMock()
        client.provider.messages.create.return_value = SimpleNamespace(
            content=[SimpleNamespace(type="text", text=" a person walks by ")]
        )
        return client

    def test_send_interleaves_captions_with_images(self):
        client = self._client()

        result = client._send(
            "describe",
            [b"a", b"b"],
            enable_thinking=False,
            image_captions=["Frame 1", "Frame 2"],
        )

        self.assertEqual(result, "a person walks by")
        content = client.provider.messages.create.call_args.kwargs["messages"][0][
            "content"
        ]
        self.assertEqual(
            [part["type"] for part in content],
            ["text", "text", "image", "text", "image"],
        )
        self.assertEqual(content[3]["text"], "Frame 2")

    def test_chat_uses_runtime_options_and_max_tokens_once(self):
        client = self._client(runtime_options={"temperature": 0.2, "max_tokens": 300})

        result = client.chat_with_tools(
            [{"role": "user", "content": "hi"}], enable_thinking=True
        )

        params = client.provider.messages.create.call_args.kwargs
        self.assertEqual(params["max_tokens"], 300)
        self.assertEqual(params["temperature"], 0.2)
        self.assertEqual(result["content"], "a person walks by")
        self.assertIsNone(result["reasoning"])

    def test_options_the_sdk_does_not_declare_go_in_extra_body(self):
        calls: list[dict] = []

        class Messages:
            # Shape of anthropic>=2 messages.create: no temperature/top_p/top_k
            def create(
                self,
                *,
                model,
                max_tokens,
                messages,
                system=None,
                stop_sequences=None,
                extra_body=None,
                timeout=None,
            ):
                calls.append(
                    {"stop_sequences": stop_sequences, "extra_body": extra_body}
                )
                return SimpleNamespace(content=[SimpleNamespace(type="text", text="x")])

        client = self._client(
            runtime_options={
                "temperature": 0.2,
                "stop_sequences": ["END"],
                "extra_body": {"top_k": 5},
            }
        )
        client.provider = SimpleNamespace(messages=Messages())

        self.assertEqual(client._send("describe", []), "x")
        self.assertEqual(calls[0]["stop_sequences"], ["END"])
        self.assertEqual(calls[0]["extra_body"], {"top_k": 5, "temperature": 0.2})

    def test_stream_accepts_thinking_flag(self):
        client = self._client()

        events = _drain(client, enable_thinking=None)

        self.assertEqual(events[0], ("content_delta", "a person walks by"))
        self.assertEqual(events[-1][0], "message")


if __name__ == "__main__":
    unittest.main()
