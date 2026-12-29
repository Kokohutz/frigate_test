"""VPN tunnel management API (admin only).

Lets an admin connect Argus to a remote network over WireGuard, OpenVPN or
IPsec so cameras on that network can be added like local ones.  Routes are registered without the
/api prefix (nginx strips it).

GET    /vpn/status                    capability report
GET    /vpn/tunnels                   list (secrets redacted) + live status
POST   /vpn/keypair                   generate a key pair for a new tunnel
POST   /vpn/tunnels                   create from fields
POST   /vpn/tunnels/import            create from a pasted WireGuard .conf
POST   /vpn/openvpn/inspect           check an OpenVPN .ovpn profile (no save)
POST   /vpn/tunnels/openvpn           create from an OpenVPN .ovpn profile
POST   /vpn/tunnels/ipsec             create an IPsec tunnel
PUT    /vpn/tunnels/{name}            update (restarts if running)
DELETE /vpn/tunnels/{name}            stop + delete
POST   /vpn/tunnels/{name}/up         start (optionally persist autostart)
POST   /vpn/tunnels/{name}/down       stop
POST   /vpn/tunnels/{name}/test       TCP reachability test to a camera
"""

import logging
from typing import Literal

from fastapi import APIRouter, Depends, Path
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError

from frigate.api.auth import require_role
from frigate.vpn import VpnError, get_vpn_manager
from frigate.vpn.ipsec import MAX_CERTIFICATE_BYTES, DhGroup, IpsecTunnel
from frigate.vpn.manager import TunnelNotFound
from frigate.vpn.models import (
    TUNNEL_NAME_RE,
    Tunnel,
    TunnelBase,
    VpnValidationError,
    generate_private_key,
    message_details,
    msg,
    parse_wg_quick_config,
    public_key_for,
    validate_wg_key,
)
from frigate.vpn.openvpn import (
    MAX_PROFILE_BYTES,
    OpenVpnTunnel,
    parse_ovpn_profile,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["vpn"], dependencies=[Depends(require_role(["admin"]))])

# they can't be read, so somebody who edits a tunnel doesn't have them
IPSEC_SECRETS = {"shared_key", "password", "ca_certificate"}

NamePath = Path(pattern=TUNNEL_NAME_RE.pattern)


class CreateTunnelBody(TunnelBase):
    name: str
    private_key: str | None = Field(
        default=None, description="Omit to generate a new key server-side"
    )
    preshared_key: str | None = None


class ImportTunnelBody(BaseModel):
    name: str
    config: str = Field(max_length=16_384)
    autostart: bool = False
    # Router exports are often full-tunnel; let the user supply the camera
    # subnets in the same request.
    allowed_ips: list[str] | None = None


class OpenVpnInspectBody(BaseModel):
    profile: str = Field(max_length=MAX_PROFILE_BYTES)


class OpenVpnTunnelBody(BaseModel):
    name: str
    profile: str = Field(max_length=MAX_PROFILE_BYTES)
    username: str | None = Field(default=None, max_length=256)
    password: str | None = Field(default=None, max_length=256)
    # Defaults to the subnets the profile's own 'route' lines name.
    allowed_ips: list[str] | None = None
    autostart: bool = False


class IpsecSettings(BaseModel):
    """Everything about an IPsec tunnel but its name.  Secrets that are left out stay
    as they are; anything else that's left out goes back to what's usual."""

    server: str = Field(max_length=253, description="Address of the VPN server")
    version: Literal["ikev2", "ikev1"] = "ikev2"
    sign_in: Literal["key", "user"] = Field(
        default="key",
        description="With a shared key, or as a user with a password. For IKEv1, a user "
        "needs the shared key, too",
    )
    shared_key: str | None = Field(default=None, max_length=256)
    username: str | None = Field(default=None, max_length=256)
    password: str | None = Field(default=None, max_length=256)
    ca_certificate: str | None = Field(
        default=None,
        max_length=MAX_CERTIFICATE_BYTES,
        description="Who has signed the server's certificate, in PEM format. Only for a "
        "user with IKEv2, and only if it isn't a public one",
    )
    local_id: str | None = Field(default=None, max_length=128)
    remote_id: str | None = Field(default=None, max_length=128)
    address: str | None = Field(
        default=None,
        max_length=64,
        description="This side's address and network if the server doesn't give one, "
        "e.g. 192.168.5.10/24",
    )
    allowed_ips: list[str] = Field(description="Remote camera subnets")
    dh_group: DhGroup | None = Field(
        default=None, description="Use only this Diffie-Hellman group"
    )
    pfs: bool = Field(default=True, description="Perfect forward secrecy")
    aggressive: bool = Field(default=False, description="Aggressive mode of IKEv1")
    autostart: bool = False


class IpsecTunnelBody(IpsecSettings):
    name: str


class UpdateTunnelBody(BaseModel):
    address: str | None = None
    peer_public_key: str | None = None
    endpoint: str | None = None
    allowed_ips: list[str] | None = None
    persistent_keepalive: int | None = None
    mtu: int | None = None
    autostart: bool | None = None
    private_key: str | None = None
    preshared_key: str | None = None
    clear_preshared_key: bool = False
    # OpenVPN tunnels
    profile: str | None = Field(default=None, max_length=MAX_PROFILE_BYTES)
    username: str | None = Field(default=None, max_length=256)
    password: str | None = Field(default=None, max_length=256)
    clear_credentials: bool = False
    # all of its settings at once
    ipsec: IpsecSettings | None = None


class UpBody(BaseModel):
    persist: bool = Field(
        default=False, description="Also mark the tunnel to start with Argus"
    )


class TestBody(BaseModel):
    host: str = Field(min_length=1, max_length=253)
    port: int = Field(default=554, ge=1, le=65535)


def _error(status: int, message: str, **extra) -> JSONResponse:
    return JSONResponse({"success": False, "message": message, **extra}, status)


def _details(e: Exception) -> dict:
    """Code/params of the error for the UI to translate, if it has one."""
    if isinstance(e, ValidationError):
        errors = e.errors()
        if len(errors) == 1:
            return message_details((errors[0].get("ctx") or {}).get("error"))
        return {}
    return message_details(e.args[0] if e.args else None)


def _warnings(warnings: list) -> dict:
    return {
        "warnings": [str(w) for w in warnings],
        "warning_details": [message_details(w) for w in warnings],
    }


def _validation_message(e: Exception) -> str:
    if isinstance(e, ValidationError):
        parts = []
        for err in e.errors():
            msg = str(err.get("msg", "")).removeprefix("Value error, ")
            loc = ".".join(str(x) for x in err.get("loc", ()) if x != "__root__")
            parts.append(f"{loc}: {msg}" if loc else msg)
        return "; ".join(parts)
    return str(e)


async def _guard(fn, *args):
    """Run a blocking manager call off the event loop with uniform errors."""
    try:
        return await run_in_threadpool(fn, *args)
    except TunnelNotFound as e:
        return _error(404, f"Tunnel '{e.args[0]}' not found")
    except (VpnValidationError, ValidationError) as e:
        return _error(400, _validation_message(e), **_details(e))
    except VpnError as e:
        return _error(409, str(e), **_details(e))


@router.get("/vpn/status")
async def vpn_status():
    return await run_in_threadpool(get_vpn_manager().capabilities)


@router.get("/vpn/tunnels")
async def list_tunnels():
    mgr = get_vpn_manager()

    def _list():
        return [mgr.describe(t) for t in mgr.list()]

    return await _guard(_list)


@router.post("/vpn/keypair")
async def generate_keypair():
    """Generate a key pair.  The private key is returned once so the client
    can submit it with the create request; it is never readable afterwards."""
    private = generate_private_key()
    return {"private_key": private, "public_key": public_key_for(private)}


@router.post("/vpn/tunnels")
async def create_tunnel(body: CreateTunnelBody):
    mgr = get_vpn_manager()

    def _create():
        data = body.model_dump()
        data["private_key"] = data.get("private_key") or generate_private_key()
        tunnel = mgr.create(Tunnel(**data))
        return {"success": True, "tunnel": mgr.describe(tunnel)}

    return await _guard(_create)


@router.post("/vpn/tunnels/import")
async def import_tunnel(body: ImportTunnelBody):
    mgr = get_vpn_manager()

    def _import():
        fields, warnings = parse_wg_quick_config(body.config)
        if body.allowed_ips:
            fields["allowed_ips"] = body.allowed_ips
        if not fields["allowed_ips"]:
            raise VpnValidationError(
                msg(
                    "no_subnets_after_full_tunnel",
                    "No camera subnets left after removing full-tunnel routes; "
                    "provide allowed_ips (e.g. 192.168.50.0/24)",
                )
            )
        tunnel = mgr.create(Tunnel(name=body.name, autostart=body.autostart, **fields))
        return {"success": True, "tunnel": mgr.describe(tunnel), **_warnings(warnings)}

    return await _guard(_import)


@router.post("/vpn/openvpn/inspect")
async def inspect_openvpn(body: OpenVpnInspectBody):
    """Validate a profile and report what Argus would use from it."""

    def _inspect():
        parsed = parse_ovpn_profile(body.profile)
        return {
            "success": True,
            "remotes": parsed.remotes,
            "routes": parsed.routes,
            "needs_credentials": parsed.needs_credentials,
            **_warnings(parsed.warnings),
        }

    return await _guard(_inspect)


@router.post("/vpn/tunnels/openvpn")
async def create_openvpn_tunnel(body: OpenVpnTunnelBody):
    mgr = get_vpn_manager()

    def _create():
        parsed = parse_ovpn_profile(body.profile)
        allowed = body.allowed_ips or parsed.routes
        if not allowed:
            raise VpnValidationError(
                msg(
                    "ovpn_no_subnets",
                    "List the remote camera subnets (e.g. 192.168.50.0/24): the "
                    "profile does not name any",
                )
            )
        tunnel = mgr.create(
            OpenVpnTunnel(
                name=body.name,
                profile=body.profile,
                username=body.username,
                password=body.password,
                allowed_ips=allowed,
                autostart=body.autostart,
            )
        )
        return {
            "success": True,
            "tunnel": mgr.describe(tunnel),
            **_warnings(parsed.warnings),
        }

    return await _guard(_create)


@router.post("/vpn/tunnels/ipsec")
async def create_ipsec_tunnel(body: IpsecTunnelBody):
    mgr = get_vpn_manager()

    def _create():
        tunnel = mgr.create(IpsecTunnel(**body.model_dump()))
        return {"success": True, "tunnel": mgr.describe(tunnel)}

    return await _guard(_create)


@router.put("/vpn/tunnels/{name}")
async def update_tunnel(body: UpdateTunnelBody, name: str = NamePath):
    mgr = get_vpn_manager()

    def _update():
        changes = body.model_dump(
            exclude={"clear_preshared_key", "clear_credentials", "ipsec"},
            exclude_none=True,
        )
        if changes.get("private_key"):
            validate_wg_key(changes["private_key"], "private_key")
        was_up = mgr.status(name)["up"]
        clear = set()
        if body.clear_preshared_key:
            clear.add("preshared_key")
        if body.clear_credentials:
            clear |= {"username", "password"}
        if body.ipsec:
            settings = body.ipsec.model_dump()
            changes |= settings
            clear |= {key for key, value in settings.items() if value is None}
            clear -= IPSEC_SECRETS
            if not body.ipsec.username:
                clear.add("password")
        tunnel = mgr.update(name, changes, frozenset(clear))
        if was_up:
            mgr.up(name)
        return {"success": True, "tunnel": mgr.describe(tunnel)}

    return await _guard(_update)


@router.delete("/vpn/tunnels/{name}")
async def delete_tunnel(name: str = NamePath):
    mgr = get_vpn_manager()

    def _delete():
        mgr.delete(name)
        return {"success": True}

    return await _guard(_delete)


@router.post("/vpn/tunnels/{name}/up")
async def tunnel_up(body: UpBody | None = None, name: str = NamePath):
    mgr = get_vpn_manager()

    def _up():
        if body and body.persist:
            mgr.update(name, {"autostart": True})
        status = mgr.up(name)
        return {"success": True, "status": status}

    return await _guard(_up)


@router.post("/vpn/tunnels/{name}/down")
async def tunnel_down(name: str = NamePath):
    mgr = get_vpn_manager()

    def _down():
        return {"success": True, "status": mgr.down(name)}

    return await _guard(_down)


@router.post("/vpn/tunnels/{name}/test")
async def tunnel_test(body: TestBody, name: str = NamePath):
    mgr = get_vpn_manager()

    def _test():
        result = mgr.test_reachability(name, body.host.strip(), body.port)
        result["tunnel_up"] = mgr.status(name)["up"]
        return {"success": True, **result}

    return await _guard(_test)
