"""Deliver assistant messages to web push, MQTT and chat services.

Credentials for Telegram, Slack, Discord and the webhook come from
``event_router.sinks`` so they are configured in one place. They are never
logged: a Telegram bot URL embeds the token and webhook URLs embed their
secret, so errors are reported by channel name and exception type only.
"""

import json
import logging
from dataclasses import dataclass, field
from typing import Any

import requests

from frigate.config import FrigateConfig
from frigate.config.assistants import AssistantChannelEnum

logger = logging.getLogger(__name__)

HTTP_TIMEOUT = 10
TELEGRAM_CAPTION_LIMIT = 1024
TELEGRAM_TEXT_LIMIT = 4096


@dataclass
class AssistantMessage:
    kind: str
    title: str
    message: str
    camera: str | None = None
    # every camera the message describes; push only reaches users allowed to see all of them
    cameras: list[str] = field(default_factory=list)
    image: bytes | None = None
    image_url: str = ""
    url: str = ""
    # set for a second look at an alert, so the push can offer "Mark as reviewed"
    review_id: str = ""

    def as_text(self) -> str:
        return f"{self.title}\n{self.message}" if self.title else self.message


def channel_ready(config: FrigateConfig, channel: AssistantChannelEnum) -> bool:
    """Whether a channel has what it needs to send."""
    sinks = config.event_router.sinks
    if channel == AssistantChannelEnum.push:
        # same condition Frigate uses to start its web push client
        return any(
            c.enabled and c.notifications.enabled_in_config
            for c in config.cameras.values()
        )
    if channel == AssistantChannelEnum.telegram:
        return bool(sinks.telegram.bot_token and sinks.telegram.chat_id)
    if channel == AssistantChannelEnum.slack:
        return bool(sinks.slack.webhook_url)
    if channel == AssistantChannelEnum.discord:
        return bool(sinks.discord.webhook_url)
    return bool(sinks.webhook.url)


class Notifier:
    def __init__(self, dispatcher: Any, session: requests.Session | None = None):
        self.dispatcher = dispatcher
        self.session = session or requests.Session()

    def send(self, config: FrigateConfig, msg: AssistantMessage) -> list[str]:
        """Send to every configured channel; return the channels that accepted it."""
        delivered: list[str] = []

        for channel in config.assistants.channels:
            if not channel_ready(config, channel):
                continue
            try:
                getattr(self, f"_send_{channel.value}")(config, msg)
                delivered.append(channel.value)
            except Exception as e:  # noqa: BLE001 - one channel must not stop the rest
                logger.warning(
                    "Assistant message to %s failed: %s",
                    channel.value,
                    type(e).__name__,
                )

        return delivered

    def _send_push(self, config: FrigateConfig, msg: AssistantMessage) -> None:
        payload = {
            "kind": msg.kind,
            "title": msg.title,
            "message": msg.message,
            "camera": msg.camera,
            "cameras": msg.cameras or ([msg.camera] if msg.camera else []),
            "image": msg.image_url,
            "url": msg.url,
            "review_id": msg.review_id,
        }
        self.dispatcher.publish_local("assistant_notification", json.dumps(payload))

    def _send_telegram(self, config: FrigateConfig, msg: AssistantMessage) -> None:
        sink = config.event_router.sinks.telegram
        base = f"https://api.telegram.org/bot{sink.bot_token}"
        text = msg.as_text()

        if msg.image:
            resp = self.session.post(
                f"{base}/sendPhoto",
                data={
                    "chat_id": sink.chat_id,
                    "caption": text[:TELEGRAM_CAPTION_LIMIT],
                },
                files={"photo": ("frame.jpg", msg.image, "image/jpeg")},
                timeout=HTTP_TIMEOUT,
            )
        else:
            resp = self.session.post(
                f"{base}/sendMessage",
                json={"chat_id": sink.chat_id, "text": text[:TELEGRAM_TEXT_LIMIT]},
                timeout=HTTP_TIMEOUT,
            )
        resp.raise_for_status()

    def _send_slack(self, config: FrigateConfig, msg: AssistantMessage) -> None:
        text = f"*{msg.title}*\n{msg.message}" if msg.title else msg.message
        resp = self.session.post(
            config.event_router.sinks.slack.webhook_url,
            json={"text": text},
            timeout=HTTP_TIMEOUT,
        )
        resp.raise_for_status()

    def _send_discord(self, config: FrigateConfig, msg: AssistantMessage) -> None:
        url = config.event_router.sinks.discord.webhook_url
        content = (f"**{msg.title}**\n{msg.message}" if msg.title else msg.message)[
            :2000
        ]

        if msg.image:
            resp = self.session.post(
                url,
                data={"payload_json": json.dumps({"content": content})},
                files={"files[0]": ("frame.jpg", msg.image, "image/jpeg")},
                timeout=HTTP_TIMEOUT,
            )
        else:
            resp = self.session.post(
                url, json={"content": content}, timeout=HTTP_TIMEOUT
            )
        resp.raise_for_status()

    def _send_webhook(self, config: FrigateConfig, msg: AssistantMessage) -> None:
        resp = self.session.post(
            config.event_router.sinks.webhook.url,
            json={
                "source": "frigate-assistants",
                "kind": msg.kind,
                "title": msg.title,
                "message": msg.message,
                "camera": msg.camera,
                "url": msg.url,
            },
            timeout=HTTP_TIMEOUT,
        )
        resp.raise_for_status()
