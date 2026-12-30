"""What would move from one camera to another, and what wouldn't."""

from dataclasses import dataclass, field

from peewee import fn

from frigate.config import CameraConfig, FrigateConfig
from frigate.const import REPLAY_CAMERA_PREFIX
from frigate.models import Event, Export, Recordings, ReviewSegment
from frigate.second_disk import out_of_reach
from frigate.second_disk.recordings import below, column

from .periods import own_periods


@dataclass
class Plan:
    recordings: int = 0
    # MiB
    size: float = 0
    start: float | None = None
    end: float | None = None
    # objects and reviews that aren't over yet can't move, so they don't count
    objects: int = 0
    reviews: int = 0
    exports: int = 0
    # seconds of video from times when the other camera has recorded, too
    staying: float = 0
    # how many recordings are on a disk that isn't connected
    unreachable: int = 0
    # what the other camera keeps for fewer days: (days there, days here)
    shorter: dict[str, tuple[float, float]] = field(default_factory=dict)


def cameras_with_history() -> list[str]:
    """Also those that aren't in the config any more."""
    return sorted(
        {
            camera
            for table in (Recordings, Event, ReviewSegment, Export)
            for camera in column(table.select(table.camera).distinct())
            if not camera.startswith(REPLAY_CAMERA_PREFIX)
        }
    )


def make_plan(config: FrigateConfig, source: str, target: str) -> Plan:
    plan = Plan()
    periods = own_periods(target, source)
    recordings = (
        Recordings.select(
            Recordings.start_time,
            Recordings.end_time,
            Recordings.segment_size,
            Recordings.stream_type,
        )
        .where(Recordings.camera == source)
        .tuples()
    )

    for start, end, size, stream in recordings.iterator():
        if periods.overlaps(start, end):
            plan.staying += end - start if stream == "main" else 0
            continue

        plan.recordings += 1
        plan.size += size
        plan.start = min(plan.start or start, start)
        plan.end = max(plan.end or end, end)

    for name, table in (("objects", Event), ("reviews", ReviewSegment)):
        rows = (
            table.select(table.start_time, table.end_time)
            .where(table.camera == source, table.end_time.is_null(False))
            .tuples()
        )
        count = sum(not periods.overlaps(start, start) for start, _ in rows.iterator())
        setattr(plan, name, count)

    plan.exports = Export.select().where(Export.camera == source).count()

    if folders := out_of_reach():
        plan.unreachable = sum(
            Recordings.select(fn.COUNT(Recordings.id))
            .where(Recordings.camera == source, below(folder))
            .scalar()
            for folder in folders
        )

    # what a camera has left behind that isn't in the config is kept as long as the
    # general settings say
    here = days_kept(config.cameras.get(source) or config)
    there = days_kept(config.cameras[target])
    plan.shorter = {
        kind: (there[kind], days) for kind, days in here.items() if there[kind] < days
    }
    return plan


def days_kept(camera: CameraConfig | FrigateConfig) -> dict[str, float]:
    """For how many days everything of a camera is kept."""
    record = camera.record
    return {
        "continuous": record.continuous.days,
        "motion": record.motion.days,
        "alerts": record.alerts.retain.days,
        "detections": record.detections.retain.days,
        "snapshots": camera.snapshots.retain.default,
    }
