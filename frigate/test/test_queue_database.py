"""Tests for opening the database, also if that doesn't work at once."""

import os
import sqlite3
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from peewee import OperationalError

from frigate.app import FrigateApp
from frigate.db import queue_database
from frigate.db.pragmas import get_pragmas
from frigate.db.queue_database import QueueDatabase


class DatabaseTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.path = os.path.join(folder.name, "frigate.db")

    def connect(self) -> sqlite3.Connection:
        """Open the database like another program."""
        connection = sqlite3.connect(self.path, isolation_level=None)
        self.addCleanup(connection.close)
        return connection


class TestQueueDatabase(DatabaseTest):
    def setUp(self) -> None:
        super().setUp()

        for change in (
            patch.object(queue_database, "PAUSE", 0.02),
            # a thread that ends with an error is expected here
            patch.object(threading, "excepthook"),
        ):
            change.start()
            self.addCleanup(change.stop)

        # A new database, which somebody else has for itself. To open it, its mode has to
        # be changed, and that doesn't work now
        self.other = self.connect()
        self.other.execute("CREATE TABLE things (name TEXT)")
        self.other.execute("BEGIN EXCLUSIVE")

    def open(self) -> QueueDatabase:
        database = QueueDatabase(
            self.path, pragmas=get_pragmas(), timeout=0.02, results_timeout=10
        )
        self.addCleanup(database.stop)
        return database

    def wait_for_an_attempt(self, logs: Any) -> None:
        until = time.monotonic() + 10

        while not logs.output and time.monotonic() < until:
            time.sleep(0.01)

        self.assertIn("database is locked", "".join(logs.output))

    def test_writes_as_soon_as_it_can(self) -> None:
        with self.assertLogs(queue_database.__name__) as logs:
            database = self.open()
            cursor = database.execute_sql("INSERT INTO things VALUES ('a')")
            self.wait_for_an_attempt(logs)
            self.other.execute("ROLLBACK")
            cursor.fetchall()

        rows = self.other.execute("SELECT name FROM things").fetchall()
        self.assertEqual(rows, [("a",)])

    def test_can_be_stopped_while_it_waits(self) -> None:
        with self.assertLogs(queue_database.__name__) as logs:
            database = self.open()
            cursor = database.execute_sql("INSERT INTO things VALUES ('a')")
            self.wait_for_an_attempt(logs)
            database.stop()

        self.assertFalse(database._writer.is_alive())

        # whoever wanted to write something gets to know that nobody did it
        with self.assertRaises(BaseException):
            cursor.fetchall()

    def test_who_reads_gets_the_error_at_once(self) -> None:
        errors = []

        def read() -> None:
            try:
                database.execute_sql("SELECT name FROM things")
            except OperationalError as e:
                errors.append(str(e))

        with self.assertLogs(queue_database.__name__) as logs:
            database = self.open()
            self.wait_for_an_attempt(logs)

            reader = threading.Thread(target=read, daemon=True)
            reader.start()
            reader.join(10)

        self.assertEqual(errors, ["database is locked"])


class TestFirstStart(DatabaseTest):
    def test_all_parts_can_open_a_new_database_at_the_same_time(self) -> None:
        config = SimpleNamespace(database=SimpleNamespace(path=self.path))

        with patch("frigate.app.CONFIG_DIR", self.folder):
            FrigateApp.init_database(SimpleNamespace(config=config))

        # whoever still had to change this would need the database for itself
        mode = self.connect().execute("PRAGMA journal_mode").fetchone()
        self.assertEqual(mode, ("wal",))


if __name__ == "__main__":
    unittest.main()
