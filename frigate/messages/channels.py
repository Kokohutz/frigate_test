"""Sends messages to phones and messengers.

Nothing secret may get into the logs or onto a page. A Telegram bot's token is part of
the address that's asked, and webhooks are secret as a whole. So errors never contain
an address, and whatever a service answers is cleaned first.
"""

import base64
import html
import ipaddress
import json
import logging
import re
import socket
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any
from urllib.parse import quote, urlsplit

import requests

from frigate.config.messages import ChannelEnum, ChannelsConfig, TelegramConfig

# seconds to connect, and to wait for each piece of the answer
TIMEOUT = (5, 20)
# seconds to wait if a service got too many messages but doesn't say until when
SOME_REST = 30.0
LONGEST_REST = 60 * 60.0
LONGEST_REASON = 200

TELEGRAM = "https://api.telegram.org"
TELEGRAM_CAPTION = 1024
TELEGRAM_TEXT = 4096
DISCORD_TEXT = 2000
# In bytes, a bit less than what it takes. With a picture, the text is a part of the
# address, which can't be as long everywhere
NTFY_TEXT = 4000
NTFY_CAPTION = 1000

OPEN = "Open in Frigate"

# With debug logs, urllib3 writes down each address that's asked
_asking = threading.local()
logging.getLogger("urllib3.connectionpool").addFilter(
    lambda record: not getattr(_asking, "is_secret", False)
)


@dataclass(frozen=True)
class Message:
    title: str
    text: str
    # when it happened
    time: float
    # what it's about: a rule, a problem, a test or something from the assistants
    kind: str = "rule"
    camera: str | None = None
    # every camera that it tells about. Not everybody may see all of them
    cameras: tuple[str, ...] = ()
    picture: bytes | None = None
    # where Frigate serves the picture, for browsers
    picture_path: str = ""
    # the page that shows more about it, such as /review
    page: str = ""
    # more for programs
    facts: Mapping[str, Any] = field(default_factory=dict)


class Trouble(str, Enum):
    """Why a message wasn't sent."""

    # it isn't reachable, or doesn't answer in time
    unreachable = "unreachable"
    # its certificate isn't valid
    untrusted = "untrusted"
    # that's no address
    address = "address"
    # it doesn't accept the message, like after a token was revoked
    refused = "refused"
    # it has a problem itself
    broken = "broken"
    # it got too many messages
    busy = "busy"
    # it isn't set up
    missing = "missing"
    # it's outside of the own network, and Frigate may not contact anybody there
    offline = "offline"
    # it couldn't be sent for so long that others were more important
    late = "late"


class NotSent(Exception):
    """A message couldn't be sent."""

    def __init__(
        self,
        trouble: Trouble,
        detail: str = "",
        retry_after: float | None = None,
        new_chat: str | None = None,
    ) -> None:
        """Note why.

        Args:
            trouble: What the problem is
            detail: What the service says about it
            retry_after: For how many seconds it wants a rest before it's asked again,
                None if it can't work until somebody changes something
            new_chat: The number that a chat has now
        """
        super().__init__(trouble.value)
        self.trouble = trouble
        self.detail = detail
        self.retry_after = retry_after
        self.new_chat = new_chat


class Suspended(Exception):
    """Nobody wants to get messages about this camera this way for a while."""


def is_ready(channels: ChannelsConfig, channel: ChannelEnum) -> bool:
    """Tell whether everything is set that a messenger needs."""
    match channel:
        case ChannelEnum.telegram:
            return bool(channels.telegram.bot_token and channels.telegram.chat_id)
        case ChannelEnum.discord:
            return bool(channels.discord.webhook_url)
        case ChannelEnum.slack:
            return bool(channels.slack.webhook_url)
        case ChannelEnum.ntfy:
            return bool(channels.ntfy.url and channels.ntfy.topic)
        case ChannelEnum.webhook:
            return bool(channels.webhook.url)
        case ChannelEnum.push:
            return True


def is_nearby(url: str) -> bool:
    """Tell whether an address leads to the own network, and nowhere else.

    Raises:
        NotSent: If it can't be found out
    """
    try:
        host = urlsplit(url).hostname
        found = {str(one[4][0]) for one in socket.getaddrinfo(host, None)}
    except OSError:
        raise NotSent(Trouble.unreachable, retry_after=0) from None
    except ValueError:
        raise NotSent(Trouble.address) from None

    return not any(ipaddress.ip_address(one.split("%")[0]).is_global for one in found)


def send(
    session: requests.Session,
    channels: ChannelsConfig,
    channel: ChannelEnum,
    message: Message,
    address: str,
) -> None:
    """Send a message through one of the messengers.

    Args:
        session: Keeps the connections
        channels: How to reach them
        channel: Which one
        message: What to send
        address: Frigate's own address for the link in the message, or nothing

    Raises:
        NotSent: If that didn't work
    """
    if not is_ready(channels, channel):
        raise NotSent(Trouble.missing)

    link = f"{address}{message.page}" if address and message.page else ""
    write = _WRITERS[channel]

    try:
        ask(session, **write(channels, message, link))
    except NotSent as error:
        if error.new_chat:
            # Telegram gives a group another number when it grows
            telegram = TelegramConfig(
                bot_token=channels.telegram.bot_token, chat_id=error.new_chat
            )
            channels = channels.model_copy(update={"telegram": telegram})
        elif error.trouble == Trouble.refused and message.picture:
            # some don't take pictures, or not this one. The text matters most
            message = replace(message, picture=None)
        else:
            raise

        ask(session, **write(channels, message, link))


def ask(
    session: requests.Session, url: str, secrets: tuple[str | None, ...], **data: Any
) -> requests.Response:
    """Send something to a service.

    Args:
        session: Keeps the connections
        url: Its address
        secrets: What may not be shown, even if the service repeats it
        data: What to send

    Raises:
        NotSent: If it didn't accept that
    """
    _asking.is_secret = True

    # the errors aren't shown, because they contain the address
    try:
        # only where somebody has set it to, not where that may lead
        response = session.post(url, timeout=TIMEOUT, allow_redirects=False, **data)
    except requests.exceptions.SSLError:
        raise NotSent(Trouble.untrusted, retry_after=0) from None
    except ValueError:
        raise NotSent(Trouble.address) from None
    except requests.RequestException:
        raise NotSent(Trouble.unreachable, retry_after=0) from None
    finally:
        _asking.is_secret = False

    if is_accepted(response):
        return response

    raise explain(response, secrets)


def is_accepted(response: requests.Response) -> bool:
    """Tell whether a service has taken something. Redirects are never followed."""
    return 200 <= response.status_code < 300


def explain(response: requests.Response, secrets: tuple[str | None, ...]) -> NotSent:
    """Get why a service hasn't accepted something."""
    detail = f"{response.status_code}: {_get_reason(response, secrets)}".rstrip(": ")

    if response.status_code == 429:
        return NotSent(Trouble.busy, detail, _get_rest(response))

    if response.status_code >= 500 or response.status_code == 408:
        return NotSent(Trouble.broken, detail, 0)

    parameters = _get_answer(response).get("parameters")
    new_chat = (
        parameters.get("migrate_to_chat_id") if isinstance(parameters, dict) else None
    )
    return NotSent(
        Trouble.refused, detail, new_chat=str(new_chat) if new_chat else None
    )


def _get_answer(response: requests.Response) -> dict[str, Any]:
    try:
        answer = response.json()
    except ValueError:
        return {}

    return answer if isinstance(answer, dict) else {}


def _get_reason(response: requests.Response, secrets: tuple[str | None, ...]) -> str:
    """Get what a service says about a problem, without anything that's secret."""
    answer = _get_answer(response)
    reason = next(
        (
            answer[key]
            for key in ("description", "message", "error")
            if isinstance(answer.get(key), str)
        ),
        # a page for people isn't worth showing
        "" if "<" in response.text else response.text,
    )

    for secret in secrets:
        if secret:
            reason = reason.replace(secret, "***")

    # the rest of an address may be just as secret
    reason = re.sub(r"https?://\S+", "***", " ".join(reason.split()))
    return reason[:LONGEST_REASON] or response.reason or ""


def _get_rest(response: requests.Response) -> float:
    """Get how many seconds a service wants to have a rest."""
    answer = _get_answer(response)
    parameters = answer.get("parameters")

    for wait in (
        # Telegram, Discord and everybody else
        parameters.get("retry_after") if isinstance(parameters, dict) else None,
        answer.get("retry_after"),
        response.headers.get("retry-after"),
    ):
        try:
            return min(LONGEST_REST, max(1.0, float(wait)))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            pass

    return SOME_REST


def _shorten(text: str, length: int) -> str:
    return text if len(text) <= length else f"{text[: max(0, length - 1)]}…"


def _for_telegram(
    channels: ChannelsConfig, message: Message, link: str
) -> dict[str, Any]:
    token = str(channels.telegram.bot_token)
    limit = TELEGRAM_CAPTION if message.picture else TELEGRAM_TEXT
    # it counts what people see, so without the marks
    room = limit - len(message.title) - len(OPEN) - 2
    text = f"<b>{html.escape(message.title)}</b>\n" + html.escape(
        _shorten(message.text, room)
    )

    if link:
        text += f'\n<a href="{html.escape(link)}">{OPEN}</a>'

    request: dict[str, Any] = {
        "secrets": (token, channels.telegram.chat_id),
        "data": {"chat_id": channels.telegram.chat_id, "parse_mode": "HTML"},
    }

    if message.picture:
        request["url"] = f"{TELEGRAM}/bot{token}/sendPhoto"
        request["data"]["caption"] = text
        request["files"] = {"photo": ("picture.jpg", message.picture, "image/jpeg")}
    else:
        request["url"] = f"{TELEGRAM}/bot{token}/sendMessage"
        request["data"]["text"] = text
        # there's nothing to see for Telegram
        request["data"]["link_preview_options"] = '{"is_disabled": true}'

    return request


def _for_discord(
    channels: ChannelsConfig, message: Message, link: str
) -> dict[str, Any]:
    url = str(channels.discord.webhook_url)

    def plain(text: str) -> str:
        return re.sub(r"([\\*_~`|>\[\]#-])", r"\\\1", text)

    ending = f"\n[{OPEN}](<{link}>)" if link else ""
    text = f"**{plain(message.title)}**\n{plain(message.text)}"
    content = {
        "content": _shorten(text, DISCORD_TEXT - len(ending)) + ending,
        # nobody gets called by a name like @everyone
        "allowed_mentions": {"parse": []},
    }

    if message.picture is None:
        return {"url": url, "secrets": (url,), "json": content}

    return {
        "url": url,
        "secrets": (url,),
        "data": {"payload_json": json.dumps(content)},
        "files": {"files[0]": ("picture.jpg", message.picture, "image/jpeg")},
    }


def _for_slack(channels: ChannelsConfig, message: Message, link: str) -> dict[str, Any]:
    url = str(channels.slack.webhook_url)

    def plain(text: str) -> str:
        return html.escape(text, quote=False)

    text = f"*{plain(message.title)}*\n{plain(message.text)}"

    if link:
        text += f"\n<{plain(link)}|{OPEN}>"

    return {"url": url, "secrets": (url,), "json": {"text": text}}


def _for_ntfy(channels: ChannelsConfig, message: Message, link: str) -> dict[str, Any]:
    ntfy = channels.ntfy
    topic = str(ntfy.topic)
    limit = NTFY_CAPTION if message.picture else NTFY_TEXT
    text = message.text.encode()[:limit].decode(errors="ignore")
    # not as headers, since those can't have every letter
    params = {"title": message.title}
    headers = {}

    if link:
        params["click"] = link

    if message.picture:
        params |= {"message": text, "filename": "picture.jpg"}

    if ntfy.token:
        headers["Authorization"] = f"Bearer {ntfy.token}"

    return {
        "url": f"{ntfy.url.rstrip('/')}/{quote(topic, safe='')}",
        "secrets": (topic, ntfy.token),
        "params": params,
        "headers": headers,
        "data": message.picture or text.encode(),
    }


def _for_webhook(
    channels: ChannelsConfig, message: Message, link: str
) -> dict[str, Any]:
    url = str(channels.webhook.url)
    content = {
        "source": "frigate",
        "kind": message.kind,
        "title": message.title,
        "message": message.text,
        "camera": message.camera,
        "time": message.time,
        "url": link or message.page,
        **message.facts,
    }

    if message.picture:
        picture = base64.b64encode(message.picture).decode()
        content["picture"] = f"data:image/jpeg;base64,{picture}"

    return {"url": url, "secrets": (url,), "json": content}


_WRITERS: dict[
    ChannelEnum, Callable[[ChannelsConfig, Message, str], dict[str, Any]]
] = {
    ChannelEnum.telegram: _for_telegram,
    ChannelEnum.discord: _for_discord,
    ChannelEnum.slack: _for_slack,
    ChannelEnum.ntfy: _for_ntfy,
    ChannelEnum.webhook: _for_webhook,
}
