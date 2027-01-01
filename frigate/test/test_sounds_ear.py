"""Tests for rating how recordings sound."""

import unittest

import numpy as np

from frigate.sounds.ear import MIN_PAST, SILENCE, UNKNOWN, Ear, Heard
from frigate.sounds.recordings import REMARKABLE
from frigate.sounds.rhythm import RATE
from frigate.test.sounds import CO, SMOKE, make_alarm, make_noise, make_tone

START = 1_800_000_000.0


class EarTest(unittest.TestCase):
    def setUp(self) -> None:
        self.ear = Ear()
        self.now = START

    def listen(self, samples: np.ndarray, camera: str = "door") -> Heard:
        """Listen to the next recording."""
        heard = self.ear.listen(camera, self.now, samples)
        self.now += len(samples) / RATE
        return heard

    def get_used_to(self, level: float = 0.01, count: int = 20) -> None:
        """Listen to the same noise for some time."""
        for seed in range(count):
            self.listen(make_noise(10, level, seed + 100))


class TestRating(EarTest):
    def test_nothing_is_known_at_first(self) -> None:
        for number in range(MIN_PAST):
            heard = self.listen(make_noise(10, seed=number))
            self.assertEqual(heard.rating, UNKNOWN)

        self.assertLess(self.listen(make_noise(10, seed=99)).rating, UNKNOWN)

    def test_other_tones_stand_out(self) -> None:
        self.get_used_to()
        usual = self.listen(make_noise(10)).rating

        for name, sound in (
            ("a whistle", make_tone(10, 2000, [(4, 6)], 0.02)),
            ("something low", make_tone(10, 300, [(4, 6)], 0.02)),
            ("barking", make_tone(10, 700, [(1, 1.3), (2, 2.3), (3, 3.3)], 0.05)),
        ):
            with self.subTest(name):
                heard = self.listen(make_noise(10) + sound)
                self.assertGreater(heard.rating, REMARKABLE)
                self.assertGreater(heard.rating, 5 * usual)

    def test_loudness_alone_does_not_stand_out(self) -> None:
        self.get_used_to()
        usual = self.listen(make_noise(10)).rating
        louder = self.listen(make_noise(10, 0.1))

        self.assertLess(louder.rating, usual + 0.5)
        self.assertAlmostEqual(
            louder.loudness, self.listen(make_noise(10)).loudness + 20, delta=2
        )

    def test_gets_used_to_what_goes_on(self) -> None:
        self.get_used_to()
        hum = make_tone(10, 1000, level=0.02)
        first = self.listen(make_noise(10) + hum).rating

        for seed in range(20):
            last = self.listen(make_noise(10, seed=seed) + hum).rating

        self.assertGreater(first, REMARKABLE)
        self.assertLess(last, 1)

    def test_short_sounds_count_for_less(self) -> None:
        self.get_used_to()
        ratings = [
            self.listen(
                make_noise(10) + make_tone(10, 2000, [(4, 4 + length)], 0.02)
            ).rating
            for length in (0.1, 0.4, 2)
        ]
        self.assertEqual(ratings, sorted(ratings))
        self.assertGreater(ratings[2], 3 * ratings[0])

    def test_silence(self) -> None:
        for name, samples in (
            ("zeros", np.zeros(10 * RATE, np.float32)),
            ("a microphone that is off", make_noise(10, 0.0001)),
        ):
            with self.subTest(name):
                heard = self.listen(samples)
                self.assertEqual(heard.rating, 0)
                self.assertLess(heard.loudness, SILENCE)
                self.assertIsNone(heard.alarm)

    def test_hardly_any_sound(self) -> None:
        for length in (0, 10, 1000):
            with self.subTest(length):
                heard = self.listen(make_noise(10)[:length])
                self.assertEqual(heard, Heard(0, SILENCE, None))

    def test_loudness(self) -> None:
        for level, expected in ((1, 0), (0.1, -20), (0.01, -40)):
            with self.subTest(level):
                heard = self.listen(make_tone(10, 1000, [(3, 5)], level))
                self.assertAlmostEqual(heard.loudness, expected, delta=0.5)

    def test_cameras_are_on_their_own(self) -> None:
        self.get_used_to()
        hum = make_noise(10) + make_tone(10, 1000, level=0.02)
        self.assertEqual(self.listen(hum, "garden").rating, UNKNOWN)
        self.assertGreater(self.listen(hum, "door").rating, REMARKABLE)

        self.ear.forget("door")
        self.assertEqual(self.listen(hum, "door").rating, UNKNOWN)
        self.ear.forget("nobody knows it")


class TestAlarm(EarTest):
    def listen_to_all(
        self, samples: np.ndarray, length: float = 10, gap: float = 0
    ) -> list[Heard]:
        """Listen to a sound that is divided into recordings.

        Args:
            samples: The sound
            length: How many seconds each recording has
            gap: How many seconds are missing after each one
        """
        size = round(length * RATE)
        found = []

        for position in range(0, len(samples), size):
            found.append(self.listen(samples[position : position + size]))
            self.now += gap

        return found

    def test_goes_on_over_several_recordings(self) -> None:
        for name, rhythm, known in (("fire_alarm", SMOKE, 1), ("co_alarm", CO, 1)):
            with self.subTest(name):
                self.now = START
                samples = make_alarm(40, rhythm, start=5) + make_noise(40)
                found = self.listen_to_all(samples)
                self.assertEqual(
                    [heard.alarm is not None for heard in found],
                    [number >= known for number in range(4)],
                )

                for heard in found[known:]:
                    self.assertEqual(heard.alarm.label, name)

                self.assertAlmostEqual(found[known].alarm.start, START + 5, delta=0.1)
                self.assertLessEqual(found[-1].alarm.end, START + 40)
                self.assertGreater(found[-1].alarm.end, START + 33)
                self.ear.forget("door")

    def test_times_of_recordings_are_not_exact(self) -> None:
        samples = make_alarm(40, start=5) + make_noise(40)
        found = []

        for number, shift in enumerate((0, 0.9, -0.4, 0.5)):
            part = samples[number * 10 * RATE : (number + 1) * 10 * RATE]
            found.append(self.ear.listen("door", START + number * 10 + shift, part))

        self.assertEqual(
            [heard.alarm is not None for heard in found], [False, True, True, True]
        )

    def test_gap_ends_it(self) -> None:
        # one and a half cycles in each
        samples = make_alarm(40, start=1) + make_noise(40)
        self.assertTrue(any(h.alarm for h in self.listen_to_all(samples, 6)))

        self.ear.forget("door")
        found = self.listen_to_all(samples, 6, gap=3)
        self.assertFalse(any(heard.alarm for heard in found))

    def test_told_only_while_it_goes_on(self) -> None:
        samples = make_alarm(40, start=1, cycles=3) + make_noise(40)
        found = self.listen_to_all(samples)
        self.assertEqual(
            [heard.alarm is not None for heard in found], [True, True, False, False]
        )
        self.assertAlmostEqual(found[1].alarm.end, START + 1 + 2 * 4 + 2.5, delta=0.1)

    def test_starts_over_after_a_while(self) -> None:
        first = make_alarm(20, start=1, cycles=2)
        pause = np.zeros(60 * RATE, np.float32)
        samples = np.concatenate([first, pause, first])
        found = self.listen_to_all(samples + make_noise(100))
        alarms = [heard.alarm for heard in found if heard.alarm]
        self.assertAlmostEqual(alarms[0].start, START + 1, delta=0.1)
        self.assertAlmostEqual(alarms[-1].start, START + 81, delta=0.1)

    def test_each_camera_has_its_own(self) -> None:
        samples = make_alarm(20, start=5, cycles=2) + make_noise(20)
        middle = 10 * RATE
        self.assertIsNone(self.ear.listen("door", START, samples[:middle]).alarm)
        self.assertIsNone(self.ear.listen("garden", START + 10, samples[middle:]).alarm)
        self.assertIsNotNone(
            self.ear.listen("door", START + 10, samples[middle:]).alarm
        )


if __name__ == "__main__":
    unittest.main()
