"""Tests for telling what is in the own network."""

import socket
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from frigate.util import network
from frigate.util.network import Place, find_place, get_host, is_nearby, is_own


class NetworkTest(unittest.TestCase):
    """Doesn't look anything up, but asks a made-up phone book."""

    def setUp(self) -> None:
        self.names: dict[str, list[str]] = {}
        self.interfaces: list[str] = []

        for patcher in (
            patch.dict(network._places, clear=True),
            patch("socket.getaddrinfo", self.look_up),
            patch("psutil.net_if_addrs", self.get_interfaces),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def look_up(self, host: str, *args, **kwargs):
        if host not in self.names:
            raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")

        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 0))
            for address in self.names[host]
        ]

    def get_interfaces(self):
        return {
            "eth0": [
                SimpleNamespace(family=socket.AF_INET, address="192.168.1.10"),
                SimpleNamespace(family=socket.AF_PACKET, address="aa:bb:cc:dd:ee:ff"),
                *(
                    SimpleNamespace(family=socket.AF_INET6, address=address)
                    for address in self.interfaces
                ),
            ]
        }


class TestAddresses(NetworkTest):
    def test_own_ones(self) -> None:
        for address in (
            "127.0.0.1",
            "10.1.2.3",
            "172.20.0.2",
            "192.168.1.20",
            "169.254.7.7",
            # that's what Tailscale gives out
            "100.101.102.103",
            "::1",
            "fd12:3456::1",
            "fe80::1%eth0",
            "::ffff:192.168.1.20",
        ):
            with self.subTest(address):
                self.assertTrue(is_own(address))

    def test_others(self) -> None:
        for address in (
            "1.1.1.1",
            "172.32.0.1",
            "2606:4700::1111",
            # older versions of Python call this one private, no matter what's in it
            "::ffff:1.1.1.1",
        ):
            with self.subTest(address):
                self.assertFalse(is_own(address))

    def test_ipv6_at_home(self) -> None:
        """At home, everything can have an address that the whole world can use."""
        self.interfaces = ["fe80::1%eth0", "2003:db:1:2::10"]

        self.assertTrue(is_own("2003:db:1:2:aaaa:bbbb:cccc:dddd"))
        self.assertFalse(is_own("2003:db:1:3::10"))


class TestHosts(NetworkTest):
    def test_all_ways_to_write_an_address(self) -> None:
        for address, host in (
            ("ollama", "ollama"),
            ("192.168.1.20:11434", "192.168.1.20"),
            ("http://nas.lan:8080/v1", "nas.lan"),
            ("https://user:secret@example.com/hook?key=secret", "example.com"),
            ("http://[fd12::1]:1883", "fd12::1"),
            ("MQTT.Example.COM", "mqtt.example.com"),
        ):
            with self.subTest(address):
                self.assertEqual(get_host(address), host)

        for address in ("", "http://", "/only/a/path"):
            with self.subTest(address), self.assertRaises(ValueError):
                get_host(address)

    def test_names(self) -> None:
        self.names = {
            "nas.lan": ["192.168.1.20"],
            "api.example.com": ["1.1.1.1", "1.0.0.1"],
            # one of them is enough to send something out
            "both.example.com": ["192.168.1.20", "1.1.1.1"],
        }
        self.assertTrue(is_nearby("http://nas.lan:11434"))
        self.assertFalse(is_nearby("api.example.com"))
        self.assertFalse(is_nearby("both.example.com"))

        with self.assertRaises(OSError):
            is_nearby("gone.lan")


class TestPlaces(NetworkTest):
    def test_where_somebody_is(self) -> None:
        self.names = {"nas.lan": ["192.168.1.20"], "api.example.com": ["1.1.1.1"]}

        for address, place in (
            ("http://nas.lan:11434", Place.home),
            ("127.0.0.1", Place.home),
            ("https://api.example.com/v1", Place.internet),
            ("http://gone.lan", Place.unknown),
            ("http://", Place.unknown),
            (f"http://{'a' * 64}.lan", Place.unknown),
        ):
            with self.subTest(address):
                self.assertEqual(find_place(address), place)

    def test_a_name_that_cannot_be_one(self) -> None:
        # the real lookup doesn't even ask anybody in this case
        with patch("socket.getaddrinfo", side_effect=UnicodeError("label too long")):
            start = time.monotonic()
            self.assertEqual(find_place("http://strange..lan"), Place.unknown)
            self.assertLess(time.monotonic() - start, network.LONGEST_LOOKUP / 2)

    def test_remembers_it_for_a_minute(self) -> None:
        clock = patch("frigate.util.network.time.monotonic", side_effect=lambda: now)
        now = 1000.0
        self.names = {"nas.lan": ["192.168.1.20"]}

        with clock:
            self.assertEqual(find_place("nas.lan"), Place.home)
            self.assertEqual(find_place("new.lan"), Place.unknown)

            self.names = {"nas.lan": ["1.1.1.1"], "new.lan": ["192.168.1.30"]}
            now += network.KEEP - 1
            self.assertEqual(find_place("nas.lan"), Place.home)
            self.assertEqual(find_place("new.lan"), Place.unknown)

            now += 2
            self.assertEqual(find_place("nas.lan"), Place.internet)
            self.wait_until("new.lan", Place.home)

    def test_nobody_waits_for_somebody_who_is_blocked(self) -> None:
        """Without a connection, everything would stand still again and again."""
        may_end = threading.Event()
        self.addCleanup(may_end.set)
        self.assertEqual(find_place("gone.lan"), Place.unknown)

        def look_up_slowly(*args, **kwargs):
            may_end.wait(10)
            return self.look_up(*args, **kwargs)

        with (
            patch.object(network, "KEEP", 0),
            patch("socket.getaddrinfo", look_up_slowly),
        ):
            network._places["gone.lan"] = (Place.unknown, 0.0)
            start = time.monotonic()
            self.assertEqual(find_place("gone.lan"), Place.unknown)
            self.assertLess(time.monotonic() - start, 1)

            self.names = {"gone.lan": ["192.168.1.20"]}
            may_end.set()
            self.wait_until("gone.lan", Place.home)

    def wait_until(self, address: str, place: Place) -> None:
        end = time.perf_counter() + 5

        while find_place(address) != place:
            self.assertLess(time.perf_counter(), end, "This takes too long")
            time.sleep(0.005)

    def test_a_lookup_that_takes_forever(self) -> None:
        """Without a connection, that can take longer than anybody wants to wait."""
        done = threading.Event()
        self.addCleanup(done.set)

        def wait(*args, **kwargs):
            done.wait(10)
            return []

        with (
            patch("socket.getaddrinfo", wait),
            patch.object(network, "LONGEST_LOOKUP", 0.05),
        ):
            start = time.monotonic()
            self.assertEqual(find_place("slow.lan"), Place.unknown)
            self.assertLess(time.monotonic() - start, 5)


if __name__ == "__main__":
    unittest.main()
