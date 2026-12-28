"""Asks the file system, which can take hours to answer if a network drive is gone."""

import queue
import threading
from collections.abc import Callable
from typing import Any, TypeVar

T = TypeVar("T")

# A disk may have to wake up first
ANSWER_WITHIN = 30


class NotAnswering(Exception):
    """The disk takes too long."""


class Patience:
    """Waits for answers, but not forever."""

    def __init__(self, name: str) -> None:
        self._name = name
        self._hanging: list[threading.Thread] = []

    def ask(self, question: Callable[[], T]) -> T:
        """What the file system says, if it says something in time.

        Raises:
            NotAnswering: It takes too long
        """
        self._hanging = [thread for thread in self._hanging if thread.is_alive()]

        if len(self._hanging) > 2:
            raise NotAnswering

        answers: queue.SimpleQueue[Callable[[], T]] = queue.SimpleQueue()

        def ask() -> None:
            try:
                answer = question()
                answers.put(lambda: answer)
            except Exception as error:
                answers.put(_raise(error))

        thread = threading.Thread(target=ask, name=self._name, daemon=True)
        thread.start()

        try:
            answer = answers.get(timeout=ANSWER_WITHIN)
        except queue.Empty:
            self._hanging.append(thread)
            raise NotAnswering from None

        return answer()


def _raise(error: Exception) -> Callable[[], Any]:
    def answer() -> Any:
        raise error

    return answer
