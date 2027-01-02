"""What the settings builder needs: what is in the config file, what happened in the
last day, and trying out recording and motion detection for a moment."""

import logging
import threading
import time
from collections import defaultdict
from typing import Any

import ruamel.yaml
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from peewee import fn
from pydantic import BaseModel, Field

from frigate.api.auth import require_role
from frigate.api.defs.tags import Tags
from frigate.config import FrigateConfig
from frigate.config.camera.motion import MotionConfig
from frigate.config.camera.record import RecordConfig
from frigate.config.camera.updater import (
    CameraConfigUpdateEnum,
    CameraConfigUpdateTopic,
)
from frigate.const import STREAM_TYPE_MAIN
from frigate.models import Event, Recordings
from frigate.util.config import find_config_file

logger = logging.getLogger(__name__)

router = APIRouter(tags=[Tags.builder], dependencies=[Depends(require_role(["admin"]))])

DAY = 24 * 3600

# Seconds after which a trial ends, even if the browser that has started it is gone
TRIAL_TIME = 90

# What the blocks are about. Nothing else of the file is given out, as there are
# passwords in it
FOR_ALL_CAMERAS: dict[str, tuple[str, ...]] = {
    "objects": ("track",),
    "record": ("enabled", "continuous"),
    "sounds": ("enabled", "listen"),
    "packages": ("enabled",),
    "plates": ("enabled",),
}
FOR_ONE_CAMERA: dict[str, tuple[str, ...]] = {
    **FOR_ALL_CAMERAS,
    "motion": ("mask",),
}


class TrialBody(BaseModel):
    days: float = Field(gt=0, description="For how many days all footage would be kept")


class MotionTrialBody(BaseModel):
    threshold: int = Field(ge=1, le=255, description="How much a pixel has to change")
    contour_area: int = Field(ge=0, description="How large an area has to be to count")
    improve_contrast: bool = Field(
        description="Whether dark pictures get more contrast"
    )


@router.get("/builder/settings")
def get_settings() -> JSONResponse:
    """Get what the config file itself says about the blocks.

    The config that Frigate uses doesn't tell which cameras have a setting of their own.
    """
    try:
        with open(find_config_file()) as file:
            saved = ruamel.yaml.YAML(typ="safe").load(file)
    except (OSError, ruamel.yaml.YAMLError):
        logger.exception("Unable to read the config file")
        raise HTTPException(
            status_code=500, detail="Unable to read the config file"
        ) from None

    saved = _dict(saved)
    return JSONResponse(
        content={
            "shared": _pick(saved, FOR_ALL_CAMERAS),
            "cameras": {
                str(name): _pick_camera(_dict(camera))
                for name, camera in _dict(saved.get("cameras")).items()
            },
        }
    )


@router.get("/builder/last_day")
def get_last_day(request: Request) -> JSONResponse:
    """Get how many objects each camera has seen in the last 24 hours, and where
    something moved.

    The picture is divided into 16 by 16 cells, which are counted row by row.
    """
    since = time.time() - DAY
    config: FrigateConfig = request.app.frigate_config
    objects: dict[str, dict[str, int]] = defaultdict(dict)

    for camera, label, count in (
        Event.select(Event.camera, Event.label, fn.COUNT(Event.id))
        .where(Event.start_time > since)
        .group_by(Event.camera, Event.label)
        .tuples()
    ):
        objects[camera][label] = count

    return JSONResponse(
        content={
            camera: {
                "objects": objects.get(camera, {}),
                "movement": _movement(camera, since),
            }
            for camera in config.cameras
        }
    )


@router.post("/builder/record_trial/{camera_name}")
def start_record_trial(
    request: Request, camera_name: str, body: TrialBody
) -> JSONResponse:
    """Record a camera for a moment without saving that, to see whether it works.

    It ends by itself, or as soon as the setting is saved.
    """
    config: FrigateConfig = request.app.frigate_config
    camera = config.cameras.get(camera_name)

    if camera is None:
        raise HTTPException(status_code=404, detail="Camera not found")

    if not any("record" in one.roles for one in camera.ffmpeg.inputs):
        return JSONResponse(content={"success": False, "trouble": "no_stream"})

    record_trials.start(request.app, camera_name, body.days)
    return JSONResponse(content={"success": True})


@router.delete("/builder/record_trial/{camera_name}")
def stop_record_trial(request: Request, camera_name: str) -> JSONResponse:
    """Go back to the saved setting at once."""
    record_trials.stop(request.app, camera_name)
    return JSONResponse(content={"success": True})


@router.post("/builder/motion_trial/{camera_name}")
def start_motion_trial(
    request: Request, camera_name: str, body: MotionTrialBody
) -> JSONResponse:
    """Let a camera look for motion with other settings, without saving them.

    It ends by itself, unless it's started again before that.
    """
    if camera_name not in request.app.frigate_config.cameras:
        raise HTTPException(status_code=404, detail="Camera not found")

    motion_trials.start(request.app, camera_name, body)
    return JSONResponse(content={"success": True})


@router.delete("/builder/motion_trial/{camera_name}")
def stop_motion_trial(request: Request, camera_name: str) -> JSONResponse:
    """Go back to the saved settings at once."""
    motion_trials.stop(request.app, camera_name)
    return JSONResponse(content={"success": True})


class RecordTrials:
    """Cameras that record for a moment, without that being saved."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._trials: dict[str, tuple[RecordConfig, RecordConfig, threading.Timer]] = {}

    def start(self, app: FastAPI, camera: str, days: float) -> None:
        with self._lock:
            self._stop(app, camera)
            settings = app.frigate_config.cameras[camera]
            before = settings.record
            trial = before.model_copy(deep=True)
            trial.enabled = True
            # this is what makes the camera's process write files
            trial.enabled_in_config = True
            trial.continuous.days = days
            settings.record = trial

            timer = threading.Timer(TRIAL_TIME, self.stop, (app, camera))
            timer.daemon = True
            timer.start()
            self._trials[camera] = before, trial, timer
            _publish_record(app, camera)

    def stop(self, app: FastAPI, camera: str) -> None:
        with self._lock:
            self._stop(app, camera)

    def _stop(self, app: FastAPI, camera: str) -> None:
        if camera not in self._trials:
            return

        before, trial, timer = self._trials.pop(camera)
        timer.cancel()
        settings = app.frigate_config.cameras.get(camera)

        # the camera may have been removed meanwhile
        if settings is None:
            return

        # saving anything replaces the whole config, then this one is right already
        if settings.record is trial:
            settings.record = before

        _publish_record(app, camera)


record_trials = RecordTrials()


class MotionTrials:
    """Cameras that look for motion with other settings for a moment.

    Only their own processes hear of those. The config stays as it is, so it never
    looks as if they were saved.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._timers: dict[str, threading.Timer] = {}

    def start(self, app: FastAPI, camera: str, wanted: MotionTrialBody) -> None:
        with self._lock:
            if timer := self._timers.pop(camera, None):
                timer.cancel()

            saved = app.frigate_config.cameras[camera].motion
            self._publish(app, camera, saved.model_copy(update=wanted.model_dump()))
            timer = threading.Timer(TRIAL_TIME, self.stop, (app, camera))
            timer.daemon = True
            timer.start()
            self._timers[camera] = timer

    def stop(self, app: FastAPI, camera: str) -> None:
        with self._lock:
            timer = self._timers.pop(camera, None)

            if timer is None:
                return

            timer.cancel()
            settings = app.frigate_config.cameras.get(camera)

            # the camera may have been removed meanwhile
            if settings is not None:
                self._publish(app, camera, settings.motion)

    @staticmethod
    def _publish(app: FastAPI, camera: str, motion: MotionConfig) -> None:
        app.config_publisher.publish_update(
            CameraConfigUpdateTopic(CameraConfigUpdateEnum.motion_trial, camera), motion
        )


motion_trials = MotionTrials()


def _publish_record(app: FastAPI, camera: str) -> None:
    app.config_publisher.publish_update(
        CameraConfigUpdateTopic(CameraConfigUpdateEnum.record, camera),
        app.frigate_config.cameras[camera].record,
    )


def _movement(camera: str, since: float) -> dict[str, int]:
    """Add up how much moved in each part of the picture."""
    rows = Recordings.raw(
        """
        SELECT cell.key, SUM(cell.value)
        FROM recordings, json_each(recordings.motion_heatmap) AS cell
        WHERE recordings.camera = ? AND recordings.start_time > ?
            AND recordings.stream_type = ? AND cell.key IS NOT NULL
        GROUP BY cell.key
        """,
        camera,
        since,
        STREAM_TYPE_MAIN,
    ).tuples()
    return {str(key): value for key, value in rows}


def _dict(value: Any) -> dict[Any, Any]:
    """Somebody may have left a section empty, or written something else there."""
    return value if isinstance(value, dict) else {}


def _pick(data: dict[Any, Any], wanted: dict[str, tuple[str, ...]]) -> dict[str, Any]:
    picked = {
        section: {
            key: value for key, value in _dict(data.get(section)).items() if key in keys
        }
        for section, keys in wanted.items()
    }
    return {section: values for section, values in picked.items() if values}


def _pick_camera(camera: dict[Any, Any]) -> dict[str, Any]:
    picked = _pick(camera, FOR_ONE_CAMERA)

    if zones := _dict(camera.get("zones")):
        picked["zones"] = zones

    alerts = _dict(_dict(camera.get("review")).get("alerts"))

    if "required_zones" in alerts:
        picked["review"] = {"alerts": {"required_zones": alerts["required_zones"]}}

    return picked
