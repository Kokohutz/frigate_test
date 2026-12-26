"""Messages: tells people what they want to know about."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from frigate.messages.messenger import Messenger

_messenger: "Messenger | None" = None


def set_messenger(messenger: "Messenger | None") -> None:
    """Make the messenger of this Frigate known to its web server."""
    global _messenger
    _messenger = messenger


def get_messenger() -> "Messenger | None":
    """Get the messenger, None while Frigate is starting."""
    return _messenger
