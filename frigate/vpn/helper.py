"""Privileged VPN helper.

Frigate's services run as an unprivileged user, which cannot create network
interfaces or change the firewall.  This small root service does exactly
that and nothing else: it brings tunnels up and down, and reports their
status, on request from the Frigate process over a Unix socket.

Trust boundary
--------------
* The socket lives in a root-owned directory and is only accessible to the
  ``frigate`` group; every connection's peer credentials are checked as well.
* Requests name a tunnel; they never carry configuration.  The helper reads
  the tunnel from ``/config/vpn/tunnels.json`` itself and re-validates it with
  the same strict model the API uses, so a compromised unprivileged process
  can at most bring up a tunnel the model accepts: no hook commands, no
  full-tunnel routes, and always behind the outbound-only firewall.
* The state file is opened without following symlinks and must be a small
  regular file, so it cannot be used to make root read anything else.
* Error replies carry only the helper's own messages, never file contents.
"""

from __future__ import annotations

import json
import logging
import os
import pwd
import socket
import socketserver
import struct
import threading
from pathlib import Path
from typing import Any

from frigate.vpn.manager import TunnelNotFound, VpnError
from frigate.vpn.models import (
    TUNNEL_NAME_RE,
    VpnMessage,
    VpnValidationError,
    message_details,
)

logger = logging.getLogger(__name__)

SOCKET_DIR = Path("/run/frigate-vpn")
SOCKET_PATH = SOCKET_DIR / "helper.sock"
RUNTIME_USER = "frigate"
_MAX_REQUEST = 4096
_TIMEOUT = 60.0  # bring-up runs several commands with a 15s timeout each
_OPS = {"capabilities", "up", "down", "status", "autostart"}


class HelperUnavailable(VpnError):
    pass


# ------------------------------------------------------------------- server


def _peer_uid(sock: socket.socket) -> int:
    creds = sock.getsockopt(
        socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")
    )
    _pid, uid, _gid = struct.unpack("3i", creds)
    return int(uid)


def _runtime_ids() -> tuple[int, int]:
    """uid/gid of the runtime user (PUID/PGID remapping is applied by
    init-usermod before services start, so look it up rather than assume)."""
    try:
        pw = pwd.getpwnam(RUNTIME_USER)
        return pw.pw_uid, pw.pw_gid
    except KeyError:
        return -1, 0  # no runtime user: only root may connect


def handle_request(manager: Any, request: Any) -> dict:
    """Dispatch one decoded request.  Pure function for testability."""
    if not isinstance(request, dict) or request.get("op") not in _OPS:
        return {"ok": False, "kind": "validation", "error": "unknown operation"}
    op = request["op"]
    name = request.get("name")
    if op in ("up", "down", "status"):
        if not isinstance(name, str) or not TUNNEL_NAME_RE.fullmatch(name):
            return {"ok": False, "kind": "validation", "error": "invalid name"}
    try:
        if op == "capabilities":
            result: Any = manager.capabilities()
        elif op == "up":
            result = manager.up(name)
        elif op == "down":
            result = manager.down(name)
        elif op == "status":
            result = manager.status(name)
        else:
            manager.start_autostart()
            result = None
    except TunnelNotFound:
        return {"ok": False, "kind": "not_found", "error": f"no tunnel '{name}'"}
    except VpnValidationError as e:
        return {
            "ok": False,
            "kind": "validation",
            "error": str(e),
            "details": message_details(e.args[0] if e.args else None),
        }
    except VpnError as e:
        return {
            "ok": False,
            "kind": "vpn",
            "error": str(e),
            "details": message_details(e.args[0] if e.args else None),
        }
    except Exception:
        logger.exception("VPN helper request failed")
        return {"ok": False, "kind": "vpn", "error": "internal error in VPN helper"}
    return {"ok": True, "result": result}


class _Handler(socketserver.StreamRequestHandler):
    timeout = 10

    def handle(self) -> None:
        server: _Server = self.server  # type: ignore[assignment]
        uid = _peer_uid(self.connection)
        if uid not in server.allowed_uids:
            logger.warning(f"VPN helper: rejected connection from uid {uid}")
            return
        line = self.rfile.readline(_MAX_REQUEST + 1)
        if len(line) > _MAX_REQUEST:
            reply = {"ok": False, "kind": "validation", "error": "request too large"}
        else:
            try:
                request = json.loads(line)
            except ValueError:
                request = None
            reply = handle_request(server.manager, request)
        self.wfile.write(json.dumps(reply).encode() + b"\n")


class _Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True

    def __init__(self, path: str, manager: Any, allowed_uids: set[int]) -> None:
        self.manager = manager
        self.allowed_uids = allowed_uids
        super().__init__(path, _Handler)


def serve(
    manager: Any,
    socket_path: Path = SOCKET_PATH,
    group_gid: int | None = None,
    allowed_uids: set[int] | None = None,
    ready: threading.Event | None = None,
) -> _Server:
    """Create the socket and return the server (call ``serve_forever``)."""
    uid, gid = _runtime_ids() if group_gid is None else (-1, group_gid)
    sock_dir = socket_path.parent
    sock_dir.mkdir(mode=0o750, parents=True, exist_ok=True)
    if os.geteuid() == 0:
        os.chown(sock_dir, 0, gid)
    os.chmod(sock_dir, 0o750)
    try:
        socket_path.unlink()
    except FileNotFoundError:
        pass
    old_umask = os.umask(0o117)
    try:
        server = _Server(str(socket_path), manager, allowed_uids or {0, uid})
    finally:
        os.umask(old_umask)
    if os.geteuid() == 0:
        os.chown(socket_path, 0, gid)
    os.chmod(socket_path, 0o660)
    if ready:
        ready.set()
    return server


def main() -> None:
    from frigate.vpn.manager import VpnManager

    logging.basicConfig(
        level=logging.INFO, format="[%(levelname)s] vpn-helper: %(message)s"
    )
    if os.geteuid() != 0:
        logger.info("not running as root; VPN tunnels are unavailable")
        return
    manager = VpnManager()
    logger.info(f"firewall for the tunnels: {manager.describe_firewall()}")
    server = serve(manager)
    logger.info(f"listening on {SOCKET_PATH}")
    # Tunnels flagged autostart come up as soon as the helper does, before
    # Frigate (and its camera connections) start.
    threading.Thread(target=manager.start_autostart, daemon=True).start()
    server.serve_forever()


# ------------------------------------------------------------------- client


class HelperClient:
    """Runtime operations (up/down/status) delegated to the root helper."""

    def __init__(self, socket_path: Path = SOCKET_PATH) -> None:
        self.socket_path = Path(socket_path)

    def available(self) -> bool:
        return self.socket_path.exists()

    def call(self, op: str, name: str | None = None) -> Any:
        request = {"op": op} if name is None else {"op": op, "name": name}
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(_TIMEOUT)
                s.connect(str(self.socket_path))
                s.sendall(json.dumps(request).encode() + b"\n")
                buf = b""
                while not buf.endswith(b"\n"):
                    chunk = s.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
        except OSError as e:
            raise HelperUnavailable(f"VPN helper is not reachable: {e}") from e
        try:
            reply = json.loads(buf)
        except ValueError as e:
            raise VpnError("VPN helper returned an invalid reply") from e
        if reply.get("ok"):
            return reply.get("result")
        kind, error = reply.get("kind"), reply.get("error", "VPN helper error")
        message = VpnMessage.from_details(str(error), reply.get("details"))
        if kind == "not_found":
            raise TunnelNotFound(name)
        if kind == "validation":
            raise VpnValidationError(message)
        raise VpnError(message)


if __name__ == "__main__":
    main()
