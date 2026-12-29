"""Tests for how the server shows what it can with the test picture."""

import multiprocessing as mp
import unittest
from typing import Any
from unittest.mock import Mock, patch

import numpy as np

from frigate.browser_detection import trial
from frigate.browser_detection.trial import PEOPLE, ServerTrial
from frigate.config import FrigateConfig
from frigate.detectors.detector_config import ModelConfig, PixelFormatEnum

# label, score, top, left, bottom, right
ROWS = [[0, 0.8, 0.1, 0.0, 1.0, 0.5], [0, 0.6, 0, 0.5, 1, 1], [0, 0.3, 0, 0, 1, 1]]


class FakeProcess:
    """Does it here, or ends like a program that can't run."""

    exitcode = -4

    def __init__(self, target: Any, args: Any, **_: Any) -> None:
        self.start = lambda: target(*args)
        self.kill = self.join = lambda *_: None


class TestServerTrial(unittest.TestCase):
    def setUp(self) -> None:
        self.config = FrigateConfig(
            mqtt={"enabled": False},
            cameras={
                "yard": {
                    "ffmpeg": {"inputs": [{"path": "rtsp://x/y", "roles": ["detect"]}]}
                }
            },
        )
        self.trial = ServerTrial(lambda: self.config)

        for name, value in (("LOOK_TIME", 0), ("TIMEOUT", 5)):
            patcher = patch.object(trial, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_it(self) -> trial.Trial:
        """Do what usually happens in the background."""
        with patch.object(trial, "Thread") as thread:
            self.trial.start()
            # not twice at the same time
            self.trial.start()

        thread.assert_called_once()
        options = thread.call_args.kwargs

        with (
            patch.object(trial.mp, "Process", FakeProcess),
            patch.object(trial.os, "nice"),
        ):
            options["target"](*options["args"])

        assert self.trial.trial is not None
        self.assertTrue(self.trial.trial.is_over)
        return self.trial.trial

    def test_loads_the_model_only_for_this(self) -> None:
        with patch.object(trial, "LocalObjectDetector") as detector:
            detector.return_value.detect_raw.return_value = np.array(ROWS)
            result = self.run_it()

        self.assertEqual(result.state, "done")
        self.assertEqual(
            [(label, box) for label, _, box in result.found],
            [("person", (0.0, 0.1, 0.5, 1.0)), ("person", (0.5, 0, 1, 1))],
        )
        self.assertIsNotNone(result.took)
        self.assertIsNotNone(result.cores)

        # another time
        with patch.object(trial, "LocalObjectDetector", side_effect=OSError("No TPU")):
            with self.assertLogs(trial.logger, "ERROR"):
                result = self.run_it()

        self.assertEqual(
            (result.problem, result.message), ("failed", "OSError: No TPU")
        )

    def test_program_that_dies(self) -> None:
        with patch.object(trial, "look_alone", lambda _, results: results.close()):
            result = self.run_it()

        self.assertEqual(result.problem, "failed")
        self.assertIn("-4", result.message)

    def test_takes_too_long(self) -> None:
        with (
            patch.object(trial, "look_alone", lambda *_: None),
            patch.object(trial, "TIMEOUT", 0.01),
            patch.object(trial.mp, "Pipe", mp.Pipe),
        ):
            pipe = mp.Pipe(duplex=False)
            # somebody still holds the other end
            with patch.object(
                trial.mp, "Pipe", lambda **_: (pipe[0], Mock(close=lambda: None))
            ):
                result = self.run_it()

        self.assertEqual(result.problem, "late")

    def test_asks_the_detectors_that_run(self) -> None:
        output = np.zeros((20, 6), np.float32)
        detector = Mock(out_np_shm=output)

        def detect(*_: Any) -> None:
            output[: len(ROWS)] = ROWS

        detector.detect.side_effect = detect
        self.trial.queues = {"any": Mock()}

        with patch.object(self.trial, "_connect", return_value=detector) as connect:
            result = self.run_it()
            self.assertEqual((result.state, len(result.found)), ("done", 2))
            # it doesn't know what others are busy with
            self.assertIsNone(result.cores)

            # nobody answers
            detector.detect.side_effect = None
            self.assertEqual(self.run_it().problem, "late")

        connect.assert_called_once()

    def test_local_mode(self) -> None:
        self.config.local_mode = True
        config = Mock(find_address=lambda: "tcp://8.8.8.8:5555")

        with patch.object(trial, "build_detector_config", return_value=config):
            self.assertEqual(self.run_it().problem, "blocked")

    def test_picture_has_the_colors_of_the_model(self) -> None:
        color = {
            kind: trial.make_input(ModelConfig(input_pixel_format=kind))
            for kind in PixelFormatEnum
        }
        np.testing.assert_array_equal(
            color[PixelFormatEnum.rgb], color[PixelFormatEnum.bgr][..., ::-1]
        )
        # an orange suit
        red, _, blue = color[PixelFormatEnum.rgb][0, 208, 186]
        self.assertGreater(int(red), int(blue) + 80)
        self.assertEqual(len(PEOPLE), 2)


if __name__ == "__main__":
    unittest.main()
