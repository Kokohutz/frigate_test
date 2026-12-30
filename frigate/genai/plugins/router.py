"""GenAI provider that spreads requests over several accounts.

Each request goes to one account picked by the pool's strategy among those with
room left under their limits and not cooling down after errors. A failed call
puts that account on a cooldown and the request moves to the next account, up
to max_attempts.
"""

import logging
from collections.abc import AsyncGenerator, Callable
from typing import Any, TypeVar

import numpy as np

from frigate.config.camera.genai import (
    GenAIAccountConfig,
    GenAIConfig,
    GenAIProviderEnum,
    GenAIRouterConfig,
)
from frigate.genai import GenAIClient, get_provider, register_genai_provider
from frigate.genai.abilities import Ability, Known, Source
from frigate.genai.router import UsageStore, account_key

logger = logging.getLogger(__name__)

T = TypeVar("T")


@register_genai_provider(GenAIProviderEnum.router)
class RouterClient(GenAIClient):
    """Routes each call to an account in the pool with capacity left."""

    store = UsageStore()

    def _init_provider(self) -> Any:
        self.router: GenAIRouterConfig = self.genai_config.router or GenAIRouterConfig()
        self.pool_id = "|".join(account_key(a) for a in self.router.accounts)
        self._members: dict[str, GenAIClient] = {}
        # the router itself is always usable; members connect on first use
        return self

    # members

    def _member(self, account: GenAIAccountConfig) -> GenAIClient | None:
        client = self._members.get(account.name)
        if client is not None:
            return client if client.ensure_provider() else None

        try:
            client = get_provider(account.provider)(
                GenAIConfig(
                    provider=account.provider,
                    anthropic_api=account.anthropic_api,
                    api_key=account.api_key,
                    base_url=account.base_url,
                    model=account.model,
                    roles=[],
                    provider_options=account.provider_options,
                    runtime_options=account.runtime_options,
                ),
                timeout=self.timeout,
                validate_model=self.validate_model,
            )
        except Exception as e:
            # the exception text can carry request details; log the type only
            logger.warning(
                "GenAI router: could not set up account %s (%s)",
                account.name,
                type(e).__name__,
            )
            return None

        self._members[account.name] = client
        return client if client.provider is not None else None

    def _enabled(self) -> list[GenAIAccountConfig]:
        return [a for a in self.router.accounts if a.enabled]

    def _route(
        self,
        call: Callable[[GenAIClient], T],
        succeeded: Callable[[T], bool],
        failed_value: T,
        usable: Callable[[GenAIClient], bool] | None = None,
        allowed: set[str] | None = None,
    ) -> T:
        tried: set[str] = set()
        for _ in range(self.router.max_attempts):
            account = self.store.reserve(self.pool_id, self.router, tried, allowed)
            if account is None:
                break
            tried.add(account.name)

            client = self._member(account)
            if client is None:
                self.store.record(account, self.router, False, "unreachable")
                continue
            if usable is not None and not usable(client):
                # not a failure of the account, just the wrong tool for this call
                self.store.release(account)
                continue

            try:
                result = call(client)
            except Exception as e:
                self.store.record(account, self.router, False, type(e).__name__)
                continue

            if succeeded(result):
                self.store.record(account, self.router, True)
                return result
            self.store.record(account, self.router, False, "no response")

        if not tried:
            logger.warning(
                "GenAI router: every account is at its limit, cooling down or turned off"
            )
        return failed_value

    # requests

    def _send(
        self,
        prompt: str,
        images: list[bytes],
        response_format: dict | None = None,
        enable_thinking: bool = False,
        image_captions: list[str] | None = None,
    ) -> str | None:
        return self._route(
            lambda c: c._send(
                prompt, images, response_format, enable_thinking, image_captions
            ),
            lambda r: bool(r),
            None,
            usable=(lambda c: c.supports_vision) if images else None,
        )

    def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | None = "auto",
        enable_thinking: bool | None = None,
    ) -> dict[str, Any]:
        return self._route(
            lambda c: c.chat_with_tools(messages, tools, tool_choice, enable_thinking),
            lambda r: r.get("finish_reason") != "error",
            {
                "content": None,
                "reasoning": None,
                "tool_calls": None,
                "finish_reason": "error",
            },
        )

    async def chat_with_tools_stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | None = "auto",
        enable_thinking: bool | None = None,
    ) -> AsyncGenerator[tuple[str, Any], None]:
        error_message = {
            "content": None,
            "reasoning": None,
            "tool_calls": None,
            "finish_reason": "error",
        }
        tried: set[str] = set()

        for _ in range(self.router.max_attempts):
            account = self.store.reserve(self.pool_id, self.router, tried)
            if account is None:
                break
            tried.add(account.name)

            client = self._member(account)
            if client is None:
                self.store.record(account, self.router, False, "unreachable")
                continue

            started = False
            try:
                async for kind, value in client.chat_with_tools_stream(
                    messages, tools, tool_choice, enable_thinking
                ):
                    failed = (
                        kind == "message"
                        and isinstance(value, dict)
                        and value.get("finish_reason") == "error"
                    )
                    if failed and not started:
                        # nothing reached the caller yet, so another account
                        # can still answer
                        raise RuntimeError("error before any output")
                    started = True
                    yield kind, value
            except Exception as e:
                if started:
                    self.store.record(account, self.router, False, type(e).__name__)
                    yield ("message", error_message)
                    return
                self.store.record(account, self.router, False, type(e).__name__)
                continue

            self.store.record(account, self.router, True)
            return

        yield ("message", error_message)

    def embed(
        self,
        texts: list[str] | None = None,
        images: list[bytes] | None = None,
    ) -> list[np.ndarray]:
        # vectors from different models cannot be compared, so embeddings only
        # fail over between accounts running the first account's model
        enabled = self._enabled()
        if not enabled:
            return []
        first = enabled[0]
        same_model = {
            a.name
            for a in enabled
            if a.provider == first.provider and a.model == first.model
        }
        return self._route(
            lambda c: c.embed(texts, images),
            lambda r: bool(r),
            [],
            usable=lambda c: c.supports_embeddings,
            allowed=same_model,
        )

    def transcribe(
        self,
        audio: bytes,
        language: str | None = None,
        mime_type: str = "audio/wav",
    ) -> str | None:
        return self._route(
            lambda c: c.transcribe(audio, language, mime_type),
            lambda r: r is not None,
            None,
            usable=lambda c: c.supports_transcription,
        )

    # capabilities

    def find_ability(self, ability: Ability) -> Known:
        """Find out whether one of the accounts can do something."""
        members = [self._member(account) for account in self._enabled()]
        known = [m.find_ability(ability) for m in members if m is not None]

        for can in (True, None, False):
            for one in known:
                if one.can is can:
                    return one

        return Known(None, Source.unknown)

    def _any(self, check: Callable[[GenAIClient], bool]) -> bool:
        for account in self._enabled():
            client = self._member(account)
            if client is not None and check(client):
                return True
        return False

    @property
    def supports_vision(self) -> bool:
        return self._any(lambda c: c.supports_vision)

    @property
    def supports_embeddings(self) -> bool:
        enabled = self._enabled()
        if not enabled:
            return False
        client = self._member(enabled[0])
        return client is not None and client.supports_embeddings

    @property
    def supports_transcription(self) -> bool:
        return self._any(lambda c: c.supports_transcription)

    def list_models(self) -> list[str]:
        return sorted({a.model for a in self._enabled() if a.model})

    def get_context_size(self) -> int:
        # prompts are sized for the smallest window any account might serve
        sizes = [c.get_context_size() for c in self._members.values()]
        if not sizes:
            enabled = self._enabled()
            client = self._member(enabled[0]) if enabled else None
            return client.get_context_size() if client else super().get_context_size()
        return min(sizes)

    def estimate_image_tokens(self, width: int, height: int) -> float:
        for account in self._enabled():
            client = self._member(account)
            if client is not None:
                return client.estimate_image_tokens(width, height)
        return (width * height) / 1250

    def status(self) -> list[dict[str, Any]]:
        return self.store.status(self.router)
