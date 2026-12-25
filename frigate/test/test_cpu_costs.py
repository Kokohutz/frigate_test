"""Tests for measuring what takes the server's CPU time."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from frigate.stats.costs import CostMeter

TICKS = os.sysconf("SC_CLK_TCK")


class FakeServer:
    """Stands for what the system tells about its processes, in seconds."""

    def __init__(self, root: str, cores: int = 2) -> None:
        self.root = Path(root)
        self.cores = cores
        self.busy = [0.0] * 4
        self.now = 1000.0
        (self.root / "proc/self").mkdir(parents=True)
        (self.root / "sys/fs/cgroup").mkdir(parents=True)
        (self.root / "proc/self/cgroup").write_text("")
        self._write_stat()

    def run(self, seconds: float, busy: float = 0.0) -> None:
        """Let time pass in which each of the cores was busy for some of it."""
        self.now += seconds
        self.busy = [core + busy for core in self.busy]
        self._write_stat()

    def _write_stat(self) -> None:
        lines = ["cpu  1 2 3 4 5 6 7 8 9 10"]

        for core, busy in enumerate(self.busy):
            idle = self.now - busy
            times = [busy / 2, 0, busy / 4, idle - 5, 5, 0, busy / 8, busy / 8, 0, 0]
            values = " ".join(str(round(TICKS * time)) for time in times)
            lines.append(f"cpu{core} {values}")

        (self.root / "proc/stat").write_text("\n".join([*lines, "intr 1 2 3"]))

    def process(
        self,
        id: int,
        parent: int = 1,
        own: float = 0.0,
        ended: float = 0.0,
        name: str = "python3",
        started: int = 7,
    ) -> None:
        """Say how much CPU time a process and those that it started took so far."""
        times = [round(TICKS * time) for time in (0.75 * own, 0.25 * own, ended, 0)]
        folder = self.root / f"proc/{id}"
        folder.mkdir(exist_ok=True)
        (folder / "stat").write_text(
            f"{id} ({name}) S {parent} 1 1 0 -1 4194304 1 2 3 4 "
            f"{' '.join(map(str, times))} 20 0 1 0 {started} 1 2 3"
        )

    def end(self, id: int) -> None:
        (self.root / f"proc/{id}/stat").unlink()
        (self.root / f"proc/{id}").rmdir()

    def write(self, path: str, text: str) -> None:
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)


class TestCostMeter(unittest.TestCase):
    def setUp(self) -> None:
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.server = FakeServer(root)
        self.enterContext(patch("os.sched_getaffinity", return_value={0, 1}))

    def start(self) -> CostMeter:
        meter = CostMeter(str(self.server.root))
        self.assertIsNone(meter.measure({}, self.server.now))
        return meter

    def test_time_goes_to_the_part_that_took_it(self) -> None:
        self.server.process(10, own=100)
        self.server.process(11, parent=10, own=50)
        self.server.process(12, parent=11, own=20, name="ffmpeg")
        self.server.process(20, own=5, name="something else")
        meter = self.start()

        self.server.process(10, own=101)
        self.server.process(11, parent=10, own=52)
        self.server.process(12, parent=11, own=20.5, name="ffmpeg")
        self.server.process(20, own=9, name="something else")
        self.server.run(10, busy=7)
        costs = meter.measure({10: "main", 11: "video"}, self.server.now)

        self.assertAlmostEqual(costs.parts["main"], 10)
        self.assertAlmostEqual(costs.parts["video"], 25)
        self.assertAlmostEqual(costs.frigate, 35)
        self.assertAlmostEqual(costs.total, 140, delta=0.5)
        self.assertEqual((costs.cores, costs.limit, costs.held_back), (2, 2, 0))

    def test_programs_that_ended_count(self) -> None:
        self.server.process(10, own=100, ended=30)
        self.server.process(11, parent=10, own=8, name="ffmpeg")
        meter = self.start()

        # one that was there before took another second until it ended, and one that
        # nobody has seen took two
        self.server.end(11)
        self.server.process(10, own=101, ended=30 + 9 + 2)
        self.server.run(10)
        costs = meter.measure({10: "video"}, self.server.now)

        self.assertAlmostEqual(costs.parts["video"], 40)

        # nothing of that is counted twice
        self.server.run(10)
        costs = meter.measure({10: "video"}, self.server.now)
        self.assertAlmostEqual(costs.parts["video"], 0)

    def test_a_process_that_took_the_id_of_another(self) -> None:
        self.server.process(10, own=100)
        self.server.process(11, parent=10, own=500, started=7)
        meter = self.start()

        self.server.process(10, own=100, ended=500)
        self.server.process(11, parent=10, own=3, started=8)
        self.server.run(10)
        costs = meter.measure({10: "main", 11: "video"}, self.server.now)

        self.assertAlmostEqual(costs.parts["video"], 30)
        self.assertAlmostEqual(costs.parts["main"], 0)

    def test_programs_next_to_frigate(self) -> None:
        for id, name in ((30, "nginx"), (31, "go2rtc"), (32, "wireguard-go")):
            self.server.process(id, name=name)

        self.server.process(33, parent=30, name="nginx")
        self.server.process(34, name="a (strange) name")
        meter = self.start()

        for id, name in ((30, "nginx"), (31, "go2rtc"), (32, "wireguard-go")):
            self.server.process(id, own=1, name=name)

        self.server.process(33, parent=30, own=1, name="nginx")
        self.server.process(34, own=1, name="a (strange) name")
        self.server.run(10)
        costs = meter.measure({}, self.server.now)

        self.assertEqual(
            {part: round(cost) for part, cost in costs.parts.items()},
            {"web": 20, "go2rtc": 10, "vpn": 10},
        )

    def test_a_container_of_version_2(self) -> None:
        group = "sys/fs/cgroup"
        self.server.write("proc/self/cgroup", "0::/\n")
        self.server.write(f"{group}/cgroup.controllers", "cpu memory")
        self.server.write(f"{group}/cgroup.events", "populated 1")
        self.server.write(f"{group}/cpu.max", "150000 100000\n")
        stat = "usage_usec {}\nnr_periods {}\nnr_throttled {}\n"
        self.server.write(f"{group}/cpu.stat", stat.format(5_000_000, 100, 10))
        self.server.process(10)
        meter = self.start()

        self.server.process(10, own=1)
        self.server.write(f"{group}/cpu.stat", stat.format(8_000_000, 200, 60))
        self.server.run(10, busy=5)
        costs = meter.measure({10: "main"}, self.server.now)

        self.assertAlmostEqual(costs.frigate, 30)
        self.assertAlmostEqual(costs.parts["main"], 10)
        self.assertAlmostEqual(costs.parts["other"], 20)
        self.assertEqual((costs.cores, costs.limit, costs.held_back), (2, 1.5, 50))

    def test_a_container_of_version_1(self) -> None:
        group = "sys/fs/cgroup"

        for name, is_own in (("/docker/abc", False), ("/frigate", True)):
            with self.subTest(name=name):
                folder = f"{group}/cpuacct{name if is_own else ''}"
                self.server.write(
                    "proc/self/cgroup", f"3:cpuacct:{name}\n1:cpu:{name}\n0::/\n"
                )
                self.server.write(f"{folder}/cpuacct.usage", "5000000000")

                if is_own:
                    self.server.write(f"{group}/cpuacct/release_agent", "")

                meter = self.start()
                self.server.write(f"{folder}/cpuacct.usage", "7000000000")
                self.server.run(10, busy=5)

                self.assertAlmostEqual(meter.measure({}, self.server.now).frigate, 20)

    def test_the_whole_system_is_no_container(self) -> None:
        group = "sys/fs/cgroup"
        self.server.write("proc/self/cgroup", "0::/\n")
        self.server.write(f"{group}/cgroup.controllers", "cpu memory")
        self.server.write(f"{group}/cpu.stat", "usage_usec 5000000")
        self.server.process(10)
        meter = self.start()

        self.server.process(10, own=1)
        self.server.write(f"{group}/cpu.stat", "usage_usec 9000000")
        self.server.run(10, busy=5)
        costs = meter.measure({10: "main"}, self.server.now)

        self.assertAlmostEqual(costs.frigate, 10)
        self.assertEqual(costs.parts.keys(), {"main"})

    def test_only_cores_that_may_be_used_count(self) -> None:
        self.server.busy = [0, 0, 500, 500]
        meter = self.start()

        self.server.run(10, busy=0)
        self.server.busy = [2, 4, 600, 600]
        self.server.run(0)
        costs = meter.measure({}, self.server.now)

        self.assertAlmostEqual(costs.total, 60, delta=0.5)

    def test_a_container_that_sees_its_own_cores(self) -> None:
        """They're the third and the fourth core of the server, but it isn't told."""
        with patch("os.sched_getaffinity", return_value={2, 3, 4, 5}):
            meter = self.start()

        self.server.run(10, busy=5)
        costs = meter.measure({}, self.server.now)

        self.assertEqual(costs.cores, 4)
        self.assertAlmostEqual(costs.total, 200, delta=0.5)

    def test_the_better_way_to_count(self) -> None:
        def write(*seconds: float) -> None:
            lines = [
                f"cpu{core} 0 0 81 26 45 43 {round(1e9 * time)} 29 55\ndomain0 03 1 2 3 4"
                for core, time in enumerate(seconds)
            ]
            self.server.write(
                "proc/schedstat", "\n".join(["version 15", "timestamp 42", *lines])
            )

        write(100, 200, 300, 400)
        meter = self.start()
        self.server.run(10, busy=3)
        write(104, 205, 900, 900)

        self.assertAlmostEqual(meter.measure({}, self.server.now).total, 90)

    def test_two_looks_right_after_each_other(self) -> None:
        self.server.process(10)
        meter = self.start()

        self.server.run(1)
        self.assertIsNone(meter.measure({10: "main"}, self.server.now))

        self.server.process(10, own=1)
        self.server.run(9)
        costs = meter.measure({10: "main"}, self.server.now)
        self.assertAlmostEqual(costs.parts["main"], 10)

    def test_the_real_system(self) -> None:
        meter = CostMeter()
        meter.measure({})
        meter.at -= 10
        costs = meter.measure({os.getpid(): "main"})

        self.assertIn("main", costs.parts)
        self.assertGreaterEqual(costs.total, costs.frigate)


if __name__ == "__main__":
    unittest.main()
