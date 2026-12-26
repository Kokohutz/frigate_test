"""Configuration for the built-in assistants (recaps, watches, alert review, auto clips)."""

import re
from enum import Enum

from pydantic import Field, field_validator

from .base import FrigateBaseModel
from .messages import ChannelEnum, check_hhmm

__all__ = [
    "AlertReviewConfig",
    "AssistantsConfig",
    "AutoClipRuleConfig",
    "AutoClipsConfig",
    "AwaySummaryConfig",
    "DailyRecapConfig",
    "WatchConfig",
    "WatchNotifyEnum",
]

_NAME = re.compile(r"^[a-z0-9_]{1,40}$")


class WatchNotifyEnum(str, Enum):
    change = "change"
    yes = "yes"
    never = "never"


class DailyRecapConfig(FrigateBaseModel):
    enabled: bool = Field(default=False, title="Send a daily recap")
    time: str = Field(
        default="07:30",
        title="Recap time",
        description="Local time (HH:MM) the recap of the previous 24 hours is sent.",
    )
    cameras: list[str] = Field(
        default_factory=list,
        title="Cameras",
        description="Cameras to include. Empty means all cameras.",
    )
    use_model: bool = Field(
        default=True,
        title="Write the recap with the AI model",
        description="When off, or when no model is configured, the recap is a plain count of alerts and detections that needs no model.",
    )

    _validate_time = field_validator("time")(check_hhmm)


class AwaySummaryConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=False,
        title="Summarize what happened while away",
        description="Turn away mode on when you leave (from Home Assistant presence or the UI). When it turns off, you get a summary of everything since.",
    )
    use_model: bool = Field(default=True, title="Write the summary with the AI model")


class AlertReviewConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=False,
        title="Second opinion on alerts",
        description="Ask the vision model to look at each new alert and say whether it is real or a false alarm.",
    )
    labels: list[str] = Field(
        default_factory=lambda: ["person"],
        title="Labels",
        description="Only check alerts that include one of these labels. Empty means every alert.",
    )
    auto_mark_reviewed: bool = Field(
        default=False,
        title="Mark false alarms as reviewed",
        description="When the model is confident an alert is a false alarm, mark it reviewed for every user.",
    )
    min_confidence: float = Field(
        default=0.8,
        ge=0.5,
        le=1.0,
        title="Confidence needed to mark reviewed",
    )
    notify_real: bool = Field(
        default=False,
        title="Notify about confirmed alerts",
        description="Send a notification with the model's description when it confirms an alert is real.",
    )


class WatchConfig(FrigateBaseModel):
    name: str = Field(title="Name", description="Lowercase letters, digits and _ .")
    camera: str = Field(title="Camera")
    question: str = Field(
        title="Question",
        description="A yes/no question about the scene, for example 'Is the garage door open?'.",
        min_length=3,
        max_length=300,
    )
    enabled: bool = Field(default=True, title="Enabled")
    interval_minutes: int = Field(
        default=15,
        ge=1,
        le=1440,
        title="Check every (minutes)",
    )
    skip_unchanged: bool = Field(
        default=True,
        title="Skip when nothing changed",
        description="Compare a tiny copy of the frame with the last check and skip the model call when the scene looks the same. The previous answer is kept.",
    )
    notify: WatchNotifyEnum = Field(
        default=WatchNotifyEnum.change,
        title="Notify when",
        description="change: when the answer flips; yes: every time the answer is yes; never: only update Home Assistant.",
    )
    active_from: str = Field(default="", title="Active from (HH:MM)")
    active_to: str = Field(default="", title="Active until (HH:MM)")

    _validate_times = field_validator("active_from", "active_to")(check_hhmm)

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        if not _NAME.match(value):
            raise ValueError("name must be 1-40 lowercase letters, digits or _")
        return value


class AutoClipRuleConfig(FrigateBaseModel):
    name: str = Field(title="Name")
    cameras: list[str] = Field(default_factory=list, title="Cameras")
    labels: list[str] = Field(default_factory=list, title="Labels")
    zones: list[str] = Field(default_factory=list, title="Zones")
    padding_seconds: int = Field(default=5, ge=0, le=120, title="Padding (seconds)")
    enabled: bool = Field(default=True, title="Enabled")

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        if not _NAME.match(value):
            raise ValueError("name must be 1-40 lowercase letters, digits or _")
        return value


class AutoClipsConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=False,
        title="Save clips automatically",
        description="Export a clip of every tracked object that matches a rule. Uses no AI model.",
    )
    rules: list[AutoClipRuleConfig] = Field(default_factory=list, title="Rules")
    max_gb: float = Field(
        default=10,
        gt=0,
        title="Room for clips (GB)",
        description="When the automatic clips take more than this, the oldest are deleted. Clips that are taken out of their case are kept.",
    )
    keep_days: int | None = Field(
        default=None,
        ge=1,
        title="Keep clips for (days)",
        description="Delete automatic clips that are older than this, too.",
    )


class AssistantsConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=False,
        title="Enable assistants",
        description="Master switch. When off, no assistant runs and no AI model is called.",
    )
    low_power: bool = Field(
        default=True,
        title="Low power mode",
        description="For small machines: smaller images, skip unchanged scenes, and pause camera checks while the CPU is busy.",
    )
    busy_cpu_percent: int = Field(
        default=85,
        ge=30,
        le=100,
        title="Pause checks above CPU %",
        description="In low power mode, camera checks wait while overall CPU use is above this.",
    )
    max_model_calls_per_day: int = Field(
        default=200,
        ge=0,
        le=100000,
        title="Daily limit on AI model calls",
        description="Hard cap across all assistants. 0 means the assistants never call a model.",
    )
    channels: list[ChannelEnum] = Field(
        default_factory=lambda: [ChannelEnum.push],
        title="Send notifications to",
        description="These are set up under messages.channels. Results are always published to MQTT.",
    )
    home_assistant_discovery: bool = Field(
        default=True,
        title="Home Assistant discovery",
        description="Publish MQTT discovery so watches, away mode and recaps appear as Home Assistant entities.",
    )
    daily_recap: DailyRecapConfig = Field(default_factory=DailyRecapConfig)
    away_summary: AwaySummaryConfig = Field(default_factory=AwaySummaryConfig)
    alert_review: AlertReviewConfig = Field(default_factory=AlertReviewConfig)
    watches: list[WatchConfig] = Field(default_factory=list, title="Watches")
    auto_clips: AutoClipsConfig = Field(default_factory=AutoClipsConfig)

    @field_validator("watches")
    @classmethod
    def _unique_watch_names(cls, value: list[WatchConfig]) -> list[WatchConfig]:
        names = [w.name for w in value]
        if len(names) != len(set(names)):
            raise ValueError("watch names must be unique")
        return value
