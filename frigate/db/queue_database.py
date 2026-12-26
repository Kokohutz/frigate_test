"""A database with one thread for everything that's written, which doesn't give up."""

import logging
import threading
import time
from typing import Any

from peewee import DatabaseError
from playhouse.sqliteq import SqliteQueueDatabase

logger = logging.getLogger(__name__)

# seconds until the next attempt to open the database
PAUSE = 5


class QueueDatabase(SqliteQueueDatabase):
    """Lets one thread write, one thing after the other.

    The library's thread tries to open the database only once. If somebody else has locked
    it or the disk is full at that moment, it ends, and whoever writes something waits
    forever.
    """

    def connection(self) -> Any:
        while True:
            try:
                return super().connection()
            except DatabaseError as e:
                is_writer = threading.current_thread() is getattr(self, "_writer", None)

                # all others can tell whoever has asked
                if not is_writer or self.is_stopped():
                    raise

                logger.error("Can't open the database, trying again soon: %s", e)

            time.sleep(PAUSE)
