"""Tells what the AI providers can do, and lets them prove it."""

import asyncio
import logging

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from frigate.api.auth import require_role
from frigate.api.defs.tags import Tags
from frigate.config import FrigateConfig
from frigate.genai.abilities import (
    OFFERS,
    Ability,
    describe,
    find_ability,
    find_models,
)
from frigate.genai.helped import HelpedClient
from frigate.genai.local import find_model, without_cloud
from frigate.genai.manager import GenAIClientManager, name_models
from frigate.genai.trial import try_ability

logger = logging.getLogger(__name__)

router = APIRouter(tags=[Tags.app], dependencies=[Depends(require_role(["admin"]))])

# Seconds, as nginx gives up after 60
TRY_TIMEOUT = 50
# for providers that don't answer, each of them is asked at the same time
ASK_TIMEOUT = 8


class AbilityTrialBody(BaseModel):
    """What a provider should prove."""

    name: str
    ability: Ability
    # another provider that looks at the pictures, doesn't have to be saved yet
    pictures_by: str | None = Field(default=None)


@router.get(
    "/genai/abilities",
    summary="What each AI provider can do",
    description=(
        "For every GenAI provider in the settings: its roles, and whether its model can "
        "see pictures, use tools, embed and hear. `can` is null if nobody knows, and "
        "`source` says how it's known. `other_models` names some that the same account "
        "or server has for an ability that this one lacks. `offers` lists what Frigate "
        "can use from each kind of provider if it has a fitting model."
    ),
)
async def list_abilities(request: Request) -> JSONResponse:
    config: FrigateConfig = request.app.frigate_config
    manager: GenAIClientManager = request.app.genai_manager

    async def look_at(name: str) -> dict[str, object]:
        settings = config.genai[name]
        is_blocked = config.local_mode and without_cloud(settings) is None

        def ask() -> tuple[dict[str, dict[str, object]], dict[str, list[str]]]:
            client = None if is_blocked else manager.get_client(name)

            if isinstance(client, HelpedClient):
                # it's about the model itself
                client = client.client

            if client is None:
                return guess(), {}

            known = {ability: client.find_ability(ability) for ability in Ability}
            lacking = [ability for ability, (can, _) in known.items() if can is False]
            # the models of a pool belong to different accounts
            models = client.list_models() if settings.router is None else []
            return describe(known), find_models(settings.provider, models, lacking)

        def guess() -> dict[str, dict[str, object]]:
            return describe({a: find_ability(settings, a) for a in Ability})

        try:
            abilities, others = await asyncio.wait_for(
                asyncio.to_thread(ask), ASK_TIMEOUT
            )
        except TimeoutError:
            abilities, others = guess(), {}

        return {
            "name": name,
            "provider": settings.provider.value,
            "model": name_models(settings),
            "roles": [role.value for role in settings.roles],
            "pictures_by": settings.pictures_by,
            "is_blocked": is_blocked,
            "place": (await asyncio.to_thread(find_model, settings)).value,
            "abilities": abilities,
            "other_models": others,
        }

    return JSONResponse(
        {
            "providers": await asyncio.gather(*map(look_at, config.genai)),
            "offers": {
                provider.value: [a.value for a in Ability if a in offers]
                for provider, offers in OFFERS.items()
            },
        }
    )


@router.post(
    "/genai/trial",
    summary="Let an AI provider prove that it can do something",
    description=(
        "Gives the provider a small task that needs the ability: read a number in a "
        "drawing, use a tool, compare sentences, or write down a spoken sentence. "
        "Nothing of the cameras is sent. The outcome is remembered for this model."
    ),
)
async def try_provider(request: Request, body: AbilityTrialBody) -> JSONResponse:
    manager: GenAIClientManager = request.app.genai_manager

    def run() -> dict[str, object]:
        client = manager.get_client(body.name)

        if isinstance(client, HelpedClient):
            client = client.client

        if client is None:
            return {"problem": "unavailable"}

        if (helper := body.pictures_by) is not None:
            if helper == body.name or manager.get_client(helper) is None:
                return {"problem": "unavailable"}

            client = HelpedClient(client, lambda: manager.get_client(helper))

        outcome = try_ability(client, body.ability)
        return {
            "works": outcome.works,
            "said": outcome.said,
            "detail": outcome.detail,
            "seconds": round(outcome.seconds, 1),
        }

    try:
        result = await asyncio.wait_for(asyncio.to_thread(run), TRY_TIMEOUT)
    except TimeoutError:
        result = {"problem": "slow"}

    return JSONResponse(result)
