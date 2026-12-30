"""Looks for cameras in the own network, so that nobody has to know their addresses.

Programs usually find cameras by calling out to the whole network at once, which doesn't
get out of a Docker container. So this asks each address on its own, and also knocks at
the doors where cameras offer their video. It never tries any password.
"""

import asyncio
import ipaddress
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field

from frigate.camera_finder.asking import (
    ask_onvif,
    ask_reolink,
    ask_rtsp,
    ask_tapo,
    is_go2rtc,
)
from frigate.camera_finder.discovery import About, discover
from frigate.camera_finder.makes import recognize
from frigate.config import FrigateConfig
from frigate.util.network import find_addresses
from frigate.util.network_scan import (
    MOST_NETWORKS,
    Door,
    Network,
    find_camera_hosts,
    find_network_of,
    find_networks,
    is_of_docker,
    knock,
)

# 88 is the one of Foscam
RTSP_PORTS = (554, 8554, 88)
# the one where the app of Reolink connects, which is open even if all others are closed
REOLINK_PORT = 9000
# the same for the app of Tapo
TAPO_PORT = 8800
# only few devices other than cameras of TP-Link use it
TP_LINK_PORT = 2020
# The most usual one is first. Only those that could be a camera are asked at all of them
ONVIF_PORTS = (80, 8000, TP_LINK_PORT, 8080, 8899, 888)
FIRST_PORTS = (*RTSP_PORTS, TP_LINK_PORT, REOLINK_PORT, TAPO_PORT)

# seconds. Through a tunnel, everything takes longer
NEARBY = 0.6
FAR_AWAY = 1.5


@dataclass
class FoundCamera:
    host: str
    # what it calls itself, which nobody has checked
    name: str | None = None
    model: str | None = None
    # one of the makes that the web app knows
    make: str | None = None
    onvif_port: int | None = None
    rtsp_port: int | None = None
    # the cameras in Frigate that use it. A recorder can have several
    added: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class FoundCameras:
    cameras: list[FoundCamera]
    # where this has looked
    networks: list[str]


def find_cameras(config: FrigateConfig, hints: Iterable[str | None]) -> FoundCameras:
    """Look for cameras at home. This takes some seconds.

    Args:
        config: Knows the cameras that are there already
        hints: Names or IP addresses of other devices in the network
    """
    told, own = find_networks(config, hints)

    # Containers are hardly ever cameras, so they're only looked at if there's nothing
    # else, as when somebody tries this out
    if told or any(not is_of_docker(network) for network in own):
        own = [network for network in own if not is_of_docker(network)]

    return find_cameras_in(config, [*told, *own][:MOST_NETWORKS])


def find_cameras_in(
    config: FrigateConfig, networks: Collection[Network], is_far: bool = False
) -> FoundCameras:
    """Look for cameras in certain networks. This takes some seconds.

    Args:
        config: Knows the cameras that are there already
        networks: Where to look
        is_far: Whether it takes longer to get there
    """
    cameras = asyncio.run(_look(networks, FAR_AWAY if is_far else NEARBY))
    used = _find_used(config)

    for camera in cameras:
        camera.added = used.get(camera.host, [])

    # the ones that are new are what somebody looks for
    cameras.sort(
        key=lambda camera: (bool(camera.added), ipaddress.ip_address(camera.host))
    )
    return FoundCameras(cameras, [str(network) for network in networks])


def split_networks(networks: Iterable[str]) -> list[Network]:
    """Get the parts of larger networks that can be looked at, starting with the first."""
    found: dict[Network, None] = {}

    for text in networks:
        network = ipaddress.ip_network(text, strict=False)

        if network.version != 4 or not find_network_of(str(network[0])):
            continue

        parts = (
            [ipaddress.IPv4Network(f"{network[0]}/24", strict=False)]
            if network.prefixlen > 24
            else network.subnets(new_prefix=24)
        )

        for part in parts:
            if len(found) == MOST_NETWORKS:
                return list(found)

            found[part] = None

    return list(found)


def _find_used(config: FrigateConfig) -> dict[str, list[str]]:
    """Get the names of the cameras that use an IP address."""
    cameras = find_camera_hosts(config)
    # the ones that no camera uses
    cameras.pop("", None)
    addresses = find_addresses(host for hosts in cameras.values() for host in hosts)
    found: dict[str, list[str]] = {}

    for name, hosts in cameras.items():
        for address in {address for host in hosts for address in addresses[host]}:
            found.setdefault(address, []).append(name)

    return found


async def _look(networks: Collection[Network], timeout: float) -> list[FoundCamera]:
    hosts = [str(ip) for network in networks for ip in network.hosts()]
    abouts, opened = await asyncio.gather(
        discover(hosts, 2 * timeout),
        knock([(host, port) for host in hosts for port in FIRST_PORTS], timeout),
    )
    doors: dict[str, set[int]] = {host: set() for host in abouts}

    for host, port in opened:
        doors.setdefault(host, set()).add(port)

    found = await asyncio.gather(
        *(
            _get_to_know(host, ports, abouts.get(host), timeout)
            for host, ports in doors.items()
        )
    )
    return [camera for camera in found if camera]


async def get_to_know(host: str, timeout: float) -> FoundCamera | None:
    """Find out what a single device is, None if it doesn't look like a camera."""
    opened = await knock([(host, port) for port in FIRST_PORTS], timeout)
    return await _get_to_know(host, {port for _, port in opened}, None, timeout)


async def _get_to_know(
    host: str, ports: set[int], about: About | None, timeout: float
) -> FoundCamera | None:
    """Find out what a device is, None if it isn't a camera."""
    camera = FoundCamera(host)
    # what its programs say, which tells less about it than its own name
    words: list[str] = []
    patience = 3 * timeout

    for port in (port for port in RTSP_PORTS if port in ports):
        answer = await ask_rtsp(host, port, patience)

        # that's Frigate itself, or another program that passes on video
        if answer is None or is_go2rtc(answer):
            continue

        camera.rtsp_port = port
        words.append(answer.words)
        break

    if about and about.port:
        camera.onvif_port = about.port
    elif about or camera.rtsp_port or TP_LINK_PORT in ports:
        camera.onvif_port, about = await _find_onvif(host, about, timeout)

    if REOLINK_PORT in ports and await ask_reolink(host, REOLINK_PORT, patience):
        camera.make = "reolink"
    elif TAPO_PORT in ports and await ask_tapo(host, TAPO_PORT, patience):
        camera.make = "tplink"

    if not (camera.rtsp_port or camera.onvif_port or camera.make):
        return None

    if about:
        camera.name, camera.model = about.name, about.model

    camera.make = camera.make or recognize(_names(about), words)
    return camera


def _names(about: About | None) -> list[str]:
    if not about:
        return []

    return [one for one in (about.make, about.name, about.model) if one]


async def _find_onvif(
    host: str, about: About | None, timeout: float
) -> tuple[int | None, About | None]:
    doors: list[Door] = [(host, port) for port in ONVIF_PORTS]
    # some cameras only manage few connections
    opened = {port for _, port in await knock(doors, timeout, at_once=3)}

    for port in ONVIF_PORTS:
        if port in opened:
            is_there, more = await ask_onvif(host, port, 3 * timeout)

            if is_there:
                return port, about or more

    return None, about
