"""Tests for the count of what the GPUs at Modal cost."""

import random
import unittest
from calendar import monthrange
from datetime import UTC, datetime

from frigate.modal_gpu.budget import (
    DAY,
    GPU_PRICES,
    HOUR,
    IDLE_TIME,
    MONTH,
    RESERVE,
    SLACK,
    Day,
    Meter,
    Statement,
    batch_pause,
    month_of,
    price_per_second,
)

LIMIT = 30.0
PRICE = price_per_second("T4")
START = 20_000 * DAY
# the start of December 2026, and its end
FIRST = int(datetime(2026, 12, 1, tzinfo=UTC).timestamp())
NEXT = FIRST + 31 * DAY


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

    def test_begins_anew_on_the_first(self) -> None:
        meter = Meter()
        meter.add(5, FIRST + 3 * DAY)
        self.assertEqual(meter.spent(NEXT - 1), 5)
        self.assertEqual(meter.spent(NEXT), 0)
        meter.add(1, FIRST + (3 + MONTH) * DAY)
        self.assertEqual(list(meter.days.values()), [1])

    def test_months(self) -> None:
        for year in (2027, 2028):
            for month in range(1, 13):
                start = datetime(year, month, 1, tzinfo=UTC).timestamp()
                first, following = month_of(start)
                self.assertEqual(first, start / DAY)
                self.assertEqual(following - first, monthrange(year, month)[1])
                self.assertEqual(month_of(following * DAY - 1), (first, following))

    def test_batches_get_their_share_during_the_day(self) -> None:
        meter = Meter()
        share = LIMIT * (1 - RESERVE) / 31
        self.assertAlmostEqual(meter.share(LIMIT, FIRST), share)
        self.assertEqual(meter.left_for_batches(LIMIT, FIRST), 0)
        self.assertAlmostEqual(
            meter.left_for_batches(LIMIT, FIRST + DAY / 2), share / 2
        )
        meter.add(share, FIRST)
        self.assertEqual(meter.left_for_batches(LIMIT, FIRST + DAY - 1), 0)
        # somebody who watches still gets something
        self.assertAlmostEqual(meter.left(LIMIT, FIRST), share / 2)

    def test_quiet_days_leave_more_for_others(self) -> None:
        usable = LIMIT * (1 - RESERVE)
        meter = Meter()
        self.assertAlmostEqual(meter.share(LIMIT, FIRST + 21 * DAY), usable / 10)
        meter.add(usable / 2, FIRST)
        self.assertAlmostEqual(meter.share(LIMIT, FIRST + 21 * DAY), usable / 20)
        # the last day gets the rest
        self.assertAlmostEqual(meter.left(LIMIT, NEXT - 1), usable / 2)

    def test_never_exceeds_the_limit_in_any_month(self) -> None:
        # whoever uses all that there is, live and for batches, for four months
        for seed in range(3):
            chance = random.Random(seed)
            meter = Meter()
            months: dict[int, float] = {}
            now = float(FIRST)

            while now < FIRST + 121 * DAY:
                before = sum(meter.days.values())
                left = (
                    meter.left(LIMIT, now)
                    if chance.random() < 0.6
                    else meter.left_for_batches(LIMIT, now)
                )

                if left > 0:
                    # what's from before is forgotten with the first note of a day
                    meter.add(0, now)
                    before = sum(meter.days.values())
                    meter.use(PRICE, now, chance.choice([0, 40, 60]))
                    month = month_of(now)[0]
                    spent = sum(meter.days.values()) - before
                    months[month] = months.get(month, 0) + spent

                now += chance.choice([20, 60, 400])

            self.assertEqual(len(months), 4)

            for spent in months.values():
                self.assertLess(spent, LIMIT)
                # but most of it can be used
                self.assertGreater(spent, LIMIT * 0.9)

    def test_believes_what_modal_says(self) -> None:
        meter = Meter()
        noon = FIRST + 10.5 * DAY
        meter.add(2, noon - DAY)
        # something else runs there, too
        meter.statement = Statement(noon, 12)
        self.assertEqual(meter.spent(noon), 12)
        # it hasn't heard of this
        meter.add(1, noon + 60)
        self.assertEqual(meter.spent(noon + 60), 13)
        self.assertAlmostEqual(
            meter.share(LIMIT, noon + 60), (LIMIT * (1 - RESERVE) - 12) / 21
        )
        # it's the credit of another month
        self.assertEqual(meter.spent(NEXT), 0)

    def test_modal_learns_about_costs_later(self) -> None:
        meter = Meter()
        noon = FIRST + 10.5 * DAY
        meter.add(1, noon - 2 * HOUR)
        meter.statement = Statement(noon, 4)
        self.assertEqual(meter.spent(noon), 5)
        # by now it does
        meter.statement = Statement(noon + 6 * HOUR, 5)
        self.assertEqual(meter.spent(noon + 6 * HOUR), 5)
        # it can't have been that little
        meter.statement = Statement(noon + 6 * HOUR, 0)
        self.assertEqual(meter.spent(noon + 6 * HOUR), 0.75)

    def test_what_was_given_back_is_not_counted(self) -> None:
        meter = Meter(statement=Statement(FIRST + DAY, 3))
        meter.use(PRICE, FIRST + DAY, 120)
        meter.settle(PRICE, FIRST + DAY + 10, 120)
        self.assertAlmostEqual(
            meter.spent(FIRST + DAY), 3 + (10 + IDLE_TIME + SLACK) * PRICE
        )

    def test_pause_between_batches(self) -> None:
        one = LIMIT * (1 - RESERVE) / 31
        self.assertAlmostEqual(batch_pause(PRICE, one) / HOUR, 1.9, delta=0.1)
        # three accounts can wake it up three times as often
        self.assertAlmostEqual(batch_pause(PRICE, 3 * one), batch_pause(PRICE, one) / 3)
        self.assertEqual(batch_pause(PRICE, 0), DAY)

    def test_day_with_a_limit(self) -> None:
        day = Day(limit=2, spent=0.4)
        # the same as for a month, some is kept for what nobody has thought of
        self.assertAlmostEqual(day.usable, 2 * (1 - RESERVE))
        self.assertAlmostEqual(day.left(), 1.9 - 0.4)
        # work that can wait gets two thirds, spread over the day
        self.assertAlmostEqual(day.share, 1.9 / 1.5)
        self.assertEqual(day.left_for_batches(START), 0)
        self.assertAlmostEqual(
            day.left_for_batches(START + 0.6 * DAY), 0.6 * 1.9 / 1.5 - 0.4
        )
        # it may have been set just now
        spent = Day(limit=2, spent=3)
        self.assertEqual((spent.left(), spent.left_for_batches(NEXT - 1)), (0, 0))

    def test_prices_are_not_below_the_list(self) -> None:
        # what Modal's page said in December 2026
        listed = {"T4": 0.000150, "L4": 0.000206, "A10": 0.000275}
        self.assertEqual(GPU_PRICES.keys(), listed.keys())

        for gpu, price in listed.items():
            self.assertGreater(GPU_PRICES[gpu], price)


if __name__ == "__main__":
    unittest.main()
