"""Tests for the settings of the messages."""

import os
import unittest
from typing import Any
from unittest.mock import patch

from pydantic import ValidationError

from frigate.config import MessageRuleConfig, MessagesConfig
from frigate.config.messages import ChannelEnum, ChannelsConfig, TelegramConfig
from frigate.sounds.kinds import SoundEnum
from frigate.test.message_home import make_config


class TestRules(unittest.TestCase):
    def refuse(self, reason: str, **settings: Any) -> None:
        with self.assertRaises(ValidationError) as caught:
            MessageRuleConfig(**{"name": "Rule", "cameras": ["front"], **settings})

        self.assertIn(reason, str(caught.exception))

    def test_a_simple_one(self) -> None:
        rule = MessageRuleConfig(name=" At  the door ")
        self.assertEqual(rule.name, "At the door")
        self.assertTrue(rule.enabled and rule.picture)
        self.assertEqual((rule.pause, rule.channels), (5, [ChannelEnum.push]))

    def test_names(self) -> None:
        self.refuse("a rule needs a name", name="  ")
        self.refuse("at most 80", name="x" * 81)

        with self.assertRaisesRegex(ValidationError, "a name of its own"):
            MessagesConfig(rules=[{"name": "Door"}, {"name": "door"}])

    def test_places(self) -> None:
        MessageRuleConfig(name="Line", cameras=["front"], line="0,0.2,1,0.4")
        MessageRuleConfig(name="Area", cameras=["front"], area="0,0,1,0,1,1")

        self.refuse("a line needs two ends", line="0.1,0.2,0.1,0.2")
        self.refuse("a line needs two ends", line="0.1,0.2,0.3,0.4,0.5,0.6")
        self.refuse("at least three corners", area="0.1,0.2,0.3,0.2")
        self.refuse("could not convert", area="0.1,b,0.3,0.2")
        self.refuse("an x and a y", area="0.1,0.2,0.3")

        for value in ("1.2", "-0.1", "nan", "inf"):
            self.refuse("shares of the picture", area=f"0.1,{value},0.3,0.2,0.4,0.4")

        for cameras in ([], ["front", "yard"]):
            self.refuse("exactly one camera", cameras=cameras, line="0,0,1,1")
            self.refuse("exactly one camera", cameras=cameras, area="0,0,1,1,0,1")

        self.refuse("only one", zones=["gate"], line="0,0,1,1")
        self.refuse("only one", area="0,0,1,1,0,1", line="0,0,1,1")
        self.refuse("nobody can stay on a line", line="0,0,1,1", stays=5)

    def test_times(self) -> None:
        MessageRuleConfig(name="Night", start="22:00", end="06:00", days=["friday"])

        self.refuse("HH:MM", start="24:00", end="06:00")
        self.refuse("HH:MM", start="7:00", end="08:00")
        self.refuse("both a start and an end", start="22:00")
        self.refuse("both a start and an end", end="22:00")
        self.refuse("can't end when it starts", start="22:00", end="22:00")
        self.refuse("it takes a time", nobody=True)
        self.refuse("days", days=["Friday"])

    def test_sounds(self) -> None:
        rule = MessageRuleConfig(
            name="Alarm", sounds=["fire_alarm", "shatter"], start="22:00", end="06:00"
        )
        self.assertEqual(rule.sounds, [SoundEnum.fire_alarm, SoundEnum.shatter])

        self.refuse("sounds", sounds=["thunder"])

        # nobody knows who or what has made them, or where it was
        for other in (
            {"objects": ["dog"]},
            {"names": ["Alex"]},
            {"strangers": True},
            {"looks": ["red"]},
            {"zones": ["gate"]},
            {"line": "0,0,1,1"},
            {"area": "0,0,1,1,0,1"},
            {"stays": 5},
            {"only_unusual": True},
            {"nobody": True, "start": "22:00", "end": "06:00"},
        ):
            self.refuse("a rule about sounds", sounds=["bark"], **other)

    def test_strangers(self) -> None:
        self.assertFalse(MessageRuleConfig(name="Door").strangers)
        self.assertTrue(MessageRuleConfig(name="Door", strangers=True).strangers)

        for other in (
            {"names": ["Alex"]},
            {"nobody": True, "start": "22:00", "end": "06:00"},
        ):
            self.refuse("a rule about strangers", strangers=True, **other)

    def test_looks(self) -> None:
        rule = MessageRuleConfig(name="Door", looks=["red", "pickup", "fox"])
        self.assertEqual(rule.looks, ["red", "pickup", "fox"])
        self.refuse("nobody can tell what looks like shiny", looks=["red", "shiny"])
        # it's often not certain enough, so that it's missing says nothing
        self.refuse(
            "a rule about looks",
            looks=["red"],
            nobody=True,
            start="22:00",
            end="06:00",
        )

    def test_a_camera_that_is_gone_is_no_reason_to_stop(self) -> None:
        """Frigate has to start without it, or the settings can't even be corrected."""
        rule = {"name": "Door", "cameras": ["old"], "zones": ["old"]}
        config = make_config(messages={"rules": [rule]})
        self.assertEqual(config.messages.rules[0].cameras, ["old"])


class TestMessages(unittest.TestCase):
    def test_nothing_is_sent_by_default(self) -> None:
        messages = make_config().messages
        self.assertEqual(messages, MessagesConfig())
        self.assertFalse(any(messages.uses(channel) for channel in ChannelEnum))

    def test_which_channels_are_used(self) -> None:
        def used(**settings: Any) -> list[str]:
            messages = MessagesConfig(**settings)
            return [one.value for one in ChannelEnum if messages.uses(one)]

        rules = [
            {"name": "A", "channels": ["ntfy"]},
            {"name": "B", "channels": ["slack"], "enabled": False},
        ]
        problems = {"channels": ["telegram"]}
        self.assertEqual(used(rules=rules, problems=problems), ["ntfy"])
        problems["enabled"] = True
        self.assertEqual(used(problems=problems), ["telegram"])

    def test_the_address(self) -> None:
        def tidy(address: str) -> str:
            return MessagesConfig(address=address).address

        self.assertEqual(tidy(" https://x.example/ "), "https://x.example")
        self.assertEqual(tidy(""), "")

        for address in ("x.example", "javascript:alert(1)"):
            with self.assertRaises(ValidationError):
                tidy(address)

    def test_the_time_zone(self) -> None:
        self.assertEqual(
            MessagesConfig(timezone=" Europe/Berlin ").timezone, "Europe/Berlin"
        )
        self.assertEqual(MessagesConfig(timezone=" ").timezone, "")

        with self.assertRaises(ValidationError):
            MessagesConfig(timezone="Nowhere")

    def test_what_was_pasted(self) -> None:
        telegram = TelegramConfig(bot_token=" 123:abc \n", chat_id=-100123)
        self.assertEqual((telegram.bot_token, telegram.chat_id), ("123:abc", "-100123"))
        self.assertIsNone(TelegramConfig(bot_token=" ").bot_token)

    def test_secrets_can_be_variables(self) -> None:
        with patch.dict("frigate.util.env.FRIGATE_ENV_VARS", {"FRIGATE_BOT": "abc"}):
            token = TelegramConfig(bot_token="{FRIGATE_BOT}").bot_token

        self.assertEqual(token, "abc")


class TestEventRouter(unittest.TestCase):
    """The service that sent every single detection to messengers is gone, but where
    it sent them to is still known."""

    def channels(self, **settings: Any) -> ChannelsConfig:
        return make_config(**settings).messages.channels

    def test_its_settings(self) -> None:
        channels = self.channels(
            event_router={
                "enabled": True,
                "sinks": {
                    "telegram": {"enabled": True, "bot_token": "a", "chat_id": "4"},
                    "discord": {"webhook_url": "https://discord.example/1"},
                    "webhook": {"url": ""},
                    "s3": {"bucket": "x"},
                },
                "rate_limit": {"per_minute": 3},
                "rules": [{"labels": ["person"], "sinks": ["telegram"]}],
            }
        )
        self.assertEqual(
            channels.model_dump(exclude_defaults=True),
            {
                "telegram": {"bot_token": "a", "chat_id": "4"},
                "discord": {"webhook_url": "https://discord.example/1"},
            },
        )

    def test_its_variables(self) -> None:
        variables = {
            "EVENT_ROUTER_TELEGRAM_TOKEN": "a",
            "EVENT_ROUTER_TELEGRAM_CHAT_ID": "-4",
            "EVENT_ROUTER_WEBHOOK_URL": "http://192.168.1.5/x",
        }

        with patch.dict(os.environ, variables):
            channels = self.channels()

        self.assertEqual(channels.telegram, TelegramConfig(bot_token="a", chat_id="-4"))
        self.assertEqual(channels.webhook.url, "http://192.168.1.5/x")

    def test_new_settings_win(self) -> None:
        config = make_config(
            event_router={"sinks": {"telegram": {"bot_token": "a", "chat_id": "4"}}},
            messages={
                "address": "https://x.example",
                "channels": {"telegram": {"bot_token": "new"}},
            },
        )
        telegram = config.messages.channels.telegram
        self.assertEqual((telegram.bot_token, telegram.chat_id), ("new", "4"))
        self.assertEqual(config.messages.address, "https://x.example")

    def test_something_else_is_there(self) -> None:
        for router in (None, [], {"sinks": None}, {"sinks": {"slack": "x"}}):
            with self.subTest(router):
                self.assertEqual(self.channels(event_router=router), ChannelsConfig())


if __name__ == "__main__":
    unittest.main()
