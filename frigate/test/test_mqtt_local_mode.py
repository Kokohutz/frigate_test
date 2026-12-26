"""Tests that nothing goes to an MQTT broker on the internet while local mode is on."""

import socket
import threading
import time
import unittest
from collections.abc import Callable
from unittest.mock import patch

from frigate.comms.dispatcher import Dispatcher
from frigate.comms.mqtt import MqttClient
from frigate.config import FrigateConfig
from frigate.util.network import Place


class Broker(threading.Thread):
    """Knows just enough of MQTT to take what Frigate sends."""

    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        self.connections = 0
        self.is_connected = False
        self.got: list[tuple[str, str]] = []

    def run(self) -> None:
        while True:
            try:
                connection, _ = self.server.accept()
            except OSError:
                return

            self.connections += 1
            self.is_connected = True

            with connection, connection.makefile("rb") as stream:
                while head := stream.read(1):
                    self.take(connection, head[0], stream.read(self.read_size(stream)))

            self.is_connected = False

    def read_size(self, stream) -> int:
        size = shift = 0

        while True:
            byte = stream.read(1)[0]
            size |= (byte & 127) << shift
            shift += 7

            if byte < 128:
                return size

    def take(self, connection: socket.socket, head: int, body: bytes) -> None:
        match head >> 4:
            case 1:  # connect
                connection.sendall(b"\x20\x02\x00\x00")
            case 3:  # publish
                end = 2 + int.from_bytes(body[:2])
                self.got.append((body[2:end].decode(), body[end:].decode()))
            case 8:  # subscribe
                connection.sendall(b"\x90\x03" + body[:2] + b"\x00")
            case 12:  # ping
                connection.sendall(b"\xd0\x00")

    def stop(self) -> None:
        self.server.shutdown(socket.SHUT_RDWR)
        self.server.close()


class TestLocalMode(unittest.TestCase):
    def setUp(self) -> None:
        self.place = Place.internet
        # what its IP address says once there's a connection
        self.is_own = False
        self.broker = Broker()
        self.broker.start()
        self.addCleanup(self.broker.stop)
        self.config = FrigateConfig(
            mqtt={"host": "127.0.0.1", "port": self.broker.port}, cameras={}
        )

        for name, value in (
            ("MQTT_LOOP_TIMEOUT", 0.05),
            ("find_place", lambda host: self.place),
            ("is_own", lambda address: self.is_own),
        ):
            patcher = patch(f"frigate.comms.mqtt.{name}", value)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.client = MqttClient(self.config)
        self.addCleanup(self.client._wake_recv.close)
        self.addCleanup(self.client._wake_send.close)
        self.addCleanup(self.client.stop)
        self.dispatcher = Dispatcher.__new__(Dispatcher)
        self.dispatcher.comms = [self.client]

    def wait_for(self, is_done: Callable[[], bool]) -> None:
        end = time.monotonic() + 10

        while not is_done():
            self.assertLess(time.monotonic(), end, "This takes too long")
            time.sleep(0.005)

    def wait_until_online(self) -> None:
        self.wait_for(lambda: ("frigate/available", "online") in self.broker.got)
        self.assertTrue(self.dispatcher.is_mqtt_connected())

    def test_says_goodbye_and_comes_back(self) -> None:
        self.client.start()
        self.wait_until_online()

        with self.assertLogs("frigate.comms.mqtt", "WARNING") as logs:
            self.config.local_mode = True
            self.wait_for(lambda: not self.broker.is_connected)
            # somebody there could think that everything is quiet at home otherwise
            self.assertEqual(self.broker.got[-1], ("frigate/available", "offline"))
            self.broker.got.clear()

            self.client.publish("front/person", "1")
            self.client.publish("front/detect/state", "OFF", retain=True)
            time.sleep(0.5)

        self.assertEqual(len(logs.output), 1)
        self.assertEqual(self.broker.got, [])
        self.assertEqual(self.broker.connections, 1)
        # there's no problem that somebody should hear about
        self.assertIsNone(self.dispatcher.is_mqtt_connected())

        self.config.local_mode = False
        self.wait_until_online()
        self.assertIn(("frigate/front/detect/state", "OFF"), self.broker.got)
        self.assertNotIn(("frigate/front/person", "1"), self.broker.got)

    def test_nothing_that_waits_gets_out(self) -> None:
        """The switch counts for what's already in the queue, too."""
        self.client.start()
        self.wait_until_online()
        drain = self.client._drain_callback_queue

        def switch() -> None:
            drain()
            self.client.publish("front/person", "1")
            self.config.local_mode = True

        with (
            patch.object(self.client, "_drain_callback_queue", switch),
            self.assertLogs("frigate.comms.mqtt", "WARNING"),
        ):
            self.wait_for(lambda: not self.broker.is_connected)

        self.assertNotIn(("frigate/front/person", "1"), self.broker.got)

    def test_does_not_even_connect(self) -> None:
        self.config.local_mode = True

        for self.place in (Place.internet, Place.unknown):
            with (
                self.subTest(self.place),
                self.assertLogs("frigate.comms.mqtt", "WARNING"),
            ):
                self.client.start()
                self.wait_for(lambda: self.client.is_paused)
                time.sleep(0.2)
                self.assertEqual(self.broker.connections, 0)
                self.assertIsNone(self.dispatcher.is_mqtt_connected())
                self.client.stop()
                self.client.is_paused = False

    def test_a_broker_at_home(self) -> None:
        self.place = Place.home
        self.is_own = True
        self.config.local_mode = True

        with self.assertNoLogs("frigate.comms.mqtt", "WARNING"):
            self.client.start()
            self.wait_until_online()
            # it's still the same one, even if nobody knows its name for a while
            self.place = Place.unknown
            self.client.publish("front/person", "1")
            self.wait_for(lambda: ("frigate/front/person", "1") in self.broker.got)
            time.sleep(0.2)

        self.assertEqual(self.broker.connections, 1)
        self.assertTrue(self.broker.is_connected)


if __name__ == "__main__":
    unittest.main()
