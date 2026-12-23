"""Tests for running the default CPU model on images of any size."""

import tempfile
import unittest
from unittest.mock import MagicMock, patch

import cv2
import numpy as np

from frigate.detectors.detector_config import ModelConfig
from frigate.detectors.elastic import (
    ELASTIC_CPU_MODEL_PATH,
    MAX_DETECTIONS,
    ElasticSSD,
    make_anchors,
)
from frigate.detectors.plugins.cpu_tfl import CpuDetectorConfig, CpuTfl
from frigate.util.image import yuv_region_2_rgb, yuv_region_to_size
from frigate.util.object import create_region_input

CLASSES = 91


class FakeInterpreter:
    """An interpreter whose raw outputs are set by hand."""

    # quantization of the boxes and the scores, as (scale, zero point)
    BOXES = (0.1, 4)
    SCORES = (1 / 256, -128)

    def __init__(self):
        self.resized = []
        self.allocated = 0
        self.input = None
        self.found = []
        self.shape = (0, 0)

    def get_input_details(self):
        return [{"index": 0}]

    def get_output_details(self):
        return [
            {"index": 1, "quantization": self.BOXES},
            {"index": 2, "quantization": self.SCORES},
        ]

    def resize_tensor_input(self, index, shape):
        self.resized.append(tuple(shape))
        self.shape = tuple(shape[1:3])

    def allocate_tensors(self):
        self.allocated += 1

    def set_tensor(self, index, value):
        self.input = value

    def invoke(self):
        count = len(make_anchors(*self.shape))
        self.boxes = np.full((1, count, 4), self.BOXES[1], np.int8)
        self.scores = np.full((1, count, CLASSES), -128, np.int8)

        for anchor, class_id, score in self.found:
            # the first class is the background
            self.scores[0, anchor, class_id + 1] = round(score * 256) - 128

    def tensor(self, index):
        return lambda: self.boxes if index == 1 else self.scores


class TestAnchors(unittest.TestCase):
    def test_same_as_the_stock_model(self):
        anchors = make_anchors(320, 320)

        # 3 per cell in the first feature map and 6 in the others
        cells = [20, 10, 5, 3, 2, 1]
        expected = 3 * cells[0] ** 2 + 6 * sum(c**2 for c in cells[1:])
        self.assertEqual(anchors.shape, (expected, 4))
        np.testing.assert_allclose(anchors[0], [0.025, 0.025, 0.1, 0.1], atol=1e-6)
        np.testing.assert_allclose(anchors[-1, :2], [0.5, 0.5], atol=1e-6)

    def test_keep_their_size_in_pixels(self):
        stock, small = make_anchors(320, 320), make_anchors(96, 192)

        def sizes(anchors, height, width):
            pixels = anchors[:, 2:] * [height, width]
            return {tuple(size) for size in pixels.round(1).tolist()}

        self.assertEqual(sizes(small, 96, 192), sizes(stock, 320, 320))

    def test_cover_the_input(self):
        for shape in ((96, 96), (96, 320), (224, 160)):
            centers = make_anchors(*shape)[:, :2]
            self.assertGreater(centers.min(), 0)
            self.assertLess(centers.max(), 1)


class TestElasticSSD(unittest.TestCase):
    def setUp(self):
        self.interpreter = FakeInterpreter()
        self.model = ElasticSSD(self.interpreter)

    def detect(self, *found, shape=(96, 160)):
        self.interpreter.found = found
        result = self.model.detect_raw(np.zeros((1, *shape, 3), np.uint8))
        self.assertEqual(result.shape, (20, 6))
        return result

    def test_decodes_boxes_around_their_anchor(self):
        anchor = make_anchors(96, 160)[50]

        result = self.detect((50, 17, 0.75))

        class_id, score, y1, x1, y2, x2 = result[0]
        self.assertEqual(class_id, 17)
        self.assertAlmostEqual(score, 0.75, places=5)
        np.testing.assert_allclose(
            [(y1 + y2) / 2, (x1 + x2) / 2, y2 - y1, x2 - x1], anchor, atol=1e-5
        )
        self.assertEqual(result[1:].sum(), 0)

    def test_returns_the_best_first_and_no_duplicates(self):
        # the second and third anchor of a cell overlap little with each other,
        # while the same one in the next cell overlaps a lot
        result = self.detect((31, 0, 0.6), (32, 2, 0.8), (34, 0, 0.5), (250, 5, 0.9))

        scores = [round(float(score), 2) for score in result[:, 1] if score > 0]
        self.assertEqual(scores, [0.9, 0.8, 0.6])

        # the same place found by two classes is one object
        result = self.detect((31, 0, 0.6), (31, 2, 0.8))
        self.assertEqual([int(row[0]) for row in result if row[1] > 0], [2])

    def test_ignores_low_scores(self):
        self.assertEqual(self.detect((10, 0, 0.35)).sum(), 0)

    def test_returns_no_more_than_the_stock_model(self):
        found = [(anchor, 0, 0.6) for anchor in range(0, 1200, 12)]

        result = self.detect(*found, shape=(320, 320))

        self.assertEqual(np.count_nonzero(result[:, 1]), MAX_DETECTIONS)

    def test_only_resizes_when_the_shape_changes(self):
        for shape in ((96, 160), (96, 160), (224, 96), (96, 160)):
            self.detect(shape=shape)

        self.assertEqual(
            self.interpreter.resized,
            [(1, 96, 160, 3), (1, 224, 96, 3), (1, 96, 160, 3)],
        )
        self.assertEqual(self.interpreter.allocated, 3)

    def test_converts_pixels_to_signed(self):
        image = np.arange(256, dtype=np.uint8).repeat(3).reshape(1, 1, 256, 3)
        image = np.tile(image, (1, 32, 1, 1))

        self.model.detect_raw(image)

        self.assertEqual(self.interpreter.input.dtype, np.int8)
        np.testing.assert_array_equal(
            self.interpreter.input.astype(int), image.astype(int) - 128
        )


class TestCpuDetector(unittest.TestCase):
    @patch("frigate.detectors.plugins.cpu_tfl.TFLiteDetectionModel", MagicMock())
    @patch("frigate.detectors.plugins.cpu_tfl.Interpreter")
    def make(self, interpreter, **config):
        model = ModelConfig(path="/cpu_model.tflite")
        detector = CpuTfl(CpuDetectorConfig(type="cpu", model=model, **config))
        interpreter.reset_mock()
        interpreter.return_value = FakeInterpreter()

        for _ in range(2):
            detector.detect_elastic(np.zeros((1, 96, 96, 3), np.uint8))

        return interpreter

    def test_elastic_model_is_loaded_once_on_first_use(self):
        self.make().assert_called_once_with(
            model_path=ELASTIC_CPU_MODEL_PATH, num_threads=1
        )

    def test_elastic_model_follows_configured_threads(self):
        interpreter = self.make(num_threads=2)
        self.assertEqual(interpreter.call_args.kwargs["num_threads"], 2)


class TestModelConfig(unittest.TestCase):
    def test_only_the_default_cpu_model_is_elastic(self):
        stock, custom = "a" * 32, "b" * 32
        cases = (
            ("cpu", "/cpu_model.tflite", stock, True),
            # their own model, mounted in its place
            ("cpu", "/cpu_model.tflite", custom, False),
            ("cpu", "/config/custom.tflite", custom, False),
            ("edgetpu", "/cpu_model.tflite", stock, False),
        )

        with tempfile.NamedTemporaryFile() as elastic:
            elastic.write(b"TFL3 made from " + stock.encode() + b" weights")
            elastic.flush()

            for detector, path, model_hash, expected in cases:
                with self.subTest(detector=detector, path=path, model_hash=model_hash):
                    self.check(detector, path, model_hash, elastic.name, expected)

        # and without the file, there is no elastic version
        self.check("cpu", "/cpu_model.tflite", stock, elastic.name, False)

    def check(self, detector, path, model_hash, elastic_path, expected):
        model = ModelConfig(path=path)
        model._model_hash = model_hash

        with patch("frigate.detectors.elastic.ELASTIC_CPU_MODEL_PATH", elastic_path):
            model.check_elastic(detector)

        self.assertEqual(model.elastic, expected)


class TestRegionInput(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(0)
        # smooth, so that scaling it is predictable
        small = rng.integers(0, 255, (12, 16, 3), dtype=np.uint8)
        self.bgr = cv2.resize(small, (320, 240), interpolation=cv2.INTER_CUBIC)
        self.frame = cv2.cvtColor(self.bgr, cv2.COLOR_BGR2YUV_I420)

    def test_same_as_the_square_crop(self):
        region = (40, 20, 200, 180)

        np.testing.assert_array_equal(
            create_region_input(self.frame, region, (160, 160))[0],
            yuv_region_2_rgb(self.frame, region),
        )

    def test_scales_any_proportions(self):
        region = (100, 40, 180, 200)
        expected = cv2.cvtColor(
            cv2.resize(self.bgr[40:200, 100:180], (128, 256)), cv2.COLOR_BGR2RGB
        )

        result = create_region_input(self.frame, region, (256, 128))

        self.assertEqual(result.shape, (1, 256, 128, 3))
        difference = np.abs(result[0].astype(int) - expected.astype(int))
        self.assertLess(difference.mean(), 4)

    def test_outside_of_the_frame_is_black(self):
        result = yuv_region_to_size(self.frame, (-32, -16, 352, 272), (288, 384))
        rgb = cv2.cvtColor(result, cv2.COLOR_YUV2RGB_I420)

        self.assertTrue((rgb[:16] == 0).all())
        self.assertTrue((rgb[:, :32] == 0).all())
        self.assertTrue((rgb[256:] == 0).all())
        np.testing.assert_array_equal(
            rgb[16:256, 32:352], cv2.cvtColor(self.frame, cv2.COLOR_YUV2RGB_I420)
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
