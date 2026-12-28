"""Keeps count of what a GPU at Modal costs, and stops before a limit is reached.

Modal bills every second in which the GPU is awake, whether it works or not. It only
reports the costs later, and not with every plan. So this counts them itself, always a
bit too much: from the first request that wakes the GPU until it has certainly fallen
asleep again.
"""

from dataclasses import dataclass, field

DAY = 24 * 60 * 60
# nobody knows on which day Modal starts to count a month, so no 31 days in a row may
# cost more than the limit
MONTH = 31

# Seconds without a request after which Modal turns the machine off, and how much longer
# that may take. Waking it up again costs about as much
IDLE_TIME = 30
SLACK = 5
# seconds until a machine is awake for sure, if it wakes up at all
START_TIME = 40

# dollars for building the image, which happens now and then on a CPU
PUBLISH_COSTS = 0.05

# this much of the limit is never used, for costs that nobody has thought of
RESERVE = 0.05

# Dollars per second, from December 2026. The machine's own prices are only used if they
# are higher
GPU_PRICES = {"T4": 0.000164, "L4": 0.000222, "A10": 0.000306}
CPU_PRICE = 0.0000393
MEMORY_PRICE = 0.00000667
# what the machine has besides the GPU: cores, and memory in GiB
CORES = 1.0
MEMORY = 6.0

# how much more than its share a busy day may use, if the day before was quiet
MAX_DAY = 1.5


def price_per_second(gpu: str) -> float:
    """Tell what a machine costs in each second, in dollars."""
    return GPU_PRICES[gpu] + CORES * CPU_PRICE + MEMORY * MEMORY_PRICE


@dataclass
class Meter:
    """What was spent on one account."""

    # dollars on each day, by the number of the day in UTC
    days: dict[int, float] = field(default_factory=dict)
    # until when the GPU is paid for already
    paid_until: float = 0

    def is_awake(self, now: float) -> bool:
        """Whether the GPU still costs something at the moment."""
        return now < self.paid_until

    def add(self, dollars: float, now: float) -> None:
        """Note costs, and forget what's too old to matter."""
        day = int(now // DAY)
        self.days = {
            other: spent for other, spent in self.days.items() if other > day - MONTH
        }
        self.days[day] = self.days.get(day, 0) + dollars

    def use(self, price: float, now: float, seconds: float = 0) -> None:
        """Note that there's a request now, which keeps the GPU awake.

        Args:
            price: Dollars per second
            now: The current time
            seconds: How long the request may take, after which the GPU stays awake for
                a while
        """
        until = now + seconds + IDLE_TIME + SLACK

        if until > self.paid_until:
            self.add((until - max(now, self.paid_until)) * price, now)
            self.paid_until = until

    def settle(self, price: float, now: float, seconds: float) -> None:
        """Note that a request has ended.

        Args:
            price: Dollars per second
            now: The current time
            seconds: How long it could have taken, as it was counted
        """
        until = now + IDLE_TIME + SLACK

        if until < self.paid_until:
            day = int(now // DAY)
            # not more than that, the clock may have been set back
            back = min(self.paid_until - until, seconds) * price
            self.days[day] = max(0, self.days.get(day, 0) - back)
            self.paid_until = max(until, self.paid_until - seconds)

    def spent(self, now: float, days: int = MONTH) -> float:
        """Tell how many dollars the last days have cost, including today."""
        today = int(now // DAY)
        return sum(spent for day, spent in self.days.items() if day > today - days)

    def left(self, limit: float, now: float) -> float:
        """Tell how many dollars may still be spent today, whatever for.

        Args:
            limit: The most that a month may cost
            now: The current time
        """
        limit *= 1 - RESERVE
        share = limit / MONTH
        return max(
            0,
            min(
                limit - self.spent(now),
                2 * share - self.spent(now, 2),
                MAX_DAY * share - self.spent(now, 1),
            ),
        )

    def left_for_batches(self, limit: float, now: float) -> float:
        """Tell how many dollars may be spent on work that can wait.

        It gets its share little by little, so that it's spread over the whole day.
        """
        share = limit * (1 - RESERVE) / MONTH
        passed = now % DAY / DAY
        return max(0, min(self.left(limit, now), share * passed - self.spent(now, 1)))
