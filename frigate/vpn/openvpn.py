"""OpenVPN client tunnels: profile validation, rendering and process control.

Security model
--------------
An ``.ovpn`` profile is a list of OpenVPN options, and many options run
commands (``up``, ``route-up``, ``tls-verify``, ``plugin`` ...), read or write
arbitrary files (``log``, ``status``, ``writepid``, ``config``, ``ca /path``)
or open control sockets (``management``).  OpenVPN runs as root here, so the
profile is never handed to OpenVPN as-is.  Instead it is parsed against an
allowlist and re-rendered from the parsed tokens:

* Directives that only affect the connection (``remote``, ``proto``,
  ``cipher`` ...) are kept, with every argument checked against a strict
  character set.
* Certificates and keys are accepted only as inline ``<ca>``/``<cert>``/...
  blocks, never as file paths.
* Script hooks, routing and DNS directives are dropped with a warning: only
  the camera subnets listed on the tunnel are routed, and pushed routes are
  ignored (``--route-nopull``).
* Anything else is rejected, so an import either works as shown or fails
  with a clear reason.

The rendered config (which contains the client key and the password) is
passed to OpenVPN on stdin, never on the command line or in a file.  The
runtime directory holding the management socket, pid file and log is
root-only.
"""

from __future__ import annotations

import ipaddress
import logging
import os
import re
import shlex
import signal
import socket
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from frigate.vpn.models import (
    _HOSTNAME_RE,
    INTERFACE_PREFIX,
    INVALID_NAME,
    TUNNEL_NAME_RE,
    CodedError,
    VpnMessage,
    VpnValidationError,
    _validate_network,
    msg,
)

logger = logging.getLogger(__name__)

MAX_PROFILE_BYTES = 65_536
RUNTIME_DIR = Path("/run/frigate-vpn/openvpn")

# Safe characters for directive arguments (cipher lists, hostnames, numbers,
# x509 names).  Quotes, backslashes and newlines are never accepted.
_ARG_RE = re.compile(r"^[A-Za-z0-9 ._:/+@=,*-]{1,256}$")
_BLOCK_LINE_RE = re.compile(r"^[\x20-\x7e]*$")
_CREDENTIAL_RE = re.compile(r"^[^\x00-\x1f\x7f]{1,256}$")

# directive -> (min args, max args)
_ALLOWED: dict[str, tuple[int, int]] = {
    "client": (0, 0),
    "tls-client": (0, 0),
    "pull": (0, 0),
    "nobind": (0, 0),
    "persist-key": (0, 0),
    "persist-tun": (0, 0),
    "float": (0, 0),
    "remote": (1, 3),
    "remote-random": (0, 0),
    "proto": (1, 1),
    "port": (1, 1),
    "rport": (1, 1),
    "lport": (1, 1),
    "resolv-retry": (1, 1),
    "connect-retry": (1, 2),
    "connect-retry-max": (1, 1),
    "connect-timeout": (1, 1),
    "server-poll-timeout": (1, 1),
    "remote-cert-tls": (1, 1),
    "remote-cert-eku": (1, 1),
    "remote-cert-ku": (1, 8),
    "verify-x509-name": (1, 2),
    "ns-cert-type": (1, 1),
    "cipher": (1, 1),
    "data-ciphers": (1, 1),
    "data-ciphers-fallback": (1, 1),
    "ncp-ciphers": (1, 1),
    "auth": (1, 1),
    "tls-version-min": (1, 2),
    "tls-version-max": (1, 1),
    "tls-cipher": (1, 1),
    "tls-ciphersuites": (1, 1),
    "tls-groups": (1, 1),
    "tls-cert-profile": (1, 1),
    "ecdh-curve": (1, 1),
    "key-direction": (1, 1),
    "reneg-sec": (1, 2),
    "hand-window": (1, 1),
    "tran-window": (1, 1),
    "keepalive": (2, 2),
    "ping": (1, 1),
    "ping-restart": (1, 1),
    "tun-mtu": (1, 1),
    "mssfix": (0, 2),
    "fragment": (1, 2),
    "sndbuf": (1, 1),
    "rcvbuf": (1, 1),
    "txqueuelen": (1, 1),
    "comp-lzo": (0, 1),
    "compress": (0, 1),
    "allow-compression": (1, 1),
    "explicit-exit-notify": (0, 1),
    "topology": (1, 1),
    "verb": (1, 1),
    "mute": (1, 1),
    "mute-replay-warnings": (0, 0),
    "auth-user-pass": (0, 1),
}

# Dropped with a warning.  Safe to drop because none of them is emitted.
_SCRIPT_DIRECTIVES = {
    "up",
    "down",
    "route-up",
    "route-pre-down",
    "ipchange",
    "tls-verify",
    "learn-address",
    "client-connect",
    "client-disconnect",
    "auth-user-pass-verify",
    "script-security",
    "up-restart",
    "up-delay",
    "down-pre",
}
_ROUTING_DIRECTIVES = {
    "route",
    "route-ipv6",
    "redirect-gateway",
    "redirect-private",
    "route-gateway",
    "route-metric",
    "route-delay",
    "route-method",
    "route-nopull",
    "block-ipv6",
}
_IGNORED_DIRECTIVES = {
    "dev",
    "dev-type",
    "dev-node",
    "dhcp-option",
    "block-outside-dns",
    "register-dns",
    "setenv",
    "setenv-safe",
    "ip-win32",
    "win-sys",
    "tap-sleep",
    "auth-nocache",
    "auth-retry",
    "user",
    "group",
    "pull-filter",
    "push-peer-info",
    "ignore-unknown-option",
    "tun-ipv6",
    "persist-remote-ip",
    "persist-local-ip",
    "machine-readable-output",
    "service",
}
# Directives that would read a file from disk: only inline blocks allowed.
_FILE_DIRECTIVES = {
    "ca",
    "cert",
    "key",
    "tls-auth",
    "tls-crypt",
    "tls-crypt-v2",
    "pkcs12",
    "extra-certs",
    "crl-verify",
    "dh",
}
_INLINE_BLOCKS = {
    "ca",
    "cert",
    "key",
    "tls-auth",
    "tls-crypt",
    "tls-crypt-v2",
    "pkcs12",
    "extra-certs",
    "crl-verify",
}
_PROTOS = {"udp", "tcp", "tcp-client", "udp4", "udp6", "tcp4", "tcp6"}
_PROTOS |= {p + "-client" for p in ("tcp4", "tcp6")}


def TAP_UNSUPPORTED() -> VpnMessage:
    return msg(
        "ovpn_tap_unsupported",
        "Only routed (tun) profiles are supported, not bridged (tap)",
    )


def _check_port(value: str, what: str) -> None:
    if not value.isdigit() or not 1 <= int(value) <= 65535:
        raise VpnValidationError(
            msg("ovpn_port", "{option} must be a port number (1-65535)", option=what)
        )


def _check_host(value: str) -> None:
    try:
        ipaddress.ip_address(value)
        return
    except ValueError:
        pass
    if not _HOSTNAME_RE.fullmatch(value):
        raise VpnValidationError(
            msg("ovpn_remote_host", "Invalid remote host '{host}'", host=value)
        )


@dataclass
class OpenVpnProfile:
    """Result of parsing a profile."""

    directives: list[list[str]]
    blocks: dict[str, str]
    remotes: list[str]
    routes: list[str]
    needs_credentials: bool
    warnings: list[VpnMessage]

    def render(self) -> str:
        """Canonical, sanitised profile text (no credentials)."""
        out: list[str] = []
        for tokens in self.directives:
            out.append(" ".join(f'"{t}"' if (" " in t or not t) else t for t in tokens))
        for tag, body in self.blocks.items():
            out.append(f"<{tag}>")
            out.append(body)
            out.append(f"</{tag}>")
        return "\n".join(out) + "\n"


def parse_ovpn_profile(text: str) -> OpenVpnProfile:
    """Parse and sanitise an OpenVPN client profile.

    Raises :class:`VpnValidationError` for anything that cannot be used
    safely or would not behave as the user expects.
    """
    if len(text.encode("utf-8", "replace")) > MAX_PROFILE_BYTES:
        raise VpnValidationError(
            msg("ovpn_too_large", "Profile is too large (64 KB max)")
        )

    directives: list[list[str]] = []
    blocks: dict[str, str] = {}
    remotes: list[str] = []
    routes: list[str] = []
    warnings: list[VpnMessage] = []
    needs_credentials = False
    dropped: dict[str, list[str]] = {"script": [], "routing": [], "ignored": []}
    default_port = "1194"
    default_proto = "udp"
    seen: set[str] = set()

    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    i = 0
    while i < len(lines):
        lineno = i + 1
        raw = lines[i].strip()
        i += 1
        if not raw or raw[0] in "#;":
            continue

        block = re.fullmatch(r"<([a-z0-9-]+)>", raw)
        if block:
            tag = block.group(1)
            if tag == "connection":
                raise VpnValidationError(
                    msg(
                        "ovpn_connection_block",
                        "<connection> blocks are not supported; use one or more "
                        "'remote' lines instead",
                    )
                )
            if tag == "auth-user-pass":
                raise VpnValidationError(
                    msg(
                        "ovpn_inline_credentials",
                        "Remove the <auth-user-pass> block and enter the username "
                        "and password in the form instead",
                    )
                )
            if tag not in _INLINE_BLOCKS:
                raise VpnValidationError(
                    msg(
                        "ovpn_unsupported_block",
                        "Line {line}: unsupported block <{tag}>",
                        line=lineno,
                        tag=tag,
                    )
                )
            if tag in blocks:
                raise VpnValidationError(
                    msg(
                        "ovpn_duplicate_block",
                        "Line {line}: duplicate <{tag}> block",
                        line=lineno,
                        tag=tag,
                    )
                )
            body: list[str] = []
            while True:
                if i >= len(lines):
                    raise VpnValidationError(
                        msg(
                            "ovpn_block_not_closed",
                            "<{tag}> block is not closed",
                            tag=tag,
                        )
                    )
                content = lines[i].strip()
                i += 1
                if content == f"</{tag}>":
                    break
                if content.startswith("<") or not _BLOCK_LINE_RE.fullmatch(content):
                    raise VpnValidationError(
                        msg(
                            "ovpn_block_content",
                            "Line {line}: unexpected content in <{tag}> block",
                            line=i,
                            tag=tag,
                        )
                    )
                body.append(content)
            if not any(body):
                raise VpnValidationError(
                    msg("ovpn_block_empty", "<{tag}> block is empty", tag=tag)
                )
            blocks[tag] = "\n".join(body)
            continue
        if raw.startswith("<"):
            raise VpnValidationError(
                msg(
                    "ovpn_unexpected",
                    "Line {line}: unexpected '{snippet}'",
                    line=lineno,
                    snippet=raw[:40],
                )
            )

        try:
            tokens = shlex.split(raw, comments=False, posix=True)
        except ValueError as e:
            raise VpnValidationError(
                msg("ovpn_syntax", "Line {line}: {detail}", line=lineno, detail=str(e))
            ) from e
        if not tokens:
            continue
        # A leading "--" is allowed in config files too.
        name = tokens[0].lower().removeprefix("--")
        args = tokens[1:]
        # Inline comments are not part of the option.
        for j, arg in enumerate(args):
            if arg.startswith(("#", ";")):
                args = args[:j]
                break

        if name in _SCRIPT_DIRECTIVES:
            dropped["script"].append(name)
            continue
        if name in _ROUTING_DIRECTIVES:
            if name == "route" and args:
                try:
                    net = ipaddress.ip_network(
                        f"{args[0]}/{args[1] if len(args) > 1 else '32'}",
                        strict=False,
                    )
                    routes.append(_validate_network(str(net)))
                except (ValueError, VpnValidationError):
                    pass
            dropped["routing"].append(name)
            continue
        if name in _IGNORED_DIRECTIVES:
            if name == "dev" and args and not args[0].startswith("tun"):
                raise VpnValidationError(TAP_UNSUPPORTED())
            if name == "dev-type" and args and args[0] != "tun":
                raise VpnValidationError(TAP_UNSUPPORTED())
            if name not in ("dev", "dev-type"):  # always tun: nothing to say
                dropped["ignored"].append(name)
            continue
        if name in _FILE_DIRECTIVES:
            if name == "dh" and args == ["none"]:
                continue
            if name in ("tls-auth", "tls-crypt") and args and args[0] == "[inline]":
                if name == "tls-auth" and len(args) > 1:
                    directives.append(["key-direction", args[1]])
                continue
            raise VpnValidationError(
                msg(
                    "ovpn_file_reference",
                    "Line {line}: '{option}' refers to a file. Export the profile "
                    "with certificates and keys embedded (an inline <{option}> block)",
                    line=lineno,
                    option=name,
                )
            )
        if name == "secret":
            raise VpnValidationError(
                msg(
                    "ovpn_static_key",
                    "Static-key profiles ('secret') are not supported; use a "
                    "certificate-based client profile",
                )
            )
        if name not in _ALLOWED:
            raise VpnValidationError(
                msg(
                    "ovpn_unsupported_option",
                    "Line {line}: unsupported option '{option}'",
                    line=lineno,
                    option=name,
                )
            )

        lo, hi = _ALLOWED[name]
        if not lo <= len(args) <= hi:
            raise VpnValidationError(
                msg(
                    "ovpn_arg_count",
                    "Line {line}: wrong number of arguments for '{option}'",
                    line=lineno,
                    option=name,
                )
            )
        for arg in args:
            if not _ARG_RE.fullmatch(arg):
                raise VpnValidationError(
                    msg(
                        "ovpn_invalid_value",
                        "Line {line}: invalid value for '{option}'",
                        line=lineno,
                        option=name,
                    )
                )

        if name == "auth-user-pass":
            # Any file argument is dropped: credentials come from the form
            # and are appended inline by OpenVpnTunnel.render_config.
            needs_credentials = True
            if ["auth-user-pass"] not in directives:
                directives.append(["auth-user-pass"])
            continue
        if name == "remote":
            _check_host(args[0])
            if len(args) > 1:
                _check_port(args[1], "remote port")
            if len(args) > 2 and args[2].lower() not in _PROTOS:
                raise VpnValidationError(
                    msg(
                        "ovpn_unknown_protocol",
                        "Line {line}: unknown protocol",
                        line=lineno,
                    )
                )
            remotes.append(" ".join(args))
        elif name in ("port", "rport"):
            _check_port(args[0], name)
            default_port = args[0]
        elif name == "lport":
            _check_port(args[0], name)
        elif name == "proto":
            if args[0].lower() not in _PROTOS:
                raise VpnValidationError(
                    msg(
                        "ovpn_unknown_protocol",
                        "Line {line}: unknown protocol",
                        line=lineno,
                    )
                )
            default_proto = args[0].lower()
        elif name in ("client", "tls-client", "pull"):
            continue  # always forced on the command line
        elif name in seen and name not in ("remote",):
            # Last one wins in OpenVPN; keep the canonical output simple.
            directives = [d for d in directives if d[0] != name]
        seen.add(name)
        directives.append([name, *args])

    if not remotes:
        raise VpnValidationError(
            msg("ovpn_no_remote", "Profile has no 'remote' server")
        )
    if "ca" not in blocks and "pkcs12" not in blocks:
        raise VpnValidationError(
            msg("ovpn_no_ca", "Profile has no CA certificate (an inline <ca> block)")
        )
    if "pkcs12" not in blocks and ("cert" in blocks) != ("key" in blocks):
        raise VpnValidationError(
            msg(
                "ovpn_cert_without_key",
                "Profile has a client certificate without its key",
            )
        )
    if "cert" not in blocks and "pkcs12" not in blocks and not needs_credentials:
        raise VpnValidationError(
            msg(
                "ovpn_no_identity",
                "Profile has neither a client certificate nor 'auth-user-pass'",
            )
        )

    if dropped["script"]:
        warnings.append(
            msg(
                "ovpn_ignored_scripts",
                "Ignored script hooks ({options}): scripts are never run by Argus",
                options=", ".join(sorted(set(dropped["script"]))),
            )
        )
    if dropped["routing"]:
        warnings.append(
            msg(
                "ovpn_ignored_routing",
                "Ignored routing options ({options}): only the camera subnets "
                "listed on the tunnel are routed",
                options=", ".join(sorted(set(dropped["routing"]))),
            )
        )
    if dropped["ignored"]:
        warnings.append(
            msg(
                "ovpn_ignored_options",
                "Ignored options not used by Argus: {options}",
                options=", ".join(sorted(set(dropped["ignored"]))),
            )
        )

    def fmt(remote: str) -> str:
        parts = remote.split()
        port = parts[1] if len(parts) > 1 else default_port
        proto = parts[2] if len(parts) > 2 else default_proto
        host = f"[{parts[0]}]" if ":" in parts[0] else parts[0]
        return f"{host}:{port}/{proto.removesuffix('-client')}"

    return OpenVpnProfile(
        directives=directives,
        blocks=blocks,
        remotes=[fmt(r) for r in remotes],
        routes=list(dict.fromkeys(routes)),
        needs_credentials=needs_credentials,
        warnings=warnings,
    )


class OpenVpnTunnel(BaseModel):
    """A stored OpenVPN tunnel.  Holds secrets — never return to clients."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["openvpn"] = "openvpn"
    name: str
    profile: str = Field(max_length=MAX_PROFILE_BYTES)
    username: Optional[str] = None
    password: Optional[str] = None
    allowed_ips: list[str] = Field(min_length=1)
    autostart: bool = False

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not TUNNEL_NAME_RE.fullmatch(v):
            raise VpnValidationError(INVALID_NAME())
        return v

    @field_validator("profile")
    @classmethod
    def _profile(cls, v: str) -> str:
        # Re-validated on every load, so a tampered state file can never
        # smuggle a directive past the allowlist.
        return parse_ovpn_profile(v).render()

    @field_validator("username", "password")
    @classmethod
    def _credential(cls, v: Optional[str]) -> Optional[str]:
        if v is None or v == "":
            return None
        if not _CREDENTIAL_RE.fullmatch(v):
            raise VpnValidationError(
                msg(
                    "ovpn_credential_format",
                    "Username and password must be 1-256 characters without line breaks",
                )
            )
        return v

    @field_validator("allowed_ips")
    @classmethod
    def _allowed(cls, v: list[str]) -> list[str]:
        nets = [_validate_network(n) for n in v]
        if len(set(nets)) != len(nets):
            raise VpnValidationError(
                msg("duplicate_subnets", "The camera subnets contain duplicates")
            )
        return nets

    @model_validator(mode="after")
    def _credentials_present(self) -> "OpenVpnTunnel":
        if self.parsed.needs_credentials and not (self.username and self.password):
            raise VpnValidationError(
                msg(
                    "ovpn_credentials_required",
                    "This profile signs in with a username and password; enter both",
                )
            )
        if self.password and not self.username:
            raise VpnValidationError(
                msg("ovpn_password_needs_username", "A password needs a username")
            )
        return self

    @property
    def parsed(self) -> OpenVpnProfile:
        return parse_ovpn_profile(self.profile)

    @property
    def interface(self) -> str:
        return f"{INTERFACE_PREFIX}{self.name}"

    def render_config(self) -> str:
        """Config passed to OpenVPN on stdin (contains secrets)."""
        text = "".join(
            line + "\n"
            for line in self.profile.splitlines()
            if line != "auth-user-pass"
        )
        if self.username:
            text += (
                "auth-user-pass\n<auth-user-pass>\n"
                f"{self.username}\n{self.password or ''}\n</auth-user-pass>\n"
            )
        return text

    def redacted(self) -> dict:
        parsed = self.parsed
        return {
            "type": "openvpn",
            "name": self.name,
            "interface": self.interface,
            "allowed_ips": self.allowed_ips,
            "autostart": self.autostart,
            "endpoint": parsed.remotes[0],
            "remotes": parsed.remotes,
            "username": self.username,
            "has_password": bool(self.password),
            "needs_credentials": parsed.needs_credentials,
            "has_client_certificate": "cert" in parsed.blocks
            or "pkcs12" in parsed.blocks,
        }


# ------------------------------------------------------------------ runtime


def openvpn_args(tunnel: OpenVpnTunnel, runtime_dir: Path) -> list[str]:
    """Command line for a tunnel.  Options after ``--config`` override the
    profile, so these always win."""
    sock, pid, _log = runtime_paths(runtime_dir, tunnel.name)
    args = [
        "openvpn",
        "--config",
        "/dev/stdin",
        "--dev",
        tunnel.interface,
        "--dev-type",
        "tun",
        "--client",
        "--route-nopull",
        "--script-security",
        "1",
        "--auth-retry",
        "none",
        "--persist-tun",
        "--management",
        str(sock),
        "unix",
        "--writepid",
        str(pid),
    ]
    for net in tunnel.allowed_ips:
        n = ipaddress.ip_network(net)
        if n.version == 4:
            args += ["--route", str(n.network_address), str(n.netmask)]
        else:
            args += ["--route-ipv6", str(n)]
    return args


def runtime_paths(runtime_dir: Path, name: str) -> tuple[Path, Path, Path]:
    return (
        runtime_dir / f"{name}.sock",
        runtime_dir / f"{name}.pid",
        runtime_dir / f"{name}.log",
    )


_LOG_ERRORS = (
    ("AUTH_FAILED", "Authentication failed: check the username and password"),
    ("Options error", None),
    ("VERIFY ERROR", None),
    ("TLS Error", None),
    ("Cannot resolve host address", None),
    ("RESOLVE: Cannot resolve", None),
    ("Exiting due to fatal error", None),
    ("ERROR:", None),
)


def summarise_log(text: str) -> VpnMessage:
    """Pick the most useful line from an OpenVPN log for an error message."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    for needle, friendly in _LOG_ERRORS:
        for line in reversed(lines):
            if needle in line:
                if friendly:
                    return msg("ovpn_auth_failed", friendly)
                # Drop the timestamp prefix.
                detail = re.sub(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d ", "", line)
                return msg("ovpn_log", "{detail}", detail=detail[:300])
    if lines:
        return msg("ovpn_log", "{detail}", detail=lines[-1][:300])
    return msg("ovpn_exited", "OpenVPN exited")


class OpenVpnRuntime:
    """Starts, stops and inspects ``openvpn`` client processes."""

    def __init__(
        self,
        runtime_dir: Path = RUNTIME_DIR,
        popen: Callable[..., subprocess.Popen] = subprocess.Popen,
        connect_timeout: float = 20.0,
    ) -> None:
        self.runtime_dir = Path(runtime_dir)
        self._popen = popen
        self.connect_timeout = connect_timeout
        self._procs: dict[str, subprocess.Popen] = {}

    def _ensure_dir(self) -> None:
        self.runtime_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.runtime_dir, 0o700)

    # -- process ------------------------------------------------------------

    def pid(self, name: str, iface: str) -> Optional[int]:
        """PID of the running OpenVPN for this tunnel, verified via
        /proc so a recycled PID is never signalled."""
        _sock, pidfile, _log = runtime_paths(self.runtime_dir, name)
        try:
            pid = int(pidfile.read_text().strip())
            cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
        except (OSError, ValueError):
            return None
        if not cmdline or not cmdline[0].endswith(b"openvpn"):
            return None
        if iface.encode() not in cmdline:
            return None
        proc = self._procs.get(name)
        if proc is not None and proc.poll() is not None:
            return None
        return pid

    def start(self, tunnel: OpenVpnTunnel) -> None:
        self._ensure_dir()
        sock, pidfile, logfile = runtime_paths(self.runtime_dir, tunnel.name)
        for p in (sock, pidfile):
            p.unlink(missing_ok=True)
        fd = os.open(logfile, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            proc = self._popen(
                openvpn_args(tunnel, self.runtime_dir),
                stdin=subprocess.PIPE,
                stdout=fd,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                close_fds=True,
            )
        finally:
            os.close(fd)
        self._procs[tunnel.name] = proc
        try:
            assert proc.stdin is not None
            proc.stdin.write(tunnel.render_config().encode())
            proc.stdin.close()
        except (OSError, ValueError):
            pass  # exited early; reported by wait_connected

    def wait_connected(self, tunnel: OpenVpnTunnel) -> None:
        """Wait until connected, the process exits, or the timeout passes.

        Raises with the reason if OpenVPN exits.  A tunnel still trying
        after the timeout is left running (like WireGuard waiting for a
        handshake) and reported as connecting.
        """
        deadline = time.monotonic() + self.connect_timeout
        proc = self._procs.get(tunnel.name)
        while time.monotonic() < deadline:
            if proc is not None and proc.poll() is not None:
                raise OpenVpnExited(self.log_summary(tunnel.name))
            state = self.management(tunnel.name, "state")
            if state and ",CONNECTED," in state:
                return
            time.sleep(0.25)

    def stop(self, name: str, iface: str) -> None:
        pid = self.pid(name, iface)
        if pid is not None:
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pid = None
        proc = self._procs.pop(name, None)
        if pid is not None:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and Path(f"/proc/{pid}").exists():
                if proc is not None and proc.poll() is not None:
                    break
                time.sleep(0.1)
            else:
                if Path(f"/proc/{pid}").exists():
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
        if proc is not None:
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
        sock, pidfile, _log = runtime_paths(self.runtime_dir, name)
        for p in (sock, pidfile):
            p.unlink(missing_ok=True)

    def log_summary(self, name: str) -> VpnMessage:
        _sock, _pid, logfile = runtime_paths(self.runtime_dir, name)
        try:
            with open(logfile, "rb") as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell() - 16_384))
                text = f.read().decode("utf-8", "replace")
        except OSError:
            return msg("ovpn_exited", "OpenVPN exited")
        return summarise_log(text)

    # -- management interface ----------------------------------------------

    def management(self, name: str, command: str) -> Optional[str]:
        """Send one command to the management socket; ``None`` if down."""
        sock_path, _pid, _log = runtime_paths(self.runtime_dir, name)
        if not sock_path.exists():
            return None
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(2)
                s.connect(str(sock_path))
                buf = b""
                # Greeting line first.
                while b"\n" not in buf:
                    chunk = s.recv(4096)
                    if not chunk:
                        return None
                    buf += chunk
                buf = b""
                s.sendall(command.encode() + b"\n")
                while not buf.endswith(b"END\r\n"):
                    chunk = s.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
                    if buf.startswith((b"SUCCESS", b"ERROR")) and buf.endswith(b"\r\n"):
                        break
                try:
                    s.sendall(b"quit\n")
                except OSError:
                    pass
        except OSError:
            return None
        # Drop asynchronous notifications (">LOG:...", ">STATE:...").
        return "\n".join(
            ln
            for ln in buf.decode("utf-8", "replace").splitlines()
            if not ln.startswith(">")
        )

    def status(self, name: str, iface: str) -> dict:
        result: dict = {
            "up": False,
            "connected": False,
            "latest_handshake": None,
            "rx_bytes": 0,
            "tx_bytes": 0,
            "state": None,
            "tunnel_address": None,
        }
        if self.pid(name, iface) is None:
            return result
        result["up"] = True
        state = self.management(name, "state")
        for line in (state or "").splitlines():
            cols = line.split(",")
            if len(cols) >= 2 and cols[0].isdigit():
                result["state"] = cols[1]
                if cols[1] == "CONNECTED":
                    result["connected"] = True
                    result["latest_handshake"] = int(cols[0])
                    if len(cols) > 3 and cols[3]:
                        result["tunnel_address"] = cols[3]
                break
        stats = self.management(name, "status 2") or ""
        for line in stats.splitlines():
            key, _, value = line.partition(",")
            if key == "TCP/UDP read bytes" and value.isdigit():
                result["rx_bytes"] = int(value)
            elif key == "TCP/UDP write bytes" and value.isdigit():
                result["tx_bytes"] = int(value)
        return result


class OpenVpnExited(CodedError, RuntimeError):
    """OpenVPN stopped while connecting; message is the reason."""
