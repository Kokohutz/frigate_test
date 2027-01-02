"""Reads license plates in recordings, on a machine at Modal.

Frigate uploads this together with program.py. Viewing devices do the same, with the same
models and limits, see web/src/lib/plate-recognition/. So it doesn't matter who has done
it. What several pictures say together is up to Frigate.
"""

import base64
import json
import math
import os
from collections.abc import Callable, Collection
from threading import Lock
from typing import Any, NamedTuple

import cv2
import numpy as np
import on_kaggle
import people
import sessions

# left, top, right and bottom, as shares of the picture
Box = tuple[float, float, float, float]
# number of the label, score, and the four sides of the box
Found = list[float]

# how unsure a vehicle at the right place may look, and those next to it
MIN_VEHICLE_SCORE = 0.3
# Two boxes that share more than this are the same vehicle, which may be a car or a van
MAX_OVERLAP = 0.5
# The middle of the lower edge may be this far from where it should be, in times of the
# vehicle's size, and that of others has to be farther away
MAX_DISTANCE = 0.4
CLEARLY_NEARER = 0.5

# the finder gets to see this much around a vehicle, as a share of its size
MARGIN = 0.03
# more pixels of a vehicle than this don't make its plate easier to read
MAX_SIDE = 1600
MIN_SCORE = 0.3
# nothing can be read on those that are narrower, in pixels
MIN_PLATE_WIDTH = 30

# the picture of a plate that is kept
MAX_PLATE_WIDTH = 320
PICTURE_QUALITY = 85
# Frigate doesn't take larger ones, in bytes
MAX_PICTURE = 24 * 1024


class Rectangle(NamedTuple):
    """A part of a picture, in pixels."""

    left: float
    top: float
    width: float
    height: float

    def holds(self, x: float, y: float) -> bool:
        """Whether a place is in it."""
        return (
            self.left <= x <= self.left + self.width
            and self.top <= y <= self.top + self.height
        )

    def enlarge(self, margin: float) -> "Rectangle":
        """Add a share of its size on each side."""
        return Rectangle(
            self.left - self.width * margin,
            self.top - self.height * margin,
            self.width * (1 + 2 * margin),
            self.height * (1 + 2 * margin),
        )

    def clip(self, width: float, height: float) -> "Rectangle":
        """Leave out what's outside of a picture of this size."""
        left, top = max(0, self.left), max(0, self.top)
        return Rectangle(
            left,
            top,
            min(width, self.left + self.width) - left,
            min(height, self.top + self.height) - top,
        )


class Plate(NamedTuple):
    """What can be seen of a plate in one picture."""

    # how likely each character is at each place, from 0 to 255
    shares: np.ndarray
    # in pixels of the camera
    width: float
    picture: np.ndarray


class Reader:
    """Both models, which are loaded as soon as they are needed."""

    def __init__(self, directory: str, provider: str) -> None:
        """Only remember where they are.

        Args:
            directory: Where their files are
            provider: What should calculate them, if it can
        """
        self.directory = directory
        self.provider = provider
        self.lock = Lock()
        self.models: dict[str, Any] = {}
        self.loaded: dict[str, sessions.Model] = {}

    def read(
        self, picture: np.ndarray, vehicle: Rectangle, everything: list[Rectangle]
    ) -> Plate | None:
        """Read the plate of a vehicle.

        Args:
            picture: With its colors as blue, green and red
            vehicle: Where it is in there
            everything: Where vehicles are in there, whether that includes this one or not

        Returns:
            None if it has none that can be seen, or if that's too small
        """
        height, width = picture.shape[:2]
        area = vehicle.enlarge(MARGIN).clip(width, height)
        left, top = round(area.left), round(area.top)
        part = picture[
            top : max(top + 1, round(area.top + area.height)),
            left : max(left + 1, round(area.left + area.width)),
        ]
        shrunk = min(1, MAX_SIDE / max(part.shape[:2]))

        if shrunk < 1:
            part = cv2.resize(
                part, None, fx=shrunk, fy=shrunk, interpolation=cv2.INTER_AREA
            )

        def move(place: Rectangle) -> Rectangle:
            return Rectangle(
                (place.left - left) * shrunk,
                (place.top - top) * shrunk,
                place.width * shrunk,
                place.height * shrunk,
            )

        plate = self._find(part, move(vehicle), [move(other) for other in everything])

        if plate is None or plate.width / shrunk < MIN_PLATE_WIDTH:
            return None

        model = self._get_models()["reader"]
        around = plate.enlarge(model["margin"]).clip(part.shape[1], part.shape[0])
        size = (model["width"], model["height"])
        colors = people.scale(part, people.Person(*around), size)[None, :, :, ::-1]
        [shares] = self._run("reader", np.ascontiguousarray(colors), ["plate"])
        return Plate(
            np.floor(shares[0] * 255 + 0.5).clip(0, 255).astype(np.uint8),
            plate.width / shrunk,
            _take_picture(part, around),
        )

    def _find(
        self, picture: np.ndarray, vehicle: Rectangle, everything: list[Rectangle]
    ) -> Rectangle | None:
        """Find the plate of a vehicle in the pixels around it."""
        height, width = picture.shape[:2]
        model = self._get_models()["finder"]
        whole = people.Person(0, 0, width, height)
        small = people.scale(picture, whole, (model["width"], model["height"]))
        red_first = small[:, :, ::-1].astype(np.float32).transpose(2, 0, 1)[None] / 255
        scores, boxes = self._run("finder", red_first, ["scores", "boxes"])
        scores, boxes = scores.reshape(-1), boxes.reshape(-1, 4)

        for number in np.argsort(-scores, kind="stable"):
            if scores[number] < MIN_SCORE:
                break

            x, y, plate_width, plate_height = boxes[number].tolist()
            place = Rectangle(
                (x - plate_width / 2) * width,
                (y - plate_height / 2) * height,
                plate_width * width,
                plate_height * height,
            ).clip(width, height)

            if belongs_to(place, vehicle, everything):
                return place

        return None

    def _run(
        self, name: str, picture: np.ndarray, outputs: list[str]
    ) -> list[np.ndarray]:
        file = os.path.join(self.directory, self._get_models()[name]["file"])

        with self.lock:
            if name not in self.loaded:
                self.loaded[name] = sessions.load(file, self.provider, picture)

            model = self.loaded[name]

        answers: list[np.ndarray] = model.run(picture, outputs)
        return answers

    def _get_models(self) -> dict[str, Any]:
        """Describe the models, as the image of Frigate does."""
        if not self.models:
            with open(os.path.join(self.directory, "plates.json")) as file:
                self.models = json.load(file)

        return self.models


def _take_picture(picture: np.ndarray, area: Rectangle) -> np.ndarray:
    """Cut a plate out for humans."""
    shrunk = min(1, MAX_PLATE_WIDTH / area.width)
    size = (
        max(1, round(area.width * shrunk)),
        max(1, round(area.height * shrunk)),
    )
    scaled: np.ndarray = people.scale(picture, people.Person(*area), size)
    return scaled


def belongs_to(
    plate: Rectangle, vehicle: Rectangle, everything: list[Rectangle]
) -> bool:
    """Tell whether a plate belongs to a vehicle.

    Where several are behind each other, it can only be that of the closest one, whose
    wheels are the farthest down.
    """
    x, y = plate.left + plate.width / 2, plate.top + plate.height / 2
    bottom = vehicle.top + vehicle.height
    return vehicle.holds(x, y) and all(
        not other.holds(x, y) or other.top + other.height <= bottom
        for other in everything
    )


def find_vehicles(found: list[Found], labels: Collection[int]) -> list[Box]:
    """Tell where vehicles are, each of them once."""
    vehicles: list[Box] = []

    for label, _, *sides in sorted(found, key=lambda each: -each[1]):
        left, top, right, bottom = box = (sides[0], sides[1], sides[2], sides[3])
        size = (left, top, right - left, bottom - top)

        if label in labels and all(
            people.overlap(size, (b[0], b[1], b[2] - b[0], b[3] - b[1])) <= MAX_OVERLAP
            for b in vehicles
        ):
            vehicles.append(box)

    return vehicles


def pick_vehicle(
    vehicles: list[Box], place: tuple[float, float], width: int, height: int
) -> Box | None:
    """Choose the vehicle that is at a place, unless it may be another one.

    Args:
        vehicles: All of them in the picture
        place: Where the middle of its lower edge should be
        width: Width of the picture in pixels
        height: Height of the picture in pixels
    """

    def distance(box: Box) -> float:
        left, top, right, bottom = box
        away = math.hypot(
            ((left + right) / 2 - place[0]) * width, (bottom - place[1]) * height
        )
        return away / max(1e-6, (right - left) * width, (bottom - top) * height)

    nearest = sorted(vehicles, key=distance)

    if not nearest or distance(nearest[0]) > MAX_DISTANCE:
        return None

    if len(nearest) > 1 and distance(nearest[0]) > CLEARLY_NEARER * distance(
        nearest[1]
    ):
        return None

    return nearest[0]


def look_at_vehicle(
    find: Callable[[list[np.ndarray], float], list[list[Found]]],
    reader: Reader,
    body: bytes,
    labels: Collection[int],
) -> dict[str, Any] | None:
    """Read the plate of a vehicle in the pictures of a package.

    Args:
        find: Finds objects in pictures, see Detector in program.py
        reader: Finds and reads plates
        body: The package, see frigate/plates/package.py
        labels: Which labels stand for vehicles

    Returns:
        What each picture with a plate says and the plate where it's the widest, or None
        if nothing could be decoded
    """
    header, position = on_kaggle.read_header(body)
    video = header["video"]
    description = base64.b64decode(video["description"])
    plates: list[Plate] = []
    has_seen = False

    for run in header["runs"]:
        pictures = []

        for size in run["sizes"]:
            pictures.append(body[position : position + size])
            position += size

        looks = {look["number"]: look for look in run["looks"]}
        # the others only tell what changes until then
        frames = [
            (looks[number], frame)
            for number, frame in on_kaggle.decode_fast(
                video["codec"], description, pictures
            )
            if number in looks
        ]

        if not frames:
            continue

        has_seen = True
        parts = [
            on_kaggle.cut_out_of_frame(frame, [look["area"]])[0]
            for look, frame in frames
        ]

        for (look, frame), found in zip(frames, find(parts, MIN_VEHICLE_SCORE)):
            vehicles = [
                tuple(on_kaggle.to_whole_picture(list(box), look["area"]))
                for box in find_vehicles(found, labels)
            ]
            vehicle = pick_vehicle(vehicles, look["place"], frame.width, frame.height)

            if vehicle is not None and (
                plate := reader.read(
                    people.to_picture(frame),
                    _to_pixels(vehicle, frame),
                    [_to_pixels(other, frame) for other in vehicles],
                )
            ):
                plates.append(plate)

    return _pack(plates) if has_seen else None


def _to_pixels(box: Box, frame: Any) -> Rectangle:
    return Rectangle(*people.to_pixels(box, frame.width, frame.height))


def _pack(plates: list[Plate]) -> dict[str, Any]:
    """Get ready what has to travel to Frigate, see frigate/plates/answers.py."""
    picture = None

    for plate in sorted(plates, key=lambda plate: -plate.width):
        _, file = cv2.imencode(
            ".jpg", plate.picture, [cv2.IMWRITE_JPEG_QUALITY, PICTURE_QUALITY]
        )

        if len(file) <= MAX_PICTURE:
            picture = base64.b64encode(file.tobytes()).decode()
            break

    return {
        "looks": [
            {
                "shares": base64.b64encode(plate.shares.tobytes()).decode(),
                "width": round(plate.width, 1),
            }
            for plate in plates
        ],
        "picture": picture,
    }
