"""Configuration for going over recordings again."""

from pydantic import Field

from frigate.util.env import EnvString

from .base import FrigateBaseModel

__all__ = ["KaggleConfig", "SecondLookConfig"]


class KaggleConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=False,
        title="Use Kaggle at night",
        description="Every night, a large model on a GPU at Kaggle goes over the recordings that need it the most. For that, single pictures from them are uploaded to your own Kaggle account as a private dataset, without the names of the cameras, and deleted right after.",
    )
    token: EnvString | None = Field(
        default=None,
        title="API token",
        description="Kaggle makes one for you at kaggle.com, under Settings and API. Your account needs a verified phone number there to use GPUs. This can also be a variable such as {FRIGATE_KAGGLE_TOKEN}.",
    )
    start_hour: int = Field(
        default=2,
        ge=0,
        le=23,
        title="Start hour",
        description="The upload starts at this hour of the server's clock, from 0 to 23.",
    )
    max_upload: int = Field(
        default=500,
        ge=10,
        le=50000,
        title="Upload limit (MB)",
        description="How much may be uploaded each night. A picture has about 0.1 MB in Full HD and 0.4 MB in 4K.",
    )
    hours_per_week: float = Field(
        default=28,
        ge=1,
        le=100,
        title="GPU hours per week",
        description="Every night gets an equal share of these. Kaggle gives each account about 30 hours a week for free.",
    )


class SecondLookConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=True,
        title="Take a second look",
        description="Go over recordings with motion again, with a better model or in full resolution, and save the objects that live detection has missed. Devices of admins do that while they show the UI, so it costs the server next to nothing.",
    )
    days: int = Field(
        default=7,
        ge=1,
        le=365,
        title="Days to go back",
        description="Older recordings are left as they are. The newest ones come first.",
    )
    kaggle: KaggleConfig = Field(
        default_factory=KaggleConfig,
        title="Kaggle",
        description="Lets a GPU in the cloud take the second look, with your own free account.",
    )
