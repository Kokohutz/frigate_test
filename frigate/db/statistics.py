"""Tells SQLite what is in the tables, so that it chooses the right index."""

import logging
import time
from contextlib import closing

from peewee import OperationalError, SqliteDatabase

logger = logging.getLogger(__name__)

# only name the tables that should be counted: those that are new, and those that are
# ten times as large as before. See https://www.sqlite.org/pragma.html#pragma_optimize
WHAT_TO_COUNT = "PRAGMA optimize=0x10003;"

# seconds for a table. Nothing can be saved in the database meanwhile
LONGEST = 5


class Statistics:
    """Counts what is in the tables, whenever that has changed a lot.

    SQLite can only guess without that. For the latest 100 events of a few cameras it
    would then read all the events there are, and sort them.
    """

    def __init__(self, path: str) -> None:
        self.path = path
        self.is_too_slow = False

    def refresh(self) -> list[str]:
        """Returns the tables that were counted."""
        counted: list[str] = []

        if self.is_too_slow:
            return counted

        with closing(SqliteDatabase(self.path, timeout=60)) as db:
            tables = self._get_tables(db)

            if tables:
                self._read_file()

            for table in tables:
                if not self._count(db, table):
                    self.is_too_slow = True
                    logger.info(
                        "Counting what's in %s takes too long, so Frigate leaves it",
                        table,
                    )
                    break

                counted.append(table)

        return counted

    def _get_tables(self, db: SqliteDatabase) -> list[str]:
        statements = [row[0] for row in db.execute_sql(WHAT_TO_COUNT).fetchall()]
        tables = [
            statement.removeprefix("ANALYZE ")
            for statement in statements
            if statement.startswith('ANALYZE "')
        ]
        # SQLite would like to count empty tables each time
        return [
            table
            for table in tables
            if db.execute_sql(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
        ]

    def _read_file(self) -> None:
        """Afterwards it's in memory, so that counting doesn't have to wait for the disk."""
        with open(self.path, "rb") as file:
            while file.read(1024 * 1024):
                pass

    def _count(self, db: SqliteDatabase, table: str) -> bool:
        end = time.monotonic() + LONGEST
        db.connection().set_progress_handler(lambda: time.monotonic() > end, 1000)

        try:
            db.execute_sql(f"ANALYZE {table};")
        except OperationalError:
            if time.monotonic() < end:
                raise

            return False

        return True
