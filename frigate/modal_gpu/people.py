"""Describes people in pictures with numbers, on a machine at Modal.

Frigate uploads this together with program.py. The numbers are similar for the same face
and the same clothes. Viewing devices do the same, with the same models and limits, see
web/src/lib/people-recognition/portrait.ts. So it doesn't matter who has done it.
"""

import base64
import math
import os
from collections.abc import Callable
from threading import Lock
from typing import Any, NamedTuple

import cv2
import numpy as np
import on_kaggle
import onnxruntime

# left, top, right and bottom, as shares of the picture
Box = tuple[float, float, float, float]
# number of the label, score, and the four sides of the box
Found = list[float]

FILES = {
    "finder": "people_finder.onnx",
    "face": "people_face.onnx",
    "clothes": "people_body.onnx",
}

# Smaller people look like many others. In pixels, like everything here
MIN_HEIGHT_FOR_CLOTHES = 40
CLOTHES_SIZE = (128, 256)

# The face of anybody narrower is too small to be recognized
MIN_WIDTH_FOR_FACE = 36
# it's in a square at the top of somebody, in times of their width
FACE_AREA = 1.2
FACE_AREA_ABOVE = 0.1
# how large the picture is in which it's searched for
MAX_FINDER_SIDE = 320
MAX_ENLARGED = 2
FINDER_STEP = 32
STRIDES = (8, 16, 32)
MIN_FACE_SCORE = 0.6
MAX_FACE_OVERLAP = 0.3

# A face is in the middle of somebody, and this far below the top of them, in times of its
# height. Being too high or too low tells more than being aside
FACE_BELOW_TOP = 0.2
UPRIGHT = 3
# How far it may be from there, in times of its size, for example because of a hat or a
# raised arm. That's less if others cover more than this of somebody, since there may be
# even more people that weren't found
MAX_FROM_HEAD = 3.5
MAX_FROM_HEAD_IN_CROWD = 1.5
MAX_COVERED = 0.2
# The heads of others have to be farther away from it, and other faces farther away from
# the head of this person
OTHERS_FARTHER = 0.3
FACES_FARTHER = 0.5
# boxes that share more than this don't show others, but the same person again
SAME_PERSON = 0.6

# how unsure somebody at the right place may look, and whoever is next to them
MIN_SCORE = 0.3
WHOLE = (0.0, 0.0, 1.0, 1.0)
# Two boxes that share more than this are the same person. The feet may be this far from
# where they should be, in times of somebody's height, and those of others have to be
# farther away
MAX_OVERLAP = 0.4
MAX_DISTANCE = 0.4
CLEARLY_NEARER = 0.5

# somebody who's close to a camera fills a lot of pixels, more don't tell more
MAX_SIDE = 1280

FACE_SIZE = 112
# where the eyes, the tip of the nose, and the corners of the mouth are in the pictures
# that the model has learned from
FACE_POINTS = np.array(
    [
        [38.2946, 51.6963],
        [73.5318, 51.5014],
        [56.0252, 71.7366],
        [41.5493, 92.3655],
        [70.7299, 92.2041],
    ]
)
# from the forehead to the chin, without what's around the face: top, bottom, left, right
INSIDE = (16, 104, 16, 96)

# how similar the numbers of the GPU have to be to those of the CPU
MIN_AGREEMENT = 0.99


class Face(NamedTuple):
    """A face in a picture, in pixels."""

    score: float
    left: float
    top: float
    width: float
    height: float
    # the eyes, the tip of the nose, and the corners of the mouth
    points: np.ndarray


class Person(NamedTuple):
    """Where somebody is in a picture, in pixels."""

    left: float
    top: float
    width: float
    height: float


class Portrait(NamedTuple):
    """What the face of somebody looks like."""

    numbers: np.ndarray
    # how much of it can be seen, see measure_detail
    detail: float
    # where it is in the picture
    face: Face


class Description(NamedTuple):
    """What somebody looks like."""

    clothes: np.ndarray | None
    portrait: Portrait | None


def _to_base64(numbers: np.ndarray) -> str:
    return base64.b64encode(numbers.astype("<f4").tobytes()).decode()


class Describer:
    """The models, which are loaded as soon as they are needed."""

    def __init__(self, directory: str, provider: str) -> None:
        """Only remember where they are.

        Args:
            directory: Where the files of the models are
            provider: What should calculate them, if it can
        """
        self.directory = directory
        self.provider = provider
        self.lock = Lock()
        self.sessions: dict[str, onnxruntime.InferenceSession] = {}

    def describe(
        self, picture: np.ndarray, person: Person, everybody: list[Person]
    ) -> Description:
        """Describe what somebody looks like.

        Args:
            picture: With its colors as blue, green and red
            person: Where they are in it
            everybody: Where people are in it, whether that includes them or not
        """
        portrait = None

        if person.width >= MIN_WIDTH_FOR_FACE:
            faces = self.find_faces(picture, person)

            if face := pick_face(faces, person, everybody):
                part = cut_out_face(picture, face.points)
                numbers = self._run("face", part)[0]
                portrait = Portrait(numbers, measure_detail(part), face)

        return Description(self.describe_clothes(picture, person), portrait)

    def describe_clothes(
        self, picture: np.ndarray, person: Person
    ) -> np.ndarray | None:
        """Describe what somebody wears, unless they are too small for that."""
        if person.height < MIN_HEIGHT_FOR_CLOTHES:
            return None

        return self._run("clothes", _scale(picture, person, CLOTHES_SIZE))[0]

    def find_faces(self, picture: np.ndarray, person: Person) -> list[Face]:
        """Find all faces where that of somebody should be."""
        height, width = picture.shape[:2]
        left, top, right, bottom = find_face_area(person, width, height)
        part = picture[top:bottom, left:right]
        enlarged = min(MAX_ENLARGED, MAX_FINDER_SIDE / max(part.shape[:2]))
        size = tuple(max(1, round(side * enlarged)) for side in part.shape[1::-1])
        small = cv2.resize(
            part,
            size,
            interpolation=cv2.INTER_AREA if enlarged < 1 else cv2.INTER_LINEAR,
        )
        # it's black where there's nothing left of it
        full = cv2.copyMakeBorder(
            small, 0, -size[1] % FINDER_STEP, 0, -size[0] % FINDER_STEP, 0
        )
        answers = self._run("finder", full)
        x, y = part.shape[1] / size[0], part.shape[0] / size[1]
        return [
            Face(
                face.score,
                left + face.left * x,
                top + face.top * y,
                face.width * x,
                face.height * y,
                face.points * (x, y) + (left, top),
            )
            for face in read_faces(answers, full.shape[1])
        ]

    def _run(self, name: str, picture: np.ndarray) -> list[np.ndarray]:
        """Run a model.

        Returns:
            Its answers for the picture. Those of the finder are in the order of its
            outputs: whether it's a face, whether it's anything, boxes and points, each
            of them for all strides
        """
        red_first = picture[:, :, ::-1].astype(np.float32).transpose(2, 0, 1)[None]

        with self.lock:
            session = self.sessions.get(name) or self._load(name, red_first)
            # a session can be used by several threads
            self.sessions[name] = session

        return [answer[0] for answer in session.run(None, {"picture": red_first})]

    def _load(self, name: str, picture: np.ndarray) -> onnxruntime.InferenceSession:
        """Load a model, for the GPU if that calculates the same as the CPU."""
        path = os.path.join(self.directory, FILES[name])
        options = onnxruntime.SessionOptions()
        options.log_severity_level = 3
        exact = onnxruntime.InferenceSession(
            path, options, providers=["CPUExecutionProvider"]
        )

        if self.provider == "CPUExecutionProvider":
            return exact

        try:
            fast = onnxruntime.InferenceSession(
                path, options, providers=[self.provider, "CPUExecutionProvider"]
            )
            agreement = min(
                _similarity(a, b)
                for a, b in zip(
                    exact.run(None, {"picture": picture}),
                    fast.run(None, {"picture": picture}),
                )
            )

            if agreement >= MIN_AGREEMENT:
                return fast

            print(f"The GPU calculates {name} wrong: {agreement:.3f}", flush=True)
        except Exception as e:
            print(f"The GPU can't calculate {name}:", type(e).__name__, flush=True)

        return exact


def _similarity(a: np.ndarray, b: np.ndarray) -> float:
    lengths = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float(np.vdot(a, b)) / lengths if lengths else float(np.allclose(a, b))


def _scale(picture: np.ndarray, person: Person, size: tuple[int, int]) -> np.ndarray:
    """Cut somebody out, in the size that a model wants."""
    height, width = picture.shape[:2]
    left = min(width - 1, max(0, round(person.left)))
    top = min(height - 1, max(0, round(person.top)))
    right = max(left + 1, round(person.left + person.width))
    bottom = max(top + 1, round(person.top + person.height))
    part = picture[top:bottom, left:right]
    # Somebody may be wider, but less tall than that. Whatever shrinks is the average of
    # all pixels, so that nothing gets lost
    shrunk = (min(size[0], part.shape[1]), min(size[1], part.shape[0]))
    part = cv2.resize(part, shrunk, interpolation=cv2.INTER_AREA)
    return cv2.resize(part, size, interpolation=cv2.INTER_LINEAR)


def find_face_area(
    person: Person, width: int, height: int
) -> tuple[int, int, int, int]:
    """Tell where to search for the face of somebody.

    Returns:
        The left, upper, right and lower end, in whole pixels
    """
    above = FACE_AREA_ABOVE * person.width
    side = FACE_AREA * person.width
    x = person.left - (side - person.width) / 2
    y = person.top - above
    return (
        max(0, int(np.floor(x))),
        max(0, int(np.floor(y))),
        min(width, int(np.ceil(x + side))),
        min(height, int(np.ceil(y + min(side, person.height + above)))),
    )


def read_faces(answers: list[np.ndarray], width: int) -> list[Face]:
    """Get the faces from what the model has answered.

    Args:
        answers: What it has said, see Describer
        width: How wide its picture was, in pixels

    Returns:
        The most certain ones first
    """
    found = []

    for i, stride in enumerate(STRIDES):
        is_face, is_thing, boxes, points = answers[i::3]
        scores = np.sqrt(np.clip(is_face, 0, 1) * np.clip(is_thing, 0, 1))[:, 0]

        for place in np.flatnonzero(scores > MIN_FACE_SCORE):
            row, column = divmod(int(place), width // stride)
            x, y, w, h = boxes[place].tolist()
            w, h = float(np.exp(w)) * stride, float(np.exp(h)) * stride
            found.append(
                Face(
                    float(scores[place]),
                    (column + x) * stride - w / 2,
                    (row + y) * stride - h / 2,
                    w,
                    h,
                    (points[place].reshape(-1, 2) + (column, row)) * stride,
                )
            )

    kept: list[Face] = []

    for face in sorted(found, key=lambda face: -face.score):
        if all(_overlap(face[1:5], other[1:5]) < MAX_FACE_OVERLAP for other in kept):
            kept.append(face)

    return kept


def _share(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    """Tell the size of what's in both of two boxes, from left, top and their size."""
    width = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    height = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return max(0, width) * max(0, height)


def _overlap(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    """Tell the share of two boxes together that's in both of them."""
    shared = _share(a, b)
    return shared and shared / (a[2] * a[3] + b[2] * b[3] - shared)


def pick_face(
    faces: list[Face], person: Person, everybody: list[Person]
) -> Face | None:
    """Choose the face of somebody, unless it could be that of others next to them.

    Whoever has their back to the camera often has the face of somebody else next to
    them. So it only counts if nobody else's head should be there.

    Args:
        faces: All that were found where it should be
        person: Where they are
        everybody: Where people are in the picture, whether that includes them or not
    """
    others = [
        somebody for somebody in everybody if _overlap(somebody, person) < SAME_PERSON
    ]
    rated = []

    for face in faces:
        if 0 <= face.left + face.width / 2 - person.left <= person.width:
            distance = _measure_from_head(face, person)
            nearest = min(
                (_measure_from_head(face, other) for other in others), default=math.inf
            )
            rated.append((distance, nearest, face))

    if not rated:
        return None

    rated.sort(key=lambda item: item[0])
    (distance, nearest, best), *rest = rated

    size = person.width * person.height
    is_crowded = any(_share(person, other) > MAX_COVERED * size for other in others)
    limit = MAX_FROM_HEAD_IN_CROWD if is_crowded else MAX_FROM_HEAD

    if distance > limit or nearest < distance + OTHERS_FARTHER:
        return None

    for other_distance, other_nearest, _ in rest:
        is_theirs = other_nearest <= other_distance

        if other_distance < distance + FACES_FARTHER and not is_theirs:
            return None

    return best


def _measure_from_head(face: Face, person: Person) -> float:
    """Tell how far a face is from where somebody's should be, in times of its size."""
    aside = face.left + face.width / 2 - person.left - person.width / 2
    below = (face.top - person.top) / face.height - FACE_BELOW_TOP
    return math.hypot(aside / face.width, UPRIGHT * below)


def cut_out_face(picture: np.ndarray, points: np.ndarray) -> np.ndarray:
    """Move, turn and scale a face, so that it's where the model expects it."""
    here, there = points - points.mean(0), FACE_POINTS - FACE_POINTS.mean(0)
    # as complex numbers, turning and scaling is a single multiplication
    a, b = here @ (1, 1j), there @ (1, 1j)
    turn = np.vdot(a, b) / np.vdot(a, a)
    matrix = np.array([[turn.real, -turn.imag], [turn.imag, turn.real]])
    move = FACE_POINTS.mean(0) - matrix @ points.mean(0)
    return cv2.warpAffine(
        picture,
        np.column_stack([matrix, move]),
        (FACE_SIZE, FACE_SIZE),
        flags=cv2.INTER_LINEAR,
    )


def measure_detail(face: np.ndarray) -> float:
    """Tell how much of a face can be seen, whatever its size.

    A picture that's blurred or enlarged hardly changes from one place to the next one. If
    somebody moves, that's only the case in one direction, so the lower value counts.

    Args:
        face: As it was cut out

    Returns:
        How much it changes compared to its contrast, which is around 0.3 if it's sharp
    """
    top, bottom, left, right = INSIDE
    gray = face[top:bottom, left:right] @ np.array([0.114, 0.587, 0.299])

    def average(height: int, width: int) -> np.ndarray:
        """Get the average of blocks of this size, which hides most of the noise."""
        rows, columns = gray.shape[0] // height, gray.shape[1] // width
        blocks: np.ndarray = gray.reshape(rows, height, columns, width).mean((1, 3))
        return blocks

    across = np.abs(np.diff(average(8, 4), 2, axis=1)).mean()
    down = np.abs(np.diff(average(4, 8), 2, axis=0)).mean()
    return float(min(across, down) / max(average(8, 8).std(), 1))


def pick_person(
    boxes: list[Box], place: tuple[float, float, float], width: int, height: int
) -> Box | None:
    """Choose who's at a place, unless it may be nobody or somebody else.

    Args:
        boxes: Everybody in the picture, the most certain ones first
        place: Where their feet should be, and how tall they are there
        width: Width of the picture in pixels
        height: Height of the picture in pixels
    """
    people: list[Box] = []

    for box in boxes:
        left, top, right, bottom = box
        size = (left, top, right - left, bottom - top)

        if all(
            _overlap(size, (b[0], b[1], b[2] - b[0], b[3] - b[1])) <= MAX_OVERLAP
            for b in people
        ):
            people.append(box)

    def distance(box: Box) -> float:
        x, y = (box[0] + box[2]) / 2 - place[0], box[3] - place[1]
        return float(np.hypot(x * width, y * height)) / max(
            1e-6, (box[3] - box[1]) * height
        )

    people.sort(key=distance)

    if not people or distance(people[0]) > MAX_DISTANCE:
        return None

    if len(people) > 1 and distance(people[0]) > CLEARLY_NEARER * distance(people[1]):
        return None

    return people[0]


def look_at_somebody(
    find: Callable[[list[np.ndarray], float], list[list[Found]]],
    describer: Describer,
    body: bytes,
    person_label: int,
) -> list[dict[str, Any] | None]:
    """Describe somebody in the pictures of a package.

    Args:
        find: Finds objects in pictures, see Detector in program.py
        describer: Describes who was found
        body: The package, see frigate/people/package.py
        person_label: Which label stands for people

    Returns:
        What they look like in each picture, which may be nothing, or None if it can't be
        decoded
    """
    header, position = on_kaggle.read_header(body)
    entries = header["pictures"]
    pictures = []

    for entry in entries:
        pictures.append(body[position : position + entry["size"]])
        position += entry["size"]

    looks = [entry["look"] or WHOLE for entry in entries]
    video = header["video"]
    results: list[dict[str, Any] | None] = [None] * len(pictures)
    # As they were decoded, with their numbers. Those of whom it's known where they are
    # were saved, and all others are keyframes
    images: dict[int, Any] = {
        number: image
        for number, data in enumerate(pictures)
        if entries[number]["box"] is not None
        and (image := cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR))
        is not None
    }

    if video is None:
        parts = [
            on_kaggle.cut_out(image, looks[number]) for number, image in images.items()
        ]
    else:
        for number, image in images.items():
            # it only tells whom to look at in the others
            results[number] = _describe(describer, image, entries[number]["box"], None)

        keyframes = [
            number for number, entry in enumerate(entries) if entry["box"] is None
        ]
        images = {
            keyframes[i]: frame
            for i, frame in on_kaggle.decode_fast(
                video["codec"],
                base64.b64decode(video["description"]),
                [pictures[number] for number in keyframes],
            )
        }
        parts = [
            on_kaggle.cut_out_of_frame(frame, [looks[number]])[0]
            for number, frame in images.items()
        ]

    for (number, image), found in zip(images.items(), find(parts, MIN_SCORE)):
        everybody = [
            tuple(on_kaggle.to_whole_picture(box, looks[number]))
            for label, _, *box in found
            if label == person_label
        ]
        entry = entries[number]
        person = entry["box"]

        if video is not None:
            person = pick_person(everybody, entry["place"], image.width, image.height)

        if person is None:
            results[number] = {}
            continue

        picture = image if video is None else to_picture(image)
        results[number] = _describe(describer, picture, person, everybody)

    return results


def _describe(
    describer: Describer, picture: np.ndarray, box: Box, everybody: list[Box] | None
) -> dict[str, Any]:
    """Describe somebody in a picture, in which more people may be.

    Args:
        describer: The models
        picture: With its colors as blue, green and red
        box: Where they are in it
        everybody: Where people are in it, whether that includes them or not. None to only
            describe what they wear
    """
    height, width = picture.shape[:2]
    person = _to_pixels(box, width, height)
    shrunk = min(1, MAX_SIDE / max(person.width, person.height))

    if shrunk < 1:
        picture = cv2.resize(
            picture, None, fx=shrunk, fy=shrunk, interpolation=cv2.INTER_AREA
        )

    # that's a bit more exact than the size of the picture, which is a whole number
    width, height = width * shrunk, height * shrunk
    person = _to_pixels(box, width, height)

    if everybody is None:
        clothes, portrait = describer.describe_clothes(picture, person), None
    else:
        clothes, portrait = describer.describe(
            picture, person, [_to_pixels(other, width, height) for other in everybody]
        )

    packed: dict[str, Any] = {"box": _round(box)}

    if clothes is not None:
        packed["clothes"] = _to_base64(clothes)

    if portrait is not None:
        left, top, face_width, face_height = portrait.face[1:5]
        packed["face"] = {
            "numbers": _to_base64(portrait.numbers),
            "width": round(face_width / shrunk, 1),
            "detail": round(portrait.detail, 3),
            "box": _round(
                (
                    left / width,
                    top / height,
                    (left + face_width) / width,
                    (top + face_height) / height,
                )
            ),
        }

    return packed


def _round(box: Box) -> list[float]:
    """Shorten the numbers of a box, without what's outside of the picture."""
    return [round(min(1, max(0, side)), 4) for side in box]


def _to_pixels(box: Box, width: float, height: float) -> Person:
    """Tell where somebody is in a picture of this size."""
    left, top, right, bottom = box
    return Person(
        left * width, top * height, (right - left) * width, (bottom - top) * height
    )


def to_picture(frame: Any) -> np.ndarray:
    """Get blue, green and red of a frame."""
    # small videos that don't tell have the colors of old television, others those of HD
    is_hd = (
        frame.colorspace == on_kaggle.UNKNOWN_COLORS
        and frame.height >= on_kaggle.HD_HEIGHT
    )
    return np.asarray(
        frame.to_ndarray(format="bgr24", src_colorspace="ITU709" if is_hd else None)
    )
