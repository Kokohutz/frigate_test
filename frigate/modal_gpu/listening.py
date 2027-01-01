"""Lets a small machine at Modal listen to recordings, while no device does.

It has no GPU, so it's awake within seconds and costs little. That's why it doesn't wait
for a batch: whoever is away may want to know about a broken window soon. It only gets
recordings that don't sound like those before, and a share of the money of its own.
"""

import logging
import math
import time
from collections import deque
from threading import Event, Thread
from typing import Any

import numpy as np

from frigate.config import FrigateConfig
from frigate.config.modal import ModalAccountConfig
from frigate.modal_gpu.runner import (
    MAX_PAUSE,
    MIN_PAUSE,
    ModalRunner,
    Phase,
    Problem,
    Rest,
    find_problem,
)
from frigate.modal_gpu.server import NotReady, Refused, Server
from frigate.sounds.answers import HeardBody
from frigate.sounds.ear import UNUSUAL
from frigate.sounds.package import Wanted, pack
from frigate.sounds.recognizer import MAX_RECORDINGS, SoundRecognizer

logger = logging.getLogger(__name__)

# seconds between two looks at whether there's something to listen to
TICK = 5.0
# Waking it up costs more than listening, so it sleeps for a while, and then listens to all
# that was recorded in the meantime. That's so many seconds if something has a rating of
# CLEAR or more, and up to the longer time if it's only a bit unusual
MIN_SLEEP, MAX_SLEEP = 30.0, 300.0
CLEAR = 4.0

# how often to ask whether it's awake, and how long that may take
WAKE_PAUSE = 0.5
WAKE_TIMEOUT = 60.0
# the longest that it may take to send a few recordings and to listen to them
TIMEOUT = 30.0

# how many of those that it couldn't deal with it remembers
MAX_REFUSED = 500


class _Stopped(Exception):
    """It has to stop what it's doing."""


class ModalListener:
    """Takes care of the machine that listens, in the background."""

    def __init__(self, runner: ModalRunner, recognizer: SoundRecognizer) -> None:
        """Get ready to start.

        Args:
            runner: Knows the accounts and how much money is left
            recognizer: Decides which recordings somebody has to listen to
        """
        self.runner = runner
        self.recognizer = recognizer
        self.stop = Event()
        self.phase = Phase.ASLEEP
        self.slept_at = -math.inf
        # why it didn't work the last time
        self.problem: Problem | None = None
        # accounts that are left alone for a while, by their names in the settings
        self.resting: dict[str, Rest] = {}
        # The last recordings that it couldn't deal with. Devices may still try
        self.refused: deque[str] = deque(maxlen=MAX_REFUSED)
        # and those that it got together with one of them
        self.suspects: deque[str] = deque(maxlen=MAX_REFUSED)

    def start(self) -> None:
        """Start working in the background."""
        Thread(target=self._work, name="modal-listener", daemon=True).start()

    def close(self) -> None:
        """Stop working. The machine falls asleep by itself."""
        self.stop.set()

    def describe(self) -> dict[str, Any]:
        """Tell what it's doing, and what came out of it today."""
        rests = [self.resting[name].until for name in self._get_resting()]
        return {
            **self.runner.describe_listening(),
            "enabled": self.runner.may_listen(self.runner.get_config()),
            "phase": self.phase,
            "problem": self.problem,
            "paused_until": (
                time.time() + min(rests) - time.monotonic()
                if self.problem and rests
                else None
            ),
        }

    def _work(self) -> None:
        while not self.stop.wait(TICK):
            try:
                self._tick()
            except Exception:
                logger.exception("Modal can't listen to recordings for now")

    def _tick(self) -> None:
        """Listen to what's unusual, if it's time for that and nobody else does."""
        config = self.runner.get_config()
        slept = time.monotonic() - self.slept_at

        if (
            slept < MIN_SLEEP
            or not self.runner.may_listen(config)
            or self.recognizer.get_helpers()
        ):
            return

        rating = self.recognizer.find_rating(config, self.refused)

        if rating < UNUSUAL or slept < _get_sleep(rating):
            return

        wanted = self._lend(config)

        if not wanted:
            return

        try:
            if chosen := self.runner.find_listener(config, self._get_resting()):
                self._listen(*chosen, wanted)
        finally:
            self._give_back(wanted)

    def _get_resting(self) -> set[str]:
        now = time.monotonic()
        return {name for name, rest in self.resting.items() if rest.until > now}

    def _lend(self, config: FrigateConfig) -> list[Wanted]:
        """Get the next recordings that it has to listen to."""
        wanted = self.recognizer.lend(config, MAX_RECORDINGS, self.refused)
        chosen = [each for each in wanted if each.recording not in self.suspects]

        if not chosen:
            # one by one, which tells which of them is to blame. The most recent one first
            chosen = wanted[-1:]

        self._give_back([each for each in wanted if each not in chosen])
        return chosen

    def _give_back(self, recordings: list[Wanted]) -> None:
        self.recognizer.take_back([wanted.recording for wanted in recordings])

    def _listen(
        self, account: ModalAccountConfig, server: Server, wanted: list[Wanted]
    ) -> None:
        """Let it listen until nothing or no money is left, or a device does it.

        Args:
            account: Who pays for it
            server: The machine
            wanted: The first recordings
        """
        recordings = sounds = 0

        try:
            self.phase = Phase.WAKING
            self._wake_up(account, server)
            self.phase = Phase.AWAKE

            while wanted:
                try:
                    found = self._send(account, server, wanted)
                except NotReady:
                    # it fell asleep again, as it took a while to read them
                    self._wake_up(account, server)
                    found = self._send(account, server, wanted)

                sounds += self.recognizer.save(
                    self.runner.get_config(), zip(wanted, found, strict=True)
                )
                recordings += len(wanted)
                self._give_back(wanted)
                self.problem = None
                self.resting.pop(account.name, None)
                wanted = (
                    []
                    if self.recognizer.get_helpers()
                    else self._lend(self.runner.get_config())
                )
        except _Stopped:
            pass
        except Exception as e:
            self._rest(account, e)
        finally:
            self._give_back(wanted)
            self.phase = Phase.ASLEEP
            self.slept_at = time.monotonic()
            self.runner.note_listened(recordings, sounds)

        if recordings:
            logger.debug(
                "Modal has listened to %s recordings and heard %s sounds",
                recordings,
                sounds,
            )

    def _wake_up(self, account: ModalAccountConfig, server: Server) -> None:
        deadline = time.monotonic() + WAKE_TIMEOUT

        while True:
            try:
                with _Paid(self.runner, account):
                    server.get_ready()
                    return
            except NotReady:
                if time.monotonic() > deadline:
                    raise

            if self.stop.wait(WAKE_PAUSE):
                raise _Stopped

    def _send(
        self, account: ModalAccountConfig, server: Server, wanted: list[Wanted]
    ) -> list[HeardBody | None]:
        """Let it listen to a few recordings.

        Returns:
            What it has heard in each of them, or None for those that can't be decoded
        """
        try:
            with _Paid(self.runner, account):
                found = server.listen(pack("0", wanted), TIMEOUT).found

            if len(found) != len(wanted):
                raise Refused("The results don't fit")
        except (_Stopped, NotReady):
            raise
        except Exception as e:
            if find_problem(e) != Problem.LOGIN:
                # if it was only one, that one is to blame
                blamed = self.refused if len(wanted) == 1 else self.suspects
                blamed.extend(each.recording for each in wanted)

            raise

        return found

    def _rest(self, account: ModalAccountConfig, error: Exception) -> None:
        """Leave an account alone for a while, which gets longer each time."""
        self.problem = find_problem(error)
        former = self.resting.get(account.name)
        failures = former.failures + 1 if former else 1
        pause = min(MAX_PAUSE, MIN_PAUSE * 2 ** (failures - 1))
        self.resting[account.name] = Rest(
            self.problem, failures, time.monotonic() + pause
        )
        logger.warning(
            "The account %s at Modal doesn't listen to recordings for %s minutes: %s %s",
            account.name,
            round(pause / 60),
            self.problem,
            # other texts could contain the address
            error if isinstance(error, (NotReady, Refused)) else type(error).__name__,
        )


def _get_sleep(rating: float) -> float:
    """Tell how many seconds it may sleep while such a recording waits."""
    return float(np.interp(rating, (UNUSUAL, CLEAR), (MAX_SLEEP, MIN_SLEEP)))


class _Paid:
    """Counts what a request costs, as if it takes as long as it may until it's over."""

    def __init__(self, runner: ModalRunner, account: ModalAccountConfig) -> None:
        self.runner = runner
        self.account = account

    def __enter__(self) -> None:
        if not self.runner.pay_for_sounds(self.account, TIMEOUT):
            raise _Stopped

    def __exit__(self, *_: Any) -> None:
        self.runner.settle_sounds(self.account, TIMEOUT)
