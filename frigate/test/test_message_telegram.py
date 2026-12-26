"""Tests for finding the chats that a Telegram bot can write to."""

import unittest
from typing import Any

from frigate.messages.channels import NotSent, Trouble
from frigate.messages.telegram import Bot, Chat, find_chats
from frigate.test.test_message_channels import TOKEN, ChannelTest


class TestFindingChats(ChannelTest):
    def find(self, *updates: dict[str, Any]) -> list[Chat]:
        self.server.answer(200, {"ok": True, "result": {"username": "home_bot"}})
        self.server.answer(200, {"ok": True, "result": list(updates)})
        return find_chats(self.session, TOKEN).chats

    def test_who_has_written(self) -> None:
        anna = {"id": 7, "type": "private", "first_name": "Anna", "last_name": "B"}
        family = {"id": -100, "type": "supergroup", "title": "Family"}
        channel = {"id": -200, "type": "channel", "title": "News"}
        nameless = {"id": 9, "type": "private", "username": "x"}

        self.assertEqual(
            self.find(
                {"update_id": 1, "message": {"chat": anna, "text": "/start"}},
                {"update_id": 2, "channel_post": {"chat": channel}},
                {"update_id": 3, "message": {"chat": nameless}},
                {"update_id": 4, "edited_message": {"chat": {"id": 1}}},
                {
                    "update_id": 5,
                    "my_chat_member": {
                        "chat": family,
                        "new_chat_member": {"status": "member"},
                    },
                },
                {"update_id": 6, "message": {"chat": anna, "text": "Hello"}},
            ),
            # who wrote last is the one that's looked for
            [
                Chat("7", "Anna B"),
                Chat("-100", "Family"),
                Chat("9", "x"),
                Chat("-200", "News"),
            ],
        )
        self.assertEqual(
            [request["path"] for request in self.server.asked],
            [f"/bot{TOKEN}/getMe", f"/bot{TOKEN}/getUpdates"],
        )

    def test_where_it_was_removed(self) -> None:
        family = {"id": -100, "title": "Family"}

        def change(status: str) -> dict[str, Any]:
            return {
                "my_chat_member": {
                    "chat": family,
                    "new_chat_member": {"status": status},
                }
            }

        self.assertEqual(self.find(change("member"), change("kicked")), [])
        self.assertEqual(self.find(change("member"), change("left")), [])
        self.assertEqual(
            self.find(change("left"), change("member")), [Chat("-100", "Family")]
        )

    def test_nobody_has(self) -> None:
        self.server.answer(200, {"ok": True, "result": {"username": "home_bot"}})
        self.server.answer(200, {"ok": True, "result": []})
        self.assertEqual(find_chats(self.session, TOKEN), Bot("home_bot", []))

    def test_a_wrong_token(self) -> None:
        self.server.answer(401, {"ok": False, "description": "Unauthorized"})

        with self.assertRaises(NotSent) as caught:
            find_chats(self.session, TOKEN)

        self.assertEqual(caught.exception.trouble, Trouble.refused)
        self.assertEqual(caught.exception.detail, "401: Unauthorized")

    def test_something_else_answers(self) -> None:
        """Like the page of a hotel's Wi-Fi."""
        for answer in ("<html>", "[]", '{"ok": true}', "7"):
            with self.subTest(answer):
                self.server.answer(200, answer)

                with self.assertRaises(NotSent) as caught:
                    find_chats(self.session, TOKEN)

                self.assertEqual(caught.exception.trouble, Trouble.broken)


if __name__ == "__main__":
    unittest.main()
