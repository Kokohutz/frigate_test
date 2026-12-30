"""Manage WireGuard, OpenVPN and IPsec tunnels used to reach cameras on remote networks.

Design notes
------------
* WireGuard tunnels are brought up with ``ip`` + ``wg setconf`` directly —
  never ``wg-quick`` — so no user-supplied hook command can ever run.
* OpenVPN tunnels run ``openvpn`` with a profile rebuilt from an allowlist
  (see :mod:`frigate.vpn.openvpn`); script hooks are never passed on.
* IPsec tunnels run a strongSwan process each, which is told its settings through
  its control socket (see :mod:`frigate.vpn.ipsec`).
* Only the remote subnets listed in ``allowed_ips`` are routed through a
  tunnel; full-tunnel routes are rejected by the model.
* Every tunnel is **outbound-only**: before the interface is brought up,
  iptables rules drop any connection *initiated* from the remote side.
  Without this, any device on the remote camera LAN could reach the
  container's internal port 5000 (which trusts every request as admin) over
  the tunnel.  If the firewall can't be installed, the tunnel is not started.
  Old kernels, as in many NAS, lack parts of it, so what works is tried out
  first (see :meth:`VpnManager.firewall`).
* Requires the container to have ``CAP_NET_ADMIN``; ``privileged`` is not
  needed.  Without it, :meth:`VpnManager.capabilities` reports why.
* Frigate normally runs unprivileged.  Then the API process only edits the
  stored tunnels, and every runtime operation (up/down/status) is delegated
  to the root ``vpn-helper`` service (see :mod:`frigate.vpn.helper`).
* Secrets live in ``/config/vpn/tunnels.json`` (mode 0600) and are passed to
  ``wg``/``openvpn`` over stdin, never on the command line or in a temp file.
"""

from __future__ import annotations

import errno
import fcntl
import ipaddress
import json
import logging
import os
import shutil
import socket
import stat
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from frigate.const import CONFIG_DIR
from frigate.vpn.ipsec import DAEMON, IpsecFailed, IpsecRuntime, IpsecTunnel
from frigate.vpn.models import (
    TUNNEL_NAME_RE,
    CodedError,
    Tunnel,
    VpnMessage,
    VpnValidationError,
    message_details,
    msg,
)
from frigate.vpn.openvpn import OpenVpnExited, OpenVpnRuntime, OpenVpnTunnel

if TYPE_CHECKING:
    from frigate.vpn.helper import HelperClient

logger = logging.getLogger(__name__)

CAP_NET_ADMIN = 12
_CMD_TIMEOUT = 15
_FW_COMMENT_PREFIX = "frigate-vpn:"
# nothing leads into this chain, so what is tried out there has no effect
_FW_PROBE_CHAIN = "frigate-vpn-probe"
_FW_ANSWERS = ["-m", "conntrack", "--ctstate", "ESTABLISHED,RELATED"]
_MAX_STATE_BYTES = 1024 * 1024

Runner = Callable[..., subprocess.CompletedProcess]
AnyTunnel = Tunnel | OpenVpnTunnel | IpsecTunnel
# VpnManager has a ``list`` method, which shadows the builtin inside the
# class body, so annotations there use these aliases.
Args = list[str]
FirewallRules = list[tuple[str, list[str]]]


class Firewall(NamedTuple):
    """The version of iptables that works with the kernel of this host."""

    binary: str
    # says which tunnel a rule belongs to, not every kernel can store it
    has_comments: bool


Firewalls = list[Firewall]

_WG_FIELDS = {
    "address",
    "peer_public_key",
    "endpoint",
    "allowed_ips",
    "persistent_keepalive",
    "mtu",
    "autostart",
    "private_key",
    "preshared_key",
}
_OVPN_FIELDS = {"profile", "username", "password", "allowed_ips", "autostart"}
_IPSEC_FIELDS = set(IpsecTunnel.model_fields) - {"type", "name"}
_FIELDS = {
    "wireguard": ("WireGuard", _WG_FIELDS, {"preshared_key", "mtu"}),
    "openvpn": ("OpenVPN", _OVPN_FIELDS, {"username", "password"}),
    "ipsec": (
        "IPsec",
        _IPSEC_FIELDS,
        {
            *("shared_key", "username", "password", "ca_certificate"),
            *("local_id", "remote_id", "address", "dh_group"),
        },
    ),
}

# The routes of a tunnel that isn't connected right now.  Without them, the packets
# for its cameras would go to the internet.  Every other route wins against these.
_LAST_METRIC = "4294967000"


def TOOL_MISSING(tool: str) -> VpnMessage:
    return msg(
        "tool_missing",
        "Required tool '{tool}' is not installed in the image.",
        tool=tool,
    )


NO_NET_ADMIN = msg(
    "no_net_admin",
    "The container lacks CAP_NET_ADMIN. Add `cap_add: [NET_ADMIN]` and "
    "`devices: [/dev/net/tun:/dev/net/tun]` to the Argus service in "
    "docker-compose, then recreate the container (privileged is not needed).",
)


def _reasons(supported: bool, reasons: list) -> dict:
    """Reasons as plain text plus codes for translation.  Built here (not in
    the API) because capabilities may arrive as JSON from the root helper."""
    return {
        "supported": supported,
        "reasons": [str(r) for r in reasons],
        "reason_details": [message_details(r) for r in reasons],
    }


def tunnel_from_dict(raw: dict) -> AnyTunnel:
    if raw.get("type") == "openvpn":
        return OpenVpnTunnel(**raw)
    if raw.get("type") == "ipsec":
        return IpsecTunnel(**raw)
    return Tunnel(**raw)


class VpnError(CodedError, RuntimeError):
    """An operational failure (missing capability, command failed, ...)."""


class TunnelNotFound(KeyError):
    pass


def _default_runner(
    args: list[str], input: str | None = None
) -> subprocess.CompletedProcess:
    return subprocess.run(
        args,
        input=input,
        capture_output=True,
        text=True,
        timeout=_CMD_TIMEOUT,
        check=False,
    )


def _has_net_admin(capabilities: str = "CapEff") -> bool:
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith(f"{capabilities}:"):
                    return bool(int(line.split()[1], 16) & (1 << CAP_NET_ADMIN))
    except OSError:
        pass
    return False


def container_has_net_admin() -> bool:
    """Whether the container may create tunnels, even if this process may not."""
    return _has_net_admin("CapBnd")


class VpnManager:
    def __init__(
        self,
        state_dir: str | Path = os.path.join(CONFIG_DIR, "vpn"),
        runner: Runner = _default_runner,
        which: Callable[[str], str | None] = shutil.which,
        net_admin: Callable[[], bool] = _has_net_admin,
        remote: HelperClient | None = None,
        openvpn: OpenVpnRuntime | None = None,
        exists: Callable[[str], bool] = os.path.exists,
        ipsec: IpsecRuntime | None = None,
    ) -> None:
        self.state_dir = Path(state_dir)
        self.state_file = self.state_dir / "tunnels.json"
        self._lock_file = self.state_dir / ".lock"
        self._run = runner
        self._which = which
        self._net_admin = net_admin
        self._remote = remote
        self._ovpn = openvpn or OpenVpnRuntime()
        self._ipsec = ipsec or IpsecRuntime()
        self._exists = exists
        # Serialises up/down within this process; the file lock below
        # serialises edits across processes / concurrent API requests.
        self._op_lock = threading.Lock()
        # (checked_at, supported) for the kernel WireGuard probe
        self._kernel_wg: tuple[float, bool] | None = None
        # by "iptables" and "ip6tables", with why it doesn't work if it's None
        self._firewalls: dict[str, tuple[float, Firewall | None, str]] = {}

    # ------------------------------------------------------------------ store

    def _ensure_dir(self) -> None:
        self.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.state_dir, 0o700)

    @contextmanager
    def _locked(self, timeout: float = 5.0) -> Iterator[None]:
        self._ensure_dir()
        fd = os.open(self._lock_file, os.O_RDWR | os.O_CREAT, 0o600)
        deadline = time.monotonic() + timeout
        try:
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError as e:
                    if e.errno not in (errno.EAGAIN, errno.EACCES):
                        raise
                    if time.monotonic() > deadline:
                        raise VpnError(
                            msg(
                                "busy",
                                "VPN settings are being changed by another "
                                "session; try again",
                            )
                        ) from e
                    time.sleep(0.05)
            yield
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    def _load(self) -> dict[str, AnyTunnel]:
        # The root helper reads this file too, and /config is writable by the
        # unprivileged runtime user: never follow a symlink, and only accept
        # a small regular file.
        try:
            fd = os.open(self.state_file, os.O_RDONLY | os.O_NOFOLLOW)
        except FileNotFoundError:
            return {}
        except OSError as e:
            raise VpnError("VPN state file cannot be opened safely") from e
        with os.fdopen(fd) as f:
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_size > _MAX_STATE_BYTES:
                raise VpnError("VPN state file is not a regular file")
            try:
                data = json.load(f)
            except ValueError as e:
                raise VpnError("VPN state file is corrupt") from e
        if not isinstance(data, dict) or not isinstance(data.get("tunnels"), dict):
            raise VpnError("VPN state file is corrupt")
        tunnels: dict[str, AnyTunnel] = {}
        for name, raw in data.get("tunnels", {}).items():
            try:
                tunnels[name] = tunnel_from_dict(raw)
            except Exception as e:  # keep the rest usable
                logger.error(f"Ignoring invalid stored VPN tunnel '{name}': {e}")
        return tunnels

    def _save(self, tunnels: dict[str, AnyTunnel]) -> None:
        self._ensure_dir()
        payload = {
            "version": 1,
            "tunnels": {n: t.model_dump() for n, t in sorted(tunnels.items())},
        }
        tmp = self.state_file.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(payload, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.state_file)

    # ------------------------------------------------------------------- CRUD

    def list(self) -> list[AnyTunnel]:
        return list(self._load().values())

    def get(self, name: str) -> AnyTunnel:
        tunnels = self._load()
        if name not in tunnels:
            raise TunnelNotFound(name)
        return tunnels[name]

    def create(self, tunnel: AnyTunnel) -> AnyTunnel:
        with self._locked():
            tunnels = self._load()
            if tunnel.name in tunnels:
                raise VpnValidationError(
                    msg(
                        "tunnel_exists",
                        "Tunnel '{name}' already exists",
                        name=tunnel.name,
                    )
                )
            self._check_overlap(tunnel, tunnels)
            tunnels[tunnel.name] = tunnel
            self._save(tunnels)
        return tunnel

    def update(
        self, name: str, changes: dict, clear: frozenset[str] = frozenset()
    ) -> AnyTunnel:
        """Apply partial changes.  Secrets are kept unless explicitly given;
        optional fields named in ``clear`` are reset to ``None``."""
        with self._locked():
            tunnels = self._load()
            if name not in tunnels:
                raise TunnelNotFound(name)
            current = tunnels[name]
            given = {k: v for k, v in changes.items() if v is not None}
            kind, allowed, clearable = _FIELDS[current.type]
            unknown = sorted(set(given) - allowed)
            if unknown:
                raise VpnValidationError(
                    msg(
                        "not_a_setting",
                        "Not a setting of {kind} tunnels: {fields}",
                        kind=kind,
                        fields=", ".join(unknown),
                    )
                )
            merged = current.model_dump()
            merged.update(given)
            for field in clear & clearable:
                merged[field] = None
            merged["name"] = name
            updated = tunnel_from_dict(merged)
            self._check_overlap(updated, tunnels)
            tunnels[name] = updated
            self._save(tunnels)
        return updated

    def delete(self, name: str) -> None:
        with self._locked():
            tunnels = self._load()
            if name not in tunnels:
                raise TunnelNotFound(name)
            if self._remote is not None:
                self._remote_teardown(name)
            else:
                with self._op_lock:
                    self._teardown_tunnel(tunnels[name])
            del tunnels[name]
            self._save(tunnels)

    @staticmethod
    def _check_overlap(tunnel: AnyTunnel, tunnels: dict[str, AnyTunnel]) -> None:
        mine = [ipaddress.ip_network(n) for n in tunnel.allowed_ips]
        for other in tunnels.values():
            if other.name == tunnel.name:
                continue
            for net in (ipaddress.ip_network(n) for n in other.allowed_ips):
                for m in mine:
                    if m.version == net.version and m.overlaps(net):
                        raise VpnValidationError(
                            msg(
                                "subnet_overlap",
                                "{subnet} overlaps {other_subnet} already routed "
                                "via tunnel '{tunnel}'",
                                subnet=str(m),
                                other_subnet=str(net),
                                tunnel=other.name,
                            )
                        )

    # ------------------------------------------------------------- runtime

    def _remote_teardown(self, name: str) -> None:
        from frigate.vpn.helper import HelperUnavailable

        assert self._remote is not None
        try:
            self._remote.call("down", name)
        except TunnelNotFound:
            pass
        except HelperUnavailable as e:
            logger.warning(f"Could not stop VPN tunnel '{name}': {e}")

    def _remote_capabilities(self) -> dict:
        from frigate.vpn.helper import HelperUnavailable

        assert self._remote is not None
        # the service doesn't start where it couldn't create tunnels
        reason = (
            msg(
                "helper_unavailable",
                "Argus runs as an unprivileged user and the vpn-helper service "
                "is not running. It needs the container to start as root "
                "(it is unavailable with Docker's `user:` option).",
            )
            if self._net_admin()
            else NO_NET_ADMIN
        )
        unavailable = {
            "net_admin": False,
            "tools": {},
            **_reasons(False, [reason]),
            "types": {
                "wireguard": _reasons(False, [reason]),
                "openvpn": _reasons(False, [reason]),
                "ipsec": _reasons(False, [reason]),
            },
        }
        if not self._remote.available():
            return unavailable
        try:
            caps: dict = self._remote.call("capabilities")
            return caps
        except HelperUnavailable:
            return unavailable

    def capabilities(self) -> dict:
        if self._remote is not None:
            return self._remote_capabilities()
        tools = {
            t: self._which(t) is not None
            for t in (
                *("ip", "wg", "iptables", "ip6tables"),
                *("wireguard-go", "openvpn", DAEMON),
            )
        }
        net_admin = self._net_admin()
        common: list[VpnMessage] = []
        if not net_admin:
            common.append(NO_NET_ADMIN)
        for t in ("ip", "iptables"):
            if not tools[t]:
                common.append(TOOL_MISSING(t))
        if not common and not self.firewall("iptables"):
            common.append(
                msg(
                    "no_firewall",
                    "The firewall that keeps the other side out doesn't work on "
                    "this host: {detail}",
                    detail=self._firewall_trouble("iptables"),
                )
            )

        wg: list[VpnMessage] = []
        if not tools["wg"]:
            wg.append(TOOL_MISSING("wg"))
        elif not common and not self._kernel_wireguard():
            if not tools["wireguard-go"]:
                wg.append(
                    msg(
                        "no_kernel_wireguard",
                        "The host kernel has no WireGuard support (Linux 5.6+ or the "
                        "wireguard module) and wireguard-go is not installed.",
                    )
                )
            elif not self._exists("/dev/net/tun"):
                wg.append(
                    msg(
                        "wg_no_tun",
                        "The host kernel has no WireGuard support, so WireGuard "
                        "needs /dev/net/tun. Add `devices: "
                        "[/dev/net/tun:/dev/net/tun]` to the Argus service in "
                        "docker-compose.",
                    )
                )

        ovpn: list[VpnMessage] = []
        if not tools["openvpn"]:
            ovpn.append(
                msg("openvpn_missing", "OpenVPN is not installed in the image.")
            )
        elif not self._exists("/dev/net/tun"):
            ovpn.append(
                msg(
                    "no_tun",
                    "OpenVPN needs /dev/net/tun. Add `devices: "
                    "[/dev/net/tun:/dev/net/tun]` to the Argus service in docker-compose.",
                )
            )

        ipsec: list[VpnMessage] = []
        if not tools[DAEMON]:
            ipsec.append(
                msg("ipsec_missing", "strongSwan is not installed in the image.")
            )
        elif not self._exists("/dev/net/tun"):
            ipsec.append(
                msg(
                    "ipsec_no_tun",
                    "IPsec needs /dev/net/tun. Add `devices: "
                    "[/dev/net/tun:/dev/net/tun]` to the Argus service in docker-compose.",
                )
            )

        types = {
            "wireguard": _reasons(not common and not wg, common + wg),
            "openvpn": _reasons(not common and not ovpn, common + ovpn),
            "ipsec": _reasons(not common and not ipsec, common + ipsec),
        }
        supported = any(t["supported"] for t in types.values())
        return {
            "supported": supported,
            "net_admin": net_admin,
            "tools": tools,
            **_reasons(supported, common if supported else common + wg + ovpn + ipsec),
            "types": types,
        }

    def _cmd(self, args: Args, input: str | None = None) -> str:
        try:
            res = self._run(args, input=input)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise VpnError(f"{args[0]} failed: {e}") from e
        if res.returncode != 0:
            # Never echo stdin (it may contain keys) — only stderr.
            msg = (res.stderr or res.stdout or "").strip().splitlines()
            raise VpnError(f"{' '.join(args[:4])}: {msg[-1] if msg else 'failed'}")
        return res.stdout or ""

    def _quiet(self, args: Args) -> bool:
        try:
            return self._run(args).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    def _kernel_wireguard(self) -> bool:
        """Whether the kernel can create WireGuard links.

        Probed by creating and removing a throwaway link, since a module the
        kernel would auto-load does not show up in /sys/module beforehand.
        Cached for a minute: the status endpoint is polled.
        """
        now = time.monotonic()
        if self._kernel_wg and now - self._kernel_wg[0] < 60:
            return self._kernel_wg[1]
        probe = f"wgprobe{os.getpid() % 100000}"
        ok = self._quiet(["ip", "link", "add", "dev", probe, "type", "wireguard"])
        if ok:
            self._quiet(["ip", "link", "del", "dev", probe])
        self._kernel_wg = (now, ok)
        return ok

    def _interface_exists(self, iface: str) -> bool:
        return self._quiet(["ip", "link", "show", "dev", iface])

    # ------------------------------------------------------------ firewall

    def firewall(self, tool: str) -> Firewall | None:
        """The version of ``iptables`` or ``ip6tables`` to use, None if none works.

        The usual one needs nf_tables, which older kernels don't have.  Then the
        legacy version does the same.  Some kernels can't store comments either.
        """
        known = self._firewalls.get(tool)

        if known and (known[1] or time.monotonic() - known[0] < 60):
            return known[1]

        firewall, trouble = None, ""

        for binary in (tool, f"{tool}-legacy", f"{tool}-nft"):
            if self._which(binary):
                try:
                    firewall = Firewall(binary, self._probe_firewall(binary))
                    break
                except VpnError as e:
                    # what the usual one says is about what's usual
                    trouble = trouble or str(e)

        self._firewalls[tool] = (time.monotonic(), firewall, trouble)
        return firewall

    def _firewall_trouble(self, tool: str) -> str:
        return self._firewalls[tool][2]

    def _probe_firewall(self, binary: str) -> bool:
        """Raises if it can't do what's needed, or tells whether it knows comments."""
        chain = _FW_PROBE_CHAIN
        remove: list[Args] = [[binary, "-F", chain], [binary, "-X", chain]]

        for command in remove:  # left over from a crash
            self._quiet(command)

        try:
            self._cmd([binary, "-N", chain])
            self._cmd([binary, "-A", chain, *_FW_ANSWERS, "-j", "ACCEPT"])
            self._cmd([binary, "-A", chain, "-j", "DROP"])
            comment = ["-m", "comment", "--comment", _FW_COMMENT_PREFIX]
            return self._quiet([binary, "-A", chain, *comment, "-j", "DROP"])
        finally:
            for command in remove:
                self._quiet(command)

    def describe_firewall(self) -> str:
        """What the tunnels are protected with, for the log."""
        parts = []

        for tool in ("iptables", "ip6tables"):
            if not self._which(tool):
                parts.append(f"no {tool}")
            elif firewall := self.firewall(tool):
                comments = "" if firewall.has_comments else " without comments"
                parts.append(f"{firewall.binary}{comments}")
            else:
                parts.append(f"no {tool} ({self._firewall_trouble(tool)})")

        return ", ".join(parts)

    @staticmethod
    def _fw_rules(
        firewall: Firewall, iface: str, owner: str | None = None
    ) -> FirewallRules:
        comment: Args = []

        if firewall.has_comments:
            # the interface of an IPsec tunnel may have been another one's before
            name = f"{_FW_COMMENT_PREFIX}{owner or iface}"
            comment = ["-m", "comment", "--comment", name]

        # Listed in the order they must END UP in the chain (top first).
        return [
            ("INPUT", ["-i", iface, *_FW_ANSWERS, *comment, "-j", "ACCEPT"]),
            ("INPUT", ["-i", iface, *comment, "-j", "DROP"]),
            ("FORWARD", ["-i", iface, *comment, "-j", "DROP"]),
        ]

    def _firewalls_for(self, tunnel: AnyTunnel) -> Firewalls:
        nets = [ipaddress.ip_network(n) for n in tunnel.allowed_ips]
        tools = ["iptables"]

        if isinstance(tunnel, Tunnel):
            nets.append(ipaddress.ip_interface(tunnel.address).network)
            may_have_ipv6 = False
        else:
            # The server may push an IPv6 address we can't know in advance:
            # firewall IPv6 too whenever possible.
            may_have_ipv6 = self._which("ip6tables") is not None and self._exists(
                "/proc/net/if_inet6"
            )

        if any(n.version == 6 for n in nets):
            if not self._which("ip6tables"):
                raise VpnError(
                    msg(
                        "ipv6_needs_ip6tables",
                        "IPv6 tunnel addresses need ip6tables, not installed",
                    )
                )
            may_have_ipv6 = True

        if may_have_ipv6:
            tools.append("ip6tables")

        firewalls = []

        for tool in tools:
            firewall = self.firewall(tool)

            if not firewall:
                raise VpnError(
                    msg(
                        "no_firewall",
                        "The firewall that keeps the other side out doesn't work on "
                        "this host: {detail}",
                        detail=self._firewall_trouble(tool),
                    )
                )

            firewalls.append(firewall)

        return firewalls

    def _install_firewall(self, tunnel: AnyTunnel, iface: str | None = None) -> None:
        for firewall in self._firewalls_for(tunnel):
            # Insert bottom-up at position 1 so the final order matches.
            for chain, spec in reversed(
                self._fw_rules(firewall, iface or tunnel.interface, tunnel.interface)
            ):
                self._cmd([firewall.binary, "-I", chain, "1"] + spec)

    def _remove_firewall(self, iface: str, owner: str | None = None) -> None:
        for tool in ("iptables", "ip6tables"):
            firewall = self.firewall(tool)

            if not firewall:
                continue
            for chain, spec in self._fw_rules(firewall, iface, owner):
                # Delete every copy (e.g. left over from a crash).
                for _ in range(10):
                    if not self._quiet([firewall.binary, "-D", chain] + spec):
                        break

    def _protects_another(self, iface: str, tunnel: IpsecTunnel) -> bool:
        """Whether the rules may be another tunnel's, which has got the same interface
        after this one's process had gone.  Only comments could tell them apart."""
        firewalls = [self.firewall(tool) for tool in ("iptables", "ip6tables")]

        if all(firewall.has_comments for firewall in firewalls if firewall):
            return False

        return any(
            other.name != tunnel.name and self._ipsec.interface(other.name) == iface
            for other in self._load().values()
            if isinstance(other, IpsecTunnel)
        )

    def _teardown(self, iface: str) -> None:
        if self._interface_exists(iface):
            self._quiet(["ip", "link", "del", "dev", iface])
        self._remove_firewall(iface)

    def _teardown_tunnel(self, tunnel: AnyTunnel) -> None:
        if isinstance(tunnel, OpenVpnTunnel):
            # Stop the process first so it can't recreate the interface.
            self._ovpn.stop(tunnel.name, tunnel.interface)
        elif isinstance(tunnel, IpsecTunnel):
            iface = self._ipsec.interface(tunnel.name)
            self._ipsec.stop(tunnel.name)
            for net in tunnel.allowed_ips:
                self._quiet(self._last_route("del", net))
            # rules that stay only keep out what comes in on that interface
            if iface and not self._protects_another(iface, tunnel):
                self._remove_firewall(iface, tunnel.interface)
            return
        self._teardown(tunnel.interface)

    def up(self, name: str) -> dict:
        if self._remote is not None:
            self.get(name)  # 404 before asking the helper
            result: dict = self._remote.call("up", name)
            return result
        tunnel = self.get(name)
        caps = self.capabilities()
        kind = caps["types"][tunnel.type]
        if not kind["supported"]:
            details = kind.get("reason_details") or []
            if len(kind["reasons"]) == 1 and details:
                raise VpnError(VpnMessage.from_details(kind["reasons"][0], details[0]))
            raise VpnError(" ".join(kind["reasons"]))
        if isinstance(tunnel, OpenVpnTunnel):
            return self._openvpn_up(tunnel)
        if isinstance(tunnel, IpsecTunnel):
            return self._ipsec_up(tunnel)
        iface = tunnel.interface
        with self._op_lock:
            self._teardown(iface)  # idempotent restart
            try:
                if not self._quiet(
                    ["ip", "link", "add", "dev", iface, "type", "wireguard"]
                ):
                    if not self._which("wireguard-go"):
                        raise VpnError(
                            msg(
                                "no_kernel_wireguard",
                                "The host kernel has no WireGuard module and "
                                "wireguard-go is not installed",
                            )
                        )
                    # Userspace fallback; needs /dev/net/tun in the container.
                    self._cmd(["wireguard-go", iface])
                # Firewall before the link carries any traffic.
                self._install_firewall(tunnel)
                self._cmd(
                    ["wg", "setconf", iface, "/dev/stdin"],
                    input=tunnel.render_wg_setconf(),
                )
                self._cmd(["ip", "address", "add", tunnel.address, "dev", iface])
                link = ["ip", "link", "set", "dev", iface]
                if tunnel.mtu:
                    link += ["mtu", str(tunnel.mtu)]
                self._cmd(link + ["up"])
                for net in tunnel.allowed_ips:
                    self._cmd(["ip", "route", "replace", net, "dev", iface])
            except Exception:
                self._teardown(iface)
                raise
        logger.info(f"VPN tunnel '{name}' is up on {iface}")
        return self.status(name)

    def _openvpn_up(self, tunnel: OpenVpnTunnel) -> dict:
        with self._op_lock:
            self._teardown_tunnel(tunnel)  # idempotent restart
            try:
                # Firewall before the tun device can carry any traffic.
                self._install_firewall(tunnel)
                self._ovpn.start(tunnel)
            except Exception:
                self._teardown_tunnel(tunnel)
                raise
        # Wait without holding the lock so other tunnels can start meanwhile.
        try:
            self._ovpn.wait_connected(tunnel)
        except OpenVpnExited as e:
            with self._op_lock:
                self._teardown_tunnel(tunnel)
            if e.code == "ovpn_auth_failed":
                raise VpnError(
                    msg(
                        "ovpn_auth_failed",
                        "OpenVPN could not connect: {detail}",
                        detail=str(e),
                    )
                ) from e
            raise VpnError(
                msg(
                    "ovpn_connect_failed",
                    "OpenVPN could not connect: {detail}",
                    detail=str(e),
                )
            ) from e
        logger.info(
            f"VPN tunnel '{tunnel.name}' (OpenVPN) started on {tunnel.interface}"
        )
        return self.status(tunnel.name, tunnel)

    @staticmethod
    def _last_route(action: str, net: str) -> Args:
        return ["ip", "route", action, "unreachable", net, "metric", _LAST_METRIC]

    def _ipsec_up(self, tunnel: IpsecTunnel) -> dict:
        with self._op_lock:
            self._teardown_tunnel(tunnel)  # idempotent restart
            try:
                # It doesn't know yet where to connect to, so nothing can come in
                # before the firewall is there.
                iface = self._ipsec.start(tunnel)
                self._install_firewall(tunnel, iface)
                for net in tunnel.allowed_ips:
                    self._cmd(self._last_route("replace", net))
                if tunnel.address:
                    address = str(ipaddress.ip_interface(tunnel.address).ip)
                    # it may be the one that this machine has got anyway
                    if not self._has_address(address):
                        self._cmd(["ip", "address", "add", address, "dev", iface])
            except Exception as e:
                self._teardown_tunnel(tunnel)
                if isinstance(e, IpsecFailed):
                    raise VpnError(*e.args) from e
                raise
        # Wait without holding the lock so other tunnels can start meanwhile.
        try:
            self._ipsec.connect(tunnel)
        except IpsecFailed as e:
            with self._op_lock:
                self._teardown_tunnel(tunnel)
            raise VpnError(*e.args) from e
        logger.info(f"VPN tunnel '{tunnel.name}' (IPsec) started on {iface}")
        return self.status(tunnel.name, tunnel)

    def _has_address(self, address: str) -> bool:
        try:
            interfaces = json.loads(self._cmd(["ip", "-json", "address", "show"]))
        except (VpnError, ValueError):
            return False
        return any(
            info.get("local") == address
            for interface in interfaces
            for info in interface.get("addr_info", [])
        )

    def down(self, name: str) -> dict:
        if self._remote is not None:
            self.get(name)
            result: dict = self._remote.call("down", name)
            return result
        tunnel = self.get(name)
        with self._op_lock:
            self._teardown_tunnel(tunnel)
        logger.info(f"VPN tunnel '{name}' is down")
        return self.status(name)

    def status(self, name: str, tunnel: AnyTunnel | None = None) -> dict:
        result: dict = {
            "up": False,
            "latest_handshake": None,
            "rx_bytes": 0,
            "tx_bytes": 0,
            "connected": False,
        }
        if self._remote is not None:
            if tunnel is None:
                self.get(name)
            try:
                remote_status: dict = self._remote.call("status", name)
                return remote_status
            except VpnError:  # includes HelperUnavailable
                return result
        tunnel = tunnel or self.get(name)
        iface = tunnel.interface
        if isinstance(tunnel, OpenVpnTunnel):
            return self._ovpn.status(tunnel.name, iface)
        if isinstance(tunnel, IpsecTunnel):
            return self._ipsec.status(tunnel.name)
        if not self._which("wg") or not self._interface_exists(iface):
            return result
        result["up"] = True
        try:
            dump = self._run(["wg", "show", iface, "dump"])
        except (OSError, subprocess.TimeoutExpired):
            return result
        lines = (dump.stdout or "").strip().splitlines()
        # Line 0 is the interface (contains the private key: never returned).
        if dump.returncode == 0 and len(lines) > 1:
            cols = lines[1].split("\t")
            if len(cols) >= 7:
                hs = int(cols[4]) if cols[4].isdigit() else 0
                result["latest_handshake"] = hs or None
                result["rx_bytes"] = int(cols[5]) if cols[5].isdigit() else 0
                result["tx_bytes"] = int(cols[6]) if cols[6].isdigit() else 0
                # WireGuard rekeys every 2 minutes while traffic flows; a
                # handshake older than ~3 minutes means the peer is gone.
                result["connected"] = bool(hs) and time.time() - hs < 180
        return result

    def describe(self, tunnel: AnyTunnel) -> dict:
        data = tunnel.redacted()
        data["status"] = self.status(tunnel.name, tunnel)
        return data

    def start_autostart(self) -> None:
        """Bring up tunnels flagged ``autostart``; never raises."""
        if self._remote is not None and self._net_admin():
            # The root helper brings these up itself when it starts.
            return
        try:
            tunnels = [t for t in self.list() if t.autostart]
        except Exception as e:
            logger.error(f"Could not read VPN tunnels: {e}")
            return
        if not tunnels:
            return
        caps = self.capabilities()
        if not caps["supported"]:
            logger.warning(
                "VPN tunnels are configured to autostart but VPN support is "
                "unavailable: %s",
                " ".join(caps["reasons"]),
            )
            return
        # Bring tunnels up in parallel: an unreachable OpenVPN server would
        # otherwise delay every tunnel after it by the connect timeout.
        threads = [
            threading.Thread(target=self._autostart_one, args=(t,), daemon=True)
            for t in tunnels
        ]
        for th in threads:
            th.start()
        for th in threads:
            th.join()

    def _autostart_one(self, t: AnyTunnel) -> None:
        try:
            self.up(t.name)
        except Exception as e:
            logger.error(f"Failed to start VPN tunnel '{t.name}': {e}")

    def test_reachability(
        self, name: str, host: str, port: int, timeout: float = 3.0
    ) -> dict:
        """TCP-connect to a camera host:port and report whether it routes via
        the tunnel."""
        if not 1 <= port <= 65535:
            raise VpnValidationError(msg("port_range", "Port must be 1-65535"))
        tunnel = self.get(name)
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except socket.gaierror:
            return _unreachable(
                msg("resolve_failed", "Cannot resolve host {host}", host=host)
            )
        addr = str(infos[0][4][0])
        ip = ipaddress.ip_address(addr)
        nets = [ipaddress.ip_network(n) for n in tunnel.allowed_ips]
        via_tunnel = any(ip in n for n in nets)
        start = time.monotonic()
        try:
            with socket.create_connection((addr, port), timeout=timeout):
                pass
        except OSError as e:
            if isinstance(e, TimeoutError):
                error = msg(
                    "connect_timeout",
                    "No answer from {address}:{port} within {seconds} s",
                    address=addr,
                    port=port,
                    seconds=round(timeout),
                )
            elif e.errno == errno.ECONNREFUSED:
                error = msg(
                    "connect_refused",
                    "{address} refused the connection: nothing is listening on "
                    "port {port}",
                    address=addr,
                    port=port,
                )
            elif e.errno in (errno.EHOSTUNREACH, errno.ENETUNREACH):
                error = msg(
                    "connect_no_route",
                    "No route to {address}. Check that the tunnel is connected.",
                    address=addr,
                )
            else:
                error = msg(
                    "connect_failed",
                    "Connection failed: {detail}",
                    detail=e.strerror or e.__class__.__name__,
                )
            return {**_unreachable(error), "address": addr, "via_tunnel": via_tunnel}
        return {
            "reachable": True,
            "address": addr,
            "via_tunnel": via_tunnel,
            "latency_ms": round((time.monotonic() - start) * 1000, 1),
        }


def _unreachable(error: VpnMessage) -> dict:
    return {
        "reachable": False,
        "error": str(error),
        "error_details": message_details(error),
    }


def valid_tunnel_name(name: str) -> bool:
    return bool(TUNNEL_NAME_RE.fullmatch(name))
