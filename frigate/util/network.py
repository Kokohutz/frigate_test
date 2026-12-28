"""Tells what is in the own network."""

import ipaddress
import queue
import socket
import threading
import time
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from enum import StrEnum
from urllib.parse import urlsplit

import psutil

# Without a connection it can take very long until a lookup fails
LONGEST_LOOKUP = 3.0

# seconds that an answer counts. A host can move, or its name can become known
KEEP = 60.0


class Place(StrEnum):
    """Where somebody is that Frigate talks to."""

    home = "home"
    internet = "internet"
    unknown = "unknown"


# what has been found, and until when it counts
_places: dict[str, tuple[Place, float]] = {}


def find_place(address: str) -> Place:
    """Find out where an address leads to, and remember it for a while.

    Args:
        address: A URL, or only a host, with or without a port
    """
    if address not in _places:
        return _find_again(address)

    place, end = _places[address]

    if time.monotonic() < end:
        return place

    if place == Place.home:
        return _find_again(address)

    # Nobody sends anything there, so nobody has to wait for the new answer. Without a
    # connection, that would hold up everything for seconds, again and again
    _places[address] = (place, time.monotonic() + KEEP)
    threading.Thread(
        target=_find_again, args=(address,), name="find_place", daemon=True
    ).start()
    return place


def _find_again(address: str) -> Place:
    try:
        place = Place.home if is_nearby(address) else Place.internet
    except (OSError, ValueError):
        place = Place.unknown

    _places[address] = (place, time.monotonic() + KEEP)
    return place


def is_nearby(address: str) -> bool:
    """Tell whether an address leads to the own network, and nowhere else.

    Args:
        address: A URL, or only a host, with or without a port

    Raises:
        OSError: If the host can't be looked up
        ValueError: If there's no host in it
    """
    host = get_host(address)

    try:
        found = {str(ipaddress.ip_address(host))}
    except ValueError:
        found = _look_up(host)

    return all(is_own(one) for one in found)


def get_host(address: str) -> str:
    """Get the name or the IP address of the host from an address.

    Args:
        address: A URL, or only a host, with or without a port

    Raises:
        ValueError: If there's no host in it
    """
    host = urlsplit(address if "://" in address else f"//{address}").hostname

    if not host:
        raise ValueError("An address needs a host")

    return host


def find_addresses(hosts: Iterable[str]) -> dict[str, set[str]]:
    """Get the IP addresses of hosts, which are none for those that nobody knows.

    This takes as long as the slowest of them, not longer than `LONGEST_LOOKUP`.
    """
    found: dict[str, set[str]] = {}

    def look_up(host: str) -> set[str]:
        try:
            return {str(ipaddress.ip_address(host))}
        except ValueError:
            pass

        try:
            return _look_up(host)
        except OSError:
            return set()

    hosts = list(dict.fromkeys(hosts))

    if hosts:
        with ThreadPoolExecutor(min(len(hosts), 16)) as pool:
            found = dict(zip(hosts, pool.map(look_up, hosts)))

    return found


def is_own(address: str) -> bool:
    """Tell whether an IP address belongs to the own network."""
    ip = _parse(address)

    if not ip.is_global:
        return True

    # At home, too, everything can have an IPv6 address that the whole world can use.
    # The first half of it is the same for all of them
    return ip.version == 6 and int(ip) >> 64 in {
        int(_parse(one.address)) >> 64
        for addresses in psutil.net_if_addrs().values()
        for one in addresses
        if one.family == socket.AF_INET6
    }


def _parse(address: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    ip = ipaddress.ip_address(address.split("%")[0])

    # older versions of Python take all of these for private ones
    if ip.version == 6 and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped

    return ip


def _look_up(host: str) -> set[str]:
    results: queue.SimpleQueue[set[str] | OSError] = queue.SimpleQueue()

    def ask() -> None:
        try:
            found = socket.getaddrinfo(
                host, None, type=socket.SOCK_STREAM, flags=socket.AI_ADDRCONFIG
            )
            results.put({str(one[4][0]) for one in found})
        except OSError as error:
            results.put(error)
        except UnicodeError:
            results.put(OSError("That can't be the name of a host"))

    threading.Thread(target=ask, name="look_up_host", daemon=True).start()

    try:
        result = results.get(timeout=LONGEST_LOOKUP)
    except queue.Empty:
        raise TimeoutError("Looking up a host took too long") from None

    if isinstance(result, OSError):
        raise result

    return result
