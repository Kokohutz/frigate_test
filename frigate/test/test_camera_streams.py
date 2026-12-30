"""Tests for the search for the streams of a camera, with pretend cameras."""

import asyncio
import json
import re
import subprocess
import unittest
from hashlib import md5
from typing import Any
from unittest.mock import patch

from frigate.camera_finder import streams
from frigate.camera_finder.streams import Stream, Wish, choose, find_streams
from frigate.config.camera.ffmpeg import FfmpegConfig
from frigate.util.builtin import escape_special_characters
from frigate.util.rtsp import describe, is_rtsp

HOST = "127.0.0.9"
PASSWORD = "p#a/s@s 1%"


def _md5(text: str) -> str:
    return md5(text.encode()).hexdigest()


class Camera:
    """Has some streams, and counts how often it was asked."""

    def __init__(self, paths: dict[str, tuple[int, int]], any_path: bool = False):
        self.paths = paths
        self.any_path = any_path
        self.hangs_up = False
        self.needs_login = True
        self.asked: list[str] = []
        self.refused = 0

    async def __aenter__(self) -> "Camera":
        self.server = await asyncio.start_server(self._talk, HOST, 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *_: object) -> None:
        self.server.close()

    async def _talk(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            while head := (await reader.readuntil(b"\r\n\r\n")).decode():
                answer = self._answer(head)

                if self.hangs_up and "404" in answer:
                    break

                writer.write(answer.encode())
                await writer.drain()
        except (EOFError, OSError):
            pass
        finally:
            writer.close()

    def _answer(self, head: str) -> str:
        if head.startswith("OPTIONS"):
            return "RTSP/1.0 200 OK\r\nCSeq: 1\r\n\r\n"

        address = head.split(" ")[1]
        path = re.sub(r"^rtsp://[^/]+", "", address)

        if self.needs_login:
            right = _md5(
                f"{_md5(f'admin:cam:{PASSWORD}')}:abc:{_md5(f'DESCRIBE:{address}')}"
            )

            if f'response="{right}"' not in head:
                self.refused += "Authorization" in head
                return (
                    "RTSP/1.0 401 Unauthorized\r\nCSeq: 1\r\n"
                    'WWW-Authenticate: Digest realm="cam", nonce="abc"\r\n\r\n'
                )

        self.asked.append(path)
        size = self.paths.get(path)

        if size is None and self.any_path:
            size = next(iter(self.paths.values()))

        if size is None:
            return "RTSP/1.0 404 Not Found\r\nCSeq: 2\r\n\r\n"

        text = (
            "v=0\r\nm=video 0 RTP/AVP 96\r\na=rtpmap:96 H264/90000\r\n"
            f"a=fmtp:96 packetization-mode=1;sprop-parameter-sets={size[0]}\r\n"
        )
        return f"RTSP/1.0 200 OK\r\nContent-Length: {len(text)}\r\n\r\n{text}"


class TestFindStreams(unittest.IsolatedAsyncioTestCase):
    async def _find(
        self,
        camera: Camera,
        onvif: dict[str, Any] | None = None,
        user: str = "admin",
        password: str = PASSWORD,
        **wish: Any,
    ) -> list[dict[str, Any]]:
        self.opened: list[str] = []

        def ffprobe(_: Any, url: str, detailed: bool) -> Any:
            self.opened.append(url)
            path = re.sub(r"^\w+://(.*@)?[^/]+", "", url)
            size = camera.paths.get(path) or (
                next(iter(camera.paths.values())) if camera.any_path else None
            )

            if size is None:
                return subprocess.CompletedProcess([], 1, b"", b"404 Not Found")

            tracks = [
                {
                    "codec_type": "video",
                    "codec_name": "h264",
                    "width": size[0],
                    "height": size[1],
                    "avg_frame_rate": "15/1",
                },
                {"codec_type": "audio", "codec_name": "pcm_alaw"},
            ]
            return subprocess.CompletedProcess(
                [], 0, json.dumps({"streams": tracks}).encode(), b""
            )

        async def ask_onvif(_: int) -> dict[str, Any]:
            return onvif or {"success": False}

        with (
            patch.object(streams, "RTSP_PORTS", (camera.port,)),
            patch.object(streams, "MORE_PORTS", ()),
            patch("frigate.camera_finder.FIRST_PORTS", ()),
            patch.object(streams, "ffprobe_stream", ffprobe),
        ):
            return [
                event
                async for event in find_streams(
                    FfmpegConfig(),
                    Wish(HOST, user=user, password=password, **wish),
                    ask_onvif,
                )
            ]

    async def test_uses_what_the_camera_tells(self) -> None:
        async with Camera({"/a": (3840, 2160), "/b": (1280, 720)}) as camera:
            events = await self._find(
                camera,
                {
                    "success": True,
                    "manufacturer": "Nobody",
                    "model": "X",
                    "rtsp_candidates": [
                        {
                            "source": "GetStreamUri",
                            "uri": f"rtsp://admin:{PASSWORD}@{HOST}:{camera.port}/{path}",
                        }
                        for path in "ab"
                    ],
                },
            )
            done = events[-1]["done"]
            self.assertTrue(done["record"].endswith("/a"))
            self.assertTrue(done["detect"].endswith("/b"))
            # that was enough
            self.assertEqual(camera.asked, ["/a", "/b"])
            self.assertEqual(camera.refused, 0)

    async def test_finds_the_streams_of_its_make(self) -> None:
        paths = {"/stream1": (2560, 1440), "/stream2": (640, 360)}

        async with Camera(paths) as camera:
            events = await self._find(
                camera,
                {
                    "success": True,
                    "manufacturer": "tp-link",
                    "model": "Tapo C225",
                    "rtsp_candidates": [],
                },
            )
            self.assertEqual(camera.asked, ["/stream1", "/stream2"])
            self.assertIn({"make": "tplink"}, events)
            self.assertEqual(events[-1]["done"]["trouble"], None)
            # as ffmpeg takes it, which gets it escaped
            self.assertEqual(
                events[-1]["done"]["record"],
                f"rtsp://admin:{PASSWORD}@{HOST}:{camera.port}/stream1",
            )

    async def test_guesses_if_nobody_knows_it(self) -> None:
        paths = {"/Streaming/Channels/102": (704, 480), "/live/main": (1920, 1080)}

        async with Camera(paths) as camera:
            done = (await self._find(camera))[-1]["done"]
            self.assertTrue(done["record"].endswith("/live/main"))
            self.assertTrue(done["detect"].endswith("/102"))

    async def test_a_camera_that_hangs_up(self) -> None:
        async with Camera({"/live/main": (1920, 1080)}) as camera:
            camera.hangs_up = True
            done = (await self._find(camera))[-1]["done"]
            self.assertTrue(done["record"].endswith("/live/main"))

    async def test_one_stream_does_it_all(self) -> None:
        async with Camera({"/11": (1920, 1080)}) as camera:
            done = (await self._find(camera))[-1]["done"]
            self.assertEqual(done["record"], done["detect"])

    async def test_same_video_whatever_is_asked(self) -> None:
        async with Camera({"/": (1920, 1080)}, any_path=True) as camera:
            events = await self._find(camera)
            self.assertEqual(sum("stream" in event for event in events), 1)
            self.assertEqual(len(self.opened), 1)

    async def test_a_wrong_password_does_not_lock_the_camera(self) -> None:
        async with Camera({"/stream1": (1920, 1080)}) as camera:
            events = await self._find(camera, password="wrong")
            self.assertEqual(events[-1], {"done": {"trouble": "refused"}})
            self.assertLessEqual(camera.refused, 2)
            self.assertEqual(self.opened, [])

    async def test_asks_for_a_login(self) -> None:
        async with Camera({"/stream1": (1920, 1080)}) as camera:
            events = await self._find(camera, user="", password="")
            self.assertEqual(events[-1], {"done": {"trouble": "login_needed"}})
            self.assertEqual(camera.refused, 0)

    async def test_without_a_login(self) -> None:
        async with Camera({"/stream1": (1920, 1080)}) as camera:
            camera.needs_login = False
            events = await self._find(camera, user="", password="")
            self.assertEqual(
                events[-1]["done"]["record"], f"rtsp://{HOST}:{camera.port}/stream1"
            )

    async def test_tells_why_there_is_nothing(self) -> None:
        async with Camera({}) as camera:
            events = await self._find(camera)
            self.assertEqual(events[-1], {"done": {"trouble": "no_video"}})

        events = await self._find(camera)
        self.assertEqual(events[-1], {"done": {"trouble": "unreachable"}})

    async def test_an_address_that_somebody_knows(self) -> None:
        async with Camera({"/mine": (1280, 720)}) as camera:
            url = f"rtsp://{HOST}:{camera.port}/mine"
            events = await self._find(camera, url=url)
            self.assertEqual(self.opened, [url])
            self.assertEqual(events[-1]["done"]["detect"], url)

    async def test_something_else_is_listening(self) -> None:
        async def talk(reader: Any, writer: asyncio.StreamWriter) -> None:
            await reader.readuntil(b"\r\n\r\n")
            writer.write(b"HTTP/1.1 400 Bad Request\r\n\r\n")
            writer.close()

        async with await asyncio.start_server(talk, HOST, 0) as server:
            port = server.sockets[0].getsockname()[1]
            self.assertFalse(await is_rtsp(HOST, port))

            with self.assertRaises(ValueError):
                await describe(HOST, port, "/")


class TestLogin(unittest.TestCase):
    def test_ffmpeg_gets_every_password(self) -> None:
        for password, escaped in (("a b", "a%20b"), ("a+b/@c", "a%2Bb%2F%40c")):
            self.assertEqual(
                escape_special_characters(f"rtsp://me:{password}@cam/1"),
                f"rtsp://me:{escaped}@cam/1",
            )


class TestChoose(unittest.TestCase):
    def _choose(self, *sizes: tuple[int, int]) -> tuple[int, int]:
        found = [Stream(str(size), *size, 15, "h264", None) for size in sizes]
        record, detect = choose(found)
        return record.width, detect.width

    def test_takes_the_sharpest_and_a_small_one(self) -> None:
        self.assertEqual(self._choose((640, 360), (3840, 2160)), (3840, 640))
        self.assertEqual(
            self._choose((3840, 2160), (640, 360), (1280, 720)), (3840, 1280)
        )
        self.assertEqual(
            self._choose((3840, 2160), (2560, 1440), (704, 480)), (3840, 704)
        )

    def test_too_small_to_see_somebody(self) -> None:
        self.assertEqual(self._choose((1920, 1080), (320, 240)), (1920, 1920))


if __name__ == "__main__":
    unittest.main()
