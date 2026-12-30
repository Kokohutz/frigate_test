"""Describes people in pictures with numbers, on a machine at Modal.

Frigate uploads this together with program.py. The numbers are similar for the same face
and the same clothes. Viewing devices do the same, with the same models and limits, see
web/src/lib/people-recognition/portrait.ts. So it doesn't matter who has done it.
"""

import base64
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
# its middle has to be in this upper part of somebody
FACE_PART = 0.6
# another face that comes this close to the best one may be the right one as well
CLEARLY_BETTER = 0.6

# how unsure somebody at the right place may look
MIN_SCORE = 0.3
# Two boxes that share more than this are the same person. The feet may be this far from
# where they should be, in times of somebody's height, and those of others have to be
# farther away
MAX_OVERLAP = 0.5
MAX_DISTANCE = 0.5
CLEARLY_NEARER = 0.6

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


class Description(NamedTuple):
    """What somebody looks like."""

    clothes: np.ndarray | None
    face: np.ndarray | None
    face_width: float

    def pack(self) -> dict[str, Any]:
        """Convert it to JSON."""
        packed: dict[str, Any] = {}

        if self.clothes is not None:
            packed["clothes"] = _to_base64(self.clothes)

        if self.face is not None:
            packed["face"] = {
                "numbers": _to_base64(self.face),
                "width": round(self.face_width, 1),
            }

        return packed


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

    def describe(self, picture: np.ndarray, person: Person) -> Description:
        """Describe what somebody looks like.

        Args:
            picture: With its colors as blue, green and red
            person: Where they are in it
        """
        clothes = face = None

        if person.height >= MIN_HEIGHT_FOR_CLOTHES:
            clothes = self._run("clothes", _scale(picture, person, CLOTHES_SIZE))[0]

        if person.width >= MIN_WIDTH_FOR_FACE:
            face = pick_face(self.find_faces(picture, person), person)

        if face is None:
            return Description(clothes, None, 0)

        numbers = self._run("face", cut_out_face(picture, face.points))[0]
        return Description(clothes, numbers, face.width)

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


def _overlap(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    """Tell the share of two boxes together that's in both, from left, top and size."""
    width = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    height = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])

    if width <= 0 or height <= 0:
        return 0

    shared = width * height
    return shared / (a[2] * a[3] + b[2] * b[3] - shared)


def pick_face(faces: list[Face], person: Person) -> Face | None:
    """Choose the face of somebody, unless it could be that of others next to them."""
    rated = []

    for face in faces:
        aside = abs((face.left + face.width / 2 - person.left) / person.width - 0.5)
        below = (face.top - person.top) / person.width
        middle = face.top + face.height / 2 - person.top

        if aside <= 0.5 and middle <= FACE_PART * max(person.height, person.width):
            # large, in the middle, and at the top
            rating = face.width * (1 - aside) * (1 - min(1, max(0, below)) / 2)
            rated.append((rating, face))

    rated.sort(key=lambda item: -item[0])

    if not rated or (len(rated) > 1 and rated[1][0] >= CLEARLY_BETTER * rated[0][0]):
        return None

    return rated[0][1]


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
    pictures = []

    for picture in header["pictures"]:
        pictures.append(body[position : position + picture["size"]])
        position += picture["size"]

    results: list[dict[str, Any] | None] = [None] * len(pictures)
    video = header["video"]

    if video is None:
        for number, data in enumerate(pictures):
            image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)

            if image is not None:
                box = header["pictures"][number]["box"]
                results[number] = _describe(describer, image, box)

        return results

    frames = dict(
        on_kaggle.decode_fast(
            video["codec"], base64.b64decode(video["description"]), pictures
        )
    )
    looks = {number: header["pictures"][number]["look"] for number in frames}
    parts = [
        on_kaggle.cut_out_of_frame(frame, [looks[number]])[0]
        for number, frame in frames.items()
    ]

    for (number, frame), found in zip(frames.items(), find(parts, MIN_SCORE)):
        boxes = [
            tuple(on_kaggle.to_whole_picture(box, looks[number]))
            for label, _, *box in found
            if label == person_label
        ]
        place = header["pictures"][number]["place"]
        person = pick_person(boxes, place, frame.width, frame.height)
        results[number] = (
            _describe(describer, to_picture(frame), person) if person else {}
        )

    return results


def _describe(describer: Describer, picture: np.ndarray, box: Box) -> dict[str, Any]:
    """Describe somebody in a picture."""
    height, width = picture.shape[:2]
    person = Person(
        box[0] * width,
        box[1] * height,
        (box[2] - box[0]) * width,
        (box[3] - box[1]) * height,
    )
    shrunk = min(1, MAX_SIDE / max(person.width, person.height))

    if shrunk < 1:
        picture = cv2.resize(
            picture, None, fx=shrunk, fy=shrunk, interpolation=cv2.INTER_AREA
        )
        person = Person(*(side * shrunk for side in person))

    description = describer.describe(picture, person)
    return description._replace(face_width=description.face_width / shrunk).pack()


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
