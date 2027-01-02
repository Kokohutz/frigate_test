"""Tests for the API of the settings builder."""

import os
import tempfile
import time
from typing import Any
from unittest.mock import MagicMock, Mock, patch

import ruamel.yaml

from frigate.api import builder
from frigate.config import FrigateConfig
from frigate.config.camera.updater import CameraConfigUpdatePublisher
from frigate.models import Event, Recordings, ReviewSegment
from frigate.test.http_api.base_http_test import AuthTestClient, BaseTestHttp

VIEWER = {"remote-user": "viewer", "remote-role": "viewer"}
HOUR = 3600


class BuilderTest(BaseTestHttp):
    def setUp(self) -> None:
        super().setUp(models=[Event, Recordings, ReviewSegment])
        camera = self.minimal_config["cameras"]["front_door"]
        camera["ffmpeg"]["inputs"][0]["roles"] = ["detect", "record"]
        self.minimal_config["record"] = {"enabled": False}
        self.make_app()

    def make_app(self) -> None:
        publisher = Mock(spec=CameraConfigUpdatePublisher)
        publisher.publisher = MagicMock()
        self.publisher = publisher
        self.app = self.create_app(enforce_default_admin=True)
        self.app.config_publisher = publisher
        self.client = AuthTestClient(self.app)

    def use_file(self, config: Any) -> str:
        file = tempfile.NamedTemporaryFile(mode="w", suffix=".yml", delete=False)
        ruamel.yaml.YAML().dump(config, file)
        file.close()
        self.addCleanup(os.unlink, file.name)

        for module in ("builder", "app"):
            patcher = patch(
                f"frigate.api.{module}.find_config_file", return_value=file.name
            )
            patcher.start()
            self.addCleanup(patcher.stop)

        return file.name

    def published(self) -> list[tuple[str, Any]]:
        return [
            (call.args[0].topic, call.args[1])
            for call in self.publisher.publish_update.call_args_list
        ]


class TestAccess(BuilderTest):
    def test_viewers_have_no_say(self) -> None:
        for method, path in (
            ("GET", "/builder/settings"),
            ("GET", "/builder/last_day"),
            ("POST", "/builder/record_trial/front_door"),
            ("DELETE", "/builder/record_trial/front_door"),
            ("POST", "/builder/motion_trial/front_door"),
            ("DELETE", "/builder/motion_trial/front_door"),
        ):
            with self.subTest(path):
                response = self.client.request(method, path, json={}, headers=VIEWER)
                self.assertEqual(response.status_code, 403)


class TestSettings(BuilderTest):
    def test_only_what_the_blocks_are_about(self) -> None:
        zone = {"coordinates": "0,0,1,0,1,1"}
        self.use_file(
            {
                "mqtt": {"password": "SECRET"},
                "objects": {"track": ["person"], "filters": {"person": {}}},
                "record": {"enabled": True, "max_gb": 5},
                "sounds": {"enabled": True, "listen": ["bark"]},
                "plates": {"enabled": True},
                "cameras": {
                    "front": {
                        "sounds": {"enabled": False},
                        "ffmpeg": {"inputs": [{"path": "rtsp://user:SECRET@host"}]},
                        "zones": {"porch": zone},
                        "motion": {"threshold": 30, "mask": {"tree": zone}},
                        "review": {
                            "alerts": {"required_zones": ["porch"], "labels": []}
                        },
                    },
                    "empty": None,
                },
            }
        )
        response = self.client.get("/builder/settings")
        self.assertEqual(
            response.json(),
            {
                "shared": {
                    "objects": {"track": ["person"]},
                    "record": {"enabled": True},
                    "sounds": {"enabled": True, "listen": ["bark"]},
                    "plates": {"enabled": True},
                },
                "cameras": {
                    "front": {
                        "sounds": {"enabled": False},
                        "zones": {"porch": zone},
                        "motion": {"mask": {"tree": zone}},
                        "review": {"alerts": {"required_zones": ["porch"]}},
                    },
                    "empty": {},
                },
            },
        )

    def test_nearly_empty_files(self) -> None:
        for config in (None, {"cameras": None}, {"cameras": {}, "record": None}):
            with self.subTest(config):
                self.use_file(config)
                self.assertEqual(
                    self.client.get("/builder/settings").json(),
                    {"shared": {}, "cameras": {}},
                )


class TestLastDay(BuilderTest):
    def add_recording(self, id: str, age: float, **values: Any) -> None:
        start = time.time() - age
        Recordings.insert(
            **{
                "id": id,
                "path": id,
                "camera": "front_door",
                "start_time": start,
                "end_time": start + 10,
                "duration": 10,
                **values,
            }
        ).execute()

    def test_counts(self) -> None:
        now = time.time()

        for id, age in (("a", 1), ("b", 23), ("c", 25)):
            self.insert_mock_event(id, start_time=now - age * HOUR)

        self.add_recording("1", HOUR, motion_heatmap={"5": 3, "6": 1})
        self.add_recording("2", 2 * HOUR, motion_heatmap={"5": 4})
        self.add_recording("3", 3 * HOUR)
        # none of these counts
        self.add_recording("4", 25 * HOUR, motion_heatmap={"5": 100})
        self.add_recording("5", HOUR, motion_heatmap={"5": 9}, stream_type="sub")
        self.add_recording("6", HOUR, motion_heatmap={"5": 9}, camera="other")

        self.assertEqual(
            self.client.get("/builder/last_day").json(),
            {
                "front_door": {
                    "objects": {"Mock": 2},
                    "movement": {"5": 7, "6": 1},
                }
            },
        )


class TestRecordTrial(BuilderTest):
    path = "/builder/record_trial/front_door"

    def tearDown(self) -> None:
        self.client.delete(self.path)
        super().tearDown()

    @property
    def record(self) -> Any:
        return self.app.frigate_config.cameras["front_door"].record

    def start(self, days: float = 5) -> dict[str, Any]:
        response = self.client.post(self.path, json={"days": days})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_records_until_it_ends(self) -> None:
        before = self.record
        self.assertTrue(self.start()["success"])
        self.assertTrue(self.record.enabled)
        self.assertTrue(self.record.enabled_in_config)
        self.assertEqual(self.record.continuous.days, 5)
        self.assertEqual(
            self.published(), [("config/cameras/front_door/record", self.record)]
        )

        self.client.delete(self.path)
        self.assertIs(self.record, before)
        self.assertFalse(before.enabled)
        self.assertEqual(
            self.published()[1:], [("config/cameras/front_door/record", before)]
        )
        # nothing more to stop
        self.client.delete(self.path)
        self.assertEqual(len(self.published()), 2)

    def test_twice_in_a_row_still_goes_back(self) -> None:
        before = self.record
        self.start(5)
        self.start(6)
        self.assertEqual(self.record.continuous.days, 6)
        self.client.delete(self.path)
        self.assertIs(self.record, before)

    def test_ends_by_itself(self) -> None:
        before = self.record

        with patch.object(builder, "TRIAL_TIME", 0.05):
            self.start()
            deadline = time.monotonic() + 5

            while self.record is not before and time.monotonic() < deadline:
                time.sleep(0.01)

        self.assertIs(self.record, before)

    def test_keeps_what_was_saved_meanwhile(self) -> None:
        self.start()
        self.minimal_config["record"] = {"enabled": True, "continuous": {"days": 9}}
        self.app.frigate_config = FrigateConfig(**self.minimal_config)
        self.client.delete(self.path)
        self.assertTrue(self.record.enabled)
        self.assertEqual(self.published()[-1][1].continuous.days, 9)

    def test_camera_was_removed_meanwhile(self) -> None:
        self.start()
        cameras = self.app.frigate_config.cameras
        camera = cameras.pop("front_door")

        try:
            response = self.client.delete(self.path)
            self.assertEqual(response.status_code, 200)
        finally:
            cameras["front_door"] = camera

    def test_no_stream_to_record(self) -> None:
        # the only stream of a camera is recorded anyway
        self.minimal_config["cameras"]["front_door"]["ffmpeg"]["inputs"] = [
            {"path": "rtsp://10.0.0.1:554/sub", "roles": ["detect"]},
            {"path": "rtsp://10.0.0.1:554/main", "roles": ["audio"]},
        ]
        self.make_app()
        self.assertEqual(self.start(), {"success": False, "trouble": "no_stream"})
        self.assertEqual(self.published(), [])

    def test_wrong_requests(self) -> None:
        response = self.client.post("/builder/record_trial/other", json={"days": 1})
        self.assertEqual(response.status_code, 404)
        response = self.client.post(self.path, json={"days": 0})
        self.assertEqual(response.status_code, 422)


class TestMotionTrial(BuilderTest):
    path = "/builder/motion_trial/front_door"
    topic = "config/cameras/front_door/motion_trial"
    wanted = {"threshold": 55, "contour_area": 3, "improve_contrast": False}

    def tearDown(self) -> None:
        self.client.delete(self.path)
        super().tearDown()

    @property
    def motion(self) -> Any:
        return self.app.frigate_config.cameras["front_door"].motion

    def start(self, **changes: Any) -> None:
        response = self.client.post(self.path, json={**self.wanted, **changes})
        self.assertEqual(response.status_code, 200, response.text)

    def test_only_the_camera_hears_of_it(self) -> None:
        before = self.motion.model_dump()
        self.start()
        [(topic, tried)] = self.published()
        self.assertEqual(topic, self.topic)
        self.assertEqual({key: getattr(tried, key) for key in self.wanted}, self.wanted)
        # masks and all the rest still count
        self.assertIs(tried.rasterized_mask, self.motion.rasterized_mask)
        # it must not look as if this was saved
        self.assertEqual(self.motion.model_dump(), before)

    def test_goes_back_once(self) -> None:
        self.start()
        self.start(threshold=60)
        self.client.delete(self.path)
        self.client.delete(self.path)
        self.assertEqual([one.threshold for _, one in self.published()], [55, 60, 30])

    def test_ends_by_itself(self) -> None:
        with patch.object(builder, "TRIAL_TIME", 0.05):
            self.start()
            deadline = time.monotonic() + 5

            while len(self.published()) < 2 and time.monotonic() < deadline:
                time.sleep(0.01)

        self.assertEqual(self.published()[-1], (self.topic, self.motion))

    def test_goes_back_to_what_was_saved_meanwhile(self) -> None:
        self.start()
        self.minimal_config["cameras"]["front_door"]["motion"] = {"threshold": 44}
        self.app.frigate_config = FrigateConfig(**self.minimal_config)
        self.client.delete(self.path)
        self.assertEqual(self.published()[-1][1].threshold, 44)

    def test_wrong_requests(self) -> None:
        response = self.client.post("/builder/motion_trial/other", json=self.wanted)
        self.assertEqual(response.status_code, 404)

        for wrong in ({"threshold": 0}, {"threshold": 256}, {"contour_area": -1}):
            with self.subTest(wrong):
                response = self.client.post(self.path, json={**self.wanted, **wrong})
                self.assertEqual(response.status_code, 422)

        self.assertEqual(self.published(), [])


class TestSeveralSections(BuilderTest):
    """A block can change several sections, which has to happen in one go."""

    def save(self, camera: dict[str, Any], **body: Any) -> Any:
        return self.client.put(
            "/config/set",
            json={
                "requires_restart": 0,
                "config_data": {"cameras": {"front_door": camera}},
                **body,
            },
        )

    def test_all_of_them_are_told(self) -> None:
        self.use_file(self.minimal_config)
        topics = [f"config/cameras/front_door/{one}" for one in ("zones", "review")]
        response = self.save(
            {
                "zones": {"porch": {"coordinates": "0,0,1,0,1,1"}},
                "review": {"alerts": {"required_zones": ["porch"]}},
            },
            update_topics=[*topics, "config/cameras/*/objects"],
        )
        self.assertEqual(response.status_code, 200, response.text)
        told = dict(self.published())
        self.assertEqual(list(told), [*topics, "config/cameras/front_door/objects"])
        self.assertIn("porch", told[topics[0]])
        self.assertEqual(told[topics[1]].alerts.required_zones, ["porch"])

    def test_nothing_happens_if_one_is_wrong(self) -> None:
        file = self.use_file(self.minimal_config)

        with open(file) as saved:
            before = saved.read()

        response = self.save(
            {
                "zones": {"porch": {"coordinates": "0,0,1,0,1,1"}},
                "review": {"alerts": {"required_zones": ["garage"]}},
            },
            update_topics=["config/cameras/front_door/zones"],
        )
        self.assertEqual(response.status_code, 400)

        with open(file) as saved:
            self.assertEqual(saved.read(), before)

        self.assertEqual(self.published(), [])


class TestUndo(BuilderTest):
    """The answer to a change tells how to take it back."""

    def save(self, config_data: dict[str, Any], undoable: bool = True) -> Any:
        response = self.client.put(
            "/config/set",
            json={
                "requires_restart": 0,
                "config_data": config_data,
                "undoable": undoable,
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def read(self, file: str) -> Any:
        with open(file) as saved:
            return ruamel.yaml.YAML(typ="safe").load(saved)

    def test_back_and_forth(self) -> None:
        zone = {"coordinates": "0,0,1,0,1,1", "inertia": 5}
        mask = {"coordinates": "0,0,1,0,1,1"}
        camera = self.minimal_config["cameras"]["front_door"]
        camera["zones"] = {"porch": zone}
        camera["review"] = {"alerts": {"required_zones": ["porch"]}}
        camera["objects"] = {"track": ["person"], "filters": {"person": {}}}
        self.make_app()
        file = self.use_file(self.minimal_config)
        before = self.read(file)

        for change in (
            # something new, in sections that weren't there
            {"cameras": {"front_door": {"motion": {"mask": {"a": mask}}}}},
            {"cameras": {"front_door": {"zones": {"door": zone}}}},
            # something else than before
            {"cameras": {"front_door": {"objects": {"track": ["car", "dog"]}}}},
            {"record": {"enabled": True, "continuous": {"days": 3}}},
            {
                "cameras": {
                    "front_door": {"ffmpeg": {"inputs": {"0": {"roles": ["detect"]}}}}
                }
            },
            # nothing anymore
            {
                "cameras": {
                    "front_door": {
                        "zones": {"porch": None},
                        "review": {"alerts": {"required_zones": None}},
                    }
                }
            },
            {"record": {"enabled": None}},
            {
                "model_library": {
                    "models": {"yard": {"things": [{"number": 0, "label": "fire"}]}}
                }
            },
        ):
            with self.subTest(change):
                undo = self.save(change)["undo"]
                self.assertNotEqual(self.read(file), before)
                self.save(undo)
                self.assertEqual(self.read(file), before)

    def test_no_empty_sections(self) -> None:
        self.minimal_config["cameras"]["front_door"]["motion"] = {
            "mask": {"a": {"coordinates": "0,0,1,0,1,1"}}
        }
        file = self.use_file(self.minimal_config)
        change = {"cameras": {"front_door": {"motion": {"mask": {"a": None}}}}}

        answer = self.save(change, undoable=False)
        self.assertNotIn("undo", answer)
        self.assertEqual(
            self.read(file)["cameras"]["front_door"]["motion"], {"mask": {}}
        )

        file = self.use_file(self.minimal_config)
        self.save(change)
        self.assertNotIn("motion", self.read(file)["cameras"]["front_door"])
