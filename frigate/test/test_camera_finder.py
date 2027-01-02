"""Tests for looking for cameras in the network."""

import asyncio
import ipaddress
import socket
import time
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from frigate import camera_finder
from frigate.api import camera_finder as api
from frigate.api.auth import get_current_user
from frigate.camera_finder import (
    FoundCamera,
    FoundCameras,
    discovery,
    find_cameras,
    find_cameras_in,
    split_networks,
)
from frigate.camera_finder.discovery import About, read
from frigate.camera_finder.makes import recognize
from frigate.config import FrigateConfig
from frigate.test.fake_cameras import FakeCamera
from frigate.util import network_scan
from frigate.util.network_scan import find_camera_hosts, find_networks, knock

HOME = [ipaddress.IPv4Network("127.0.7.0/28")]
RTSP, OTHER_RTSP, REOLINK, ONVIF, OTHER_ONVIF, DISCOVERY, TAPO = range(47310, 47317)


def make_config(**more) -> FrigateConfig:
    def make_camera(path: str, **more) -> dict:
        return {
            "ffmpeg": {"inputs": [{"path": path, "roles": ["detect"]}]},
            "detect": {"width": 640, "height": 360},
            **more,
        }

    return FrigateConfig(
        mqtt={"enabled": False},
        go2rtc={
            "streams": {
                "yard": ["rtsp://user:p%40ss@127.0.7.2:554/a"],
                "gate": "ffmpeg:rtsp://192.168.8.9/b#video=h264",
                "unused": ["rtsp://192.168.9.9/c", "echo:curl http://a.b/", "door"],
            }
        },
        cameras={
            "door": make_camera("rtsp://user:p%40ss@192.168.7.30:554/a"),
            "yard": make_camera("rtsp://127.0.0.1:8554/yard"),
            "yard_wide": make_camera(
                "rtsp://127.0.0.1:8554/gate?video", onvif={"host": "127.0.7.2"}
            ),
        },
        **more,
    )


class TestCameraFinder(unittest.TestCase):
    def setUp(self) -> None:
        for target, name, value in (
            (camera_finder, "RTSP_PORTS", (RTSP, OTHER_RTSP)),
            (camera_finder, "REOLINK_PORT", REOLINK),
            (camera_finder, "ONVIF_PORTS", (ONVIF, OTHER_ONVIF)),
            (camera_finder, "TAPO_PORT", TAPO),
            (camera_finder, "FIRST_PORTS", (RTSP, OTHER_RTSP, REOLINK, TAPO)),
            (camera_finder, "NEARBY", 0.3),
            (discovery, "PORT", DISCOVERY),
            (discovery, "is_at_home", lambda _: True),
            (discovery, "find_own_addresses", lambda: []),
        ):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def make_device(self, number: int) -> FakeCamera:
        device = FakeCamera(f"127.0.7.{number}")
        self.addCleanup(device.stop)
        return device

    def look(self) -> list[FoundCamera]:
        return find_cameras_in(make_config(), HOME).cameras

    def test_camera_that_answers_to_everything(self) -> None:
        device = self.make_device(3)
        device.offer_rtsp(RTSP, "IP Camera(G6822)")
        device.offer_discovery(
            "onvif://www.onvif.org/name/HIKVISION%20DS-2CD2042 "
            "onvif://www.onvif.org/hardware/DS-2CD2042",
            f"http://169.254.1.1/onvif http://{device.host}:{ONVIF}/onvif",
            port=DISCOVERY,
        )
        self.assertEqual(
            self.look(),
            [
                FoundCamera(
                    device.host,
                    "HIKVISION DS-2CD2042",
                    "DS-2CD2042",
                    "hikvision",
                    ONVIF,
                    RTSP,
                )
            ],
        )

    def test_newer_camera_that_only_answers_to_the_second_question(self) -> None:
        device = self.make_device(3)
        device.offer_discovery(
            "onvif://www.onvif.org/name/Tapo",
            f"http://{device.host}/onvif",
            kind="ver10/device/wsdl",
            port=DISCOVERY,
        )
        self.assertEqual(
            self.look(),
            [FoundCamera(device.host, "Tapo", make="tplink", onvif_port=80)],
        )

    def test_camera_without_discovery(self) -> None:
        # some have it turned off, and then the doors are all there is
        device = self.make_device(4)
        device.offer_rtsp(OTHER_RTSP, "Login to 3J0123")
        device.offer_web_page(ONVIF)
        device.offer_onvif(OTHER_ONVIF)
        self.assertEqual(
            self.look(),
            [
                FoundCamera(
                    device.host,
                    make="dahua",
                    onvif_port=OTHER_ONVIF,
                    rtsp_port=OTHER_RTSP,
                )
            ],
        )

        # tells more than it has to
        other = self.make_device(5)
        other.offer_rtsp(RTSP, "/")
        other.offer_onvif(ONVIF, "onvif://www.onvif.org/name/Porch_cam")
        self.assertEqual(self.look()[1].name, "Porch cam")

    def test_reolink_with_its_doors_closed(self) -> None:
        self.make_device(5).offer_reolink(REOLINK)
        # the same door is also used by programs that have nothing to do with cameras
        self.make_device(6).offer_web_page(REOLINK)
        self.assertEqual(self.look(), [FoundCamera("127.0.7.5", make="reolink")])

    def test_tapo_with_its_doors_closed(self) -> None:
        # that's how they come out of the box
        self.make_device(5).offer_tapo(TAPO)
        self.make_device(6).offer_web_page(TAPO)
        self.assertEqual(self.look(), [FoundCamera("127.0.7.5", make="tplink")])

    def test_tapo_with_an_account(self) -> None:
        device = self.make_device(5)
        device.offer_tapo(TAPO)
        device.offer_rtsp(RTSP, "TP-LINK IP-Camera")
        device.offer_onvif(ONVIF)
        self.assertEqual(
            self.look(),
            [FoundCamera(device.host, make="tplink", onvif_port=ONVIF, rtsp_port=RTSP)],
        )

    def test_whatever_else_is_around(self) -> None:
        self.make_device(3).offer_go2rtc(OTHER_RTSP)
        self.make_device(4).offer_web_page(RTSP)
        self.make_device(5).offer_web_page(ONVIF)
        # a printer answers to the same kind of question
        self.make_device(6).offer_discovery("ldap:///x", "http://x/", port=DISCOVERY)
        self.assertEqual(self.look(), [])

    def test_new_ones_come_first(self) -> None:
        for number in (2, 10, 9):
            self.make_device(number).offer_rtsp(RTSP, "")

        self.assertEqual(
            [(camera.host, camera.added) for camera in self.look()],
            [
                ("127.0.7.9", []),
                ("127.0.7.10", []),
                ("127.0.7.2", ["yard", "yard_wide"]),
            ],
        )

    def test_never_tries_a_password(self) -> None:
        device = self.make_device(3)
        device.offer_rtsp(RTSP, "Login to 3J0123")
        device.offer_onvif(ONVIF)
        device.offer_reolink(REOLINK)
        device.offer_discovery("onvif://x", "", port=DISCOVERY)
        self.look()
        heard = b"\n".join(device.heard).lower()
        self.assertIn(b"describe", heard)
        self.assertIn(b"getsystemdateandtime", heard)

        for word in (b"authorization", b"password", b"username", b"security"):
            self.assertNotIn(word, heard)

    def test_containers_only_if_there_is_nothing_else(self) -> None:
        looked = []

        def look(config, networks, is_far=False) -> FoundCameras:
            looked.append([str(network) for network in networks])
            return FoundCameras([], [])

        config = FrigateConfig(mqtt={"enabled": False}, cameras={})

        with patch.object(camera_finder, "find_cameras_in", look):
            for own, hints in (
                (["172.18.0.5"], []),
                (["172.18.0.5"], ["192.168.1.7", "192.168.1.8", None, "8.8.8.8"]),
                (["172.18.0.5", "10.0.0.2"], []),
            ):
                with patch.object(
                    network_scan, "find_own_addresses", lambda own=own: own
                ):
                    find_cameras(config, hints)

        self.assertEqual(
            looked, [["172.18.0.0/24"], ["192.168.1.0/24"], ["10.0.0.0/24"]]
        )


class TestWhereToLook(unittest.TestCase):
    def test_cameras_that_are_there_already(self) -> None:
        self.assertEqual(
            find_camera_hosts(make_config()),
            {
                "door": ["192.168.7.30"],
                "yard": ["127.0.7.2"],
                "yard_wide": ["192.168.8.9", "127.0.7.2"],
                "": ["192.168.9.9"],
            },
        )

    def test_networks_of_everything_that_is_known(self) -> None:
        with patch.object(
            network_scan, "find_own_addresses", lambda: ["192.168.7.2", "10.0.0.2"]
        ):
            told, own = find_networks(make_config(), ["10.1.2.3", "8.8.8.8", None, ""])

        self.assertEqual(
            [str(network) for network in told],
            ["10.1.2.0/24", "192.168.7.0/24", "192.168.8.0/24", "192.168.9.0/24"],
        )
        self.assertEqual([str(network) for network in own], ["10.0.0.0/24"])

    def test_parts_of_larger_networks(self) -> None:
        for networks, parts in (
            (["192.168.5.0/24"], ["192.168.5.0/24"]),
            (["192.168.5.130/32"], ["192.168.5.0/24"]),
            (["10.5.0.0/23", "fd00::/64"], ["10.5.0.0/24", "10.5.1.0/24"]),
            (["10.0.0.0/8"], [f"10.0.{i}.0/24" for i in range(4)]),
            (["8.8.8.0/24"], []),
        ):
            self.assertEqual([str(one) for one in split_networks(networks)], parts)


class TestKnocking(unittest.TestCase):
    def setUp(self) -> None:
        # the system lets others in, even if nobody takes care of them
        self.open = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(self.open.close)
        self.door = self.open.getsockname()

        with socket.create_server(("127.0.0.1", 0)) as other:
            self.closed = other.getsockname()

    def test_open_and_closed(self) -> None:
        doors = [self.closed, self.door, ("localhost", self.door[1])]
        self.assertEqual(asyncio.run(knock(doors)), doors[1:])

    def test_computer_that_is_busy(self) -> None:
        async def knock_slowly() -> list[tuple[str, int]]:
            knocking = asyncio.create_task(knock([self.closed, self.door], 0.05))
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            # others get the CPU until the time is up
            time.sleep(0.1)
            return await knocking

        self.assertEqual(asyncio.run(knock_slowly()), [self.door])

    def test_nobody_answers(self) -> None:
        async def never(*_) -> None:
            await asyncio.sleep(60)

        async def wait() -> list[tuple[str, int]]:
            with patch.object(asyncio.get_running_loop(), "sock_connect", never):
                return await knock([self.door], 0.05)

        self.assertEqual(asyncio.run(wait()), [])


class TestReading(unittest.TestCase):
    def test_strange_answers(self) -> None:
        self.assertIsNone(read("<ProbeMatch>printer</ProbeMatch>", "10.0.0.1"))
        self.assertEqual(
            read(
                "<Scopes>onvif://www.onvif.org/name/%3Cb%3E%0A%00x"
                + "y" * 200
                + "</Scopes><XAddrs>http://[::1 http://10.0.0.1:x/ http://10.0.0.2/"
                "</XAddrs>",
                "10.0.0.1",
            ),
            About(name=("<b> x" + "y" * 200)[:80]),
        )
        # one that's behind https has no port that the wizard could use
        self.assertIsNone(
            read("onvif <a:XAddrs>https://10.0.0.1/</a:XAddrs>", "10.0.0.1").port
        )

    def test_makes(self) -> None:
        for names, words, make in (
            (["Amcrest", "IP5M-T1179E"], [], "dahua"),
            (["TP-IPC", "C200"], [], "tplink"),
            (["IPC-BO", "RLC-810A"], [], "reolink"),
            (["AXIS M1065-L"], [], "axis"),
            (["maxis"], [], None),
            ([], ["BC Streaming Media Server"], "reolink"),
            ([], ["Rtsp Server\nLogin to 4K0123"], "dahua"),
            ([], ["IP Camera(C1234)"], "hikvision"),
            (["Foscam"], ["IP Camera(C1234)"], "foscam"),
            ([], ["gortsplib", "ipcam"], None),
        ):
            self.assertEqual(recognize(names, words), make, (names, words))


class TestApi(unittest.TestCase):
    def setUp(self) -> None:
        app = FastAPI()
        app.include_router(api.router)
        app.frigate_config = make_config()
        self.role = "admin"

        async def get_user() -> dict[str, str]:
            return {"username": "x", "role": self.role}

        app.dependency_overrides[get_current_user] = get_user
        self.client = TestClient(app, base_url="http://192.168.1.9:8971")
        self.asked: list = []

        def look(config, networks, is_far=False) -> FoundCameras:
            self.asked.append(([str(one) for one in networks], is_far))
            return FoundCameras([FoundCamera("192.168.1.4")], ["192.168.1.0/24"])

        def look_around(config, hints) -> FoundCameras:
            self.asked.append(hints)
            return FoundCameras([], [])

        for name, value in (
            ("find_cameras_in", look),
            ("find_cameras", look_around),
        ):
            patcher = patch.object(api, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def ask(self, headers: dict[str, str] | None = None, **body):
        return self.client.post(
            "/cameras/find",
            json=body,
            headers={"remote-user": "x", "remote-role": self.role, **(headers or {})},
        )

    def test_uses_what_the_request_gives_away(self) -> None:
        answer = self.ask({"x-forwarded-for": "192.168.1.7, 172.18.0.1"})
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(self.asked, [["192.168.1.7", "192.168.1.9"]])

    def test_certain_network(self) -> None:
        for network in ("192.168.20.0/24", "192.168.20.7", " 192.168.20.1/24 "):
            answer = self.ask(network=network)
            self.assertEqual(answer.status_code, 200)
            self.assertEqual(self.asked.pop(), (["192.168.20.0/24"], False))

        self.assertEqual(answer.json()["cameras"][0]["host"], "192.168.1.4")
        self.assertEqual(answer.json()["cameras"][0]["added"], [])

        for network in (
            "8.8.8.0/24",
            "10.0.0.0/8",
            "127.0.0.1",
            "169.254.169.254",
            "192.168.0.0/15",
            "fd00::1",
            "cameras",
        ):
            self.assertEqual(self.ask(network=network).status_code, 422, network)

        self.assertEqual(self.asked, [])

    def test_behind_a_tunnel(self) -> None:
        class Manager:
            def get(self, name: str):
                if name != "cabin":
                    raise api.TunnelNotFound(name)

                return type("Tunnel", (), {"allowed_ips": ["192.168.50.0/24"]})

        with patch.object(api, "get_vpn_manager", Manager):
            self.assertEqual(self.ask(tunnel="cabin").status_code, 200)
            self.assertEqual(self.asked, [(["192.168.50.0/24"], True)])
            self.assertEqual(self.ask(tunnel="other").status_code, 404)

    def test_only_for_admins(self) -> None:
        self.role = "viewer"
        self.assertEqual(self.ask().status_code, 403)
        self.assertEqual(self.asked, [])


if __name__ == "__main__":
    unittest.main()
