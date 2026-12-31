"""Tells which picture of the server a picture on a viewing device is.

The device shows the same video, but later, and counts its time in its own way. The
two are matched by what moves in them. Every now and then, both make a tiny copy of
the picture, with nothing but its brightness. When somebody walks through, these copies
change in the same way on both sides, only at another time.

That works within a second or two of anything moving, whatever it is, and doesn't
depend on when the messages of the device arrive. Its time goes on evenly even if the
player stalls or skips something, so once it's known what to add, that stays right
until the player connects anew.
"""

from collections import deque

import cv2
import numpy as np

# size of the tiny copies
WIDTH = 32
HEIGHT = 18

# How far apart both times can be when the device reports a picture: it shows most
# videos a bit late, and a few a little earlier than the server gets them
MAX_AHEAD = 1.0
MAX_BEHIND = 9.0
STEP = 0.1

# seconds of the device's video to match, and how many copies it takes at least
MATCHED_TIME = 5.0
MIN_MATCHED = 3
# seconds of both videos to remember, as the device may be that far behind
MEMORY = MATCHED_TIME + MAX_BEHIND + MAX_AHEAD
# what lies between two copies is only known if they are this close together
MAX_GAP = 0.8

# seconds between two attempts to match them, and between two that only make sure
MATCH_INTERVAL = 0.5
CHECK_INTERVAL = 4.0

# How well they have to fit, from 0 to 1, and how much worse at any other time. If
# something moves in the same way again and again, nobody can tell which time it is
MIN_FIT = 0.6
MIN_LEAD = 0.15
# times this close to the best one are about the same
NEAR = 0.45
# how many copies would have to fit for half of the trust
DISTRUST = 0.5
# How much has to change on average between a tiny copy and the usual picture, as the
# sum of squares: about as much as one cell that is 20 levels brighter
MIN_CHANGE = 400.0

# how many of the latest matches to average, and how many in a row have to disagree
# with them until they count as wrong
MAX_MATCHES = 5
MAX_DOUBTS = 2


def shrink(luma: np.ndarray) -> np.ndarray:
    """Make a tiny copy of a picture.

    Args:
        luma: How bright each pixel is, in rows

    Returns:
        How bright each part of it is, compared to all of it, in one row
    """
    return center(cv2.resize(luma, (WIDTH, HEIGHT), interpolation=cv2.INTER_AREA))


def center(copy: np.ndarray) -> np.ndarray:
    """Leave out how bright a tiny copy is as a whole, which differs between devices."""
    flat = copy.astype(np.float32).ravel()
    return flat - flat.mean()


class TinyCopies:
    """Tiny copies of the pictures of a video from its last seconds."""

    def __init__(self) -> None:
        """Set up without any."""
        self.times: deque[float] = deque()
        self.copies: deque[np.ndarray] = deque()

    def __len__(self) -> int:
        return len(self.times)

    def add(self, time: float, copy: np.ndarray) -> None:
        """Remember the next one.

        Args:
            time: The time of the picture, which should be later than those before
            copy: What `shrink` or `center` returned for it
        """
        if self.times and time <= self.times[-1]:
            if self.times[-1] - time < MAX_GAP:
                # one that came twice, or in another order
                return

            # the video was started anew
            self.clear()

        self.times.append(time)
        self.copies.append(copy)

        while time - self.times[0] > MEMORY:
            self.times.popleft()
            self.copies.popleft()

    def clear(self) -> None:
        """Forget all of them."""
        self.times.clear()
        self.copies.clear()

    def last(self, seconds: float) -> tuple[np.ndarray, np.ndarray]:
        """The times and the copies from the last so many seconds."""
        start = next(
            (
                index
                for index, time in enumerate(self.times)
                if self.times[-1] - time <= seconds
            ),
            0,
        )
        return (
            np.array(self.times, np.float64)[start:],
            np.array(self.copies, np.float32)[start:],
        )


def match(
    few_times: np.ndarray,
    few: np.ndarray,
    many_times: np.ndarray,
    many: np.ndarray,
    shifts: np.ndarray,
) -> np.ndarray:
    """Tell how well two videos fit together if one of them is shifted in time.

    Args:
        few_times: When some tiny copies of one video were taken
        few: These copies
        many_times: When copies of the other one were taken, which should be more
        many: Those copies
        shifts: How many seconds to add to the times of the first one, for each attempt

    Returns:
        For every shift, how much what changes in both has in common, 1 if all of it
    """
    fits = np.zeros(len(shifts))

    if len(few) < MIN_MATCHED or len(many) < 2:
        return fits

    # where each of the few would be among the many
    at = few_times + shifts[:, None]
    before = np.searchsorted(many_times, at, side="right") - 1
    before = np.clip(before, 0, len(many) - 2)
    gaps = many_times[before + 1] - many_times[before]
    share = (at - many_times[before]) / gaps
    # what was before the first one, after the last one or in a gap isn't known
    is_known = (share >= 0) & (share <= 1) & (gaps <= MAX_GAP)
    count = np.maximum(1, is_known.sum(axis=1))

    # how much each of the many has to do with each of the few, for every shift
    weights = np.zeros((len(shifts), len(few), len(many)), np.float32)
    shift, index = np.nonzero(is_known)
    weights[shift, index, before[shift, index]] = 1 - share[shift, index]
    weights[shift, index, before[shift, index] + 1] = share[shift, index]
    # only what changes counts, so the average of the video has to go
    weights -= is_known[:, :, None] * (
        weights.sum(axis=1, keepdims=True) / count[:, None, None]
    )

    # numbers stay small without what never changes
    usual = many.mean(axis=0)
    few = few - usual
    many = many - usual
    own = few @ few.T
    both = np.einsum("sfm,fm->s", weights, few @ many.T)
    change = np.einsum("sfm,sfm->s", weights @ (many @ many.T), weights)
    few_change = is_known @ own.diagonal() - (
        np.einsum("sf,fg,sg->s", is_known, own, is_known) / count
    )

    is_usable = (count >= MIN_MATCHED) & (
        np.minimum(change, few_change) >= MIN_CHANGE * count
    )
    fits[is_usable] = both[is_usable] / np.sqrt(
        change[is_usable] * few_change[is_usable]
    )
    # a few copies are more likely to fit by chance
    fits *= count / (count + DISTRUST)
    return fits


def find_shift(shifts: np.ndarray, fits: np.ndarray) -> float | None:
    """Tell which shift is the right one, None if that isn't clear.

    Args:
        shifts: Evenly spread shifts
        fits: What `match` returned for them
    """
    best = int(fits.argmax())
    others = fits[np.abs(shifts - shifts[best]) > NEAR]

    if fits[best] < MIN_FIT or fits[best] - others.max(initial=0) < MIN_LEAD:
        return None

    if not 0 < best < len(shifts) - 1:
        return float(shifts[best])

    # the peak may be between two of them
    left, top, right = fits[best - 1 : best + 2]
    bend = left - 2 * top + right
    between = (left - right) / (2 * bend) if bend < 0 else 0.0
    return float(shifts[best] + between * (shifts[1] - shifts[0]))


class PictureClock:
    """Finds out how the time of one device's video relates to that of the server."""

    def __init__(self) -> None:
        """Set up without knowing anything."""
        # what to add to a time in the device's video to get that of the server
        self.offset: float | None = None
        self.shown = TinyCopies()
        # what to add if the device was neither behind nor ahead
        self.latest = 0.0
        self.matches: deque[float] = deque(maxlen=MAX_MATCHES)
        self.doubts = 0
        self.tried_at = float("-inf")

    def note(self, time: float, copy: np.ndarray, now: float) -> None:
        """Remember what the device shows.

        Args:
            time: The time in its video
            copy: The tiny copy of the picture
            now: The server's time when it told so
        """
        self.shown.add(time, copy)
        self.latest = now - time

    def compare(self, seen: TinyCopies, now: float) -> None:
        """Look for the same movement in both videos, if it's time to.

        Args:
            seen: The tiny copies of the pictures that the server had
            now: The server's time
        """
        is_settled = len(self.matches) == MAX_MATCHES
        interval = CHECK_INTERVAL if is_settled else MATCH_INTERVAL

        if now - self.tried_at < interval or not len(seen) or not len(self.shown):
            return

        self.tried_at = now
        shifts = self.latest + np.arange(-MAX_BEHIND, MAX_AHEAD + STEP / 2, STEP)
        shown_times, shown = self.shown.last(MATCHED_TIME)
        seen_times, copies = seen.last(MEMORY)

        if len(copies) > len(self.shown):
            fits = match(shown_times, shown, seen_times, copies, shifts)
        else:
            # it's the server that has only few pictures, and knows when they were
            shown_times, shown = self.shown.last(MEMORY)
            fits = match(seen_times, copies, shown_times, shown, -shifts)

        self._take(find_shift(shifts, fits))

    def _take(self, offset: float | None) -> None:
        """Take in the result of a match."""
        if offset is None:
            return

        if self.offset is not None and abs(offset - self.offset) > NEAR:
            self.doubts += 1

            if self.doubts < MAX_DOUBTS:
                return

            self.matches.clear()

        self.doubts = 0
        self.matches.append(offset)
        # both clocks may go at a slightly different speed, so it's never settled
        self.offset = float(np.median(self.matches))
