"""Tests for what the tune-up recommends, and how much it says that would save."""

import unittest
from typing import Any
from unittest.mock import patch

from frigate.config import CameraConfig, FrigateConfig
from frigate.tune_up.advice import Advice, CameraFacts, Kind, advise


def camera(detect: dict[str, Any] | None = None, **options: Any) -> CameraConfig:
    """Set up a camera with the CPU saver on, unless said otherwise."""
    detect = {"enabled": True, "width": 640, "height": 360, **(detect or {})}
    detect["cpu_saver"] = {"enabled": True, **detect.get("cpu_saver", {})}

    # a camera can only have these if they're there at all
    readers = {k: options[k] for k in ("lpr", "face_recognition") if k in options}

    with patch("frigate.config.config.auto_detect_hwaccel", return_value=""):
        return FrigateConfig(
            mqtt={"enabled": False},
            **readers,
            cameras={
                "yard": {
                    "ffmpeg": {"inputs": [{"path": "rtsp://a/b", "roles": ["detect"]}]},
                    "detect": detect,
                    **options,
                }
            },
        ).cameras["yard"]


def facts(config: CameraConfig | None = None, **known: Any) -> CameraFacts:
    """Get what is known about a camera with a small stream that rests when it can."""
    usual: dict[str, Any] = {
        "on_cpu": True,
        "is_elastic": True,
        "video": 3.0,
        "look": 6.0,
        "follow": 1.5,
        "awake_cost": 4.0,
        "keyframe_interval": 1.0,
        "quiet": 0.8,
        "width": 640,
        "height": 360,
        "fps": 10.0,
    }
    return CameraFacts(config=config or camera(), **{**usual, **known})


class TestAdvice(unittest.TestCase):
    def only(self, *cameras: CameraFacts) -> Advice:
        advice = advise(list(cameras))
        self.assertEqual(len(advice), 1, advice)
        return advice[0]

    def test_a_camera_that_is_set_up_well(self) -> None:
        self.assertEqual(advise([facts()]), [])

    def test_the_cpu_saver_is_off(self) -> None:
        config = camera({"cpu_saver": {"enabled": False, "rest": True}})
        advice = self.only(facts(config))

        self.assertEqual((advice.id, advice.kind), ("saver:yard", Kind.SAVER))
        self.assertAlmostEqual(advice.saves, 3.6)
        self.assertEqual(advice.settings, {"detect": {"cpu_saver": {"enabled": True}}})
        self.assertFalse(advice.needs_restart)

        # with an accelerator there's nothing to gain
        self.assertEqual(advise([facts(config, on_cpu=False)]), [])

    def test_all_of_the_cpu_saver_is_off(self) -> None:
        config = camera({"cpu_saver": {"enabled": False}})

        # resting pays with an accelerator, too
        for on_cpu, kinds in ((True, [Kind.REST, Kind.SAVER]), (False, [Kind.REST])):
            with self.subTest(on_cpu=on_cpu):
                advice = advise([facts(config, on_cpu=on_cpu)])

                self.assertEqual(sorted(item.kind for item in advice), kinds)

    def test_a_camera_that_may_not_rest(self) -> None:
        config = camera({"cpu_saver": {"rest": False}})
        advice = self.only(facts(config))

        self.assertEqual(advice.kind, Kind.REST)
        self.assertEqual(advice.settings, {"detect": {"cpu_saver": {"rest": True}}})
        # 80 % of the time, 4 % of a core for the video drop to 1.45 %, and most of the
        # 1.5 % for following things
        self.assertAlmostEqual(advice.saves, 0.8 * (4 - 1.45 + 1.5 * 0.8))

        # if it never could, only ffmpeg knows how often there are complete pictures
        unknown = self.only(facts(config, keyframe_interval=0.0, awake_cost=0.0))
        self.assertAlmostEqual(unknown.saves, 0.8 * (3 - 1.15 + 1.5 * 0.8))

        # it couldn't rest anyway, or there's always something going on
        self.assertEqual(advise([facts(config, keyframe_interval=8.0)]), [])
        self.assertEqual(advise([facts(config, quiet=0.05)]), [])
        self.assertEqual(advise([facts(config, quiet=None)]), [])

        for hwaccel_args, could_rest in (
            ("preset-vaapi", True),
            ("-hwaccel vaapi", False),
        ):
            with self.subTest(hwaccel_args=hwaccel_args):
                config = camera(
                    {"cpu_saver": {"rest": False}},
                    ffmpeg={
                        "hwaccel_args": hwaccel_args,
                        "inputs": [{"path": "rtsp://a/b", "roles": ["detect"]}],
                    },
                )
                self.assertEqual(bool(advise([facts(config)])), could_rest)

    def test_a_camera_that_has_to_wait_a_bit_longer(self) -> None:
        for interval, delay in ((1.4, 1.5), (2.0, 2.0), (2.05, 2.0), (3.3, 3.5)):
            with self.subTest(interval=interval):
                advice = self.only(
                    facts(obstacle="keyframes", keyframe_interval=interval)
                )

                self.assertEqual(advice.kind, Kind.DELAY)
                self.assertEqual(
                    advice.settings, {"detect": {"cpu_saver": {"max_delay": delay}}}
                )
                self.assertEqual(advice.params["new_delay"], delay)
                self.assertEqual(advice.params["delay"], 1.0)

    def test_complete_pictures_are_too_rare(self) -> None:
        advice = self.only(facts(obstacle="keyframes", keyframe_interval=10.0))

        self.assertEqual(advice.kind, Kind.KEYFRAMES)
        self.assertIsNone(advice.settings)
        self.assertEqual(advice.params, {"interval": 10.0, "fps": 10})

    def test_what_else_keeps_a_camera_awake_is_no_reason(self) -> None:
        for obstacle in ("autotracking", "hardware", "arguments", "decoder", "replay"):
            with self.subTest(obstacle=obstacle):
                self.assertEqual(advise([facts(obstacle=obstacle, quiet=None)]), [])

    def test_more_pictures_than_detection_needs(self) -> None:
        advice = self.only(facts(camera({"fps": 10}), look=8.0, follow=3.0))

        self.assertEqual(advice.kind, Kind.DETECT_FPS)
        self.assertAlmostEqual(advice.saves, 0.5 * (3 + 0.5 * 8))
        self.assertEqual(advice.settings, {"detect": {"fps": 5}})
        self.assertTrue(advice.needs_restart)

    def test_a_stream_that_is_too_large(self) -> None:
        large = {"width": 2560, "height": 1440, "fps": 20.0, "video": 25.0}
        advice = self.only(facts(**large))

        self.assertEqual(advice.kind, Kind.STREAM)
        # which one to use instead has to be found out first
        self.assertIsNone(advice.settings)
        self.assertTrue(20 < advice.saves < 24, advice.saves)

        found = self.only(facts(**large, has_looked=True, smaller=(1280, 720, 15.0)))
        self.assertEqual(found.settings, {})
        self.assertEqual(
            found.params,
            {
                "width": 2560,
                "height": 1440,
                "detect_width": 640,
                "detect_height": 360,
                "has_looked": True,
                "new_width": 1280,
                "new_height": 720,
            },
        )
        self.assertTrue(15 < found.saves < advice.saves, found.saves)

    def test_faces_and_plates_need_the_large_stream(self) -> None:
        large = {"width": 2560, "height": 1440, "fps": 15.0, "video": 25.0}
        size = {"width": 1280, "height": 720}

        for options in (
            {"lpr": {"enabled": True}},
            {"face_recognition": {"enabled": True}},
            {"type": "lpr"},
        ):
            with self.subTest(options=options):
                config = camera(size, **options)
                small = {"has_looked": True, "smaller": (640, 360, 15.0)}
                self.assertEqual(advise([facts(config, **large)]), [])
                self.assertEqual(advise([facts(config, **large, **small)]), [])

                # detection gets as many pixels from this one
                enough = {"has_looked": True, "smaller": (1280, 720, 15.0)}
                self.only(facts(config, **large, **enough))
                self.only(facts(camera(**options), **large))

        # it takes a few more pictures to read the plate of a car that passes by
        config = camera({"fps": 10}, lpr={"enabled": True})
        self.assertEqual(advise([facts(config, look=8.0, follow=3.0)]), [])

    def test_there_is_no_smaller_stream(self) -> None:
        large = {"width": 1920, "height": 1080, "video": 16.0, "quiet": 0.5}
        stream, fps = advise(
            [facts(**large, fps=25.0, awake_cost=20.0, has_looked=True)]
        )

        # maybe somebody knows better
        self.assertEqual(stream.kind, Kind.STREAM)
        self.assertIsNone(stream.settings)
        self.assertNotIn("new_width", stream.params)
        # it helps to send fewer pictures, too
        self.assertEqual(fps.kind, Kind.CAMERA_FPS)
        self.assertAlmostEqual(fps.saves, 0.5 * 20 * 0.6)
        self.assertIsNone(fps.settings)
        self.assertEqual(fps.params, {"fps": 25, "new_fps": 10, "is_recorded": True})

        self.only(facts(**large, fps=15.0, has_looked=True))

    def test_a_small_stream_with_many_pictures(self) -> None:
        inputs = [{"path": "rtsp://a/b", "roles": ["record", "detect"]}]
        config = camera(
            {"fps": 12},
            ffmpeg={"inputs": inputs},
            record={"enabled": True},
            lpr={"enabled": True},
        )
        advice = self.only(facts(config, fps=30.0, quiet=None))

        self.assertEqual(advice.kind, Kind.CAMERA_FPS)
        # those that detection wants have to come from somewhere
        self.assertEqual(advice.params, {"fps": 30, "new_fps": 12, "is_recorded": True})

    def test_a_large_stream_that_is_wanted(self) -> None:
        """Somebody who has detection look at more gets a hint only if it's a lot."""
        config = camera({"width": 1280, "height": 720})
        size = {"width": 1280, "height": 720, "fps": 15.0, "video": 6.0}
        self.assertEqual(self.only(facts(config, **size)).kind, Kind.STREAM)

        size = {"width": 800, "height": 600, "fps": 15.0, "video": 3.5}
        config = camera({"width": 800, "height": 600})
        self.assertEqual(advise([facts(config, **size)]), [])

    def test_a_stream_that_is_left_to_a_graphics_chip(self) -> None:
        large = {"width": 3840, "height": 2160, "fps": 25.0, "video": 8.0}
        advice = self.only(facts(**large, obstacle="hardware", has_looked=True))

        self.assertEqual(advice.kind, Kind.STREAM)
        # a small one takes about 1.7 % of a core instead of 8 %. The camera can rest
        # then, and one more connection takes a bit, too
        small = 0.6 + 0.33 * 640 * 360 * 15 / 1e6
        rests = 0.8 * (small - (0.25 + 0.3 * small) + 1.5 * 0.8)
        self.assertAlmostEqual(advice.saves, 8 - small + rests - 0.3)

        # it doesn't get any better if the stream is small already
        self.assertEqual(advise([facts(obstacle="hardware", fps=30.0)]), [])

    def test_ffmpeg_doesnt_tell_how_large_the_stream_is(self) -> None:
        unknown = {"width": 0, "height": 0, "fps": 0.0, "quiet": None}
        advice = self.only(facts(**unknown, obstacle="arguments", video=9.0))

        self.assertEqual(advice.kind, Kind.STREAM)
        self.assertEqual(advise([facts(**unknown, video=2.0)]), [])

    def test_a_model_for_one_size_of_picture(self) -> None:
        advice = self.only(
            facts(is_elastic=False, look=20.0), facts(is_elastic=False, look=10.0)
        )

        self.assertEqual((advice.id, advice.camera), ("model", None))
        self.assertAlmostEqual(advice.saves, 18)

    def test_cameras_that_are_off_dont_matter(self) -> None:
        large = {"width": 1920, "height": 1080, "video": 16.0}

        self.assertEqual(advise([facts(camera(enabled=False), **large)]), [])
        self.assertEqual(advise([facts(camera({"enabled": False}), **large)]), [])

    def test_what_saves_most_comes_first(self) -> None:
        advice = advise(
            [
                facts(camera({"fps": 10}), width=1920, height=1080, video=16.0),
                facts(obstacle="keyframes", keyframe_interval=2.0),
            ]
        )

        self.assertEqual(
            [item.kind for item in advice], [Kind.STREAM, Kind.DELAY, Kind.DETECT_FPS]
        )
        self.assertEqual(
            sorted((item.saves for item in advice), reverse=True),
            [item.saves for item in advice],
        )


if __name__ == "__main__":
    unittest.main()
