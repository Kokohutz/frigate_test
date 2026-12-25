"""Tests for the event that copes with processes that get killed."""

import multiprocessing as mp
import os
import signal
import threading
import time
import unittest

from frigate.util.shared_event import SharedEvent


def wait_for(event: SharedEvent, ready, woken) -> None:
    ready.release()
    event.wait()
    woken.release()


class TestSharedEvent(unittest.TestCase):
    def setUp(self) -> None:
        # the way Frigate starts its processes
        self.context = mp.get_context("forkserver")
        self.event = SharedEvent()
        self.ready = self.context.Semaphore(0)
        self.woken = self.context.Semaphore(0)

    def start_waiting(self) -> mp.Process:
        process = self.context.Process(
            target=wait_for, args=(self.event, self.ready, self.woken), daemon=True
        )
        process.start()
        self.addCleanup(process.kill)
        self.assertTrue(self.ready.acquire(timeout=30))
        return process

    def test_is_set_until_it_is_cleared(self) -> None:
        self.assertFalse(self.event.is_set())

        self.event.set()
        self.event.set()
        self.assertTrue(self.event.is_set())
        self.assertTrue(self.event.wait())

        self.event.clear()
        self.event.clear()
        self.assertFalse(self.event.is_set())

        self.event.set()
        self.assertTrue(self.event.is_set())

    def test_waits_no_longer_than_asked(self) -> None:
        started = time.monotonic()
        self.assertFalse(self.event.wait(0.1))
        self.assertAlmostEqual(time.monotonic() - started, 0.1, delta=0.05)
        self.assertFalse(self.event.wait(-1))

    def test_wakes_up_threads(self) -> None:
        results: list[bool] = []
        threads = [
            threading.Thread(target=lambda: results.append(self.event.wait(10)))
            for _ in range(3)
        ]
        for thread in threads:
            thread.start()

        self.event.set()

        for thread in threads:
            thread.join(timeout=5)
        self.assertEqual(results, [True] * 3)

    def test_a_killed_process_does_not_block_the_others(self) -> None:
        killed, alive = self.start_waiting(), self.start_waiting()
        # it has said that it's ready, now let it really wait
        time.sleep(0.2)
        os.kill(killed.pid, signal.SIGKILL)
        killed.join(timeout=5)

        setter = threading.Thread(target=self.event.set, daemon=True)
        setter.start()
        setter.join(timeout=5)

        self.assertFalse(setter.is_alive())
        self.assertTrue(self.woken.acquire(timeout=5))
        alive.join(timeout=5)
        self.assertEqual(alive.exitcode, 0)


if __name__ == "__main__":
    unittest.main()
