"""What the settings of Claude need: try them out, and install the Claude Agent SDK."""

import asyncio
import io
import logging
import time
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from PIL import Image, ImageDraw
from pydantic import BaseModel, Field

from frigate.api.auth import require_role
from frigate.api.defs.tags import Tags
from frigate.config import FrigateConfig, GenAIConfig, GenAIProviderEnum
from frigate.config.camera.genai import AnthropicApiEnum
from frigate.const import REDACTED_CREDENTIAL_SENTINEL
from frigate.genai import get_provider
from frigate.genai.agent_sdk import installer
from frigate.genai.local import find_model
from frigate.util.network import Place

logger = logging.getLogger(__name__)

router = APIRouter(tags=[Tags.app], dependencies=[Depends(require_role(["admin"]))])

# Seconds, as nginx gives up after 60
TRY_TIMEOUT = 50
QUESTION = (
    "This is a test. Which shape is in the picture, and what color does it have? "
    "Answer with a few words."
)


class TryBody(BaseModel):
    """Settings of a provider for Claude, which don't have to be saved yet."""

    model: str = Field(min_length=1)
    anthropic_api: AnthropicApiEnum | None = None
    # of the saved provider, whose key is used if the page has only seen it masked
    name: str | None = None
    # one of the accounts, if that's a pool
    account: str | None = None
    api_key: str | None = None
    base_url: str | None = None
    provider_options: dict[str, Any] = Field(default_factory=dict)
    runtime_options: dict[str, Any] = Field(default_factory=dict)


def unmask_key(
    config: FrigateConfig,
    name: str | None,
    api_key: str | None,
    account: str | None = None,
) -> str | None:
    """Replace the mask that the settings page has got instead of a saved key.

    Args:
        config: The settings that are in use
        name: The name of the provider
        api_key: What the page has sent
        account: The name of one of its accounts, if it's a pool
    """
    if api_key != REDACTED_CREDENTIAL_SENTINEL:
        return api_key

    saved = config.genai.get(name) if name else None

    if saved is None:
        return None

    if account is None:
        return saved.api_key

    accounts = saved.router.accounts if saved.router else []
    return next((a.api_key for a in accounts if a.name == account), None)


@router.get("/genai/agent_sdk")
def get_agent_sdk() -> JSONResponse:
    """Tell whether the Claude Agent SDK is installed, or how far its download is."""
    return JSONResponse(installer.describe())


@router.post("/genai/agent_sdk")
def install_agent_sdk() -> JSONResponse:
    """Download and install the Claude Agent SDK in the background."""
    installer.start()
    return JSONResponse(installer.describe())


@router.post("/genai/try_claude")
async def try_claude(request: Request, body: TryBody) -> JSONResponse:
    """Ask Claude about a picture with these settings, which costs a little money.

    The answer has "success", and either "answer" and "seconds", or "message" with what
    went wrong.
    """
    config: FrigateConfig = request.app.frigate_config
    api_key = unmask_key(config, body.name, body.api_key, body.account)
    provider_config = GenAIConfig(
        provider=GenAIProviderEnum.anthropic,
        roles=[],
        **body.model_dump(exclude={"name", "account", "api_key"}),
        api_key=api_key,
    )

    if (
        config.local_mode
        and await asyncio.to_thread(find_model, provider_config) != Place.home
    ):
        return _fail("Local mode is on, so only models in your own network can be used")

    def ask() -> str:
        client: Any = get_provider(GenAIProviderEnum.anthropic)(
            provider_config, timeout=TRY_TIMEOUT, validate_model=False
        )
        answer: str = client.try_out(QUESTION, _draw_picture())
        return answer

    start = time.monotonic()

    try:
        async with asyncio.timeout(TRY_TIMEOUT + 5):
            answer = await asyncio.to_thread(ask)
    except TimeoutError:
        return _fail(f"There was no answer within {TRY_TIMEOUT} seconds")
    except Exception as e:
        # with the key, if somebody's server repeats it
        message = str(e).replace(api_key or "\0", "***")
        logger.warning("Claude can't be used with the settings tried: %s", message)
        return _fail(message)

    return JSONResponse(
        {
            "success": True,
            "answer": answer[:300],
            "seconds": round(time.monotonic() - start, 1),
        }
    )


def _fail(message: str) -> JSONResponse:
    return JSONResponse({"success": False, "message": message[:500]})


def _draw_picture() -> bytes:
    """Draw a red circle, so no picture of a camera is needed for the test."""
    picture = Image.new("RGB", (320, 240), "white")
    ImageDraw.Draw(picture).ellipse((90, 50, 230, 190), fill="red")
    data = io.BytesIO()
    picture.save(data, "JPEG")
    return data.getvalue()
