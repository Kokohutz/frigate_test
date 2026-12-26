"""Keeps messages until they're sent.

If a service can't be reached, its messages wait. So people still get them after the
internet was gone for a while, and one that hangs doesn't hold up the others.
"""

import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from enum import Enum
from typing import NamedTuple

import requests
from pydantic import BaseModel, Field

from frigate.config.messages import ChannelEnum
from frigate.messages.channels import Message, NotSent, Suspended, Trouble

logger = logging.getLogger(__name__)

MOST_WAITING = 50
# a message that couldn't be sent for so many seconds isn't sent any more
TOO_OLD = 6 * 60 * 60
# seconds until it's tried again, after each time it didn't work
PAUSES = (10, 60, 5 * 60, 15 * 60, 60 * 60)


class DeliveryState(str, Enum):
    waiting = "waiting"
    sent = "sent"
    failed = "failed"
    # nobody wanted to get it this way
    suspended = "suspended"


class Delivery(BaseModel):
    """What became of a message on one of its ways."""

    channel: ChannelEnum
    state: DeliveryState = DeliveryState.waiting
    # since when it's been on its way
    since: float = Field(default_factory=time.time)
    # when it was tried last
    tried: float | None = None
    # why it hasn't worked
    trouble: Trouble | None = None
    detail: str = ""


class Problem(BaseModel):
    """Why messages don't get through."""

    since: float
    trouble: Trouble
    detail: str
    # whether it only works again after somebody has changed something
    is_final: bool


class Letter(NamedTuple):
    message: Message
    delivery: Delivery


class Outbox:
    """Sends all messages that go the same way, one after the other."""

    def __init__(
        self,
        channel: ChannelEnum,
        deliver: Callable[[requests.Session, ChannelEnum, Message], None],
        note: Callable[["Outbox"], None],
    ) -> None:
        """Get ready.

        Args:
            channel: Which way they go
            deliver: Sends a message, or raises NotSent or Suspended
            note: Is called each time it has tried to send a message
        """
        self.channel = channel
        self.deliver = deliver
        self.note = note
        self.letters: deque[Letter] = deque()
        self.problem: Problem | None = None
        self.last_sent: float | None = None

        self._has_changed = threading.Condition()
        self._thread: threading.Thread | None = None
        self._is_closed = False
        # how often it didn't work since it last did
        self._failures = 0
        self._next_try = 0.0

    def put(self, message: Message, delivery: Delivery) -> None:
        """Send a message as soon as that's possible."""
        with self._has_changed:
            if self._is_closed:
                return

            if len(self.letters) >= MOST_WAITING:
                self._give_up()

            self.letters.append(Letter(message, delivery))

            if self._thread is None:
                self._thread = threading.Thread(
                    target=self._run, name=f"messages_{self.channel.value}", daemon=True
                )
                self._thread.start()

            self._has_changed.notify()

    def wake(self) -> None:
        """Try it again now, for example since the settings have changed."""
        with self._has_changed:
            self._failures = 0
            self._next_try = 0.0
            self._has_changed.notify()

    def close(self) -> None:
        """Send nothing more. What's waiting stays that way."""
        with self._has_changed:
            self._is_closed = True
            self._has_changed.notify()

    def finish(self, timeout: float) -> None:
        """Wait for the message that's being sent."""
        if self._thread is not None:
            self._thread.join(max(0, timeout))

    def _run(self) -> None:
        with requests.Session() as session:
            while (letter := self._wait()) is not None:
                self._send(session, letter)

    def _wait(self) -> Letter | None:
        """Wait for a message that can be sent now, None if there won't be any more."""
        with self._has_changed:
            while not self._is_closed:
                wait = self._next_try - time.monotonic() if self.letters else None

                if wait is None or wait > 0:
                    self._has_changed.wait(wait)
                elif time.time() - self.letters[0].delivery.since > TOO_OLD:
                    self._give_up()
                else:
                    return self.letters[0]

        return None

    def _give_up(self) -> None:
        """Don't send the message that has waited for the longest time."""
        delivery = self.letters.popleft().delivery
        delivery.state = DeliveryState.failed
        delivery.trouble = self.problem.trouble if self.problem else Trouble.late
        delivery.detail = self.problem.detail if self.problem else ""

    def _send(self, session: requests.Session, letter: Letter) -> None:
        error: NotSent | None = None
        state = DeliveryState.sent

        try:
            self.deliver(session, self.channel, letter.message)
        except Suspended:
            state = DeliveryState.suspended
        except NotSent as not_sent:
            error = not_sent
        except Exception as unknown:
            # it might contain the address, which is a secret
            name = type(unknown).__name__
            logger.error(f"Unable to send a message by {self.channel.value}: {name}")
            error = NotSent(Trouble.broken, name)

        with self._has_changed:
            is_done = self._note(letter, state, error)

            # it's gone already if there were too many others
            if is_done and self.letters and self.letters[0] is letter:
                self.letters.popleft()

        try:
            self.note(self)
        except Exception:
            logger.exception("Unable to keep what has become of a message")

    def _note(
        self, letter: Letter, state: DeliveryState, error: NotSent | None
    ) -> bool:
        """Note what became of a message, and tell whether that's final."""
        now = time.time()
        delivery = letter.delivery
        delivery.tried = now

        if error is None:
            delivery.state = state
            delivery.trouble, delivery.detail = None, ""

            if state == DeliveryState.sent:
                self.last_sent = now
                self.problem = None
                self._failures = 0

            return True

        if delivery.state != DeliveryState.waiting:
            return True

        delivery.trouble, delivery.detail = error.trouble, error.detail
        self.problem = Problem(
            since=self.problem.since if self.problem else now,
            trouble=error.trouble,
            detail=error.detail,
            is_final=error.retry_after is None,
        )
        logger.warning(
            f"A message wasn't sent by {self.channel.value}: {error.trouble.value} {error.detail}".rstrip()
        )

        if error.retry_after is not None:
            pause = PAUSES[min(self._failures, len(PAUSES) - 1)]
            self._next_try = time.monotonic() + max(pause, error.retry_after)
            self._failures += 1
            return False

        delivery.state = DeliveryState.failed
        return True
