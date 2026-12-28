"""Looks for Home Assistant and MQTT brokers in the own network.

The usual way to find Home Assistant is mDNS, but that doesn't get out of a Docker
network. So this knocks at the usual doors of the devices that are around.
"""

import asyncio
import socket
import threading
import warnings
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from urllib.parse import urlsplit

import paho.mqtt.client as mqtt
import requests
from paho.mqtt.enums import CallbackAPIVersion

from frigate.comms.mqtt import is_login_problem, prepare
from frigate.config import FrigateConfig, MqttConfig
from frigate.util.network import is_nearby, is_own
from frigate.util.network_scan import MOST_NETWORKS, Door, find_networks, knock

HOME_ASSISTANT_PORT = 8123
MQTT_PORT = 1883

# How it's called with the usual setups, also in a Docker network. A name is better than
# an IP address there, which can change with each start
NAMES = (
    "homeassistant",
    "homeassistant.local",
    "host.docker.internal",
    "core-mosquitto",
    "mosquitto",
    "mqtt",
    "emqx",
)

# seconds
ASK_TIMEOUT = 2.0
TEST_TIMEOUT = 8.0

_CONNECT = b"\x10\x0f\x00\x04MQTT\x04\x02\x00\x05\x00\x03ha?"


class TestResult(StrEnum):
    fine = "fine"
    # nobody answers there
    unreachable = "unreachable"
    # it's something else than a broker, or it doesn't answer in time
    silent = "silent"
    # the name or the password is wrong, or it wants one
    login = "login"
    # it doesn't want the connection for another reason
    refused = "refused"
    # it's outside of the own network, where local mode doesn't let anything go
    offline = "offline"


@dataclass(frozen=True)
class Broker:
    host: str
    port: int
    needs_login: bool


@dataclass(frozen=True)
class Found:
    # addresses of the web app
    home_assistants: list[str]
    brokers: list[Broker]
    # where this has looked
    networks: list[str]


def find(config: FrigateConfig, hints: Iterable[str | None]) -> Found:
    """Look for both. This takes some seconds.

    Args:
        config: Knows the cameras, which are in the home network
        hints: Names or IP addresses of other devices there, such as the one that asks
    """
    told, own = find_networks(config, hints)
    networks = [*told, *own][:MOST_NETWORKS]
    names = _look_up_names()
    addresses = [str(ip) for network in networks for ip in network.hosts()]
    doors = [
        (host, port)
        for host in dict.fromkeys([*names, *addresses])
        for port in (HOME_ASSISTANT_PORT, MQTT_PORT)
    ]
    opened = asyncio.run(knock(doors))
    # several names can lead to the same place. The first one counts, or else its address
    places: dict[Door, Door] = {}

    for host, port in opened:
        places.setdefault((names.get(host, host), port), (host, port))

    opened = list(places.values())

    home_assistants = [
        url
        for host, port in opened
        if port == HOME_ASSISTANT_PORT and (url := _ask_home_assistant(host, port))
    ]
    hosts = {urlsplit(url).hostname for url in home_assistants}
    brokers = [
        Broker(host, port, needs_login)
        for host, port in opened
        if port == MQTT_PORT and (needs_login := _ask_broker(host, port)) is not None
    ]
    # the one that's next to Home Assistant is most likely the right one
    brokers.sort(key=lambda broker: broker.host not in hosts)
    return Found(home_assistants, brokers, [str(network) for network in networks])


def _look_up_names() -> dict[str, str]:
    """Get the IP addresses of the names that somebody has."""
    found: dict[str, str] = {}

    def look_up(name: str) -> None:
        try:
            address = socket.getaddrinfo(name, None, socket.AF_INET)[0][4][0]
        except OSError:
            return

        if is_own(str(address)):
            found[name] = str(address)

    threads = [
        threading.Thread(target=look_up, args=(name,), daemon=True) for name in NAMES
    ]

    for thread in threads:
        thread.start()

    for thread in threads:
        thread.join(ASK_TIMEOUT)

    # in the same order each time
    return {name: found[name] for name in NAMES if name in found}


def _ask_home_assistant(host: str, port: int) -> str | None:
    """Get the address of Home Assistant if that's what is there."""
    for scheme in ("http", "https"):
        url = f"{scheme}://{host}:{port}"

        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                # It only tells its name. At home, nobody has a certificate that's valid
                answer = requests.get(
                    f"{url}/manifest.json",
                    timeout=ASK_TIMEOUT,
                    verify=False,
                    allow_redirects=False,
                )

            if answer.ok and answer.json().get("name") == "Home Assistant":
                return url
        except (requests.RequestException, ValueError, AttributeError):
            continue

    return None


def _ask_broker(host: str, port: int) -> bool | None:
    """Tell whether a broker wants a name and a password, None if it isn't one."""
    try:
        with socket.create_connection((host, port), ASK_TIMEOUT) as connection:
            connection.sendall(_CONNECT)
            answer = connection.recv(4)
    except OSError:
        return None

    if len(answer) < 4 or answer[:2] != b"\x20\x02":
        return None

    return bool(answer[3])


def test_broker(config: MqttConfig, is_local: bool) -> TestResult:
    """Find out whether Frigate can use a broker.

    Args:
        config: How to reach it
        is_local: Whether nothing may leave the own network
    """
    try:
        if is_local and not is_nearby(config.host):
            return TestResult.offline
    except (OSError, ValueError):
        return TestResult.unreachable

    is_done = threading.Event()
    reasons: list[str | None] = []

    def on_connect(
        _client: mqtt.Client, _data: Any, _flags: Any, reason: Any, _more: Any
    ) -> None:
        reasons.append(reason.getName() if reason.is_failure else None)
        is_done.set()

    client = mqtt.Client(CallbackAPIVersion.VERSION2, reconnect_on_failure=False)
    client.on_connect = on_connect
    client.connect_timeout = TEST_TIMEOUT / 2

    try:
        prepare(client, config)
        client.connect(config.host, config.port, 60)
    except (OSError, ValueError):
        return TestResult.unreachable

    client.loop_start()

    try:
        is_done.wait(TEST_TIMEOUT / 2)
    finally:
        client.disconnect()
        client.loop_stop()

    if not reasons:
        return TestResult.silent

    if reasons[0] is None:
        return TestResult.fine

    return TestResult.login if is_login_problem(reasons[0]) else TestResult.refused
