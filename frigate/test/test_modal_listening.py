"""Tests for the small machine at Modal that listens to recordings."""

import json
import os
import time
from pathlib import Path
from threading import Timer
from typing import Any
from unittest.mock import patch

import numpy as np

from frigate.config import FrigateConfig
from frigate.modal_gpu import listening, publish, runner
from frigate.modal_gpu.budget import (
    DAY,
    LISTENER_CORES,
    LISTENER_IDLE_TIME,
    LISTENER_PRICE,
    MAX_DAY,
    PUBLISH_COSTS,
    RESERVE,
    SHARE_FOR_SOUNDS,
    SLACK,
    Meter,
)
from frigate.modal_gpu.listening import MAX_SLEEP, MIN_SLEEP, TIMEOUT, ModalListener
from frigate.modal_gpu.runner import Phase, Problem
from frigate.models import Recordings
from frigate.second_look.on_kaggle import read_header
from frigate.sounds import recognizer
from frigate.sounds.keeper import HeardSound
from frigate.sounds.recognizer import SoundRecognizer
from frigate.test.fake_modal import FakeListener, read_notes
from frigate.test.http_api.base_http_test import AuthTestClient
from frigate.test.sounds import make_noise, write_recording
from frigate.test.test_modal import ACCOUNT, NOON, OTHER, ModalTest

# the number of a class of the model, and what it is here
BARK = (75, "bark")
SIREN = (396, "siren")
# the dollars for that day, if an account has the usual limit
SHARE = SHARE_FOR_SOUNDS * Meter().share(30, NOON)


class ListeningTest(ModalTest):
    def setUp(self) -> None:
        super().setUp()
        self.machine = FakeListener()
        self.addCleanup(self.machine.close)
        self.sound_model = [
            os.path.join(self.directory, name)
            for name in ("sounds.onnx", "sounds.json")
        ]

        for path in self.sound_model:
            Path(path).touch()

        self.kept: list[HeardSound] = []
        self.sound_recognizer = SoundRecognizer(self.kept.extend)
        self.enterContext(
            patch.object(recognizer, "get_sound_model", self.get_sound_model)
        )
        self.enterContext(patch.object(listening, "WAKE_PAUSE", 0.01))
        self.enterContext(
            patch.dict(os.environ, {"FAKE_MODAL_SOUNDS_URL": self.machine.url})
        )
        self.listener = ModalListener(self.runner, self.sound_recognizer)
        self.addCleanup(self.listener.close)

    def hear(
        self,
        id: str,
        age: float,
        rating: float = 5.0,
        level: float = 0.1,
        camera: str = "front",
    ) -> None:
        """Record five seconds of something, which has started so long ago."""
        path = os.path.join(self.directory, f"{id}.mp4")
        write_recording(path, make_noise(5, level, seed=1))
        Recordings.insert(
            id=id,
            camera=camera,
            path=path,
            start_time=self.now - age,
            end_time=self.now - age + 5,
            duration=5,
            dBFS=0,
            sound=rating,
            stream_type="main",
        ).execute()

    def get_waiting(self) -> list[str]:
        """Get the recordings that nobody has listened to."""
        rows = Recordings.select(Recordings.id).where(Recordings.sound > 0)
        return sorted(str(row.id) for row in rows)

    def listen(self, problem: Problem | None = None) -> dict[str, Any]:
        """Let it do what it would do in the background after it has slept."""
        self.listener.slept_at -= MIN_SLEEP
        self.machine.requests.clear()

        if problem is None:
            self.listener._tick()
        else:
            with self.assertLogs(listening.logger, "WARNING") as logs:
                self.listener._tick()

            self.assertIn(problem, logs.output[0])
            # nobody has to see where it is
            self.assertNotIn(self.machine.url, logs.output[0])

        self.assertEqual(self.listener.phase, Phase.ASLEEP)
        self.assertEqual(self.sound_recognizer.desk.lent, set())
        state = self.listener.describe()
        self.assertEqual(state["problem"], problem)
        return state

    def get_sounds(self) -> list[tuple[str, str, float]]:
        """Get what was kept: the camera, the sound, and how long ago it started."""
        return [
            (one.camera, one.sound.label, round(self.now - one.sound.start, 1))
            for one in self.kept
        ]


class TestPublishing(ListeningTest):
    def test_has_a_machine_without_a_gpu(self) -> None:
        self.set_up()
        notes = read_notes(self.notes)
        detector, server = [note[1] for note in notes if note[0] == "server"]
        self.assertEqual(
            (detector["name"], server["name"]), (publish.SERVER, publish.LISTENER)
        )
        self.assertNotIn("gpu", server)
        self.assertNotIn("unauthenticated", server)
        self.assertEqual(server["cpu"], [LISTENER_CORES, LISTENER_CORES])
        self.assertEqual(server["scaledown_window"], LISTENER_IDLE_TIME)
        self.assertEqual(server["max_containers"], 1)
        self.assertEqual(server["min_containers"], 0)
        self.assertEqual(server["routing_region"], detector["routing_region"])
        files = [note[1] for note in notes if note[0] == "add_local_file"]
        self.assertTrue(all(os.path.exists(path) for path, _ in files), files)
        targets = [target for _, target in files]

        for target in (
            "/program/sounds.py",
            "/program/aac.py",
            "/models/sounds.onnx",
            "/models/sounds.json",
        ):
            self.assertEqual(targets.count(target), 1, target)

        # both need it
        self.assertEqual(targets.count("/program/answering.py"), 2)
        self.assertNotIn(self.machine.url, json.dumps(self.runner.describe()))

    def test_programs_find_what_they_import(self) -> None:
        # everything that isn't a package has to be uploaded, too
        for files, packages in (
            (publish.FILES, publish.PACKAGES),
            (publish.LISTENER_FILES, publish.LISTENER_PACKAGES),
        ):
            names = {path.stem for path in files}
            everything = {path.stem for path in publish.HERE.glob("*.py")} | {
                "aac",
                "decode",
                "on_kaggle",
            }

            for path in files:
                with self.subTest(path.name):
                    imported = {
                        line.split()[1].split(".")[0]
                        for line in path.read_text().splitlines()
                        if line.startswith(("import ", "from "))
                    }
                    self.assertNotIn("frigate", imported)
                    self.assertLessEqual(imported & everything, names)

                    if "cv2" in imported:
                        self.assertIn("opencv", " ".join(packages))

    def test_does_without_a_model(self) -> None:
        self.sound_model = []
        self.set_up()
        servers = [note for note in read_notes(self.notes) if note[0] == "server"]
        self.assertEqual(len(servers), 1)
        self.assertEqual(self.runner.state.services["main"].sounds_url, "")
        self.hear("a", 20)
        self.listen()
        self.assertEqual(self.machine.requests, [])

    def test_is_published_again_when_its_program_changes(self) -> None:
        self.set_up()
        self.assertFalse(self.runner.describe()["accounts"][0]["is_outdated"])
        file = Path(self.directory, "sounds.py")
        file.write_text("something new")

        with patch.object(publish, "LISTENER_FILES", (file,)):
            self.assertTrue(self.runner.describe()["accounts"][0]["is_outdated"])

    def test_gets_what_an_older_version_lacks(self) -> None:
        self.sound_model = []
        self.set_up()
        self.sound_model = [os.path.join(self.directory, "sounds.onnx")]
        self.hear("a", 20)
        self.listen()
        self.assertEqual(self.machine.requests, [])
        self.wait_for(lambda: self.runner.setups["main"].finished_at)
        self.listen()
        self.assertEqual(self.get_waiting(), [])


class TestListening(ListeningTest):
    def setUp(self) -> None:
        super().setUp()
        self.set_up()

    def test_names_what_stands_out(self) -> None:
        self.machine.likelihoods = dict([(BARK[0], 0.9)])
        packages: list[bytes] = []
        self.machine.look = packages.append
        self.hear("old", 3600)
        self.hear("new", 15, camera="back")
        self.hear("quiet", 30, level=0.001)
        # somebody may listen to these while they watch, but it isn't worth any money
        self.hear("usual", 20, rating=1.9)

        state = self.listen()

        self.assertEqual(self.get_waiting(), ["usual"])
        self.assertEqual(
            sorted(self.get_sounds()), [("back", "bark", 15), ("front", "bark", 3600)]
        )
        self.assertEqual((state["recordings"], state["sounds"]), (3, 2))
        # twice it isn't awake yet
        self.assertEqual(
            self.machine.requests, ["/ready", "/ready", "/ready", "/sounds"]
        )
        (package,) = packages

        for secret in (b"front", b"back", b"mp4", str(int(self.now))[:6].encode()):
            self.assertNotIn(secret, package)

    def test_goes_on_while_it_is_awake(self) -> None:
        for number in range(recognizer.MAX_RECORDINGS * 2 + 1):
            self.hear(f"{number}", 30 + number * 10)

        state = self.listen()

        self.assertEqual(self.get_waiting(), [])
        self.assertEqual(state["recordings"], recognizer.MAX_RECORDINGS * 2 + 1)
        self.assertEqual(self.machine.requests.count("/sounds"), 3)

    def test_wakes_it_up_again_if_the_next_ones_take_long(self) -> None:
        for number in range(recognizer.MAX_RECORDINGS * 2):
            self.hear(f"{number}", 30 + number * 10)

        def look(package: bytes) -> None:
            self.machine.look = lambda package: None
            self.machine.fall_asleep()

        self.machine.look = look
        self.listen()
        self.assertEqual(self.get_waiting(), [])
        self.assertEqual(
            self.machine.requests,
            # the one that it's too sleepy for wakes it up already
            ["/ready"] * 3 + ["/sounds"] * 2 + ["/ready"] * 2 + ["/sounds"],
        )

    def test_sleeps_for_a_while(self) -> None:
        self.hear("a", 20)
        self.listen()
        self.hear("b", 10)
        self.machine.requests.clear()
        self.listener._tick()
        self.assertEqual(self.machine.requests, [])
        self.listen()
        self.assertEqual(self.get_waiting(), [])

    def test_less_unusual_recordings_can_wait(self) -> None:
        for rating, sleep in ((9, 30), (4, 30), (3, 165), (2.5, 232.5), (2, 300)):
            with self.subTest(rating):
                self.hear(f"{rating}", 20, rating)
                # it's worth it to listen to this one too, but not to wake it up sooner
                self.hear(f"less than {rating}", 20, 2)
                self.machine.requests.clear()
                self.listener.slept_at = time.monotonic() - sleep + 2
                self.listener._tick()
                self.assertEqual(self.machine.requests, [])
                self.listener.slept_at = time.monotonic() - sleep - 2
                self.listener._tick()
                self.assertEqual(self.get_waiting(), [])

    def test_does_not_wake_up_for_what_it_can_not_listen_to(self) -> None:
        self.hear("bad", 20)
        self.hear("other", 20, rating=2)
        self.listener.refused.append("bad")
        self.listener.slept_at = time.monotonic()
        self.listen()
        self.assertEqual(self.machine.requests, [])
        self.listener.slept_at -= MAX_SLEEP
        self.listener._tick()
        self.assertEqual(self.get_waiting(), ["bad"])

    def test_has_nothing_to_do(self) -> None:
        self.hear("usual", 20, rating=1.9)
        self.hear("over", 20, rating=0.0)
        self.hear("too old", 3 * DAY)
        self.listen()
        self.assertEqual(self.machine.requests, [])

    def test_leaves_it_to_devices(self) -> None:
        self.hear("a", 20)
        self.hear("b", 30)
        self.sound_recognizer.hand_out(self.config, "phone")
        self.hear("c", 10)
        self.listen()
        self.assertEqual(self.machine.requests, [])

        # as soon as they leave, it takes over
        self.sound_recognizer.let_go("phone")
        self.listen()
        self.assertEqual(self.get_waiting(), [])

    def test_stops_when_a_device_comes(self) -> None:
        for number in range(recognizer.MAX_RECORDINGS * 3):
            self.hear(f"{number}", 30 + number * 10)

        def come(package: bytes) -> None:
            self.sound_recognizer.hand_out(self.config, "phone", is_brief=True)

        self.machine.look = come
        state = self.listen()
        # also those that the device hasn't got yet are left to it
        self.assertEqual(state["recordings"], recognizer.MAX_RECORDINGS)
        self.assertEqual(len(self.get_waiting()), 2 * recognizer.MAX_RECORDINGS)

    def test_only_if_it_may(self) -> None:
        self.hear("a", 20)
        config = self.config

        def configure(**options: Any) -> FrigateConfig:
            return self.make_config(
                **{"modal": {"enabled": True, "accounts": [ACCOUNT]}, **options}
            )

        for name, config in (
            ("off", self.configure(enabled=False)),
            ("no sounds", self.configure(sounds=False)),
            ("nobody wants sounds", configure(sounds={"enabled": False})),
            # the server knows these without a model
            ("only by their rhythm", configure(sounds={"listen": ["co_alarm"]})),
            ("no account", self.configure([])),
            ("another login", self.configure([ACCOUNT | {"token_id": "ak-new"}])),
        ):
            with self.subTest(name):
                self.config = config
                state = self.listen()
                self.assertEqual(self.machine.requests, [])
                self.assertEqual(
                    state["enabled"], name in ("no account", "another login")
                )

        with self.subTest("local mode"):
            self.config = self.configure()
            self.config.local_mode = True
            self.assertFalse(self.listen()["enabled"])
            self.assertEqual(self.machine.requests, [])

        self.config = self.configure()
        self.listen()
        self.assertEqual(self.get_waiting(), [])

    def test_stops_as_soon_as_it_has_to(self) -> None:
        for number in range(recognizer.MAX_RECORDINGS * 2):
            self.hear(f"{number}", 30 + number * 10)

        def block(package: bytes) -> None:
            self.config.local_mode = True

        self.machine.look = block
        self.listen()
        self.assertEqual(self.machine.requests.count("/sounds"), 1)

    def test_recording_that_was_deleted(self) -> None:
        self.hear("gone", 20)
        self.hear("here", 30)
        os.remove(os.path.join(self.directory, "gone.mp4"))
        self.assertEqual(self.listen()["recordings"], 1)
        self.assertEqual(self.get_waiting(), [])

    def test_tells_about_it(self) -> None:
        self.hear("a", 20)
        self.listen()
        app = self.create_app()
        app.modal = self.runner
        app.modal_listener = self.listener

        with AuthTestClient(app) as client:
            # it starts, but has just slept
            state = client.get("/modal").json()
            self.assertEqual(state["listening"], self.listener.describe())
            self.assertEqual(state["listening"]["recordings"], 1)
            self.assertTrue(state["listening"]["enabled"])

    def test_works_in_the_background(self) -> None:
        self.hear("a", 20)

        with patch.object(listening, "TICK", 0.01):
            self.listener.start()
            self.wait_for(lambda: not self.get_waiting())
            self.wait_for(lambda: self.listener.phase == Phase.ASLEEP)
            self.listener.close()


class TestTrouble(ListeningTest):
    def setUp(self) -> None:
        super().setUp()
        self.set_up()
        self.hear("a", 20)

    def test_that_does_not_wake_up(self) -> None:
        self.machine.start_after = 10**6

        with patch.object(listening, "WAKE_TIMEOUT", 0.05):
            state = self.listen(Problem.LATE)

        self.assertEqual(state["recordings"], 0)
        self.assertAlmostEqual(
            state["paused_until"], time.time() + runner.MIN_PAUSE, delta=1
        )
        # it isn't asked again for a while, and costs nothing
        spent = state["spent"]
        self.listener.slept_at -= MIN_SLEEP
        self.machine.requests.clear()
        self.listener._tick()
        self.assertEqual(self.machine.requests, [])
        self.assertEqual(self.listener.describe()["spent"], spent)

        # the next time it takes longer
        self.listener.resting["main"].until = 0

        with patch.object(listening, "WAKE_TIMEOUT", 0.05):
            state = self.listen(Problem.LATE)

        self.assertAlmostEqual(
            state["paused_until"], time.time() + 2 * runner.MIN_PAUSE, delta=1
        )

        self.listener.resting["main"].until = 0
        self.machine.start_after = 0
        state = self.listen()
        self.assertEqual(self.get_waiting(), [])
        self.assertIsNone(state["paused_until"])
        self.assertEqual(self.listener.resting, {})

    def test_key_that_was_deleted(self) -> None:
        # at the start, or while it's awake
        for failures in ([401], [0, 401]):
            with self.subTest(failures):
                self.listener.resting.clear()
                self.machine.failures = failures
                self.listen(Problem.LOGIN)
                self.assertEqual(self.get_waiting(), ["a"])
                # the recording had nothing to do with it
                self.assertEqual(list(self.listener.refused), [])

    def test_frigate_stops_while_it_wakes_up(self) -> None:
        self.machine.start_after = 10**6
        Timer(0.05, self.listener.close).start()
        start = time.monotonic()
        state = self.listen()
        self.assertLess(time.monotonic() - start, listening.WAKE_TIMEOUT / 10)
        self.assertIsNone(state["paused_until"])

    def test_no_connection(self) -> None:
        self.machine.server.shutdown()
        self.machine.server.server_close()
        self.listen(Problem.OFFLINE)
        self.assertEqual(self.get_waiting(), ["a"])

    def test_recording_that_it_can_not_deal_with(self) -> None:
        self.machine.start_after = 0
        # this one is much louder than the others
        self.hear("bad", 25, level=0.3)
        self.hear("b", 30)
        listen = self.machine.listen

        def stumble(pieces: np.ndarray) -> np.ndarray:
            if np.abs(pieces).max() > 0.8:
                raise RuntimeError("Something is wrong with it")

            return listen(pieces)

        self.machine.listen = stumble  # type: ignore[method-assign]
        counts: list[int] = []

        def look(package: bytes) -> None:
            header, _ = read_header(package)
            counts.append(len(header["recordings"]))

        self.machine.look = look

        with patch("builtins.print"):
            # nobody knows yet which one it was
            self.listen(Problem.FAILED)
            self.assertEqual(self.get_waiting(), ["a", "b", "bad"])
            self.listener.resting.clear()
            # Those from then come one by one, this one before it. The others don't have to
            self.hear("new", 10)
            self.hear("old", 40)
            self.listen(Problem.FAILED)
            self.assertEqual(self.get_waiting(), ["b", "bad"])

        self.assertEqual(list(self.listener.refused), ["bad"])
        self.listener.resting.clear()
        self.listen()

        # the others weren't to blame, and devices may try that one
        self.assertEqual(self.get_waiting(), ["bad"])
        self.assertEqual(counts, [3, 2, 1, 1, 1])
        self.assertIsInstance(
            self.sound_recognizer.hand_out(self.config, "phone"), bytes
        )

    def test_results_that_do_not_fit(self) -> None:
        answers = [[], [None, None], [{"loudness": 1000, "sounds": {}}], "nothing"]
        self.machine.start_after = 0

        for answer in answers:
            with (
                self.subTest(answer),
                patch(
                    "frigate.test.fake_modal.sounds.listen_to_package",
                    return_value=answer,
                ),
            ):
                self.listener.resting.clear()
                self.listener.refused.clear()
                self.listen(Problem.FAILED)
                self.assertEqual(self.get_waiting(), ["a"])
                self.assertEqual(list(self.listener.refused), ["a"])

    def test_another_account_takes_over(self) -> None:
        self.config = self.configure([ACCOUNT, OTHER])
        self.set_up("other")
        # this one has less left, so the other one goes first
        self.runner.state.sound_meters["somebody"] = meter = Meter()
        meter.add(0.01, self.tell_time())
        self.machine.failures = [401]
        self.listen(Problem.LOGIN)
        self.assertEqual(list(self.listener.resting), ["other"])
        self.assertEqual(self.get_waiting(), ["a"])

        self.listen()
        self.assertEqual(self.get_waiting(), [])
        self.assertGreater(meter.spent_today(self.tell_time()), 0.01)


class TestMoney(ListeningTest):
    def setUp(self) -> None:
        super().setUp()
        self.set_up()
        self.machine.start_after = 0

    def get_spent(self, workspace: str = "somebody") -> tuple[float, float]:
        """Get what was spent today, for everything and for listening."""
        now = self.tell_time()
        state = self.runner.state
        return tuple(
            meters[workspace].spent_today(now)
            for meters in (state.meters, state.sound_meters)
        )

    def test_counts_until_it_sleeps(self) -> None:
        self.hear("a", 20)
        noted = []

        def look(package: bytes) -> None:
            noted.append(self.get_spent()[1])

        self.machine.look = look
        state = self.listen()
        # as long as nobody knows how long it takes, it's as long as it may
        awake = LISTENER_IDLE_TIME + SLACK
        self.assertAlmostEqual(
            noted[0], (TIMEOUT + awake) * LISTENER_PRICE, delta=LISTENER_PRICE
        )
        everything, sounds = self.get_spent()
        self.assertAlmostEqual(sounds, awake * LISTENER_PRICE, delta=LISTENER_PRICE)
        self.assertAlmostEqual(everything, PUBLISH_COSTS + sounds)
        self.assertEqual(state["spent"], round(sounds, 4))

        # it costs nothing while it sleeps
        self.offset += 600
        self.hear("b", 10)
        self.listen()
        self.assertAlmostEqual(
            self.get_spent()[1], 2 * awake * LISTENER_PRICE, delta=2 * LISTENER_PRICE
        )

    def test_keeps_a_share_for_it(self) -> None:
        account = self.config.modal.accounts[0]

        def get_dollars(is_batch: bool) -> float:
            seconds = self.runner._time_left(account, self.config, is_batch)
            return seconds * runner.price_per_second(self.config.modal.gpu)

        kept = [get_dollars(is_batch) for is_batch in (True, False)]
        pause = self.runner._batch_pause(self.config)
        self.config = self.configure(sounds=False)
        everything = [get_dollars(is_batch) for is_batch in (True, False)]
        # half of the day is over
        self.assertAlmostEqual(everything[0] - kept[0], SHARE / 2, delta=SHARE / 50)
        self.assertAlmostEqual(everything[1] - kept[1], SHARE, delta=SHARE / 50)
        self.assertGreaterEqual(pause, self.runner._batch_pause(self.config))
        seconds = self.runner.describe()["seconds_today"]
        self.config = self.configure()
        self.assertAlmostEqual(
            self.runner.describe()["seconds_today"] / seconds,
            1 - SHARE_FOR_SOUNDS,
            places=2,
        )

        # what it has used already is gone for everybody
        self.runner.state.sound_meters["somebody"] = meter = Meter()
        meter.add(SHARE / 4, self.tell_time())
        self.spend(SHARE / 4)
        self.assertAlmostEqual(get_dollars(True), kept[0], delta=SHARE / 50)

    def test_stops_when_its_share_is_used_up(self) -> None:
        self.hear("a", 20)
        self.runner.state.sound_meters["somebody"] = meter = Meter()
        meter.add(SHARE / 2, self.tell_time())
        self.listen()
        self.assertEqual(self.machine.requests, [])

        # it becomes available little by little
        self.offset += 0.02 * DAY
        self.listen()
        self.assertEqual(self.get_waiting(), [])

    def test_stops_in_between(self) -> None:
        for number in range(recognizer.MAX_RECORDINGS * 2):
            self.hear(f"{number}", 30 + number * 10)

        def look(package: bytes) -> None:
            self.runner.state.sound_meters["somebody"].add(1, self.tell_time())

        self.machine.look = look
        state = self.listen()
        self.assertEqual(state["recordings"], recognizer.MAX_RECORDINGS)

    def test_daily_limit_of_all(self) -> None:
        self.config = self.configure([ACCOUNT, OTHER], daily_limit=0.5)
        self.set_up("other")
        self.hear("a", 20)
        # a quarter of what work that can wait may use, of which half is released
        share = SHARE_FOR_SOUNDS * 0.5 * (1 - RESERVE) / MAX_DAY / 2
        self.runner.state.sound_meters["other"] = meter = Meter()
        meter.add(share, self.tell_time())
        self.listen()
        self.assertEqual(self.machine.requests, [])
        meter.take_back(share / 2, self.tell_time())
        self.listen()
        self.assertEqual(self.get_waiting(), [])

    def test_keeps_a_share_of_the_daily_limit_for_it(self) -> None:
        account = self.config.modal.accounts[0]
        self.runner.state.meters["somebody"] = Meter()

        def get_dollars(**options: Any) -> list[float]:
            self.config = self.configure(daily_limit=0.5, **options)
            return [
                self.runner._time_left(account, self.config, is_batch)
                * runner.price_per_second(self.config.modal.gpu)
                for is_batch in (True, False)
            ]

        kept, everything = get_dollars(), get_dollars(sounds=False)
        share = SHARE_FOR_SOUNDS * 0.5 * (1 - RESERVE) / MAX_DAY
        self.assertAlmostEqual(everything[0] - kept[0], share / 2, places=4)
        self.assertAlmostEqual(everything[1] - kept[1], share, places=4)

        # when somebody has lowered it in the meantime, for example
        self.config = self.configure(daily_limit=0.5)
        self.spend(0.5)
        self.hear("a", 20)
        self.listen()
        self.assertEqual(self.machine.requests, [])

    def test_never_spends_more_than_the_limit(self) -> None:
        self.hear("a", 20)
        self.spend(29)
        self.listen()
        self.assertEqual(self.machine.requests, [])

    def test_survives_a_restart(self) -> None:
        self.machine.likelihoods = dict([SIREN[:1] + (0.9,)])
        self.hear("a", 20)
        before = self.listen()
        spent = self.get_spent()
        self.runner.close()
        self.restart()
        self.listener = ModalListener(self.runner, self.sound_recognizer)
        self.assertEqual(self.get_spent(), spent)
        after = self.listener.describe()
        self.assertEqual(after, before)
        self.assertEqual((after["recordings"], after["sounds"]), (1, 1))

        # the next day, it starts again
        self.offset += DAY
        after = self.listener.describe()
        self.assertEqual(
            (after["recordings"], after["sounds"], after["spent"]), (0, 0, 0)
        )

    def test_count_that_is_lost(self) -> None:
        self.hear("a", 20)
        self.runner.is_count_lost = True
        self.listen()
        self.assertEqual(self.machine.requests, [])

    def test_money_lasts_for_a_noisy_day(self) -> None:
        """It always listens as soon as it can, in all rhythms of the day."""
        meter = Meter()
        self.runner.state.sound_meters["somebody"] = meter
        account = self.config.modal.accounts[0]
        self.offset -= DAY / 2
        times = []

        while self.offset < DAY / 2:
            if self.runner.find_listener(self.config, ()):
                times.append(self.offset)
                self.assertTrue(self.runner.pay_for_sounds(account, TIMEOUT))
                # it takes a moment to wake up, and to listen to what has piled up
                self.offset += 7
                self.runner.settle_sounds(account, TIMEOUT)

            self.offset += MIN_SLEEP

        spent = meter.days[int(self.now // DAY)]
        self.assertLessEqual(spent, SHARE)
        self.assertGreater(spent, 0.9 * SHARE)
        # never more than some minutes without listening
        self.assertLess(np.diff(times).max(), 150)
