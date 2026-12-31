"""Measures what takes a server's CPU time: the parts of Frigate, and all the rest.

Many programs that Frigate starts are gone again before anybody looks. Their time isn't
lost, though: the system adds it to that of the program that started them. So no matter
how short they run, it's known how much time was taken between two looks, and by what.
"""

import os
import time
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

# seconds that have to pass between two looks, or a few ticks would make all the difference
MIN_INTERVAL = 2.0

# programs that run next to Frigate's own processes, by the part that they belong to
PROGRAMS = {
    "go2rtc": "go2rtc",
    "nginx": "web",
    "vpn-helper": "vpn",
    "wireguard-go": "vpn",
    "openvpn": "vpn",
    "charon-systemd": "vpn",
}


@dataclass(frozen=True)
class Program:
    """A running program, and the seconds of CPU time that it took so far."""

    name: str
    parent: int
    # tells it from another one that had the same id before
    started: int
    own_time: float
    # what those took that it has started and that have ended
    ended_time: float


@dataclass
class Costs:
    """What took the server's CPU time between two looks, in percent of one core."""

    # how many cores there are, and how many Frigate's container may use at once
    cores: int
    limit: float
    # share of the time that Frigate had to wait because of that limit, in percent
    held_back: float
    # everything on the server, and all that belongs to Frigate
    total: float
    frigate: float
    parts: dict[str, float] = field(default_factory=dict)
    # how long it was between the two
    seconds: float = 0.0


class CostMeter:
    """Measures what took the CPU time since the last look."""

    def __init__(self, root: str = "/") -> None:
        self.proc = Path(root, "proc")
        self.group = ControlGroup(root)
        self.tick = 1 / os.sysconf("SC_CLK_TCK")
        self.cores = os.sched_getaffinity(0)
        # the last look
        self.at: float | None = None
        self.programs: dict[int, Program] = {}
        self.server_time = 0.0
        self.group_time: float | None = None
        self.periods = (0, 0)

    def measure(
        self, owners: Mapping[int, str], now: float | None = None
    ) -> Costs | None:
        """Look at how much CPU time everything took since the last look.

        Args:
            owners: The part of Frigate that a process belongs to, by its id. What it
                has started belongs to the same part, unless it's listed itself
            now: Seconds on a clock that never goes back

        Returns:
            The costs, or None at the first look, and if the last one was just now
        """
        now = time.monotonic() if now is None else now

        if self.at is not None and now - self.at < MIN_INTERVAL:
            return None

        programs = self._read_programs()
        server_time = self._server_time()
        group_time = self.group.cpu_time()
        periods = self.group.periods()
        costs = None

        if self.at is not None:
            elapsed = now - self.at
            parts: dict[str, float] = defaultdict(float)
            known = {**_find_programs(programs), **owners}

            for id, seconds in _spent(self.programs, programs).items():
                part = _owner(id, programs, known)

                if part is not None:
                    parts[part] += 100 * seconds / elapsed

            frigate = sum(parts.values())

            if group_time is not None and self.group_time is not None:
                # everything in the container, whatever it is
                in_group = 100 * (group_time - self.group_time) / elapsed
                parts["other"] = max(0.0, in_group - frigate)
                frigate += parts["other"]

            total = 100 * (server_time - self.server_time) / elapsed
            cores = len(self.cores)
            held_back, possible = (new - old for new, old in zip(periods, self.periods))
            costs = Costs(
                cores=cores,
                limit=min(cores, self.group.limit() or cores),
                held_back=100 * held_back / possible if possible > 0 else 0.0,
                total=max(frigate, min(100.0 * cores, total)),
                frigate=frigate,
                parts=dict(parts),
                seconds=elapsed,
            )

        self.at, self.programs, self.server_time = now, programs, server_time
        self.group_time, self.periods = group_time, periods
        return costs

    def _read_programs(self) -> dict[int, Program]:
        programs = {}

        for path in self.proc.iterdir():
            if not path.name.isdigit():
                continue

            try:
                stat = (path / "stat").read_text()
            except OSError:
                # it has ended
                continue

            # the name is in parentheses, and may contain some itself
            start, _, end = stat.rpartition(")")
            values = end.split()
            programs[int(path.name)] = Program(
                name=start.partition("(")[2],
                parent=int(values[1]),
                started=int(values[19]),
                own_time=(int(values[11]) + int(values[12])) * self.tick,
                ended_time=(int(values[13]) + int(values[14])) * self.tick,
            )

        return programs

    def _server_time(self) -> float:
        """Get the seconds that all cores together were busy so far."""
        # not every system has this one, but it knows what was running all along
        if cores := self._read_cores("schedstat"):
            return sum(core[6] for core in cores) / 1e9

        # this one looks a few hundred times per second, and misses a good part of what
        # only runs for a moment. It has the times for user, nice, system, idle, waiting
        # for a disk, interrupts, and what was taken away by another virtual machine
        cores = [core[:8] for core in self._read_cores("stat")]
        return sum(sum(core) - core[3] - core[4] for core in cores) * self.tick

    def _read_cores(self, name: str) -> list[list[int]]:
        """Get what a file of the system says about each of the cores."""
        try:
            lines = (self.proc / name).read_text().splitlines()
        except OSError:
            return []

        cores = {
            int(core[3:]): [int(value) for value in values]
            for core, *values in map(str.split, lines)
            if core.startswith("cpu") and core[3:].isdigit()
        }

        # some containers only get to see their own, but count from zero
        if len(cores) == len(self.cores):
            return list(cores.values())

        return [values for core, values in cores.items() if core in self.cores]


class ControlGroup:
    """The group of processes that a container is to the system."""

    def __init__(self, root: str = "/") -> None:
        base = Path(root, "sys/fs/cgroup")
        self.is_unified = (base / "cgroup.controllers").exists()
        self.path = self._find(base, root, "cpuacct")
        self.limit_path = self._find(base, root, "cpu")

    def _find(self, base: Path, root: str, controller: str) -> Path | None:
        """Get the group's folder, None if Frigate has no group to itself."""
        try:
            lines = Path(root, "proc/self/cgroup").read_text().splitlines()
        except OSError:
            return None

        for line in lines:
            _, controllers, name = line.split(":", 2)

            if self.is_unified:
                if controllers:
                    continue
            elif controller in controllers.split(","):
                base = base / controller
            else:
                continue

            # in a container, the group can also be all that there is to see
            for path in (base / name.strip("/"), base):
                if path.is_dir() and not self._is_everything(path):
                    return path

        return None

    def _is_everything(self, path: Path) -> bool:
        """Whether a folder stands for the whole system instead of for a part of it."""
        if self.is_unified:
            return not (path / "cgroup.events").exists()

        return (path / "release_agent").exists()

    def cpu_time(self) -> float | None:
        """Get the seconds of CPU time that the group took so far."""
        if self.path is None:
            return None

        try:
            if self.is_unified:
                return self._stat(self.path)["usage_usec"] / 1e6

            return int((self.path / "cpuacct.usage").read_text()) / 1e9
        except (OSError, ValueError, KeyError):
            return None

    def limit(self) -> float | None:
        """Get how many cores the group may use at once, None if there's no limit."""
        if self.limit_path is None:
            return None

        try:
            if self.is_unified:
                quota, period = (self.limit_path / "cpu.max").read_text().split()
            else:
                quota = (self.limit_path / "cpu.cfs_quota_us").read_text()
                period = (self.limit_path / "cpu.cfs_period_us").read_text()

            return int(quota) / int(period) if int(quota) > 0 else None
        except (OSError, ValueError, ZeroDivisionError):
            # without a limit, there's a word instead of a number
            return None

    def periods(self) -> tuple[int, int]:
        """Get how often the group had to wait due to its limit, and how often it could."""
        if self.limit_path is None:
            return 0, 0

        try:
            stat = self._stat(self.limit_path)
            return stat["nr_throttled"], stat["nr_periods"]
        except (OSError, ValueError, KeyError):
            return 0, 0

    @staticmethod
    def _stat(path: Path) -> dict[str, int]:
        lines = (path / "cpu.stat").read_text().splitlines()
        return {name: int(value) for name, value in map(str.split, lines)}


def _spent(before: dict[int, Program], after: dict[int, Program]) -> dict[int, float]:
    """Get the seconds of CPU time that programs took between two looks.

    Args:
        before: What ran at the first look
        after: What runs now

    Returns:
        The time by the id of the program. That of programs which have ended since
        belongs to the one that had started them
    """

    def earlier(id: int) -> Program | None:
        program = before.get(id)
        return program if program and program.started == after[id].started else None

    # what is known already of the time that ended programs hand over to their parents
    known: dict[int, float] = defaultdict(float)

    for id, program in before.items():
        if id not in after or after[id].started != program.started:
            known[program.parent] += program.own_time + program.ended_time

    spent = {}

    for id, program in after.items():
        last = earlier(id)
        own_time = program.own_time - (last.own_time if last else 0.0)
        ended_time = program.ended_time - (last.ended_time if last else 0.0)
        spent[id] = max(0.0, own_time) + max(0.0, ended_time - known[id])

    return spent


def _owner(
    id: int, programs: dict[int, Program], owners: Mapping[int, str]
) -> str | None:
    """Get the part of Frigate that a program belongs to."""
    seen = set()

    while id in programs and id not in seen:
        if id in owners:
            return owners[id]

        seen.add(id)
        id = programs[id].parent

    return None


def _find_programs(programs: dict[int, Program]) -> dict[int, str]:
    """Get what runs next to Frigate's processes, by the part that it belongs to."""
    return {
        id: PROGRAMS[program.name]
        for id, program in programs.items()
        if program.name in PROGRAMS
    }
