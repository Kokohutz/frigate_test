"""Gather activity for a period and turn it into a recap, with or without a model."""

import json
from collections import Counter
from collections.abc import Collection
from datetime import datetime
from typing import Any

from frigate.habits.keeper import tell
from frigate.models import ReviewSegment

MAX_ITEMS = 80
MAX_UNUSUAL = 10


def _labels(data: dict[str, Any]) -> list[str]:
    labels = [str(o).replace("-verified", "") for o in data.get("objects", [])]
    labels += [str(a) for a in data.get("audio", [])]
    return sorted(set(labels))


def collect_activity(
    start: float,
    end: float,
    cameras: list[str],
    friendly: dict[str, str],
    accepted: Collection[str] = (),
) -> dict[str, Any]:
    """Summarize review segments that overlap [start, end] on the given cameras.

    Objects that users have called normal aren't unusual.
    """
    rows = (
        ReviewSegment.select(
            ReviewSegment.camera,
            ReviewSegment.start_time,
            ReviewSegment.end_time,
            ReviewSegment.severity,
            ReviewSegment.data,
        )
        .where(
            (ReviewSegment.camera << cameras)
            & (ReviewSegment.start_time < end)
            & (ReviewSegment.end_time.is_null(True) | (ReviewSegment.end_time > start))
        )
        .order_by(ReviewSegment.start_time.asc())
        .dicts()
        .iterator()
    )

    severity: Counter[str] = Counter()
    by_camera: Counter[str] = Counter()
    by_label: Counter[str] = Counter()
    items: list[dict[str, Any]] = []
    unusual: list[dict[str, str]] = []

    for row in rows:
        data = row.get("data") or {}
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except json.JSONDecodeError:
                data = {}

        sev = row.get("severity") or "detection"
        cam = friendly.get(row["camera"], row["camera"])
        labels = _labels(data)
        severity[sev] += 1
        by_camera[cam] += 1
        by_label.update(labels)
        time = datetime.fromtimestamp(float(row["start_time"])).strftime("%a %H:%M")
        unusual += [
            {"time": time, "camera": cam, "what": tell(one)}
            for one in data.get("unusual") or []
            if one["id"] not in accepted
        ]

        if len(items) < MAX_ITEMS:
            item: dict[str, Any] = {
                "time": time,
                "camera": cam,
                "severity": sev,
                "labels": labels,
            }
            zones = data.get("zones") or []
            if zones:
                item["zones"] = zones
            metadata = data.get("metadata")
            if isinstance(metadata, dict) and metadata.get("title"):
                item["title"] = metadata["title"]
            items.append(item)

    return {
        "alerts": severity.get("alert", 0),
        "detections": severity.get("detection", 0),
        "by_camera": dict(by_camera.most_common()),
        "by_label": dict(by_label.most_common()),
        "unusual": unusual[:MAX_UNUSUAL],
        "items": items,
    }


def plain_recap(activity: dict[str, Any], period: str) -> str:
    """A recap that needs no model: counts and the busiest cameras."""
    alerts = activity["alerts"]
    detections = activity["detections"]

    if alerts == 0 and detections == 0:
        return f"Nothing was recorded {period}."

    parts = [f"{alerts} alert{'s' if alerts != 1 else ''}"]
    parts.append(f"{detections} detection{'s' if detections != 1 else ''}")
    lines = [f"{' and '.join(parts)} {period}."]

    for one in activity["unusual"]:
        lines.append(f"- {one['time']} {one['camera']}: {one['what']}")

    if activity["by_label"]:
        top = ", ".join(f"{n} {label}" for label, n in activity["by_label"].items())
        lines.append(f"Seen: {top}.")
    if activity["by_camera"]:
        busiest = list(activity["by_camera"].items())[:3]
        lines.append(
            "Busiest: " + ", ".join(f"{cam} ({n})" for cam, n in busiest) + "."
        )

    titled = [i for i in activity["items"] if i.get("title")][:5]
    for item in titled:
        lines.append(f"- {item['time']} {item['camera']}: {item['title']}")

    return "\n".join(lines)


def recap_prompt(activity: dict[str, Any], period: str, language: str) -> str:
    return (
        "You write short recaps for the owner of a home security camera system.\n"
        f"Summarize the activity {period} in at most 6 short lines, in {language}.\n"
        "Lead with anything unusual or that needs attention, then routine activity "
        "(deliveries, residents coming and going, passing cars) in one line. "
        "What the data lists as unusual hardly ever happens in front of that camera. "
        "Use the times given. Do not invent details that are not in the data. "
        "If nothing notable happened, say so in one line.\n\n"
        f"Activity data (JSON):\n{json.dumps(activity, ensure_ascii=False)}"
    )
