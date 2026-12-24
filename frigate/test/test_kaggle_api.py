"""Tests for talking to Kaggle."""

import json
import unittest
from datetime import UTC, datetime
from unittest.mock import Mock, patch

import requests

from frigate.second_look import kaggle_api
from frigate.second_look.kaggle_api import (
    Kaggle,
    KaggleError,
    Problem,
    ScriptState,
)
from frigate.test.fake_kaggle import KEY, TOKEN, USER, FakeKaggle

NAME = "second-look-2026-12-24-ab12cd"
TITLE = "Second look 2026 12 24 ab12cd"


class KaggleTest(unittest.TestCase):
    def setUp(self) -> None:
        self.server = FakeKaggle()
        self.addCleanup(self.server.close)
        self.sleep = Mock()
        self.kaggle = Kaggle(TOKEN, self.sleep)

        for name, value in (
            ("API_URL", f"{self.server.address}/v1"),
            ("FILE_SCHEME", "http"),
        ):
            patcher = patch.object(kaggle_api, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def assert_problem(self, problem: Problem, function, *args) -> KaggleError:
        with self.assertRaises(KaggleError) as raised:
            function(*args)

        self.assertEqual(raised.exception.problem, problem)
        return raised.exception

    def pauses(self) -> list[float]:
        return [call.args[0] for call in self.sleep.call_args_list]


class TestLogin(KaggleTest):
    def test_all_forms(self) -> None:
        for login in (
            TOKEN,
            f" {TOKEN}\n",
            f"{USER}:{KEY}",
            json.dumps({"username": USER, "key": KEY}),
        ):
            with self.subTest(login):
                kaggle = Kaggle(login)
                self.assertEqual(kaggle.user, USER)
                self.assertEqual(kaggle.get_quota().left, 28)

    def test_wrong_login(self) -> None:
        for login in ("KGAT_other", f"{USER}:other"):
            with self.subTest(login):
                self.assert_problem(Problem.LOGIN, Kaggle(login).get_quota)

        # these can't be a login at all, so nobody gets to see them
        self.server.calls.clear()

        for login in ("", "two words", '{"username": "x"}', "KGAT_\u00e4"):
            with self.subTest(login):
                self.assert_problem(Problem.LOGIN, Kaggle(login).get_quota)

        self.assertEqual(self.server.calls, [])

    def test_token_that_was_withdrawn(self) -> None:
        self.server.answers["IntrospectToken"] = [(200, {"active": False}, {})]

        self.assert_problem(Problem.LOGIN, lambda: self.kaggle.user)


class TestQuota(KaggleTest):
    def test_reads_it(self) -> None:
        self.server.hours_used = 31
        self.server.renewed_at = datetime(2100, 1, 1, tzinfo=UTC)

        quota = self.kaggle.get_quota()

        self.assertEqual((quota.left, quota.total), (0, 30))
        self.assertEqual(quota.renewed_at, 4102444800)

    def test_does_without_it(self) -> None:
        for status, answer in (
            (404, {"message": "Unknown method"}),
            (200, {}),
            (200, {"gpuQuota": {"totalTimeAllowed": "forever"}}),
        ):
            with self.subTest(answer):
                method = "GetAcceleratorQuotaStatistics"
                self.server.answers[method] = [(status, answer, {})]
                self.assertIsNone(self.kaggle.get_quota())


class TestConnection(KaggleTest):
    def test_tries_again(self) -> None:
        self.server.answers["GetAcceleratorQuotaStatistics"] = [
            (500, {}, {}),
            (429, {}, {"Retry-After": "30"}),
            # says that it's fine, but isn't
            (200, {"code": 503, "message": "Unavailable"}, {}),
        ]

        self.assertEqual(self.kaggle.get_quota().left, 28)
        self.assertEqual(self.pauses(), [2, 30, 8])

    def test_gives_up(self) -> None:
        answers = [(502, {}, {})] * 10
        self.server.answers["GetAcceleratorQuotaStatistics"] = answers

        error = self.assert_problem(Problem.OFFLINE, self.kaggle.get_quota)

        self.assertEqual(error.message, "Error 502")
        self.assertEqual(self.pauses(), [2, 4, 8, 16, 32, 64])

    def test_no_connection(self) -> None:
        self.server.close()

        error = self.assert_problem(Problem.OFFLINE, self.kaggle.get_quota)

        self.assertEqual(error.message, "No connection")

    def test_never_tells_signed_addresses(self) -> None:
        with patch.object(requests, "put") as put:
            put.return_value.raise_for_status.side_effect = requests.HTTPError(
                "403 for https://storage.invalid?signature=secret",
                response=Mock(status_code=403, headers={}),
            )

            with self.assertLogs("frigate.second_look", "DEBUG") as logs:
                error = self.assert_problem(
                    Problem.OFFLINE, self.kaggle.upload, "0000.bin", b"content"
                )

        self.assertNotIn("secret", str(error) + str(logs.output))
        self.assertIsNone(error.__cause__)

    def test_only_uploads_where_nobody_can_listen_in(self) -> None:
        with patch.object(kaggle_api, "FILE_SCHEME", "https"):
            self.assert_problem(
                Problem.REFUSED, self.kaggle.upload, "0000.bin", b"content"
            )

        self.assertEqual(self.server.blobs["blob-0"], ("0000.bin", b""))


class TestDatasets(KaggleTest):
    def test_from_upload_to_deletion(self) -> None:
        files = [
            self.kaggle.upload("0000.bin", b"pictures"),
            self.kaggle.upload("job.json", b"{}"),
        ]
        dataset = self.kaggle.create_dataset(NAME, TITLE, files)

        self.assertEqual(dataset, f"{USER}/{NAME}")
        self.assertEqual(
            self.server.datasets,
            {dataset: {"0000.bin": b"pictures", "job.json": b"{}"}},
        )
        # at first, Kaggle doesn't even know it
        self.assertEqual(
            [self.kaggle.is_dataset_ready(dataset) for _ in range(3)],
            [False, False, True],
        )

        self.kaggle.delete_dataset(dataset)
        self.assertEqual(self.server.datasets, {})
        self.kaggle.delete_dataset(dataset)

    def test_unusable(self) -> None:
        self.server.datasets["somebody/pictures"] = {}
        self.server.dataset_states = ["DATABUNDLE_VERSION_CREATION_STATUS_FAILED"]

        self.assert_problem(
            Problem.REFUSED, self.kaggle.is_dataset_ready, "somebody/pictures"
        )

    def test_refused(self) -> None:
        answer = {"status": "error", "error": "Too many datasets"}
        self.server.answers["CreateDataset"] = [(200, answer, {})]

        error = self.assert_problem(
            Problem.REFUSED, self.kaggle.create_dataset, NAME, TITLE, []
        )

        self.assertEqual(error.message, "Too many datasets")


class TestScripts(KaggleTest):
    def setUp(self) -> None:
        super().setUp()
        self.server.datasets["somebody/pictures"] = {}

    def run_script(self) -> str:
        return self.kaggle.run_script(
            NAME, TITLE, "print(1)", "somebody/pictures", 900.0
        )

    def test_from_start_to_deletion(self) -> None:
        self.server.script = lambda files, code: code.encode()
        script = self.run_script()

        self.assertEqual(script, f"{USER}/{NAME}")
        self.assertEqual(self.server.scripts[script]["seconds"], 900)
        self.assertEqual(
            [self.kaggle.get_script_state(script)[0] for _ in range(4)],
            [
                ScriptState.MISSING,
                ScriptState.WAITING,
                ScriptState.RUNNING,
                ScriptState.DONE,
            ],
        )
        self.assertEqual(
            self.kaggle.get_output(script, "results.json"),
            (b"print(1)", "2 looks at 1 packages in 3 seconds\n"),
        )

        self.kaggle.delete_script(script)
        self.assertEqual(self.server.scripts, {})
        self.kaggle.delete_script(script)

    def test_all_names_for_states(self) -> None:
        script = self.run_script()

        for name, state in (
            ("KERNEL_WORKER_STATUS_COMPLETE", ScriptState.DONE),
            ("CANCEL_ACKNOWLEDGED", ScriptState.FAILED),
            ("error", ScriptState.FAILED),
            ("newScript", ScriptState.WAITING),
        ):
            with self.subTest(name):
                self.server.script_states = [name]
                self.server.failure_message = "why"
                self.assertEqual(self.kaggle.get_script_state(script), (state, "why"))

        self.server.answers["GetKernelSessionStatus"] = [(200, {}, {})]
        self.assertEqual(self.kaggle.get_script_state(script)[0], ScriptState.WAITING)

    def test_without_results(self) -> None:
        self.server.script = lambda files, code: None

        self.assertEqual(
            self.kaggle.get_output(self.run_script(), "results.json"),
            (None, "2 looks at 1 packages in 3 seconds\n"),
        )

    def test_is_only_started_once(self) -> None:
        self.server.answers["SaveKernel"] = [(500, {}, {})]

        self.assert_problem(Problem.OFFLINE, self.run_script)

        self.assertEqual(self.pauses(), [])

    def test_refused(self) -> None:
        for status, answer, problem in (
            (200, {"error": "Maximum weekly GPU quota of 30 hours"}, Problem.QUOTA),
            (200, {"error": "Phone verification is required"}, Problem.UNVERIFIED),
            (400, {"message": "Your account is not verified"}, Problem.UNVERIFIED),
            (403, {"message": "Verify your phone number"}, Problem.UNVERIFIED),
            (403, {"message": "Permission 'x' was denied"}, Problem.LOGIN),
            (200, {"error": "Maximum batch GPU session count"}, Problem.REFUSED),
        ):
            with self.subTest(answer):
                self.server.answers["SaveKernel"] = [(status, answer, {})]
                error = self.assert_problem(problem, self.run_script)
                self.assertIn(error.message, answer.values())

    def test_can_not_use_the_dataset(self) -> None:
        answer = {
            "url": f"https://www.kaggle.com/code/{USER}/another-name",
            "invalidDatasetSources": ["somebody/pictures"],
        }
        self.server.answers["SaveKernel"] = [(200, answer, {})]
        self.server.scripts[f"{USER}/another-name"] = {}

        self.assert_problem(Problem.REFUSED, self.run_script)

        self.assertEqual(self.server.scripts, {})

    def test_messages_are_short(self) -> None:
        self.server.answers["SaveKernel"] = [(200, {"error": "x" * 1000}, {})]

        error = self.assert_problem(Problem.REFUSED, self.run_script)

        self.assertEqual(len(error.message), 300)
