"""Knows what AI providers and their models can do, and remembers what tests have shown.

There are four abilities, and each job of Frigate needs some of them. A model that can't
look at pictures can still do a job if another one describes the pictures for it, see
helped.py.
"""

import hashlib
import json
import logging
import os
import re
import threading
from collections.abc import Iterable, Mapping
from enum import Enum
from typing import Any, NamedTuple

from frigate.config.camera.genai import (
    GenAIAccountConfig,
    GenAIConfig,
    GenAIProviderEnum,
)
from frigate.const import CONFIG_DIR

logger = logging.getLogger(__name__)


class Ability(str, Enum):
    # look at pictures
    see = "see"
    # use tools, which is how the chat finds things
    tools = "tools"
    # turn texts into numbers that can be compared, for the search
    embed = "embed"
    # write down speech
    hear = "hear"


class Source(str, Enum):
    """How it's known whether a model can do something."""

    test = "test"
    # the server that runs the model says so
    server = "server"
    # Frigate has no way to ask this provider for it
    provider = "provider"
    name = "name"
    unknown = "unknown"


class Known(NamedTuple):
    # None if nobody knows, then Frigate just tries it
    can: bool | None
    source: Source


Provider = GenAIProviderEnum

# What Frigate can ask each provider for. Whether it works depends on the model, too
OFFERS: dict[GenAIProviderEnum, frozenset[Ability]] = {
    Provider.openai: frozenset(Ability),
    Provider.azure_openai: frozenset(Ability),
    Provider.gemini: frozenset(Ability),
    Provider.llamacpp: frozenset(Ability),
    Provider.ollama: frozenset({Ability.see, Ability.tools, Ability.embed}),
    Provider.anthropic: frozenset({Ability.see, Ability.tools}),
    Provider.glm: frozenset({Ability.see, Ability.tools, Ability.embed}),
    Provider.qwen: frozenset({Ability.see, Ability.tools, Ability.embed}),
    Provider.zai: frozenset({Ability.see, Ability.tools}),
}

# these have no way to send pictures to a model for embeddings
TEXT_ONLY_EMBEDDING = {
    Provider.openai,
    Provider.azure_openai,
    Provider.glm,
    Provider.qwen,
}

# names of models that only do one thing
EMBEDDERS = re.compile(r"embed|(^|[/:-])(bge|gte|e5|minilm)([-:]|$)")
TEXT_EMBEDDERS = re.compile(
    r"text-embedding|embed-text|embed-large|(^|[/:-])(bge|gte|e5|minilm)([-:]|$)"
)
LISTENERS = re.compile(r"whisper|transcribe|voxtral|parakeet|canary|(^|[/:-])\w*asr\b")

# Models without eyes. This is only about those that are certain: any other model gets
# the pictures, and a test tells for sure
BLIND = re.compile(
    r"^gpt-3\.5|^gpt-oss|^o1-mini|^o3-mini"
    r"|(^|/)deepseek-(chat|reasoner|r1|v[23])(?!.*vl)"
    r"|(^|/)glm-(4\.[5-7]|5|z1|4-)(?!.*\dv)"
    r"|(^|/)qwen3-coder|(^|/)qwen-turbo"
    r"|(^|/)(codestral|mixtral)"
)
# these are for pictures, whatever else their name says
SEEING = re.compile(r"(^|[^a-z])(vl|vision|llava|\d(\.\d)?v)([^a-z]|$)")


# how many other models to suggest
MAX_PICKED = 4


def look_at_name(provider: GenAIProviderEnum, model: str, ability: Ability) -> Known:
    """Tell from the names of a provider and its model whether it can do something."""
    if ability not in OFFERS.get(provider, frozenset(Ability)):
        return Known(False, Source.provider)

    name = model.lower().removeprefix("models/")
    embeds = bool(EMBEDDERS.search(name))
    listens = bool(LISTENERS.search(name))
    can: bool | None = None

    match ability:
        case Ability.see:
            if SEEING.search(name) or provider == Provider.anthropic:
                can = True
            elif listens or BLIND.search(name) or TEXT_EMBEDDERS.search(name):
                can = False
            elif embeds and provider in TEXT_ONLY_EMBEDDING:
                can = False
        case Ability.tools:
            if provider == Provider.anthropic:
                can = True
            elif embeds or listens:
                can = False
        case Ability.embed:
            can = embeds
        case Ability.hear:
            if embeds:
                can = False
            elif provider == Provider.gemini or listens:
                can = True
            elif provider == Provider.openai:
                # what isn't a server of OpenAI can call its models as it likes
                can = False if re.match(r"(gpt|o\d|chatgpt)-", name) else None

    return Known(can, Source.unknown if can is None else Source.name)


def find_models(
    provider: GenAIProviderEnum, models: Iterable[str], abilities: Iterable[Ability]
) -> dict[str, list[str]]:
    """Pick models of a provider that surely can do something, by their names.

    Args:
        provider: Where the models are
        models: All it has
        abilities: What to look for

    Returns:
        Some for each ability, the shortest names first, as those are the current
        versions and not the ones of a certain day
    """
    names = sorted(models, key=lambda name: (len(name), name))
    picked = {
        ability.value: [
            name for name in names if look_at_name(provider, name, ability).can
        ][:MAX_PICKED]
        for ability in abilities
    }
    return {ability: found for ability, found in picked.items() if found}


class AbilityStore:
    """Remembers what tests have shown, in a file next to the settings.

    There are no names of providers in it, only a fingerprint of what was tested, so that
    another model or address starts anew.
    """

    MAX_TESTED = 200

    def __init__(self, path: str | None = None) -> None:
        self.path = path or os.path.join(CONFIG_DIR, ".genai_abilities.json")
        self._lock = threading.Lock()
        self._stamp: float | None = None
        self._tested: dict[str, dict[str, bool]] = {}

    @staticmethod
    def _fingerprint(config: GenAIConfig | GenAIAccountConfig) -> str:
        parts = [config.provider.value, config.model, config.base_url or ""]
        return hashlib.sha256("\n".join(parts).encode()).hexdigest()[:16]

    def _load(self) -> None:
        # other processes read what the API has written
        try:
            stamp = os.stat(self.path).st_mtime
        except OSError:
            self._stamp, self._tested = None, {}
            return

        if stamp == self._stamp:
            return

        self._stamp = stamp

        try:
            with open(self.path) as file:
                tested = json.load(file)
        except (OSError, ValueError):
            logger.warning("What tests of AI models have shown can't be read")
            tested = {}

        self._tested = tested if isinstance(tested, dict) else {}

    def get(
        self, config: GenAIConfig | GenAIAccountConfig, ability: Ability
    ) -> bool | None:
        """Get what the last test has shown, or None if there was none."""
        with self._lock:
            self._load()
            can = self._tested.get(self._fingerprint(config), {}).get(ability.value)
            return can if isinstance(can, bool) else None

    def put(
        self, config: GenAIConfig | GenAIAccountConfig, ability: Ability, can: bool
    ) -> None:
        """Remember what a test has shown."""
        with self._lock:
            self._load()
            key = self._fingerprint(config)
            # the last one tested is the last to be forgotten
            entry = {**self._tested.pop(key, {}), ability.value: can}
            self._tested[key] = entry

            while len(self._tested) > self.MAX_TESTED:
                self._tested.pop(next(iter(self._tested)))

            draft = f"{self.path}.new"

            try:
                with open(draft, "w") as file:
                    json.dump(self._tested, file)

                os.replace(draft, self.path)
                self._stamp = os.stat(self.path).st_mtime
            except OSError:
                logger.warning("What a test has shown can't be saved")


store = AbilityStore()


def find_ability(
    config: GenAIConfig | GenAIAccountConfig,
    ability: Ability,
    said: bool | None = None,
) -> Known:
    """Find out whether the model of a provider can do something.

    Args:
        config: The settings of the provider
        ability: What it's about
        said: What the server that runs the model says, None if it says nothing
    """
    named = look_at_name(config.provider, config.model, ability)

    if named.source is Source.provider:
        return named

    if (tested := store.get(config, ability)) is not None:
        return Known(tested, Source.test)

    return named if said is None else Known(said, Source.server)


def describe(known: Mapping[Ability, Known]) -> dict[str, dict[str, Any]]:
    """Turn what's known into what the web app gets."""
    return {
        ability.value: {"can": can, "source": source.value}
        for ability, (can, source) in known.items()
    }
