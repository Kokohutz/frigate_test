"""Reads long lists from the database."""

import itertools
from collections.abc import Iterator
from typing import Any


def in_pages(query: Any, size: int = 500) -> Iterator[Any]:
    """The rows of a query, for a loop that may end early.

    A thread that doesn't read a query to its end can go on seeing the database as it
    was at that moment, even its own changes don't show. So each page is read completely.
    """
    for page in itertools.count(1):
        rows = list(query.paginate(page, size))
        yield from rows

        if len(rows) < size:
            return
