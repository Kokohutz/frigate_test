"""Tests for picking up push subscriptions registered while Frigate runs."""

import threading
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from peewee import SqliteDatabase

from frigate.comms.webpush import WebPushClient
from frigate.models import User

FIRST = {"endpoint": "https://push.example.com/first", "keys": {}}
LATER = {"endpoint": "https://push.example.com/later", "keys": {}}


def fake_pushers(user, tokens):
    return [f"{user}:{t['endpoint']}" for t in tokens]


class TestSubscriptionSync(unittest.TestCase):
    def setUp(self):
        self.db = SqliteDatabase(":memory:")
        self.enterContext(self.db.bind_ctx([User]))
        self.db.create_tables([User])
        User.create(username="admin", password_hash="x", notification_tokens=[FIRST])

        self.enterContext(
            patch("frigate.comms.webpush._build_web_pushers", side_effect=fake_pushers)
        )

        client = WebPushClient.__new__(WebPushClient)
        client.web_pushers = {"admin": fake_pushers("admin", [FIRST])}
        client.subscription_snapshot = {"admin": [FIRST]}
        client.last_subscription_sync = float("-inf")
        client.registration_lock = threading.Lock()
        client.refresh = 10**12
        client.claim_headers = {"https://push.example.com": {}}
        client._refresh_user_cameras = MagicMock()
        self.client = client

    def tearDown(self):
        self.db.close()

    def test_subscription_added_after_start_is_used(self):
        User.update(notification_tokens=[FIRST, LATER]).execute()

        self.client._sync_subscriptions()

        self.assertEqual(
            self.client.web_pushers["admin"],
            [
                "admin:https://push.example.com/first",
                "admin:https://push.example.com/later",
            ],
        )
        # claims are re-signed so a new push service has one
        self.assertEqual(self.client.refresh, 0)
        self.client._refresh_user_cameras.assert_called_once()

    def test_new_and_deleted_users_follow_the_database(self):
        User.create(username="bob", password_hash="x", notification_tokens=[LATER])
        User.delete().where(User.username == "admin").execute()

        self.client._sync_subscriptions()

        self.assertEqual(
            self.client.web_pushers, {"bob": ["bob:https://push.example.com/later"]}
        )

    def test_unchanged_subscriptions_keep_their_pushers(self):
        before = self.client.web_pushers

        self.client._sync_subscriptions()

        self.assertIs(self.client.web_pushers, before)
        self.assertEqual(self.client.refresh, 10**12)

    def test_reads_are_throttled(self):
        self.client._sync_subscriptions()
        User.update(notification_tokens=[FIRST, LATER]).execute()

        self.client._sync_subscriptions()

        self.assertEqual(len(self.client.web_pushers["admin"]), 1)

    def test_swap_does_not_disturb_a_sender_mid_loop(self):
        User.create(username="bob", password_hash="x", notification_tokens=[LATER])
        seen = []

        for user in self.client.web_pushers:
            self.client._sync_subscriptions()
            seen.append(user)

        self.assertEqual(seen, ["admin"])
        self.assertIn("bob", self.client.web_pushers)


class TestAssistantNotificationType(unittest.TestCase):
    def _client(self):
        client = WebPushClient.__new__(WebPushClient)
        client.config = SimpleNamespace(cameras={"front_door": SimpleNamespace()})
        client.web_pushers = {"admin": []}
        client.user_cameras = {"admin": {"front_door"}}
        client.check_registrations = MagicMock()
        client.cleanup_registrations = MagicMock()
        client.send_push_notification = MagicMock()
        return client

    def test_watch_message_has_no_mark_reviewed_action(self):
        client = self._client()

        client.send_assistant_notification(
            {"kind": "watch", "title": "t", "message": "m", "camera": "front_door"}
        )

        kwargs = client.send_push_notification.call_args.kwargs
        self.assertEqual(kwargs["notification_type"], "assistant")
        self.assertEqual(kwargs["payload"], {})

    def test_alert_second_look_can_be_marked_reviewed(self):
        client = self._client()

        client.send_assistant_notification(
            {
                "kind": "alert",
                "title": "t",
                "message": "m",
                "camera": "front_door",
                "review_id": "1700000000.0-abc",
            }
        )

        kwargs = client.send_push_notification.call_args.kwargs
        self.assertEqual(kwargs["notification_type"], "alert")
        self.assertEqual(kwargs["payload"], {"after": {"id": "1700000000.0-abc"}})


if __name__ == "__main__":
    unittest.main()
