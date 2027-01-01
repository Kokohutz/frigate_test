"""Keeps count of what machines at Modal cost, and stops before a limit is reached.

Modal bills every second in which a machine is awake, whether it works or not. It tells
what an account has cost since the first of the month, which includes whatever else runs
there, but not what was used just now. So this also counts itself, always a bit too much:
from the first request that wakes a machine until it has certainly fallen asleep again.

There are two of them: one with a GPU, and a small one that only listens to recordings.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime

HOUR = 60 * 60
DAY = 24 * HOUR
# days that a month has at most
MONTH = 31

# Modal may not know yet what was used so many seconds before it was asked
REPORT_DELAY = 6 * HOUR
# Our own count is a bit too high, but not by more than this. Should Modal tell less, it
# knows even later about it
MIN_REPORTED = 0.75

# Seconds without a request after which Modal turns the machine off, and how much longer
# that may take. Waking it up again costs about as much
IDLE_TIME = 30
SLACK = 5
# seconds until a machine is awake for sure, if it wakes up at all
START_TIME = 40

# dollars for building the image, which happens now and then on a CPU
PUBLISH_COSTS = 0.05

# Dollars for converting a model from the library. That takes a machine without a GPU for
# a few minutes, and for some more if its image has to be built first
CONVERT_COSTS = 0.10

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

# Listening to recordings takes no GPU. A machine without one is awake within seconds, so
# it may fall asleep as soon as Modal allows it
LISTENER_CORES = 0.5
LISTENER_MEMORY = 0.5
LISTENER_PRICE = LISTENER_CORES * CPU_PRICE + LISTENER_MEMORY * MEMORY_PRICE
LISTENER_IDLE_TIME = 2
# seconds that it takes to wake it up and to listen to a few recordings
LISTENER_TIME = 10
# this much of each day's money is kept for that
SHARE_FOR_SOUNDS = 0.25

# how much more than its share a busy day may use, which the others then have less of
MAX_DAY = 1.5
# dollars for a day if nobody has set a limit for that, which is more than anybody has
NO_LIMIT = 1e9

# this much of the day's money may go into waking up the GPU for batches
MAX_WAKE_SHARE = 0.25


def price_per_second(gpu: str) -> float:
    """Tell what a machine costs in each second, in dollars."""
    return GPU_PRICES[gpu] + CORES * CPU_PRICE + MEMORY * MEMORY_PRICE


def batch_pause(price: float, share: float) -> float:
    """Tell how many seconds to wait between batches, so that most of them is work.

    Args:
        price: Dollars per second
        share: The dollars for today, of all accounts together
    """
    start = (START_TIME + IDLE_TIME + SLACK) * price
    return min(DAY, DAY * start / max(1e-9, MAX_WAKE_SHARE * share))


@dataclass(frozen=True)
class Day:
    """What all accounts together may cost today, besides the limit that each has."""

    limit: float
    spent: float

    @property
    def usable(self) -> float:
        """The most that this day may cost, without what's kept for the unexpected."""
        return self.limit * (1 - RESERVE)

    @property
    def share(self) -> float:
        """What work that can wait may use, so that some is left for whoever watches."""
        return self.usable / MAX_DAY

    def left(self) -> float:
        """Tell how many dollars may still be spent, whatever for."""
        return max(0, self.usable - self.spent)

    def left_for_batches(self, now: float) -> float:
        """Tell how many dollars may be spent on work that can wait, see Meter."""
        return max(0, self.share * (now % DAY / DAY) - self.spent)


def month_of(now: float) -> tuple[int, int]:
    """Tell on which day this month has started, and on which the next one does.

    That's when Modal gives new credit. Days have numbers, all in UTC.
    """
    date = datetime.fromtimestamp(now, UTC)
    first = datetime(date.year, date.month, 1, tzinfo=UTC)
    following = datetime(
        date.year + date.month // 12, date.month % 12 + 1, 1, tzinfo=UTC
    )
    return int(first.timestamp() // DAY), int(following.timestamp() // DAY)


@dataclass
class Statement:
    """What Modal says that an account has cost this month, whatever it was for."""

    asked_at: float
    dollars: float
    # what's left of that after the credit, which somebody really has to pay
    billed: float = 0


@dataclass
class Meter:
    """What was spent on one account."""

    # dollars on each day, by the number of the day in UTC
    days: dict[int, float] = field(default_factory=dict)
    # the same for each hour that Modal may not know about yet
    hours: dict[int, float] = field(default_factory=dict)
    statement: Statement | None = None
    # until when the machine is paid for already
    paid_until: float = 0

    def is_awake(self, now: float) -> bool:
        """Whether the machine still costs something at the moment."""
        return now < self.paid_until

    def add(self, dollars: float, now: float) -> None:
        """Note costs, and forget what's too old to matter."""
        day = int(now // DAY)
        hour = int(now // HOUR)
        self.days = {
            other: spent for other, spent in self.days.items() if other > day - MONTH
        }
        self.days[day] = self.days.get(day, 0) + dollars
        asked_at = self.statement.asked_at if self.statement else now
        oldest = max(min(asked_at, now) - REPORT_DELAY, now - MONTH * DAY) // HOUR
        self.hours = {
            other: spent for other, spent in self.hours.items() if other >= oldest
        }
        self.hours[hour] = self.hours.get(hour, 0) + dollars

    def take_back(self, dollars: float, now: float) -> None:
        """Note that something has cost less than it was thought."""
        for spent, number in (
            (self.days, int(now // DAY)),
            (self.hours, int(now // HOUR)),
        ):
            spent[number] = max(0, spent.get(number, 0) - dollars)

    def use(
        self, price: float, now: float, seconds: float = 0, idle_time: float = IDLE_TIME
    ) -> float:
        """Note that there's a request now, which keeps the machine awake.

        Args:
            price: Dollars per second
            now: The current time
            seconds: How long the request may take, after which the machine stays awake
                for a while
            idle_time: How many seconds that is

        Returns:
            How many dollars that adds
        """
        until = now + seconds + idle_time + SLACK

        if until <= self.paid_until:
            return 0

        dollars = (until - max(now, self.paid_until)) * price
        self.add(dollars, now)
        self.paid_until = until
        return dollars

    def settle(
        self, price: float, now: float, seconds: float, idle_time: float = IDLE_TIME
    ) -> float:
        """Note that a request has ended.

        Args:
            price: Dollars per second
            now: The current time
            seconds: How long it could have taken, as it was counted
            idle_time: How many seconds the machine stays awake afterwards

        Returns:
            How many dollars that takes back
        """
        until = now + idle_time + SLACK

        if until >= self.paid_until:
            return 0

        # not more than that, the clock may have been set back
        dollars = min(self.paid_until - until, seconds) * price
        self.take_back(dollars, now)
        self.paid_until = max(until, self.paid_until - seconds)
        return dollars

    def spent_today(self, now: float) -> float:
        """Tell how many dollars Frigate has spent today."""
        return self.days.get(int(now // DAY), 0)

    def spent(self, now: float) -> float:
        """Tell how many dollars the account has cost since the first of the month."""
        first, following = month_of(now)
        counted = sum(
            spent for day, spent in self.days.items() if first <= day < following
        )
        statement = self.get_statement(now)

        if statement is None:
            return counted

        since = max(statement.asked_at - REPORT_DELAY, first * DAY) // HOUR
        unknown = sum(spent for hour, spent in self.hours.items() if hour >= since)
        return max(statement.dollars + unknown, MIN_REPORTED * counted)

    def get_statement(self, now: float) -> Statement | None:
        """Return what Modal has said about this month, if it has."""
        statement = self.statement
        return (
            statement
            if statement and month_of(statement.asked_at) == month_of(now)
            else None
        )

    def share(self, limit: float, now: float) -> float:
        """Tell how many dollars are meant for today.

        What a quiet day leaves over is shared among all that remain of the month.

        Args:
            limit: The most that a month may cost
            now: The current time
        """
        before = max(0, self.spent(now) - self.spent_today(now))
        _, following = month_of(now)
        days = following - int(now // DAY)
        return max(0, limit * (1 - RESERVE) - before) / days

    def left(self, limit: float, now: float) -> float:
        """Tell how many dollars may still be spent today, whatever for."""
        return max(
            0,
            min(
                limit * (1 - RESERVE) - self.spent(now),
                MAX_DAY * self.share(limit, now) - self.spent_today(now),
            ),
        )

    def left_for_batches(self, limit: float, now: float) -> float:
        """Tell how many dollars may be spent on work that can wait.

        It gets its share little by little, so that it's spread over the whole day.
        """
        passed = now % DAY / DAY
        return max(
            0,
            min(
                self.left(limit, now),
                self.share(limit, now) * passed - self.spent_today(now),
            ),
        )
