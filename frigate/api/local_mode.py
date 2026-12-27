"""What local mode means for everything that has been set up."""

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from frigate.api.auth import require_role
from frigate.api.defs.tags import Tags
from frigate.config import FrigateConfig
from frigate.config.camera.genai import GenAIAccountConfig, GenAIConfig
from frigate.config.messages import ChannelEnum
from frigate.genai.local import find_model, find_server
from frigate.messages.channels import is_ready
from frigate.util.network import Place, find_place, get_host

router = APIRouter(
    tags=[Tags.local_mode], dependencies=[Depends(require_role(["admin"]))]
)


@dataclass(frozen=True)
class Connection:
    """Somebody whom Frigate talks to with the current settings."""

    kind: str
    # whether local mode stops that, no matter if it's on right now
    is_blocked: bool
    # for an AI provider, and for the pool that it's in
    name: str | None = None
    pool: str | None = None
    # for those that can be anywhere
    place: Place | None = None
    host: str | None = None


@router.get("/local_mode")
def get_local_mode(request: Request) -> JSONResponse:
    """Get whom Frigate talks to with the current settings, and what local mode blocks."""
    config: FrigateConfig = request.app.frigate_config
    connections = [asdict(connection) for connection in find_connections(config)]
    return JSONResponse(
        content={"enabled": config.local_mode, "connections": connections}
    )


def find_connections(config: FrigateConfig) -> list[Connection]:
    """List everybody whom Frigate talks to with these settings."""
    detectors = {
        ("detector", address) for address in config.find_detector_addresses().values()
    }
    models = list(_find_models(config))
    addresses = list(_find_addresses(config))

    # each of them can take seconds if there's no connection
    with ThreadPoolExecutor(max_workers=8) as pool:
        return [
            *pool.map(_describe_address, sorted(detectors)),
            *pool.map(_describe_model, models),
            *pool.map(_describe_address, addresses),
            *_find_services(config),
        ]


def _find_models(
    config: FrigateConfig,
) -> Iterator[tuple[str, str | None, GenAIConfig | GenAIAccountConfig]]:
    for name, provider in config.genai.items():
        if provider.router is None:
            yield name, None, provider
            continue

        for account in provider.router.accounts:
            if account.enabled:
                yield account.name, name, account


def _describe_model(
    model: tuple[str, str | None, GenAIConfig | GenAIAccountConfig],
) -> Connection:
    name, pool, config = model
    place = find_model(config)
    return Connection(
        kind="genai",
        is_blocked=place != Place.home,
        name=name,
        pool=pool,
        place=place,
        host=_find_host(find_server(config)),
    )


def _find_addresses(config: FrigateConfig) -> Iterator[tuple[str, str]]:
    channels = config.messages.channels

    if is_ready(channels, ChannelEnum.ntfy):
        yield "ntfy", channels.ntfy.url or ""

    if is_ready(channels, ChannelEnum.webhook):
        yield "webhook", channels.webhook.url or ""

    if config.mqtt.enabled:
        yield "mqtt", config.mqtt.host


def _describe_address(service: tuple[str, str]) -> Connection:
    kind, address = service
    place = find_place(address)
    return Connection(
        kind=kind,
        is_blocked=place != Place.home,
        place=place,
        host=_find_host(address),
    )


def _find_host(address: str | None) -> str | None:
    # the rest of an address can be a secret
    try:
        return get_host(address) if address else None
    except ValueError:
        return None


def _find_services(config: FrigateConfig) -> Iterator[Connection]:
    if config.plus_api.is_active():
        yield Connection(kind="plus", is_blocked=True)

    if config.second_look.kaggle.enabled:
        yield Connection(kind="kaggle", is_blocked=True)

    if config.modal.enabled:
        yield Connection(kind="modal", is_blocked=True)

    for channel in (ChannelEnum.telegram, ChannelEnum.discord, ChannelEnum.slack):
        if is_ready(config.messages.channels, channel):
            yield Connection(kind=channel.value, is_blocked=True)

    if config.telemetry.analytics:
        yield Connection(kind="analytics", is_blocked=True)

    if config.notifications.email:
        yield Connection(kind="push", is_blocked=False)

    if config.telemetry.version_check:
        yield Connection(kind="version_check", is_blocked=False)
