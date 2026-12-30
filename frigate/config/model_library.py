"""Configuration for models from the internet that find further kinds of things."""

import re
from collections.abc import Collection
from typing import TYPE_CHECKING

from pydantic import Field, field_validator

from frigate.util.env import EnvString

from .base import FrigateBaseModel
from .camera.objects import FilterConfig

if TYPE_CHECKING:
    from .camera import CameraConfig

__all__ = ["LibraryModelConfig", "LibraryThingConfig", "ModelLibraryConfig"]

# a number would mean the position in a list when settings are saved
ID_PATTERN = r"^[a-z][a-z0-9_-]{0,39}$"
LABEL_PATTERN = r"^[\w-]{1,20}$"


class LibraryThingConfig(FrigateBaseModel):
    """One kind of thing to look for."""

    number: int = Field(
        ge=0,
        title="Number",
        description="The number that the model has for it, starting at 0.",
    )
    # they end up in addresses and MQTT topics
    label: str = Field(
        pattern=LABEL_PATTERN,
        title="Label",
        description="What to call it, with up to 20 letters, digits, dashes and underscores.",
    )


class LibraryModelConfig(FrigateBaseModel):
    """What one of the models is used for."""

    enabled: bool = Field(
        default=True,
        title="Enabled",
        description="Turn this model off without removing it.",
    )
    things: list[LibraryThingConfig] = Field(
        default_factory=list,
        title="Things to find",
        description="What to look for.",
    )
    cameras: list[str] = Field(
        default_factory=list,
        title="Cameras",
        description="Where to look. Leave it empty for all cameras.",
    )
    min_score: float = Field(
        default=0.5,
        ge=0.05,
        le=0.99,
        title="Least certainty",
        description="How sure the model has to be. A higher value means fewer false alarms, but also that more is missed.",
    )
    alerts: bool = Field(
        default=True,
        title="Alerts",
        description="Whether what it finds is an alert. Otherwise, it's only a detection.",
    )

    def is_for(self, camera: str) -> bool:
        """Whether it looks at a camera."""
        return self.enabled and (not self.cameras or camera in self.cameras)


class ModelLibraryConfig(FrigateBaseModel):
    huggingface_token: EnvString | None = Field(
        default=None,
        title="Token for Hugging Face",
        description="Only needed for models that ask you to agree to something first. Hugging Face makes one for you at huggingface.co, under Settings and Access Tokens. This can also be a variable such as {FRIGATE_HUGGINGFACE_TOKEN}.",
    )
    roboflow_key: EnvString | None = Field(
        default=None,
        title="API key for Roboflow",
        description="Needed to search at Roboflow Universe. You find it at app.roboflow.com, under Settings and API Keys. This can also be a variable such as {FRIGATE_ROBOFLOW_KEY}.",
    )
    models: dict[str, LibraryModelConfig] = Field(
        default_factory=dict,
        title="Models in use",
        description="What each downloaded model looks for, and on which cameras.",
    )

    @field_validator("models")
    @classmethod
    def check_ids(
        cls, models: dict[str, LibraryModelConfig]
    ) -> dict[str, LibraryModelConfig]:
        """The ids are also names of directories."""
        for id in models:
            if not re.fullmatch(ID_PATTERN, id):
                raise ValueError(f"'{id}' can't be the id of a model")

        return models

    def labels_of(self, id: str, known: Collection[str]) -> dict[int, str]:
        """Tell what a model looks for.

        Args:
            id: Which model
            known: What is found without it, which it isn't asked for
        """
        return {
            thing.number: thing.label
            for thing in self.models[id].things
            if thing.label not in known
        }

    def apply_to(self, camera: "CameraConfig", known: Collection[str]) -> set[str]:
        """Let a camera track what the models find there.

        Args:
            camera: The config of the camera, which gets changed
            known: The labels of the camera's own model

        Returns:
            All of these labels
        """
        added: set[str] = set()

        for id, model in self.models.items():
            if not model.is_for(str(camera.name)):
                continue

            labels = sorted(set(self.labels_of(id, known).values()))
            added.update(labels)
            # these lists can be shared with other cameras
            camera.objects.track = _with(camera.objects.track, labels)
            camera.objects.filters = {
                # what counts there is how sure the model is on average. Since it has
                # to find something at least twice, that needn't be higher
                **{
                    label: FilterConfig(
                        min_score=model.min_score, threshold=model.min_score
                    )
                    for label in labels
                },
                **(camera.objects.filters or {}),
            }

            if model.alerts:
                camera.review.alerts.labels = _with(camera.review.alerts.labels, labels)

        return added


def _with(labels: list[str], more: list[str]) -> list[str]:
    return [*labels, *(label for label in more if label not in labels)]
