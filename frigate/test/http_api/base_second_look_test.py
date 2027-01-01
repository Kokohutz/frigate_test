"""Shared setup for tests that go over recordings again."""

import json
import os
import struct
import tempfile
import threading
import time
from unittest.mock import Mock, patch

import cv2
import numpy as np

from frigate.config import FrigateConfig
from frigate.habits.keeper import HabitKeeper
from frigate.models import Event, Recordings, ReviewSegment, Timeline
from frigate.review import late
from frigate.second_look import jobs, save
from frigate.second_look.jobs import Reason, SecondLook
from frigate.second_look.looks import GRID
from frigate.second_look.time_shift import TimeShifts
from frigate.test.http_api.base_http_test import BaseTestHttp
from frigate.test.recordings import make_recording

LABELS = {0: "person", 1: "car"}
MODELS = {"gpu": {"labels": LABELS}, "cpu": {"labels": LABELS}}

# one each second, like the pictures in each recording
STEP = 1.0
PICTURES = [bytes([i]) * 40 for i in range(10)]
EVERYWHERE = {str(cell): 100 for cell in range(GRID * GRID)}


class SecondLookTest(BaseTestHttp):
    def setUp(self) -> None:
        super().setUp([Event, Recordings, ReviewSegment, Timeline])
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.pictures = Mock(return_value=self.draw_picture())

        for module, name, value in (
            (jobs, "get_browser_models", lambda: MODELS),
            (jobs, "EventEndPublisher", Mock()),
            (save, "CLIPS_DIR", os.path.join(self.directory, "clips")),
            (late, "CLIPS_DIR", os.path.join(self.directory, "clips")),
            (save, "THUMB_DIR", os.path.join(self.directory, "thumbs")),
            (late, "get_image_from_recording", self.pictures),
        ):
            patcher = patch.object(module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

        os.makedirs(os.path.join(self.directory, "clips"))
        # exact times, that the database can hold as they are
        self.now = float(int(time.time()))
        self.habits = HabitKeeper(lambda: self.config, threading.Event())
        self.time_shifts = TimeShifts(os.path.join(self.directory, "shift.json"))
        self.second_look = SecondLook(self.habits, self.time_shifts)
        self.config = self.make_config()

    @staticmethod
    def draw_picture() -> bytes:
        return cv2.imencode(".bmp", np.full((360, 640, 3), 90, np.uint8))[1].tobytes()

    def make_config(self, **options: dict) -> FrigateConfig:
        camera = {
            "ffmpeg": {
                "inputs": [{"path": "rtsp://10.0.0.1/video", "roles": ["detect"]}]
            },
            "detect": {"width": 640, "height": 360, "fps": 5},
            "objects": {"track": ["person", "car"]},
            "record": {"enabled": True},
            "snapshots": {"enabled": True},
        }
        return FrigateConfig(
            **{
                "mqtt": {"enabled": False},
                "cameras": {"front": camera, "back": camera},
                **options,
            }
        )

    def record(self, id: str, age: float, camera: str = "front", **fields) -> float:
        """Add a recording of ten seconds that started some time ago."""
        path = os.path.join(self.directory, f"{id}.mp4")
        make_recording(path, PICTURES, range(10), duration=STEP, size=(640, 360))
        start = self.now - age
        Recordings.insert(
            {
                "id": id,
                "camera": camera,
                "path": path,
                "start_time": start,
                "end_time": start + 10,
                "duration": 10,
                "motion": 1000,
                "objects": 0,
                "motion_heatmap": EVERYWHERE,
                "video_codec": "h264",
                "stream_type": "main",
                **fields,
            }
        ).execute()
        return start

    def create_app(self):
        """Create an app with the camera that recordings are usually of."""
        self.minimal_config["cameras"]["front"] = self.config.cameras[
            "front"
        ].model_dump(include={"detect"}, mode="json") | {
            "ffmpeg": {
                "inputs": [{"path": "rtsp://10.0.0.1/video", "roles": ["detect"]}]
            },
            "record": {"enabled": True},
        }
        return super().create_app()

    def know(self, id: str, start: float, camera: str = "front", **fields) -> None:
        """Add somebody whom the live detection saw walking for ten seconds."""
        Event.insert(
            {
                "id": id,
                "camera": camera,
                "label": "person",
                "start_time": start,
                "end_time": start + 9,
                "zones": [],
                "has_clip": True,
                "has_snapshot": True,
                "data": {
                    "type": "object",
                    "path_data": [
                        [[0.1 + 0.08 * i, 0.5], start + i] for i in range(10)
                    ],
                },
                **fields,
            }
        ).execute()

    def hand_out(self, worker: str = "page", kind: str = "gpu", codecs=("avc1",)):
        """Get the header of a package, or note why there's none."""
        package = self.second_look.hand_out(self.config, worker, kind, codecs)

        if isinstance(package, Reason):
            self.reason = package
            return None

        length = struct.unpack("<I", package[:4])[0]
        return json.loads(package[4 : 4 + length])

    def take_in(self, header: dict, find=None, worker: str = "page"):
        """Report somebody who walks along, or something else."""
        return self.second_look.take_in(
            self.config,
            worker,
            header["id"],
            [
                [find(i, picture["time"])] if find else [[]]
                for i, picture in enumerate(header["pictures"])
            ],
        )

    def look_at_everything(self, find=None, worker: str = "page") -> list[str]:
        """Look at one package after the other, and tell which cameras they were from."""
        cameras = []

        while header := self.hand_out(worker):
            cameras.append(header["camera"])
            self.assertIsNotNone(self.take_in(header, find, worker))
            self.assertLess(len(cameras), 50)

        return cameras

    def trust(self, worker: str = "page") -> None:
        """Skip the comparison with what's known."""
        self.second_look.workers[worker] = jobs._Worker(
            time.time(), compared=1, recognized=1
        )


def walk(i: int, _time: float, y: float = 0.5, score: float = 0.8):
    """Somebody who walks through the picture."""
    x = 0.1 + 0.08 * (i % 10)
    return [jobs.Detection("person", score, (x - 0.03, y - 0.3, x + 0.03, y))]
