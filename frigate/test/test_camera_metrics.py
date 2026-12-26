"""Tests for the values that the processes of a camera share with the others."""

import unittest
from types import SimpleNamespace

from frigate.camera import AllCameraMetrics


class TestAllCameraMetrics(unittest.TestCase):
    def setUp(self) -> None:
        self.metrics = AllCameraMetrics(SimpleNamespace(dict=dict))
        self.metrics["yard"] = "values of the yard"
        self.metrics["attic"] = "values of the attic"

    def test_others_find_the_same(self) -> None:
        self.assertEqual(self.metrics.shared, dict(self.metrics))
        self.assertEqual(self.metrics.shared["yard"], "values of the yard")

        # a camera that was added again starts with new values
        self.metrics["yard"] = "new values"
        self.assertEqual(self.metrics.shared["yard"], "new values")

    def test_nobody_finds_a_camera_that_is_gone(self) -> None:
        self.assertEqual(self.metrics.pop("yard", None), "values of the yard")
        self.assertIsNone(self.metrics.pop("yard", None))
        self.assertEqual(list(self.metrics), ["attic"])
        self.assertEqual(list(self.metrics.shared), ["attic"])

    def test_a_camera_can_go_while_somebody_looks_through_them(self) -> None:
        """As the statistics are made by another thread."""
        seen = {}

        for camera, metrics in self.metrics.items():
            seen[camera] = metrics
            self.metrics.pop("attic", None)

        self.assertEqual(
            seen, {"yard": "values of the yard", "attic": "values of the attic"}
        )

        for camera in self.metrics:
            self.metrics["cellar"] = f"added while looking at {camera}"

        for _ in self.metrics.values():
            self.metrics.pop("cellar", None)

        self.assertEqual(list(self.metrics), ["yard"])


if __name__ == "__main__":
    unittest.main()
