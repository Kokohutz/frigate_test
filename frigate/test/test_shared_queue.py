"""Tests for the short queue between processes."""

import multiprocessing as mp
import os
import queue
import signal
import threading
import time
import unittest

from frigate.util.shared_queue import SharedQueue


def echo(source: SharedQueue, target: SharedQueue) -> None:
    while True:
        target.put(source.get())


class TestSharedQueue(unittest.TestCase):
    def setUp(self) -> None:
        self.queue = SharedQueue(2)

    def start_echo(self, target: SharedQueue) -> mp.Process:
        # the way Frigate starts its processes
        process = mp.get_context("forkserver").Process(
            target=echo, args=(self.queue, target), daemon=True
        )
        process.start()
        self.addCleanup(process.join)
        self.addCleanup(process.kill)
        self.queue.put("are you there?")
        self.assertEqual(target.get(timeout=30), "are you there?")
        return process

    def test_messages_come_out_in_order(self) -> None:
        self.assertTrue(self.queue.empty())
        self.queue.put(("yard_frame3", 1700000000.123456))
        self.queue.put("second")
        self.assertFalse(self.queue.empty())

        self.assertEqual(self.queue.get(), ("yard_frame3", 1700000000.123456))
        self.queue.put("third")
        self.assertEqual(self.queue.get(), "second")
        self.assertEqual(self.queue.get_nowait(), "third")
        self.assertTrue(self.queue.empty())

    def test_has_room_for_that_many(self) -> None:
        for maxsize in (1, 2, 4, 16):
            with self.subTest(maxsize=maxsize):
                short = SharedQueue(maxsize)

                for index in range(maxsize):
                    short.put(index, block=False)

                with self.assertRaises(queue.Full):
                    short.put("too many", block=False)

                self.assertEqual(short.get(), 0)
                short.put("fits again", block=False)

    def test_waits_no_longer_than_asked(self) -> None:
        for timeout, block in ((0.1, True), (0, True), (0, False)):
            with self.subTest(timeout=timeout, block=block):
                started = time.monotonic()
                with self.assertRaises(queue.Empty):
                    self.queue.get(block, timeout)
                self.assertAlmostEqual(time.monotonic() - started, timeout, delta=0.05)

        self.queue.put(1)
        self.queue.put(2)
        started = time.monotonic()
        with self.assertRaises(queue.Full):
            self.queue.put(3, timeout=0.1)
        self.assertAlmostEqual(time.monotonic() - started, 0.1, delta=0.05)

    def test_waits_until_there_is_room_or_something(self) -> None:
        results = []
        getter = threading.Thread(target=lambda: results.append(self.queue.get()))
        getter.start()
        time.sleep(0.1)
        self.assertEqual(results, [])
        self.queue.put("here it is")
        getter.join(timeout=5)
        self.assertEqual(results, ["here it is"])

        self.queue.put(1)
        self.queue.put(2)
        putter = threading.Thread(target=self.queue.put, args=(3,))
        putter.start()
        time.sleep(0.1)
        self.assertTrue(putter.is_alive())
        self.assertEqual(self.queue.get(), 1)
        putter.join(timeout=5)
        self.assertFalse(putter.is_alive())
        self.assertEqual([self.queue.get(), self.queue.get()], [2, 3])

    def test_a_message_can_be_taken_away_from_one_who_waits(self) -> None:
        """As two may wake up for the same one, but only one of them gets it."""
        results: queue.Queue = queue.Queue()

        def wait() -> None:
            try:
                results.put(self.queue.get(timeout=1))
            except queue.Empty:
                results.put(None)

        threads = [threading.Thread(target=wait) for _ in range(5)]
        for thread in threads:
            thread.start()
        time.sleep(0.1)
        self.queue.put("only one")
        for thread in threads:
            thread.join(timeout=5)

        self.assertEqual(sorted(map(str, results.queue)), ["None"] * 4 + ["only one"])

    def test_does_not_cut_a_message(self) -> None:
        with self.assertRaises(ValueError):
            self.queue.put("a" * 5000)

        self.assertTrue(self.queue.empty())
        self.queue.put("a" * 4000)
        self.assertEqual(self.queue.get(), "a" * 4000)

    def test_reaches_other_processes(self) -> None:
        answers = SharedQueue(2)
        self.start_echo(answers)

        for index in range(100):
            self.queue.put(("yard_frame", index))
            self.assertEqual(answers.get(timeout=5), ("yard_frame", index))

    def test_a_killed_process_does_not_block_the_others(self) -> None:
        answers = SharedQueue(2)
        killed = self.start_echo(answers)
        # let it really wait
        time.sleep(0.1)
        os.kill(killed.pid, signal.SIGKILL)
        killed.join(timeout=5)

        self.queue.put(1, block=False)
        self.queue.put(2, block=False)
        self.assertEqual([self.queue.get(), self.queue.get()], [1, 2])

        # another one takes its place
        self.start_echo(answers)
        self.queue.put("hello again")
        self.assertEqual(answers.get(timeout=5), "hello again")


if __name__ == "__main__":
    unittest.main()
