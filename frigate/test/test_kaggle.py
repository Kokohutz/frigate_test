"""Tests for the second look at Kaggle, from choosing recordings to saving finds."""

import json
import os
import struct
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from threading import Thread
from typing import Any
from unittest.mock import Mock, patch

from frigate.config import FrigateConfig
from frigate.const import REDACTED_CREDENTIAL_SENTINEL
from frigate.models import Event, Recordings
from frigate.second_look import kaggle, kaggle_api, on_kaggle, worklist
from frigate.second_look.jobs import Detection
from frigate.second_look.kaggle import KaggleRunner, Run
from frigate.second_look.kaggle_api import KaggleError, Problem, Quota
from frigate.test.fake_kaggle import KEY, TOKEN, USER, FakeKaggle
from frigate.test.http_api.base_http_test import AuthTestClient
from frigate.test.http_api.base_second_look_test import (
    LABELS,
    PICTURES,
    SecondLookTest,
    walk,
)
from frigate.util.env import FRIGATE_ENV_VARS

NUMBERS = {label: number for number, label in LABELS.items()}


class KaggleTest(SecondLookTest):
    def setUp(self) -> None:
        super().setUp()
        self.server = FakeKaggle(self.look)
        self.addCleanup(self.server.close)

        for module, name, value in (
            (kaggle_api, "API_URL", f"{self.server.address}/v1"),
            (kaggle_api, "FILE_SCHEME", "http"),
            (kaggle_api, "FIRST_PAUSE", 0),
            (kaggle, "DATASET_PAUSE", 0),
            (kaggle, "SCRIPT_PAUSE", 0),
            (kaggle, "STATE_FILE", os.path.join(self.directory, "state.json")),
            # the tests do the work step by step
            (kaggle, "Thread", Mock()),
        ):
            patcher = patch.object(module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.config = self.configure()
        # what the script finds in each look at a picture, None for undecodable ones
        self.find: Callable[[int, float], list[Detection]] | None = walk
        # what was uploaded
        self.files: dict[str, bytes] = {}
        self.headers: list[dict[str, Any]] = []
        self.restart()

    def configure(self, **options: Any) -> FrigateConfig:
        # unless a test wants it, none starts on its own, whatever time it is
        options.setdefault("start_hour", (datetime.now().hour + 12) % 24)
        return self.make_config(
            second_look={"kaggle": {"enabled": True, "token": TOKEN, **options}}
        )

    def look(self, files: dict[str, bytes], _code: str) -> bytes:
        """Find in every picture what the test wants, like the script would."""
        self.files = files
        self.headers = [
            on_kaggle.read_header(package)[0]
            for name in sorted(files)
            if name.endswith(".bin")
            for package in split(files[name])
        ]
        return json.dumps(
            {
                "packages": {
                    header["id"]: [
                        self.find
                        and [
                            [
                                [NUMBERS[d.label], d.score, *d.box]
                                for d in self.find(i, 0)
                            ]
                            for _ in picture["looks"]
                        ]
                        for i, picture in enumerate(header["pictures"])
                    ]
                    for header in self.headers
                }
            }
        ).encode()

    def restart(self) -> None:
        """Start Frigate, for the first time or again."""
        self.runner = KaggleRunner(self.second_look, lambda: self.config)
        self.second_look.lent.clear()
        self.runner.start()

    def tick(self) -> None:
        """Let the runner do what it would do in the background."""
        try:
            self.runner._tick()
        except kaggle._Interrupted:
            pass

    def run_now(self, problem: Problem | None = None) -> dict[str, Any]:
        """Do a whole run, and check how it went."""
        self.assertTrue(self.runner.request_run())

        if problem is None:
            self.tick()
        else:
            with self.assertLogs(kaggle.logger, "WARNING"):
                self.tick()

        state = self.runner.describe()
        self.assertIsNone(state["run"])
        self.assertEqual(state["report"]["problem"], problem)
        return state["report"]

    def assert_nothing_is_left(self) -> None:
        self.assertEqual((self.server.datasets, self.server.scripts), ({}, {}))
        self.assertEqual(self.runner.describe()["leftovers"], [])
        self.assertEqual(self.second_look.lent, set())

    def wait_once(self) -> Mock:
        """Stop working in the background as soon as there's nothing to do."""
        return Mock(wait=lambda _: setattr(self.runner, "is_closing", True))

    def while_answering(self, method: str, action: Callable[[], object]) -> None:
        """Do something the moment before Kaggle answers a question."""
        name = f"_{method}"
        answer = getattr(self.server, name)

        def act_first(body: dict[str, Any]) -> dict[str, Any]:
            action()
            return answer(body)

        setattr(self.server, name, act_first)


def split(content: bytes) -> Iterator[bytes]:
    """Get the packages out of an uploaded file."""
    position = 0

    while position < len(content):
        (size,) = struct.unpack_from("<I", content, position)
        yield content[position + 4 : position + 4 + size]
        position += 4 + size


class TestRun(KaggleTest):
    def test_from_recording_to_event(self) -> None:
        start = self.record("a", 1000)

        report = self.run_now()

        event = Event.get()
        self.assertEqual((event.camera, event.label), ("front", "person"))
        self.assertEqual((event.start_time, event.end_time), (start, start + 9))
        self.assertEqual(event.data["found_by"], "second_look")
        self.assertEqual(Recordings.get().second_look, worklist.BEST_MODEL)
        self.assertEqual((report["recordings"], report["found"]), (1, 1))
        # others hear about it
        self.second_look.publisher.publish.assert_called_once()
        self.assertEqual(
            self.server.methods(),
            [
                "GetAcceleratorQuotaStatistics",
                "StartBlobUpload",
                "StartBlobUpload",
                "IntrospectToken",
                "CreateDataset",
                "SaveKernel",
                "ListKernelSessionOutput",
                "ListKernelSessionOutput",
                "DeleteKernel",
                "DeleteDataset",
            ],
        )
        self.assert_nothing_is_left()

    def test_uploads_no_more_than_necessary(self) -> None:
        start = self.record("a", 1000)
        self.record("b", 2000, camera="back")

        self.run_now()

        self.assertEqual(sorted(self.files), ["0000.bin", "job.json"])
        self.assertEqual(json.loads(self.files["job.json"])["packages"], 2)
        self.assertEqual(self.files["0000.bin"].count(b"".join(PICTURES)), 2)

        for secret in ("front", "back", "10.0.0.1", str(int(start))[:-3], '"time"'):
            self.assertNotIn(secret.encode(), self.files["0000.bin"])

    def test_nothing_to_do(self) -> None:
        self.record("a", 1000, second_look=worklist.BEST_MODEL)

        report = self.run_now()

        self.assertEqual((report["recordings"], report["found"]), (0, 0))
        self.assertEqual(self.server.methods(), ["GetAcceleratorQuotaStatistics"])

    def test_large_uploads_come_in_several_files(self) -> None:
        for i in range(5):
            self.record(f"r{i}", 1000 + 100 * i)

        with patch.object(kaggle, "FILE_SIZE", 2000):
            report = self.run_now()

        self.assertEqual(report["recordings"], 5)
        self.assertGreater(len(self.files), 2)
        self.assertEqual([h["id"] for h in self.headers], list("01234"))
        self.assertEqual(Event.select().count(), 5)

    def test_respects_the_upload_limit(self) -> None:
        for i in range(5):
            self.record(f"r{i}", 1000 + 100 * i)

        with patch.object(kaggle, "MB", 80):
            self.config = self.configure(max_upload=10)
            report = self.run_now()

        # as soon as there's enough, no other recording is added
        self.assertEqual(report["recordings"], 1)
        self.assertEqual(Event.select().count(), 1)
        self.assertIsNotNone(self.hand_out())

    def test_nobody_else_gets_the_same_recordings(self) -> None:
        self.record("a", 1000)
        self.while_answering(
            "save_kernel", lambda: self.assertIsNone(self.hand_out("page"))
        )

        self.run_now()

        self.assertIn("page", self.second_look.workers)

    def test_shares_the_time_among_the_nights(self) -> None:
        self.record("a", 1000)
        limits = []
        self.while_answering(
            "get_kernel_session_status",
            lambda: limits.extend(s["seconds"] for s in self.server.scripts.values()),
        )

        self.run_now()

        self.assertEqual(limits[0], 4 * 3600)
        self.assertEqual(
            json.loads(self.files["job.json"])["seconds"],
            4 * 3600 - kaggle.RESERVED_TIME,
        )

    def test_finds_in_recordings_that_were_removed(self) -> None:
        self.record("gone", 1000)
        self.record("still there", 990)
        self.while_answering(
            "save_kernel",
            lambda: Recordings.delete().where(Recordings.id == "gone").execute(),
        )

        report = self.run_now()

        self.assertEqual(report["found"], 1)
        self.assertEqual(Event.get().start_time, self.now - 990)

    def test_finds_of_cameras_that_were_removed(self) -> None:
        self.record("a", 1000)
        self.while_answering("save_kernel", lambda: self.config.cameras.pop("front"))

        self.assertEqual(self.run_now()["found"], 0)

    def test_pictures_that_can_not_be_decoded(self) -> None:
        self.record("a", 1000)
        self.find = None

        self.assertEqual(self.run_now()["found"], 0)
        # nobody has to try that again
        self.assertEqual(Recordings.get().second_look, worklist.BEST_MODEL)

    def test_packages_that_there_was_no_time_for(self) -> None:
        self.record("a", 1000)
        self.record("b", 2000)

        def look(files: dict[str, bytes], code: str) -> bytes:
            packages = json.loads(self.look(files, code))["packages"]
            return json.dumps({"packages": {"0": packages["0"]}}).encode()

        self.server.script = look

        self.assertEqual(self.run_now()["found"], 1)
        self.assertEqual(Recordings.get_by_id("a").second_look, worklist.BEST_MODEL)
        self.assertIsNone(Recordings.get_by_id("b").second_look)
        self.assertIsNotNone(self.hand_out())

    def test_kinds_of_objects_that_nobody_looks_for(self) -> None:
        for camera in self.config.cameras.values():
            camera.objects.track = ["dragon"]

        self.record("a", 1000)

        self.assertEqual(self.run_now()["recordings"], 0)


class TestProblems(KaggleTest):
    def setUp(self) -> None:
        super().setUp()
        self.record("a", 1000)

    def assert_somebody_else_can_try(self) -> None:
        self.assertEqual(Event.select().count(), 0)
        self.assertIsNone(Recordings.get_by_id("a").second_look)
        self.assertIsNotNone(self.hand_out())

    def test_script_fails(self) -> None:
        self.server.script_states = ["RUNNING", "ERROR"]
        self.server.printed = "Traceback\nValueError: no pictures\n"

        report = self.run_now(Problem.FAILED)

        self.assertEqual(report["message"], "ValueError: no pictures")
        self.assert_nothing_is_left()
        self.assert_somebody_else_can_try()

    def test_kaggle_tells_why_the_script_failed(self) -> None:
        self.server.script_states = ["ERROR"]
        self.server.failure_message = "Your notebook ran out of memory"

        report = self.run_now(Problem.FAILED)

        self.assertEqual(report["message"], "Your notebook ran out of memory")

    def test_accounts_without_gpus(self) -> None:
        self.server.script = lambda *_: b'{"problem": "gpu"}'

        report = self.run_now(Problem.UNVERIFIED)

        self.assertEqual(report["message"], "There was no GPU")
        self.assert_somebody_else_can_try()

    def test_results_that_make_no_sense(self) -> None:
        for name, content in (
            ("nothing", None),
            ("damaged", b"{"),
            ("not an object", b"[]"),
            ("empty", b"{}"),
            ("no packages", b'{"packages": {}}'),
            ("outside", b'{"packages": {"0": [[[[0, 0.9, -5, 0, 1, 1]]]]}}'),
            ("infinite", b'{"packages": {"0": [[[[0, NaN, 0, 0, 1, 1]]]]}}'),
            ("strange", b'{"packages": {"0": {"a": 1}}}'),
        ):
            with self.subTest(name):
                self.server.script = lambda *_, content=content: content

                self.run_now(Problem.FAILED)
                self.assert_nothing_is_left()

        self.assert_somebody_else_can_try()

    def test_ignores_what_nobody_has_asked_for(self) -> None:
        nobody = [[[0, 0.9, 0.1, 0.1, 0.2, 0.5]]]
        packages = {"0": [nobody], "7": [nobody] * 10}
        self.server.script = lambda *_: json.dumps({"packages": packages}).encode()

        self.assertEqual(self.run_now()["found"], 0)
        self.assert_somebody_else_can_try()

    def test_does_not_rely_on_a_model_that_finds_nothing(self) -> None:
        for i in range(5):
            start = self.record(f"known{i}", 5000 + 100 * i, objects=10)
            self.know(f"event{i}", start)

        self.find = lambda i, time: walk(i, time, 0.99)

        report = self.run_now(Problem.UNFIT)

        self.assertEqual(report["message"], "It has recognized 0 of 5 objects")
        self.assertEqual(Event.select().count(), 5)
        self.assertIsNone(Recordings.get_by_id("a").second_look)

    def test_only_tries_a_little_after_a_failure(self) -> None:
        for i in range(3):
            self.record(f"r{i}", 2000 + 100 * i)

        with patch.object(kaggle, "TEST_SIZE", 10):
            self.server.script_states = ["ERROR"]
            self.assertEqual(self.run_now(Problem.FAILED)["recordings"], 4)

            self.server.script_states = ["COMPLETE"]
            self.assertEqual(self.run_now()["recordings"], 1)
            # that has worked, so the next time it's everything again
            self.assertEqual(self.run_now()["recordings"], 3)

    def test_no_time_left_this_week(self) -> None:
        self.server.hours_used = 29.9

        self.run_now(Problem.QUOTA)

        self.assertEqual(self.server.methods(), ["GetAcceleratorQuotaStatistics"])
        self.assert_somebody_else_can_try()

    def test_wrong_login(self) -> None:
        for token in ("KGAT_other", "two words"):
            self.config = self.configure(token=token)
            self.run_now(Problem.LOGIN)

        self.assertEqual(self.server.blobs, {})

    def test_somebody_deletes_the_script(self) -> None:
        self.while_answering("get_kernel_session_status", self.server.scripts.clear)

        report = self.run_now(Problem.FAILED)

        self.assertEqual(report["message"], "Somebody has deleted the script")
        self.assert_nothing_is_left()

    def test_script_never_starts(self) -> None:
        self.server.script_states = ["QUEUED"]

        with patch.object(kaggle, "MAX_QUEUE", -5 * 3600):
            self.run_now(Problem.LATE)

        self.assert_nothing_is_left()

    def test_pictures_are_never_ready(self) -> None:
        self.server.dataset_states = ["BLOBS_RECEIVED"]

        with patch.object(kaggle, "MAX_PROCESSING", -1):
            self.run_now(Problem.LATE)

        self.assert_nothing_is_left()

    def test_results_come_in_spite_of_a_bad_connection(self) -> None:
        hiccups = [(503, {}, {})] * (kaggle_api.MAX_ATTEMPTS + 1)
        self.server.answers["GetKernelSessionStatus"] = hiccups

        self.assertEqual(self.run_now()["found"], 1)

    def test_unexpected_errors(self) -> None:
        self.runner.request_run()

        with (
            patch.object(self.runner, "_upload", side_effect=OSError("disk")),
            patch.object(self.runner, "wake", self.wait_once()),
            self.assertLogs(kaggle.logger, "ERROR"),
        ):
            self.runner._work()

        self.assertEqual(self.runner.describe()["report"]["problem"], Problem.FAILED)

    def test_errors_do_not_come_again_and_again(self) -> None:
        self.runner.request_run()

        with (
            patch.object(self.runner, "_tick", side_effect=ValueError) as tick,
            patch.object(self.runner, "wake", self.wait_once()),
            self.assertLogs(kaggle.logger, "ERROR"),
        ):
            self.runner._work()

        tick.assert_called_once()


class TestInterruptions(KaggleTest):
    def setUp(self) -> None:
        super().setUp()
        self.record("a", 1000)

    def test_goes_on_after_a_restart(self) -> None:
        self.server.script_states = ["RUNNING"]
        self.while_answering("get_kernel_session_status", lambda: self.runner.close())
        self.runner.request_run()
        self.tick()

        self.restart()
        # others still don't get what's at Kaggle
        self.assertIsNone(self.hand_out())
        self.assertEqual(self.runner.describe()["run"]["step"], "look")
        del self.server._get_kernel_session_status
        self.server.script_states = ["COMPLETE"]
        self.tick()

        self.assertEqual(self.runner.describe()["report"]["found"], 1)
        self.assertEqual(self.server.methods().count("SaveKernel"), 1)
        self.assert_nothing_is_left()

    def test_starts_the_script_after_a_restart(self) -> None:
        self.while_answering("get_dataset_status", lambda: self.runner.close())
        self.runner.request_run()
        self.tick()
        self.assertEqual(self.runner.describe()["run"]["step"], "wait")

        self.restart()
        del self.server._get_dataset_status
        self.tick()

        self.assertEqual(self.runner.describe()["report"]["found"], 1)
        self.assertEqual(self.server.methods().count("CreateDataset"), 1)

    def test_uploads_again_after_a_restart(self) -> None:
        self.while_answering("start_blob_upload", lambda: self.runner.close())
        self.runner.request_run()

        with patch.object(kaggle, "FILE_SIZE", 1):
            for i in range(kaggle.MAX_UPLOADS):
                self.record(f"r{i}", 2000 + 100 * i)
                self.tick()
                self.assertEqual(self.runner.describe()["run"]["step"], "upload")
                self.restart()

            with self.assertLogs(kaggle.logger, "WARNING"):
                self.tick()

        report = self.runner.describe()["report"]
        self.assertEqual(report["problem"], Problem.FAILED)
        self.assertEqual(report["message"], "The upload was interrupted too often")
        self.assertIsNotNone(self.hand_out())

    def test_somebody_stops_it(self) -> None:
        self.server.script_states = ["RUNNING"]
        self.while_answering(
            "get_kernel_session_status", lambda: self.runner.request_stop()
        )

        report = self.run_now()

        self.assertTrue(report["was_stopped"])
        self.assertEqual(Event.select().count(), 0)
        self.assert_nothing_is_left()
        self.assertFalse(self.runner.describe()["is_stopping"])

    def test_somebody_turns_it_off(self) -> None:
        self.server.script_states = ["RUNNING"]
        self.while_answering(
            "get_kernel_session_status",
            lambda: setattr(self.config.second_look.kaggle, "enabled", False),
        )

        self.assertTrue(self.run_now()["was_stopped"])
        self.assert_nothing_is_left()
        self.assertFalse(self.runner.request_run())
        self.assertIsNone(self.runner.describe()["next_start"])

    def test_no_contact_in_local_mode(self) -> None:
        self.while_answering(
            "get_kernel_session_status",
            lambda: setattr(self.config, "local_mode", True),
        )
        self.runner.request_run()
        self.tick()
        calls = len(self.server.calls)

        for _ in range(3):
            self.tick()

        self.assertEqual(len(self.server.calls), calls)
        self.assertFalse(self.runner.request_run())
        # what's there is still there
        self.assertEqual(self.runner.describe()["run"]["step"], "wait")
        self.assertEqual(len(self.server.datasets), 1)

        del self.server._get_kernel_session_status
        self.config.local_mode = False
        self.tick()

        self.assertEqual(self.runner.describe()["report"]["found"], 1)
        self.assert_nothing_is_left()

    def test_deletes_later_if_it_does_not_work_now(self) -> None:
        self.server.answers["DeleteDataset"] = [(500, {}, {})] * 7

        with self.assertLogs(kaggle.logger, "WARNING"):
            self.assertEqual(self.runner.request_run(), True)
            self.tick()

        (leftover,) = self.runner.describe()["leftovers"]
        self.assertTrue(leftover.startswith(f"{USER}/second-look-"))
        self.tick()
        # not again and again
        self.assertEqual(len(self.server.datasets), 1)

        self.restart()
        self.tick()
        self.assert_nothing_is_left()

    def test_leftovers_of_another_account(self) -> None:
        self.runner.state.datasets["other/second-look"] = time.time()
        self.runner.state.scripts[f"{USER}/second-look"] = time.time()

        with self.assertLogs(kaggle.logger, "WARNING"):
            self.tick()

        self.assertEqual(self.server.methods(), ["IntrospectToken", "DeleteKernel"])
        self.assertEqual(self.runner.describe()["leftovers"], ["other/second-look"])

        self.runner.state.datasets["other/second-look"] -= kaggle.FORGET_AFTER
        self.runner.next_clean_up = 0
        self.tick()
        self.assertEqual(self.runner.describe()["leftovers"], [])

    def test_damaged_state(self) -> None:
        for content in ("", "[]", '{"run": {}}'):
            with self.subTest(content):
                with open(kaggle.STATE_FILE, "w") as file:
                    file.write(content)

                with self.assertLogs(kaggle.logger, "WARNING"):
                    self.restart()

                self.assertIsNone(self.runner.describe()["run"])


class TestSchedule(KaggleTest):
    def next_start(self, now: datetime) -> datetime:
        """Find out when the next run starts, as seen from a certain time."""
        with (
            patch.object(kaggle, "datetime", Mock(now=lambda: now)),
            patch.object(kaggle.time, "time", now.timestamp),
        ):
            return datetime.fromtimestamp(self.runner._next_start())

    def test_every_night(self) -> None:
        def on(day: int, hour: int, minute: int = 0) -> datetime:
            return datetime(2026, 12, day, hour, minute)

        self.config = self.configure(start_hour=2)
        self.assertEqual(self.next_start(on(24, 1)), on(24, 2))
        self.assertEqual(self.next_start(on(24, 2, 1)), on(24, 2))
        # the server was off at 2
        self.assertEqual(self.next_start(on(24, 7, 59)), on(24, 2))
        self.assertEqual(self.next_start(on(24, 8, 1)), on(25, 2))
        self.assertEqual(self.next_start(on(24, 23)), on(25, 2))

        self.runner.state.started_at = on(24, 2, 1).timestamp()
        self.assertEqual(self.next_start(on(24, 3)), on(25, 2))
        self.assertEqual(self.next_start(on(25, 1)), on(25, 2))
        self.assertEqual(self.next_start(on(25, 2, 1)), on(25, 2))

        # somebody has started one in the evening
        self.runner.state.started_at = on(24, 20).timestamp()
        self.assertEqual(self.next_start(on(24, 21)), on(25, 2))

    def test_tries_again_without_a_connection(self) -> None:
        def at(hour: int, minute: int) -> datetime:
            return datetime(2026, 12, 24, hour, minute)

        self.config = self.configure(start_hour=2)
        self.runner.state.started_at = at(2, 0).timestamp()
        self.runner.state.report = kaggle.Report(
            at(2, 10).timestamp(), problem=Problem.OFFLINE
        )
        self.assertEqual(self.next_start(at(2, 11)), at(2, 40))

        self.runner.state.report.finished_at = at(7, 45).timestamp()
        self.assertEqual(self.next_start(at(7, 46)), datetime(2026, 12, 25, 2))

    def test_starts_on_its_own(self) -> None:
        self.record("a", 1000)
        self.config = self.configure(start_hour=datetime.now().hour)

        self.tick()
        self.assertEqual(self.runner.describe()["report"]["found"], 1)

        calls = len(self.server.calls)
        self.tick()
        self.assertEqual(len(self.server.calls), calls)

    def test_does_nothing_unless_somebody_wants_it(self) -> None:
        self.record("a", 1000)

        for options in ({"enabled": False}, {"token": None}, {"token": ""}):
            with self.subTest(options):
                self.config = self.configure(
                    **{"start_hour": datetime.now().hour, **options}
                )
                self.assertFalse(self.runner.describe()["is_ready"])
                self.assertFalse(self.runner.request_run())
                self.tick()

        self.config = self.configure(start_hour=datetime.now().hour)
        self.config.second_look.enabled = False
        self.tick()
        self.assertEqual(self.server.calls, [])

    def test_shares_of_the_quota(self) -> None:
        hour = 3600

        def share(per_week: float, quota: Quota | None) -> float:
            return kaggle._share_quota(per_week, quota) / hour

        week = time.time() + 6.5 * 24 * hour
        tomorrow = time.time() + 20 * hour
        self.assertEqual(share(28, None), 4)
        self.assertEqual(share(28, Quota(30, 30, week)), 4)
        # somebody has used the account for something else
        self.assertEqual(share(28, Quota(14, 30, week)), 2)
        self.assertEqual(share(28, Quota(14, 30, tomorrow)), 4)
        # rather one night than several without any results
        self.assertEqual(share(28, Quota(1, 30, week)), 0.5)
        self.assertEqual(share(28, Quota(0.3, 30, week)), 0.3)
        # a week has seven nights, whatever Kaggle says
        self.assertEqual(share(28, Quota(14, 30, week * 2)), 2)
        self.assertEqual(share(28, Quota(14, 30, 0)), 4)
        # Kaggle's machines need some time to get ready
        self.assertEqual(share(1, None), kaggle.MIN_GPU_TIME / hour)

        with self.assertRaises(KaggleError) as raised:
            share(28, Quota(0.2, 30, week))

        self.assertEqual(raised.exception.problem, Problem.QUOTA)

    def test_works_in_the_background(self) -> None:
        self.record("a", 1000)
        self.config = self.configure(token=f"{USER}:{KEY}")
        self.restart()
        thread = Thread(target=kaggle.Thread.call_args.kwargs["target"])

        def finish() -> None:
            self.runner.close()
            thread.join()

        # It mustn't outlive the test, even if that fails, since it would go on with
        # the real Kaggle
        self.addCleanup(finish)
        thread.start()
        self.assertTrue(self.runner.request_run())
        deadline = time.time() + 20

        while self.runner.state.report is None and time.time() < deadline:
            time.sleep(0.05)

        finish()
        self.assertEqual(self.runner.describe()["report"]["found"], 1)
        self.assert_nothing_is_left()

    def test_describes_what_is_going_on(self) -> None:
        self.record("a", 1000)
        states = []
        self.while_answering(
            "get_kernel_session_status",
            lambda: states.append(self.runner.describe()["run"]),
        )

        self.run_now()

        self.assertEqual([s["step"] for s in states], ["wait"] * 3 + ["look"])
        self.assertEqual((states[0]["recordings"], states[0]["pictures"]), (1, 10))
        self.assertGreater(states[0]["size"], 400)
        self.assertEqual(states[0]["max_size"], 500 * 1024 * 1024)

    def test_titles_fit_to_names(self) -> None:
        run = Run(0, dataset=f"{USER}/second-look-2026-12-24-ab12cd")
        name = run.dataset.partition("/")[2]

        self.assertEqual(kaggle._make_title(name), "Second look 2026 12 24 ab12cd")


class TestApi(KaggleTest):
    def setUp(self) -> None:
        super().setUp()
        self.minimal_config["second_look"] = {
            "kaggle": {"enabled": True, "token": TOKEN}
        }
        self.app = self.create_app()
        self.runner = self.app.kaggle
        self.client = self.enterContext(AuthTestClient(self.app))
        self.record("a", 1000)

    def describe(self) -> dict[str, Any]:
        return self.client.get("/second_look").json()["kaggle"]

    def try_login(self, **body: str) -> dict[str, Any]:
        response = self.client.post("/second_look/kaggle/test", json=body)
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_start(self) -> None:
        state = self.describe()
        self.assertTrue(state["is_ready"])
        self.assertIsNone(state["report"])
        self.assertGreater(state["next_start"], 0)

        response = self.client.post("/second_look/kaggle/start")
        self.assertEqual(response.json(), {"success": True})
        self.assertTrue(self.describe()["is_starting"])
        self.tick()

        report = self.describe()["report"]
        self.assertEqual((report["found"], report["problem"]), (1, None))
        self.assert_nothing_is_left()

    def test_can_not_start_twice(self) -> None:
        def start_again() -> None:
            state = self.describe()
            self.assertEqual(state["run"]["step"], "wait")
            self.assertIsNone(state["next_start"])
            response = self.client.post("/second_look/kaggle/start")
            self.assertEqual(response.status_code, 409)

        self.while_answering("get_dataset_status", start_again)
        self.run_now()

    def test_tells_where_to_look(self) -> None:
        def look() -> None:
            run = self.describe()["run"]
            self.assertEqual([run["dataset"]], list(self.server.datasets))
            self.assertEqual([run["script"]], list(self.server.scripts))

        self.while_answering("get_kernel_session_status", look)
        self.run_now()

    def test_stop(self) -> None:
        def stop() -> None:
            response = self.client.post("/second_look/kaggle/stop")
            self.assertEqual(response.json(), {"success": True})
            self.assertTrue(self.describe()["is_stopping"])

        self.while_answering("get_kernel_session_status", stop)
        self.assertTrue(self.run_now()["was_stopped"])
        self.assertFalse(self.describe()["is_stopping"])
        self.assert_nothing_is_left()

    def test_does_not_start_if_it_is_off(self) -> None:
        for option, value in (("enabled", False), ("token", None)):
            with self.subTest(option):
                settings = self.app.frigate_config.second_look.kaggle
                old_value = getattr(settings, option)
                setattr(settings, option, value)

                response = self.client.post("/second_look/kaggle/start")
                self.assertEqual(response.status_code, 409)
                state = self.describe()
                self.assertFalse(state["is_ready"])
                self.assertIsNone(state["next_start"])
                setattr(settings, option, old_value)

    def test_login(self) -> None:
        self.server.hours_used = 2.5
        self.server.renewed_at = datetime(2030, 1, 5, tzinfo=UTC)
        right = {
            "success": True,
            "user": USER,
            "quota": {
                "left": 27.5,
                "total": 30,
                "renewed_at": self.server.renewed_at.timestamp(),
            },
        }

        # the saved one, or one that isn't saved yet
        self.assertEqual(self.try_login(), right)
        self.assertEqual(self.try_login(token=REDACTED_CREDENTIAL_SENTINEL), right)
        self.app.frigate_config.second_look.kaggle.token = None
        self.assertEqual(self.try_login(token=f"{USER}:{KEY}"), right)

        with patch.dict(FRIGATE_ENV_VARS, FRIGATE_KAGGLE_TOKEN=TOKEN):
            self.assertEqual(self.try_login(token="{FRIGATE_KAGGLE_TOKEN}"), right)

    def test_wrong_login(self) -> None:
        self.assertEqual(self.try_login(token="KGAT_wrong")["problem"], "login")
        self.assertEqual(self.try_login(token="")["problem"], "login")

        answer = self.try_login(token="{FRIGATE_KAGGLE_TOKEN}")
        self.assertFalse(answer["success"])
        self.assertEqual(answer["problem"], "variable")
        self.assertIn("FRIGATE_KAGGLE_TOKEN", answer["message"])

        self.app.frigate_config.second_look.kaggle.token = None
        self.assertEqual(self.try_login()["problem"], "login")

    def test_login_without_a_connection(self) -> None:
        self.server.close()
        answer = self.try_login()

        self.assertEqual(answer["problem"], "offline")
        self.assertFalse(answer["success"])

    def test_no_contact_in_local_mode(self) -> None:
        self.app.frigate_config.local_mode = True

        for action in ("start", "test"):
            response = self.client.post(f"/second_look/kaggle/{action}", json={})
            self.assertEqual(response.status_code, 409)

        self.tick()
        self.assertEqual(self.server.calls, [])

    def test_only_for_admins(self) -> None:
        for action in ("start", "stop", "test"):
            with self.subTest(action):
                response = self.client.post(
                    f"/second_look/kaggle/{action}",
                    json={},
                    headers={"remote-user": "guest", "remote-role": "viewer"},
                )
                self.assertEqual(response.status_code, 403)

    def test_token_stays_secret(self) -> None:
        response = self.client.get("/config")

        self.assertNotIn(TOKEN, response.text)
        self.assertEqual(
            response.json()["second_look"]["kaggle"]["token"],
            REDACTED_CREDENTIAL_SENTINEL,
        )
        self.app.frigate_config.second_look.kaggle.token = None
        self.assertNotIn(
            "token", self.client.get("/config").json()["second_look"]["kaggle"]
        )
