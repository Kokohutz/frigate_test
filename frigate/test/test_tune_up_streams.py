"""Tests for finding the smaller stream that a camera offers."""

import json
import subprocess as sp
import unittest
from unittest.mock import patch

from frigate.config import FrigateConfig
from frigate.tune_up import streams
from frigate.tune_up.streams import (
    Stream,
    find_smaller_stream,
    probe,
    smaller_streams,
    stream_source,
)

LOGIN = "someone:main1stream=0@10.0.0.7"

# the large stream's address by brand, and where the smaller one is
ADDRESSES = {
    "Dahua": (
        "rtsp://{}:554/cam/realmonitor?channel=1&subtype=0",
        "rtsp://{}:554/cam/realmonitor?channel=1&subtype=1",
    ),
    "Dahua, with more options": (
        "rtsp://{}/cam/realmonitor?channel=3&subtype=0&unicast=true&proto=Onvif",
        "rtsp://{}/cam/realmonitor?channel=3&subtype=1&unicast=true&proto=Onvif",
    ),
    "Hikvision": (
        "rtsp://{}:554/Streaming/Channels/101",
        "rtsp://{}:554/Streaming/Channels/102",
    ),
    "Hikvision, one of many": (
        "rtsp://{}:554/ISAPI/Streaming/channels/1201",
        "rtsp://{}:554/ISAPI/Streaming/channels/1202",
    ),
    "Hikvision, older": (
        "rtsp://{}/h264/ch1/main/av_stream",
        "rtsp://{}/h264/ch1/sub/av_stream",
    ),
    "Reolink": (
        "rtsp://{}:554/h264Preview_01_main",
        "rtsp://{}:554/h264Preview_01_sub",
    ),
    "Reolink, newer": ("rtsp://{}/Preview_01_main", "rtsp://{}/Preview_01_sub"),
    "Reolink over HTTP": (
        "http://10.0.0.7/flv?port=1935&app=bcs&stream=channel0_main.bcs&user=a&password=b",
        "http://10.0.0.7/flv?port=1935&app=bcs&stream=channel0_sub.bcs&user=a&password=b",
    ),
    "Reolink over RTMP": (
        "rtmp://10.0.0.7/bcs/channel0_main.bcs?channel=0&stream=0&user=a&password=b",
        "rtmp://10.0.0.7/bcs/channel0_sub.bcs?channel=0&stream=1&user=a&password=b",
    ),
    "TP-Link": ("rtsp://{}:554/stream1", "rtsp://{}:554/stream2"),
    "Foscam": ("rtsp://{}:88/videoMain", "rtsp://{}:88/videoSub"),
    "Uniview": ("rtsp://{}/unicast/c1/s0/live", "rtsp://{}/unicast/c1/s1/live"),
    "Uniview, newer": ("rtsp://{}/media/video1", "rtsp://{}/media/video2"),
    "Vivotek": ("rtsp://{}/live.sdp", "rtsp://{}/live2.sdp"),
    "Vivotek, newer": ("rtsp://{}/live1s1.sdp", "rtsp://{}/live1s2.sdp"),
    "Axis": (
        "rtsp://{}/axis-media/media.amp?videocodec=h264&resolution=1920x1080",
        "rtsp://{}/axis-media/media.amp?videocodec=h264&resolution=640x360",
    ),
    "Axis, as it is": (
        "rtsp://{}/axis-media/media.amp",
        "rtsp://{}/axis-media/media.amp?resolution=640x360",
    ),
    "recorder": (
        "rtsp://10.0.0.7:554/user=admin&password=x&channel=1&stream=0.sdp?real_stream",
        "rtsp://10.0.0.7:554/user=admin&password=x&channel=1&stream=1.sdp?real_stream",
    ),
    "HiSilicon": ("rtsp://{}:554/11", "rtsp://{}:554/12"),
    "Yoosee": ("rtsp://{}:554/onvif1", "rtsp://{}:554/onvif2"),
    "Swann": ("rtsp://{}:554/ch01/0", "rtsp://{}:554/ch01/1"),
    "old UniFi": ("rtsp://{}:554/live/ch00_0", "rtsp://{}:554/live/ch00_1"),
    "Yi": ("rtsp://{}/ch0_0.h264", "rtsp://{}/ch0_1.h264"),
}


class TestAddresses(unittest.TestCase):
    def test_brands(self) -> None:
        for brand, (large, small) in ADDRESSES.items():
            with self.subTest(brand=brand):
                found = smaller_streams(large.format(LOGIN))

                self.assertEqual(found[0], small.format(LOGIN))
                self.assertNotIn(large.format(LOGIN), found)

    def test_the_small_stream_itself_has_none(self) -> None:
        for brand, (_, small) in ADDRESSES.items():
            if "Axis" in brand:
                # it sends whatever one asks for
                continue

            with self.subTest(brand=brand):
                self.assertNotIn(
                    small.format(LOGIN), smaller_streams(small.format(LOGIN))
                )

    def test_what_isnt_known(self) -> None:
        for path in (
            "rtsps://10.0.0.1:7441/mdpqVe7vXCGvHNNn?enableSrtp",
            "rtsp://10.0.0.1/domain",
            "rtsp://main:main@10.0.0.1/remains",
            "/media/clip_main.mp4",
            "tapo://secret@10.0.0.7/stream1",
            "",
        ):
            with self.subTest(path=path):
                self.assertEqual(smaller_streams(path), [])


class TestFindSmallerStream(unittest.TestCase):
    def config(self, path: str, go2rtc: dict | None = None) -> FrigateConfig:
        with patch("frigate.config.config.auto_detect_hwaccel", return_value=""):
            return FrigateConfig(
                mqtt={"enabled": False},
                go2rtc={"streams": go2rtc or {}},
                cameras={
                    "yard": {
                        "ffmpeg": {
                            "inputs": [{"path": path, "roles": ["detect", "record"]}]
                        },
                        "detect": {"width": 1280, "height": 720},
                    }
                },
            )

    def find(
        self,
        path: str,
        offered: dict[str, tuple[int, int, str]],
        go2rtc: dict | None = None,
    ) -> tuple[Stream | None, Stream | None]:
        """Look around at a camera that offers these streams, by address."""
        self.asked: list[str] = []

        def look(_: object, address: str) -> Stream | None:
            self.asked.append(address)
            width, height, codec = offered.get(address, (0, 0, ""))
            return Stream(address, 0, width, height, 15.0, codec) if width else None

        config = self.config(path, go2rtc)
        return find_smaller_stream(config, config.cameras["yard"], look)

    def test_the_first_one_that_is_good_enough(self) -> None:
        base = "rtsp://a:b@10.0.0.7/cam/realmonitor?channel=1&subtype="
        current, small = self.find(
            f"{base}0",
            {
                f"{base}0": (2560, 1440, "hevc"),
                f"{base}1": (640, 480, "h264"),
                f"{base}2": (1280, 720, "h264"),
            },
        )

        self.assertEqual(current.width, 2560)
        self.assertEqual((small.path, small.width), (f"{base}1", 640))
        self.assertEqual(self.asked, [f"{base}0", f"{base}1"])

    def test_a_tiny_one_is_only_taken_if_theres_no_better_one(self) -> None:
        base = "rtsp://a:b@10.0.0.7/Streaming/Channels/10"
        offered = {f"{base}1": (1920, 1080, "h264"), f"{base}2": (352, 288, "h264")}

        _, small = self.find(f"{base}1", offered)
        self.assertEqual(small.width, 352)

        offered[f"{base}3"] = (1280, 720, "h264")
        _, small = self.find(f"{base}1", offered)
        self.assertEqual((small.width, small.attempt), (1280, 1))

        offered = {f"{base}1": (1920, 1080, "h264"), f"{base}2": (176, 144, "h264")}
        _, small = self.find(f"{base}1", offered)
        self.assertIsNone(small)

    def test_a_camera_that_sends_the_same_for_every_address(self) -> None:
        base = "rtsp://a:b@10.0.0.7/stream"
        offered = {f"{base}{n}": (1920, 1080, "h264") for n in (1, 2)}
        current, small = self.find(f"{base}1", offered)

        self.assertIsNotNone(current)
        self.assertIsNone(small)

    def test_a_stream_that_takes_more_time_to_decode(self) -> None:
        base = "rtsp://a:b@10.0.0.7/stream"
        _, small = self.find(
            f"{base}1",
            {f"{base}1": (1920, 1080, "h264"), f"{base}2": (640, 360, "mjpeg")},
        )
        self.assertIsNone(small)

    def test_a_camera_that_is_off(self) -> None:
        path = "rtsp://a:b@10.0.0.7/stream1"

        self.assertEqual(self.find(path, {}), (None, None))
        self.assertEqual(self.asked, [path])

    def test_a_stream_that_go2rtc_passes_on(self) -> None:
        own = "rtsp://127.0.0.1:8554/yard"
        base = "rtsp://a:b@10.0.0.7/stream"
        offered = {own: (1920, 1080, "h264"), f"{base}2": (640, 360, "h264")}

        for source in (
            f"{base}1",
            f"ffmpeg:{base}1#video=copy#audio=aac",
            ["exec:something", f"{base}1#timeout=30"],
        ):
            with self.subTest(source=source):
                _, small = self.find(own, offered, {"yard": source})
                self.assertEqual(small.path, f"{base}2")

    def test_go2rtc_may_not_know_the_stream(self) -> None:
        for path in (
            "rtsp://127.0.0.1:8554/yard",
            "rtsp://10.0.0.7:8554/other",
            "rtsp://127.0.0.1:554/other",
        ):
            with self.subTest(path=path):
                self.assertEqual(stream_source({"other": "rtsp://a/b"}, path), path)

    def test_looking_takes_only_so_long(self) -> None:
        path = "rtsp://a:b@10.0.0.7/cam/realmonitor?channel=1&subtype=0"

        with patch.object(streams.time, "monotonic", side_effect=[0, 1, 30]):
            self.find(path, {path: (1920, 1080, "h264")})

        self.assertEqual(len(self.asked), 2)


class TestProbe(unittest.TestCase):
    def answer(self, output: object, code: int = 0) -> Stream | None:
        result = sp.CompletedProcess([], code, json.dumps(output).encode(), b"")

        with patch.object(streams, "ffprobe_stream", return_value=result):
            return probe(None, "rtsp://a/b")

    def test_video_is_found_between_other_streams(self) -> None:
        video = {
            "codec_type": "video",
            "codec_name": "h264",
            "width": 640,
            "height": 360,
            "avg_frame_rate": "30000/2002",
        }

        self.assertEqual(
            self.answer({"streams": [{"codec_type": "audio"}, video]}),
            Stream("rtsp://a/b", 0, 640, 360, 15.0, "h264"),
        )
        self.assertEqual(
            self.answer({"streams": [{**video, "avg_frame_rate": "0/0"}]}).fps, 0
        )

    def test_nothing_that_can_be_used(self) -> None:
        for output, code in (
            ({"streams": []}, 0),
            ({"streams": [{"codec_type": "audio"}]}, 0),
            ({"streams": [{"codec_type": "video", "codec_name": "h264"}]}, 0),
            ({}, 0),
            ({}, 1),
        ):
            with self.subTest(output=output, code=code):
                self.assertIsNone(self.answer(output, code))


if __name__ == "__main__":
    unittest.main()
