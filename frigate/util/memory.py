"""Gives memory back to the system that this process doesn't need any more.

The C library keeps what was freed for the next time, separately for each of many
threads. In Frigate's main process that can be more than everything it really needs,
once somebody has looked at many recordings or objects. It only does this with glibc.
"""

import ctypes

# from malloc.h, see "man mallopt"
M_TRIM_THRESHOLD = -1
M_MMAP_THRESHOLD = -3

# The copies of camera pictures stay below. Fetching new memory for each of them takes
# several times as long as copying
LARGE = 8 * 1024 * 1024


def _get_libc() -> ctypes.CDLL | None:
    libc = ctypes.CDLL(None)
    return libc if hasattr(libc, "malloc_trim") else None


def give_back_large_blocks() -> None:
    """Return them as soon as they are free, from now on.

    That's also how it starts, but each time a larger block is freed, the C library
    takes this as the new limit, up to 32 MB. It doesn't once the limit was set.
    """
    if libc := _get_libc():
        libc.mallopt(M_MMAP_THRESHOLD, LARGE)
        libc.mallopt(M_TRIM_THRESHOLD, LARGE)


def give_back_free_memory() -> None:
    """Return whatever is free right now, also between things that are still in use."""
    if libc := _get_libc():
        libc.malloc_trim(0)
