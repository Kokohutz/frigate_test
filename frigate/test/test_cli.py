"""Unit tests for frigate.cli (database binding and user management)."""

import os
import shutil
import tempfile
import unittest

from click.testing import CliRunner
from peewee_migrate import Router
from playhouse.sqlite_ext import SqliteExtDatabase

from frigate.cli import cli
from frigate.models import User


class TestCli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.db_path = os.path.join(self.tmp, "frigate.db")
        db = SqliteExtDatabase(self.db_path)
        Router(db).run()
        db.close()
        self.runner = CliRunner()

    def invoke(self, *args, **kwargs):
        return self.runner.invoke(cli, ["--db", self.db_path, *args], **kwargs)

    def test_add_list_delete_user(self):
        result = self.invoke(
            "users",
            "add",
            "carol",
            "--role",
            "viewer",
            input="a-long-enough-password-1\na-long-enough-password-1\n",
        )
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(User.get_by_id("carol").notification_tokens, [])

        result = self.invoke("users", "list")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("carol  role=viewer  2fa=off", result.output)

        result = self.invoke("users", "delete", "carol", "--yes")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(User.select().where(User.username == "carol").count(), 0)

    def test_audit_tail_runs_against_bound_db(self):
        result = self.invoke("audit", "tail")
        self.assertEqual(result.exit_code, 0, result.output)

    def test_missing_db_is_reported(self):
        result = self.runner.invoke(
            cli, ["--db", os.path.join(self.tmp, "nope.db"), "users", "list"]
        )
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("Database not found", result.output)


if __name__ == "__main__":
    unittest.main()
