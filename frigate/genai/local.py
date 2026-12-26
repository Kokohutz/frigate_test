"""Tells which AI providers can be used in local mode."""

import re

from frigate.config import FrigateConfig
from frigate.config.camera.genai import (
    GenAIAccountConfig,
    GenAIConfig,
    GenAIProviderEnum,
)
from frigate.config.classification import SemanticSearchModelEnum
from frigate.util.network import Place, find_place

# only their makers have these models
CLOUD_ONLY = {GenAIProviderEnum.azure_openai, GenAIProviderEnum.gemini}

# these don't have an address of their own, so somebody has to run them
SELF_HOSTED = {GenAIProviderEnum.llamacpp, GenAIProviderEnum.ollama}


def find_model(config: GenAIConfig | GenAIAccountConfig) -> Place:
    """Find out where the model of a provider runs, as far as Frigate can know that."""
    if address := find_server(config):
        return find_place(address)

    if config.provider in SELF_HOSTED and not is_cloud_model(config):
        return Place.unknown

    return Place.internet


def find_server(config: GenAIConfig | GenAIAccountConfig) -> str | None:
    """Get the address of the server that runs a model, None if only its maker does."""
    if config.provider in CLOUD_ONLY or is_cloud_model(config):
        return None

    address = config.base_url or config.provider_options.get("base_url")
    return str(address) if address else None


def is_cloud_model(config: GenAIConfig | GenAIAccountConfig) -> bool:
    """Tell whether an Ollama server hands a model on to the servers of its maker."""
    return config.provider == GenAIProviderEnum.ollama and bool(
        re.search(r"[:-]cloud$", config.model)
    )


def without_cloud(config: GenAIConfig) -> GenAIConfig | None:
    """Get what's left of a provider in local mode, or None if that's nothing."""
    if config.router is None:
        return config if find_model(config) == Place.home else None

    accounts = [
        account
        for account in config.router.accounts
        if account.enabled and find_model(account) == Place.home
    ]

    if not accounts:
        return None

    router = config.router.model_copy(update={"accounts": accounts})
    return config.model_copy(update={"router": router})


def explain_no_search(config: FrigateConfig) -> str | None:
    """Explain why local mode doesn't allow to search by meaning, or None if it does."""
    model = config.semantic_search.model

    if (
        not config.local_mode
        or not model
        or isinstance(model, SemanticSearchModelEnum)
        or without_cloud(config.genai[model]) is not None
    ):
        return None

    return (
        f"Local mode is on, and {model}, which semantic search uses, isn't in your "
        "network"
    )
