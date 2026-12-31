"""Tests for how the CPU saver is configured and wired into the frame loop."""

import importlib
import multiprocessing
import queue
import unittest
from collections import deque
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np
import zmq

import frigate.object_detection.base as detection
from frigate.browser_detection.help import MAX_UNANSWERED, DeviceHelp
from frigate.browser_detection.looks import SeenObject, TrackedLooks
from frigate.camera import CameraMetrics
from frigate.camera.resting import RestNotes
from frigate.config import CameraConfig, FrigateConfig
from frigate.config.camera.profile import CameraProfileConfig
from frigate.config.config import NEW_CONFIG_MODELS
from frigate.config.profile import ProfileDefinitionConfig
from frigate.config.profile_manager import ProfileManager
from frigate.const import REPLAY_CAMERA_PREFIX
from frigate.detectors import create_detector
from frigate.detectors.detector_config import ModelConfig
from frigate.detectors.plugins.cpu_tfl import CpuDetectorConfig
from frigate.ffmpeg_presets import COMPRESSED_OUTPUT_ARGS
from frigate.track.norfair_tracker import NorfairTracker
from frigate.util.object import create_empty_regions_grid
from frigate.video.region_planner import RegionPlanner

# the package exports a function of the same name as its module
video = importlib.import_module("frigate.video.detect")

HEIGHT, WIDTH, FPS = 480, 640, 5
START = 1_700_000_000.0


@patch("frigate.detectors.detector_config.load_labels", return_value={0: "person"})
def make_config(_labels, models=None, detect=None, cameras=None) -> FrigateConfig:
    return FrigateConfig(
        mqtt={"enabled": False},
        models=models or [{"devices": ["cpu"]}],
        detect={"width": WIDTH, "height": HEIGHT, "fps": FPS, **(detect or {})},
        cameras={
            name: {
                "ffmpeg": {
                    "inputs": [{"path": "rtsp://127.0.0.1/x", "roles": ["detect"]}]
                },
                "detect": {"enabled": True, **camera},
            }
            for name, camera in (cameras or {"front": {}}).items()
        },
    )


class TestConfig(unittest.TestCase):
    def enabled(self, config, camera="front"):
        return config.cameras[camera].detect.cpu_saver.enabled

    def rests(self, config, camera="front"):
        return config.cameras[camera].detect.cpu_saver.rest

    def test_on_by_default_when_the_model_runs_on_the_cpu(self):
        cases = (
            (["cpu"], True),
            (["cpu:2"], True),
            (["openvino:CPU"], True),
            (["openvino:GPU"], False),
            (["edgetpu:usb"], False),
        )

        for devices, expected in cases:
            with self.subTest(devices=devices):
                config = make_config(models=[{"devices": devices}])

                self.assertEqual(self.enabled(config), expected)
                # or every camera would read as overriding the global setting
                self.assertEqual(config.detect.cpu_saver.enabled, expected)

    def test_an_explicit_choice_wins(self):
        off, on = ({"cpu_saver": {"enabled": value}} for value in (False, True))
        gpu = [{"devices": ["openvino:GPU"]}]

        self.assertFalse(self.enabled(make_config(detect=off)))
        self.assertFalse(self.enabled(make_config(cameras={"front": off})))
        self.assertTrue(self.enabled(make_config(detect=off, cameras={"front": on})))
        self.assertTrue(self.enabled(make_config(models=gpu, detect=on)))

    def test_every_camera_follows_its_own_model(self):
        config = make_config(
            models=[
                {"scene": "outdoor", "devices": ["openvino:GPU"]},
                {"scene": "indoor", "devices": ["cpu"]},
            ],
            detect={"scene": "outdoor"},
            cameras={"yard": {}, "hall": {"scene": "indoor"}},
        )

        self.assertFalse(self.enabled(config, "yard"))
        self.assertTrue(self.enabled(config, "hall"))

    def test_resting_does_not_depend_on_the_model(self):
        for devices in (["cpu"], ["openvino:GPU"], ["edgetpu:usb"]):
            with self.subTest(devices=devices):
                config = make_config(models=[{"devices": devices}])

                self.assertIs(self.rests(config), True)
                self.assertIs(config.detect.cpu_saver.rest, True)

    def test_switching_the_saver_off_means_all_of_it(self):
        off, on = ({"cpu_saver": {"enabled": value}} for value in (False, True))
        rests, awake = ({"cpu_saver": {"rest": value}} for value in (True, False))
        only_rests = {"cpu_saver": {"enabled": False, "rest": True}}
        cases = (
            # the setting for all cameras, that of one, and whether that one rests
            (off, {}, False),
            ({}, off, False),
            # it's the last word, even if all others were told to rest
            (rests, off, False),
            (only_rests, off, False),
            (off, on, True),
            (off, rests, True),
            (awake, {}, False),
            (awake, on, False),
            (awake, rests, True),
            (only_rests, {}, True),
            ({}, only_rests, True),
        )

        for general, own, expected in cases:
            with self.subTest(general=general, own=own):
                config = make_config(detect=general, cameras={"front": own})

                self.assertIs(self.rests(config), expected)

    def test_a_profile_that_switches_the_saver_off(self):
        for own, expected in (
            ({"enabled": False}, (False, False)),
            ({"enabled": False, "rest": True}, (False, True)),
            ({"rest": False}, (True, False)),
        ):
            with self.subTest(own=own):
                config = make_config()
                config.profiles = {"night": ProfileDefinitionConfig(friendly_name="N")}
                camera = config.cameras["front"]
                camera.profiles = {
                    "night": CameraProfileConfig(detect={"cpu_saver": own})
                }
                manager = ProfileManager(config, None)

                for profile, values in (("night", expected), (None, (True, True))):
                    self.assertIsNone(manager.apply_profile_to_config(profile))
                    saver = camera.detect.cpu_saver
                    self.assertEqual((saver.enabled, saver.rest), values)

    def test_new_installs_use_it(self):
        config = make_config(models=NEW_CONFIG_MODELS)

        self.assertEqual(config.primary_model.path, "/cpu_model.tflite")
        self.assertTrue(self.enabled(config))

    @patch("frigate.detectors.api_types", {"cpu": MagicMock()})
    def test_warns_only_about_models_that_are_slow_on_the_cpu(self):
        for elastic in (True, False):
            model = ModelConfig(path="/config/model.tflite")
            model._elastic = elastic

            with self.subTest(elastic=elastic):
                context = self.assertNoLogs if elastic else self.assertLogs

                with context("frigate.detectors", "WARNING"):
                    create_detector(CpuDetectorConfig(type="cpu", model=model))

    def make_camera(self, name="front", ffmpeg=None, **camera) -> CameraConfig:
        inputs = [{"path": "rtsp://127.0.0.1/x", "roles": ["detect"]}]
        config = FrigateConfig(
            mqtt={"enabled": False},
            detect={"width": WIDTH, "height": HEIGHT, "fps": FPS},
            cameras={name: {"ffmpeg": {"inputs": inputs, **(ffmpeg or {})}, **camera}},
        )
        return config.cameras[name]

    def test_cameras_rest_unless_ffmpeg_has_to_decode(self):
        yard = {"yard": {"coordinates": "0,0,1,0,1,1,0,1"}}
        tracking = {"enabled": True, "required_zones": ["yard"]}
        moving = {"host": "10.0.0.1", "autotracking": tracking}
        cuvid = {"input_args": "-rtsp_transport tcp -c:v h264_cuvid"}
        gray = {"output_args": {"detect": "-f rawvideo -pix_fmt gray"}}
        record = {"output_args": {"record": "preset-record-generic"}}
        cases = {
            "by default": ({}, None),
            # it only tells what there is for streams that are too much for the CPU
            "graphics chip": ({"ffmpeg": {"hwaccel_args": "preset-vaapi"}}, None),
            "own way to use one": (
                {"ffmpeg": {"hwaccel_args": "-hwaccel vaapi"}},
                "arguments",
            ),
            "decoder of its own": ({"ffmpeg": cuvid}, "arguments"),
            "output of its own": ({"ffmpeg": gray}, "arguments"),
            "own way to record": ({"ffmpeg": record}, None),
            "camera that follows": ({"onvif": moving, "zones": yard}, "autotracking"),
            "replay": ({"name": f"{REPLAY_CAMERA_PREFIX}front"}, "replay"),
        }

        for case, (options, obstacle) in cases.items():
            with self.subTest(case):
                camera = self.make_camera(**options)

                self.assertEqual(camera.rest_obstacle, obstacle)
                self.assertIs(camera.can_rest, obstacle is None)

    def test_knows_whether_there_is_a_graphics_chip(self):
        vaapi, qsv = "preset-vaapi", "preset-intel-qsv-h264"
        cases = (
            # the setting for all streams, that of the stream for detection, and what
            # Frigate finds by itself
            ("auto", None, vaapi, True),
            ("auto", None, "", False),
            (qsv, None, "", True),
            ([], None, vaapi, False),
            ([], qsv, "", True),
            ("-hwaccel vaapi", None, vaapi, False),
            (vaapi, "-hwaccel qsv", vaapi, False),
        )

        for general, own, found, expected in cases:
            with (
                self.subTest(general=general, own=own, found=found),
                patch("frigate.config.config.auto_detect_hwaccel", return_value=found),
            ):
                stream = {"path": "rtsp://127.0.0.1/x", "roles": ["detect"]}

                if own is not None:
                    stream["hwaccel_args"] = own

                camera = self.make_camera(
                    ffmpeg={"hwaccel_args": general, "inputs": [stream]}
                )

                self.assertIs(camera.has_video_chip, expected)

    def test_resting_can_be_switched_off(self):
        for saver in ({"enabled": False}, {"rest": False}):
            with self.subTest(saver=saver):
                camera = self.make_camera(detect={"cpu_saver": saver})

                self.assertFalse(camera.can_rest)

    def test_command_that_passes_on_the_stream(self):
        config = FrigateConfig(
            mqtt={"enabled": False},
            record={"enabled": True},
            cameras={
                "front": {
                    "ffmpeg": {
                        "inputs": [
                            {"path": "rtsp://127.0.0.1/sub", "roles": ["audio"]},
                            {
                                "path": "rtsp://127.0.0.1/main",
                                "roles": ["detect", "record"],
                            },
                        ]
                    },
                    "detect": {"width": WIDTH, "height": HEIGHT, "fps": FPS},
                }
            },
        ).cameras["front"]
        usual = next(c["cmd"] for c in config.ffmpeg_cmds if "detect" in c["roles"])

        passed_on = config.compressed_detect_cmd

        # the same but for the output to detection, so recordings don't change
        output = usual.index("-r")
        self.assertEqual(passed_on[:output], usual[:output])
        self.assertIn("rtsp://127.0.0.1/main", passed_on)
        self.assertIn("segment", passed_on)
        self.assertEqual(passed_on[output:], [*COMPRESSED_OUTPUT_ARGS, "pipe:"])

    def test_resting_while_somebody_watches_is_a_choice_for_each_camera(self):
        off, on = ({"cpu_saver": {"rest_while_watched": v}} for v in (False, True))

        for everywhere, front, expected in (
            ({}, {}, True),
            (off, {}, False),
            ({}, off, False),
            (off, on, True),
        ):
            with self.subTest(everywhere=everywhere, front=front):
                config = make_config(detect=everywhere, cameras={"front": front})
                saver = config.cameras["front"].detect.cpu_saver

                self.assertIs(saver.rest_while_watched, expected)
                # that's only about when somebody does
                self.assertIs(saver.rest, True)

    def test_delay_has_limits(self):
        for delay in (0, 60):
            with self.assertRaises(ValueError):
                make_config(detect={"cpu_saver": {"max_delay": delay}})


class TestDetectorProcess(unittest.TestCase):
    def test_request_with_another_size(self):
        """What a camera writes is what the detector process reads."""
        buffer = bytearray(320 * 320 * 3)
        remote = detection.RemoteObjectDetector.__new__(detection.RemoteObjectDetector)
        remote.name = "front"
        remote.labels = {0: "person"}
        remote.unnamed_class_ids = set()
        remote.fps = MagicMock()
        remote.stop_event = MagicMock(is_set=lambda: False)
        remote.shm = SimpleNamespace(buf=buffer)
        remote.np_shm = np.ndarray((1, 320, 320, 3), np.uint8, buffer)
        remote.out_np_shm = np.zeros((20, 6), np.float32)
        remote.out_np_shm[0] = [0, 0.9, 0.1, 0.2, 0.3, 0.4]
        remote.detection_queue = queue.Queue()
        remote.detector_subscriber = MagicMock()
        remote.detector_subscriber.socket.recv_string.side_effect = zmq.Again()

        rng = np.random.default_rng(0)
        small, full = (
            rng.integers(0, 255, (1, *shape, 3), dtype=np.uint8)
            for shape in ((96, 160), (320, 320))
        )

        for image, elastic, request in (
            (small, True, ("front", 96, 160)),
            (full, False, "front"),
        ):
            with self.subTest(request=request):
                found = remote.detect(image, elastic=elastic)

                self.assertEqual([d[0] for d in found], ["person"])
                self.assertEqual(remote.detection_queue.get_nowait(), request)

                size = request[1:] if elastic else None
                mapped = detection.map_input_frame(
                    SimpleNamespace(write=lambda _: buffer),
                    "front",
                    SimpleNamespace(height=320, width=320),
                    size,
                )
                np.testing.assert_array_equal(mapped, image)

    @patch.object(detection, "ObjectDetectorPublisher")
    @patch.object(detection, "SharedMemoryFrameManager")
    @patch.object(detection, "LocalObjectDetector")
    def test_runner_picks_the_model(self, detector, frames, publisher):
        frames.return_value.write.return_value = bytearray(320 * 320 * 3)
        detector.return_value.detect_raw.return_value = np.full((20, 6), 1.0)
        detector.return_value.detect_elastic.return_value = np.full((20, 6), 2.0)

        runner = detection.DetectorRunner.__new__(detection.DetectorRunner)
        runner.pre_run_setup = MagicMock()
        runner.config = MagicMock()
        runner.detector_config = SimpleNamespace(
            model=SimpleNamespace(height=320, width=320),
            find_address=lambda: None,
        )
        runner.cameras = []
        runner.start_time = SimpleNamespace(value=0.0)
        runner.avg_speed = MagicMock()
        output = np.zeros((20, 6), np.float32)
        runner.outputs = {"front": {"np": output}}
        runner.detection_queue = multiprocessing.Queue()
        self.addCleanup(runner.detection_queue.close)

        for request, method, shape, value in (
            ("front", "detect_raw", (1, 320, 320, 3), 1.0),
            (("front", 96, 160), "detect_elastic", (1, 96, 160, 3), 2.0),
        ):
            with self.subTest(request=request):
                runner.detection_queue.put(request)
                runner.stop_event = MagicMock()
                runner.stop_event.is_set.side_effect = [False, True]

                runner.run()

                (image,) = getattr(detector.return_value, method).call_args.args
                self.assertEqual(image.shape, shape)
                self.assertTrue((output == value).all())
                publisher.return_value.publish.assert_called_with("front")


class Scene:
    """A camera that a bright figure walks past, then stops in front of."""

    SIZE = (24, 60)
    WALK = 30

    def __init__(self, frames):
        self.count = frames
        blocks = np.array([[90, 40, 150, 90], [180, 90, 90, 40], [90, 150, 40, 90]])
        self.background = np.kron(blocks, np.ones((160, 160))).astype(np.uint8)
        self.on_frame = lambda index: None
        self.index = -1
        # by how many frames each one is after the one before
        self.passed = []

    def box(self, index):
        x = 60 + 12 * min(index, self.WALK)
        return (x, 200, x + self.SIZE[0], 200 + self.SIZE[1])

    # the frame manager
    def get(self, name, shape):
        # the tracker asks for the same frame again
        if int(name) != self.index:
            self.index = int(name)
            self.on_frame(self.index)

        luma = self.background.copy()
        x1, y1, x2, y2 = self.box(self.index)
        luma[y1:y2, x1:x2] = 235
        return np.vstack([luma, np.full((HEIGHT // 2, WIDTH), 128, np.uint8)])

    def close(self, name):
        pass

    # the motion detector
    def detect(self, frame, frames_passed=1):
        self.passed.append(frames_passed)

        if self.index >= self.WALK:
            return []

        x1, y1, x2, y2 = self.box(self.index)
        return [(x1 - 12, y1, x2, y2)]

    def is_calibrating(self):
        return False

    def stop(self):
        pass


class Flag(Scene):
    """A flag in the wind, until somebody bright comes by at last."""

    BOX = (420, 60, 480, 100)
    CALM = 30 * FPS

    def box(self, index):
        x = 60 + 12 * (index - self.CALM)
        return (x, 300, x + self.SIZE[0], 300 + self.SIZE[1])

    def get(self, name, shape):
        if int(name) >= self.CALM:
            frame = super().get(name, shape)
        else:
            if int(name) != self.index:
                self.index = int(name)
                self.on_frame(self.index)

            blank = np.full((HEIGHT // 2, WIDTH), 128, np.uint8)
            frame = np.vstack([self.background, blank])

        x1, y1, x2, y2 = self.BOX
        frame[y1:y2, x1:x2] = 120 if self.index % 2 else 200
        return frame

    def detect(self, frame, frames_passed=1):
        self.passed.append(frames_passed)
        return [self.BOX] + [self.box(self.index)] * (self.index >= self.CALM)


class Patrol(Scene):
    """Somebody who walks to and fro all the time."""

    WALK = 100_000

    def box(self, index):
        x = 60 + abs((12 * index + 500) % 1000 - 500)
        return (x, 200, x + self.SIZE[0], 200 + self.SIZE[1])


class Detector:
    """Finds the bright figure in whatever region it is given."""

    def __init__(self):
        self.fps = MagicMock()
        self.shapes = []

    def detect(self, tensor_input, elastic=False):
        self.shapes.append((tensor_input.shape[1:3], elastic))
        height, width = tensor_input.shape[1:3]
        ys, xs = np.nonzero(tensor_input[0].min(axis=2) > 235)

        if len(ys) < 100:
            return []

        return [
            (
                "person",
                0.8,
                (
                    ys.min() / height,
                    xs.min() / width,
                    (ys.max() + 1) / height,
                    (xs.max() + 1) / width,
                ),
            )
        ]


class FramesToCome(queue.Queue):
    """Frames that the loop has to wait for."""

    def __init__(self, on_wait):
        super().__init__()
        # lets some time pass, and returns whether it takes longer until the next one
        self.on_wait = on_wait

    def get(self, block=True, timeout=None):
        if self.queue and self.on_wait(timeout, self.queue[0][1]):
            raise queue.Empty

        return super().get(False)


class FrameLoopTest(unittest.TestCase):
    def run_loop(
        self,
        saver,
        elastic=True,
        frames=60,
        on_frame=None,
        notes=None,
        make_devices=None,
        rest=None,
        make_scene=Scene,
        on_wait=None,
    ):
        config = make_config(
            detect={"cpu_saver": {"enabled": saver, "rest": rest}},
        )
        camera = config.cameras["front"]
        model = config.model_for_camera("front")
        model._elastic = elastic
        scene, detector = make_scene(frames), Detector()
        devices = make_devices and make_devices(camera, model, detector)
        metrics = CameraMetrics(
            MagicMock(Value=lambda _, value: SimpleNamespace(value=value))
        )
        # how many regions had been run by the start of each frame
        looks = []
        scene.on_frame = lambda index: (
            looks.append(len(detector.shapes)),
            on_frame and on_frame(index, camera),
        )
        # a disabled camera is left waiting, so stop after a few rounds
        stop = iter((False, False, True))

        ptz = MagicMock()
        ptz.autotracker_enabled.value = False
        tracker = NorfairTracker(camera, ptz)
        tracker.frame_manager = scene
        frame_queue = FramesToCome(on_wait) if on_wait else queue.Queue()
        results = queue.Queue()

        for i in frames if isinstance(frames, list) else range(frames):
            frame_queue.put((str(i), START + i / FPS))

        last_time = frame_queue.queue[-1][1]

        def is_done():
            if on_wait:
                return any(time == last_time for _, _, time, *_ in results.queue)

            return not camera.enabled and next(stop)

        with patch.object(video, "CameraConfigUpdateSubscriber") as subscriber:
            subscriber.return_value.check_for_updates.return_value = {
                "enabled": ["front"]
            }
            video.process_frames(
                MagicMock(),
                frame_queue,
                camera.frame_shape,
                model,
                camera,
                scene,
                scene,
                detector,
                tracker,
                results,
                metrics,
                MagicMock(is_set=is_done),
                ptz,
                create_empty_regions_grid(),
                exit_on_empty=not on_wait,
                devices=devices,
                notes=notes,
            )

        looks.append(len(detector.shapes))
        return SimpleNamespace(
            results=list(results.queue),
            shapes=detector.shapes,
            looks=np.diff(looks),
            scene=scene,
            metrics=metrics,
            tracker=tracker,
        )

    def assert_followed(self, run):
        """The figure is one object, wherever it goes."""
        ids = set()

        for _, name, time, objects, *_ in run.results:
            i = round((time - START) * FPS)

            # there's no picture of what is told in between
            if name is None:
                continue

            # the tracker wants to see something a few times before it reports it
            if i < 5:
                continue

            self.assertEqual(len(objects), 1, f"frame {i}")
            (obj,) = objects.values()
            ids.add(obj["id"])
            np.testing.assert_allclose(obj["box"], run.scene.box(i), atol=4)

        self.assertEqual(len(ids), 1)

    def assert_rests(self, run):
        """Once the figure stands still it is only checked every max_delay."""
        looks = run.looks[Scene.WALK + 8 :]
        self.assertLessEqual(looks.sum(), len(looks) // FPS)

    def assert_not_measured(self, run):
        self.assertLess(run.metrics.detection_work.value, 0)
        self.assertLess(run.metrics.detection_work_saved.value, 0)

    def rest(self, frames, asked, saver=True, **options):
        """Run frames, about some of which a resting camera asks before anything else."""
        notes = RestNotes(bytearray(RestNotes.SIZE), MagicMock())
        said = {}

        def ask(index, camera):
            # what it said about the frame before
            if self.last is not None:
                answer = (notes.news_at > 0, notes.seen_at, notes.busy_at)
                said.setdefault(self.last, answer)

            self.last = index
            notes.news_at = 0
            is_question = index in asked and index not in said
            notes.looked_at = START + index / FPS if is_question else 0

        self.last = None
        run = self.run_loop(
            saver=saver, rest=True, frames=frames, on_frame=ask, notes=notes, **options
        )
        times = [round((time - START) * FPS) for _, _, time, *_ in run.results]
        return run, times, said


class TestFrameLoop(FrameLoopTest):
    def test_follows_objects_like_before_with_less_work(self):
        def pixels(run):
            return sum(height * width for (height, width), _ in run.shapes)

        before = self.run_loop(saver=False)
        after = self.run_loop(saver=True)

        self.assert_followed(before)
        self.assert_followed(after)
        self.assertTrue(all(shape == ((320, 320), False) for shape in before.shapes))
        self.assertTrue(all(elastic for _, elastic in after.shapes))
        self.assertLess(pixels(after), 0.35 * pixels(before))
        self.assert_rests(after)

    def test_statistics_tell_how_much_is_saved(self):
        metrics = self.run_loop(saver=True, frames=30 * FPS).metrics
        work = metrics.detection_work.value
        saved = metrics.detection_work_saved.value

        self.assertGreater(saved / (work + saved), 0.6)

    def test_works_with_a_model_that_has_one_input_size(self):
        run = self.run_loop(saver=True, elastic=False)

        self.assert_followed(run)
        self.assertTrue(all(shape == ((320, 320), False) for shape in run.shapes))
        self.assert_rests(run)

    def test_can_be_switched_while_running(self):
        switched = 15

        for first in (True, False):

            def switch(index, camera, first=first):
                if index == switched:
                    camera.detect.cpu_saver.enabled = not first

            with self.subTest(first=first):
                run = self.run_loop(saver=first, frames=30 * FPS, on_frame=switch)

                self.assert_followed(run)
                until = run.looks[:switched].sum()
                self.assertEqual({e for _, e in run.shapes[:until]}, {first})
                self.assertEqual({e for _, e in run.shapes[until:]}, {not first})

                if first:
                    self.assert_not_measured(run)
                else:
                    self.assertGreater(run.metrics.detection_work_saved.value, 0)

    def test_a_disabled_camera_saves_nothing(self):
        def disable(index, camera):
            camera.enabled = index < 20

        run = self.run_loop(saver=True, on_frame=disable)

        self.assertEqual(len(run.results), 21)
        self.assert_not_measured(run)

    def test_objects_keep_the_surroundings_for_snapshots(self):
        run = self.run_loop(saver=True)

        for _, _, _, objects, *_ in run.results[5:]:
            for obj in objects.values():
                x1, y1, x2, y2 = obj["region"]
                self.assertEqual(x2 - x1, y2 - y1)
                self.assertGreaterEqual(x2 - x1, 320)

    def test_pausing_detection_pauses_the_saver(self):
        def pause(index, camera):
            camera.detect.enabled = not 20 <= index < 40

        run = self.run_loop(saver=True, on_frame=pause)

        self.assertEqual(run.looks[20:40].sum(), 0)
        # what changed in the meantime is unknown, so everything is looked at
        self.assertGreater(run.looks[40], 0)

    def test_resting_camera_is_told_about_news(self):
        """It's told that the figure moves, and nothing is reported by then."""
        frames = [*range(10), 14, *range(11, 20)]

        for saver in (True, False):
            with self.subTest(saver=saver):
                run, times, said = self.rest(frames, [14], saver)

                news, seen_at, busy_at = said[14]
                self.assertTrue(news)
                self.assertEqual(seen_at, START + 9 / FPS)
                self.assertEqual(busy_at, START + 14 / FPS)
                # then all that led to it, and it's no question the next time
                self.assertEqual(times, [*range(10), *range(11, 20)])
                self.assertFalse(any(news for i, (news, *_) in said.items() if i != 14))

    def test_resting_camera_is_told_that_nothing_happens(self):
        still = Scene.WALK + 60
        asked = [still + 5, still + 10, still + 15]
        frames = [*range(still + 1), *asked, still + 16]

        for saver in (True, False):
            with self.subTest(saver=saver):
                run, times, said = self.rest(frames, asked, saver)

                for index in asked:
                    news, seen_at, busy_at = said[index]
                    self.assertFalse(news)
                    self.assertEqual(seen_at, START + index / FPS)

                # those stand for all that were left out
                self.assertEqual(times, frames)
                self.assertEqual(run.scene.passed[-4:], [5, 5, 5, 1])
                (obj,) = run.results[-1][3].values()
                self.assertGreater(obj["motionless_count"], 60)

    def test_what_stands_still_is_checked_as_often_during_a_rest(self):
        """Every 10 seconds, no matter how few pictures that is."""
        still = Scene.WALK + 70
        # half a minute with one picture per second
        asked = list(range(still + FPS, still + 30 * FPS + 1, FPS))

        run, _, _ = self.rest([*range(still + 1), *asked], asked, saver=False)

        checked = np.flatnonzero(run.looks[-len(asked) :])
        self.assertEqual(len(checked), 3)
        self.assertTrue((np.diff(checked) == 10 + 1).all(), checked)

    def test_a_flag_in_the_wind_keeps_no_camera_awake(self):
        frames = list(range(Flag.CALM + 5))

        for saver in (True, False):
            with self.subTest(saver=saver):
                run, _, said = self.rest(frames, [], saver, make_scene=Flag)

                busy = [i for i, (_, _, at) in said.items() if at == START + i / FPS]
                calm = [i for i in busy if i < Flag.CALM]
                # it takes a few looks to know that there's never anything behind it
                self.assertGreaterEqual(len(calm), 3)
                self.assertLess(calm[-1], 5 * FPS)
                self.assertEqual(busy[len(calm) :], frames[Flag.CALM : -1])
                self.assertIs(run.metrics.detection_work.value < 0, not saver)

    def test_nothing_is_learned_about_flags_without_need(self):
        with patch.object(RegionPlanner, "learn") as learn:
            self.run_loop(saver=False, frames=10)
            self.run_loop(
                saver=False,
                rest=False,
                frames=10,
                notes=RestNotes(bytearray(RestNotes.SIZE), MagicMock()),
            )

        learn.assert_not_called()

    def test_followed_objects_keep_a_camera_awake(self):
        frames = Scene.WALK + 80

        run, _, said = self.rest(list(range(frames)), asked=[])

        busy = [i for i, (_, _, at) in said.items() if at == START + i / FPS]
        threshold = 50
        self.assertEqual(busy[3:], list(range(busy[3], busy[-1] + 1)))
        self.assertAlmostEqual(busy[-1], Scene.WALK + threshold, delta=5)

    def run_short(self, frames, **options):
        """Run on a server that has no time for the other frames."""
        notes = RestNotes(bytearray(RestNotes.SIZE), MagicMock())
        notes.is_short = 1
        return self.run_loop(saver=True, frames=frames, notes=notes, **options)

    def test_frames_there_was_no_time_for_are_counted(self):
        run = self.run_short([0, 3, 6, 10, 14, 20, 26, 32, 40, 48])

        self.assertEqual(run.scene.passed, [1, 3, 3, 4, 4, 6, 6, 6, 8, 8])

        ids = set()

        for index, (_, _, _, objects, *_) in zip(
            [6, 10, 14, 20, 26, 32, 40, 48], run.results[2:], strict=True
        ):
            (obj,) = objects.values()
            ids.add(obj["id"])
            np.testing.assert_allclose(obj["box"], run.scene.box(index), atol=4)

        self.assertEqual(len(ids), 1)

    def test_objects_there_is_no_time_for_go_on(self):
        shorten = RegionPlanner._shorten

        def no_time(planner, plan, elapsed):
            shorten(planner, plan, elapsed)

            if 10 <= run_scene.index < 14:
                plan.looks, plan.expected = [], []
                plan.waiting = set(plan.objects)

        run_scene = SimpleNamespace(index=0)

        with patch.object(RegionPlanner, "_shorten", no_time):
            run = self.run_short(
                20, on_frame=lambda index, _: setattr(run_scene, "index", index)
            )

        self.assert_followed(run)
        self.assertEqual(run.looks[10:14].sum(), 0)
        waiting = [
            i
            for i, (_, _, _, objects, *_) in enumerate(run.results)
            for obj in objects.values()
            if obj["is_waiting"]
        ]
        self.assertEqual(waiting, [10, 11, 12, 13])


class FakeLooks:
    """The line to devices, at whose other end is the detector of the test."""

    def __init__(self, detector, is_elastic):
        self.detector = detector
        self.is_elastic = is_elastic
        self.can_look = True
        self.is_answering = True
        self.wanted = 0
        self.checked = 0

    def set_labels(self, labels):
        pass

    def take_reports(self):
        return []

    def want_tracks(self, is_wanted):
        pass

    def take_tracked(self, wait=0.0):
        return []

    def want(self):
        self.wanted += 1

    def look(self, pictures, min_score):
        for index, picture in enumerate(pictures):
            yield (
                index,
                self.detector.detect(picture, self.is_elastic())
                if self.is_answering
                else None,
            )

    def check(self, picture, region, found):
        self.checked += 1


class TestWithoutOwnDetector(TestFrameLoop):
    """The server isn't meant to detect, so only devices do."""

    def run_loop(self, saver, on_frame=None, **options):
        now = [0.0]

        def make_devices(camera, model, detector):
            with patch("frigate.browser_detection.help.DeviceLooks") as looks:
                looks.return_value.library_answers = deque()
                self.devices = DeviceHelp("front", camera, model, {}, is_alone=True)

            self.looks = self.devices.looks = FakeLooks(
                detector, lambda: model.elastic and camera.detect.cpu_saver.enabled
            )
            return self.devices

        def tell_time(index, camera):
            now[0] = index / FPS

            if on_frame:
                on_frame(index, camera)

        with patch("frigate.browser_detection.help.time") as clock:
            clock.monotonic = lambda: now[0]
            clock.time = lambda: START + now[0]
            return super().run_loop(
                saver, on_frame=tell_time, make_devices=make_devices, **options
            )

    def run_with_gap(self, gap, frames=60, what="is_answering"):
        """Let nobody answer for some frames."""
        return self.run_loop(
            saver=True,
            frames=frames,
            on_frame=lambda index, _: setattr(self.looks, what, index not in gap),
        )

    def test_objects_go_on_while_an_answer_is_missing(self):
        run = self.run_with_gap(range(12, 16))

        self.assert_followed(run)
        # that also shows how quick somebody is
        self.assertGreater(self.looks.checked, 0)
        self.assertGreater(self.looks.wanted, 0)
        # only what somebody has looked at is shown as such
        self.assertFalse(any(run.results[i][5] for i in range(12, 16)))

    def test_somebody_who_has_just_come_goes_on_as_well(self):
        # that's long before the tracker trusts an object to be there without a look
        gap = range(3, 8)
        run = self.run_with_gap(gap)

        self.assertEqual(len(run.results[2][3]), 1)
        self.assertTrue(all(len(run.results[i][3]) == 1 for i in gap))

    def test_gives_up_after_a_while(self):
        # by then, the figure has been standing there for long enough
        gap = Scene.WALK + 70
        seconds = round(MAX_UNANSWERED)
        run = self.run_with_gap(range(gap, 1000), frames=gap + 3 * seconds * FPS)

        self.assertEqual(len(run.results[gap + (seconds - 1) * FPS][3]), 1)
        self.assertEqual(len(run.results[-1][3]), 0)

    def test_gives_up_sooner_on_what_moves(self):
        run = self.run_with_gap(range(12, 60))

        self.assertEqual(len(run.results[12 + FPS][3]), 1)
        self.assertEqual(len(run.results[12 + 4 * FPS][3]), 0)

    def test_nobody_there(self):
        for saver in (True, False):
            with self.subTest(saver=saver):
                run = self.run_loop(
                    saver,
                    frames=30,
                    on_frame=lambda *_: setattr(self.looks, "can_look", False),
                )

                self.assertEqual(len(run.results), 30)
                self.assertFalse(any(objects for _, _, _, objects, *_ in run.results))
                # the motion counts nevertheless, since it's what gets a second look
                self.assertTrue(all(motion for _, _, _, _, motion, *_ in run.results))
                # no picture was even prepared, but a GPU may wake up for them
                self.assertEqual(self.looks.checked, 0)
                self.assertGreater(self.looks.wanted, 0)

    def test_somebody_comes(self):
        run = self.run_with_gap(range(10), what="can_look")

        self.assertFalse(run.results[9][3])
        self.assertEqual(len(run.results[20][3]), 1)

    def test_camera_rests_while_nobody_is_there(self):
        """There's no use in decoding everything if nobody can look at it."""
        notes = RestNotes(bytearray(RestNotes.SIZE), MagicMock())

        def ask(index, _):
            self.looks.can_look = False
            notes.looked_at = START + index / FPS

        run = self.run_loop(saver=True, frames=[5, 10, 15], on_frame=ask, notes=notes)

        self.assertEqual(notes.news_at, 0)
        self.assertEqual(len(run.results), 3)
        self.assertTrue(all(motion for _, _, _, _, motion, *_ in run.results))


class WatchingLooks(FakeLooks):
    """The line to a device that shows the camera live, and follows the figure."""

    LAG = 0.4

    def __init__(self, detector, is_elastic, now, find):
        super().__init__(detector, is_elastic)
        # seconds since the start
        self.now = now
        # returns the box of who is there in a frame, if the device follows them
        self.find = find
        self.told = -1
        self.waited = 0.0

    def take_tracked(self, wait=0.0):
        self.now[0] += wait
        self.waited += wait
        until = round((self.now[0] - self.LAG) * FPS)
        looks = [(i / FPS, self.see(i)) for i in range(self.told + 1, until + 1)]
        self.told = max(self.told, until)
        at = START + self.now[0]
        return [TrackedLooks(1, 1, at, looks, None, False, "phone")] if looks else []

    def see(self, index):
        box = self.find(index)

        if box is None:
            return []

        shares = np.divide(box, (WIDTH, HEIGHT, WIDTH, HEIGHT))
        return [SeenObject(7, "person", 0.8, tuple(shares), True)]


class TestWhileSomebodyWatches(FrameLoopTest):
    """A device follows the figure, so the camera only needs some of the frames."""

    # one every two seconds, after the device has shown for some time what it can
    ASKED = list(range(50, 200, 2 * FPS))
    FRAMES = [*range(41), *ASKED]

    def setUp(self):
        clock = patch(
            "frigate.browser_detection.cover.PictureClock",
            lambda: MagicMock(offset=START),
        )
        clock.start()
        self.addCleanup(clock.stop)
        # until which frame the device follows them
        self.follows_until = 1000

    def run_loop(self, saver, on_frame=None, notes=None, waits=False, **options):
        now = [0.0]
        notes.decodes = 1
        notes.resting = 1

        def make_devices(camera, model, detector):
            with patch("frigate.browser_detection.help.DeviceLooks") as looks:
                looks.return_value.library_answers = deque()
                self.devices = DeviceHelp("front", camera, model, {})

            self.looks = self.devices.looks = WatchingLooks(
                detector,
                lambda: model.elastic and camera.detect.cpu_saver.enabled,
                now,
                lambda i: Patrol(0).box(i) if i <= self.follows_until else None,
            )
            return self.devices

        def tell_time(index, camera):
            now[0] = index / FPS
            on_frame(index, camera)

        def wait(seconds, frame_time):
            if START + now[0] + seconds >= frame_time:
                return False

            now[0] += seconds
            return True

        with patch("frigate.browser_detection.help.time") as clock:
            clock.monotonic = lambda: now[0]
            clock.time = lambda: START + now[0]
            return super().run_loop(
                saver,
                on_frame=tell_time,
                notes=notes,
                make_devices=make_devices,
                make_scene=Patrol,
                on_wait=wait if waits else None,
                **options,
            )

    def test_somebody_who_walks_is_followed_with_a_few_frames(self):
        for saver in (True, False):
            with self.subTest(saver=saver):
                run, times, said = self.rest(self.FRAMES, self.ASKED, saver)

                # they have turned round more than once in between
                self.assert_followed(run)
                self.assertEqual(times, self.FRAMES)

                for index in self.ASKED[:-1]:
                    news, seen_at, busy_at = said[index]
                    # it can go on to rest, though it goes on
                    self.assertFalse(news)
                    self.assertEqual(seen_at, START + index / FPS)
                    self.assertLess(busy_at, START + 5)

                # each time it had to wait for the word of the device
                self.assertAlmostEqual(
                    self.looks.waited,
                    len(self.ASKED) * WatchingLooks.LAG,
                    delta=0.1 * len(self.ASKED),
                )

    def test_tells_where_they_were_in_the_frames_in_between(self):
        for saver, waits in ((True, False), (False, True), (True, True)):
            with self.subTest(saver=saver, waits=waits):
                run, times, _ = self.rest(self.FRAMES, self.ASKED, saver, waits=waits)

                self.assert_followed(run)
                self.assertEqual(times, sorted(times))
                (obj,) = run.results[-1][3].values()
                steps = [step for *_, steps in run.results for step in steps]
                # each of them once, and in the right order
                self.assertEqual(
                    [round((step.time - START) * FPS) for step in steps],
                    [i for i in range(41, self.ASKED[-1]) if i not in self.ASKED],
                )

                for step in steps:
                    index = round((step.time - START) * FPS)
                    np.testing.assert_allclose(step.box, run.scene.box(index), atol=6)
                    self.assertEqual(step.id, obj["id"])
                    self.assertTrue(all(type(side) is int for side in step.box))

                # as soon as they are known if there's time, not only with the next frame
                early = sum(len(told[6]) for told in run.results if told[1] is None)
                self.assertGreaterEqual(early, 0.6 * len(steps) if waits else 0)
                self.assertFalse(early and not waits)

    def test_nobody_follows_anything_at_a_camera_that_is_turned_off(self):
        notes = RestNotes(bytearray(RestNotes.SIZE), MagicMock())
        followed = []

        def turn_off(index, camera):
            followed.append(notes.is_covered)
            camera.enabled = index < self.ASKED[-1]

        self.run_loop(True, turn_off, notes, frames=self.FRAMES)

        self.assertTrue(followed[-1])
        self.assertFalse(notes.is_covered)

    def test_steps_wait_for_room(self):
        """Nobody takes anything out of the queue until the next frame."""
        with patch.object(queue.Queue, "put_nowait", side_effect=queue.Full):
            run, times, _ = self.rest(self.FRAMES, self.ASKED, waits=True)

        self.assertEqual(times, self.FRAMES)
        steps = [step for *_, steps in run.results for step in steps]
        self.assertEqual(
            [round((step.time - START) * FPS) for step in steps],
            [i for i in range(41, self.ASKED[-1]) if i not in self.ASKED],
        )

    def test_somebody_who_the_device_loses_needs_all_frames(self):
        self.follows_until = 104

        for saver in (True, False):
            with self.subTest(saver=saver):
                _, _, said = self.rest(self.FRAMES, self.ASKED, saver)

                busy = [i for i, (_, _, at) in said.items() if at == START + i / FPS]
                asked = [index for index in busy if index in self.ASKED]
                self.assertEqual(asked, [i for i in self.ASKED[:-1] if i > 104])


if __name__ == "__main__":
    unittest.main(verbosity=2)
