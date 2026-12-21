"""Z.AI Provider for Frigate AI (OpenAI-compatible coding API).

Z.AI is the international/coding-focused brand of Zhipu AI. It exposes the
GLM model family (including the GLM-4.5/4.6/5 series) via an OpenAI-compatible
HTTP API at ``https://api.z.ai/api/coding/paas/v4/``.

Unlike the standard OpenAI API, Z.AI accepts an additional top-level
``thinking`` parameter that toggles the GLM "thinking" / chain-of-thought
reasoning mode. The OpenAI Python SDK does not have native typing for that
parameter, so this provider forwards it through ``extra_body``.

``provider_options.thinking`` sets the default for chat. The per-request
toggle in the chat UI overrides it, and descriptions always run with thinking
off, matching the other providers.

Example config.yml entry::

    genai:
      zai:
        provider: zai
        api_key: your-zai-api-key
        model: glm-5
        provider_options:
          thinking: true            # enable GLM thinking mode
        runtime_options:
          temperature: 1.0
          max_tokens: 4096
"""

import logging
from typing import Any

from frigate.config import GenAIProviderEnum
from frigate.genai import register_genai_provider
from frigate.genai.plugins.openai import OpenAIClient

logger = logging.getLogger(__name__)

# Z.AI OpenAI-compatible coding endpoint
_ZAI_BASE_URL = "https://api.z.ai/api/coding/paas/v4"

# GLM families with a hybrid thinking mode that the API can switch per request
_THINKING_MODEL_PREFIXES = ("glm-5", "glm-4.6", "glm-4.5", "glm-z1")


@register_genai_provider(GenAIProviderEnum.zai)
class ZAIClient(OpenAIClient):
    """Z.AI client matching the official curl shape, including ``thinking``."""

    _internal_provider_options = frozenset({"context_size", "thinking"})

    def _client_options(self) -> dict[str, Any]:
        options = super()._client_options()
        options.setdefault("base_url", _ZAI_BASE_URL)
        return options

    @property
    def supports_toggleable_thinking(self) -> bool:
        return self.genai_config.model.lower().startswith(_THINKING_MODEL_PREFIXES)

    def _thinking(self, enable_thinking: bool | None) -> dict[str, Any] | None:
        """Return the ``thinking`` object for this request, or None to omit it.

        An explicit per-request choice wins over ``provider_options.thinking``,
        which may be a bool, a string such as ``"enabled"`` or a raw object.
        """
        if enable_thinking is not None:
            if not self.supports_toggleable_thinking:
                return None
            return {"type": "enabled" if enable_thinking else "disabled"}

        configured = self.genai_config.provider_options.get("thinking")
        if isinstance(configured, dict):
            return configured
        if isinstance(configured, str):
            enabled = configured.strip().lower() not in (
                "",
                "false",
                "disabled",
                "off",
                "0",
            )
            return {"type": "enabled" if enabled else "disabled"}
        if configured is None:
            return None
        return {"type": "enabled" if configured else "disabled"}

    def _extra_request_params(self, enable_thinking: bool | None) -> dict[str, Any]:
        thinking = self._thinking(enable_thinking)
        if thinking is None:
            return {}

        extra_body = dict(self.genai_config.runtime_options.get("extra_body") or {})
        extra_body["thinking"] = thinking
        return {"extra_body": extra_body}

    def list_models(self) -> list[str]:
        return [
            "glm-5",
            "glm-4.6",
            "glm-4.5",
            "glm-4.5-air",
            "glm-4.5-flash",
            "glm-4-plus",
            "glm-4v-plus",
            "glm-4v",
            "glm-4v-flash",
            "glm-z1-flash",
        ]

    def get_context_size(self) -> int:
        if "context_size" in self.genai_config.provider_options:
            return int(self.genai_config.provider_options["context_size"])
        model = self.genai_config.model.lower()
        if model.startswith("glm-5"):
            return 200_000
        if "4v" in model or "4-" in model or "4.5" in model or "4.6" in model:
            return 128_000
        return 8_192
