"""Gives files another name, together with what the database says about them."""

import contextlib
import errno
import logging
import os
from collections.abc import Iterable, Iterator

logger = logging.getLogger(__name__)

# not every disk can have a file under two names, such as some network drives
_CANT_LINK = (
    errno.EPERM,
    errno.EOPNOTSUPP,
    errno.ENOTSUP,
    errno.ENOSYS,
    errno.EXDEV,
    errno.EMLINK,
)


class Renaming:
    """Files that get another name once the database knows about it.

    Until then, they have both. So if Frigate stops at any moment, there's a file
    wherever the database says so.
    """

    def __init__(self) -> None:
        # the new names, and whether the old one is still there
        self._pending: dict[str, tuple[str, bool]] = {}

    def add(self, old: str, new: str) -> bool:
        """Give a file a second name. Returns whether it has one now.

        The database must not know a file with the new name yet.

        Raises:
            FileNotFoundError: There's no such file.
        """
        if os.path.lexists(old):
            os.makedirs(os.path.dirname(new), exist_ok=True)

        try:
            os.link(old, new, follow_symlinks=False)
        except FileNotFoundError:
            # it has got its new name the last time, and then Frigate was stopped
            if os.path.exists(new):
                return True

            raise
        except FileExistsError:
            # the same, but with both names
            if not os.path.samefile(old, new):
                logger.warning(f"{old} stays where it is, as there's already {new}")
                return False
        except OSError as error:
            if error.errno not in _CANT_LINK:
                raise

            if os.path.exists(new):
                logger.warning(f"{old} stays where it is, as there's already {new}")
                return False

            os.rename(old, new)
            self._pending[old] = new, False
            return True

        self._pending[old] = new, True
        return True

    def done(self, olds: Iterable[str]) -> None:
        """The database knows about these, so their old names can go."""
        for old in olds:
            _, has_both = self._pending.pop(old, ("", False))

            if has_both:
                with contextlib.suppress(OSError):
                    os.unlink(old)

    def take_back(self) -> None:
        """Everything that the database doesn't know about is as it was."""
        for old, (new, has_both) in self._pending.items():
            with contextlib.suppress(OSError):
                os.unlink(new) if has_both else os.rename(new, old)

        self._pending.clear()


@contextlib.contextmanager
def renaming() -> Iterator[Renaming]:
    files = Renaming()

    try:
        yield files
    finally:
        files.take_back()
