"""Finding cameras in the network, before they're added."""

import ipaddress
from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator

from frigate.api.auth import require_role
from frigate.api.defs.tags import Tags
from frigate.camera_finder import find_cameras, find_cameras_in, split_networks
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
