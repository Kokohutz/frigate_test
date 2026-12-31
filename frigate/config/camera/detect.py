from pydantic import Field, model_validator

from frigate.detectors.detector_config import DEFAULT_SCENE, SCENE_PATTERN

from ..base import FrigateBaseModel

__all__ = [
    "CpuSaverConfig",
    "DetectConfig",
    "StationaryConfig",
    "StationaryMaxFramesConfig",
]


class StationaryMaxFramesConfig(FrigateBaseModel):
    default: int | None = Field(
        default=None,
        title="Default max frames",
        description="Default maximum frames to track a stationary object before stopping.",
        ge=1,
    )
    objects: dict[str, int] = Field(
        default_factory=dict,
        title="Object max frames",
        description="Per-object overrides for maximum frames to track stationary objects.",
    )


class StationaryConfig(FrigateBaseModel):
    interval: int | None = Field(
        default=None,
        title="Stationary interval",
        description="How often (in frames) to run a detection check to confirm a stationary object.",
        gt=0,
    )
    threshold: int | None = Field(
        default=None,
        title="Stationary threshold",
        description="Number of frames with no position change required to mark an object as stationary.",
        ge=1,
    )
    max_frames: StationaryMaxFramesConfig = Field(
        default_factory=StationaryMaxFramesConfig,
        title="Max frames",
        description="Limits how long stationary objects are tracked before being discarded.",
    )
    classifier: bool = Field(
        default=True,
        title="Enable visual classifier",
        description="Use a visual classifier to detect truly stationary objects even when bounding boxes jitter.",
    )


class CpuSaverConfig(FrigateBaseModel):
    enabled: bool | None = Field(
        default=None,
        title="Enable CPU saver",
        description="Run detection only where the picture changed, on regions fitted to each object, instead of on every tracked object and every motion area in every frame. Defaults to on when the camera's model runs on the CPU.",
    )
    max_delay: float = Field(
        default=1.0,
        title="Longest delay",
        description="Longest time in seconds before looking again, both in places where movement keeps turning out to be nothing, such as a swaying tree or a flag, and at a picture in which nothing moves. Anything else is looked at right away.",
        ge=0.2,
        le=10,
    )
    rest: bool | None = Field(
        default=None,
        title="Rest while nothing moves",
        description="While nothing new moves, only decode the complete pictures (keyframes) of the video instead of all of them, which takes far less CPU. As soon as one of them shows something new, detection goes through the pictures before it as well. So it notices things a moment later, but still from the start. Defaults to on, no matter what the camera's model runs on.",
    )
    rest_while_watched: bool = Field(
        default=True,
        title="Rest while somebody watches",
        description="Also rest while a phone or computer of an admin shows the camera live and follows everything that moves there. The device tells the server what happened between the complete pictures, so those are enough for the server. It has to show first that it sees what the server sees. Only works for cameras that rest while nothing moves, and if viewing devices may save what they find.",
    )

    def fill_in(self, runs_on_cpu: bool, is_all_off: bool = False) -> None:
        """Decide what the configuration leaves open.

        Args:
            runs_on_cpu: Whether the model takes CPU time
            is_all_off: Whether the saver was switched off, for this camera alone, with
                nothing said about resting
        """
        if self.rest is None or is_all_off:
            # it takes less no matter what the model runs on. But who switched the
            # saver off doesn't expect that a part of it goes on
            self.rest = self.enabled is not False

        if self.enabled is None:
            self.enabled = runs_on_cpu


class DetectConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=False,
        title="Enable object detection",
        description="Enable or disable object detection for all cameras; can be overridden per-camera.",
    )
    height: int | None = Field(
        default=None,
        title="Detect height",
        description="Height (pixels) of frames used for the detect stream; leave empty to use the native stream resolution.",
    )
    width: int | None = Field(
        default=None,
        title="Detect width",
        description="Width (pixels) of frames used for the detect stream; leave empty to use the native stream resolution.",
    )
    scene: str = Field(
        default=DEFAULT_SCENE,
        pattern=SCENE_PATTERN,
        title="Detect scene",
        description="The environment this camera looks at, used to pick which of the configured models runs on it. Cameras left on 'default' run the model configured with a scene of 'default'.",
    )
    fps: int = Field(
        default=5,
        title="Detect FPS",
        description="Desired frames per second to run detection on; lower values reduce CPU usage (recommended value is 5, only set higher - at most 10 - if tracking extremely fast moving objects).",
    )
    min_initialized: int | None = Field(
        default=None,
        title="Minimum initialization frames",
        description="Number of consecutive detection hits required before creating a tracked object. Increase to reduce false initializations. Default value is fps divided by 2.",
        ge=2,
    )
    max_disappeared: int | None = Field(
        default=None,
        title="Maximum disappeared frames",
        description="Number of frames without a detection before a tracked object is considered gone.",
    )
    stationary: StationaryConfig = Field(
        default_factory=StationaryConfig,
        title="Stationary objects config",
        description="Settings to detect and manage objects that remain stationary for a period of time.",
    )
    cpu_saver: CpuSaverConfig = Field(
        default_factory=CpuSaverConfig,
        title="CPU saver",
        description="Settings to run object detection with far less CPU by skipping work that would only repeat the last answer.",
    )
    annotation_offset: int = Field(
        default=0,
        title="Annotation offset",
        description="Milliseconds to shift detect annotations to better align timeline bounding boxes with recordings; can be positive or negative.",
    )

    @model_validator(mode="after")
    def validate_dimensions(self) -> "DetectConfig":
        if (self.width is None) != (self.height is None):
            raise ValueError(
                "detect -> both width and height must be specified together, or both omitted"
            )
        return self

    @property
    def time_until_gone(self) -> float:
        """For how many seconds nothing is seen of something until it counts as gone."""
        return (self.max_disappeared or 0) / self.fps
