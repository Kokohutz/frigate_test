"""Tests for the API of the second disk, and for deleting recordings that are there."""

import os
import shutil
from unittest.mock import Mock

from frigate.models import Recordings, ReviewSegment
from frigate.second_disk import set_second_disk
from frigate.second_disk.folder import write_marker
from frigate.test.http_api.base_http_test import AuthTestClient, BaseTestHttp
from frigate.test.two_disks import DAY, TwoDisks


class TestHttpSecondDisk(TwoDisks, BaseTestHttp):
    def setUp(self):
        TwoDisks.setUp(self)
        self.keep_to_itself()
        self.minimal_config = {
            "mqtt": {"enabled": False},
            "cameras": {
                "front_door": {
                    "ffmpeg": {
                        "inputs": [
                            {"path": "rtsp://10.0.0.1:554/video", "roles": ["record"]}
                        ]
                    }
                }
            },
        }
        stats = Mock()
        stats.get_latest_stats.return_value = {
            "service": {
                "storage": {
                    "/media/frigate/recordings": {
                        "total": 1000.0,
                        "used": 600.0,
                        "free": 400.0,
                        "mount_type": "ext4",
                    }
                }
            }
        }
        self.app = self.create_app(stats=stats, enforce_default_admin=True)
        self.app.storage_maintainer = self.storage
        self.client = AuthTestClient(self.app)
        self.old = self.record(10 * DAY)
        self.new = self.record(1 * DAY)
        self.move()
        self.later(700)
        self.assertEqual(self.places([self.old, self.new]), ["second", "first"])

    def review(self, id: str) -> str:
        """A review item at the time of a recording."""
        start = Recordings.get(Recordings.id == id).start_time
        self.insert_mock_review_segment(id, start + 2, start + 8)
        return id

    def delete_all(self):
        return self.client.delete("/recordings/start/0/end/9999999999")

    def test_status(self):
        status = self.client.get("/second_disk").json()
        self.assertEqual(status["path"], self.second)
        self.assertTrue(status["enabled"])
        self.assertIsNone(status["problem"])
        self.assertEqual(status["first"]["count"], 1)
        self.assertEqual(status["second"]["count"], 1)
        self.assertEqual(status["second"]["space"]["total"], 10000)
        self.assertEqual(status["due"], {"count": 0, "size": 0})
        self.assertIsNone(status["run"])
        self.assertEqual(status["last"]["moved"], 1)

    def test_viewers_have_no_say(self):
        requests = [
            ("GET", "/second_disk"),
            ("GET", "/second_disk/disks"),
            ("POST", "/second_disk/check"),
            ("POST", "/second_disk/look"),
            ("POST", "/second_disk/move"),
            ("POST", "/second_disk/forget"),
            ("POST", "/second_disk/take_over"),
        ]

        for method, path in requests:
            response = self.client.request(
                method, path, headers={"remote-role": "viewer"}
            )
            self.assertEqual(response.status_code, 403, path)

    def test_frigate_is_still_starting(self):
        set_second_disk(None)
        response = self.client.get("/second_disk")
        self.assertEqual(response.status_code, 503)
        self.assertIn("starting", response.json()["detail"])

    def test_check_a_folder(self):
        os.mkdir(f"{self.root}/other")
        self.capacity[f"{self.root}/other"] = 2000

        for path, problem in (
            (f" {self.root}/other/ ", None),
            (f"{self.root}/nowhere", "not_found"),
            ("other", "invalid"),
            ("", "unset"),
            (self.first, "own_folder"),
            (self.second, None),
        ):
            answer = self.client.post("/second_disk/check", json={"path": path}).json()
            self.assertEqual(answer["problem"], problem, path)

        self.assertEqual(os.listdir(f"{self.root}/other"), [])
        answer = self.client.post(
            "/second_disk/check", json={"path": f"{self.root}/other"}
        ).json()
        self.assertEqual(answer["space"]["total"], 2000)

    def test_move_now(self):
        self.configure(hour=3)
        id = self.record(9 * DAY)
        self.move()
        self.assertEqual(self.place_of(id), "first")
        self.assertEqual(self.client.post("/second_disk/move").status_code, 200)
        self.move()
        self.assertEqual(self.place_of(id), "second")

    def test_look_again(self):
        self.unplug()
        status = self.client.post("/second_disk/look").json()
        self.assertEqual(status["problem"], "missing")
        self.assertTrue(status["is_lost"])
        self.plug_in()
        status = self.client.post("/second_disk/look").json()
        self.assertIsNone(status["problem"])
        self.assertFalse(status["is_lost"])

    def test_gone_for_good(self):
        response = self.client.post("/second_disk/forget")
        self.assertEqual(response.status_code, 409)
        self.assertTrue(self.exists(self.old))
        self.unplug()
        self.assertEqual(self.client.post("/second_disk/forget").status_code, 200)
        self.assertFalse(self.exists(self.old))
        self.assertTrue(self.exists(self.new))

    def test_take_over(self):
        response = self.client.post("/second_disk/take_over")
        self.assertEqual(response.status_code, 409)
        self.unplug()
        write_marker(self.second)
        self.assertEqual(
            self.client.post("/second_disk/look").json()["problem"], "foreign"
        )
        self.assertEqual(self.client.post("/second_disk/take_over").status_code, 200)
        self.assertIsNone(self.client.get("/second_disk").json()["problem"])

    def test_disks(self):
        disks = self.client.get("/second_disk/disks").json()
        self.assertEqual([disk["path"] for disk in disks], [self.second])
        self.assertEqual(disks[0]["space"]["total"], 10_000)

    def test_delete_recordings(self):
        self.unplug()
        response = self.delete_all()
        self.assertEqual(response.status_code, 409)
        self.assertIn("isn't connected", response.json()["detail"])
        self.assertEqual(self.places([self.new]), ["first"])
        self.assertTrue(self.exists(self.old))

        # those on the first disk can go
        start = Recordings.get(Recordings.id == self.new).start_time
        response = self.client.delete(f"/recordings/start/{start}/end/{start + 10}")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(self.exists(self.new))

        self.plug_in()
        self.client.post("/second_disk/look")
        self.assertEqual(self.delete_all().status_code, 200)
        self.assertFalse(self.exists(self.old))
        self.assertEqual(self.files(self.second), [])

    def test_delete_reviews(self):
        ids = [self.review(self.new), self.review(self.old)]
        self.unplug()
        response = self.client.post("/reviews/delete", json={"ids": ids})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.places([self.new]), ["first"])
        self.assertEqual(ReviewSegment.select().count(), 2)

        self.plug_in()
        self.client.post("/second_disk/look")
        response = self.client.post("/reviews/delete", json={"ids": ids})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(ReviewSegment.select().count(), 0)
        self.assertEqual(Recordings.select().count(), 0)
        self.assertEqual(self.files(self.first) + self.files(self.second), [])

    def test_share_of_a_camera(self):
        """Both disks count, as the camera's recordings are on both."""
        self.config.record.enabled = True
        usage = self.client.get("/recordings/storage").json()
        self.assertAlmostEqual(
            usage["front_door"]["usage_percent"], 0.2 / (1000 + 10_000) * 100, 3
        )

        # without a second disk, everything is on the first one
        self.client.post("/second_disk/look")
        set_second_disk(None)
        usage = self.client.get("/recordings/storage").json()
        self.assertAlmostEqual(usage["front_door"]["usage_percent"], 0.02, 3)

    def test_disk_that_is_gone(self):
        shutil.rmtree(self.second)
        self.assertEqual(self.delete_all().status_code, 409)
