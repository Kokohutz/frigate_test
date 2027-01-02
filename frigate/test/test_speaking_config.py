"""The settings for sentences that a camera says."""

import unittest

from pydantic import ValidationError

from frigate.config import FrigateConfig

MINIMAL = {
    "mqtt": {"enabled": False},
    "cameras": {
        "front_door": {
            "ffmpeg": {
                "inputs": [{"path": "rtsp://10.0.0.1:554/video", "roles": ["detect"]}]
            },
            "detect": {"height": 1080, "width": 1920, "fps": 5},
        }
    },
}


class TestSpeakingConfig(unittest.TestCase):
    def _speaking(self, **settings):
        return FrigateConfig(**MINIMAL, speaking=settings).speaking

    def test_has_sentences_to_begin_with(self) -> None:
        speaking = FrigateConfig(**MINIMAL).speaking
        self.assertEqual(speaking.voice.value, "iris")
        self.assertGreater(len(speaking.sentences), 2)

    def test_keeps_what_somebody_wrote(self) -> None:
        speaking = self._speaking(voice="otis", sentences=["  Come in! "])
        self.assertEqual(speaking.voice.value, "otis")
        self.assertEqual(speaking.sentences, ["Come in!"])
        self.assertEqual(self._speaking(sentences=[]).sentences, [])

    def test_refuses_what_no_camera_should_say(self) -> None:
        for settings in (
            {"voice": "nobody"},
            {"sentences": ["  "]},
            {"sentences": ["a" * 301]},
            {"sentences": ["Hello"] * 31},
        ):
            with self.subTest(settings), self.assertRaises(ValidationError):
                self._speaking(**settings)
