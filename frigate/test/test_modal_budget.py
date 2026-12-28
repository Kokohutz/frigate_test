"""Tests for the count of what the GPUs at Modal cost."""

import random
import unittest

from frigate.modal_gpu.budget import (
    DAY,
    GPU_PRICES,
    IDLE_TIME,
    MONTH,
    RESERVE,
    SLACK,
    Meter,
    price_per_second,
)

LIMIT = 30.0
PRICE = price_per_second("T4")
START = 20_000 * DAY


class TestMeter(unittest.TestCase):
    def test_counts_until_the_gpu_is_asleep(self) -> None:
        meter = Meter()
        meter.use(PRICE, START)
        awake = IDLE_TIME + SLACK
        self.assertAlmostEqual(meter.spent(START), awake * PRICE)
        self.assertTrue(meter.is_awake(START + awake - 1))
        self.assertFalse(meter.is_awake(START + awake))

    def test_counts_every_second_only_once(self) -> None:
        meter = Meter()

        for second in range(61):
            meter.use(PRICE, START + second)
            # another one at the same time
            meter.use(PRICE, START + second)

        self.assertAlmostEqual(
            meter.spent(START), (60 + IDLE_TIME + SLACK) * PRICE, places=6
        )

    def test_does_not_count_while_asleep(self) -> None:
        meter = Meter()
        meter.use(PRICE, START)
        meter.use(PRICE, START + 1000)
        self.assertAlmostEqual(meter.spent(START), 2 * (IDLE_TIME + SLACK) * PRICE)

    def test_clock_that_was_set_back(self) -> None:
        meter = Meter()
        meter.use(PRICE, START + 5000)
        spent = meter.spent(START + 5000)
        meter.use(PRICE, START)
        # it can't get cheaper by that
        self.assertGreaterEqual(meter.spent(START + 5000), spent)

    def test_request_that_ends_early(self) -> None:
        meter = Meter()
        meter.use(PRICE, START, 120)
        meter.settle(PRICE, START + 10, 120)
        awake = 10 + IDLE_TIME + SLACK
        self.assertAlmostEqual(meter.spent(START), awake * PRICE)
        self.assertFalse(meter.is_awake(START + awake))
        # nothing to give back
        meter.settle(PRICE, START + 20, 120)
        self.assertAlmostEqual(meter.spent(START), awake * PRICE)
        # a clock that was set back gives nothing away
        meter.settle(PRICE, START - 10_000, 5)
        self.assertGreaterEqual(meter.spent(START), (awake - 5) * PRICE)

    def test_forgets_what_is_older_than_a_month(self) -> None:
        meter = Meter()
        meter.add(5, START)
        last = START + (MONTH - 1) * DAY
        self.assertEqual(meter.spent(last), 5)
        self.assertEqual(meter.spent(last + DAY), 0)
        meter.add(1, last + DAY)
        self.assertEqual(list(meter.days.values()), [1])

    def test_batches_get_their_share_during_the_day(self) -> None:
        meter = Meter()
        share = LIMIT * (1 - RESERVE) / MONTH
        self.assertEqual(meter.left_for_batches(LIMIT, START), 0)
        self.assertAlmostEqual(
            meter.left_for_batches(LIMIT, START + DAY / 2), share / 2
        )
        meter.add(share, START)
        self.assertEqual(meter.left_for_batches(LIMIT, START + DAY - 1), 0)
        # somebody who watches still gets something
        self.assertAlmostEqual(meter.left(LIMIT, START), share / 2)

    def test_never_exceeds_the_limit_in_any_month(self) -> None:
        # whoever uses all that there is, live and for batches, for four months
        for seed in range(3):
            chance = random.Random(seed)
            meter = Meter()
            daily: dict[int, float] = {}
            now = float(START)

            while now < START + 124 * DAY:
                before = meter.spent(now)
                left = (
                    meter.left(LIMIT, now)
                    if chance.random() < 0.6
                    else meter.left_for_batches(LIMIT, now)
                )

                if left > 0:
                    meter.use(PRICE, now, chance.choice([0, 40, 60]))
                    day = int(now // DAY)
                    daily[day] = daily.get(day, 0) + meter.spent(now) - before

                now += chance.choice([20, 60, 400])

            first = START // DAY

            for start in range(first, first + 124 - MONTH):
                self.assertLess(
                    sum(daily.get(start + i, 0) for i in range(MONTH)), LIMIT
                )

            # but most of it can be used
            self.assertGreater(
                sum(daily.get(first + i, 0) for i in range(MONTH)), LIMIT * 0.9
            )

    def test_prices_are_not_below_the_list(self) -> None:
        # what Modal's page said in December 2026
        listed = {"T4": 0.000150, "L4": 0.000206, "A10": 0.000275}
        self.assertEqual(GPU_PRICES.keys(), listed.keys())

        for gpu, price in listed.items():
            self.assertGreater(GPU_PRICES[gpu], price)


if __name__ == "__main__":
    unittest.main()
