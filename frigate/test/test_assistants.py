"""Tests for the built-in assistants (recaps, watches, alert review, clips)."""

import logging
import os
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

import numpy as np
from peewee import SqliteDatabase
from peewee_migrate import Router
from pydantic import ValidationError

from frigate.assistants.ha import discovery_entities
from frigate.assistants.recap import collect_activity, plain_recap
from frigate.assistants.service import (
    AssistantsService,
    Task,
    _in_window,
    _parse_json_reply,
    scene_changed,
    tiny_signature,
)
from frigate.config import FrigateConfig
from frigate.config.assistants import AssistantsConfig
from frigate.config.camera.genai import GenAIConfig
from frigate.config.messages import ChannelEnum
from frigate.db.queue_database import QueueDatabase
from frigate.messages.channels import Message
from frigate.models import Event, Export, ReviewSegment, User, UserReviewStatus
from frigate.test.const import TEST_DB, TEST_DB_CLEANUPS, TEST_DB_PRAGMAS


def make_config(assistants: dict | None = None, **extra) -> FrigateConfig:
    return FrigateConfig(
        **{
            "mqtt": {"host": "mqtt"},
            "cameras": {
                "front_door": {
                    "ffmpeg": {
                        "inputs": [
                            {"path": "rtsp://10.0.0.1:554/video", "roles": ["detect"]}
                        ]
                    },
                    "detect": {"height": 720, "width": 1280, "fps": 5},
                }
            },
            "assistants": {"enabled": True} if assistants is None else assistants,
            **extra,
        }
    )


class FakeClient:
    supports_vision = True
    genai_config = GenAIConfig(provider="openai", model="fake-vision")

    def __init__(self, replies: list[str]):
        self.replies = list(replies)
        self.calls: list[tuple[str, int]] = []

    def ask(self, prompt, images=None):
        self.calls.append((prompt, len(images or [])))
        return self.replies.pop(0) if self.replies else None


class FakeFrames:
    def __init__(self):
        self.frame = np.zeros((720, 1280, 3), dtype=np.uint8)

    def get_current_frame(self, camera, draw_options):
        return self.frame


class TestAssistantsConfig(unittest.TestCase):
    def test_defaults_are_off(self):
        cfg = AssistantsConfig()
        self.assertFalse(cfg.enabled)
        self.assertFalse(cfg.daily_recap.enabled)
        self.assertEqual(cfg.channels, [ChannelEnum.push])

    def test_rejects_bad_time_and_names(self):
        with self.assertRaises(ValidationError):
            AssistantsConfig(daily_recap={"time": "7am"})
        with self.assertRaises(ValidationError):
            AssistantsConfig(
                watches=[{"name": "Garage Door", "camera": "x", "question": "open?"}]
            )
        with self.assertRaises(ValidationError):
            AssistantsConfig(
                watches=[
                    {"name": "a", "camera": "x", "question": "open?"},
                    {"name": "a", "camera": "x", "question": "closed?"},
                ]
            )

    def test_section_on_frigate_config(self):
        self.assertFalse(make_config({}).assistants.enabled)


class TestHelpers(unittest.TestCase):
    def test_json_reply_parsing(self):
        self.assertEqual(
            _parse_json_reply('```json\n{"answer": true}\n```'), {"answer": True}
        )
        self.assertIsNone(_parse_json_reply("no idea"))
        self.assertIsNone(_parse_json_reply(None))

    def test_window_wraps_midnight(self):
        from datetime import datetime

        late = datetime(2026, 1, 1, 23, 30)
        noon = datetime(2026, 1, 1, 12, 0)
        self.assertTrue(_in_window(late, "22:00", "06:00"))
        self.assertFalse(_in_window(noon, "22:00", "06:00"))
        self.assertTrue(_in_window(noon, "", ""))

    def test_scene_change(self):
        dark = tiny_signature(np.zeros((720, 1280, 3), dtype=np.uint8))
        noise = np.zeros((720, 1280, 3), dtype=np.uint8)
        noise[0:5, 0:5] = 40  # a few pixels: compression noise, not a change
        self.assertFalse(scene_changed(dark.tolist(), tiny_signature(noise)))
        bright = np.full((720, 1280, 3), 200, dtype=np.uint8)
        self.assertTrue(scene_changed(dark.tolist(), tiny_signature(bright)))
        self.assertTrue(scene_changed(None, dark))

    def test_plain_recap(self):
        quiet = {
            "alerts": 0,
            "detections": 0,
            "by_camera": {},
            "by_label": {},
            "unusual": [],
            "items": [],
        }
        self.assertIn("Nothing", plain_recap(quiet, "today"))
        busy = {
            "alerts": 2,
            "detections": 1,
            "by_camera": {"Front Door": 3},
            "by_label": {"person": 2, "car": 1},
            "unusual": [
                {
                    "time": "Mon 03:10",
                    "camera": "Front Door",
                    "what": "There's hardly ever a person here at this time",
                }
            ],
            "items": [
                {"time": "Mon 08:00", "camera": "Front Door", "title": "Delivery"}
            ],
        }
        text = plain_recap(busy, "in the last 24 hours")
        self.assertIn("2 alerts and 1 detection", text)
        self.assertIn("2 person, 1 car", text)
        self.assertIn("Delivery", text)
        # what's unusual comes first
        self.assertEqual(
            text.splitlines()[1],
            "- Mon 03:10 Front Door: There's hardly ever a person here at this time",
        )


class TestDiscovery(unittest.TestCase):
    def test_entities(self):
        cfg = AssistantsConfig(
            enabled=True,
            watches=[
                {
                    "name": "garage",
                    "camera": "c",
                    "question": "Is the garage door open?",
                }
            ],
        )
        entities = discovery_entities("frigate", cfg)
        comp, payload = entities["watch_garage"]
        self.assertEqual(comp, "binary_sensor")
        self.assertEqual(
            payload["state_topic"], "frigate/assistants/watch/garage/state"
        )
        self.assertEqual(
            entities["away_mode"][1]["command_topic"], "frigate/assistant_away/set"
        )


class ServiceTestBase(unittest.TestCase):
    def setUp(self):
        migrate_db = SqliteDatabase(TEST_DB, pragmas=TEST_DB_PRAGMAS)
        del logging.getLogger("peewee_migrate").handlers[:]
        Router(migrate_db).run()
        migrate_db.close()
        self.db = QueueDatabase(TEST_DB, pragmas=TEST_DB_PRAGMAS)
        self.enterContext(
            self.db.bind_ctx([User, ReviewSegment, UserReviewStatus, Event, Export])
        )
        self.tmp = tempfile.TemporaryDirectory()
        self.dispatcher = MagicMock()
        self.messenger = MagicMock()
        self.messenger.is_ready.side_effect = lambda one: one == ChannelEnum.push
        self.frames = FakeFrames()
        self.config = make_config(self.assistants_config())
        self.svc = AssistantsService(
            lambda: self.config,
            self.dispatcher,
            self.messenger,
            self.frames,
            threading.Event(),
            state_file=os.path.join(self.tmp.name, "state.json"),
        )
        self.svc._busy = lambda: False  # type: ignore[method-assign]

    def tearDown(self):
        self.tmp.cleanup()
        self.db.stop()
        if not self.db.is_closed():
            self.db.close()
        for f in TEST_DB_CLEANUPS:
            try:
                os.remove(f)
            except OSError:
                pass

    def assistants_config(self) -> dict:
        return {"enabled": True}

    def use_client(self, replies: list[str]) -> FakeClient:
        client = FakeClient(replies)
        self.use_models(vision=client)
        return client

    def use_models(self, vision=None, text=None) -> None:
        self.svc.genai = MagicMock(description_client=vision, chat_client=text)
        self.svc.genai.explain_blocked.return_value = None


class TestMessages(ServiceTestBase):
    def assistants_config(self):
        return {"enabled": True, "channels": ["push", "telegram"]}

    def test_they_only_go_where_they_can(self):
        message = Message("Garage", "Yes", 1.0, facts={"review_id": "1"})
        self.assertEqual(self.svc._send(message), ["push"])

        sent, channels = self.messenger.send.call_args.args
        self.assertEqual(channels, [ChannelEnum.push])
        self.assertEqual(sent.text, "Yes")
        self.assertEqual(sent.facts, {"source": "frigate-assistants", "review_id": "1"})
        self.assertEqual(
            [
                name
                for name, is_ready in self.svc.status()["channels"].items()
                if is_ready
            ],
            ["push"],
        )

    def test_local_mode_blocks_some(self):
        self.messenger.is_blocked.side_effect = lambda one: one == ChannelEnum.slack
        self.assertEqual(self.svc.status()["blocked_channels"], ["slack"])

    def test_nothing_is_set_up(self):
        self.messenger.is_ready.side_effect = lambda _: False
        self.assertEqual(self.svc._send(Message("Garage", "Yes", 1.0)), [])
        self.messenger.send.assert_not_called()


class TestModels(ServiceTestBase):
    def name(self, **settings):
        config = GenAIConfig.model_validate(settings)
        self.use_models(vision=MagicMock(genai_config=config, supports_vision=True))
        return self.svc.status()["models"]

    def test_the_name_of_a_model(self):
        self.assertEqual(
            self.name(provider="ollama", model="llava"),
            {"vision": "llava", "text": "llava"},
        )

    def test_a_pool_has_several(self):
        names = [("big", True), ("small", True), ("big", True), ("old", False)]
        accounts = [
            {"provider": "openai", "model": model, "enabled": is_on}
            for model, is_on in names
        ]
        self.assertEqual(
            self.name(provider="router", router={"accounts": accounts})["vision"],
            "big, small",
        )

    def test_one_without_a_name(self):
        self.assertEqual(
            self.name(provider="llamacpp", base_url="http://127.0.0.1:1")["text"],
            "llamacpp",
        )

    def test_none(self):
        self.use_models()
        self.assertEqual(self.svc.status()["models"], {"vision": None, "text": None})


class TestWatches(ServiceTestBase):
    def assistants_config(self):
        return {
            "enabled": True,
            "max_model_calls_per_day": 2,
            "watches": [
                {
                    "name": "garage",
                    "camera": "front_door",
                    "question": "Is the door open?",
                }
            ],
        }

    def test_registers_mqtt_commands(self):
        names = [
            c.args[0] for c in self.dispatcher.register_global_command.call_args_list
        ]
        self.assertEqual(names, ["assistant_away", "assistant_recap"])

    def test_flip_notifies_and_unchanged_scene_skips_model(self):
        client = self.use_client(
            [
                '{"answer": false, "reason": "closed"}',
                '{"answer": true, "reason": "open"}',
            ]
        )
        self.svc._run_watch(Task("watch", "garage"))
        self.assertEqual(len(client.calls), 1)
        self.messenger.send.assert_not_called()  # first answer sets the baseline
        self.dispatcher.publish.assert_any_call(
            "assistants/watch/garage/state", "OFF", True
        )

        # same scene: no model call
        self.svc._run_watch(Task("watch", "garage"))
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(self.svc.state["watches"]["garage"]["skipped"], 1)

        # scene changes and the answer flips: notify with the frame attached
        self.frames.frame = np.full((720, 1280, 3), 180, dtype=np.uint8)
        self.svc._run_watch(Task("watch", "garage"))
        self.assertEqual(len(client.calls), 2)
        msg = self.messenger.send.call_args.args[0]
        self.assertEqual(msg.camera, "front_door")
        self.assertTrue(msg.picture.startswith(b"\xff\xd8"))

        # daily cap of 2 reached
        self.frames.frame = np.full((720, 1280, 3), 60, dtype=np.uint8)
        self.svc._run_watch(Task("watch", "garage"))
        self.assertEqual(len(client.calls), 2)
        self.assertIn("limit", self.svc.activity[0]["summary"])

    def test_the_same_trouble_again_stays_one_line(self):
        def lines():
            return [
                (line["name"], line["summary"], line["since"], line["ts"])
                for line in self.svc.status()["activity"]
            ]

        with patch("frigate.assistants.service.time.time") as clock:
            for minute in range(3):
                clock.return_value = minute * 60.0
                self.svc._record("watch", "skipped", "CPU busy", "garage")
                self.svc._record("watch", "skipped", "CPU busy", "gate")

            self.assertEqual(
                [("gate", "CPU busy", 0, 120), ("garage", "CPU busy", 0, 120)],
                lines(),
            )

            # it worked in between, so that's a new story
            clock.return_value = 180.0
            self.svc._record("watch", "ok", "Yes: open", "garage", "front_door")
            clock.return_value = 240.0
            self.svc._record("watch", "skipped", "CPU busy", "garage")

        self.assertEqual(
            [
                ("garage", "CPU busy", 240, 240),
                ("garage", "Yes: open", 180, 180),
                ("gate", "CPU busy", 0, 120),
                ("garage", "CPU busy", 0, 120),
            ],
            lines(),
        )

    def test_everything_that_was_done_is_listed(self):
        for _ in range(3):
            self.svc._record("clip", "ok", "Saved clip: Garden", "anyone", "backyard")

        self.assertEqual(3, len(self.svc.activity))

    def test_edited_question_starts_over_and_deleted_watch_is_forgotten(self):
        self.use_client(
            ['{"answer": true, "reason": "open"}', '{"answer": false, "reason": "no"}']
        )
        self.svc._run_watch(Task("watch", "garage"))
        self.assertTrue(self.svc.state["watches"]["garage"]["answer"])

        # same name, new question: the old answer must not carry over
        self.config.assistants.watches[0].question = "Is a car parked?"
        self.svc._run_watch(Task("watch", "garage"))
        state = self.svc.state["watches"]["garage"]
        self.assertEqual((state["answer"], state["calls"]), (False, 1))
        self.messenger.send.assert_not_called()  # a new baseline, not a flip
        self.assertNotIn("identity", self.svc.status()["watches"]["garage"])

        self.config.assistants.watches = []
        self.assertEqual(self.svc.status()["watches"], {})
        self.svc._prune_watches(set())
        self.assertEqual(self.svc.state["watches"], {})

    def test_low_power_image_is_small(self):
        client = self.use_client(['{"answer": true, "reason": "x"}'])
        with patch(
            "frigate.assistants.service.cv2.imencode", wraps=__import__("cv2").imencode
        ) as enc:
            self.svc._run_watch(Task("watch", "garage"))
        self.assertEqual(enc.call_args.args[1].shape[0], 384)
        self.assertEqual(len(client.calls), 1)

    def test_no_vision_model(self):
        self.use_models()
        self.svc._run_watch(Task("watch", "garage"))
        self.assertIn("No vision model", self.svc.activity[0]["summary"])

    def test_disabled_master_switch_ignores_requests(self):
        self.config = make_config(
            {"enabled": False, "watches": self.assistants_config()["watches"]}
        )
        self.assertFalse(self.svc.request("watch", "garage"))


class TestAlertsAndRecap(ServiceTestBase):
    def assistants_config(self):
        return {
            "enabled": True,
            "alert_review": {
                "enabled": True,
                "auto_mark_reviewed": True,
                "min_confidence": 0.8,
            },
            "auto_clips": {
                "enabled": True,
                "rules": [{"name": "people", "labels": ["person"]}],
            },
        }

    def _alert(self, rid: str, start: float, objects: list[str]) -> None:
        ReviewSegment.insert(
            id=rid,
            camera="front_door",
            start_time=start,
            end_time=start + 5,
            severity="alert",
            thumb_path=f"/nonexistent/{rid}.webp",
            data={"objects": objects, "zones": [], "detections": []},
        ).execute()

    def test_false_alarm_marked_reviewed_for_all_users(self):
        User.insert(username="admin", role="admin", password_hash="x").execute()
        User.insert(username="viewer", role="viewer", password_hash="x").execute()
        now = time.time()
        self.svc.state["last_alert_ts"] = now - 600
        self._alert("r1", now - 60, ["person"])
        self._alert("r2", now - 50, ["car"])  # not in labels: skipped
        self.svc._poll_alerts(now)
        self.assertEqual(self.svc.tasks.qsize(), 1)

        client = self.use_client(
            ['{"real": false, "confidence": 0.95, "description": "a shadow"}']
        )
        self.svc._run_alert(self.svc.tasks.get_nowait())
        self.assertEqual(client.calls[0][1], 1)  # thumbnail missing, live frame used
        reviewed = UserReviewStatus.select().where(
            UserReviewStatus.has_been_reviewed == True
        )  # noqa: E712
        self.assertEqual(reviewed.count(), 2)
        self.assertIn("marked reviewed", self.svc.activity[0]["summary"])
        self.messenger.send.assert_not_called()

    def test_old_alerts_after_downtime_are_ignored(self):
        now = time.time()
        self.svc.state["last_alert_ts"] = now - 10 * 86400
        self._alert("old", now - 7200, ["person"])
        self.svc._poll_alerts(now)
        self.assertEqual(self.svc.tasks.qsize(), 0)

    def test_recap_without_model_sends_counts(self):
        now = time.time()
        self._alert("r1", now - 3600, ["person"])
        self.use_models()
        self.svc._run_recap(Task("recap", args={"start": now - 86400, "end": now}))
        msg = self.messenger.send.call_args.args[0]
        self.assertIn("1 alert", msg.text)
        self.assertEqual(msg.cameras, ("front_door",))
        self.assertIn("(sent to push)", self.svc.activity[0]["summary"])
        self.dispatcher.publish.assert_any_call(
            "assistants/recap/state", msg.text.splitlines()[0], True
        )

    def test_away_mode_round_trip(self):
        self.config = make_config({"enabled": True, "away_summary": {"enabled": True}})
        self.svc._on_away_command("ON")
        self.assertIsNotNone(self.svc.state["away_since"])
        self.svc._on_away_command("OFF")
        self.assertIsNone(self.svc.state["away_since"])
        task = self.svc.tasks.get_nowait()
        self.assertEqual(task.kind, "away")

        # the summary must not overwrite the away switch state in Home Assistant
        self.use_models()
        self.svc._run_away(task)
        away_states = [
            c.args[1]
            for c in self.dispatcher.publish.call_args_list
            if c.args[0] == "assistants/away/state"
        ]
        self.assertEqual(away_states, ["ON", "OFF"])
        self.assertIn(
            "assistants/away_summary/state",
            [c.args[0] for c in self.dispatcher.publish.call_args_list],
        )

    def test_collect_activity_counts(self):
        now = time.time()
        self._alert("r1", now - 100, ["person-verified", "car"])
        act = collect_activity(now - 1000, now, ["front_door"], {"front_door": "Front"})
        self.assertEqual(act["alerts"], 1)
        self.assertEqual(act["by_label"], {"car": 1, "person": 1})
        self.assertEqual(act["unusual"], [])

    def test_collects_what_was_unusual(self):
        now = time.time()

        # more than fit into the list of everything
        for i in range(100):
            self._alert(f"r{i}", now - 900 + i, ["person"])

        for i, id in enumerate(("accepted", "person")):
            ReviewSegment.update(
                data={
                    "objects": ["person"],
                    "unusual": [{"id": id, "label": "person", "reason": "time"}],
                }
            ).where(ReviewSegment.id == f"r{90 + i}").execute()

        act = collect_activity(
            now - 1000, now, ["front_door"], {"front_door": "Front"}, {"accepted"}
        )

        self.assertEqual(
            [(one["camera"], one["what"]) for one in act["unusual"]],
            [("Front", "There's hardly ever a person here at this time")],
        )

    def test_what_users_have_called_normal_is_not_unusual(self):
        now = time.time()
        self._alert("r1", now - 3600, ["person"])
        ReviewSegment.update(
            data={
                "objects": ["person"],
                "unusual": [{"id": "1", "label": "person", "reason": "kind"}],
            }
        ).execute()
        self.use_models()
        task = Task("recap", args={"start": now - 86400, "end": now})

        for accepted, is_told in ((set(), True), ({"1"}, False)):
            self.svc._get_accepted = lambda accepted=accepted: accepted
            self.svc._run_recap(task)
            message = self.messenger.send.call_args.args[0].text
            self.assertEqual("hardly ever a person" in message, is_told)


class TestDiscoverySync(ServiceTestBase):
    def assistants_config(self):
        return {
            "enabled": True,
            "watches": [
                {"name": "garage", "camera": "front_door", "question": "Open?"}
            ],
        }

    def test_publishes_and_removes_stale(self):
        self.svc._sync_discovery()
        topics = [
            c.args[0] for c in self.dispatcher.publish_mqtt_absolute.call_args_list
        ]
        self.assertIn(
            "homeassistant/binary_sensor/frigate_assistants/watch_garage/config", topics
        )
        self.dispatcher.publish_mqtt_absolute.reset_mock()

        self.config = make_config({"enabled": False})
        self.svc._sync_discovery()
        removed = [
            c.args[0]
            for c in self.dispatcher.publish_mqtt_absolute.call_args_list
            if c.args[1] == ""
        ]
        self.assertEqual(len(removed), 6)


if __name__ == "__main__":
    unittest.main()
