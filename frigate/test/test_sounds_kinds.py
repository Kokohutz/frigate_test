"""Tests for which sounds are recognized, and when."""

import os
import unittest

from pydantic import ValidationError

from frigate.config import FrigateConfig
from frigate.config.camera.sounds import SoundsConfig
from frigate.sounds.kinds import (
    DEFAULT_SOUNDS,
    KINDS,
    SCORE_AT_LIMIT,
    SoundEnum,
    get_limit,
    get_live_limit,
    get_score,
    is_alarm,
)
from frigate.util.builtin import load_labels

LABELMAP = os.path.join(os.path.dirname(__file__), "../../audio-labelmap.txt")
CONFIG = """
mqtt:
  enabled: false
%s
cameras:
  door:
    ffmpeg:
      inputs:
        - path: rtsp://10.0.0.1/video
          roles: [detect]
%s
"""


class TestKinds(unittest.TestCase):
    def test_every_sound_is_described(self) -> None:
        self.assertEqual(list(KINDS), list(SoundEnum))
        classes = [number for kind in KINDS.values() for number in kind.classes]
        self.assertEqual(len(classes), len(set(classes)))
        self.assertTrue(all(0 <= number < 527 for number in classes))

    def test_names_are_those_of_the_live_detection(self) -> None:
        # so Home Assistant, messages and translations treat both alike
        known = set(load_labels(LABELMAP, prefill=521).values())
        self.assertEqual(set(SoundEnum) - known, {"co_alarm"})

    def test_limit_depends_on_the_microphone(self) -> None:
        self.assertEqual(get_limit(SoundEnum.shatter, 8000), 0.005)
        self.assertEqual(get_limit(SoundEnum.shatter, 16000), 0.02)
        self.assertEqual(get_limit(SoundEnum.bark, 8000), 0.12)
        self.assertEqual(get_limit(SoundEnum.bark, 48000), 0.12)

    def test_has_to_be_surer_live(self) -> None:
        for label in SoundEnum:
            if not KINDS[label].classes:
                continue

            for rate in (8000, 48000):
                with self.subTest(label, rate=rate):
                    limit = get_limit(label, rate)
                    live_limit = get_live_limit(label, rate)
                    self.assertTrue(limit < live_limit < 1)
                    score = get_score(live_limit, limit)
                    self.assertAlmostEqual(score, KINDS[label].live_score)

    def test_score_means_the_same_for_all(self) -> None:
        for label in SoundEnum:
            if not KINDS[label].classes:
                continue

            limit = get_limit(label, 8000)
            with self.subTest(label):
                self.assertEqual(get_score(limit, limit), SCORE_AT_LIMIT)
                self.assertLess(get_score(limit * 0.9, limit), SCORE_AT_LIMIT)
                self.assertGreater(get_score(limit * 1.1, limit), SCORE_AT_LIMIT)

        # four times as likely as it has to be
        self.assertAlmostEqual(get_score(0.02, 0.005), 0.859, delta=0.001)

    def test_score_stays_in_range(self) -> None:
        for likelihood in (0.0, 1e-9, 0.5, 0.999999, 1.0):
            with self.subTest(likelihood):
                self.assertTrue(0 <= get_score(likelihood, 0.1) <= 1)

        self.assertGreater(get_score(1.0, 0.5), 0.99)

    def test_alarms(self) -> None:
        for label, expected in (
            ("fire_alarm", True),
            ("co_alarm", True),
            ("shatter", True),
            ("bark", False),
            # only the live detection knows it
            ("scream", False),
        ):
            with self.subTest(label):
                self.assertEqual(is_alarm(label), expected)


class TestConfig(unittest.TestCase):
    def test_on_by_default(self) -> None:
        camera = FrigateConfig.parse_yaml(CONFIG % ("", "")).cameras["door"]
        self.assertTrue(camera.sounds.enabled)
        self.assertEqual(camera.sounds.listen, DEFAULT_SOUNDS)
        self.assertNotIn("speech", camera.sounds.listen)

    def test_camera_differs_from_the_others(self) -> None:
        everywhere = "sounds:\n  listen: [bark, speech]"

        for own, enabled, listen in (
            ("", True, ["bark", "speech"]),
            ("    sounds:\n      enabled: false", False, ["bark", "speech"]),
            ("    sounds:\n      listen: [knock]", True, ["knock"]),
            ("    sounds:\n      listen: []", True, []),
        ):
            with self.subTest(own):
                config = FrigateConfig.parse_yaml(CONFIG % (everywhere, own))
                sounds = config.cameras["door"].sounds
                self.assertEqual(sounds.enabled, enabled)
                self.assertEqual(sounds.listen, listen)

    def test_list_of_sounds(self) -> None:
        sounds = SoundsConfig(listen=["bark", "siren", "bark"])
        self.assertEqual(sounds.listen, [SoundEnum.bark, SoundEnum.siren])

        with self.assertRaises(ValidationError):
            SoundsConfig(listen=["a unicorn"])


if __name__ == "__main__":
    unittest.main()
