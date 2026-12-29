"""Anthropic Claude Provider for Frigate AI.

There are two ways to Claude: the chat API, or the Claude Agent SDK (see agent_sdk.py).
"""

import asyncio
import base64
import inspect
import json
import logging
from collections.abc import AsyncGenerator
from typing import Any

from frigate.config import GenAIConfig, GenAIProviderEnum
from frigate.config.camera.genai import AnthropicApiEnum
from frigate.genai import GenAIClient, agent_sdk, register_genai_provider
from frigate.genai.utils import interleave_images

logger = logging.getLogger(__name__)

# The smallest context window of all Claude models
_CONTEXT_SIZE = 200_000
# The prompts ask for short answers, but thinking counts as well, and current models
# always do that. With too little, there would be no answer at all
_DEFAULT_MAX_TOKENS = 16_000
_ERROR_RESULT: dict[str, Any] = {
    "content": None,
    "reasoning": None,
    "tool_calls": None,
    "finish_reason": "error",
}


def _create_parameters(provider: Any) -> frozenset[str] | None:
    """Keyword arguments ``messages.create`` declares, or None if unknown."""
    try:
        signature = inspect.signature(provider.messages.create)
    except (AttributeError, TypeError, ValueError):
        return None
    if any(p.kind is p.VAR_KEYWORD for p in signature.parameters.values()):
        return None
    return frozenset(signature.parameters)


@register_genai_provider(GenAIProviderEnum.anthropic)
class AnthropicClient(GenAIClient):
    """Generative AI client for Frigate using Anthropic Claude.

    Example config.yml entry::

        genai:
          claude:
            provider: anthropic
            # or agent_sdk
            anthropic_api: chat
            api_key: "{FRIGATE_ANTHROPIC_API_KEY}"
            model: the-name-of-a-claude-model
            # Optional: point at a proxy / custom endpoint
            # base_url: https://your-proxy.example.com
    """

    def __new__(
        cls, genai_config: GenAIConfig, *args: Any, **kwargs: Any
    ) -> "AnthropicClient":
        """Create the client for the chosen way to Claude."""
        if genai_config.anthropic_api == AnthropicApiEnum.agent_sdk:
            cls = AgentSdkClient

        return super().__new__(cls)

    def _init_provider(self) -> Any:
        return self._connect()

    def _connect(self) -> Any:
        """Get ready to use the chat API, without connecting yet."""
        try:
            import anthropic
        except ImportError:
            logger.error(
                "anthropic package is not installed. "
                "Install it with: pip install anthropic"
            )
            return None

        kwargs: dict[str, Any] = {"api_key": self.genai_config.api_key}
        if self.genai_config.base_url:
            kwargs["base_url"] = self.genai_config.base_url

        try:
            return anthropic.Anthropic(**kwargs)
        except Exception as e:
            logger.error("Failed to initialize Anthropic client: %s", e)
            return None

    def _max_tokens(self) -> int:
        # max_tokens may be set in runtime_options (like the other providers)
        # or provider_options
        return int(
            self.genai_config.runtime_options.get(
                "max_tokens",
                self.genai_config.provider_options.get(
                    "max_tokens", _DEFAULT_MAX_TOKENS
                ),
            )
        )

    def _runtime_options(self) -> dict[str, Any]:
        """runtime_options as keyword arguments for ``messages.create``.

        max_tokens is always passed explicitly. Options the installed SDK does
        not declare (recent SDKs dropped ``temperature``, ``top_p`` and
        ``top_k``) would raise TypeError, so they ride along in ``extra_body``
        and the API decides whether the model accepts them.
        """
        known = _create_parameters(self.provider)
        options: dict[str, Any] = {}
        extra_body: dict[str, Any] = {}
        for key, value in self.genai_config.runtime_options.items():
            if key == "max_tokens":
                continue
            if key == "extra_body" and isinstance(value, dict):
                extra_body.update(value)
            elif known is None or key in known:
                options[key] = value
            else:
                extra_body[key] = value
        if extra_body:
            options["extra_body"] = extra_body
        return options

    def _send(
        self,
        prompt: str,
        images: list[bytes],
        response_format: dict | None = None,
        enable_thinking: bool = False,
        image_captions: list[str] | None = None,
    ) -> str | None:
        """Submit a request to Claude.

        Extended thinking needs a token budget with older models and can't be turned
        off with current ones, so the toggle is ignored here as for OpenAI.
        """
        if self.provider is None:
            return None

        try:
            return self._ask(prompt, images, response_format, image_captions)
        except Exception as e:
            logger.warning("Anthropic returned an error: %s", str(e))
            return None

    def try_out(self, prompt: str, picture: bytes) -> str:
        """Ask a question like any other, but don't hide what goes wrong.

        Args:
            prompt: The question
            picture: A JPEG that it's about

        Returns:
            The answer

        Raises:
            Exception: There's no answer, with a message that says why
        """
        if self.provider is None:
            raise RuntimeError("Claude can't be reached with these settings")

        try:
            answer = self._ask(prompt, [picture])
        except Exception as e:
            # the chat API explains itself in there, between a lot of brackets
            body = getattr(e, "body", None)
            error = body.get("error") if isinstance(body, dict) else None

            if isinstance(error, dict) and error.get("message"):
                raise RuntimeError(error["message"]) from e

            raise

        if not answer:
            raise RuntimeError("Claude has given an empty answer")

        return answer

    @staticmethod
    def _make_blocks(
        prompt: str, images: list[bytes], image_captions: list[str] | None
    ) -> list[dict[str, Any]]:
        content: list[dict[str, Any]] = []
        for part in interleave_images(prompt, images, image_captions):
            if isinstance(part, str):
                if part.strip():
                    content.append({"type": "text", "text": part})
                continue

            content.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": "image/jpeg",
                        "data": base64.b64encode(part).decode("utf-8"),
                    },
                }
            )

        return content

    def _ask(
        self,
        prompt: str,
        images: list[bytes],
        response_format: dict | None = None,
        image_captions: list[str] | None = None,
    ) -> str | None:
        """Ask a single question.

        response_format is ignored, as the prompts already ask for the expected JSON
        shape, and older models would refuse it.
        """
        result = self.provider.messages.create(
            model=self.genai_config.model,
            max_tokens=self._max_tokens(),
            messages=[
                {
                    "role": "user",
                    "content": self._make_blocks(prompt, images, image_captions),
                }
            ],
            timeout=self.timeout,
            **self._runtime_options(),
        )
        text = "".join(
            block.text
            for block in result.content
            if getattr(block, "type", "") == "text"
        )
        return text.strip() or None

    def list_models(self) -> list[str]:
        """Ask Anthropic which models there are, which also shows if the key is right."""
        client = self._connect()

        if client is None:
            return []

        try:
            page = client.with_options(
                timeout=min(10, self.timeout), max_retries=0
            ).models.list(limit=100)
            return [model.id for model in page.data]
        except Exception as e:
            # an endpoint of somebody else may not have this list
            logger.warning("Can't get the list of Claude's models: %s", e)
            return []

    def get_context_size(self) -> int:
        return _CONTEXT_SIZE

    def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | None = "auto",
        enable_thinking: bool | None = None,
    ) -> dict[str, Any]:
        """Chat with optional tools. ``enable_thinking`` is accepted for
        interface parity and ignored (extended thinking needs a token budget).
        """
        if self.provider is None:
            return _ERROR_RESULT.copy()

        try:
            system, converted = self._convert_messages(messages)
            params: dict[str, Any] = {
                **self._runtime_options(),
                "model": self.genai_config.model,
                "max_tokens": self._max_tokens(),
                "messages": converted,
                "timeout": self.timeout,
            }
            if system:
                params["system"] = system
            if tools:
                params["tools"] = [self._convert_tool(t) for t in tools]
                # OpenAI-style choices → Anthropic: "required" is "any".
                anthropic_choice = {"required": "any", "none": "none"}.get(
                    tool_choice or ""
                )
                if anthropic_choice:
                    params["tool_choice"] = {"type": anthropic_choice}

            result = self.provider.messages.create(**params)
            return self._parse_response(result)
        except Exception as e:
            logger.warning("Anthropic chat_with_tools error: %s", str(e))
            return _ERROR_RESULT.copy()

    async def chat_with_tools_stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | None = "auto",
        enable_thinking: bool | None = None,
    ) -> AsyncGenerator[tuple[str, Any], None]:
        # Anthropic streaming is complex with tool_use blocks; fall back to
        # a non-streaming call and emit a single delta + final message. The
        # blocking call runs in a thread so it does not stall the event loop.
        result = await asyncio.to_thread(
            self.chat_with_tools, messages, tools, tool_choice, enable_thinking
        )
        if result.get("content"):
            yield ("content_delta", result["content"])
        yield ("message", result)

    # ── helpers ──────────────────────────────────────────────────────────────

    @staticmethod
    def _convert_content(content: Any) -> list[dict[str, Any]]:
        """Convert OpenAI-style message content to Anthropic content blocks."""
        if content is None:
            return []
        if isinstance(content, str):
            return [{"type": "text", "text": content}] if content.strip() else []

        blocks: list[dict[str, Any]] = []
        for part in content if isinstance(content, list) else [content]:
            if isinstance(part, str):
                if part.strip():
                    blocks.append({"type": "text", "text": part})
                continue
            if not isinstance(part, dict):
                continue
            ptype = part.get("type")
            if ptype == "text":
                if (part.get("text") or "").strip():
                    blocks.append({"type": "text", "text": part["text"]})
            elif ptype == "image_url":
                url = (part.get("image_url") or {}).get("url", "")
                if url.startswith("data:") and ";base64," in url:
                    header, data = url.split(",", 1)
                    media_type = header[len("data:") :].split(";", 1)[0]
                    blocks.append(
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": media_type or "image/jpeg",
                                "data": data,
                            },
                        }
                    )
                elif url:
                    blocks.append(
                        {"type": "image", "source": {"type": "url", "url": url}}
                    )
            elif ptype in ("image", "tool_use", "tool_result"):
                blocks.append(part)
        return blocks

    @classmethod
    def _convert_messages(
        cls, messages: list[dict[str, Any]]
    ) -> tuple[str | None, list[dict[str, Any]]]:
        """Convert OpenAI-style messages to the Anthropic messages format.

        Returns ``(system_prompt, messages)``:
        - ``system`` messages are joined into the top-level system prompt
          (Frigate's chat endpoint relies on one).
        - assistant ``tool_calls`` become ``tool_use`` blocks.
        - ``tool`` messages become ``tool_result`` blocks in a user turn.
        - consecutive same-role turns are merged, as Anthropic requires strict
          user/assistant alternation (e.g. several tool results in one turn).
        """
        system_parts: list[str] = []
        result: list[dict[str, Any]] = []

        def append(role: str, blocks: list[dict[str, Any]]) -> None:
            if not blocks:
                return
            if result and result[-1]["role"] == role:
                result[-1]["content"].extend(blocks)
            else:
                result.append({"role": role, "content": blocks})

        for msg in messages:
            role = msg.get("role", "user")
            content = msg.get("content")

            if role == "system":
                if isinstance(content, str) and content.strip():
                    system_parts.append(content)
                continue

            if role == "tool":
                tool_content = (
                    content if isinstance(content, str) else json.dumps(content)
                )
                append(
                    "user",
                    [
                        {
                            "type": "tool_result",
                            "tool_use_id": msg.get("tool_call_id", ""),
                            "content": tool_content or "",
                        }
                    ],
                )
                continue

            blocks = cls._convert_content(content)
            if role == "assistant":
                for call in msg.get("tool_calls") or []:
                    fn = call.get("function", {})
                    args: Any = fn.get("arguments", call.get("arguments", {}))
                    if isinstance(args, str):
                        try:
                            args = json.loads(args) if args else {}
                        except json.JSONDecodeError:
                            args = {}
                    blocks.append(
                        {
                            "type": "tool_use",
                            "id": call.get("id", ""),
                            "name": fn.get("name", call.get("name", "")),
                            "input": args if isinstance(args, dict) else {},
                        }
                    )
                append("assistant", blocks)
            else:
                append("user", blocks)

        system = "\n\n".join(system_parts) if system_parts else None
        return system, result

    @staticmethod
    def _convert_tool(tool: dict[str, Any]) -> dict[str, Any]:
        """Convert OpenAI function-calling tool schema to Anthropic tool schema."""
        fn = tool.get("function", tool)
        return {
            "name": fn.get("name", ""),
            "description": fn.get("description", ""),
            "input_schema": fn.get("parameters", {"type": "object", "properties": {}}),
        }

    @staticmethod
    def _parse_response(result: Any) -> dict[str, Any]:
        """Parse an Anthropic Messages response into the standard dict format."""
        tool_calls: list[dict[str, Any]] | None = None

        text_parts: list[str] = []
        for block in result.content:
            if block.type == "text":
                if block.text:
                    text_parts.append(block.text)
            elif block.type == "tool_use":
                if tool_calls is None:
                    tool_calls = []
                tool_calls.append(
                    {
                        "id": block.id,
                        "name": block.name,
                        "arguments": block.input,
                    }
                )

        text_content = "".join(text_parts).strip() or None
        finish_reason = "tool_calls" if tool_calls else "stop"
        return {
            "content": text_content,
            "reasoning": None,
            "tool_calls": tool_calls,
            "finish_reason": finish_reason,
        }


class AgentSdkClient(AnthropicClient):
    """Reaches Claude through the Claude Agent SDK."""

    # installing it takes a minute or so
    REINIT_INTERVAL = 5.0

    provider: agent_sdk.Agent | None

    def _init_provider(self) -> agent_sdk.Agent | None:
        if not agent_sdk.prepare():
            # not if somebody only looks around in the settings
            if self.validate_model:
                logger.info("The Claude Agent SDK gets installed, which takes a while")
                agent_sdk.installer.start()

            return None

        options = self.genai_config.runtime_options

        for name in options.keys() - {"max_tokens", "effort", "max_budget_usd"}:
            logger.warning("The Claude Agent SDK has no option %s", name)

        return agent_sdk.Agent(
            model=self.genai_config.model,
            api_key=self.genai_config.api_key,
            base_url=self.genai_config.base_url,
            max_tokens=self._max_tokens(),
            timeout=self.timeout,
            effort=options.get("effort", "medium"),
            max_budget=options.get("max_budget_usd"),
        )

    def try_out(self, prompt: str, picture: bytes) -> str:
        if self.provider is None:
            raise RuntimeError("The Claude Agent SDK isn't installed yet")

        return super().try_out(prompt, picture)

    def _ask(
        self,
        prompt: str,
        images: list[bytes],
        response_format: dict | None = None,
        image_captions: list[str] | None = None,
    ) -> str | None:
        assert self.provider is not None
        schema = (response_format or {}).get("json_schema", {}).get("schema")
        return self.provider.ask(
            self._make_blocks(prompt, images, image_captions), schema=schema
        ).text

    def _make_question(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        tool_choice: str | None,
    ) -> dict[str, Any]:
        """Turn a conversation into the arguments for the SDK."""
        system, converted = self._convert_messages(messages)
        blocks = agent_sdk.tell_conversation(converted)

        if tools and tool_choice == "required":
            blocks = [*blocks, {"type": "text", "text": "Use at least one tool."}]

        return {
            "blocks": blocks,
            "system": system,
            "tools": (
                [self._convert_tool(tool) for tool in tools]
                if tools and tool_choice != "none"
                else None
            ),
        }

    @staticmethod
    def _to_result(answer: agent_sdk.Answer) -> dict[str, Any]:
        return {
            "content": answer.text,
            "reasoning": None,
            "tool_calls": answer.calls or None,
            "finish_reason": "tool_calls" if answer.calls else "stop",
        }

    def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | None = "auto",
        enable_thinking: bool | None = None,
    ) -> dict[str, Any]:
        if self.provider is None:
            return _ERROR_RESULT.copy()

        try:
            question = self._make_question(messages, tools, tool_choice)
            return self._to_result(self.provider.ask(**question))
        except Exception as e:
            logger.warning("The Claude Agent SDK has no answer: %s", e)
            return _ERROR_RESULT.copy()

    async def chat_with_tools_stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | None = "auto",
        enable_thinking: bool | None = None,
    ) -> AsyncGenerator[tuple[str, Any], None]:
        if self.provider is None:
            yield ("message", _ERROR_RESULT.copy())
            return

        try:
            question = self._make_question(messages, tools, tool_choice)

            async for part in self.provider.stream(**question):
                if isinstance(part, agent_sdk.Answer):
                    yield ("message", self._to_result(part))
                else:
                    yield ("content_delta", part)
        except Exception as e:
            logger.warning("The Claude Agent SDK has no answer: %s", e)
            yield ("message", _ERROR_RESULT.copy())
