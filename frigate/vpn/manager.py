"""Manage WireGuard tunnels used to reach cameras on remote networks.

Design notes
------------
* Tunnels are brought up with ``ip`` + ``wg setconf`` directly — never
  ``wg-quick`` — so no user-supplied hook command can ever run.
* Only the remote subnets listed in ``allowed_ips`` are routed through a
  tunnel; full-tunnel routes are rejected by the model.
* Every tunnel is **outbound-only**: before the interface is brought up,
  iptables rules drop any connection *initiated* from the remote side.
  Without this, any device on the remote camera LAN could reach the
  container's internal port 5000 (which trusts every request as admin) over
  the tunnel.  If the firewall can't be installed, the tunnel is not started.
* Requires the container to have ``CAP_NET_ADMIN``; ``privileged`` is not
  needed.  Without it, :meth:`VpnManager.capabilities` reports why.
* Frigate normally runs unprivileged.  Then the API process only edits the
  stored tunnels, and every runtime operation (up/down/status) is delegated
  to the root ``vpn-helper`` service (see :mod:`frigate.vpn.helper`).
* Secrets live in ``/config/vpn/tunnels.json`` (mode 0600) and are passed to
  ``wg`` over stdin, never on the command line or in a temp file.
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
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Iterator, Optional

from frigate.const import CONFIG_DIR
from frigate.vpn.models import (
    TUNNEL_NAME_RE,
    Tunnel,
    VpnValidationError,
)

if TYPE_CHECKING:
    from frigate.vpn.helper import HelperClient

logger = logging.getLogger(__name__)

CAP_NET_ADMIN = 12
_CMD_TIMEOUT = 15
_FW_COMMENT_PREFIX = "frigate-vpn:"
_MAX_STATE_BYTES = 1024 * 1024

Runner = Callable[..., subprocess.CompletedProcess]


class VpnError(RuntimeError):
    """An operational failure (missing capability, command failed, ...)."""


class TunnelNotFound(KeyError):
    pass


def _default_runner(
    args: list[str], input: Optional[str] = None
) -> subprocess.CompletedProcess:
    return subprocess.run(
        args,
        input=input,
        capture_output=True,
        text=True,
        timeout=_CMD_TIMEOUT,
        check=False,
    )


def _has_net_admin() -> bool:
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("CapEff:"):
                    return bool(int(line.split()[1], 16) & (1 << CAP_NET_ADMIN))
    except OSError:
        pass
    return False


class VpnManager:
    def __init__(
        self,
        state_dir: str | Path = os.path.join(CONFIG_DIR, "vpn"),
        runner: Runner = _default_runner,
        which: Callable[[str], Optional[str]] = shutil.which,
        net_admin: Callable[[], bool] = _has_net_admin,
        remote: Optional["HelperClient"] = None,
    ) -> None:
        self.state_dir = Path(state_dir)
        self.state_file = self.state_dir / "tunnels.json"
        self._lock_file = self.state_dir / ".lock"
        self._run = runner
        self._which = which
        self._net_admin = net_admin
        self._remote = remote
        # Serialises up/down within this process; the file lock below
        # serialises edits across processes / concurrent API requests.
        self._op_lock = threading.Lock()
        # (checked_at, supported) for the kernel WireGuard probe
        self._kernel_wg: tuple[float, bool] | None = None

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
                            "VPN settings are being changed by another session; "
                            "try again"
                        )
                    time.sleep(0.05)
            yield
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    def _load(self) -> dict[str, Tunnel]:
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
        tunnels: dict[str, Tunnel] = {}
        for name, raw in data.get("tunnels", {}).items():
            try:
                tunnels[name] = Tunnel(**raw)
            except Exception as e:  # keep the rest usable
                logger.error(f"Ignoring invalid stored VPN tunnel '{name}': {e}")
        return tunnels

    def _save(self, tunnels: dict[str, Tunnel]) -> None:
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

    def list(self) -> list[Tunnel]:
        return list(self._load().values())

    def get(self, name: str) -> Tunnel:
        tunnels = self._load()
        if name not in tunnels:
            raise TunnelNotFound(name)
        return tunnels[name]

    def create(self, tunnel: Tunnel) -> Tunnel:
        with self._locked():
            tunnels = self._load()
            if tunnel.name in tunnels:
                raise VpnValidationError(f"Tunnel '{tunnel.name}' already exists")
            self._check_overlap(tunnel, tunnels)
            tunnels[tunnel.name] = tunnel
            self._save(tunnels)
        return tunnel

    def update(
        self, name: str, changes: dict, clear: frozenset[str] = frozenset()
    ) -> Tunnel:
        """Apply partial changes.  Secrets are kept unless explicitly given;
        optional fields named in ``clear`` are reset to ``None``."""
        with self._locked():
            tunnels = self._load()
            if name not in tunnels:
                raise TunnelNotFound(name)
            merged = tunnels[name].model_dump()
            merged.update({k: v for k, v in changes.items() if v is not None})
            for field in clear & {"preshared_key", "mtu"}:
                merged[field] = None
            merged["name"] = name
            updated = Tunnel(**merged)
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
                    self._teardown(tunnels[name].interface)
            del tunnels[name]
            self._save(tunnels)

    @staticmethod
    def _check_overlap(tunnel: Tunnel, tunnels: dict[str, Tunnel]) -> None:
        mine = [ipaddress.ip_network(n) for n in tunnel.allowed_ips]
        for other in tunnels.values():
            if other.name == tunnel.name:
                continue
            for net in (ipaddress.ip_network(n) for n in other.allowed_ips):
                for m in mine:
                    if m.version == net.version and m.overlaps(net):
                        raise VpnValidationError(
                            f"{m} overlaps {net} already routed via tunnel "
                            f"'{other.name}'"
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
        unavailable = {
            "supported": False,
            "net_admin": False,
            "tools": {},
            "reasons": [
                "Argus runs as an unprivileged user and the vpn-helper service "
                "is not running. It needs the container to start as root "
                "(it is unavailable with Docker's `user:` option)."
            ],
        }
        if not self._remote.available():
            return unavailable
        try:
            return self._remote.call("capabilities")
        except HelperUnavailable:
            return unavailable

    def capabilities(self) -> dict:
        if self._remote is not None:
            return self._remote_capabilities()
        tools = {
            t: self._which(t) is not None
            for t in ("ip", "wg", "iptables", "ip6tables", "wireguard-go")
        }
        net_admin = self._net_admin()
        reasons = []
        if not net_admin:
            reasons.append(
                "The container lacks CAP_NET_ADMIN. Add `cap_add: [NET_ADMIN]` "
                "to the Argus service in docker-compose (privileged is not needed)."
            )
        for t in ("ip", "wg", "iptables"):
            if not tools[t]:
                reasons.append(f"Required tool '{t}' is not installed in the image.")
        if not reasons and not tools["wireguard-go"] and not self._kernel_wireguard():
            reasons.append(
                "The host kernel has no WireGuard support (Linux 5.6+ or the "
                "wireguard module) and wireguard-go is not installed."
            )
        return {
            "supported": not reasons,
            "net_admin": net_admin,
            "tools": tools,
            "reasons": reasons,
        }

    def _cmd(self, args: list[str], input: Optional[str] = None) -> str:
        try:
            res = self._run(args, input=input)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise VpnError(f"{args[0]} failed: {e}") from e
        if res.returncode != 0:
            # Never echo stdin (it may contain keys) — only stderr.
            msg = (res.stderr or res.stdout or "").strip().splitlines()
            raise VpnError(f"{' '.join(args[:4])}: {msg[-1] if msg else 'failed'}")
        return res.stdout or ""

    def _quiet(self, args: list[str]) -> bool:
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

    def _fw_rules(self, iface: str) -> list[tuple[str, list[str]]]:
        comment = ["-m", "comment", "--comment", f"{_FW_COMMENT_PREFIX}{iface}"]
        # Listed in the order they must END UP in the chain (top first).
        return [
            (
                "INPUT",
                ["-i", iface, "-m", "conntrack", "--ctstate", "ESTABLISHED,RELATED"]
                + comment
                + ["-j", "ACCEPT"],
            ),
            ("INPUT", ["-i", iface] + comment + ["-j", "DROP"]),
            ("FORWARD", ["-i", iface] + comment + ["-j", "DROP"]),
        ]

    def _fw_binaries(self, tunnel: Tunnel) -> list[str]:
        nets = [ipaddress.ip_network(n) for n in tunnel.allowed_ips]
        nets.append(ipaddress.ip_interface(tunnel.address).network)
        bins = ["iptables"]
        if any(n.version == 6 for n in nets):
            if not self._which("ip6tables"):
                raise VpnError("IPv6 tunnel addresses need ip6tables, not installed")
            bins.append("ip6tables")
        return bins

    def _install_firewall(self, tunnel: Tunnel) -> None:
        for binary in self._fw_binaries(tunnel):
            # Insert bottom-up at position 1 so the final order matches.
            for chain, spec in reversed(self._fw_rules(tunnel.interface)):
                self._cmd([binary, "-I", chain, "1"] + spec)

    def _remove_firewall(self, iface: str) -> None:
        for binary in ("iptables", "ip6tables"):
            if not self._which(binary):
                continue
            for chain, spec in self._fw_rules(iface):
                # Delete every copy (e.g. left over from a crash).
                for _ in range(10):
                    if not self._quiet([binary, "-D", chain] + spec):
                        break

    def _teardown(self, iface: str) -> None:
        if self._interface_exists(iface):
            self._quiet(["ip", "link", "del", "dev", iface])
        self._remove_firewall(iface)

    def up(self, name: str) -> dict:
        if self._remote is not None:
            self.get(name)  # 404 before asking the helper
            return self._remote.call("up", name)
        caps = self.capabilities()
        if not caps["supported"]:
            raise VpnError(" ".join(caps["reasons"]))
        tunnel = self.get(name)
        iface = tunnel.interface
        with self._op_lock:
            self._teardown(iface)  # idempotent restart
            try:
                if not self._quiet(
                    ["ip", "link", "add", "dev", iface, "type", "wireguard"]
                ):
                    if not self._which("wireguard-go"):
                        raise VpnError(
                            "The host kernel has no WireGuard module and "
                            "wireguard-go is not installed"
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

    def down(self, name: str) -> dict:
        if self._remote is not None:
            self.get(name)
            return self._remote.call("down", name)
        tunnel = self.get(name)
        with self._op_lock:
            self._teardown(tunnel.interface)
        logger.info(f"VPN tunnel '{name}' is down")
        return self.status(name)

    def status(self, name: str, tunnel: Optional[Tunnel] = None) -> dict:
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
                return self._remote.call("status", name)
            except VpnError:  # includes HelperUnavailable
                return result
        tunnel = tunnel or self.get(name)
        iface = tunnel.interface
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

    def describe(self, tunnel: Tunnel) -> dict:
        data = tunnel.redacted()
        data["status"] = self.status(tunnel.name, tunnel)
        return data

    def start_autostart(self) -> None:
        """Bring up tunnels flagged ``autostart``; never raises."""
        if self._remote is not None:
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
                "unavailable: " + " ".join(caps["reasons"])
            )
            return
        for t in tunnels:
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
            raise VpnValidationError("port must be 1-65535")
        tunnel = self.get(name)
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except socket.gaierror as e:
            return {"reachable": False, "error": f"Cannot resolve host: {e}"}
        addr = infos[0][4][0]
        ip = ipaddress.ip_address(addr)
        nets = [ipaddress.ip_network(n) for n in tunnel.allowed_ips]
        via_tunnel = any(ip in n for n in nets)
        start = time.monotonic()
        try:
            with socket.create_connection((addr, port), timeout=timeout):
                pass
        except OSError as e:
            return {
                "reachable": False,
                "address": addr,
                "via_tunnel": via_tunnel,
                "error": str(e) or e.__class__.__name__,
            }
        return {
            "reachable": True,
            "address": addr,
            "via_tunnel": via_tunnel,
            "latency_ms": round((time.monotonic() - start) * 1000, 1),
        }


def valid_tunnel_name(name: str) -> bool:
    return bool(TUNNEL_NAME_RE.fullmatch(name))
