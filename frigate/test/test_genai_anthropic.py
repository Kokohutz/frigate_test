"""Unit tests for the Anthropic GenAI provider's message conversion."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from frigate.config import GenAIConfig
from frigate.genai.plugins.anthropic import AnthropicClient
from frigate.genai.utils import build_assistant_message_for_conversation


class TestAnthropicMessageConversion(unittest.TestCase):
    def test_tool_loop_is_converted(self):
        messages = [
            {"role": "system", "content": "You are Frigate."},
            {"role": "user", "content": "any people today?"},
            build_assistant_message_for_conversation(
                None,
                [
                    {"id": "t1", "name": "search_objects", "arguments": {"q": 1}},
                    {"id": "t2", "name": "get_recap", "arguments": {}},
                ],
            ),
            {"role": "tool", "tool_call_id": "t1", "content": '{"events": []}'},
            {"role": "tool", "tool_call_id": "t2", "content": "{}"},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "here is the frame"},
                    {
                        "type": "image_url",
                        "image_url": {"url": "data:image/png;base64,QUJD"},
                    },
                ],
            },
        ]

        system, converted = AnthropicClient._convert_messages(messages)

        self.assertEqual(system, "You are Frigate.")
        self.assertEqual([m["role"] for m in converted], ["user", "assistant", "user"])

        tool_uses = converted[1]["content"]
        self.assertEqual([b["type"] for b in tool_uses], ["tool_use", "tool_use"])
        self.assertEqual(tool_uses[0]["input"], {"q": 1})
        self.assertEqual(tool_uses[0]["id"], "t1")

        last = converted[2]["content"]
        self.assertEqual(
            [b["type"] for b in last], ["tool_result", "tool_result", "text", "image"]
        )
        self.assertEqual(last[0]["tool_use_id"], "t1")
        self.assertEqual(last[3]["source"]["media_type"], "image/png")
        self.assertEqual(last[3]["source"]["data"], "QUJD")
        json.dumps(converted)  # serialisable

    def test_parse_response_joins_text_blocks(self):
        result = SimpleNamespace(
            content=[
                SimpleNamespace(type="text", text="Hello "),
                SimpleNamespace(type="text", text="world"),
                SimpleNamespace(type="tool_use", id="x", name="n", input={"a": 1}),
            ]
        )
        parsed = AnthropicClient._parse_response(result)
        self.assertEqual(parsed["content"], "Hello world")
        self.assertEqual(parsed["finish_reason"], "tool_calls")
        self.assertEqual(parsed["tool_calls"][0]["arguments"], {"a": 1})


class TestAsking(unittest.TestCase):
    def setUp(self):
        config = GenAIConfig(provider="anthropic", model="m", api_key="k")
        self.client = AnthropicClient(config)
        self.client.provider = MagicMock()
        self.create = self.client.provider.messages.create

    def test_thinking_comes_before_the_answer(self):
        thinking = SimpleNamespace(type="thinking", thinking="")
        text = SimpleNamespace(type="text", text=" A dog. ")
        self.create.return_value = SimpleNamespace(content=[thinking, text])
        self.assertEqual(self.client._send("What?", [b"jpeg"]), "A dog.")

    def test_trying_it_out_tells_what_is_wrong(self):
        error = RuntimeError("Error code: 401 - {...}")
        error.body = {"error": {"message": "invalid x-api-key"}}
        self.create.side_effect = error

        with self.assertRaisesRegex(RuntimeError, "^invalid x-api-key$"):
            self.client.try_out("What?", b"jpeg")

        self.assertIsNone(self.client._send("What?", []))

    def test_models(self):
        with patch.object(self.client, "_connect") as connect:
            models = connect.return_value.with_options.return_value.models
            models.list.return_value.data = [SimpleNamespace(id="a")]
            self.assertEqual(self.client.list_models(), ["a"])
            models.list.side_effect = RuntimeError("no such page")
            self.assertEqual(self.client.list_models(), [])


if __name__ == "__main__":
    unittest.main()
