"""Tests for looking for Home Assistant and its broker."""

import http.server
import json
import socket
import threading
import unittest
from unittest.mock import patch

from frigate.config import FrigateConfig, MqttConfig
from frigate.home_assistant import finder
from frigate.home_assistant.finder import Broker, find, test_broker
from frigate.test.test_mqtt_local_mode import Broker as RealBroker

# or else the test runner takes it for a test
test_broker.__test__ = False  # type: ignore[attr-defined]


class StrictBroker(RealBroker):
    """Wants a password."""

    def take(self, connection: socket.socket, head: int, body: bytes) -> None:
        if head >> 4 == 1 and b"secret" not in body:
            connection.sendall(b"\x20\x02\x00\x05")
        else:
            super().take(connection, head, body)


class WebApp(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"name": self.server.app_name}).encode())

    def log_message(self, *args) -> None:
        pass


def make_config(**more) -> FrigateConfig:
    return FrigateConfig(
        mqtt={"host": "x"},
        cameras={
            "door": {
                "ffmpeg": {
                    "inputs": [
                        {
                            "path": "rtsp://user:p%40ss@192.168.7.30:554/a",
                            "roles": ["detect"],
                        }
                    ]
                },
                "detect": {"width": 640, "height": 360},
            }
        },
        **more,
    )


class TestFinder(unittest.TestCase):
    def start_web(self, name: str) -> int:
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), WebApp)
        server.app_name = name
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_port

    def start_broker(self, kind: type[RealBroker]) -> int:
        broker = kind()
        broker.start()
        self.addCleanup(broker.stop)
        return broker.port

    def test_looks_where_the_cameras_are(self) -> None:
        with patch.object(finder, "_find_own_addresses", lambda: ["127.0.0.1"]):
            networks = finder._find_networks(make_config(), "10.1.2.3")
            self.assertEqual(
                [str(one) for one in networks], ["10.1.2.0/24", "192.168.7.0/24"]
            )
            networks = finder._find_networks(make_config(), "8.8.8.8")
            self.assertEqual([str(one) for one in networks], ["192.168.7.0/24"])

    def test_tells_what_is_there(self) -> None:
        web, other = self.start_web("Home Assistant"), self.start_web("Something")
        self.assertEqual(
            finder._ask_home_assistant("127.0.0.1", web), f"http://127.0.0.1:{web}"
        )
        self.assertIsNone(finder._ask_home_assistant("127.0.0.1", other))
        self.assertIs(
            finder._ask_broker("127.0.0.1", self.start_broker(RealBroker)), False
        )
        self.assertIs(
            finder._ask_broker("127.0.0.1", self.start_broker(StrictBroker)), True
        )
        self.assertIsNone(finder._ask_broker("127.0.0.1", web))

    def test_finds_both_once(self) -> None:
        web, broker = self.start_web("Home Assistant"), self.start_broker(StrictBroker)

        with (
            patch.object(finder, "HOME_ASSISTANT_PORT", web),
            patch.object(finder, "MQTT_PORT", broker),
            patch.object(finder, "_find_networks", lambda *_: []),
            patch.object(
                finder,
                "_look_up_names",
                lambda: {"localhost": "127.0.0.1", "127.0.0.1": "127.0.0.1"},
            ),
        ):
            found = find(make_config(), None)

        self.assertEqual(found.home_assistants, [f"http://localhost:{web}"])
        self.assertEqual(found.brokers, [Broker("localhost", broker, True)])

    def test_tries_a_broker(self) -> None:
        port = self.start_broker(StrictBroker)
        web = self.start_web("Home Assistant")

        with socket.create_server(("127.0.0.1", 0)) as server:
            closed = server.getsockname()[1]

        with patch.object(finder, "TEST_TIMEOUT", 2.0):
            for settings, result in (
                ({"port": port, "user": "a", "password": "secret"}, "fine"),
                ({"port": port, "user": "a", "password": "wrong"}, "login"),
                ({"port": port}, "login"),
                ({"port": closed}, "unreachable"),
                ({"port": web}, "silent"),
            ):
                config = MqttConfig(host="127.0.0.1", **settings)
                self.assertEqual(test_broker(config, True), result, settings)

            config = MqttConfig(host="8.8.8.8")
            self.assertEqual(test_broker(config, True), "offline")


if __name__ == "__main__":
    unittest.main()
