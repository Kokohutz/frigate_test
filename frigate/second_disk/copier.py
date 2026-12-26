"""Copies files without getting in the way of others."""

import contextlib
import errno
import os
import time
from multiprocessing.synchronize import Event as MpEvent
from pathlib import Path

from frigate.util.ownership import chown_to_runtime

MIB = pow(2, 20)

# Some file systems can't take what the system copies by itself
CANNOT_SEND = (errno.EINVAL, errno.ENOSYS, errno.EOPNOTSUPP)

# what a copy is called until it's complete
UNFINISHED = ".new"


class Unreadable(Exception):
    """This file can't be read, but others may."""


def is_full(error: OSError) -> bool:
    """There's no room left, or none that Frigate may use."""
    return error.errno in (errno.ENOSPC, errno.EDQUOT)


class Copier:
    """Copies one file after the other, not faster than it has to."""

    def __init__(self, stop_event: MpEvent) -> None:
        self._stop_event = stop_event

        # in MiB/s
        self.rate = 25.0
        # how far ahead of the rate it is, in seconds
        self._ahead = 0.0
        self._paced_at = time.monotonic()

        # when something was copied the last time. If the disk hangs, this does, too.
        self.alive = time.monotonic()
        self._can_send = True

    def copy(self, path: str, target: str) -> int | None:
        """Copy a file, and return its size once the disk has it for good.

        None if the file isn't there any more. An OSError is about the target.
        """
        try:
            source = os.open(path, os.O_RDONLY)
        except FileNotFoundError:
            return None
        except OSError as error:
            raise Unreadable(error.strerror) from error

        unfinished = f"{target}{UNFINISHED}"

        try:
            info = os.fstat(source)
            copy = self._create(unfinished)

            try:
                if not self._fill(copy, source, info.st_size):
                    return None

                os.fsync(copy)
                # reading it for this shouldn't push out what others need
                os.posix_fadvise(copy, 0, 0, os.POSIX_FADV_DONTNEED)
                os.posix_fadvise(source, 0, 0, os.POSIX_FADV_DONTNEED)
            finally:
                os.close(copy)

            with contextlib.suppress(OSError):
                os.utime(unfinished, ns=(info.st_atime_ns, info.st_mtime_ns))

            chown_to_runtime(unfinished)
            os.replace(unfinished, target)
            self.alive = time.monotonic()
            return info.st_size
        finally:
            os.close(source)

            # nothing is left of it if it's complete
            with contextlib.suppress(OSError):
                os.unlink(unfinished)

    def _create(self, path: str) -> int:
        """A new file together with its folders."""
        folder = os.path.dirname(path)

        if not os.path.isdir(folder):
            os.makedirs(folder, exist_ok=True)

            # the folders of the hour and the day may be new as well
            for level in (folder, *map(str, Path(folder).parents[:2])):
                chown_to_runtime(level)

        return os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o666)

    def _fill(self, copy: int, source: int, size: int) -> bool:
        """False if the source got shorter, because somebody deletes it."""
        done = 0

        while done < size:
            count = self._send(copy, source, done, min(MIB, size - done))

            if not count:
                return False

            done += count
            self.alive = time.monotonic()
            self._pace(count / MIB)

        return True

    def _send(self, copy: int, source: int, start: int, size: int) -> int:
        if self._can_send:
            try:
                return os.sendfile(copy, source, start, size)
            except OSError as error:
                if error.errno in CANNOT_SEND:
                    self._can_send = False

        # this also tells which of the two disks an error comes from
        try:
            data = os.pread(source, size, start)
        except OSError as error:
            raise Unreadable(error.strerror) from error

        return os.write(copy, data) if data else 0

    def _pace(self, size: float) -> None:
        """Leave time for others who use the disks."""
        now = time.monotonic()
        self._ahead = max(0.0, self._ahead - now + self._paced_at) + size / self.rate
        self._paced_at = now

        if self._ahead > 0.1:
            self._stop_event.wait(self._ahead)
