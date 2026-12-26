"""How every part of Frigate opens the database."""

from typing import Any


def get_pragmas() -> dict[str, Any]:
    return {
        "auto_vacuum": "FULL",  # Does not defragment database
        # Each thread that reads has a connection and a cache of its own, so this adds
        # up. Linux keeps the file in memory anyway: a larger cache isn't any faster
        "cache_size": -2000,  # 2 MB
        "synchronous": "NORMAL",  # Safe when using WAL https://www.sqlite.org/pragma.html#pragma_synchronous
    }
