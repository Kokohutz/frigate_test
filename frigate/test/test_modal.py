"""Tests for the GPUs at Modal, from setting them up to what they find."""

import asyncio
import base64
import json
import os
import random
import stat
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import cv2
import numpy as np

from frigate.browser_detection import looks
from frigate.browser_detection.hub import Device, DeviceHub, Hello, LibraryModel
from frigate.browser_detection.looks import DeviceLooks, LookState
from frigate.config import FrigateConfig
from frigate.config.browser_detection import DEFAULT_ORDER
from frigate.const import REDACTED_CREDENTIAL_SENTINEL
from frigate.detectors.detector_config import PixelFormatEnum
from frigate.modal_gpu import runner
from frigate.modal_gpu.budget import (
    CONVERT_COSTS,
    DAY,
    IDLE_TIME,
    MAX_DAY,
    PUBLISH_COSTS,
    RESERVE,
    SLACK,
    START_TIME,
    Meter,
    batch_pause,
    month_of,
    price_per_second,
)
from frigate.modal_gpu.runner import ModalRunner, Phase, Problem
from frigate.model_library.library import JobError, Trouble
from frigate.models import Event, KnownWords, PictureMeaning
from frigate.parcels import recognizer as package_recognizer
from frigate.parcels import worklist as package_worklist
from frigate.parcels.recognizer import PackageRecognizer
from frigate.people import store
from frigate.pictures import describer as picture_describer
from frigate.pictures.describer import PictureDescriber
from frigate.plates import recognizer as plate_recognizer
from frigate.plates import store as plate_store
from frigate.plates.recognizer import Changed, PlateRecognizer
from frigate.second_look import worklist
from frigate.test.fake_modal import PACKAGE, FakeModal, read_notes
from frigate.test.http_api.base_http_test import AuthTestClient
from frigate.test.http_api.base_second_look_test import LABELS, walk
from frigate.test.http_api.test_http_packages import MODEL as PICTURE_MODEL
from frigate.test.http_api.test_http_packages import PackagesTest
from frigate.test.http_api.test_http_people import MODELS, PeopleTest
from frigate.test.http_api.test_http_picture_search import (
    PictureSearchTest,
    numbers,
    pack,
)
from frigate.test.http_api.test_http_plates import MODELS as PLATE_MODELS
from frigate.test.http_api.test_http_plates import PlatesTest
from frigate.test.plates import look
from frigate.test.test_people_matching import SOMEWHERE

NUMBERS = {label: number for number, label in LABELS.items()}
ACCOUNT = {"name": "main", "token_id": "ak-made-up", "token_secret": "as-made-up"}
# another one at Modal, too
OTHER = {"name": "other", "token_id": "ak-other", "token_secret": "as-other"}
PRICE = price_per_second("T4")
NOON = 20_000 * DAY + DAY / 2


def tell_costs(**costs: tuple[str, str]) -> dict[str, str]:
    """Let the accounts have cost something, before and after the credit."""
    ids = {account["name"]: account["token_id"] for account in (ACCOUNT, OTHER)}
    return {
        "FAKE_MODAL_COSTS": json.dumps(
            {ids[name]: cost for name, cost in costs.items()}
        )
    }


class ModalTest(PeopleTest):
    def setUp(self) -> None:
        super().setUp()
        self.began = time.monotonic()
        self.modal = FakeModal()
        self.addCleanup(self.modal.close)
        self.notes = os.path.join(self.directory, "notes")
        self.looks_per_second = 5.0

        with open(os.path.join(self.directory, "modal.py"), "w") as file:
            file.write(PACKAGE)

        self.people_models = os.path.join(self.directory, "people.onnx")
        Path(self.people_models).touch()

        for patcher in (
            patch.object(runner, "get_people_models", lambda: MODELS),
            patch.object(runner, "find_people_models", lambda: [self.people_models]),
            patch.object(runner, "find_sound_model", lambda: self.sound_model),
            patch.object(runner, "get_sound_model", self.get_sound_model),
            patch.object(runner, "STATE_FILE", os.path.join(self.directory, "state")),
            patch.object(runner, "WAKE_PAUSE", 0.01),
            patch.object(runner, "load_coco_labels", lambda: LABELS),
            # whatever time it is, half of the day's share can be used
            patch.object(runner.time, "time", self.tell_time),
            patch.dict(
                os.environ,
                {
                    "FAKE_MODAL_URL": self.modal.url,
                    "FAKE_MODAL_NOTES": self.notes,
                    "PYTHONPATH": os.pathsep.join([self.directory, os.getcwd()]),
                },
            ),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

        self.announced_plates: list[Changed] = []
        self.plate_recognizer = PlateRecognizer(
            self.time_shifts, self.announced_plates.append
        )
        self.announced_packages: list[str] = []
        self.package_recognizer = PackageRecognizer(
            self.time_shifts, self.announced_packages.extend
        )
        self.picture_describer = PictureDescriber(MagicMock())
        self.order = list(DEFAULT_ORDER)
        self.hub = DeviceHub(lambda: True, get_order=lambda: self.order)
        self.config = self.configure()
        self.restart()

    offset = 0.0
    # the files of the model that recognizes sounds, which most tests do without
    sound_model: list[str] = []

    def get_sound_model(self) -> dict[str, str] | None:
        return {"id": "abc"} if self.sound_model else None

    def tell_time(self) -> float:
        # the recordings are of now, and what comes later has a later time
        return self.now + (time.monotonic() - self.began) * 0.001 + self.offset

    def configure(self, accounts: Any = (ACCOUNT,), **options: Any) -> FrigateConfig:
        self.now = NOON
        return self.make_config(
            modal={"enabled": True, "accounts": list(accounts), **options}
        )

    def restart(self) -> None:
        """Start Frigate, for the first time or again, without the background."""
        self.runner = ModalRunner(
            self.hub,
            self.second_look,
            self.recognizer,
            self.plate_recognizer,
            self.package_recognizer,
            self.picture_describer,
            lambda: self.config,
            lambda: self.looks_per_second,
        )
        self.second_look.lent.clear()
        self.runner._load()
        self.addCleanup(self.runner.close)

    def wait_for(self, condition: Callable[[], Any]) -> None:
        deadline = time.monotonic() + 10

        while not condition():
            self.assertLess(time.monotonic(), deadline, "It takes too long")
            time.sleep(0.005)

    def set_up(self, name: str = "main", **expected: Any) -> dict[str, Any]:
        self.assertTrue(self.runner.set_up(name))
        self.wait_for(lambda: self.runner.setups[name].finished_at)
        setup = self.runner.setups[name]
        self.assertEqual(setup.problem, expected.get("problem"), setup.message)
        return self.get_account(name)

    def get_account(self, name: str = "main") -> dict[str, Any]:
        return next(
            account
            for account in self.runner.describe()["accounts"]
            if account["name"] == name
        )

    def spend(self, dollars: float, workspace: str = "somebody") -> None:
        meter = self.runner.state.meters.setdefault(workspace, Meter())
        meter.add(dollars, self.tell_time())

    def tick(self, problem: Problem | None = None) -> None:
        """Let the runner do what it would do in the background."""
        with patch.object(self.runner, "is_closing", False):
            try:
                self.runner._tick()
            except runner._Stopped:
                pass
            except Exception as e:
                self.assertEqual(runner.find_problem(e), problem, e)

                with self.assertLogs(runner.logger, "WARNING"):
                    self.runner._fail(runner.find_problem(e), str(e))
            else:
                self.assertIsNone(problem)


class TestSetup(ModalTest):
    def test_publishes_the_program(self) -> None:
        account = self.get_account()
        self.assertFalse(account["is_ready"])

        account = self.set_up()

        self.assertTrue(account["is_ready"])
        self.assertEqual(account["workspace"], "somebody")
        # building it isn't for free
        self.assertAlmostEqual(account["spent"], PUBLISH_COSTS)
        notes = read_notes(self.notes)
        names = [note[0] for note in notes]
        self.assertEqual(names[-4:], ["server", "deploy", "create", "from_name"])
        (server,) = [note[1] for note in notes if note[0] == "server"]
        self.assertEqual(server["max_containers"], 1)
        self.assertEqual(server["min_containers"], 0)
        self.assertEqual(server["scaledown_window"], IDLE_TIME)
        self.assertEqual((server["gpu"], server["routing_region"]), ("T4", "us-east"))
        self.assertNotIn("unauthenticated", server)
        files = [note[1][0] for note in notes if note[0] == "add_local_file"]
        self.assertTrue(all(map(os.path.exists, files)), files)

    def test_keeps_its_secrets(self) -> None:
        self.set_up()
        mode = os.stat(runner.STATE_FILE).st_mode
        self.assertEqual(stat.S_IMODE(mode), 0o600)
        shown = json.dumps(self.runner.describe())

        for secret in ("made-up", self.modal.url):
            self.assertNotIn(secret, shown)

        with open(runner.STATE_FILE) as file:
            self.assertNotIn("as-made-up", file.read())

    def test_wrong_token(self) -> None:
        self.config = self.configure([ACCOUNT | {"token_secret": "wrong"}])

        with self.assertLogs(runner.logger, "WARNING"):
            account = self.set_up(problem=Problem.LOGIN)

        self.assertFalse(account["is_ready"])
        self.assertEqual(account["setup"]["step"], "sign_in")
        self.assertEqual(account["spent"], 0)

    def test_tells_what_went_wrong(self) -> None:
        with (
            patch.dict(os.environ, {"FAKE_MODAL_PROBLEM": "No GPU for you"}),
            self.assertLogs(runner.logger, "WARNING"),
        ):
            account = self.set_up(problem=Problem.FAILED)

        self.assertEqual(account["setup"]["message"], "No GPU for you")
        self.assertFalse(account["is_ready"])

    def test_program_that_dies(self) -> None:
        with (
            patch.object(runner.publish, "__name__", "frigate.nothing"),
            self.assertLogs(runner.logger, "WARNING"),
        ):
            self.set_up(problem=Problem.FAILED)

    def test_publishes_again_with_the_same_key(self) -> None:
        self.set_up()
        os.remove(self.notes)
        self.config = self.configure(gpu="L4", region="eu-west")
        self.assertTrue(self.get_account()["is_outdated"])

        # it happens by itself as soon as it's needed
        self.runner.note_watching()
        self.tick()
        self.wait_for(lambda: self.runner.setups["main"].finished_at)

        names = [note[0] for note in read_notes(self.notes)]
        self.assertNotIn("create", names)
        # another region needs a fresh start
        self.assertLess(names.index("stop"), names.index("deploy"))
        self.assertFalse(self.get_account()["is_outdated"])

    def test_does_not_try_again_and_again(self) -> None:
        self.set_up()
        self.config = self.configure(gpu="L4")

        with patch.dict(os.environ, {"FAKE_MODAL_PROBLEM": "No"}):
            self.runner.note_watching()

            with self.assertLogs(runner.logger, "WARNING"):
                self.tick()
                self.wait_for(lambda: self.runner.setups["main"].finished_at)

            first = self.runner.setups["main"]
            self.tick()

        self.assertIs(self.runner.setups["main"], first)

    def test_new_login_has_to_be_set_up(self) -> None:
        self.set_up()
        self.config = self.configure([ACCOUNT | {"token_id": "ak-other"}])
        self.assertFalse(self.get_account()["is_ready"])

    def test_removes_the_program(self) -> None:
        self.set_up()
        self.spend(1)
        self.assertTrue(self.runner.remove("main"))
        self.wait_for(lambda: self.runner.setups["main"].finished_at)

        self.assertFalse(self.get_account()["is_ready"])
        self.assertEqual(read_notes(self.notes)[-1], ["delete", "wk-made-up"])
        self.assertIn(["stop", "frigate-detection"], read_notes(self.notes))
        # what was spent stays spent
        self.assertGreater(self.set_up()["spent"], 1)

    def test_nothing_to_remove(self) -> None:
        with patch.dict(os.environ, {"FAKE_MODAL_EMPTY": "1"}):
            self.assertTrue(self.runner.remove("main"))
            self.wait_for(lambda: self.runner.setups["main"].finished_at)

        self.assertIsNone(self.runner.setups["main"].problem)

    def test_needs_an_account(self) -> None:
        self.assertFalse(self.runner.set_up("other"))
        self.config = self.configure([{"name": "main"}])
        self.assertFalse(self.runner.set_up("main"))
        self.config = self.configure()
        self.config.local_mode = True
        self.assertFalse(self.runner.set_up("main"))
        self.assertFalse(self.runner.remove("main"))


class TestMoney(ModalTest):
    def test_survives_a_restart(self) -> None:
        self.set_up()
        self.spend(3)
        self.runner.close()
        self.restart()
        account = self.get_account()
        self.assertTrue(account["is_ready"])
        self.assertAlmostEqual(account["spent"], 3 + PUBLISH_COSTS)

    def test_notes_costs_before_they_arise(self) -> None:
        self.set_up()
        self.modal.start_after = 10**6
        states = []

        def look_at_file(*_: Any) -> bool:
            with open(runner.STATE_FILE) as file:
                states.append(json.load(file))

            raise runner._Stopped

        self.record("a", 1000)
        self.assertTrue(self.runner.request_batch())

        # the power goes out while it's waking up
        with patch.object(self.runner.wake, "wait", look_at_file):
            self.tick()

        spent = sum(states[0]["meters"]["somebody"]["days"].values())
        self.assertAlmostEqual(
            spent,
            PUBLISH_COSTS + (START_TIME + IDLE_TIME + SLACK) * PRICE,
            places=4,
        )

    def test_never_spends_without_knowing_what_was_spent(self) -> None:
        self.set_up()

        with open(runner.STATE_FILE, "w") as file:
            file.write("{")

        with self.assertLogs(runner.logger, "ERROR"):
            self.restart()

        self.assertTrue(self.runner.describe()["is_count_lost"])
        self.runner.note_watching()
        self.tick()
        self.assertEqual(self.modal.requests, [])
        # nobody loses the file by that
        self.runner.close()

        with open(runner.STATE_FILE) as file:
            self.assertEqual(file.read(), "{")

        # whoever sets it up again knows about it
        self.set_up()
        self.assertFalse(self.runner.describe()["is_count_lost"])

    def test_stops_at_the_limit(self) -> None:
        self.set_up()
        self.record("a", 1000)
        self.spend(28.5)
        self.runner.note_watching()
        self.tick()
        self.assertFalse(self.runner.request_batch())
        self.tick()
        self.assertEqual(self.modal.requests, [])
        self.assertEqual(self.get_account()["seconds_left_today"], 0)

        # a month later, it goes on
        self.offset = 31 * DAY
        self.assertGreater(self.get_account()["seconds_left_today"], 1000)

    def test_the_one_with_the_most_left_pays(self) -> None:
        self.config = self.configure([ACCOUNT, OTHER])
        self.set_up()
        self.set_up("other")
        find = lambda **options: self.runner._find_account(  # noqa: E731
            self.config, 90, False, **options
        )

        self.assertEqual(find().name, "main")
        self.spend(1)
        self.assertEqual(find().name, "other")
        self.spend(5, "ak-other")
        self.assertEqual(find().name, "main")
        # changing costs a start, so the one that is awake goes on
        self.runner._pay(self.config.modal.accounts[1])
        self.assertEqual(find().name, "main")
        self.runner.state.meters["ak-other"].days.clear()
        self.spend(0.3, "ak-other")
        self.assertEqual(find().name, "other")
        self.assertEqual(find(without={"ak-other"}).name, "main")
        self.spend(30)
        self.spend(30, "ak-other")
        self.assertIsNone(find())

    def test_asks_modal_what_was_spent(self) -> None:
        with patch.dict(os.environ, tell_costs(main=("12.5", "0"))):
            self.assertEqual(self.set_up()["spent"], 12.5 + PUBLISH_COSTS)

        account = self.get_account()
        self.assertAlmostEqual(account["checked_at"], self.now, delta=1)
        self.assertEqual(account["billed"], 0)
        # 28 days are left in this month
        self.assertAlmostEqual(
            self.runner.describe()["seconds_today"],
            (28.5 - 12.5) / 28 / PRICE,
            delta=1,
        )

    def ask(self) -> None:
        self.runner._ask_balances(self.config)

        if question := self.runner.question:
            question.join()

    def test_asks_now_and_then(self) -> None:
        self.config = self.configure([ACCOUNT, OTHER])
        self.set_up()
        self.set_up("other")
        count = lambda: read_notes(self.notes).count(["summary"])  # noqa: E731
        before = count()

        with patch.dict(
            os.environ, tell_costs(main=("3", "0"), other=("31.25", "1.25"))
        ):
            for _ in range(4):
                self.ask()

            self.assertEqual(count(), before + 2)
            # each has its own
            self.assertAlmostEqual(self.get_account()["spent"], 3 + PUBLISH_COSTS)
            other = self.get_account("other")
            self.assertEqual((other["billed"], other["seconds_left_today"]), (1.25, 0))

            # it's asked more often while somebody looks at it
            for workspace in self.runner.asked_at:
                self.runner.asked_at[workspace] -= runner.ASK_INTERVAL_SEEN + 1

            self.ask()
            self.assertEqual(count(), before + 3)

        # a restart is no reason to ask again
        self.runner.close()
        self.restart()
        self.ask()
        self.assertEqual(count(), before + 3)
        self.assertAlmostEqual(self.get_account()["spent"], 3 + PUBLISH_COSTS)

    def test_counts_itself_if_modal_does_not_tell(self) -> None:
        self.set_up()
        self.spend(2)
        self.ask()
        self.assertIsNone(self.get_account()["checked_at"])
        self.assertAlmostEqual(self.get_account()["spent"], 2 + PUBLISH_COSTS)
        self.assertIsNone(self.runner.live_problem)

    def test_does_not_ask_in_local_mode(self) -> None:
        self.set_up()
        before = read_notes(self.notes)
        self.config.local_mode = True
        self.ask()
        self.assertEqual(read_notes(self.notes), before)

    def test_daily_limit_is_for_all_accounts(self) -> None:
        self.config = self.configure([ACCOUNT, OTHER], daily_limit=0.5)
        self.set_up()
        self.set_up("other")
        usable = 0.5 * (1 - RESERVE)

        state = self.runner.describe()
        self.assertEqual(state["daily_limit"], 0.5)
        # setting it up isn't free
        self.assertAlmostEqual(state["spent_today"], 2 * PUBLISH_COSTS)
        self.assertAlmostEqual(state["seconds_today"], usable / PRICE, delta=1)

        self.spend(0.2)
        left = (usable - 2 * PUBLISH_COSTS - 0.2) / PRICE

        for account in self.runner.describe()["accounts"]:
            self.assertAlmostEqual(account["seconds_left_today"], left, delta=1)

        self.spend(0.2, "ak-other")
        self.assertEqual(
            [
                account["seconds_left_today"]
                for account in self.runner.describe()["accounts"]
            ],
            [0, 0],
        )
        self.assertFalse(self.runner._pay(self.config.modal.accounts[0]))
        self.record("a", 1000)
        self.runner.note_watching()
        self.tick()
        self.assertFalse(self.runner.request_batch())
        self.assertEqual(self.modal.requests, [])

        # what was spent counts even if the account is gone
        self.config = self.configure([ACCOUNT], daily_limit=0.5)
        self.assertEqual(self.get_account()["seconds_left_today"], 0)

        # tomorrow is another day
        self.offset = DAY
        self.assertEqual(self.runner.describe()["spent_today"], 0)
        self.assertGreater(self.get_account()["seconds_left_today"], 1000)

    def test_high_daily_limit_changes_nothing(self) -> None:
        self.config = self.configure([ACCOUNT, OTHER])
        self.set_up()
        self.set_up("other")
        without = self.runner.describe()
        self.assertIsNone(without["daily_limit"])
        self.config = self.configure([ACCOUNT, OTHER], daily_limit=50)
        state = self.runner.describe()

        for key in ("accounts", "batch_pause", "seconds_today", "spent_today"):
            self.assertEqual(state[key], without[key])

    def test_never_exceeds_the_daily_limit(self) -> None:
        self.config = self.configure([ACCOUNT, OTHER], daily_limit=0.6)
        self.set_up()
        self.set_up("other")
        chance = random.Random(0)
        spent = {}

        with patch.object(self.runner, "_save"):
            while self.offset < 3.5 * DAY:
                account = chance.choice(self.config.modal.accounts)
                is_batch = chance.random() < 0.5

                if self.runner._time_left(account, self.config, is_batch) > 60:
                    self.runner._pay(account)

                state = self.runner.describe()
                spent[int(self.tell_time() // DAY)] = state["spent_today"]
                self.offset += chance.choice([20, 60, 400])

        self.assertEqual(len(spent), 4)

        for dollars in spent.values():
            self.assertLess(dollars, 0.6)

        # but nearly all of it can be used
        self.assertGreater(sorted(spent.values())[1], 0.5)

    def test_updates_only_if_it_can_be_paid(self) -> None:
        self.config = self.configure(daily_limit=0.5)
        self.set_up()
        self.spend(0.5 * (1 - RESERVE) - 1.6 * PUBLISH_COSTS)
        setup = self.runner.setups["main"]

        def find() -> Any:
            return self.runner._find_account(self.config, 90, False)

        # there's enough for a while, but not for that
        with patch.object(runner, "_version", lambda _: "newer"):
            self.assertIsNone(find())
            self.assertIs(self.runner.setups["main"], setup)
            # the next day, it can
            self.offset = DAY
            self.assertIsNone(find())
            self.assertIsNot(self.runner.setups["main"], setup)
            self.wait_for(lambda: self.runner.setups["main"].finished_at)

    def test_same_account_twice_has_one_limit(self) -> None:
        other = ACCOUNT | {"name": "other", "monthly_limit": 10}
        self.config = self.configure([ACCOUNT, other])
        self.set_up()
        self.set_up("other")
        self.spend(9.6)

        for name in ("main", "other"):
            self.assertEqual(self.get_account(name)["limit"], 10)
            self.assertEqual(self.get_account(name)["seconds_left_today"], 0)


class TestBatches(ModalTest):
    def setUp(self) -> None:
        super().setUp()
        self.set_up()

    def let_time_pass(self) -> None:
        # the first one isn't due at once
        self.tick()
        self.runner.state.next_batch = 1

    def walk(self, i: int) -> list[list[float]]:
        return [[NUMBERS[d.label], d.score, *d.box] for d in walk(i, 0)]

    def test_finds_what_was_missed(self) -> None:
        start = self.record("a", 1000)
        self.modal.find = self.walk
        self.let_time_pass()
        self.assertEqual(self.modal.requests, [])

        self.tick()

        (event,) = Event.select()
        self.assertEqual((event.label, event.camera), ("person", "front"))
        self.assertAlmostEqual(event.start_time, start, delta=2)
        state = self.runner.describe()
        (batch,) = state["batches"]
        self.assertEqual(
            (batch["recordings"], batch["pictures"], batch["found"]), (1, 10, 1)
        )
        self.assertIsNone(batch["problem"])
        self.assertGreater(batch["dollars"], 0)
        self.assertEqual(state["phase"], Phase.ASLEEP)
        self.assertGreater(state["next_batch"], self.tell_time())
        self.assertEqual(self.second_look.lent, set())
        # it's done, so nothing wakes the GPU again
        count = len(self.modal.requests)
        self.runner.state.next_batch = 1
        self.tick()
        self.assertEqual(len(self.modal.requests), count)

    def test_says_nothing_about_camera_and_time(self) -> None:
        self.record("a", 1000)
        self.let_time_pass()
        self.tick()
        (header,) = self.modal.headers
        text = json.dumps(header)
        self.assertNotIn("front", text)
        self.assertNotIn(str(int(self.now))[:6], text)

    def test_sends_many_at_once(self) -> None:
        for i in range(5):
            # too far apart to belong together
            self.record(f"r{i}", 1000 + i * 1000)

        self.let_time_pass()
        self.tick()
        self.assertEqual(self.modal.requests.count("/package"), 5)
        self.assertEqual(self.runner.describe()["batches"][0]["recordings"], 5)

    def test_several_accounts_share_the_work(self) -> None:
        self.config = self.configure([ACCOUNT, OTHER])
        self.set_up("other")

        for i in range(12):
            self.record(f"r{i}", 1000 + 100 * i)

        def find(i: int) -> list[list[float]]:
            # as if it took a while
            self.spend(0.006, self.workspace_of(self.runner.current))
            return []

        self.modal.find = find
        self.let_time_pass()

        with patch.object(runner, "PARALLEL_PACKAGES", 1):
            self.tick()

        batches = self.runner.describe()["batches"]
        self.assertEqual(
            {batch["account"] for batch in batches}, {"main", "other"}, batches
        )
        self.assertEqual(len(batches), 2)
        self.assertTrue(all(batch["recordings"] for batch in batches))
        # each one was done once
        self.assertEqual(
            len(self.modal.headers), sum(batch["recordings"] for batch in batches)
        )
        # and none has used more than its share
        for name in ("main", "other"):
            self.assertLess(self.get_account(name)["spent_today"], 1.02 / 2 + 0.1)

    def workspace_of(self, name: str | None) -> str:
        return self.runner.state.services[name or ""].workspace

    def test_others_take_over_from_one_that_fails(self) -> None:
        self.config = self.configure([ACCOUNT, OTHER])
        self.set_up("other")
        self.record("a", 1000)
        self.modal.is_awake = True
        self.modal.failures = [401]
        self.let_time_pass()

        with self.assertLogs(runner.logger, "WARNING") as logs:
            self.tick()

        self.assertIn("The account main at Modal rests", logs.output[0])
        second, first = self.runner.describe()["batches"]
        self.assertEqual((first["account"], first["problem"]), ("main", "login"))
        self.assertEqual(
            (second["account"], second["problem"], second["recordings"]),
            ("other", None, 1),
        )
        self.assertEqual(self.get_account()["problem"], Problem.LOGIN)
        self.assertIsNone(self.get_account("other")["problem"])
        self.assertIsNone(self.runner.describe()["paused_until"])

        # if the last one fails as well, everything has to wait
        self.record("b", 2000)
        self.modal.failures = [500]
        self.runner.state.next_batch = 1
        self.tick(Problem.FAILED)
        self.assertIsNotNone(self.runner.describe()["paused_until"])

        # setting it up again is worth another try
        self.set_up()
        self.assertIsNone(self.get_account()["problem"])

    def test_more_money_means_more_batches(self) -> None:
        one = self.runner.describe()["batch_pause"]
        self.assertGreater(one, 1.5 * 3600)
        self.config = self.configure([ACCOUNT, OTHER], batch_minutes=30)
        self.set_up("other")
        self.assertAlmostEqual(self.runner.describe()["batch_pause"], one / 2, delta=9)
        # never more often than wanted
        self.config = self.configure([ACCOUNT, OTHER], batch_minutes=240)
        self.assertEqual(self.runner.describe()["batch_pause"], 4 * 3600)

    def test_daily_limit_leaves_something_for_viewers(self) -> None:
        accounts = self.config.modal.accounts
        # that's less than what the month allows
        self.config = self.configure(daily_limit=0.6)
        share = 0.6 * (1 - RESERVE) / MAX_DAY
        self.assertAlmostEqual(
            self.runner.describe()["batch_pause"], batch_pause(PRICE, share), delta=1
        )
        # it's noon
        self.assertAlmostEqual(
            self.runner._time_left(accounts[0], self.config, is_batch=True),
            (share / 2 - PUBLISH_COSTS) / PRICE,
            delta=1,
        )
        # in the evening, they have used up theirs
        self.offset = 0.49 * DAY
        self.spend(share - PUBLISH_COSTS)
        self.assertEqual(
            self.runner._time_left(accounts[0], self.config, is_batch=True), 0
        )
        self.assertAlmostEqual(
            self.runner._time_left(accounts[0], self.config, is_batch=False),
            share / 2 / PRICE,
            delta=1,
        )

    def test_tells_when_there_is_money_for_the_next_one(self) -> None:
        costs = runner.MIN_BATCH_TIME * PRICE
        share = 0.3 * (1 - RESERVE) / MAX_DAY
        self.config = self.configure(daily_limit=0.3)
        self.let_time_pass()
        self.assertAlmostEqual(
            self.runner.describe()["next_batch"], self.tell_time(), delta=2
        )

        # the evening's money has been used, or most of it
        for spent, start in (
            (0.1, (PUBLISH_COSTS + 0.1 + costs) / share),
            (0.05, 1 + costs / share),
        ):
            self.spend(spent)
            next_batch = self.runner.describe()["next_batch"]
            self.assertAlmostEqual(
                next_batch, NOON // DAY * DAY + start * DAY, delta=30
            )

        # that's true
        self.offset = next_batch - self.now - 60
        self.record("a", 1000 - self.offset)
        self.tick()
        self.assertEqual(self.modal.requests, [])
        self.offset += 61
        self.tick()
        self.assertNotEqual(self.modal.requests, [])

    def test_tells_that_the_next_one_waits_for_new_credit(self) -> None:
        self.let_time_pass()
        self.spend(29)
        november = month_of(NOON)[1]
        # $30 for 30 days
        share = 1 - RESERVE
        self.assertAlmostEqual(
            self.runner.describe()["next_batch"],
            (november + runner.MIN_BATCH_TIME * PRICE / share) * DAY,
            delta=30,
        )

    def test_plans_nothing_that_nobody_can_pay(self) -> None:
        self.assertIsNotNone(self.runner.describe()["next_batch"])
        self.runner.state.services.clear()
        self.assertIsNone(self.runner.describe()["next_batch"])

    def test_does_not_wake_the_gpu_for_nothing(self) -> None:
        self.let_time_pass()
        self.tick()
        self.assertEqual(self.modal.requests, [])
        self.assertEqual(self.runner.describe()["batches"], [])

    def test_does_not_disturb_whoever_watches(self) -> None:
        self.record("a", 1000)
        self.let_time_pass()
        self.runner.state.next_batch = self.tell_time() - 1
        self.looks_per_second = 0
        self.runner.note_watching()
        self.tick()
        self.assertEqual(self.modal.requests, [])

        # a display on the wall is always on
        self.runner.state.next_batch = self.tell_time() - runner.MAX_BATCH_DELAY - 1
        self.tick()
        self.assertEqual(self.modal.requests.count("/package"), 1)

    def test_waits_for_its_share_of_the_day(self) -> None:
        self.record("a", 1000)
        self.let_time_pass()
        self.spend(0.47)
        self.tick()
        self.assertEqual(self.modal.requests, [])
        # but somebody can have it now
        self.assertTrue(self.runner.request_batch())
        self.tick()
        self.assertEqual(self.modal.requests.count("/package"), 1)

    def test_leaves_something_for_later(self) -> None:
        count = 80

        for i in range(count):
            self.record(f"r{i}", 1000 + 10 * i)

        def find(i: int) -> list[list[float]]:
            self.spend(0.002)
            return []

        self.modal.find = find
        left = self.runner.describe()["accounts"][0]["seconds_left_today"]
        self.assertTrue(self.runner.request_batch())

        # those that are on their way still have to be paid
        with patch.object(runner, "PARALLEL_PACKAGES", 1):
            self.tick()

        state = self.runner.describe()
        self.assertGreater(state["batches"][0]["recordings"], 0)
        self.assertLess(state["batches"][0]["recordings"], count)
        self.assertGreater(state["accounts"][0]["seconds_left_today"], left / 3)

    def test_saves_before_it_is_done(self) -> None:
        for i in range(12):
            self.record(f"r{i}", 1000 + 100 * i)

        self.modal.find = self.walk
        self.let_time_pass()

        with (
            patch.object(runner, "MAX_HELD", 2),
            patch.object(
                self.runner, "_save_results", side_effect=self.runner._save_results
            ) as save,
        ):
            self.tick()

        self.assertGreater(save.call_count, 2)

    def test_does_not_believe_nonsense(self) -> None:
        start = self.record("a", 1000)

        for i in range(4):
            self.know(f"e{i}", start)

        self.modal.find = lambda i: [[NUMBERS["car"], 0.9, 0, 0, 0.2, 0.2]]
        self.let_time_pass()
        self.tick(Problem.UNFIT)

        self.assertEqual(Event.select().count(), 4)
        self.assertEqual(self.runner.describe()["batches"][0]["problem"], Problem.UNFIT)
        # others can have a look
        self.assertEqual(self.second_look.lent, set())
        self.assertIsNotNone(self.runner.describe()["paused_until"])

    def test_fails_politely(self) -> None:
        self.record("a", 1000)
        self.modal.is_awake = True
        self.let_time_pass()
        self.modal.failures = [500]
        self.tick(Problem.FAILED)
        count = len(self.modal.requests)
        self.runner.state.next_batch = 1
        self.tick()
        self.assertEqual(len(self.modal.requests), count)
        self.assertEqual(self.second_look.lent, set())

        # the pauses get longer
        first = self.runner.paused_until
        self.runner.paused_until = 0
        self.modal.failures = [401]
        self.tick(Problem.LOGIN)
        self.assertGreater(self.runner.paused_until, first + 30)

    def test_gpu_that_never_wakes_up(self) -> None:
        self.record("a", 1000)
        self.modal.start_after = 10**6
        self.let_time_pass()

        with patch.object(runner, "WAKE_TIMEOUT", 0.05):
            self.tick(Problem.LATE)

        self.assertEqual(self.runner.describe()["phase"], Phase.ASLEEP)

    def test_recordings_that_nobody_can_decode(self) -> None:
        self.record("a", 1000)
        self.modal.find = None
        self.let_time_pass()
        self.tick()
        self.assertIsNone(
            worklist.choose_stretch(
                worklist.Wanted(cameras=["front"], days=7, codecs=["avc1"]),
                worklist.BEST_MODEL,
            )
        )

    def test_local_mode_ends_a_batch(self) -> None:
        self.record("a", 1000)
        self.modal.start_after = 3
        self.let_time_pass()
        self.modal.may_pass, may_pass = (
            lambda request: (
                setattr(self.config, "local_mode", True),
                may_pass(request),
            )[1],
            self.modal.may_pass,
        )
        self.tick()
        self.assertEqual(self.modal.requests, ["/ready"])
        self.tick()
        self.assertEqual(self.modal.requests, ["/ready"])
        self.assertEqual(self.second_look.lent, set())

    def test_is_off(self) -> None:
        self.record("a", 1000)

        for options in ({"enabled": False}, {"recordings": False}):
            self.config = self.configure(**options)
            self.let_time_pass()
            self.tick()
            self.assertEqual(self.modal.requests, [])


class TestPeople(ModalTest):
    """Somebody has a name, and others don't."""

    def setUp(self) -> None:
        super().setUp()
        self.start = self.now - 1000
        self.come("anna")
        self.name("anna", "Anna")
        self.describe("anna", self.anna, self.red)
        self.face, self.clothes = self.make.like(self.anna, 0.7), self.blue
        self.modal.describe = lambda header: self.tell(self.face, self.clothes)
        self.set_up()
        # the first one isn't due at once
        self.tick()
        self.assertEqual(self.modal.requests, [])

    def configure(
        self, accounts: Any = (ACCOUNT,), others: Any = None, **options: Any
    ) -> FrigateConfig:
        self.now = NOON
        return self.make_config(
            modal={"enabled": True, "accounts": list(accounts), **options},
            **{"people": {"enabled": True}, **(others or {})},
        )

    def come(self, id: str, after: float = 0, height: float = 0.5, **fields) -> None:
        super().come(id, after, height, **fields)
        self.photograph(id)

    def tell(self, face: Any, clothes: Any) -> dict[str, Any]:
        """Describe somebody like the program does."""

        def pack(numbers: Any) -> str:
            return base64.b64encode(numbers.astype("<f4").tobytes()).decode()

        *box, left, right = SOMEWHERE
        return {
            "box": [left, 0.1, right, 0.9],
            "clothes": pack(clothes),
            # the numbers of faces that can be seen well are larger
            "face": {
                "numbers": pack(face * 11),
                "width": 60,
                "detail": 0.3,
                "box": box,
            },
        }

    def do_batch(self) -> dict[str, Any]:
        """Let the next one be due, and tell how it went."""
        self.runner.state.next_batch = 1
        self.tick()
        batches = self.runner.describe()["batches"]
        return batches[0] if batches else {}

    def test_recognizes_people(self) -> None:
        self.come("visit", 100)
        batch = self.do_batch()
        self.assertEqual(self.names(), {"anna": "Anna", "visit": "Anna"})
        self.assertEqual((batch["people"], batch["recordings"]), (1, 0))
        self.assertIsNone(batch["problem"])
        self.assertFalse(batch["are_people_missing"])
        self.assertGreater(batch["dollars"], 0)
        self.assertEqual(self.recognizer.desk.lent, set())
        self.assertEqual(self.runner.phase, Phase.ASLEEP)

        # that's done, so nothing wakes the GPU again
        count = len(self.modal.requests)
        self.do_batch()
        self.assertEqual(len(self.modal.requests), count)

    def test_gives_back_who_is_done(self) -> None:
        counts = []

        def describe(header: dict[str, Any]) -> dict[str, Any]:
            counts.append(self.recognizer.describe(self.config)["lent"])
            return self.tell(self.face, self.clothes)

        self.modal.describe = describe

        for i in range(6):
            self.come(f"visit{i}", 100 * i)

        with patch.object(runner, "PARALLEL_PACKAGES", 1):
            self.do_batch()

        # the others can still be described by a device
        self.assertEqual(counts, [1] * 6)

    def test_says_nothing_about_who_where_and_when(self) -> None:
        self.come("visit", 100)
        self.do_batch()
        (header,) = self.modal.people
        text = json.dumps(header)

        for secret in ("front", "visit", "Anna", str(int(self.now))[:6]):
            self.assertNotIn(secret, text)

    def test_recordings_come_first_but_leave_some_time(self) -> None:
        for i in range(40):
            # too far apart to belong together
            self.record(f"r{i}", 5000 + 1000 * i)

        for i in range(5):
            self.come(f"visit{i}", 100 * i)

        def find(i: int) -> list[list[float]]:
            self.assertEqual(self.modal.people, [])
            self.spend(0.002)
            return []

        self.modal.find = find

        with patch.object(runner, "PARALLEL_PACKAGES", 1):
            batch = self.do_batch()

        self.assertGreater(batch["recordings"], 0)
        self.assertLess(batch["recordings"], 40)
        self.assertEqual(batch["people"], 5)

    def test_describes_those_who_were_just_found(self) -> None:
        self.record("a", 3000)
        self.modal.find = lambda i: [
            [NUMBERS[d.label], d.score, *d.box] for d in walk(i, 0)
        ]
        batch = self.do_batch()
        self.assertEqual((batch["found"], batch["people"]), (1, 1))
        self.assertEqual(sorted(self.names().values()), ["Anna", "Anna"])

    def test_pictures_that_the_program_can_not_stand(self) -> None:
        for i in range(4):
            self.come(f"visit{i}", 100 * i)

        requests = []

        def describe(header: dict[str, Any]) -> dict[str, Any]:
            requests.append(header)

            # it's always the second one, and then that one alone
            if len(requests) == 2 or len(requests) > 4:
                raise ValueError("What's that?")

            return self.tell(self.face, self.clothes)

        self.modal.describe = describe

        with patch.object(runner, "PARALLEL_PACKAGES", 1), patch("builtins.print"):
            batch = self.do_batch()
            self.assertEqual((batch["people"], batch["problem"]), (3, None))
            self.assertFalse(batch["are_people_missing"])
            self.assertNotIn("visit2", self.names())

            for _ in range(5):
                self.do_batch()

        # nobody wakes the GPU for them any more
        self.assertEqual(len(requests), 4 + store.MAX_TRIES - 1)

    def test_program_that_describes_nobody(self) -> None:
        self.record("a", 3000)

        for i in range(8):
            self.come(f"visit{i}", 100 * i)

        def describe(header: dict[str, Any]) -> dict[str, Any]:
            raise RuntimeError("There's no memory left")

        self.modal.describe = describe

        with (
            self.assertLogs(runner.logger, "WARNING") as logs,
            patch("builtins.print"),
        ):
            batch = self.do_batch()

        self.assertIn("can't take care of people", logs.output[0])
        self.assertTrue(batch["are_people_missing"])
        # it's still good for something
        self.assertEqual((batch["recordings"], batch["problem"]), (1, None))
        self.assertIsNone(self.get_account()["problem"])
        self.assertLess(len(self.modal.people), 8)
        self.assertEqual(self.recognizer.desk.lent, set())

        # for now, nothing wakes the GPU for them
        count = len(self.modal.requests)
        self.do_batch()
        self.assertEqual(len(self.modal.requests), count)
        self.modal.describe = lambda header: self.tell(self.face, self.clothes)
        self.runner.errands[0].paused_until -= runner.ERRAND_REST
        self.assertGreater(self.do_batch()["people"], 4)

    def test_lets_somebody_watch(self) -> None:
        for i in range(8):
            self.come(f"visit{i}", 100 * i)

        def describe(header: dict[str, Any]) -> dict[str, Any]:
            self.runner.note_watching()
            return self.tell(self.face, self.clothes)

        self.modal.describe = describe
        self.assertLess(self.do_batch()["people"], 8)
        self.assertEqual(self.recognizer.desk.lent, set())

    def test_works_without_the_second_look(self) -> None:
        self.config = self.configure(others={"second_look": {"enabled": False}})
        self.come("visit", 100)
        self.assertIsNotNone(self.runner.describe()["next_batch"])
        self.assertTrue(self.runner.request_batch())
        self.tick()
        self.assertEqual(self.names()["visit"], "Anna")

    def test_is_off(self) -> None:
        self.come("visit", 100)
        self.config = self.configure(recordings=False)
        self.assertEqual(self.do_batch(), {})
        self.config = self.configure(others={"people": {"enabled": False}})
        self.assertEqual(self.do_batch(), {})
        self.config = self.configure(others={"local_mode": True})
        self.assertEqual(self.do_batch(), {})
        self.assertEqual(self.modal.requests, [])


class TestPlates(ModalTest):
    """Cars come by while nobody watches."""

    film = PlatesTest.film

    def setUp(self) -> None:
        super().setUp()
        self.start = self.now - 2000

        for module in (runner, plate_recognizer):
            patcher = patch.object(module, "get_plate_models", lambda: PLATE_MODELS)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.modal.read = lambda header: self.tell("AB12CDE")
        self.set_up()
        self.tick()
        self.assertEqual(self.modal.requests, [])

    def configure(
        self, accounts: Any = (ACCOUNT,), others: Any = None, **options: Any
    ) -> FrigateConfig:
        self.now = NOON
        return self.make_config(
            modal={"enabled": True, "accounts": list(accounts), **options},
            **{
                "second_look": {"enabled": False},
                "plates": {"enabled": True},
                **(others or {}),
            },
        )

    def come(self, id: str, after: float = 0, **fields: Any) -> None:
        """A car comes closer, which was recorded."""
        PlatesTest.come(self, id, after, **fields)
        self.film(f"film of {id}", self.start + after - 1)

    def tell(
        self, text: str, picture: bytes | None = b"\xff\xd8\xff"
    ) -> dict[str, Any]:
        """Tell like the program what several pictures say."""
        shares = (look(text).shares * 255).round().astype(np.uint8).tobytes()
        return {
            "looks": [
                {"shares": base64.b64encode(shares).decode(), "width": 90.0},
            ]
            * 4,
            "picture": picture and base64.b64encode(picture).decode(),
        }

    def plates(self) -> dict[str, str]:
        return {
            row.id: row.data[plate_recognizer.FIELD]
            for row in Event.select(Event.id, Event.data)
            if (row.data or {}).get(plate_recognizer.FIELD)
        }

    def do_batch(self) -> dict[str, Any]:
        """Let the next one be due, and tell how it went."""
        self.runner.state.next_batch = 1
        self.tick()
        batches = self.runner.describe()["batches"]
        return batches[0] if batches else {}

    def test_reads_plates(self) -> None:
        self.come("car")
        batch = self.do_batch()
        self.assertEqual(self.plates(), {"car": "AB12CDE"})
        self.assertEqual(
            (batch["plates"], batch["people"], batch["recordings"]), (1, 0, 0)
        )
        self.assertIsNone(batch["problem"])
        self.assertFalse(batch["are_plates_missing"])
        self.assertGreater(batch["dollars"], 0)
        self.assertEqual(
            [changed.plate for changed in self.announced_plates], ["AB12CDE"]
        )
        self.assertEqual(self.plate_recognizer.desk.lent, set())

        # that's done, so nothing wakes the GPU again
        count = len(self.modal.requests)
        self.do_batch()
        self.assertEqual(len(self.modal.requests), count)

    def test_says_nothing_about_who_where_and_when(self) -> None:
        self.come("car")
        self.do_batch()
        (header,) = self.modal.plates
        text = json.dumps(header)

        for secret in ("front", "car", str(int(self.now))[:6]):
            self.assertNotIn(secret, text)

    def test_what_can_not_be_decoded(self) -> None:
        self.come("car")
        self.modal.read = lambda header: None
        self.assertEqual(self.do_batch()["plates"], 1)
        self.assertEqual(self.plates(), {})

        for _ in range(5):
            self.do_batch()

        # it isn't tried forever
        self.assertEqual(len(self.modal.plates), plate_store.MAX_TRIES)

    def test_program_that_reads_nothing(self) -> None:
        for i in range(5):
            self.come(f"car{i}", 100 * i)

        def read(header: dict[str, Any]) -> dict[str, Any]:
            raise RuntimeError("There's no memory left")

        self.modal.read = read

        with (
            self.assertLogs(runner.logger, "WARNING") as logs,
            patch("builtins.print"),
        ):
            batch = self.do_batch()

        self.assertIn("can't take care of plates", logs.output[0])
        self.assertTrue(batch["are_plates_missing"])
        self.assertFalse(batch["are_people_missing"])
        self.assertIsNone(self.get_account()["problem"])
        self.assertEqual(self.plate_recognizer.desk.lent, set())

        count = len(self.modal.requests)
        self.do_batch()
        self.assertEqual(len(self.modal.requests), count)

    def test_answers_that_make_no_sense(self) -> None:
        self.come("car")
        self.modal.read = lambda header: self.tell("AB12CDE", b"no picture")
        batch = self.do_batch()
        self.assertEqual((batch["plates"], batch["problem"]), (0, None))
        self.assertEqual(self.plates(), {})

    def test_people_leave_some_time(self) -> None:
        self.config = self.configure(others={"people": {"enabled": True}})

        for i in range(40):
            id = f"visit{i}"
            PeopleTest.come(self, id, 100 + 20 * i)
            self.photograph(id)

        for i in range(3):
            self.come(f"car{i}", -3000 - 100 * i)

        def describe(header: dict[str, Any]) -> dict[str, Any]:
            self.assertEqual(self.modal.plates, [])
            self.spend(0.01)
            return {}

        self.modal.describe = describe

        with patch.object(runner, "PARALLEL_PACKAGES", 1):
            batch = self.do_batch()

        self.assertGreater(batch["people"], 0)
        self.assertLess(batch["people"], 40)
        self.assertEqual(batch["plates"], 3)

    def test_is_off(self) -> None:
        self.come("car")
        self.config = self.configure(recordings=False)
        self.assertEqual(self.do_batch(), {})
        self.config = self.configure(others={"plates": {"enabled": False}})
        self.assertEqual(self.do_batch(), {})
        self.config = self.configure(others={"local_mode": True})
        self.assertEqual(self.do_batch(), {})
        self.assertEqual(self.modal.requests, [])


class TestPackages(ModalTest):
    """People come by while nobody watches, and leave something."""

    film = PackagesTest.film
    film_everything = PackagesTest.film_everything
    come = PackagesTest.come
    do_batch = TestPlates.do_batch

    def setUp(self) -> None:
        super().setUp()
        self.start = self.now - 2000

        for module in (runner, package_recognizer):
            patcher = patch.object(module, "get_picture_model", lambda: PICTURE_MODEL)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.modal.compare = lambda header: [
            {"box": [0.4, 0.6, 0.5, 0.75], "before": 0.1, "after": 0.95}
        ]
        self.set_up()
        self.tick()

    def configure(
        self, accounts: Any = (ACCOUNT,), others: Any = None, **options: Any
    ) -> FrigateConfig:
        self.now = NOON
        return self.make_config(
            modal={"enabled": True, "accounts": list(accounts), **options},
            **{
                "second_look": {"enabled": False},
                "packages": {"enabled": True},
                **(others or {}),
            },
        )

    def found(self) -> list[str]:
        query = Event.select(Event.label).where(Event.label.startswith("package"))
        return [event.label for event in query]

    def test_finds_packages(self) -> None:
        self.come("sam")
        self.film_everything()
        batch = self.do_batch()
        self.assertEqual(self.found(), ["package_left"])
        self.assertEqual(len(self.announced_packages), 1)
        self.assertEqual((batch["packages"], batch["people"]), (1, 0))
        self.assertFalse(batch["are_packages_missing"])
        self.assertEqual(self.package_recognizer.lent, {})
        self.assertEqual(self.package_recognizer.desk.lent, set())
        (header,) = self.modal.visits
        text = json.dumps(header)

        for secret in ("front", "sam", str(int(self.now))[:6]):
            self.assertNotIn(secret, text)

        # that's done, so nothing wakes the GPU again
        count = len(self.modal.requests)
        self.do_batch()
        self.assertEqual(len(self.modal.requests), count)

    def test_what_can_not_be_decoded(self) -> None:
        self.come("sam")
        self.film_everything()
        self.modal.compare = lambda header: None

        for _ in range(5):
            self.do_batch()

        self.assertEqual(self.found(), [])
        # it isn't tried forever
        self.assertEqual(len(self.modal.visits), package_worklist.MAX_TRIES)

    def test_program_that_finds_nothing_at_all(self) -> None:
        self.film_everything()

        for i in range(5):
            self.come(f"sam{i}", i)

        def compare(header: dict[str, Any]) -> list[Any]:
            raise RuntimeError("There's no memory left")

        self.modal.compare = compare

        with self.assertLogs(runner.logger, "WARNING"), patch("builtins.print"):
            batch = self.do_batch()

        self.assertTrue(batch["are_packages_missing"])
        self.assertFalse(batch["are_plates_missing"])
        self.assertEqual(self.package_recognizer.desk.lent, set())

    def test_is_off(self) -> None:
        self.come("sam")
        self.film_everything()
        self.config = self.configure(recordings=False)
        self.assertEqual(self.do_batch(), {})
        self.config = self.configure(others={"packages": {"enabled": False}})
        self.assertEqual(self.do_batch(), {})
        self.config = self.configure(others={"local_mode": True})
        self.assertEqual(self.do_batch(), {})


class TestPictures(ModalTest):
    """Something comes by while nobody watches, and somebody searches for it later."""

    come = PictureSearchTest.come
    do_batch = TestPlates.do_batch

    def setUp(self) -> None:
        super().setUp()
        self.enterContext(self.db.bind_ctx([KnownWords, PictureMeaning]))
        self.db.create_tables([KnownWords, PictureMeaning])
        self.start = self.now - 2000

        for module in (runner, picture_describer):
            patcher = patch.object(module, "get_picture_model", lambda: PICTURE_MODEL)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.modal.describe_pictures = lambda header: [
            pack(numbers(red=1)) for _ in header["pictures"]
        ]
        self.set_up()
        self.tick()

    def configure(
        self, accounts: Any = (ACCOUNT,), others: Any = None, **options: Any
    ) -> FrigateConfig:
        self.now = NOON
        return self.make_config(
            modal={"enabled": True, "accounts": list(accounts), **options},
            **{
                "second_look": {"enabled": False},
                "picture_search": {"enabled": True},
                **(others or {}),
            },
        )

    def known(self) -> dict[str, bytes | None]:
        return {
            meaning.event: meaning.numbers and bytes(meaning.numbers)
            for meaning in PictureMeaning.select()
        }

    def test_describes_pictures(self) -> None:
        ids = [f"car{number}" for number in range(40)]

        for number, id in enumerate(ids):
            self.come(id, number, b"webp%d" % number, label="car")

        batch = self.do_batch()
        self.assertEqual(self.known(), dict.fromkeys(ids, numbers(red=1)))
        self.assertEqual((batch["thumbnails"], batch["plates"]), (40, 0))
        self.assertIsNone(batch["problem"])
        self.assertFalse(batch["are_thumbnails_missing"])
        self.assertEqual(self.picture_describer.desk.lent, set())
        # many at once
        sizes = sorted(len(album["pictures"]) for album in self.modal.albums)
        self.assertEqual(sizes, [8, 32])
        text = json.dumps(self.modal.albums)

        for secret in ("front", "car", str(int(self.now))[:6]):
            self.assertNotIn(secret, text)

        # that's done, so nothing wakes the GPU again
        count = len(self.modal.requests)
        self.do_batch()
        self.assertEqual(len(self.modal.requests), count)

    def test_what_can_not_be_opened(self) -> None:
        self.come("car")
        self.come("van", 5)
        self.modal.describe_pictures = lambda header: [None, pack(numbers(red=1))]
        self.assertEqual(self.do_batch()["thumbnails"], 2)
        # the latest is the first one
        self.assertEqual(self.known(), {"van": None, "car": numbers(red=1)})

    def test_answers_that_make_no_sense(self) -> None:
        for answer in ([], ["AAAA"], ["not base64"], [pack(numbers(red=1))] * 2):
            with self.subTest(answer):
                PictureMeaning.delete().execute()
                self.runner.errands[-1].paused_until = 0
                self.come("car")
                self.modal.describe_pictures = lambda header: answer
                self.do_batch()
                self.assertEqual(self.known(), {"car": None})
                Event.delete().execute()

    def test_program_that_finds_nothing_at_all(self) -> None:
        for number in range(200):
            self.come(f"car{number}", number)

        def describe(header: dict[str, Any]) -> list[Any]:
            raise RuntimeError("There's no memory left")

        self.modal.describe_pictures = describe

        with self.assertLogs(runner.logger, "WARNING"), patch("builtins.print"):
            batch = self.do_batch()

        self.assertTrue(batch["are_thumbnails_missing"])
        self.assertEqual(self.picture_describer.desk.lent, set())

    def test_is_off(self) -> None:
        self.come("car")
        self.config = self.configure(recordings=False)
        self.assertEqual(self.do_batch(), {})
        self.config = self.configure(others={"picture_search": {"enabled": False}})
        self.assertEqual(self.do_batch(), {})
        self.config = self.configure(others={"local_mode": True})
        self.assertEqual(self.do_batch(), {})


class TestLibrary(ModalTest):
    """Models from the library, on their way to the GPU and from there."""

    def setUp(self) -> None:
        super().setUp()
        self.place = Path(self.directory, "fire")
        self.place.mkdir()
        self.results = Path(self.directory, "results")
        self.results.mkdir()
        (self.place / "model.onnx").write_text("a model")
        (self.place / "model.json").write_text("{}")

    def files(self) -> list[str]:
        return [
            note[1][1]
            for note in read_notes(self.notes)
            if note[0] == "add_local_file" and "/library/" in note[1][1]
        ]

    def convert(self, may_go_on: Callable[[], bool] = lambda: True) -> None:
        self.runner.convert(self.place, self.results, may_go_on)

    def test_models_go_along(self) -> None:
        self.set_up()
        self.assertEqual(self.files(), [])
        self.assertFalse(self.runner._lacks_models("main"))
        self.runner.find_library = lambda: {"fire@1": self.place}
        self.assertTrue(self.runner._lacks_models("main"))
        self.runner._renew(self.config.modal.accounts[0], self.config)
        self.wait_for(lambda: self.runner.setups["main"].finished_at)
        self.assertEqual(
            self.files(),
            [f"/models/library/fire@1.{ending}" for ending in ("onnx", "json")],
        )
        self.assertFalse(self.runner._lacks_models("main"))
        # one that nobody needs anymore isn't in the way
        self.runner.find_library = dict
        self.assertFalse(self.runner._lacks_models("main"))

    def test_converts(self) -> None:
        self.assertEqual(self.runner.find_trouble(), Trouble.NO_CONVERTER)
        self.set_up()
        self.assertIsNone(self.runner.find_trouble())
        spent = self.get_account()["spent"]
        self.convert()
        self.assertEqual((self.results / "model.onnx").read_text(), "a model")
        names = [note[0] for note in read_notes(self.notes)]
        self.assertEqual(
            names[names.index("run") :],
            ["run", "sandbox", "upload", "upload", "exec", "download"]
            + ["terminate", "end"],
        )
        self.assertAlmostEqual(self.get_account()["spent"] - spent, CONVERT_COSTS)

    def test_tells_why_it_can_not_convert(self) -> None:
        reason = "It's not a model\nthat finds objects"
        self.set_up()

        with (
            patch.dict(os.environ, {"FAKE_MODAL_CONVERSION": reason}),
            self.assertRaises(JobError) as caught,
        ):
            self.convert()

        self.assertEqual(caught.exception.trouble, Trouble.CONVERSION)
        self.assertEqual(caught.exception.detail, reason)

    def test_stops_converting(self) -> None:
        self.set_up()
        start = time.monotonic()

        with (
            patch.dict(os.environ, {"FAKE_MODAL_DELAY": "60"}),
            self.assertRaises(JobError),
        ):
            self.convert(lambda: time.monotonic() - start < 1)

        self.assertLess(time.monotonic() - start, 20)

    def test_who_can_convert(self) -> None:
        self.set_up()
        self.spend(30)
        self.assertEqual(self.runner.find_trouble(), Trouble.NO_MONEY)

        with self.assertRaises(JobError):
            self.convert()

        self.config = self.configure(())
        self.assertEqual(self.runner.find_trouble(), Trouble.NO_CONVERTER)
        self.config = self.configure()
        self.config.local_mode = True
        self.assertEqual(self.runner.find_trouble(), Trouble.NO_CONVERTER)


class TestLive(ModalTest):
    def setUp(self) -> None:
        super().setUp()
        address = f"ipc://{os.path.join(tempfile.mkdtemp(dir=self.directory), 'l')}"

        for module, name, value in (
            (looks, "HUB_SOCKET", address),
            (looks, "MAX_WAIT", 5.0),
            (looks, "MAX_FAR_WAIT", 5.0),
            (looks, "MAX_CREDIT", 5.0),
            (looks, "MAX_FAR_CREDIT", 5.0),
            (looks, "WAIT_SHARE", 1000.0),
            (looks, "FAR_WAIT_SHARE", 1000.0),
        ):
            patcher = patch.object(module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.loop = asyncio.new_event_loop()
        thread = threading.Thread(target=self.loop.run_forever)
        thread.start()
        task = asyncio.run_coroutine_threadsafe(self.hub.run(), self.loop)

        def stop() -> None:
            self.runner._let_go()
            task.cancel()
            self.loop.call_soon_threadsafe(self.loop.call_later, 0.05, self.loop.stop)
            thread.join()
            self.loop.close()

        self.addCleanup(stop)
        self.wait_for(lambda: self.hub.loop)
        self.camera = DeviceLooks("yard", PixelFormatEnum.bgr, {"gpu": {"person"}})
        self.addCleanup(self.camera.close)
        self.camera.set_labels({"person"})
        self.wait_for(lambda: self.hub.cameras)
        self.set_up()
        self.modal.objects = [[NUMBERS["person"], 0.9, 0.1, 0.2, 0.3, 0.8]]
        self.picture = np.full((1, 320, 320, 3), 90, np.uint8)

    def look(self) -> Any:
        self.camera.take_reports()
        self.camera.unchecked_looks = 0
        ((_, found),) = self.camera.look([self.picture], 0.4)
        return found

    def wake_up(self) -> None:
        self.runner.note_watching()
        self.tick()
        self.wait_for(lambda: self.hub.devices)
        self.wait_for(
            lambda: self.camera.take_reports() or self.camera.state == LookState.ready
        )

    def test_takes_over_when_it_is_awake(self) -> None:
        self.assertIsNone(self.look())
        self.wake_up()
        self.assertEqual(self.runner.describe()["phase"], Phase.AWAKE)
        self.assertTrue(self.camera.is_far)
        self.assertEqual(self.look(), [("person", 0.9, (0.2, 0.1, 0.8, 0.3))])
        (device,) = self.hub.describe()
        self.assertTrue(device["is_rented"])
        self.assertEqual((device["vendor"], device["status"]), ("T4", "ready"))
        self.assertEqual(self.runner.describe()["live"]["answers"], 1)

    def test_runs_models_from_the_library(self) -> None:
        fire = LibraryModel("fire", "1", 0.4, {3: "fire"})
        self.hub.get_library = lambda camera: [fire]
        self.runner.find_library = lambda: {fire.key: Path(self.directory)}

        for name in ("model.onnx", "model.json"):
            Path(self.directory, name).touch()

        self.set_up()
        self.modal.shelf.look.return_value = None
        self.wake_up()
        self.wait_for(
            lambda: self.camera.take_reports() or self.camera.library == ["fire"]
        )

        def ask() -> Any:
            self.camera.library_answers.clear()
            jpeg = cv2.imencode(".jpg", self.picture[0])[1].tobytes()
            self.assertTrue(self.camera.ask_library("fire", 5, 2.0, jpeg))
            self.wait_for(
                lambda: self.camera.take_reports() or self.camera.library_answers
            )
            return self.camera.library_answers[0]

        # it's still loading
        self.assertEqual(ask(), ("fire", 5, None))
        self.modal.shelf.look.return_value = [[3, 0.9, 0.1, 0.2, 0.3, 0.4]]
        self.assertEqual(ask(), ("fire", 5, [["fire", 0.9, [0.1, 0.2, 0.3, 0.4]]]))
        self.assertEqual(self.modal.shelf.look.call_args.args[0], "fire@1")

        # a model that fails doesn't keep the GPU from doing the rest
        self.modal.shelf.look.side_effect = RuntimeError("Too large")
        self.assertEqual(ask(), ("fire", 5, None))
        self.wait_for(lambda: self.camera.take_reports() or not self.camera.library)
        self.assertEqual(self.look(), [("person", 0.9, (0.2, 0.1, 0.8, 0.3))])

        # goes on with another version of the program as soon as there is one
        self.runner.find_library = lambda: {"smoke@1": Path(self.directory)}
        self.tick()
        self.wait_for(lambda: self.runner.setups["main"].finished_at)
        self.tick()
        self.assertEqual(self.runner.state.services["main"].library, ["smoke@1"])

    def test_is_asked_before_the_devices_of_viewers(self) -> None:
        self.wake_up()
        (rented,) = self.hub.devices.values()
        browser = self.add_browser()
        camera = self.hub.cameras["yard"]
        self.assertIs(self.hub._choose(camera, 1), rented)
        # but they are there as soon as it isn't
        rented.is_asleep = True
        self.assertIs(self.hub._choose(camera, 1), browser)

    def add_browser(self) -> Device:
        browser = Device(99, "me", Hello(type="hello", kind="gpu"))
        browser.answer_times.extend([0.01] * 5)
        self.hub.devices[99] = browser
        self.addCleanup(self.hub.devices.pop, 99, None)
        return browser

    def test_devices_can_go_first(self) -> None:
        self.wake_up()
        (rented,) = self.hub.devices.values()
        browser = self.add_browser()
        camera = self.hub.cameras["yard"]
        self.order.sort()
        self.assertEqual(self.order, ["device", "modal", "server"])
        self.assertIs(self.hub._choose(camera, 1), browser)
        browser.rests_until = time.monotonic() + 60
        self.assertIs(self.hub._choose(camera, 1), rented)

    def test_sleeps_as_long_as_devices_can_do_it(self) -> None:
        self.order.sort()
        browser = self.add_browser()
        self.runner.note_watching()

        with (
            patch.object(runner, "NEED_AFTER", 0.05),
            patch.object(runner, "NEED_FOR", 0.05),
        ):
            for _ in range(3):
                self.tick()
                time.sleep(0.03)

            self.assertEqual(self.modal.requests, [])

            # it's too slow, but may recover
            browser.rests_until = time.monotonic() + 60
            self.tick()
            self.assertEqual(self.modal.requests, [])
            time.sleep(0.06)
            self.tick()
            self.wait_for(lambda: len(self.hub.devices) == 2)
            self.assertEqual(self.runner.describe()["phase"], Phase.AWAKE)

            # and it does, but not at once
            browser.rests_until = 0
            self.runner.device.looks._timestamps.clear()
            self.tick()
            self.assertEqual(len(self.hub.devices), 2)
            time.sleep(0.06)
            self.tick()
            self.wait_for(lambda: len(self.hub.devices) == 1)

    def test_is_not_needed_after_the_server(self) -> None:
        self.order.sort(reverse=True)
        self.runner.note_watching()
        self.tick()
        self.assertEqual(self.modal.requests, [])

        # unless that doesn't detect
        self.hub.is_alone = True
        self.wake_up()

    def try_out(self) -> dict[str, Any]:
        self.runner.try_out()
        self.assertEqual(self.runner.trial.state, "waiting")
        self.tick()
        return asdict(self.runner.trial)

    def test_looks_at_the_test_picture(self) -> None:
        trial = self.try_out()
        self.assertEqual((trial["state"], trial["problem"]), ("done", None))
        self.assertEqual(trial["found"], [("person", 0.9, (0.1, 0.2, 0.3, 0.8))])
        self.assertGreater(trial["took"], 0)
        # nobody watches, so it may sleep again
        self.assertEqual(self.runner.describe()["phase"], Phase.ASLEEP)
        self.assertGreater(self.get_account()["spent"], PUBLISH_COSTS)

    def test_tells_why_it_can_not_look_at_the_test_picture(self) -> None:
        self.modal.start_after = 0
        self.modal.failures = [500] * 10

        with self.assertLogs(runner.logger, "WARNING"):
            self.assertEqual(self.try_out()["problem"], "failed")

        self.spend(30)
        self.assertEqual(self.try_out()["problem"], "money")
        self.config = self.configure([OTHER])
        self.assertEqual(self.try_out()["problem"], "off")
        self.config.local_mode = True
        self.assertEqual(self.try_out()["problem"], "blocked")

    def test_sleeps_unless_somebody_watches_something(self) -> None:
        self.tick()
        self.looks_per_second = 0
        self.runner.note_watching()
        self.tick()
        self.assertEqual(self.modal.requests, [])
        self.looks_per_second = 5
        self.config = self.configure(live=False)
        self.tick()
        self.assertEqual(self.modal.requests, [])

    def test_helps_when_nobody_watches(self) -> None:
        self.config = self.configure(live=False, unwatched=True)
        self.looks_per_second = 0
        self.tick()
        self.assertEqual(self.modal.requests, [])

        self.looks_per_second = 5
        self.tick()
        self.wait_for(lambda: self.hub.devices)
        self.wait_for(
            lambda: self.camera.take_reports() or self.camera.state == LookState.ready
        )
        self.assertEqual(self.look(), [("person", 0.9, (0.2, 0.1, 0.8, 0.3))])
        self.tick()
        self.assertTrue(self.hub.devices)

        # half of the day is over, and so is half of its share
        self.spend(0.47)
        self.tick()
        self.wait_for(lambda: not self.hub.devices)
        count = len(self.modal.requests)
        self.tick()
        self.assertEqual(len(self.modal.requests), count)
        self.assertTrue(self.runner.describe()["is_saving"])
        self.looks_per_second = 0
        self.tick()
        self.assertFalse(self.runner.describe()["is_saving"])
        self.looks_per_second = 5

        # the rest is for whoever watches
        self.config = self.configure(unwatched=True)
        self.wake_up()
        self.assertFalse(self.runner.describe()["is_saving"])

    def test_lets_go_when_nobody_watches(self) -> None:
        self.wake_up()
        self.tick()
        self.assertTrue(self.hub.devices)
        self.runner.watched_until = 0
        self.tick()
        self.wait_for(lambda: not self.hub.devices)
        self.assertEqual(self.runner.describe()["phase"], Phase.ASLEEP)
        self.wait_for(
            lambda: self.camera.take_reports() or self.camera.state == LookState.none
        )
        self.assertIsNone(self.look())

    def test_lets_go_when_nothing_moves(self) -> None:
        self.wake_up()
        self.looks_per_second = 0
        self.offset += IDLE_TIME + SLACK + START_TIME + 5
        self.tick()
        self.wait_for(lambda: not self.hub.devices)

    def test_gpu_that_is_taken_away(self) -> None:
        self.wake_up()
        self.modal.fall_asleep()
        self.modal.start_after = 1
        self.assertIsNone(self.look())
        # it's woken up again without a pause
        self.tick()
        self.wait_for(lambda: any(d.is_free for d in self.hub.devices.values()))
        self.assertIsNone(self.runner.describe()["problem"])

    def test_gives_up_on_a_broken_program(self) -> None:
        self.wake_up()
        self.modal.failures = [500] * 20

        for _ in range(5):
            self.assertIsNone(self.look())

        self.tick(Problem.FAILED)
        self.wait_for(lambda: not self.hub.devices)
        self.assertEqual(self.runner.describe()["problem"], Problem.FAILED)

    def test_no_money_no_request(self) -> None:
        self.wake_up()
        self.spend(30)
        count = len(self.modal.requests)
        self.assertIsNone(self.look())
        self.tick()
        self.assertEqual(len(self.modal.requests), count)
        self.wait_for(lambda: not self.hub.devices)

    def test_local_mode_stops_it_at_once(self) -> None:
        self.wake_up()
        self.config.local_mode = True
        count = len(self.modal.requests)
        # even before the runner notices
        self.assertIsNone(self.look())
        self.assertEqual(len(self.modal.requests), count)
        self.tick()
        self.wait_for(lambda: not self.hub.devices)

    def test_connection_that_was_closed(self) -> None:
        self.wake_up()
        # Modal does that after a while, without a word
        self.modal.is_rude = True
        self.assertIsNotNone(self.look())
        self.assertIsNotNone(self.look())
        self.assertEqual(self.runner.device.failures, 0)

    def test_pictures_are_nothing_but_pictures(self) -> None:
        bodies = []
        look = self.modal.look_at_picture
        self.wake_up()

        with patch(
            "frigate.test.fake_modal.program.look_at_picture",
            lambda d, body, score: bodies.append(body) or look(d, body, score),
        ):
            self.look()

        (body,) = bodies
        self.assertEqual(
            cv2.imdecode(np.frombuffer(body, np.uint8), 1).shape, (320, 320, 3)
        )
        self.assertNotIn(b"yard", body)


class TestBackground(ModalTest):
    def test_works_by_itself(self) -> None:
        self.record("a", 1000)
        self.set_up()
        self.runner.start()
        self.assertTrue(self.runner.request_batch())
        self.wait_for(lambda: self.runner.describe()["batches"])
        self.runner.close()

    def test_survives_whatever_happens(self) -> None:
        self.set_up()

        with (
            patch.object(self.runner, "_tick", side_effect=ValueError),
            self.assertLogs(runner.logger, "ERROR"),
        ):
            self.runner.start()
            self.wait_for(lambda: self.runner.live_problem)

        self.assertEqual(self.runner.live_problem, Problem.FAILED)
        self.runner.close()


class TestHttpModal(ModalTest):
    def setUp(self) -> None:
        super().setUp()
        self.app = self.create_app()
        self.app.frigate_config = self.config
        self.app.modal = self.runner
        # the app would start it, and it would work in between
        self.enterContext(patch.object(self.runner, "start"))

    def test_api(self) -> None:
        with AuthTestClient(self.app) as client:
            state = client.get("/modal").json()
            self.assertTrue(state["enabled"])
            self.assertEqual(state["accounts"][0]["name"], "main")
            self.assertEqual(client.post("/modal/batch").status_code, 409)
            self.assertEqual(
                client.post("/modal/accounts/other/publish").status_code, 409
            )
            self.assertEqual(
                client.post("/modal/accounts/main/publish").status_code, 200
            )
            self.wait_for(lambda: self.runner.setups["main"].finished_at)
            self.assertEqual(client.post("/modal/batch").status_code, 200)
            self.assertEqual(
                client.delete("/modal/accounts/main/publish").status_code, 200
            )
            self.wait_for(lambda: self.runner.setups["main"].finished_at)

    def test_viewers_may_only_tell_that_they_watch(self) -> None:
        with AuthTestClient(self.app) as client:
            viewer = {"remote-user": "viewer", "remote-role": "viewer"}
            self.assertFalse(self.runner.is_watched)
            response = client.post("/modal/watching", headers=viewer)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(self.runner.is_watched)

            for method, path in (
                ("GET", "/modal"),
                ("POST", "/modal/batch"),
                ("POST", "/modal/accounts/main/publish"),
                ("DELETE", "/modal/accounts/main/publish"),
            ):
                response = client.request(method, path, headers=viewer)
                self.assertEqual(response.status_code, 403, path)

    def test_config_hides_the_logins(self) -> None:
        with AuthTestClient(self.app) as client:
            response = client.get("/config")
            self.assertNotIn("made-up", response.text)
            (account,) = response.json()["modal"]["accounts"]
            self.assertEqual(account["token_id"], REDACTED_CREDENTIAL_SENTINEL)
            viewer = {"remote-user": "viewer", "remote-role": "viewer"}
            config = client.get("/config", headers=viewer).json()
            self.assertNotIn("accounts", config["modal"])

    def test_saving_keeps_hidden_logins(self) -> None:
        from frigate.api.app import _restore_modal_logins

        hidden = REDACTED_CREDENTIAL_SENTINEL
        saved = {
            "modal": {
                "accounts": [
                    {"token_id": "a", "token_secret": "{FRIGATE_S}"},
                    {"name": "x", "token_id": "b", "token_secret": "t"},
                ]
            }
        }
        update = {
            "modal": {
                "accounts": [
                    {"name": "x", "token_id": hidden, "token_secret": "new"},
                    {"name": "account-1", "token_id": hidden, "token_secret": hidden},
                    {"name": "y", "token_id": hidden},
                ]
            }
        }
        _restore_modal_logins(update, saved)
        self.assertEqual(
            update["modal"]["accounts"],
            [
                {"name": "x", "token_id": "b", "token_secret": "new"},
                {"name": "account-1", "token_id": "a", "token_secret": "{FRIGATE_S}"},
                # there's nothing to restore, so this gets refused
                {"name": "y", "token_id": hidden},
            ],
        )


class TestConfig(ModalTest):
    def test_names_the_accounts(self) -> None:
        config = self.configure([{}, {"name": "account-1"}, {}])
        self.assertEqual(
            [account.name for account in config.modal.accounts],
            ["account-2", "account-1", "account-3"],
        )

        with self.assertRaisesRegex(ValueError, "different name"):
            self.configure([ACCOUNT, ACCOUNT])

    def test_is_off_at_first(self) -> None:
        config = self.make_config()
        self.assertFalse(config.modal.enabled)
        self.assertEqual(self.second_look.lent, set())
