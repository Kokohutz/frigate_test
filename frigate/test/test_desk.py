"""Tests for handing out work, so that nobody does anything twice."""

import unittest
from collections.abc import Collection
from typing import NamedTuple
from unittest.mock import patch

from frigate.util.desk import Desk


class Item(NamedTuple):
    id: int


class TestDesk(unittest.TestCase):
    def setUp(self) -> None:
        self.desk: Desk[str] = Desk(max_time=60, max_break=10)
        self.now = 1000.0
        clock = patch("frigate.util.desk.time.time", lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)

    def find(self, busy: Collection[str]) -> list[Item]:
        """Find the first two of four things that nobody does yet."""
        return [Item(i) for i in range(1, 5) if str(i) not in busy][:2]

    def choose(self) -> list[int]:
        with self.desk.choose(self.find) as found:
            return [item.id for item in found]

    def test_nobody_gets_what_somebody_else_is_choosing(self) -> None:
        with self.desk.choose(self.find) as found:
            self.assertEqual(found, [Item(1), Item(2)])
            self.assertEqual(self.choose(), [3, 4])

        self.assertEqual(self.choose(), [1, 2])

        # also if something goes wrong on the way
        with self.assertRaises(OSError), self.desk.choose(self.find):
            raise OSError("broken")

        self.assertEqual(self.choose(), [1, 2])

    def test_a_helper_does_it_once(self) -> None:
        id = self.desk.give("phone", ["1", "2"], "both")
        self.assertEqual(self.choose(), [3, 4])
        # others don't know anything about it
        self.assertIsNone(self.desk.take("tablet", id))
        self.assertIsNone(self.desk.take("phone", "another"))
        # an answer that's of no use doesn't count
        self.assertIsNone(self.desk.take("phone", id, lambda work: work == "one"))
        self.assertEqual(self.choose(), [3, 4])
        self.assertEqual(self.desk.take("phone", id), "both")
        self.assertIsNone(self.desk.take("phone", id))
        self.assertEqual(self.choose(), [1, 2])

    def test_others_take_over_from_those_who_leave(self) -> None:
        phone = self.desk.give("phone", ["1"], "one")
        self.desk.give("tablet", ["2"], "two")
        self.assertEqual(self.desk.get_helpers(), ["phone", "tablet"])
        self.desk.let_go("phone")
        self.assertEqual(self.desk.get_helpers(), ["tablet"])
        self.assertEqual(self.choose(), [1, 3])
        self.assertIsNone(self.desk.take("phone", phone))

        # this one asks for something else, so it's still there
        self.desk.give_up("tablet")
        self.assertEqual(self.choose(), [1, 2])
        self.assertEqual(self.desk.get_helpers(), ["tablet"])

    def test_others_take_over_from_those_who_say_nothing(self) -> None:
        id = self.desk.give("phone", ["1"], "one")
        self.now += 59
        self.assertEqual(self.choose(), [2, 3])
        self.assertEqual(self.desk.get_helpers(), ["phone"])
        self.now += 1
        self.assertEqual(self.choose(), [1, 2])
        self.assertEqual(self.desk.get_helpers(), [])
        self.assertIsNone(self.desk.take("phone", id))

    def test_knows_who_helps(self) -> None:
        self.assertEqual(self.desk.get_helpers(), [])
        self.desk.note_helper("phone")
        self.now += 9
        self.assertEqual(self.desk.get_helpers(), ["phone"])
        self.now += 1
        self.assertEqual(self.desk.get_helpers(), [])

        # it was busy for longer than that
        id = self.desk.give("phone", ["1"], "one")
        self.now += 50
        self.desk.take("phone", id)
        self.now += 9
        self.assertEqual(self.desk.get_helpers(), ["phone"])

    def test_keeps_what_is_lent_or_left_out(self) -> None:
        self.desk.lend(["1", "3"])
        self.desk.leave_out("2")
        self.now += 1_000_000
        self.assertEqual(self.choose(), [4])
        self.assertEqual(self.desk.get_busy(), {"1", "2", "3"})
        self.desk.take_back(["1", "another"])
        self.assertEqual(self.choose(), [1, 4])


if __name__ == "__main__":
    unittest.main()
