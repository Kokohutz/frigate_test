"""IPsec tunnels, with IKEv2 or IKEv1, by strongSwan.

* Each tunnel has a strongSwan process of its own.  It encrypts the packets itself
  (``kernel-libipsec``), as the kernels of many NAS devices have no IPsec, so it needs
  nothing but ``/dev/net/tun``, like OpenVPN.
* Frigate only ever calls the other side.  The process listens on ports that the system
  picks, so another VPN server on the same machine isn't in its way.
* All settings are fields with strict formats.  They are sent through the control socket
  (:mod:`frigate.vpn.vici`), so secrets are in no file besides Frigate's own.
"""

from __future__ import annotations

import contextlib
import ipaddress
import os
import re
import signal
import ssl
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Literal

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
from frigate.vpn.vici import Message, Vici, ViciError

RUNTIME_DIR = Path("/run/frigate-vpn-ipsec")
DAEMON = "charon-systemd"
SYSTEM_CERTIFICATES = Path("/etc/ssl/certs/ca-certificates.crt")

MAX_CERTIFICATE_BYTES = 64 * 1024

_SECRET_RE = re.compile(r"[^\x00-\x1f\x7f]{1,256}")
_ID_RE = re.compile(r"[A-Za-z0-9@._:*=, /+-]{1,128}")

# Diffie-Hellman groups by the numbers that routers show
DH_GROUPS = {
    2: "modp1024",
    5: "modp1536",
    14: "modp2048",
    15: "modp3072",
    16: "modp4096",
    19: "ecp256",
    20: "ecp384",
    21: "ecp521",
    31: "curve25519",
}
# the most common one comes first, as the first message already uses it
_USUAL_GROUPS = [14, 19, 20, 21, 31, 15, 16]
_USUAL_GROUPS_V1 = [14, 19, 20, 15, 16]
DhGroup = Literal[2, 5, 14, 15, 16, 19, 20, 21, 31]

_CIPHERS = "aes256-aes192-aes128"
_HASHES = "sha256-sha384-sha512-sha1"

_PLUGINS = (
    "random nonce x509 constraints pubkey pkcs1 pkcs8 pem openssl aes sha1 sha2 md5 "
    "hmac kdf gmp curve25519 xcbc cmac gcm drbg mgf1 kernel-libipsec kernel-netlink "
    "socket-default vici eap-identity eap-mschapv2 md4 xauth-generic"
)


def INVALID_SECRET() -> VpnMessage:
    return msg(
        "ipsec_secret_format",
        "Keys, usernames and passwords must be 1-256 characters without line breaks",
    )


class IpsecTunnel(BaseModel):
    """A stored IPsec tunnel.  Holds secrets — never return to clients."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["ipsec"] = "ipsec"
    name: str
    server: str = Field(description="Address of the router or VPN server")
    version: Literal["ikev2", "ikev1"] = "ikev2"
    sign_in: Literal["key", "user"] = Field(
        default="key",
        description="With a shared key, or as a user. A user signs in with a password, "
        "and with the shared key too for IKEv1, or the server's certificate for IKEv2",
    )
    shared_key: str | None = None
    username: str | None = None
    password: str | None = None
    ca_certificate: str | None = Field(
        default=None,
        max_length=MAX_CERTIFICATE_BYTES,
        description="Who has signed the server's certificate, if it isn't a public one",
    )
    local_id: str | None = None
    remote_id: str | None = None
    address: str | None = Field(
        default=None,
        description="This side's address and network, e.g. 192.168.5.10/24. The server "
        "gives one if it's empty",
    )
    allowed_ips: list[str] = Field(min_length=1)
    dh_group: DhGroup | None = Field(
        default=None, description="Only this Diffie-Hellman group, for older routers"
    )
    pfs: bool = Field(default=True, description="Perfect forward secrecy")
    aggressive: bool = Field(default=False, description="Aggressive mode of IKEv1")
    autostart: bool = False

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not TUNNEL_NAME_RE.fullmatch(v):
            raise VpnValidationError(INVALID_NAME())
        return v

    @field_validator("server")
    @classmethod
    def _server(cls, v: str) -> str:
        v = v.strip()
        try:
            return str(ipaddress.ip_address(v.strip("[]")))
        except ValueError:
            if _HOSTNAME_RE.fullmatch(v):
                return v
        raise VpnValidationError(
            msg("endpoint_host", "Invalid endpoint host '{host}'", host=v[:100])
        )

    @field_validator("shared_key", "username", "password")
    @classmethod
    def _secret(cls, v: str | None) -> str | None:
        if not v:
            return None
        if not _SECRET_RE.fullmatch(v):
            raise VpnValidationError(INVALID_SECRET())
        return v

    @field_validator("local_id", "remote_id")
    @classmethod
    def _identity(cls, v: str | None) -> str | None:
        v = (v or "").strip()
        if not v:
            return None
        if not _ID_RE.fullmatch(v):
            raise VpnValidationError(
                msg("ipsec_id_format", "'{value}' can't be an ID", value=v[:100])
            )
        return v

    @field_validator("ca_certificate")
    @classmethod
    def _certificate(cls, v: str | None) -> str | None:
        if not v or not v.strip():
            return None
        certificates = split_certificates(v)
        if not certificates:
            raise VpnValidationError(
                msg("ipsec_certificate", "That isn't a certificate in PEM format")
            )
        return "".join(certificates)

    @field_validator("address")
    @classmethod
    def _address(cls, v: str | None) -> str | None:
        if not v or not v.strip():
            return None
        try:
            return str(ipaddress.ip_interface(v.strip()))
        except ValueError as e:
            raise VpnValidationError(
                msg(
                    "invalid_address",
                    "'{value}' is not a valid interface address",
                    value=v[:100],
                )
            ) from e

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
    def _complete(self) -> IpsecTunnel:
        if self.needs_shared_key and not self.shared_key:
            raise VpnValidationError(
                msg("ipsec_key_required", "Enter the shared key of the VPN server")
            )
        if self.sign_in == "user" and not (self.username and self.password):
            raise VpnValidationError(
                msg("ipsec_user_required", "Enter the username and the password")
            )
        try:
            server = ipaddress.ip_address(self.server)
        except ValueError:
            return self
        if any(server in ipaddress.ip_network(net) for net in self.allowed_ips):
            # the encrypted packets would have to go through the tunnel, too
            raise VpnValidationError(
                msg(
                    "ipsec_server_in_subnet",
                    "The VPN server {server} can't be in one of the camera subnets",
                    server=self.server,
                )
            )
        return self

    @property
    def needs_shared_key(self) -> bool:
        return self.sign_in == "key" or self.version == "ikev1"

    @property
    def interface(self) -> str:
        """How it's called.  strongSwan picks the name of the real interface."""
        return f"{INTERFACE_PREFIX}{self.name}"

    def proposals(self) -> tuple[list[str], list[str]]:
        """What to offer for the connection itself, and for what goes through it."""
        if self.version == "ikev1":
            return self._proposals_v1()

        groups = [self.dh_group] if self.dh_group else _USUAL_GROUPS
        dh = "-".join(DH_GROUPS[group] for group in groups)
        prf = "prfsha256-prfsha384-prfsha512-prfsha1"
        esp = [f"{_CIPHERS}-{_HASHES}", "aes256gcm16-aes128gcm16"]
        with_dh = [f"{proposal}-{dh}" for proposal in esp]
        return (
            [f"{_CIPHERS}-{_HASHES}-{dh}", f"aes256gcm16-aes128gcm16-{prf}-{dh}"],
            # the two sides find out by themselves whether both of them have it
            [*with_dh, *esp] if self.pfs else esp,
        )

    def _proposals_v1(self) -> tuple[list[str], list[str]]:
        """IKEv1 needs each combination on its own, and all of them in one packet."""
        if self.dh_group:
            ciphers, hashes = _CIPHERS.split("-"), _HASHES.split("-")
        else:
            ciphers, hashes = ["aes256", "aes128"], ["sha256", "sha1", "sha512"]

        groups = [self.dh_group] if self.dh_group else _USUAL_GROUPS_V1
        combinations = [f"{cipher}-{hash}" for cipher in ciphers for hash in hashes]
        dh = f"-{DH_GROUPS[groups[0]]}" if self.pfs else ""
        return (
            [f"{c}-{DH_GROUPS[group]}" for group in groups for c in combinations],
            [f"{c}{dh}" for c in combinations],
        )

    def connection(self) -> Message:
        """What strongSwan has to know to connect, without the secrets."""
        ike, esp = self.proposals()
        by_key = "psk" if self.needs_shared_key else "pubkey"
        # who it expects there, which a certificate has to belong to
        remote_id = self.remote_id or ("%any" if by_key == "psk" else self.server)
        local: Message = {"auth": "psk" if self.needs_shared_key else "eap-mschapv2"}
        if self.local_id:
            local["id"] = self.local_id

        connection: Message = {
            "version": "2" if self.version == "ikev2" else "1",
            "remote_addrs": [self.server],
            "proposals": ike,
            # the server has to send packets that every NAT router lets through
            "encap": "yes",
            "mobike": "no",
            "keyingtries": "0",
            "dpd_delay": "30s",
            "aggressive": "yes" if self.aggressive else "no",
            "send_certreq": "yes",
            "local-1": local,
            "remote-1": {"auth": by_key, "id": remote_id},
        }

        if self.sign_in == "user" and self.version == "ikev1":
            connection["local-2"] = {"auth": "xauth", "xauth_id": self.username}
        elif self.sign_in == "user":
            local["eap_id"] = self.username
            local.setdefault("id", self.username)

        child: Message = {
            "remote_ts": self.allowed_ips,
            "esp_proposals": esp,
            "start_action": "none",
            "close_action": "start",
            "dpd_action": "restart",
        }

        if self.address:
            interface = ipaddress.ip_interface(self.address)
            # IKEv1 can't agree on less than what the other side expects
            child["local_ts"] = [
                str(interface.network if self.version == "ikev1" else interface.ip)
            ]
        else:
            versions = {ipaddress.ip_network(net).version for net in self.allowed_ips}
            connection["vips"] = ["::" if v == 6 else "0.0.0.0" for v in versions]

        # IKEv1 takes one subnet at a time
        if self.version == "ikev1" and len(self.allowed_ips) > 1:
            children = {
                f"{self.name}-{i}": {**child, "remote_ts": [net]}
                for i, net in enumerate(self.allowed_ips)
            }
        else:
            children = {self.name: child}

        connection["children"] = children
        return {self.name: connection}

    def redacted(self) -> dict:
        data = self.model_dump(exclude={"shared_key", "password", "ca_certificate"})
        data["interface"] = self.interface
        data["endpoint"] = self.server
        data["has_shared_key"] = bool(self.shared_key)
        data["has_password"] = bool(self.password)
        data["has_ca_certificate"] = bool(self.ca_certificate)
        return data


def split_certificates(text: str) -> list[str]:
    """Every certificate in PEM format, and nothing else."""
    found = re.findall(
        r"-----BEGIN CERTIFICATE-----[A-Za-z0-9+/=\s]+-----END CERTIFICATE-----", text
    )
    certificates = []

    for certificate in found:
        try:
            # it's written again, so that nothing but the certificate is in it
            certificates.append(
                ssl.DER_cert_to_PEM_cert(ssl.PEM_cert_to_DER_cert(certificate))
            )
        except ValueError:
            continue

    return certificates


# ------------------------------------------------------------------ runtime


def daemon_config(socket: Path, log: Path) -> str:
    """The settings of the process itself.  Nothing that a user enters is in here."""
    # secrets are never written at this level
    logging = f"filelog {{\n  log {{\n    path = {log}\n    default = 1\n    append = no\n    flush_line = yes\n    time_format = %s\n  }}\n}}"
    options = f"""
load = {_PLUGINS}
port = 0
port_nat_t = 0
routing_table = 0
install_virtual_ip = yes
retry_initiate_interval = 30s
retransmit_tries = 3
retransmit_timeout = 3.0
retransmit_base = 1.5
dns1 =
syslog {{
  daemon {{
    default = -1
  }}
}}
journal {{
  default = -1
}}
{logging}
plugins {{
  vici {{
    socket = unix://{socket}
  }}
}}
"""
    return f"charon-systemd {{{options}}}\n"


# what a line in the log means, the most telling one first
_LOG_ERRORS: list[tuple[str, Callable[[], VpnMessage]]] = [
    (
        r"no trusted (?:RSA|ECDSA|ED25519)? ?public key|constraint check failed"
        r"|no issuer certificate|certificate .* (?:expired|not valid)",
        lambda: msg(
            "ipsec_untrusted",
            "The certificate of the VPN server can't be trusted. Add the certificate of "
            "who has signed it, and check the server's name",
        ),
    ),
    (
        r"AUTHENTICATION_FAILED|AUTH_FAILED|EAP_FAILURE|XAuth authentication .* failed"
        r"|HASH_R.* (?:mismatch|failed)|invalid HASH|MAC mismatched|EAP method .* failed",
        lambda: msg(
            "ipsec_auth_failed",
            "The other side refused the sign-in. Check the shared key or the password, "
            "and the IDs",
        ),
    ),
    (
        r"NO_PROP(?:OSAL_CHOSEN)?\b|no (?:matching )?proposal|INVAL_KE.*unsupported",
        lambda: msg(
            "ipsec_no_proposal",
            "The two sides have no encryption in common. Set the Diffie-Hellman group "
            "that the other side uses, or a stronger one there",
        ),
    ),
    (
        r"TS_UNACCEPTABLE|INVAL_ID|no matching CHILD_SA|INVALID_ID",
        lambda: msg(
            "ipsec_wrong_subnets",
            "The other side doesn't know these subnets. The camera subnets and the own "
            "address have to be the same as in its settings",
        ),
    ),
    (
        r"unable to resolve|resolving .* failed",
        lambda: msg("ipsec_unknown_host", "The name of the VPN server isn't known"),
    ),
    (
        r"giving up after \d+ retransmits|establishing connection .* failed, peer not",
        lambda: msg(
            "ipsec_no_answer",
            "The VPN server doesn't answer. Check its address, and that it lets UDP "
            "ports 500 and 4500 in",
        ),
    ),
]


def summarise_log(text: str) -> VpnMessage | None:
    """Why it couldn't connect, in words that help."""
    # only what happened since the last try
    recent = text.rsplit("initiating ", 1)[-1] if "initiating " in text else text

    for pattern, message in _LOG_ERRORS:
        if re.search(pattern, recent, re.IGNORECASE):
            return message()

    return None


# it may work the next time without anybody changing anything
_MAY_PASS = {"ipsec_no_answer", "ipsec_unknown_host"}


class IpsecFailed(CodedError, RuntimeError):
    """It couldn't connect; the message says why."""


class IpsecRuntime:
    """Starts, stops and inspects strongSwan processes, one for each tunnel."""

    def __init__(
        self,
        runtime_dir: Path = RUNTIME_DIR,
        popen: Callable[..., subprocess.Popen] = subprocess.Popen,
        connect_timeout: float = 25.0,
        start_timeout: float = 10.0,
    ) -> None:
        self.runtime_dir = Path(runtime_dir)
        self._popen = popen
        self.connect_timeout = connect_timeout
        self.start_timeout = start_timeout
        self._processes: dict[str, subprocess.Popen] = {}

    def _path(self, name: str, kind: str) -> Path:
        return self.runtime_dir / f"{name}.{kind}"

    # -- process ------------------------------------------------------------

    def pid(self, name: str) -> int | None:
        """The process of this tunnel. It's checked, as numbers are used again."""
        try:
            pid = int(self._path(name, "pid").read_text())
            environment = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
            command = Path(f"/proc/{pid}/cmdline").read_bytes()
        except (OSError, ValueError):
            return None

        config = f"STRONGSWAN_CONF={self._path(name, 'conf')}".encode()
        process = self._processes.get(name)

        if (
            DAEMON.encode() not in command
            or config not in environment
            or (process is not None and process.poll() is not None)
        ):
            return None

        return pid

    def start(self, tunnel: IpsecTunnel) -> str:
        """Start the process, which doesn't connect yet, and tell the name of the
        interface that it has made, so that a firewall can be put in front of it."""
        self.runtime_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.runtime_dir, 0o700)
        name = tunnel.name
        socket, log = self._path(name, "sock"), self._path(name, "log")

        for path in (socket, log, self._path(name, "pid")):
            path.unlink(missing_ok=True)

        config = self._path(name, "conf")
        config.write_text(daemon_config(socket, log))
        process = self._popen(
            [DAEMON],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env={
                "PATH": os.environ.get("PATH", os.defpath),
                "STRONGSWAN_CONF": str(config),
            },
            start_new_session=True,
            close_fds=True,
        )
        self._processes[name] = process
        self._path(name, "pid").write_text(str(process.pid))
        deadline = time.monotonic() + self.start_timeout

        while time.monotonic() < deadline and process.poll() is None:
            interface = interface_of(process.pid)

            if interface and socket.exists():
                self._path(name, "interface").write_text(interface)
                return interface

            time.sleep(0.05)

        raise IpsecFailed(
            msg("ipsec_not_started", "strongSwan couldn't be started for this tunnel")
        )

    def interface(self, name: str) -> str | None:
        """The interface of the tunnel, also if its process has gone."""
        try:
            interface = self._path(name, "interface").read_text()
        except OSError:
            return None

        return interface if re.fullmatch(r"ipsec\d{1,5}", interface) else None

    def connect(self, tunnel: IpsecTunnel) -> None:
        """Hand over the settings, and wait until it's connected.

        Raises what's wrong if the other side refuses.  If it just doesn't answer yet,
        it goes on trying, like the other kinds of tunnels.
        """
        name = tunnel.name

        try:
            with self._vici(name) as vici:
                for secret in _secrets(tunnel):
                    vici.request("load-shared", secret)

                if not tunnel.needs_shared_key:
                    self._trust(vici, tunnel)

                vici.request("load-conn", tunnel.connection())

                for child in tunnel.connection()[name]["children"]:
                    # it says later how that went
                    vici.request("initiate", {"child": child, "timeout": "-1"})
        except (OSError, ViciError) as e:
            raise IpsecFailed(
                msg(
                    "ipsec_refused_settings",
                    "strongSwan didn't take the settings: {detail}",
                    detail=str(e)[:200],
                )
            ) from e

        deadline = time.monotonic() + self.connect_timeout

        while time.monotonic() < deadline:
            if self.status(name)["connected"]:
                return

            reason = self.log_summary(name)

            if self.pid(name) is None or (
                reason is not None and reason.code not in _MAY_PASS
            ):
                raise IpsecFailed(
                    reason or msg("ipsec_exited", "strongSwan stopped unexpectedly")
                )

            if reason is not None and reason.code == "ipsec_unknown_host":
                return

            time.sleep(0.25)

    def _trust(self, vici: Vici, tunnel: IpsecTunnel) -> None:
        text = tunnel.ca_certificate

        if text is None:
            with contextlib.suppress(OSError):
                text = SYSTEM_CERTIFICATES.read_text()

        for certificate in split_certificates(text or ""):
            # it doesn't take some that are of no use here
            with contextlib.suppress(ViciError):
                vici.request(
                    "load-cert", {"type": "X509", "flag": "CA", "data": certificate}
                )

    def stop(self, name: str) -> None:
        pid = self.pid(name)
        process = self._processes.pop(name, None)

        if pid is not None:
            # it says goodbye to the other side first
            for number, patience in ((signal.SIGTERM, 5.0), (signal.SIGKILL, 2.0)):
                with contextlib.suppress(ProcessLookupError):
                    os.kill(pid, number)

                if _has_ended(pid, process, patience):
                    break

        for kind in ("sock", "pid", "conf", "interface"):
            self._path(name, kind).unlink(missing_ok=True)

    # -- what's going on ----------------------------------------------------

    def _vici(self, name: str) -> Vici:
        return Vici(self._path(name, "sock"))

    def log_summary(self, name: str) -> VpnMessage | None:
        try:
            with open(self._path(name, "log"), "rb") as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell() - 16_384))
                return summarise_log(f.read().decode("utf-8", "replace"))
        except OSError:
            return None

    def status(self, name: str) -> dict:
        result: dict = {
            "up": False,
            "connected": False,
            "latest_handshake": None,
            "rx_bytes": 0,
            "tx_bytes": 0,
            "tunnel_address": None,
            "problem": None,
            "problem_details": {},
        }

        if self.pid(name) is None:
            return result

        result["up"] = True

        try:
            with self._vici(name) as vici:
                connections = vici.stream("list-sas", "list-sa")
        except (OSError, ViciError):
            return result

        now = time.time()

        for connection in connections:
            for ike in connection.values():
                for child in ike.get("child-sas", {}).values():
                    if child.get("state") != "INSTALLED":
                        continue

                    result["connected"] = True
                    result["rx_bytes"] += int(child.get("bytes-in", 0))
                    result["tx_bytes"] += int(child.get("bytes-out", 0))
                    since = now - int(ike.get("established", 0))
                    result["latest_handshake"] = int(since)
                    addresses = ike.get("local-vips")

                    if addresses:
                        result["tunnel_address"] = addresses[0]

        if not result["connected"]:
            problem = self.log_summary(name)

            if problem is not None:
                result["problem"] = str(problem)
                result["problem_details"] = {
                    "code": problem.code,
                    "params": problem.params,
                }

        return result


def interface_of(pid: int) -> str | None:
    """The TUN interface that a process has made."""
    with contextlib.suppress(OSError):
        for path in Path(f"/proc/{pid}/fdinfo").iterdir():
            with contextlib.suppress(OSError):
                found = re.search(r"^iff:\s*(ipsec\d+)$", path.read_text(), re.M)

                if found:
                    return found[1]

    return None


def _secrets(tunnel: IpsecTunnel) -> list[Message]:
    secrets: list[Message] = []

    if tunnel.needs_shared_key:
        # there's just one connection, so whose it is needs no names
        secrets.append(
            {"id": "key", "type": "IKE", "data": tunnel.shared_key, "owners": []}
        )

    if tunnel.sign_in == "user":
        secrets.append(
            {
                "id": "user",
                "type": "XAUTH" if tunnel.version == "ikev1" else "EAP",
                "data": tunnel.password,
                "owners": [tunnel.username],
            }
        )

    return secrets


def _has_ended(pid: int, process: subprocess.Popen | None, patience: float) -> bool:
    deadline = time.monotonic() + patience

    while time.monotonic() < deadline:
        if process is not None:
            if process.poll() is not None:
                return True
        elif not Path(f"/proc/{pid}").exists():
            return True

        time.sleep(0.05)

    return False
