"""Unit tests for frigate.startup_check."""

import os
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from frigate.second_disk.folder import Problem, Space
from frigate.startup_check import (
    CheckResult,
    CheckStatus,
    Reason,
    StartupChecker,
    enabled_daemons,
    overall_status,
)


def _make_checker(config=None, db=None):
    if config is None:
        config = MagicMock()
        config.cameras = {"front_door": object(), "backyard": object()}
        config.models = [object()]
        config.devices_for_model.return_value = [object()]
    if db is None:
        db = MagicMock()
        db.is_closed.return_value = False
    return StartupChecker(config=config, db=db)


class TestCheckDatabase(unittest.TestCase):
    def test_pass(self):
        db = MagicMock()
        db.is_closed.return_value = False
        checker = _make_checker(db=db)
        result = checker.check_database()
        self.assertEqual(result.status, CheckStatus.PASS)
        db.execute_sql.assert_called_once_with("SELECT 1")

    def test_reconnects_when_closed(self):
        db = MagicMock()
        db.is_closed.return_value = True
        checker = _make_checker(db=db)
        checker.check_database()
        db.connect.assert_called_once()

    def test_fail_on_exception(self):
        db = MagicMock()
        db.is_closed.return_value = False
        db.execute_sql.side_effect = Exception("disk full")
        checker = _make_checker(db=db)
        result = checker.check_database()
        self.assertEqual(result.status, CheckStatus.FAIL)
        self.assertIn("disk full", result.message)


class TestCheckConfig(unittest.TestCase):
    def test_pass_reports_counts(self):
        checker = _make_checker()
        result = checker.check_config()
        self.assertEqual(result.status, CheckStatus.PASS)
        self.assertIn("2 camera(s)", result.message)
        self.assertIn("1 detector(s)", result.message)

    def test_fail_on_exception(self):
        config = MagicMock()
        type(config).cameras = property(
            fget=lambda self: (_ for _ in ()).throw(RuntimeError("bad config"))
        )
        checker = _make_checker(config=config)
        result = checker.check_config()
        self.assertEqual(result.status, CheckStatus.FAIL)


class TestCheckStoragePath(unittest.TestCase):
    def test_pass_with_real_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            checker = _make_checker()
            result = checker.check_storage_path(tmp, "test")
            self.assertEqual(result.reason, Reason.space)
            self.assertIn("are free for test", result.message)

    def test_warn_missing_dir(self):
        checker = _make_checker()
        result = checker.check_storage_path("/does/not/exist", "missing")
        self.assertEqual(result.status, CheckStatus.WARN)
        self.assertEqual(result.reason, Reason.missing)
        self.assertIn("doesn't exist", result.message)

    def test_warn_not_writable(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.chmod(tmp, 0o444)
            try:
                checker = _make_checker()
                result = checker.check_storage_path(tmp, "readonly")
                # On CI running as root this will pass; skip assertion if root
                if os.getuid() != 0:
                    self.assertEqual(result.status, CheckStatus.WARN)
                    self.assertIn("may not write", result.message)
            finally:
                os.chmod(tmp, 0o755)

    def check_space(self, free: int, total: int) -> CheckResult:
        """Look at a folder with so many megabytes."""
        megabyte = 1024**2
        space = os.statvfs_result((4096, megabyte, total, free, free, 0, 0, 0, 0, 255))

        with patch("frigate.startup_check.os.statvfs", return_value=space):
            return _make_checker().check_storage_path("/tmp", "videos", "That's bad.")

    def test_a_small_cache_in_the_memory_is_fine(self):
        for free, total in ((400, 512), (128, 512), (1024, 4_000_000)):
            with self.subTest(free=free, total=total):
                result = self.check_space(free, total)
                self.assertEqual(result.status, CheckStatus.PASS)
                self.assertEqual(result.values["free"], free)

    def test_says_when_space_is_running_out(self):
        result = self.check_space(90, 512)
        self.assertEqual(result.reason, Reason.low_space)
        self.assertEqual(
            result.message,
            "Only 90 MB of 512 MB are free for videos, in /tmp. That's bad",
        )
        self.assertEqual(self.check_space(1023, 4_000_000).status, CheckStatus.WARN)


class TestCheckRecording(unittest.TestCase):
    def check(self, *streams: tuple[str, int]):
        with (
            tempfile.TemporaryDirectory() as cache_dir,
            patch("frigate.startup_check.CACHE_DIR", cache_dir),
        ):
            for name, count in streams:
                for i in range(count):
                    path = f"{cache_dir}/{name}@202612231605{i:02}+0000.mp4"
                    open(path, "w").close()
            return _make_checker().check_recording()

    def test_pass_while_segments_are_saved(self):
        result = self.check(("yard", 6), ("yard@sub", 7), ("preview_yard", 40))
        self.assertEqual(result.status, CheckStatus.PASS)
        self.assertIn("13 segment(s)", result.message)

    def test_fail_names_the_streams_that_are_not_saved(self):
        result = self.check(("yard", 27), ("door", 3), ("yard@sub", 27))
        self.assertEqual(result.status, CheckStatus.FAIL)
        self.assertTrue(result.message.endswith("not being saved: yard, yard@sub"))


class TestEnabledDaemons(unittest.TestCase):
    def test_none_by_default(self):
        with patch.dict(os.environ, clear=True):
            self.assertEqual(enabled_daemons(), [])

    def test_only_the_configured_ones(self):
        env = {
            # settings of older compose files, which no longer start anything
            "FRIGATE_RUST_RECORD": "1",
            "FRIGATE_RUST_CLEANUP": "1",
            "COLD_PATH": "/mnt/nas",
            "EVENT_ROUTER_SLACK_URL": "https://hooks.example.invalid/x",
            "FRIGATE_RUST_SHADOW": "0",
            "FRIGATE_RUST_DISPATCHER": "1",
        }
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(enabled_daemons(), ["rust_comms_dispatcher"])


class TestCheckRustDaemon(unittest.IsolatedAsyncioTestCase):
    async def test_pass_on_200_response(self):
        checker = _make_checker()
        mock_reader = AsyncMock()
        mock_reader.read.return_value = b"HTTP/1.0 200 OK\r\n\r\n# metrics\n"
        mock_writer = MagicMock()
        mock_writer.drain = AsyncMock()
        mock_writer.wait_closed = AsyncMock()

        with patch(
            "asyncio.open_connection",
            AsyncMock(return_value=(mock_reader, mock_writer)),
        ):
            result = await checker.check_rust_daemon("rust_storage_daemon", 9091)

        self.assertEqual(result.status, CheckStatus.PASS)
        self.assertIn("9091", result.message)

    async def test_fail_on_connection_refused(self):
        checker = _make_checker()
        with patch(
            "asyncio.open_connection",
            AsyncMock(side_effect=OSError("Connection refused")),
        ):
            result = await checker.check_rust_daemon("rust_comms_dispatcher", 9092)

        self.assertEqual(result.status, CheckStatus.FAIL)

    async def test_fail_on_timeout(self):
        checker = _make_checker()
        with patch(
            "asyncio.open_connection",
            AsyncMock(side_effect=TimeoutError()),
        ):
            result = await checker.check_rust_daemon("rust_comms_dispatcher", 9092)

        self.assertEqual(result.status, CheckStatus.FAIL)
        self.assertIn("no response", result.message)

    async def test_warn_on_non_200_response(self):
        checker = _make_checker()
        mock_reader = AsyncMock()
        mock_reader.read.return_value = b"HTTP/1.0 503 Service Unavailable\r\n\r\n"
        mock_writer = MagicMock()
        mock_writer.drain = AsyncMock()
        mock_writer.wait_closed = AsyncMock()

        with patch(
            "asyncio.open_connection",
            AsyncMock(return_value=(mock_reader, mock_writer)),
        ):
            result = await checker.check_rust_daemon("rust_comms_dispatcher", 9092)

        self.assertEqual(result.status, CheckStatus.WARN)

    async def test_closes_socket_when_read_times_out(self):
        checker = _make_checker()
        mock_reader = AsyncMock()
        mock_reader.read.side_effect = TimeoutError()
        mock_writer = MagicMock()
        mock_writer.drain = AsyncMock()
        mock_writer.wait_closed = AsyncMock()

        with patch(
            "asyncio.open_connection",
            AsyncMock(return_value=(mock_reader, mock_writer)),
        ):
            result = await checker.check_rust_daemon("rust_storage_daemon", 9091)

        self.assertEqual(result.status, CheckStatus.FAIL)
        mock_writer.close.assert_called_once()

    async def test_200_in_body_is_not_success(self):
        checker = _make_checker()
        mock_reader = AsyncMock()
        mock_reader.read.return_value = b"HTTP/1.0 500 Error\r\n\r\nretry in 200ms"
        mock_writer = MagicMock()
        mock_writer.drain = AsyncMock()
        mock_writer.wait_closed = AsyncMock()

        with patch(
            "asyncio.open_connection",
            AsyncMock(return_value=(mock_reader, mock_writer)),
        ):
            result = await checker.check_rust_daemon("rust_storage_daemon", 9091)

        self.assertEqual(result.status, CheckStatus.WARN)


class TestOverallStatus(unittest.TestCase):
    def test_all_pass(self):
        checks = {
            "a": {"status": "pass"},
            "b": {"status": "pass"},
        }
        self.assertEqual(overall_status(checks), "healthy")

    def test_any_warn(self):
        checks = {
            "a": {"status": "pass"},
            "b": {"status": "warn"},
        }
        self.assertEqual(overall_status(checks), "degraded")

    def test_any_fail(self):
        checks = {
            "a": {"status": "warn"},
            "b": {"status": "fail"},
        }
        self.assertEqual(overall_status(checks), "critical")

    def test_empty(self):
        self.assertEqual(overall_status({}), "healthy")


class TestRunAll(unittest.IsolatedAsyncioTestCase):
    always = {
        "database",
        "config",
        "storage_recordings",
        "storage_cache",
        "recording",
    }

    async def run_all(self, env: dict[str, str]):
        checker = _make_checker()

        async def _fake_probe(key, port):
            return CheckResult(CheckStatus.PASS, f"ok port {port}", 1)

        with (
            tempfile.TemporaryDirectory() as rec_dir,
            tempfile.TemporaryDirectory() as cache_dir,
            patch("frigate.recording_place.RECORD_DIR", rec_dir),
            patch("frigate.startup_check.CACHE_DIR", cache_dir),
            patch.object(checker, "check_rust_daemon", side_effect=_fake_probe),
            patch.dict(os.environ, env, clear=True),
        ):
            return await checker.run_all()

    async def test_default_checks(self):
        self.assertEqual(set(await self.run_all({})), self.always)

    async def test_enabled_daemons_are_probed(self):
        results = await self.run_all(
            {
                "FRIGATE_RUST_DISPATCHER": "1",
                "FRIGATE_RUST_SHADOW": "1",
            }
        )
        self.assertEqual(
            set(results), self.always | {"rust_comms_dispatcher", "rust_storage_daemon"}
        )
        self.assertIn("9092", results["rust_comms_dispatcher"].message)
        self.assertIn("9091", results["rust_storage_daemon"].message)

    async def test_an_encryption_key_does_not_look_like_encryption(self):
        results = await self.run_all({"STORAGE_ENCRYPTION_KEY": "test"})
        self.assertEqual(results["encryption"].status, CheckStatus.WARN)
        self.assertIn("without encryption", results["encryption"].message)

    async def test_second_disk(self):
        disk = MagicMock(folder="/media/second_disk", problem=None, space=None)
        disk.is_in_use.return_value = False

        with patch("frigate.startup_check.get_second_disk", return_value=disk):
            disk.problem = Problem.not_found
            self.assertEqual(set(await self.run_all({})), self.always)

            # it hasn't been looked at yet
            disk.is_in_use.return_value = True
            disk.problem = None
            self.assertEqual(set(await self.run_all({})), self.always)

            disk.space = Space(total=2048000, used=1024000, free=1024000, kind="ext4")
            result = (await self.run_all({}))["storage_second_disk"]
            self.assertEqual(result.status, CheckStatus.PASS)
            self.assertIn("1000 GB free of 2000 GB", result.message)

            disk.problem = Problem.not_found
            result = (await self.run_all({}))["storage_second_disk"]
            self.assertEqual(result.status, CheckStatus.WARN)
            self.assertIn("/media/second_disk — not found", result.message)
