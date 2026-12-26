"""Finds out which chats a Telegram bot can send messages to."""

from typing import Any, NamedTuple

import requests

from frigate.messages import channels

# somebody has removed the bot from a group, or blocked it
GONE = ("left", "kicked")


class Chat(NamedTuple):
    id: str
    name: str


class Bot(NamedTuple):
    # what it's called when somebody searches for it, without the @
    name: str
    chats: list[Chat]


def find_chats(session: requests.Session, token: str) -> Bot:
    """Get who has written to a bot or added it to a group lately.

    A bot can't write to anybody who hasn't done that first.

    Args:
        session: Keeps the connection
        token: The bot's secret token

    Raises:
        channels.NotSent: If Telegram doesn't answer that
    """

    def ask(what: str) -> Any:
        url = f"{channels.TELEGRAM}/bot{token}/{what}"
        response = channels.ask(session, url, (token,))

        try:
            return response.json()["result"]
        except (ValueError, KeyError, TypeError):
            raise channels.NotSent(channels.Trouble.broken) from None

    name = ask("getMe")["username"]
    found: dict[str, Chat] = {}

    for update in ask("getUpdates"):
        for kind in ("message", "channel_post", "my_chat_member"):
            if kind not in update:
                continue

            chat = update[kind]["chat"]
            id = str(chat["id"])
            # the ones who wrote last come first
            found.pop(id, None)
            status = update[kind].get("new_chat_member", {}).get("status")

            if status not in GONE:
                found[id] = Chat(id, _get_name(chat))

    return Bot(name, list(reversed(found.values())))


def _get_name(chat: dict[str, Any]) -> str:
    names = [chat.get("first_name"), chat.get("last_name")]
    return (
        chat.get("title")
        or " ".join(filter(None, names))
        or chat.get("username")
        or str(chat["id"])
    )
