"""Finds out which networks are around, and which devices answer there."""

import asyncio
import ipaddress
import re
import socket
from collections.abc import Collection, Iterable, Iterator
from typing import Any
from urllib.parse import unquote

import psutil

from frigate.config import FrigateConfig
from frigate.util.network import find_addresses, get_host

Network = ipaddress.IPv4Network
Door = tuple[str, int]

# networks that are looked at, with up to 254 devices each
MOST_NETWORKS = 4
AT_ONCE = 200
# seconds
KNOCK_TIMEOUT = 0.6

# Where Docker puts its containers, if nobody told it otherwise
_DOCKER = ipaddress.IPv4Network("172.16.0.0/12")
# made by Docker and the like, for what runs on this computer
_VIRTUAL = re.compile(r"docker|br-[0-9a-f]{12}|veth|virbr|cni|flannel")


def find_networks(
    config: FrigateConfig, hints: Iterable[str | None]
) -> tuple[list[Network], list[Network]]:
    """Find the networks where devices of the home can be.

    Inside of a Docker container, Frigate doesn't see the network at home. The cameras
    it has and those who use its web app give it away.

    Args:
        config: Knows the cameras
        hints: Names or IP addresses of other devices in the network

    Returns:
        The ones that somebody or something is known to be in, and those of Frigate
        itself that aren't among them
    """
    told: dict[Network, None] = {}
    own: dict[Network, None] = {}
    names = [
        *(hint for hint in hints if hint),
        *(host for hosts in find_camera_hosts(config).values() for host in hosts),
    ]
    addresses = find_addresses(names)

    for name in names:
        for address in addresses[name]:
            if network := find_network_of(address):
                told[network] = None

    for address in find_own_addresses():
        if (network := find_network_of(address)) and network not in told:
            own[network] = None

    return list(told), list(own)


def find_network_of(address: str) -> Network | None:
    """Get the network of a device at home, None if it's somewhere else."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return None

    if not is_at_home(ip):
        return None

    return ipaddress.IPv4Network(f"{ip}/24", strict=False)


def is_at_home(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        ip.version == 4
        and ip.is_private
        and not ip.is_loopback
        and not ip.is_link_local
        and not ip.is_unspecified
        and not ip.is_multicast
        and not ip.is_reserved
    )


def is_of_docker(network: Network) -> bool:
    """Tell whether most likely only containers are in it."""
    return network.subnet_of(_DOCKER)


def find_camera_hosts(config: FrigateConfig) -> dict[str, list[str]]:
    """Get the hosts that each camera uses, also those behind go2rtc.

    Returns:
        The hosts by the name of the camera. Those of streams that no camera uses are
        under an empty name
    """
    streams = {
        name: list(_find_hosts(stream if isinstance(stream, list) else [stream]))
        for name, stream in config.go2rtc.model_dump().get("streams", {}).items()
    }
    used: set[str] = set()
    found: dict[str, list[str]] = {}

    for name, camera in config.cameras.items():
        hosts: dict[str, None] = {}

        for source in camera.ffmpeg.inputs:
            stream = _find_stream(source.path)

            if stream in streams:
                used.add(stream)
                hosts |= dict.fromkeys(streams[stream])
            else:
                hosts |= dict.fromkeys(_find_hosts([source.path]))

        if host := camera.onvif.host:
            hosts |= dict.fromkeys(
                _find_hosts([host if "://" in host else f"http://{host}"])
            )

        found[name] = list(hosts)

    if others := [
        host for name, hosts in streams.items() if name not in used for host in hosts
    ]:
        found[""] = list(dict.fromkeys(others))

    return found


def _find_stream(path: str) -> str | None:
    """Get the name of the stream if a path leads to the own go2rtc."""
    match = re.match(r"rtsp://(?:127\.0\.0\.1|localhost):8554/([^?#]+)", path)
    return unquote(match[1]) if match else None


def _find_hosts(sources: Iterable[object]) -> Iterator[str]:
    for source in sources:
        # with go2rtc, it can also be a command, or the name of another stream
        address = str(source).removeprefix("ffmpeg:")

        if "://" not in address or address.startswith(("exec:", "echo:")):
            continue

        try:
            yield get_host(address)
        except ValueError:
            continue


def find_own_addresses() -> Iterator[str]:
    """Get the addresses of this computer, without those that only lead to itself."""
    for name, addresses in psutil.net_if_addrs().items():
        if _VIRTUAL.match(name):
            continue

        for one in addresses:
            if one.family == socket.AF_INET:
                yield one.address


async def knock(
    doors: Collection[Door], timeout: float = KNOCK_TIMEOUT, at_once: int = AT_ONCE
) -> list[Door]:
    """Get which ones are open.

    Args:
        doors: Host and port of each
        timeout: Seconds until one counts as closed
        at_once: Most connections at the same time
    """
    limit = asyncio.Semaphore(at_once)

    async def is_open(door: Door) -> bool:
        async with limit:
            return await _is_open(door, timeout)

    answers = await asyncio.gather(*(is_open(door) for door in doors))
    return [door for door, is_open in zip(doors, answers) if is_open]


async def _is_open(door: Door, timeout: float) -> bool:
    attempts: list[socket.socket] = []

    try:
        async with asyncio.timeout(timeout):
            for family, address in await _resolve(door):
                connection = socket.socket(family, socket.SOCK_STREAM)
                attempts.append(connection)
                connection.setblocking(False)

                try:
                    await asyncio.get_running_loop().sock_connect(connection, address)
                    return True
                except OSError:
                    continue
    except TimeoutError:
        # If the computer is busy, the time may be up before this gets to see that
        # somebody has opened long ago. Only the system knows
        return bool(attempts) and _is_connected(attempts[-1])
    except OSError:
        # nobody knows that name
        pass
    finally:
        for connection in attempts:
            connection.close()

    return False


async def _resolve(door: Door) -> list[tuple[int, tuple[Any, ...]]]:
    """Get the addresses behind a door, at once if it's an IP address already."""
    try:
        is_old = ipaddress.ip_address(door[0]).version == 4
        return [(socket.AF_INET if is_old else socket.AF_INET6, door)]
    except ValueError:
        found = await asyncio.get_running_loop().getaddrinfo(
            *door, type=socket.SOCK_STREAM
        )
        return [(family, address) for family, _, _, _, address in found]


def _is_connected(connection: socket.socket) -> bool:
    try:
        connection.getpeername()
        return True
    except OSError:
        return False
