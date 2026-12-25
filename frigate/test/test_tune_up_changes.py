"""Tests for changing settings to save CPU time, and for going back."""

import os
import stat
import tempfile
import unittest
from typing import Any

from frigate.tune_up.advice import Kind
from frigate.tune_up.changes import (
    Change,
    ChangeLog,
    nested,
    use_smaller_stream,
    value_at,
    values_at,
)

LOGIN = "{FRIGATE_RTSP_USER}:{FRIGATE_RTSP_PASSWORD}"
LARGE = f"rtsp://{LOGIN}@10.0.0.7:554/Streaming/Channels/101"
SMALL = f"rtsp://{LOGIN}@10.0.0.7:554/Streaming/Channels/102"
RESTREAM = "rtsp://127.0.0.1:8554/yard"


def change(id: str = "delay:yard", **options: Any) -> Change:
    usual: dict[str, Any] = {
        "kind": Kind.DELAY,
        "camera": "yard",
        "params": {"delay": 1.0},
        "needs_restart": False,
        "changed_at": 1000.0,
        "cost_before": 9.0,
        "before": {"cameras.yard.detect.cpu_saver.max_delay": None},
        "after": {"cameras.yard.detect.cpu_saver.max_delay": 2.0},
    }
    return Change(id=id, **{**usual, **options})


class TestValues(unittest.TestCase):
    saved: dict[str, Any] = {
        "detect": {"fps": 5},
        "cameras": {"yard": {"detect": {"fps": 10, "cpu_saver": None}, "a.b": 1}},
    }

    def test_what_is_there_now(self) -> None:
        settings = {
            "cameras": {
                "yard": {"detect": {"fps": 5, "cpu_saver": {"max_delay": 2.0}}},
                "gate": {"detect": {"fps": 5}},
            }
        }

        self.assertEqual(
            values_at(self.saved, settings),
            {
                "cameras.yard.detect.fps": 10,
                "cameras.yard.detect.cpu_saver.max_delay": None,
                "cameras.gate.detect.fps": None,
            },
        )
        self.assertEqual(value_at(self.saved, r"cameras.yard.a\.b"), 1)

    def test_there_and_back(self) -> None:
        values = {"cameras.yard.detect.fps": 10, r"cameras.yard.a\.b": None}

        self.assertEqual(
            nested(values), {"cameras": {"yard": {"detect": {"fps": 10}, "a.b": None}}}
        )
        self.assertEqual(
            values_at(nested(values), nested(values)),
            values,
        )


class TestUseSmallerStream(unittest.TestCase):
    def use(self, inputs: list[dict[str, Any]], **options: Any) -> dict[str, Any]:
        """Get the settings for a camera with these inputs, and see that it isn't touched."""
        go2rtc = options.pop("go2rtc", {})
        self.saved = {
            "go2rtc": {"streams": go2rtc},
            "cameras": {"yard": {"ffmpeg": {"inputs": inputs}, **options}},
        }
        before = repr(self.saved)
        settings = use_smaller_stream(self.saved, "yard", 0, (640, 360), (1280, 720))
        self.assertEqual(repr(self.saved), before)
        return settings

    def test_one_stream_for_everything(self) -> None:
        settings = self.use([{"path": LARGE, "roles": ["record", "detect", "audio"]}])

        self.assertEqual(
            settings,
            {
                "ffmpeg": {
                    "inputs": [
                        {"path": LARGE, "roles": ["record", "audio"]},
                        # the password stays a name
                        {"path": SMALL, "roles": ["detect"]},
                    ]
                }
            },
        )

    def test_a_stream_for_detection_only(self) -> None:
        large = {
            "path": LARGE,
            "roles": ["detect"],
            "input_args": "preset-rtsp-udp",
            "hwaccel_args": "",
        }
        other = {"path": "rtsp://a/b", "roles": ["record"]}

        self.assertEqual(
            self.use([large, other])["ffmpeg"]["inputs"],
            [{**large, "path": SMALL}, other],
        )

    def test_the_smaller_stream_is_there_already(self) -> None:
        self.assertEqual(
            self.use(
                [
                    {"path": LARGE, "roles": ["record", "detect"]},
                    {"path": SMALL, "roles": ["record_sub"]},
                ]
            )["ffmpeg"]["inputs"],
            [
                {"path": LARGE, "roles": ["record"]},
                {"path": SMALL, "roles": ["record_sub", "detect"]},
            ],
        )
        self.assertEqual(
            self.use(
                [
                    {"path": LARGE, "roles": ["detect"]},
                    {"path": SMALL, "roles": ["record"]},
                ]
            )["ffmpeg"]["inputs"],
            [{"path": SMALL, "roles": ["record", "detect"]}],
        )

    def test_a_stream_from_go2rtc(self) -> None:
        large = {
            "path": RESTREAM,
            "roles": ["record", "detect"],
            "input_args": "preset-rtsp-restream",
        }

        # straight from the camera, as long as go2rtc doesn't have it
        self.assertEqual(
            self.use([dict(large)], go2rtc={"yard": [LARGE]})["ffmpeg"]["inputs"],
            [
                {**large, "roles": ["record"]},
                {"path": SMALL, "roles": ["detect"]},
            ],
        )
        self.assertEqual(
            self.use(
                [dict(large)],
                go2rtc={"yard": [LARGE, "ffmpeg:yard#audio=opus"], "yard_sub": SMALL},
            )["ffmpeg"]["inputs"],
            [
                {**large, "roles": ["record"]},
                {**large, "path": f"{RESTREAM}_sub", "roles": ["detect"]},
            ],
        )

    def test_a_stream_that_isnt_rtsp(self) -> None:
        source = "http://10.0.0.7/flv?app=bcs&stream=channel0_{}.bcs&user=a&password=b"
        settings = self.use(
            [{"path": RESTREAM, "roles": ["detect"]}],
            go2rtc={"yard": f"ffmpeg:{source.format('main')}#video=copy"},
        )

        self.assertEqual(
            settings["ffmpeg"]["inputs"],
            [
                {
                    "path": source.format("sub"),
                    "roles": ["detect"],
                    "input_args": "preset-http-reolink",
                }
            ],
        )

    def test_what_depends_on_the_size_changes_too(self) -> None:
        settings = self.use(
            [{"path": LARGE, "roles": ["detect"]}],
            detect={"width": 1280, "height": 720, "fps": 5},
            objects={
                "filters": {
                    "person": {"min_area": 8000, "max_area": 0.5, "threshold": 0.7},
                    "car": {"min_area": 0, "max_area": 100000},
                    "dog": None,
                }
            },
        )

        self.assertEqual(settings["detect"], {"width": 640, "height": 360})
        self.assertEqual(
            settings["objects"],
            {
                "filters": {
                    "person": {"min_area": 2000},
                    "car": {"max_area": 25000},
                }
            },
        )
        self.assertNotIn("zones", settings)

    def test_limits_from_elsewhere(self) -> None:
        saved = {
            # those for all cameras, some of which this one doesn't share
            "objects": {
                "filters": {
                    "person": {"min_area": 8000, "max_area": 90000},
                    "dog": {"min_area": 400},
                }
            },
            "cameras": {
                "yard": {
                    "ffmpeg": {"inputs": [{"path": LARGE, "roles": ["detect"]}]},
                    "objects": {"filters": {"person": {"min_area": 4000}}},
                    "zones": {
                        "door": {
                            "coordinates": "0,0,1,0,1,1",
                            "filters": {"person": {"min_area": 1000}},
                        },
                        "gate": {"coordinates": "0,0,1,0,1,1"},
                    },
                }
            },
        }
        settings = use_smaller_stream(saved, "yard", 0, (640, 360), (1280, 720))

        self.assertEqual(
            settings["objects"]["filters"],
            {
                "person": {"min_area": 1000, "max_area": 22500},
                "dog": {"min_area": 100},
            },
        )
        self.assertEqual(
            settings["zones"], {"door": {"filters": {"person": {"min_area": 250}}}}
        )
        # Frigate takes the size from the stream
        self.assertNotIn("detect", settings)

    def test_the_size_for_detection(self) -> None:
        def size(
            stream: tuple[int, int], detect: tuple[int, int]
        ) -> dict[str, int] | None:
            detect_size = {"width": detect[0], "height": detect[1]}
            saved = {
                "detect": detect_size,
                "objects": {"filters": {"person": {"min_area": 5000}}},
                "cameras": {
                    "yard": {
                        "ffmpeg": {"inputs": [{"path": LARGE, "roles": ["detect"]}]}
                    }
                },
            }
            settings = use_smaller_stream(saved, "yard", 0, stream, detect)
            self.assertEqual("objects" in settings, "detect" in settings)
            return settings.get("detect")

        # it was smaller all along
        self.assertIsNone(size((1280, 720), (640, 360)))
        self.assertIsNone(size((640, 360), (640, 360)))
        # a picture that was squeezed into the small stream keeps its proportions
        self.assertEqual(size((640, 480), (1280, 720)), {"width": 640, "height": 360})
        self.assertEqual(size((704, 576), (1920, 1080)), {"width": 704, "height": 396})

    def test_drawings_in_pixels_need_somebody_to_look(self) -> None:
        inputs = [{"path": LARGE, "roles": ["detect"]}]

        for options in (
            {"zones": {"door": {"coordinates": "0,461,300,0,1919,0"}}},
            {"zones": {"door": {"coordinates": ["0,461", "300,0", "1919,0"]}}},
            {"motion": {"mask": ["0,0,100,0,100,100"]}},
            {"motion": {"mask": {"tree": {"coordinates": "0,0,100,0,100,100"}}}},
            {"objects": {"filters": {"person": {"mask": "0,0,100,0,100,100"}}}},
        ):
            with self.subTest(options=options):
                self.assertIsNone(self.use(inputs, **options))

        for options in (
            {"zones": {"door": {"coordinates": "0,0.4,0.1,0,1,1"}}},
            {"motion": {"mask": {"tree": {"coordinates": "0,0,1,0,1,1"}}}},
            {"zones": None, "motion": {"threshold": 30}},
        ):
            with self.subTest(options=options):
                self.assertIsNotNone(self.use(inputs, **options))

    def test_nothing_to_go_by(self) -> None:
        self.assertIsNone(self.use([{"path": "rtsp://a/b", "roles": ["detect"]}]))
        self.assertIsNone(self.use([{"path": LARGE, "roles": ["record"]}]))
        self.assertIsNone(use_smaller_stream({}, "yard", 0, (640, 360), (1280, 720)))


class TestChangeLog(unittest.TestCase):
    def setUp(self) -> None:
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.path = os.path.join(folder, "tune_up.json")
        self.log = ChangeLog(self.path)

    def test_survives_a_restart(self) -> None:
        self.log.add(change())
        self.log.hide("detect_fps:yard", True)
        log = ChangeLog(self.path)

        self.assertEqual(log.get("delay:yard"), change())
        self.assertEqual(log.state.hidden, ["detect_fps:yard"])

    def test_a_change_is_only_there_once(self) -> None:
        self.log.add(change(cost_before=1.0))
        self.log.add(change("rest:yard"))
        self.log.add(change(cost_before=2.0))

        self.assertEqual(
            [(c.id, c.cost_before) for c in self.log.state.changes],
            [("rest:yard", 9.0), ("delay:yard", 2.0)],
        )

        self.log.remove("delay:yard")
        self.assertIsNone(self.log.get("delay:yard"))
        self.assertIsNone(ChangeLog(self.path).get("delay:yard"))

    def test_advice_can_be_shown_again(self) -> None:
        for hidden, expected in ((True, ["a"]), (True, ["a"]), (False, [])):
            self.log.hide("a", hidden)
            self.assertEqual(self.log.state.hidden, expected)

    def test_nobody_else_can_read_it(self) -> None:
        self.log.add(change(before={"cameras.yard.ffmpeg.inputs": [{"path": LARGE}]}))
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)

    def test_a_damaged_file(self) -> None:
        with open(self.path, "w") as file:
            file.write('{"changes": [{"id": "secret"}]}')

        with self.assertLogs("frigate.tune_up.changes", "WARNING") as logs:
            log = ChangeLog(self.path)

        self.assertEqual(log.state.changes, [])
        self.assertNotIn("secret", "".join(logs.output))


if __name__ == "__main__":
    unittest.main()
