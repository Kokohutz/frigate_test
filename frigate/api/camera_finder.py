"""Finding cameras in the network, before they're added."""

import asyncio
import ipaddress
import json
import re
from collections.abc import AsyncIterator
from dataclasses import asdict
from typing import Any, cast

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator

from frigate.api.auth import require_role
from frigate.api.camera import is_valid_host, onvif_probe
from frigate.api.defs.tags import Tags
from frigate.camera_finder import find_cameras, find_cameras_in, split_networks
from frigate.camera_finder.streams import Wish, find_streams
from frigate.config import FrigateConfig
from frigate.util.network_scan import find_network_of
from frigate.vpn import VpnError, get_vpn_manager
from frigate.vpn.manager import TunnelNotFound

router = APIRouter(tags=[Tags.camera], dependencies=[Depends(require_role(["admin"]))])


class FindCamerasBody(BaseModel):
    network: str | None = Field(
        default=None,
        max_length=64,
        description="Where to look, such as 192.168.20.0/24, or any address in it. If "
        "it's left out, Frigate finds out itself",
    )
    tunnel: str | None = Field(
        default=None, max_length=64, description="Look behind this VPN tunnel"
    )

    @field_validator("network")
    @classmethod
    def check_network(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None

        text = value.strip()
        network = ipaddress.ip_network(
            text if "/" in text else f"{text}/24", strict=False
        )

        # Nobody may search through the internet with this
        if not find_network_of(str(network[0])) or not find_network_of(
            str(network[-1])
        ):
            raise ValueError("Only networks at home can be searched")

        if network.prefixlen < 22:
            raise ValueError("That's too large")

        return str(network)


@router.post("/cameras/find", summary="Find cameras in the network")
def find(request: Request, body: FindCamerasBody) -> JSONResponse:
    """Look for cameras in the own network, or behind a VPN tunnel.

    This asks each address there whether it's a camera, without trying any password. It
    takes some seconds.
    """
    config: FrigateConfig = request.app.frigate_config

    if body.network:
        networks = split_networks([body.network])
        found = find_cameras_in(config, networks, is_far=bool(body.tunnel))
    elif body.tunnel:
        try:
            tunnel = get_vpn_manager().get(body.tunnel)
        except TunnelNotFound:
            raise HTTPException(status_code=404, detail="No such tunnel") from None
        except VpnError as error:
            raise HTTPException(status_code=500, detail=str(error)) from None

        found = find_cameras_in(config, split_networks(tunnel.allowed_ips), is_far=True)
    else:
        forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        viewer = forwarded or (request.client.host if request.client else None)
        found = find_cameras(config, [viewer, request.url.hostname])

    return JSONResponse(content=asdict(found), headers={"Cache-Control": "no-store"})


class FindStreamsBody(BaseModel):
    host: str = Field(
        default="",
        max_length=255,
        description="Name or IP address of the camera, with a port if it isn't a usual one",
    )
    user: str = Field(default="", max_length=128)
    password: str = Field(default="", max_length=256)
    make: str | None = Field(default=None, max_length=32)
    url: str | None = Field(
        default=None,
        max_length=1000,
        pattern=r"^(rtsps?|rtmps?|https?)://\S+$",
        description="The address of a stream, if somebody knows it",
    )


# the camera may take its time, but nobody waits for minutes
ONVIF_TIME = 25


@router.post("/cameras/streams", summary="Find the streams of a camera")
async def streams(request: Request, body: FindStreamsBody) -> StreamingResponse:
    """Try every way to get video from a camera, and tell which streams suit best.

    Each line of the answer is an object: what is tried, what the camera tells about
    itself, each stream that works, and the choice at the end.
    """
    host, port = body.host.strip(), None

    if match := re.fullmatch(r"([^:]+):(\d{1,5})", host):
        host, port = match[1], int(match[2])

    if not body.url and not is_valid_host(host):
        raise HTTPException(status_code=422, detail="That's not an address")

    async def ask_onvif(onvif_port: int) -> dict[str, Any]:
        for auth_type in ("basic", "digest"):
            try:
                async with asyncio.timeout(ONVIF_TIME):
                    answer = await onvif_probe(
                        request,
                        host,
                        onvif_port,
                        body.user,
                        body.password,
                        False,
                        auth_type,
                    )
            except TimeoutError:
                break

            if answer.status_code == 200:
                return cast(dict[str, Any], json.loads(bytes(answer.body)))

            # it's there but doesn't like the login, which there's another way to send
            if answer.status_code != 503 or not body.password:
                break

        return {"success": False}

    config: FrigateConfig = request.app.frigate_config
    wish = Wish(host, port, body.user, body.password, body.make, body.url)

    async def lines() -> AsyncIterator[str]:
        async for event in find_streams(config.ffmpeg, wish, ask_onvif):
            yield json.dumps(event) + "\n"

    return StreamingResponse(
        lines(),
        media_type="application/x-ndjson",
        # nginx would keep them until there's enough
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
