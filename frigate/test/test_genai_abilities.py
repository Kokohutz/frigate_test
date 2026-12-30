"""What AI providers can do, how they prove it, and how one sees for another."""

import asyncio
import os
import re
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

from frigate.api.app import _config_data_to_updates
from frigate.config import FrigateConfig, GenAIConfig
from frigate.genai import GenAIClient
from frigate.genai.abilities import (
    Ability,
    AbilityStore,
    Source,
    find_ability,
    find_models,
    look_at_name,
)
from frigate.genai.helped import NOT_SEEN, HelpedClient
from frigate.genai.manager import GenAIClientManager
from frigate.genai.trial import _draw_number, _draw_square, try_ability

PICTURE = _draw_square()
URL = {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,/9j/"}}


def make_config(**changes) -> GenAIConfig:
    return GenAIConfig(
        **{"provider": "openai", "model": "mystery", "roles": [], **changes}
    )


class FakeClient(GenAIClient):
    """Answers with what it's told to, and remembers what it was asked."""

    def __init__(self, answer="fine", config=None, vectors=None):
        self.answer = answer
        self.vectors = vectors
        self.asked = []
        super().__init__(config or make_config())

    def _init_provider(self):
        return self

    def _send(self, prompt, images, *args, **kwargs):
        self.asked.append((prompt, images, kwargs.get("image_captions")))
        return self.answer(prompt, images) if callable(self.answer) else self.answer

    def chat_with_tools(self, messages, tools=None, *args):
        self.asked.append(messages)
        return self.answer

    async def chat_with_tools_stream(self, messages, *args):
        self.asked.append(messages)
        yield "message", self.answer

    def embed(self, texts=None, images=None):
        self.asked.append((texts, images))
        return [
            np.array(self.vectors(one)) for one in [*(texts or []), *(images or [])]
        ]

    def transcribe(self, audio, language=None, mime_type="audio/wav"):
        return self.answer


class StoreCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "abilities.json")
        self.store = AbilityStore(self.path)

        for place in ("frigate.genai.abilities.store", "frigate.genai.trial.store"):
            patcher = patch(place, self.store)
            patcher.start()
            self.addCleanup(patcher.stop)


class TestNames(unittest.TestCase):
    def test_what_names_tell(self):
        for provider, model, abilities in (
            # see, tools, embed, hear
            ("openai", "gpt-4o", (None, None, False, False)),
            ("openai", "whisper-1", (False, False, False, True)),
            ("openai", "gpt-4o-mini-transcribe", (False, False, False, True)),
            ("openai", "text-embedding-3-small", (False, False, True, False)),
            ("openai", "deepseek-chat", (False, None, False, None)),
            ("openai", "someone/llava-7b", (True, None, False, None)),
            ("gemini", "models/gemini-2.5-flash", (None, None, False, True)),
            ("gemini", "gemini-embedding-2", (None, False, True, False)),
            ("anthropic", "whatever", (True, True, False, False)),
            ("glm", "glm-4.6", (False, None, False, False)),
            ("glm", "glm-4.6v", (True, None, False, False)),
            ("glm", "glm-4v-flash", (True, None, False, False)),
            ("zai", "glm-5", (False, None, False, False)),
            ("qwen", "qwen2.5-vl-7b-instruct", (True, None, False, False)),
            ("ollama", "nomic-embed-text", (False, False, True, False)),
            ("ollama", "qwen3-vl-embedding", (True, False, True, False)),
            ("ollama", "bge-m3:latest", (False, False, True, False)),
            ("llamacpp", "qwen3-asr", (False, False, False, True)),
        ):
            with self.subTest(model=model):
                found = tuple(
                    look_at_name(make_config(provider=provider).provider, model, a).can
                    for a in Ability
                )
                self.assertEqual(found, abilities)

    def test_other_models(self):
        models = [
            "whisper-1-2026-01-01",
            "whisper-1",
            "gpt-4o",
            "text-embedding-3-large",
        ]
        self.assertEqual(
            find_models(make_config().provider, models, list(Ability)),
            {
                "embed": ["text-embedding-3-large"],
                "hear": ["whisper-1", "whisper-1-2026-01-01"],
            },
        )


class TestStore(StoreCase):
    def test_tests_count_more_than_anything_else(self):
        config = make_config(model="deepseek-chat")
        self.assertEqual(find_ability(config, Ability.see), (False, Source.name))
        self.assertEqual(find_ability(config, Ability.see, True), (True, Source.server))
        self.store.put(config, Ability.see, True)
        self.assertEqual(find_ability(config, Ability.see, False), (True, Source.test))

        # but Frigate has no way to ask Claude for this
        claude = make_config(provider="anthropic")
        self.store.put(claude, Ability.hear, True)
        self.assertEqual(find_ability(claude, Ability.hear), (False, Source.provider))

    def test_another_model_or_address_starts_anew(self):
        self.store.put(make_config(), Ability.see, False)
        self.store.put(make_config(), Ability.tools, True)
        self.assertIs(self.store.get(make_config(api_key="x"), Ability.see), False)

        for changes in ({"model": "b"}, {"base_url": "http://b"}):
            self.assertIsNone(self.store.get(make_config(**changes), Ability.see))

    def test_other_processes_notice(self):
        other = AbilityStore(self.path)
        self.assertIsNone(other.get(make_config(), Ability.see))
        self.store.put(make_config(), Ability.see, False)
        self.assertIs(other.get(make_config(), Ability.see), False)

    def test_broken_file_and_limit(self):
        with open(self.path, "w") as file:
            file.write("{")

        self.assertIsNone(self.store.get(make_config(), Ability.see))
        self.store.MAX_TESTED = 2

        for model in ("a", "b", "c"):
            self.store.put(make_config(model=model), Ability.see, True)

        self.assertIsNone(self.store.get(make_config(model="a"), Ability.see))
        self.assertTrue(self.store.get(make_config(model="b"), Ability.see))


class TestHelped(StoreCase):
    def setUp(self):
        super().setUp()
        self.eyes = FakeClient("a man with a red bag")
        self.client = FakeClient("He brings a bag.")
        self.helped = HelpedClient(self.client, lambda: self.eyes)

    def test_description_gets_text_instead_of_pictures(self):
        answer = self.helped._send(
            "What happens?", [PICTURE, PICTURE], image_captions=["at 1", "at 2"]
        )
        self.assertEqual(answer, "He brings a bag.")
        prompt, images, captions = self.eyes.asked[0]
        self.assertIn("2 pictures", prompt)
        self.assertEqual((images, captions), ([PICTURE, PICTURE], ["at 1", "at 2"]))
        prompt, images, _ = self.client.asked[0]
        self.assertTrue(prompt.startswith("What happens?"))
        self.assertIn("a man with a red bag", prompt)
        self.assertEqual(images, [])

    def test_no_description_without_eyes(self):
        for eyes in (
            None,
            FakeClient(None),
            FakeClient(config=make_config(model="glm-5")),
        ):
            helped = HelpedClient(self.client, lambda eyes=eyes: eyes)
            self.assertIsNone(helped._send("What happens?", [PICTURE]))

        self.assertEqual(self.client.asked, [])
        self.assertEqual(helped._send("Hello", []), "He brings a bag.")

    def test_chat_looks_only_once_at_each_picture(self):
        message = {"role": "user", "content": [{"type": "text", "text": "Who?"}, URL]}
        messages = [{"role": "system", "content": "Be nice."}, message]
        self.helped.chat_with_tools(messages, [])

        async def stream():
            return [e async for e in self.helped.chat_with_tools_stream(messages)]

        self.assertEqual(asyncio.run(stream()), [("message", "He brings a bag.")])
        self.assertEqual(len(self.eyes.asked), 1)
        self.assertIn("Who?", self.eyes.asked[0][0])

        for system, asked in self.client.asked:
            self.assertEqual(system, messages[0])
            self.assertTrue(asked["content"].startswith("Who?"))
            self.assertIn("a man with a red bag", asked["content"])

        # the conversation itself keeps its picture
        self.assertEqual(message["content"][1], URL)

    def test_chat_goes_on_without_eyes(self):
        helped = HelpedClient(self.client, lambda: None)
        helped.chat_with_tools([{"role": "user", "content": [URL]}])
        self.assertEqual(self.client.asked[0][0]["content"], NOT_SEEN)
        self.assertFalse(helped.supports_vision)

    def test_search_by_descriptions(self):
        self.client.vectors = lambda text: [len(text)]
        vectors = self.helped.embed(images=[PICTURE])
        self.assertEqual(self.client.asked, [(["a man with a red bag"], None)])
        self.assertEqual(vectors[0].tolist(), [len("a man with a red bag")])
        self.eyes.answer = None

        with self.assertRaises(ValueError):
            self.helped.embed(images=[PICTURE])


class TestManager(StoreCase):
    def make(self, **changes) -> FrigateConfig:
        return FrigateConfig(
            **{
                "mqtt": {"enabled": False},
                "cameras": {},
                "genai": {
                    "brain": {
                        "provider": "zai",
                        "model": "glm-5",
                        "api_key": "k",
                        "roles": ["descriptions", "chat"],
                        "pictures_by": "eyes",
                    },
                    "eyes": {
                        "provider": "openai",
                        "model": "llava",
                        "api_key": "k",
                        "base_url": "http://192.168.0.9/v1",
                        "roles": [],
                    },
                },
                **changes,
            }
        )

    def test_helper_is_used(self):
        manager = GenAIClientManager(self.make())
        client = manager.description_client
        self.assertIsInstance(client, HelpedClient)
        self.assertIs(client._find_eyes(), manager.get_client("eyes"))
        self.assertTrue(client.supports_vision)

    def test_local_mode_names_who_is_away(self):
        config = self.make(local_mode=True)
        self.assertIn("brain", GenAIClientManager(config).explain_blocked("chat"))

        for name in ("brain", "eyes"):
            config.genai[name].base_url = "http://192.168.0.9/v1"

        manager = GenAIClientManager(config)
        self.assertIsNone(manager.explain_blocked("descriptions"))
        config.genai["eyes"].base_url = "https://example.com/v1"
        manager.update_config(config)
        self.assertIn("eyes", manager.explain_blocked("descriptions"))
        # it can still talk
        self.assertIsNone(manager.explain_blocked("chat"))
        self.assertFalse(manager.chat_client.supports_vision)

    def test_wrong_helpers_are_refused(self):
        for helper, problem in (("nobody", "nobody"), ("brain", "another")):
            genai = {n: g.model_dump() for n, g in self.make().genai.items()}
            genai["brain"]["pictures_by"] = helper

            with self.assertRaisesRegex(ValueError, problem):
                self.make(genai=genai)

        genai["brain"]["pictures_by"] = "eyes"
        genai["eyes"]["pictures_by"] = "brain"

        with self.assertRaisesRegex(ValueError, "can't have another"):
            self.make(genai=genai)

    def test_copy_keeps_the_key(self):
        saved = {
            "genai": {
                "a": {
                    "provider": "openai",
                    "api_key": "{FRIGATE_KEY}",
                    "model": "gpt-4o",
                    "roles": ["chat"],
                    "runtime_options": {"temperature": 1},
                }
            }
        }
        sent = {"copy_of": "a", "model": "whisper-1", "roles": ["transcribe"]}
        updates, error = _config_data_to_updates(
            {"genai": {"a-speech": sent}}, saved, SimpleNamespace(environment_vars={})
        )
        self.assertIsNone(error)
        self.assertEqual(
            updates,
            {
                "genai.a-speech.provider": "openai",
                "genai.a-speech.api_key": "{FRIGATE_KEY}",
                "genai.a-speech.model": "whisper-1",
                "genai.a-speech.roles": ["transcribe"],
            },
        )


class TestTrial(StoreCase):
    def test_seeing(self):
        with patch("frigate.genai.trial.random.randint", return_value=4711):
            for answer, works in (("4711", True), ("It's 4,711.", True), ("42", False)):
                client = FakeClient(answer)
                outcome = try_ability(client, Ability.see)
                self.assertEqual((outcome.works, outcome.said), (works, answer))
                self.assertIs(self.store.get(client.genai_config, Ability.see), works)
                self.assertIs(client.supports_vision, works)

    def test_only_reasons_of_the_model_are_remembered(self):
        import logging

        log = logging.getLogger("frigate.genai.plugins.openai")

        for message, stays in (
            ("Error 401: wrong key sk-abcdefgh1234 or secret", False),
            ("Error 404: this model does not support image input", True),
        ):

            def fail(*_, message=message):
                log.warning("OpenAI returned an error: %s", message)

            config = make_config(model=message[:9], api_key="secret")
            outcome = try_ability(FakeClient(fail, config), Ability.see)
            self.assertFalse(outcome.works)
            self.assertIn(message[:9], outcome.detail)
            self.assertNotIn("secret", outcome.detail)
            self.assertNotIn("abcdefgh", outcome.detail)
            self.assertEqual(self.store.get(config, Ability.see) is False, stays)

        self.assertEqual(logging.getLogger("frigate.genai").handlers, [])

    def test_help_says_nothing_about_the_model(self):
        with patch("frigate.genai.trial.random.randint", return_value=4711):
            blind = FakeClient(lambda prompt, _: re.search(r"\d{4}", prompt)[0])
            helped = HelpedClient(blind, lambda: FakeClient("There is 4711"))
            self.assertTrue(try_ability(helped, Ability.see).works)

        self.assertIsNone(self.store.get(blind.genai_config, Ability.see))

    def test_tools(self):
        call = {"id": "1", "name": "get_temperature", "arguments": {}}

        for answer, works in (
            ({"tool_calls": [call]}, True),
            ({"content": "I guess 20 degrees"}, False),
        ):
            outcome = try_ability(FakeClient(answer), Ability.tools)
            self.assertIs(outcome.works, works)

    def test_embedding(self):
        client = FakeClient(vectors=lambda text: [1.0, "red" in text, "soup" in text])
        self.assertTrue(try_ability(client, Ability.embed).works)
        outcome = try_ability(FakeClient(vectors=lambda _: [1.0]), Ability.embed)
        self.assertFalse(outcome.works)

    def test_seeing_of_models_for_search(self):
        def vectors(one):
            is_red = isinstance(one, bytes) or "red" in one
            return [1.0, 0.0] if is_red else [0.0, 1.0]

        client = FakeClient(None, make_config(model="embed-x"), vectors)

        self.store.put(client.genai_config, Ability.embed, True)
        self.assertTrue(try_ability(client, Ability.see).works)

    def test_hearing(self):
        for said, works in (
            ("The red car is waiting at the front door.", True),
            ("Thank you for watching!", False),
        ):
            self.assertIs(try_ability(FakeClient(said), Ability.hear).works, works)

    def test_drawings_differ(self):
        self.assertNotEqual(_draw_number("1234"), _draw_number("1235"))


class TestOpenAIEmbedding(unittest.TestCase):
    def test_texts_only(self):
        from frigate.genai.plugins.openai import OpenAIClient

        client = OpenAIClient(make_config(model="text-embedding-3-small", api_key="k"))
        client.provider = MagicMock()
        client.provider.embeddings.create.return_value = SimpleNamespace(
            data=[
                SimpleNamespace(index=1, embedding=[2.0]),
                SimpleNamespace(index=0, embedding=[1.0]),
            ]
        )
        self.assertTrue(client.supports_embeddings)
        self.assertFalse(client.supports_transcription)
        vectors = client.embed(["a", "b"])
        self.assertEqual([v.tolist() for v in vectors], [[1.0], [2.0]])

        with self.assertRaisesRegex(ValueError, "pictures"):
            client.embed(images=[PICTURE])

        client.provider.embeddings.create.side_effect = RuntimeError("no")

        with self.assertRaises(ValueError):
            client.embed(["a"])


if __name__ == "__main__":
    unittest.main()
