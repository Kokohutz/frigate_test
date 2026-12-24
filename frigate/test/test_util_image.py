import os
import sys
import tempfile
import unittest

import cv2
import numpy as np

from frigate.util.image import get_snapshot_bytes, read_image, write_image


class TestSnapshotBytes(unittest.TestCase):
    def snapshot(self, **settings) -> np.ndarray:
        jpg, _ = get_snapshot_bytes(
            np.zeros((90, 160, 3), np.uint8),
            0.0,
            "jpg",
            label="person",
            box=(70, 35, 90, 55),
            score=None,
            area=None,
            attributes=None,
            color=(255, 255, 255),
            **settings,
        )
        return cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)

    def snapshot_shape(self, height: int, crop: bool = False) -> tuple[int, int]:
        return self.snapshot(height=height, crop=crop).shape[:2]

    def test_height_capped_at_frame_height(self):
        self.assertEqual(self.snapshot_shape(45), (45, 80))
        self.assertEqual(self.snapshot_shape(5000), (90, 160))

    def test_draws_boxes_with_and_without_labels(self):
        def lit_columns(image: np.ndarray) -> tuple[int, int]:
            columns = np.flatnonzero((image > 128).any(axis=(0, 2)))
            return int(columns[0]), int(columns[-1])

        self.assertFalse((self.snapshot() > 128).any())
        self.assertGreater(lit_columns(self.snapshot(bounding_box=True))[1], 95)
        left, right = lit_columns(self.snapshot(bounding_box=True, labels=False))
        self.assertAlmostEqual(left, 70, delta=2)
        self.assertAlmostEqual(right, 90, delta=2)

    def test_crop_can_scale_up_to_frame_height(self):
        self.assertEqual(self.snapshot_shape(5000, crop=True)[0], 90)


if __name__ == "__main__":
    unittest.main()


class TestImageFiles(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.image = np.full((20, 30, 3), 128, np.uint8)

    def tearDown(self) -> None:
        self.dir.cleanup()

    def test_round_trip(self):
        path = os.path.join(self.dir.name, "frame.png")

        self.assertTrue(write_image(path, self.image))
        np.testing.assert_array_equal(read_image(path), self.image)

    def test_encodes_by_extension_with_params(self):
        path = os.path.join(self.dir.name, "frame.webp")

        self.assertTrue(write_image(path, self.image, [cv2.IMWRITE_WEBP_QUALITY, 60]))
        with open(path, "rb") as f:
            self.assertEqual(f.read(12)[8:], b"WEBP")

    def test_failures_return_falsy(self):
        missing_dir = os.path.join(self.dir.name, "missing", "frame.png")
        empty = os.path.join(self.dir.name, "empty.png")
        open(empty, "wb").close()

        self.assertFalse(write_image(missing_dir, self.image))
        self.assertIsNone(read_image(missing_dir))
        self.assertIsNone(read_image(empty))

    def test_path_is_not_retained(self):
        path = os.path.join(self.dir.name, "frame.webp")
        before = sys.getrefcount(path)

        for _ in range(3):
            write_image(path, self.image)
            read_image(path)

        self.assertEqual(sys.getrefcount(path), before)
