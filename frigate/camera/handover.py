"""Passes pictures on to detection, also when it has no time for all of them.

There is room for two pictures between capturing and detection, which evens out short
delays. On a server with less time than detection takes, though, these two would always
be old ones, and newer ones would be left out in favor of them. Everything that
detection finds would come seconds late. So as soon as there is no room for a picture,
only one waits at a time, and each new one takes its place until detection gets to it.

Decoding takes its time even for pictures that detection never gets to. On a very
crowded server that's most of the time there is, and detection makes better use of it.
A video stream has a complete picture every second or so, which can be decoded alone.
If detection has no time for more pictures than that, these are all that gets decoded.
"""

import queue
from collections import deque
from contextlib import suppress
from typing import Any

from frigate.camera.resting import RestNotes

# for how many seconds detection has to get every picture until it counts as keeping up
KEPT_UP_FOR = 3.0
# decoding every picture is worth it if detection gets this many times as many as there
# are complete ones
WORTH_IT = 1.2
# complete pictures have to come at least this often to be all that detection gets
MAX_INTERVAL = 3.0
# for how many seconds it gets no others, at first and at most. That doubles whenever
# it was too early to stop, which is if it starts again within some seconds
SPARSE_FOR = 5.0
MAX_SPARSE_FOR = 30.0
RELAPSE_AFTER = 20.0


class Handover:
    """Hands pictures on to a camera's detection process."""

    def __init__(
        self,
        camera: str,
        frame_queue: Any,
        fps: int,
        frame_count: int,
        frame_index: int,
        notes: RestNotes | None,
    ) -> None:
        """Set up the handover.

        Args:
            camera: The camera's name
            frame_queue: Takes the names and times of pictures to detection
            fps: Pictures per second that detection could have
            frame_count: How many pictures fit into the camera's shared memory
            frame_index: The first place in there to use
            notes: What the camera's processes tell each other
        """
        self.camera = camera
        self.queue = frame_queue
        self.notes = notes
        # the places in shared memory, first the one that the next picture belongs in,
        # last the one whose picture is the newest that detection got
        self.places = deque(range(frame_count))
        self.places.rotate(-frame_index)
        # whether there's too little time to look at all pictures, the times of those
        # that detection got lately, and when it last missed one
        self.is_short = False
        self.given: deque[float] = deque(maxlen=round(2 * KEPT_UP_FOR * fps))
        self.missed_at = 0.0
        # whether there isn't even time to decode all of them, since when it is so or
        # not, and for how many seconds it's going to be
        self.is_sparse = False
        self.changed_at: float | None = None
        self.sparse_for = 0.0
        self._set_short(False)

    @property
    def index(self) -> int:
        """The place in shared memory for the next picture."""
        return self.places[0]

    @property
    def name(self) -> str:
        """What the frame manager calls that place."""
        return f"{self.camera}_frame{self.index}"

    def put(self, frame_time: float, patience: float = 0.0) -> int:
        """Tell detection about the picture that is in the next place now.

        Args:
            frame_time: Its time
            patience: Seconds to wait until there is room for it

        Returns:
            How many pictures detection won't get now because this one is newer
        """
        picture = (self.name, frame_time)
        self.places.rotate(-1)
        left_out = self._take_back() if self.is_short else 0

        try:
            self.queue.put(picture, patience > 0, max(0.0, patience))
        except queue.Full:
            left_out = self._take_back()
            self._set_short(True)
            self.queue.put(picture)

        for _ in range(min(left_out, len(self.given))):
            self.given.pop()

        self.given.append(frame_time)

        if left_out:
            self.missed_at = frame_time
        elif (
            self.is_short
            and not self.is_sparse
            and abs(frame_time - self.missed_at) > KEPT_UP_FOR
        ):
            self._set_short(False)

        return left_out

    def begin(self, now: float) -> None:
        """Start to watch anew how many pictures detection has time for."""
        self.given.clear()

        if not self.is_sparse:
            self.changed_at = now

    def weigh(self, now: float, is_late: bool, interval: float | None) -> bool:
        """Decide whether it's worth it to decode every picture.

        Args:
            now: When the next picture came in
            is_late: Whether decoding has fallen too far behind
            interval: Seconds between two complete pictures, None if they don't come
                steadily or can't be decoded alone

        Returns:
            Whether only complete ones should be decoded for now
        """
        if self.changed_at is None:
            self.changed_at = now

        elapsed = abs(now - self.changed_at)

        if self.is_sparse:
            keeps_up = abs(now - self.missed_at) >= min(KEPT_UP_FOR, self.sparse_for)

            if not is_late and keeps_up and elapsed >= self.sparse_for:
                self.is_sparse = False
                self.changed_at = self.missed_at = now

            return self.is_sparse

        # without one for too long, this is no more than a way to catch up
        is_steady = interval is not None and interval <= MAX_INTERVAL

        if is_late or (is_steady and self._gets_few(now, elapsed, interval or 0.0)):
            if not is_steady:
                self.sparse_for = 0.0
            elif elapsed < RELAPSE_AFTER:
                self.sparse_for = min(MAX_SPARSE_FOR, 2 * self.sparse_for or SPARSE_FOR)
            else:
                self.sparse_for = SPARSE_FOR

            self.is_sparse = True
            self.changed_at = self.missed_at = now
            self._set_short(True)

        return self.is_sparse

    def _gets_few(self, now: float, elapsed: float, interval: float) -> bool:
        """Whether detection gets no more pictures than there are complete ones."""
        window = max(KEPT_UP_FOR, 3 * interval)

        if not self.is_short or elapsed < window:
            return False

        got = sum(now - window < time <= now for time in self.given)
        return got <= WORTH_IT * window / interval

    def _take_back(self) -> int:
        """Take back the pictures that are waiting, and use their places next."""
        waiting = []

        with suppress(queue.Empty):
            while True:
                name, _ = self.queue.get_nowait()
                waiting.append(int(name.rpartition("_frame")[2]))

        for index in reversed(waiting):
            # one from before ffmpeg was started again may have had the place of the
            # picture that is about to be handed on
            if index != self.places[-1]:
                self.places.remove(index)
                self.places.appendleft(index)

        return len(waiting)

    def _set_short(self, is_short: bool) -> None:
        self.is_short = is_short

        if self.notes is not None:
            self.notes.is_short = is_short
