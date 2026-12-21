"""Anthropic Claude Provider for Frigate AI."""

import asyncio
import base64
import inspect
import json
import logging
from typing import Any, AsyncGenerator, Optional

from frigate.config import GenAIProviderEnum
from frigate.genai import GenAIClient, register_genai_provider
from frigate.genai.utils import interleave_images

logger = logging.getLogger(__name__)

# Claude models always have a 200 K token context window.
_CONTEXT_SIZE = 200_000
# Frigate scene descriptions are short; keep max_tokens conservative.
_DEFAULT_MAX_TOKENS = 1024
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

    Requires the ``anthropic`` Python package (``pip install anthropic``).

    Example config.yml entry::

        genai:
          claude:
            provider: anthropic
            api_key: sk-ant-...
            model: claude-sonnet-4-6
            # Optional: point at a proxy / custom endpoint
            # base_url: https://your-proxy.example.com
    """

    def _init_provider(self) -> Any:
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
        response_format: Optional[dict] = None,
        enable_thinking: bool = False,
        image_captions: Optional[list[str]] = None,
    ) -> Optional[str]:
        """Submit a request to Claude.

        response_format is not supported by the Messages API and is ignored;
        the prompts already ask for the expected JSON shape. Extended thinking
        needs a token budget, so the toggle is ignored here as for OpenAI.
        """
        if self.provider is None:
            return None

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

        try:
            result = self.provider.messages.create(
                model=self.genai_config.model,
                max_tokens=self._max_tokens(),
                messages=[{"role": "user", "content": content}],
                timeout=self.timeout,
                **self._runtime_options(),
            )
            if result and result.content:
                text = "".join(
                    b.text for b in result.content if getattr(b, "type", "") == "text"
                ).strip()
                return text or None
            return None
        except Exception as e:
            logger.warning("Anthropic returned an error: %s", str(e))
            return None

    def list_models(self) -> list[str]:
        return [
            "claude-opus-4-7",
            "claude-sonnet-4-6",
            "claude-haiku-4-5-20251001",
            "claude-3-5-sonnet-latest",
            "claude-3-5-haiku-latest",
            "claude-3-opus-latest",
        ]

    def get_context_size(self) -> int:
        return _CONTEXT_SIZE

    def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: Optional[list[dict[str, Any]]] = None,
        tool_choice: Optional[str] = "auto",
        enable_thinking: Optional[bool] = None,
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
        tools: Optional[list[dict[str, Any]]] = None,
        tool_choice: Optional[str] = "auto",
        enable_thinking: Optional[bool] = None,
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
    ) -> tuple[Optional[str], list[dict[str, Any]]]:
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
        tool_calls: Optional[list[dict[str, Any]]] = None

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
