"""Tests for keeping messages until they're sent."""

import threading
import time
import unittest
from typing import Any
from unittest.mock import MagicMock, patch

from frigate.config.messages import ChannelEnum
from frigate.messages import outbox
from frigate.messages.channels import Message, NotSent, Suspended, Trouble
from frigate.messages.outbox import Delivery, DeliveryState, Outbox

REFUSED = NotSent(Trouble.refused, "401: Unauthorized")
UNREACHABLE = NotSent(Trouble.unreachable, retry_after=0)


class TestOutbox(unittest.TestCase):
    def setUp(self) -> None:
        # nobody wants to wait here
        self.enterContext(patch.object(outbox, "PAUSES", (0.01,)))
        # what happens to each message, None means that it's sent
        self.results: list[Exception | None] = []
        self.sent: list[str] = []
        self.has_tried = threading.Semaphore(0)
        self.note = MagicMock(side_effect=lambda _: self.has_tried.release())
        self.outbox = Outbox(ChannelEnum.telegram, self.deliver, self.note)
        self.addCleanup(self.outbox.finish, 5)
        self.addCleanup(self.outbox.close)

    def deliver(self, session: Any, channel: ChannelEnum, message: Message) -> None:
        self.assertEqual(channel, ChannelEnum.telegram)
        result = self.results.pop(0) if self.results else None

        if result is not None:
            raise result

        self.sent.append(message.title)

    def put(self, title: str, **facts: Any) -> Delivery:
        delivery = Delivery(channel=ChannelEnum.telegram, **facts)
        self.outbox.put(Message(title, "", time.time()), delivery)
        return delivery

    def wait_for_tries(self, count: int) -> None:
        for _ in range(count):
            self.assertTrue(self.has_tried.acquire(timeout=5))

    def test_messages_are_sent_in_order(self) -> None:
        deliveries = [self.put(title) for title in "abc"]
        self.wait_for_tries(3)

        self.assertEqual(self.sent, ["a", "b", "c"])
        self.assertEqual(
            [delivery.state for delivery in deliveries], [DeliveryState.sent] * 3
        )
        self.assertAlmostEqual(self.outbox.last_sent or 0, time.time(), delta=5)
        self.assertEqual(self.outbox.last_sent, deliveries[-1].tried)
        self.assertEqual(len(self.outbox.letters), 0)

    def test_nothing_runs_until_there_is_a_message(self) -> None:
        self.assertIsNone(self.outbox._thread)

    def test_it_is_tried_again_in_order(self) -> None:
        self.results = [UNREACHABLE, NotSent(Trouble.busy, "429", 0.02)]
        first, second = self.put("a"), self.put("b")
        self.wait_for_tries(4)

        self.assertEqual(self.sent, ["a", "b"])
        self.assertEqual((first.state, first.trouble), (DeliveryState.sent, None))
        self.assertEqual(second.state, DeliveryState.sent)
        self.assertIsNone(self.outbox.problem)

    def test_nobody_wants_to_get_it(self) -> None:
        """That's no problem, but it wasn't sent either."""
        self.results = [NotSent(Trouble.refused, "403"), Suspended()]
        self.put("a")
        delivery = self.put("b")
        self.wait_for_tries(2)

        self.assertEqual(delivery.state, DeliveryState.suspended)
        self.assertIsNone(delivery.trouble)
        self.assertEqual(len(self.outbox.letters), 0)
        # nobody knows more about the way itself than before
        self.assertIsNone(self.outbox.last_sent)
        self.assertIsNotNone(self.outbox.problem)

    def test_what_is_known_while_it_waits(self) -> None:
        self.enterContext(patch.object(outbox, "PAUSES", (100,)))
        self.results = [NotSent(Trouble.broken, "503: Sorry", 0)]
        delivery = self.put("a")
        self.wait_for_tries(1)

        self.assertEqual(delivery.state, DeliveryState.waiting)
        self.assertEqual(delivery.trouble, Trouble.broken)
        self.assertEqual(delivery.detail, "503: Sorry")
        problem = self.outbox.problem
        assert problem is not None
        self.assertEqual(problem.trouble, Trouble.broken)
        self.assertFalse(problem.is_final)
        self.assertAlmostEqual(self.outbox._next_try, time.monotonic() + 100, delta=5)

    def test_the_pauses_get_longer(self) -> None:
        self.enterContext(patch.object(outbox, "PAUSES", (10, 60, 300)))
        self.results = [UNREACHABLE] * 6
        self.put("a")
        pauses = []

        for _ in range(5):
            self.wait_for_tries(1)

            with self.outbox._has_changed:
                pauses.append(round(self.outbox._next_try - time.monotonic(), -1))
                self.outbox._next_try = 0
                self.outbox._has_changed.notify()

        self.assertEqual(pauses, [10, 60, 300, 300, 300])

    def test_a_service_can_ask_for_a_longer_pause(self) -> None:
        self.results = [NotSent(Trouble.busy, "429", 200.0)]
        self.put("a")
        self.wait_for_tries(1)

        self.assertAlmostEqual(self.outbox._next_try, time.monotonic() + 200, delta=5)

    def test_it_goes_on_at_once_after_a_change(self) -> None:
        self.enterContext(patch.object(outbox, "PAUSES", (1000,)))
        self.results = [UNREACHABLE]
        self.put("a")
        self.put("b")
        self.wait_for_tries(1)
        self.assertEqual(self.sent, [])

        self.outbox.wake()
        self.wait_for_tries(2)
        self.assertEqual(self.sent, ["a", "b"])

    def test_a_message_that_is_refused_does_not_hold_up_others(self) -> None:
        self.results = [REFUSED]
        first, second = self.put("a"), self.put("b")
        self.wait_for_tries(2)

        self.assertEqual(self.sent, ["b"])
        self.assertEqual(first.state, DeliveryState.failed)
        self.assertEqual(first.trouble, Trouble.refused)
        self.assertEqual(second.state, DeliveryState.sent)

    def test_a_refusal_is_a_problem_until_somebody_changes_something(self) -> None:
        self.results = [REFUSED]
        self.put("a")
        self.wait_for_tries(1)

        problem = self.outbox.problem
        assert problem is not None
        self.assertTrue(problem.is_final)
        self.assertEqual(problem.detail, "401: Unauthorized")

        # it's the same problem as long as it lasts
        self.results = [UNREACHABLE, REFUSED]
        self.put("b")
        self.wait_for_tries(2)
        assert self.outbox.problem is not None
        self.assertEqual(self.outbox.problem.since, problem.since)

    def test_unknown_errors_say_nothing_secret(self) -> None:
        self.results = [RuntimeError("https://example.com/secret")]

        with self.assertLogs("frigate.messages.outbox", "WARNING") as logs:
            delivery = self.put("a")
            self.put("b")
            self.wait_for_tries(2)

        self.assertEqual(delivery.trouble, Trouble.broken)
        self.assertEqual(delivery.detail, "RuntimeError")
        self.assertNotIn("secret", str(logs.output))
        self.assertEqual(self.sent, ["b"])

    def test_only_the_newest_ones_are_kept(self) -> None:
        self.enterContext(patch.object(outbox, "PAUSES", (1000,)))
        self.enterContext(patch.object(outbox, "MOST_WAITING", 3))
        self.results = [UNREACHABLE]
        first = self.put("a")
        self.wait_for_tries(1)
        others = [self.put(title) for title in "bcde"]

        self.assertEqual(first.state, DeliveryState.failed)
        self.assertEqual(others[0].state, DeliveryState.failed)
        # it was never tried, but that's why
        self.assertEqual(others[0].trouble, Trouble.unreachable)

        self.outbox.wake()
        self.wait_for_tries(3)
        self.assertEqual(self.sent, ["c", "d", "e"])

    def test_one_that_was_given_up_while_it_was_sent(self) -> None:
        """It was sent all the same, and the next one isn't lost."""
        self.enterContext(patch.object(outbox, "MOST_WAITING", 1))
        is_sending, may_go_on = threading.Event(), threading.Event()
        deliver = self.outbox.deliver

        def deliver_slowly(*args: Any) -> None:
            is_sending.set()
            may_go_on.wait(5)
            deliver(*args)

        self.outbox.deliver = deliver_slowly
        first = self.put("a")
        self.assertTrue(is_sending.wait(5))
        second = self.put("b")
        self.assertEqual(first.state, DeliveryState.failed)
        may_go_on.set()
        self.wait_for_tries(2)

        self.assertEqual(self.sent, ["a", "b"])
        self.assertEqual((first.state, first.trouble), (DeliveryState.sent, None))
        self.assertEqual(second.state, DeliveryState.sent)

    def test_nobody_needs_an_old_message(self) -> None:
        """Frigate may have been off for days."""
        old = self.put("a", since=time.time() - outbox.TOO_OLD - 10)
        new = self.put("b", since=time.time() - outbox.TOO_OLD + 60)
        self.wait_for_tries(1)

        self.assertEqual(self.sent, ["b"])
        self.assertEqual((old.state, old.trouble), (DeliveryState.failed, Trouble.late))
        self.assertIsNone(old.tried)
        self.assertEqual(new.state, DeliveryState.sent)

    def test_what_waits_when_it_is_closed_stays_that_way(self) -> None:
        self.enterContext(patch.object(outbox, "PAUSES", (1000,)))
        self.results = [UNREACHABLE]
        first, second = self.put("a"), self.put("b")
        self.wait_for_tries(1)

        self.outbox.close()
        self.outbox.finish(5)
        third = self.put("c")

        assert self.outbox._thread is not None
        self.assertFalse(self.outbox._thread.is_alive())
        self.assertEqual(self.sent, [])

        for delivery in (first, second, third):
            self.assertEqual(delivery.state, DeliveryState.waiting)

    def test_it_goes_on_if_the_result_cannot_be_kept(self) -> None:
        def note(_: Outbox) -> None:
            self.has_tried.release()
            raise RuntimeError("the disk is full")

        self.outbox.note = note

        with self.assertLogs("frigate.messages.outbox", "ERROR"):
            self.put("a")
            self.put("b")
            self.wait_for_tries(2)

        self.assertEqual(self.sent, ["a", "b"])


if __name__ == "__main__":
    unittest.main()
