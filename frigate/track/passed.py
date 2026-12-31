"""What happens with objects in frames that the server leaves out.

A camera may rest while a viewing device follows what moves there. The server only looks at
a frame every few seconds then, and only these are published for reviews and recordings.
What somebody did between two of them comes along with the next one.
"""

from typing import Any, TypedDict

from frigate.review.types import SeverityEnum


class Passed(TypedDict):
    """What has happened with an object since the last frame that was published."""

    # the highest severity that it had, since when, and the zones that it was in then
    severity: SeverityEnum | None
    since: float | None
    zones: list[str]
    # where it was in each frame in which it moved
    boxes: list[tuple[int, int, int, int]]


def visited_zones(obj: dict[str, Any]) -> list[str]:
    """The zones that a published object is in, or was in since the last frame."""
    passed: Passed | None = obj.get("passed")
    zones: list[str] = obj["current_zones"]
    return zones + [
        zone for zone in (passed["zones"] if passed else []) if zone not in zones
    ]
