"""Tests for the API for moving the history of a camera to another one."""

import tempfile
import time
from unittest.mock import patch

from frigate.camera_history import job as job_module
from frigate.jobs.manager import clear_current_job, set_current_job
from frigate.jobs.media_sync import MediaSyncJob
from frigate.models import Event, Export, Recordings, ReviewSegment, Timeline
from frigate.test.http_api.base_http_test import AuthTestClient, BaseTestHttp


class TestHttpCameraHistory(BaseTestHttp):
    def setUp(self):
        super().setUp([Event, Export, Recordings, ReviewSegment, Timeline])
        self.minimal_config["cameras"]["yard"] = self.minimal_config["cameras"][
            "front_door"
        ]
        self.app = self.create_app()
        self.client = AuthTestClient(self.app)
        self.addCleanup(clear_current_job, job_module.JOB_TYPE)
        self.addCleanup(clear_current_job, "media_sync")
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        start = time.time() - 5000

        # this one isn't in the config any more
        with self.assertNoLogs("peewee"):
            Recordings.insert(
                id="a",
                camera="garage",
                path=f"{folder.name}/2026-01-02/03/garage/04.05.mp4",
                start_time=start,
                end_time=start + 10,
                duration=10,
                motion=1,
                objects=0,
                dBFS=0,
                segment_size=2.5,
                stream_type="main",
            ).execute()

        self.insert_mock_event("b")

    def move(self, source: str = "garage", target: str = "yard"):
        return self.client.post(
            "/camera_history/move", json={"source": source, "target": target}
        )

    def test_status(self):
        self.assertEqual(
            self.client.get("/camera_history").json(),
            {
                "cameras": [
                    {"name": "front_door", "in_config": True},
                    {"name": "garage", "in_config": False},
                ],
                "job": None,
            },
        )

    def test_plan(self):
        def plan(source: str, target: str):
            return self.client.get(
                "/camera_history/plan", params={"source": source, "target": target}
            )

        answer = plan("garage", "yard").json()
        self.assertEqual(answer["recordings"], 1)
        self.assertEqual(answer["size"], 2.5)
        self.assertFalse(answer["is_recording"])
        self.assertEqual(plan("front_door", "yard").json()["objects"], 1)

        for source, target, status in (
            ("garage", "garage", 400),
            ("garage", "nowhere", 404),
            ("yard", "front_door", 404),
        ):
            self.assertEqual(plan(source, target).status_code, status)
            self.assertEqual(self.move(source, target).status_code, status)

    def test_move(self):
        with patch.object(job_module.HistoryMover, "start"):
            response = self.move()
            self.assertEqual(response.status_code, 202)
            self.assertEqual(response.json()["source_camera"], "garage")
            self.assertEqual(self.move().status_code, 409)

            # neither of them may change now
            self.assertEqual(self.client.delete("/cameras/yard").status_code, 409)
            response = self.client.post("/media/sync", json={"dry_run": True})
            self.assertEqual(response.status_code, 409)
            self.assertIn("history", response.json()["error"])

        self.assertEqual(self.client.post("/camera_history/cancel").status_code, 200)
        job_module._mover.run()
        job = self.client.get("/camera_history").json()["job"]
        self.assertEqual(job["status"], "cancelled")
        self.assertEqual(self.client.post("/camera_history/cancel").status_code, 409)

    def test_waits_for_the_media_sync(self):
        set_current_job(MediaSyncJob(status="running"))
        self.assertEqual(self.move().status_code, 409)

    def test_viewers_have_no_say(self):
        for method, path in (
            ("GET", "/camera_history"),
            ("GET", "/camera_history/plan?source=garage&target=yard"),
            ("POST", "/camera_history/move"),
            ("POST", "/camera_history/cancel"),
        ):
            response = self.client.request(
                method, path, headers={"remote-role": "viewer"}
            )
            self.assertEqual(response.status_code, 403, path)
