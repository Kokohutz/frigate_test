"""Tests for recognizing alarms by their rhythm."""

import unittest

import numpy as np

from frigate.sounds.rhythm import (
    RATE,
    Alarm,
    Beep,
    find_alarm,
    find_beeps,
    get_spectrum,
)
from frigate.test.sounds import CO, SMOKE, make_alarm, make_noise, make_tone


def hear(samples: np.ndarray, start: float = 0) -> Alarm | None:
    """Look for an alarm in all bands."""
    found = [find_alarm(beeps) for beeps in find_beeps(get_spectrum(samples), start)]
    return next((alarm for alarm in found if alarm), None)


class TestAlarms(unittest.TestCase):
    def test_knows_both_kinds(self) -> None:
        for name, rhythm, frequency, end in (
            ("smoke", SMOKE, 3100, 1000.5 + 2 * 4 + 2.5),
            ("smoke, with a tone that wakes more people", SMOKE, 520, 1011),
            ("CO", CO, 3100, 1000.5 + 2 * 5.75 + 0.7),
        ):
            with self.subTest(name):
                samples = make_alarm(14, rhythm, frequency=frequency, cycles=3)
                alarm = hear(samples + make_noise(14), start=1000)

                self.assertIsNotNone(alarm)
                label = "co_alarm" if rhythm is CO else "fire_alarm"
                self.assertEqual(alarm.label, label)
                self.assertAlmostEqual(alarm.start, 1000.5, delta=0.1)
                self.assertAlmostEqual(alarm.end, end, delta=0.1)

    def test_heard_as_loud_as_everything_else(self) -> None:
        # a sine has the power of its level squared, divided by two
        noise = make_noise(12, 0.07)

        for rhythm in (SMOKE, CO):
            with self.subTest(rhythm):
                self.assertIsNotNone(hear(make_alarm(12, rhythm, level=0.1) + noise))

    def test_has_to_be_heard_twice(self) -> None:
        for name, rhythm in (("fire_alarm", SMOKE), ("co_alarm", CO)):
            with self.subTest(name):
                once = make_alarm(14, rhythm, cycles=1)
                twice = make_alarm(14, rhythm, cycles=2)

                self.assertIsNone(hear(once + make_noise(14)))
                self.assertEqual(hear(twice + make_noise(14)).label, name)

    def test_only_at_the_right_speed(self) -> None:
        for speed, is_alarm in (
            (0.7, False),
            (0.95, True),
            (1.05, True),
            (1.4, False),
        ):
            for rhythm in (SMOKE, CO):
                with self.subTest(speed=speed, rhythm=rhythm):
                    samples = make_alarm(20, rhythm, speed=speed) + make_noise(20)
                    self.assertEqual(hear(samples) is not None, is_alarm)

    def test_other_rhythms_are_something_else(self) -> None:
        for name, beeps, length, cycle in (
            ("a truck that goes back", (0,), 0.5, 1.0),
            ("an alarm clock", (0, 0.2, 0.4, 0.6), 0.1, 1.2),
            ("two beeps", (0, 1), 0.5, 3.0),
            ("four long beeps", (0, 1, 2, 3), 0.5, 5.0),
            ("short beeps with the breaks of a smoke alarm", (0, 1, 2), 0.1, 4.0),
            ("a phone", (0,), 1.0, 5.0),
        ):
            with self.subTest(name):
                samples = make_alarm(20, (beeps, length, cycle)) + make_noise(20)
                self.assertIsNone(hear(samples))

    def test_other_sounds_are_something_else(self) -> None:
        time = np.arange(20 * RATE) / RATE
        siren = np.sin(2 * np.pi * (900 * time + 300 * np.sin(time * 3)))

        for name, samples in (
            ("nothing", np.zeros(20 * RATE, np.float32)),
            ("noise", make_noise(20, 0.1)),
            ("a steady tone", make_tone(20, 3100)),
            ("a siren", siren.astype(np.float32) * 0.1),
            # like somebody who hammers
            ("noise in the same rhythm", make_alarm(20) * make_noise(20, 10)),
        ):
            with self.subTest(name):
                self.assertIsNone(hear(samples + make_noise(20, 0.001)))

    def test_start_shifts_the_times(self) -> None:
        samples = make_alarm(12) + make_noise(12)
        first, second = hear(samples), hear(samples, start=500)
        self.assertAlmostEqual(second.start - first.start, 500)
        self.assertAlmostEqual(second.end - first.end, 500)


class TestFindAlarm(unittest.TestCase):
    """Tests with beeps that were already found."""

    def make(
        self,
        count: int = 6,
        tones: tuple[float, ...] = (3100,),
        levels: tuple[float, ...] = (0,),
    ) -> list[Beep]:
        """Make those of a smoke alarm."""
        return [
            Beep(
                number // 3 * 4 + number % 3,
                0.5,
                tones[number % len(tones)],
                levels[number % len(levels)],
            )
            for number in range(count)
        ]

    def test_number_of_beeps(self) -> None:
        for count in range(12):
            with self.subTest(count):
                alarm = find_alarm(self.make(count))
                self.assertEqual(alarm is not None, count >= 6)

                if alarm:
                    # the last one that completes two cycles
                    last = count // 3 * 3 - 1
                    self.assertEqual(alarm.start, 0)
                    self.assertEqual(alarm.end, self.make(count)[last].start + 0.5)

    def test_same_tone_and_loudness(self) -> None:
        for name, options, is_alarm in (
            ("nearly the same tone", {"tones": (3100, 3130)}, True),
            ("another tone", {"tones": (3100, 3300)}, False),
            ("a bit louder", {"levels": (0, 9)}, True),
            ("much louder", {"levels": (0, 15)}, False),
        ):
            with self.subTest(name):
                self.assertEqual(find_alarm(self.make(**options)) is not None, is_alarm)

    def test_other_beeps_in_between_are_ignored(self) -> None:
        # much shorter ones, for example an echo
        beeps = self.make()
        beeps.insert(3, Beep(2.8, 0.05, 3100, 0))
        self.assertIsNotNone(find_alarm(beeps))

        # but one that could be part of it breaks the rhythm
        beeps = self.make()
        beeps.insert(3, Beep(3, 0.5, 3100, 0))
        self.assertIsNone(find_alarm(beeps))

    def test_ends_with_the_last_beep_in_the_rhythm(self) -> None:
        beeps = [*self.make(6), Beep(30, 0.5, 3100, 0)]
        alarm = find_alarm(beeps)
        self.assertEqual((alarm.start, alarm.end), (0, 6.5))

    def test_breaks_have_to_be_breaks(self) -> None:
        for name, beep in (
            ("one before", Beep(-1, 0.5, 3100, 0)),
            ("one after", Beep(7, 0.5, 3100, 0)),
        ):
            with self.subTest(name):
                beeps = sorted([*self.make(), beep])
                self.assertIsNone(find_alarm(beeps))

        # from the cycle before, and from the one after
        beeps = [Beep(-2, 0.5, 3100, 0), *self.make(), Beep(8, 0.5, 3100, 0)]
        self.assertIsNotNone(find_alarm(beeps))


if __name__ == "__main__":
    unittest.main()
