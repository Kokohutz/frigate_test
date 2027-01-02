"""Configuration for detection on rented GPUs at Modal."""

from typing import Literal, Self

from pydantic import Field, model_validator

from frigate.util.env import EnvString

from .base import FrigateBaseModel

__all__ = ["ModalAccountConfig", "ModalConfig"]


class ModalAccountConfig(FrigateBaseModel):
    """One account at Modal."""

    name: str = Field(
        default="",
        title="Name",
        description="Tells this account from others. Letters, digits, dots, dashes and underscores.",
        max_length=40,
        pattern=r"^[A-Za-z0-9_.-]*$",
    )
    enabled: bool = Field(
        default=True,
        title="Enabled",
        description="Turn this account off without removing it.",
    )
    token_id: EnvString | None = Field(
        default=None,
        title="Token ID",
        description="Starts with ak-. Modal makes one for you at modal.com, under Settings and API Tokens. This can also be a variable such as {FRIGATE_MODAL_TOKEN_ID}.",
    )
    token_secret: EnvString | None = Field(
        default=None,
        title="Token secret",
        description="Starts with as-. Modal shows it only once, together with the token ID. This can also be a variable such as {FRIGATE_MODAL_TOKEN_SECRET}.",
    )
    monthly_limit: float = Field(
        default=30,
        ge=1,
        le=10000,
        title="Monthly limit ($)",
        description="The account never costs more than this from the first of a month to the last, whatever else runs there. Modal gives new credit on the first. What's left is spread evenly over the remaining days.",
    )

    @property
    def is_usable(self) -> bool:
        """Whether there's everything it takes to sign in."""
        return bool(self.enabled and self.token_id and self.token_secret)


class ModalConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=False,
        title="Use GPUs at Modal",
        description="Let a large model on a rented GPU take over detection work. For that, pictures from your cameras, and the sound of some recordings, are sent to your own account at Modal, without the names of the cameras.",
    )
    gpu: Literal["T4", "L4", "A10"] = Field(
        default="T4",
        title="GPU",
        description="The T4 is the cheapest one, and fast enough for several cameras.",
    )
    region: Literal[
        "us-east", "us-west", "ca-central", "eu-west", "ap-south", "ap-southeast-2"
    ] = Field(
        default="us-east",
        title="Region",
        description="Where Modal takes in the pictures. The closest one answers the fastest, which matters while somebody is watching.",
    )
    live: bool = Field(
        default=True,
        title="Help while somebody is watching",
        description="Wakes the GPU when something moves while a live view is open. Until it's awake, the device of whoever is watching does the work.",
    )
    unwatched: bool = Field(
        default=False,
        title="Help when nobody is watching, too",
        description="Wakes the GPU whenever something moves, so that messages and Home Assistant learn about people right away and not with the next batch. The money for it becomes available little by little over the day.",
    )
    recordings: bool = Field(
        default=True,
        title="Go over recordings in batches",
        description="While nobody is watching, sends recordings with motion all at once, to find what live detection has missed, to recognize people, to read license plates, and to notice packages. Each of these has a switch of its own.",
    )
    batch_minutes: int = Field(
        default=60,
        ge=5,
        le=1440,
        title="Least minutes between batches",
        description="Batches are further apart if the credit is low, since the GPU has to wake up for each one.",
    )
    sounds: bool = Field(
        default=True,
        title="Listen to recordings",
        description="While no device does that, a small machine without a GPU listens to your recordings, within a few minutes after they were made. It gets the sound of those in which something is unusual, which is about every second one. That goes to your own account at Modal, without the names of the cameras. Up to a quarter of each day's money is kept for it. Which sounds it listens for is up to each camera.",
    )
    smooth_clips: bool = Field(
        default=False,
        title="Smooth copies of automatic clips",
        description="Makes a copy with 60 pictures per second of each clip that a rule saves, together with the batches. The original stays. Clips have a share of the money of their own. You can also ask for a copy of any export, even if this is off.",
    )
    smooth_share: int = Field(
        default=20,
        ge=5,
        le=100,
        title="Share for smooth copies (%)",
        description="How much of each day's money automatic smooth copies may use at most. The rest is for detection.",
    )
    daily_limit: float | None = Field(
        default=None,
        ge=0.1,
        le=10000,
        title="Daily limit ($)",
        description="The most that Frigate spends at Modal on one day, with all accounts together. Without it, the monthly limits are spread over the days that remain, so the last days of a quiet month can cost more.",
    )
    accounts: list[ModalAccountConfig] = Field(
        default_factory=list,
        title="Accounts",
        description="The work is shared between them, so that all of them last until the end of the month. Each has a limit of its own.",
    )

    @model_validator(mode="after")
    def name_accounts(self) -> Self:
        """Give every account a name of its own."""
        names = {account.name for account in self.accounts if account.name}

        if len(names) < sum(bool(account.name) for account in self.accounts):
            raise ValueError("Every account at Modal needs a different name")

        number = 1

        for account in self.accounts:
            while not account.name:
                if f"account-{number}" not in names:
                    account.name = f"account-{number}"
                    names.add(account.name)
                number += 1

        return self
