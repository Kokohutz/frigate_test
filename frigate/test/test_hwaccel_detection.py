"""Tests for finding out whether the hardware can decode video."""

import unittest
from unittest.mock import MagicMock, patch

import requests

from frigate.const import FFMPEG_HWACCEL_NVIDIA, FFMPEG_HWACCEL_VAAPI
from frigate.util import services


class TestAutoDetectHwaccel(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(patch.object(services, "_detected_hwaccel", None))
        self.get = self.enterContext(patch.object(services.requests, "get"))

    def answer(self, *names: str, status: int = 200) -> MagicMock:
        """What go2rtc says, the hardware that works being named."""
        return MagicMock(
            status_code=status,
            json=lambda: {
                "sources": [
                    {
                        "name": "OK" if name in names else "ERROR",
                        "url": f"ffmpeg:...#video=h264#hardware={name}",
                    }
                    for name in ("vaapi", "cuda")
                ]
            },
        )

    def test_what_works_is_used(self) -> None:
        for names, expected in (
            (("vaapi",), FFMPEG_HWACCEL_VAAPI),
            (("cuda",), FFMPEG_HWACCEL_NVIDIA),
            (("vaapi", "cuda"), FFMPEG_HWACCEL_NVIDIA),
            ((), ""),
        ):
            with self.subTest(names=names):
                services._detected_hwaccel = None
                self.get.return_value = self.answer(*names)

                self.assertEqual(services.auto_detect_hwaccel(), expected)

    def test_is_asked_only_once(self) -> None:
        for names, expected in ((("vaapi",), FFMPEG_HWACCEL_VAAPI), ((), "")):
            with self.subTest(names=names):
                services._detected_hwaccel = None
                self.get.reset_mock()
                self.get.return_value = self.answer(*names)

                results = {services.auto_detect_hwaccel() for _ in range(5)}

                self.assertEqual(results, {expected})
                self.assertEqual(self.get.call_count, 1)

    def test_is_asked_again_if_there_was_no_answer(self) -> None:
        self.get.side_effect = [
            requests.ConnectionError(),
            requests.Timeout(),
            self.answer("vaapi", status=500),
            self.answer("vaapi"),
        ]

        results = [services.auto_detect_hwaccel() for _ in range(6)]

        self.assertEqual(results, ["", "", "", *[FFMPEG_HWACCEL_VAAPI] * 3])

    def test_a_slow_server_gets_the_time_it_needs(self) -> None:
        self.get.return_value = self.answer()

        services.auto_detect_hwaccel()

        _, answer_timeout = self.get.call_args.kwargs["timeout"]
        self.assertGreaterEqual(answer_timeout, 10)


if __name__ == "__main__":
    unittest.main()
