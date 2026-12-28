"""Asks devices whether they're a camera, as ONVIF has laid down (WS-Discovery)."""

import asyncio
import html
import ipaddress
import logging
import re
import socket
import uuid
from collections.abc import Collection
from dataclasses import dataclass, replace
from typing import Any, cast
from urllib.parse import unquote, urlsplit

from frigate.util.network_scan import find_own_addresses, is_at_home

logger = logging.getLogger(__name__)

PORT = 3702
EVERYONE = "239.255.255.250"

# A camera is the first one. Newer ones only call themselves the second one
KINDS = (
    'xmlns:k="http://www.onvif.org/ver10/network/wsdl">k:NetworkVideoTransmitter',
    'xmlns:k="http://www.onvif.org/ver10/device/wsdl">k:Device',
)

_PROBE = """<?xml version="1.0" encoding="UTF-8"?>
<e:Envelope xmlns:e="http://www.w3.org/2003/05/soap-envelope" \
xmlns:w="http://schemas.xmlsoap.org/ws/2004/08/addressing" \
xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery">\
<e:Header><w:MessageID>uuid:{id}</w:MessageID>\
<w:To e:mustUnderstand="true">urn:schemas-xmlsoap-org:ws:2005:04:discovery</w:To>\
<w:Action e:mustUnderstand="true">\
http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</w:Action></e:Header>\
<e:Body><d:Probe><d:Types {kind}</d:Types></d:Probe></e:Body></e:Envelope>"""

_SCOPE = re.compile(r"onvif://www\.onvif\.org/(\w+)/([^\s<]+)", re.IGNORECASE)
_ADDRESSES = re.compile(r"<(?:\w+:)?XAddrs[^>]*>([^<]*)<", re.IGNORECASE)
_LONGEST = 80

# Until it's clear that nobody has an address, the system keeps what's sent there. This
# many fit into what it keeps for one socket, with both rounds
_HOSTS_PER_SOCKET = 32


@dataclass(frozen=True)
class About:
    """What a device tells about itself."""

    name: str | None = None
    model: str | None = None
    make: str | None = None
    # where it speaks ONVIF
    port: int | None = None


async def discover(hosts: Collection[str], timeout: float) -> dict[str, About]:
    """Ask all of them, and everyone else who hears it.

    Args:
        hosts: IP addresses
        timeout: Seconds to wait after having asked

    Returns:
        What those who have answered tell
    """
    loop = asyncio.get_running_loop()
    listener = _Listener()
    transports: list[asyncio.DatagramTransport] = []

    try:
        for _ in range(0, len(hosts), _HOSTS_PER_SOCKET):
            transport, _ = await loop.create_datagram_endpoint(
                lambda: listener, local_addr=("0.0.0.0", 0), family=socket.AF_INET
            )
            transports.append(transport)

        if not transports:
            return {}

        # Datagrams can get lost, so it's good that there are two rounds
        for kind in KINDS:
            probe = _PROBE.format(id=uuid.uuid4(), kind=kind).encode()
            _ask_everyone(transports[0], probe)

            for i, host in enumerate(hosts):
                transports[i // _HOSTS_PER_SOCKET].sendto(probe, (host, PORT))

                if i % 50 == 49:
                    await asyncio.sleep(0.01)

            await asyncio.sleep(timeout / 2)

        await asyncio.sleep(timeout / 2)
    except OSError as e:
        logger.debug("Can't ask for cameras: %s", e)
    finally:
        for transport in transports:
            transport.close()

    return listener.found


def _ask_everyone(transport: asyncio.DatagramTransport, probe: bytes) -> None:
    connection = cast(socket.socket, transport.get_extra_info("socket"))

    for address in find_own_addresses():
        try:
            connection.setsockopt(
                socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(address)
            )
        except OSError:
            continue

        transport.sendto(probe, (EVERYONE, PORT))


class _Listener(asyncio.DatagramProtocol):
    def __init__(self) -> None:
        self.found: dict[str, About] = {}

    def datagram_received(self, data: bytes, address: tuple[str | Any, int]) -> None:
        host = str(address[0])

        if b"ProbeMatch" not in data or not is_at_home(ipaddress.ip_address(host)):
            return

        about = read(data.decode(errors="replace"), host)

        # the second answer can be the shorter one
        if about and host not in self.found:
            self.found[host] = about

    def error_received(self, error: Exception) -> None:
        # nobody listens there
        pass


def read(text: str, host: str) -> About | None:
    """Read what a device tells, None if it isn't one for ONVIF.

    This isn't parsed as XML, as cameras aren't strict about that, and as anybody in the
    network could send it.
    """
    scopes: dict[str, str] = {}

    for kind, value in _SCOPE.findall(text):
        scopes.setdefault(kind.lower(), _clean(value))

    if not scopes and "onvif" not in text.lower():
        return None

    about = About(
        name=scopes.get("name") or None,
        model=scopes.get("hardware") or None,
        make=scopes.get("manufacturer") or scopes.get("mfr") or None,
    )

    for addresses in _ADDRESSES.findall(text):
        for address in html.unescape(addresses).split():
            try:
                url = urlsplit(address)
                port = url.port or 80
            except ValueError:
                continue

            # it can have more than one address, and some aren't for this network
            if url.scheme == "http" and url.hostname == host:
                return replace(about, port=port)

    return about


def _clean(text: str) -> str:
    text = unquote(html.unescape(text)).replace("_", " ")
    text = "".join(sign if sign.isprintable() else " " for sign in text)
    return " ".join(text.split())[:_LONGEST]
