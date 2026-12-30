"""Tests for the script that runs at Kaggle, without the model."""

import json
import os
import struct
import tempfile
import time
import unittest
from base64 import b64decode
from unittest.mock import patch

import av
import numpy as np
from av.video.reformatter import ColorRange, Colorspace

from frigate.second_look import on_kaggle
from frigate.second_look.keyframes import Video
from frigate.second_look.looks import WHOLE_PICTURE, Area
from frigate.second_look.package import Package, PackedPicture

SIZE = (64, 48)
# three pictures of 64 x 48, a dark, a grey and a bright one
VIDEOS = {
    "avc1.64100a": (
        "AWQQCv/hABRnZBAKrLiPYCIAAAMAAgAAAwAECAEABmjuBssiwP34+AA=",
        [
            "AAAAK2WIhAn/+Luf2LDBMPyTKRXyJ7GXaxvckaVPHZQCG+JbfH+Eu0zZhnqsSkE=",
            "AAAARGWIggFP63V+P3/vo7vJH0sJGfuiUuAYgstJKNYOfKNMc4s5o9lL239/kZvlmaNdUc1Bg30Vr9"
            "7s96MTlP12wfvQAR+A",
            "AAAARmWIhAU/63V+P3/vo7+2gXSwkZ+6JKek2qhFtNwyIYEE06mXcg6wtxeCd0QGZN/rBI8gqkfS94"
            "++j77k90jHjSvIk9/gcj8=",
        ],
    ),
    "hvc1.4.10.L30.9F.A8": (
        "AQQIAAAAn6gAAAAAHvAA/P34+AAADwOgAAEAF0ABDAH//wQIAAADAJ+oAAADAAAeugJAoQABACdCAQEECA"
        "AAAwCfqAAAAwAAHqAggxZbq5MrwFoCAAADAAIAAAMAAhCiAAEABkQBwXPAiQ==",
        [
            "AAAAF0ABDAH//wQIAAADAJ+oAAADAAAeugJAAAAAJ0IBAQQIAAADAJ+oAAADAAAeoCCDFlurkyvAWg"
            "IAAAMAAgAAAwACEAAAAAZEAcFzwIkAAAA2KAGvCeA6N0nTwEELbTOdwd5NX98BuhVpHxnqIG16IWOt"
            "EoCIVZefMIIMAasdOkI6Hyi4yqMW",
            "AAAAF0ABDAH//wQIAAADAJ+oAAADAAAeugJAAAAAJ0IBAQQIAAADAJ+oAAADAAAeoCCDFlurkyvAWg"
            "IAAAMAAgAAAwACEAAAAAZEAcFzwIkAAACtKAGvBriSKL5vLiOWrpKmlQmNFZ4BskHlSD5n7V0NTxvf"
            "fjBefEBRRCMGSSvIrZUDpPiJHH97fPqSuK2L6Zvzfl/pu7mSANrBUfKzSXMGSNCVRuKWmVIv8Vt1cW"
            "JlpM2xb7ERXFFp84ip0OUhzCaz2astSoo6yQQRcbEoG/2kQeCeE8zIcaB9ugceR3oi5b5aK3vMCeac"
            "hRfRZjJzkkCdnJi2opQlb5xMV857DYY=",
            "AAAAF0ABDAH//wQIAAADAJ+oAAADAAAeugJAAAAAJ0IBAQQIAAADAJ+oAAADAAAeoCCDFlurkyvAWg"
            "IAAAMAAgAAAwACEAAAAAZEAcFzwIkAAACoKAGvBqiSKLuE8QU9J+ENA3m1VIHlZjEKcz+D5rTis/aS"
            "OXn2qcYg0nfvDRsmA9l1ea18Ph4fo35srCtPvcp3ERifimKwMtjy4M9sD/2kgtdwKETDNF4/CrGrOZ"
            "OAKvGx6kvp7xLBW67QTZdBZcjbtK8LTz9b///uhFg2eDvGCNY0Fakoy5o0WIMSuVe0FC5QO3DR/uDc"
            "vU9QgNdzl3xGFfXZHBq+pXSg",
        ],
    ),
}
BRIGHTNESS = [26, 116, 206]


def pack(
    id: str = "0",
    codec: str = "avc1.64100a",
    looks: list[Area] | None = None,
    broken: int | None = None,
) -> bytes:
    """Pack a video like Frigate does.

    Args:
        id: What the package is called
        codec: Which of the videos
        looks: What to look at in each picture
        broken: Which picture to break
    """
    description, encoded = VIDEOS[codec]
    pictures = [b64decode(picture) for picture in encoded]

    if broken is not None:
        # everything after the length and the first byte, which tells the kind
        length = len(pictures[broken]) - 5
        pictures[broken] = pictures[broken][:5] + bytes([0xAB]) * length

    return Package(
        "front",
        ["a"],
        Video(codec, b64decode(description), *SIZE, []),
        [PackedPicture("a", 0, p, looks or [WHOLE_PICTURE], None) for p in pictures],
    ).pack(id, 0.5, is_anonymous=True)


class FakeDetector(on_kaggle.Detector):
    """Finds something in the left half of whatever it looks at."""

    def __init__(self, device: str) -> None:
        pass

    def _find(self, parts, min_score):
        return iter([[[0, min_score, 0.0, 0.0, 0.5, 1.0]]] * len(parts))


class TestPictures(unittest.TestCase):
    def brightness(self, package: bytes) -> list[float | None]:
        _, pictures = on_kaggle.prepare(package)
        return [looks and round(float(looks[0].mean())) for looks in pictures]

    def test_decodes_both_kinds_of_video(self) -> None:
        for codec in VIDEOS:
            with self.subTest(codec):
                header, pictures = on_kaggle.prepare(pack(codec=codec))

                self.assertEqual(header["id"], "0")
                self.assertEqual([len(looks) for looks in pictures], [1, 1, 1])

                for (picture,), expected in zip(pictures, BRIGHTNESS, strict=True):
                    self.assertEqual(picture.shape, (640, 640, 3))
                    self.assertAlmostEqual(picture.mean(), expected, delta=4)

    def test_broken_pictures(self) -> None:
        for codec in VIDEOS:
            with self.subTest(codec):
                dark, _, bright = self.brightness(pack(codec=codec))
                broken = self.brightness(pack(codec=codec, broken=1))

                self.assertEqual(broken, [dark, None, bright])

    def test_looks_the_same_if_only_cv2_can_decode(self) -> None:
        looks = [WHOLE_PICTURE, (0.5, 0.0, 1.0, 0.5)]

        for codec in VIDEOS:
            package = pack(codec=codec, looks=looks, broken=2)

            with self.subTest(codec):
                _, pictures = on_kaggle.prepare(package)

                with patch.object(on_kaggle, "av", None):
                    _, others = on_kaggle.prepare(package)

                self.assertEqual((pictures[2], others[2]), (None, None))
                np.testing.assert_allclose(pictures[:2], others[:2], atol=4)

    def test_colors(self) -> None:
        # from left to right blue, green, red and white
        colors = np.array([[200, 60, 40], [40, 180, 60], [50, 30, 220], [255] * 3])
        picture = np.repeat(colors[np.newaxis], 480, 0).repeat(320, 1).astype(np.uint8)
        looks = [WHOLE_PICTURE, (0.25, 0.0, 0.75, 1.0)]

        for kind in (Colorspace.ITU601, Colorspace.ITU709):
            for values in (ColorRange.MPEG, ColorRange.JPEG):
                frame = av.VideoFrame.from_ndarray(picture, format="bgr24").reformat(
                    format="yuv420p", dst_colorspace=kind, dst_color_range=values
                )

                with self.subTest(kind=kind, range=values):
                    whole, part = on_kaggle.cut_out_of_frame(frame, looks)

                    self.assertEqual((whole.shape, part.shape), ((640, 640, 3),) * 2)
                    # in the middle of each color
                    np.testing.assert_allclose(whole[320, 80::160], colors, atol=3)
                    np.testing.assert_allclose(part[320, 160::320], colors[1:3], atol=3)

    def test_colors_of_videos_that_do_not_tell(self) -> None:
        unknown = on_kaggle.UNKNOWN_COLORS

        def matrix(kind: int, height: int) -> list[list[float]]:
            return on_kaggle.color_matrix(kind, False, height).tolist()

        self.assertEqual(matrix(unknown, 480), matrix(Colorspace.ITU601, 2160))
        self.assertEqual(matrix(unknown, 2160), matrix(Colorspace.ITU709, 480))
        self.assertNotEqual(matrix(unknown, 480), matrix(unknown, 2160))

    def test_unusual_videos(self) -> None:
        picture = np.full((480, 640, 3), (90, 90, 90), np.uint8)

        # such as only brightness at night, or more than 256 shades
        for kind in ("gray", "yuv420p10le", "yuv422p", "nv12"):
            with self.subTest(kind):
                frame = av.VideoFrame.from_ndarray(picture, format="bgr24")
                parts = on_kaggle.cut_out_of_frame(
                    frame.reformat(format=kind), [WHOLE_PICTURE]
                )

                self.assertEqual(parts[0].shape, (640, 640, 3))
                self.assertAlmostEqual(parts[0].mean(), 90, delta=2)

    def test_looks_at_parts(self) -> None:
        picture = np.zeros((480, 640, 3), np.uint8)
        # the area from 0.25 to 0.5 in both directions
        picture[120:240, 160:320] = 200

        exact = on_kaggle.cut_out(picture, (0.25, 0.25, 0.5, 0.5))
        self.assertEqual((exact.shape, exact.min()), ((640, 640, 3), 200))

        larger = on_kaggle.cut_out(picture, (0.0, 0.0, 0.5, 0.5))
        self.assertEqual(larger[:310].max(), 0)
        self.assertEqual(larger[330:, 330:].min(), 200)


class TestScript(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.devices = ["first", "second"]

        for name, value in (
            ("INPUT", self.directory),
            ("OUTPUT", os.path.join(self.directory, "results.json")),
            ("Detector", FakeDetector),
            ("find_devices", lambda: self.devices),
        ):
            patcher = patch.object(on_kaggle, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

        # nobody knows how deep Kaggle hides them
        self.uploads = os.path.join(self.directory, "datasets", "somebody", "x")
        os.makedirs(self.uploads)

    def upload(self, *files: list[bytes], seconds: float = 60) -> None:
        for number, packages in enumerate(files):
            with open(os.path.join(self.uploads, f"{number:04}.bin"), "wb") as file:
                for package in packages:
                    file.write(struct.pack("<I", len(package)) + package)

        with open(os.path.join(self.uploads, "job.json"), "w") as file:
            json.dump({"seconds": seconds, "packages": sum(map(len, files))}, file)

    def run_script(self):
        with patch("builtins.print"), patch.object(on_kaggle.traceback, "print_exc"):
            on_kaggle.main()

        with open(on_kaggle.OUTPUT) as file:
            return json.load(file)

    def test_looks_at_everything(self) -> None:
        part = (0.5, 0.0, 1.0, 0.5)
        self.upload([pack("0"), pack("1", looks=[WHOLE_PICTURE, part])], [pack("2")])

        packages = self.run_script()["packages"]

        self.assertEqual(sorted(packages), ["0", "1", "2"])
        whole = [[0, 0.5, 0, 0, 0.5, 1]]
        self.assertEqual(packages["0"], [[whole]] * 3)
        # what's in a part is told as a place in the whole picture
        self.assertEqual(packages["1"], [[whole, [[0, 0.5, 0.5, 0, 0.75, 0.5]]]] * 3)

    def test_reads_packages_in_their_order(self) -> None:
        self.upload([b"first", b"second"], [b"third"])

        self.assertEqual(
            list(on_kaggle.read_packages()), [b"first", b"second", b"third"]
        )

    def test_without_gpus(self) -> None:
        self.devices = []
        self.upload([pack()])

        self.assertEqual(self.run_script(), {"problem": "gpu"})

    def test_without_the_internet(self) -> None:
        self.upload([pack()])

        with patch.object(FakeDetector, "__init__", side_effect=OSError("offline")):
            self.assertEqual(self.run_script(), {"problem": "internet"})

    def test_notes_broken_pictures(self) -> None:
        self.upload([pack(broken=2)])

        found = self.run_script()["packages"]["0"]

        self.assertEqual([looks is None for looks in found], [False, False, True])

    def test_goes_on_after_a_damaged_package(self) -> None:
        self.upload([pack("0"), b"\4\0\0\0null", pack("2")])

        self.assertEqual(sorted(self.run_script()["packages"]), ["0", "2"])

    def test_tells_if_nothing_works(self) -> None:
        self.upload([b"\4\0\0\0null"])

        with self.assertRaises(TypeError):
            self.run_script()

    def test_stops_in_time(self) -> None:
        self.upload([pack()], seconds=-1)

        self.assertEqual(self.run_script(), {"packages": {}})

    def test_loads_the_model_again(self) -> None:
        self.assertEqual(on_kaggle.MODEL.count("/"), 1)
        attempts = [OSError("busy"), OSError("busy"), "model"]
        transformers = unittest.mock.MagicMock()
        load = transformers.AutoModelForObjectDetection.from_pretrained
        load.side_effect = attempts

        with (
            patch.dict("sys.modules", transformers=transformers),
            patch.object(on_kaggle, "time", unittest.mock.Mock(wraps=time)) as clock,
            patch("builtins.print"),
        ):
            clock.sleep = unittest.mock.Mock()
            self.assertEqual(on_kaggle.load_model(), "model")

            load.side_effect = OSError("offline")

            with self.assertRaises(OSError):
                on_kaggle.load_model()

        self.assertEqual(
            [call.args[0] for call in clock.sleep.call_args_list],
            [30, 60, 30, 60, 90],
        )

    def test_boxes_stay_in_the_picture(self) -> None:
        look = (0.5, 0.5, 1.0, 1.0)

        self.assertEqual(
            on_kaggle.to_whole_picture([-0.1, 0.5, 0.5, 1.2], look),
            [0.45, 0.75, 0.75, 1.0],
        )
