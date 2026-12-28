"""Shows the cameras in Home Assistant, with what they see and their switches."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .bridge import HomeAssistantBridge

_bridge: "HomeAssistantBridge | None" = None


def set_bridge(bridge: "HomeAssistantBridge | None") -> None:
    global _bridge
    _bridge = bridge


def get_bridge() -> "HomeAssistantBridge | None":
    return _bridge
