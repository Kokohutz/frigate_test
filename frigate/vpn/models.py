"""WireGuard tunnel model, validation and (de)serialisation.

Every field that ends up in a WireGuard config is validated against a strict
pattern before it is rendered.  The config handed to ``wg setconf`` is built
here from structured fields only, so there is no way for user input to inject
extra directives (newlines, ``PostUp=`` hooks, etc.).  ``wg-quick`` is never
used: its ``PreUp``/``PostUp``/``PreDown``/``PostDown`` hooks run arbitrary
shell commands as root.
"""

from __future__ import annotations

import base64
import ipaddress
import re
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

# Interface names are limited to 15 chars by the kernel; "fv-" + 12.
TUNNEL_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,11}$")
INTERFACE_PREFIX = "fv-"

# RFC 1123 hostname (labels of letters/digits/hyphens, dot-separated).
_HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}$)([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)"
    r"(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$"
)

# Directives that execute commands or change host-wide state.  Rejected
# explicitly (rather than silently dropped) so the user knows why.
FORBIDDEN_DIRECTIVES = {"preup", "postup", "predown", "postdown", "saveconfig"}
# Directives we accept in an imported config but deliberately ignore.
IGNORED_DIRECTIVES = {"dns", "listenport", "table", "fwmark"}


class VpnValidationError(ValueError):
    """Raised for invalid tunnel definitions or imported configs."""


def validate_wg_key(value: str, field: str = "key") -> str:
    value = value.strip()
    try:
        raw = base64.b64decode(value, validate=True)
    except Exception as e:
        raise VpnValidationError(f"{field} is not valid base64") from e
    if len(raw) != 32:
        raise VpnValidationError(f"{field} must be a 32-byte WireGuard key")
    return value


def generate_private_key() -> str:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

    key = X25519PrivateKey.generate()
    raw = key.private_bytes(
        serialization.Encoding.Raw,
        serialization.PrivateFormat.Raw,
        serialization.NoEncryption(),
    )
    return base64.b64encode(raw).decode()


def public_key_for(private_key: str) -> str:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

    key = X25519PrivateKey.from_private_bytes(base64.b64decode(private_key))
    raw = key.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    return base64.b64encode(raw).decode()


def _validate_network(value: str) -> str:
    try:
        net = ipaddress.ip_network(value.strip(), strict=False)
    except ValueError as e:
        raise VpnValidationError(f"'{value}' is not a valid IP network") from e
    if net.prefixlen == 0:
        # A default route would send *all* container traffic (including the
        # UI's replies and every local camera) through the remote network.
        raise VpnValidationError(
            "Full-tunnel routes (0.0.0.0/0, ::/0) are not allowed; list only "
            "the remote camera subnets"
        )
    if net.is_loopback or net.is_link_local or net.is_multicast:
        raise VpnValidationError(f"'{value}' is not a routable camera subnet")
    return str(net)


def _validate_endpoint(value: str) -> str:
    value = value.strip()
    if value.startswith("["):  # [v6]:port
        host, sep, port = value[1:].partition("]:")
        if not sep:
            raise VpnValidationError("Endpoint must be host:port")
        ipaddress.IPv6Address(host)
    else:
        host, sep, port = value.rpartition(":")
        if not sep or not host:
            raise VpnValidationError("Endpoint must be host:port")
        try:
            ipaddress.IPv4Address(host)
        except ValueError:
            if not _HOSTNAME_RE.fullmatch(host):
                raise VpnValidationError(f"Invalid endpoint host '{host}'")
    if not port.isdigit() or not 1 <= int(port) <= 65535:
        raise VpnValidationError("Endpoint port must be 1-65535")
    return value


class TunnelBase(BaseModel):
    """Fields shared by create/update requests and the stored tunnel."""

    address: str = Field(description="This side's tunnel address, e.g. 10.8.0.2/32")
    peer_public_key: str
    endpoint: str = Field(description="Remote WireGuard server host:port")
    allowed_ips: list[str] = Field(
        min_length=1, description="Remote subnets reachable through the tunnel"
    )
    persistent_keepalive: int = Field(default=25, ge=0, le=65535)
    mtu: Optional[int] = Field(default=None, ge=1280, le=1500)
    autostart: bool = False

    @field_validator("address")
    @classmethod
    def _address(cls, v: str) -> str:
        try:
            iface = ipaddress.ip_interface(v.strip())
        except ValueError as e:
            raise VpnValidationError(f"'{v}' is not a valid interface address") from e
        return str(iface)

    @field_validator("peer_public_key")
    @classmethod
    def _peer_key(cls, v: str) -> str:
        return validate_wg_key(v, "peer_public_key")

    @field_validator("endpoint")
    @classmethod
    def _endpoint(cls, v: str) -> str:
        return _validate_endpoint(v)

    @field_validator("allowed_ips")
    @classmethod
    def _allowed(cls, v: list[str]) -> list[str]:
        nets = [_validate_network(n) for n in v]
        if len(set(nets)) != len(nets):
            raise VpnValidationError("allowed_ips contains duplicates")
        return nets


class Tunnel(TunnelBase):
    """A stored tunnel.  Holds secrets — never return this to API clients."""

    type: Literal["wireguard"] = "wireguard"
    name: str
    private_key: str
    preshared_key: Optional[str] = None

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not TUNNEL_NAME_RE.fullmatch(v):
            raise VpnValidationError(
                "Tunnel name must be 1-12 chars: lowercase letters, digits, - or _"
            )
        return v

    @field_validator("private_key")
    @classmethod
    def _priv(cls, v: str) -> str:
        return validate_wg_key(v, "private_key")

    @field_validator("preshared_key")
    @classmethod
    def _psk(cls, v: Optional[str]) -> Optional[str]:
        return validate_wg_key(v, "preshared_key") if v else None

    @property
    def interface(self) -> str:
        return f"{INTERFACE_PREFIX}{self.name}"

    def public_key(self) -> str:
        return public_key_for(self.private_key)

    def render_wg_setconf(self) -> str:
        """Config for ``wg setconf`` (wg(8) format, *not* wg-quick format)."""
        lines = ["[Interface]", f"PrivateKey = {self.private_key}", "", "[Peer]"]
        lines.append(f"PublicKey = {self.peer_public_key}")
        if self.preshared_key:
            lines.append(f"PresharedKey = {self.preshared_key}")
        lines.append(f"Endpoint = {self.endpoint}")
        lines.append(f"AllowedIPs = {', '.join(self.allowed_ips)}")
        if self.persistent_keepalive:
            lines.append(f"PersistentKeepalive = {self.persistent_keepalive}")
        return "\n".join(lines) + "\n"

    def redacted(self) -> dict:
        data = self.model_dump(exclude={"private_key", "preshared_key"})
        data["interface"] = self.interface
        data["public_key"] = self.public_key()
        data["has_preshared_key"] = bool(self.preshared_key)
        return data


def parse_wg_quick_config(text: str) -> tuple[dict, list[str]]:
    """Parse a wg-quick style client config (as exported by most routers).

    Returns ``(fields, warnings)`` where ``fields`` can be passed to
    :class:`Tunnel` together with a name.  Exactly one ``[Peer]`` is
    supported.  Hook directives are rejected.
    """
    if len(text) > 16_384:
        raise VpnValidationError("Config is too large")

    section: Optional[str] = None
    iface: dict[str, str] = {}
    peers: list[dict[str, str]] = []
    warnings: list[str] = []

    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip().lower()
            if section == "peer":
                peers.append({})
            elif section != "interface":
                raise VpnValidationError(f"Line {lineno}: unknown section [{section}]")
            continue
        key, sep, value = line.partition("=")
        if not sep:
            raise VpnValidationError(f"Line {lineno}: expected 'Key = Value'")
        key = key.strip().lower()
        value = value.strip()
        if key in FORBIDDEN_DIRECTIVES:
            raise VpnValidationError(
                f"Line {lineno}: '{key}' is not allowed — hook commands are "
                "never executed by Argus"
            )
        if section == "interface":
            if key in IGNORED_DIRECTIVES:
                warnings.append(f"Ignored Interface.{key} (not used by Argus)")
                continue
            if key not in {"privatekey", "address", "mtu"}:
                raise VpnValidationError(f"Line {lineno}: unsupported key '{key}'")
            iface[key] = value
        elif section == "peer":
            if key not in {
                "publickey",
                "presharedkey",
                "endpoint",
                "allowedips",
                "persistentkeepalive",
            }:
                raise VpnValidationError(f"Line {lineno}: unsupported key '{key}'")
            peers[-1][key] = value
        else:
            raise VpnValidationError(f"Line {lineno}: key outside of a section")

    if len(peers) != 1:
        raise VpnValidationError("Config must contain exactly one [Peer]")
    peer = peers[0]
    for required, where in (
        ("privatekey", iface),
        ("address", iface),
        ("publickey", peer),
        ("endpoint", peer),
        ("allowedips", peer),
    ):
        if required not in where:
            raise VpnValidationError(f"Config is missing '{required}'")

    addresses = [a.strip() for a in iface["address"].split(",") if a.strip()]
    if len(addresses) > 1:
        warnings.append(f"Only the first Address ({addresses[0]}) is used")

    allowed = [a.strip() for a in peer["allowedips"].split(",") if a.strip()]
    full_tunnel = [a for a in allowed if a in ("0.0.0.0/0", "::/0")]
    if full_tunnel:
        # Routers commonly export full-tunnel client configs.  Rather than
        # fail the import, drop the default routes and make the user add the
        # camera subnets explicitly.
        allowed = [a for a in allowed if a not in full_tunnel]
        warnings.append(
            "Removed full-tunnel route(s) "
            + ", ".join(full_tunnel)
            + "; add the remote camera subnet(s) to Allowed IPs"
        )

    fields: dict = {
        "private_key": iface["privatekey"],
        "address": addresses[0],
        "peer_public_key": peer["publickey"],
        "endpoint": peer["endpoint"],
        "allowed_ips": allowed,
    }
    if "presharedkey" in peer:
        fields["preshared_key"] = peer["presharedkey"]
    if "persistentkeepalive" in peer:
        if not peer["persistentkeepalive"].isdigit():
            raise VpnValidationError("PersistentKeepalive must be a number")
        fields["persistent_keepalive"] = int(peer["persistentkeepalive"])
    if "mtu" in iface:
        if not iface["mtu"].isdigit():
            raise VpnValidationError("MTU must be a number")
        fields["mtu"] = int(iface["mtu"])
    return fields, warnings
