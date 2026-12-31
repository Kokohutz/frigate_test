"""Looks for objects in pictures, and describes people, on a GPU at Modal.

Frigate uploads this program together with on_kaggle.py, which knows how to read the
packages. There's no Frigate where it runs. Modal checks who asks before a request gets
here, never keeps the pictures, and neither does this program. It must not print anything
about them either, since that would end up in Modal's logs.
"""

import json
import os
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock, Thread
from typing import Any
from urllib.parse import parse_qs, urlsplit

import cv2
import library
import numpy as np
import on_kaggle
import onnxruntime
import people
import smooth

# D-FINE X, trained on Objects365 and COCO, Apache License 2.0
MODEL_DIRECTORY = "/models"
# half as many digits are enough, and take half the time
MODEL_FILES = ("model_fp16.onnx", "model.onnx")
SIDE = on_kaggle.SIDE
BATCH = 8
MAX_FOUND = on_kaggle.MAX_FOUND
MAX_BODY = 32 * 1024 * 1024
MAX_VIDEO = 256 * 1024 * 1024
PORT = 8000

Found = list[float]


class Detector:
    """The model on the GPU."""

    def __init__(self, directory: str, provider: str) -> None:
        """Load the model, and make sure that it works.

        Args:
            directory: Where the files of the model are
            provider: What has to calculate it, there's no replacement
        """
        self.lock = Lock()
        self.session = self._load(directory, provider)
        entry = self.session.get_inputs()[0]
        self.input = entry.name
        self.type = np.float16 if "float16" in entry.type else np.float32

    @staticmethod
    def _load(directory: str, provider: str) -> onnxruntime.InferenceSession:
        problem: Exception | None = None

        for name in MODEL_FILES:
            path = os.path.join(directory, name)

            if not os.path.exists(path):
                continue

            try:
                session = onnxruntime.InferenceSession(path, providers=[provider])

                # without a GPU, it would quietly take the expensive machine's CPU
                if session.get_providers()[0] != provider:
                    raise RuntimeError(f"{provider} isn't available")

                entry = session.get_inputs()[0]
                kind = np.float16 if "float16" in entry.type else np.float32
                # the first run takes the longest
                blank = np.full((1, 3, SIDE, SIDE), 0.5, kind)

                if all(
                    np.isfinite(v).all() for v in session.run(None, {entry.name: blank})
                ):
                    return session

                problem = RuntimeError("The model calculates nonsense")
            except Exception as e:
                problem = e

            print(f"Can't use {name}: {problem}", flush=True)

        raise problem or FileNotFoundError(directory)

    def find(self, parts: list[np.ndarray], min_score: float) -> list[list[Found]]:
        """Find the objects in pictures that have the size of the model.

        Args:
            parts: The pictures, with their colors as blue, green and red
            min_score: How sure a detection has to be

        Returns:
            For each picture and object the label's number, the score and the box
        """
        found: list[list[Found]] = []

        for start in range(0, len(parts), BATCH):
            batch = _to_input(parts[start : start + BATCH], self.type)

            with self.lock:
                values = self.session.run(["logits", "pred_boxes"], {self.input: batch})

            logits, boxes = (value.astype(np.float32) for value in values)
            found += [
                _read(picture_logits, picture_boxes, min_score)
                for picture_logits, picture_boxes in zip(logits, boxes)
            ]

        return found


def _to_input(parts: list[np.ndarray], kind: type) -> np.ndarray:
    """Arrange pictures like the model wants them.

    The GPU waits for that, and it's a lot of numbers. That's why they aren't calculated,
    but looked up.
    """
    values: np.ndarray = (np.arange(256, dtype=np.float32) / 255).astype(kind)
    # cv2 only has to copy them, so it doesn't matter that it doesn't know the short ones
    table = values.view(np.int16) if kind is np.float16 else values
    batch = np.empty((len(parts), 3, SIDE, SIDE), kind)

    for picture, part in zip(batch, parts):
        blue, green, red = cv2.split(part)

        for channel, color in enumerate((red, green, blue)):
            picture[channel] = cv2.LUT(color, table).view(kind)

    return batch


def _read(logits: np.ndarray, boxes: np.ndarray, min_score: float) -> list[Found]:
    """Understand what the model says about one picture."""
    flat = logits.reshape(-1)
    # there are thousands of numbers, and only the best ones have to be in order
    best = np.argpartition(-flat, MAX_FOUND)[:MAX_FOUND]
    best = best[np.argsort(-flat[best], kind="stable")]
    found = []

    for place, score in zip(best.tolist(), (1 / (1 + np.exp(-flat[best]))).tolist()):
        query, label = divmod(place, logits.shape[1])

        if score < min_score:
            break

        x, y, width, height = (float(value) for value in boxes[query])
        box = [x - width / 2, y - height / 2, x + width / 2, y + height / 2]
        found.append([label, round(score, 4), *box])

    return found


def look_at_picture(detector: Detector, body: bytes, min_score: float) -> list[Found]:
    """Find the objects in a JPEG."""
    picture = cv2.imdecode(np.frombuffer(body, np.uint8), cv2.IMREAD_COLOR)

    if picture is None:
        raise ValueError("That's not a picture")

    whole = (0.0, 0.0, 1.0, 1.0)
    part = on_kaggle.cut_out(picture, whole)
    return [
        [label, score, *on_kaggle.to_whole_picture(box, whole)]
        for label, score, *box in detector.find([part], min_score)[0]
    ]


def look_at_package(detector: Detector, body: bytes) -> list[Any]:
    """Find the objects in pictures from recordings.

    Returns:
        What was found in each look at each picture, None if that can't be decoded
    """
    header, pictures = on_kaggle.prepare(body)
    parts = [part for looks in pictures if looks for part in looks]
    found = iter(detector.find(parts, header["min_score"]))
    return [
        None
        if looks is None
        else [
            [
                [label, score, *on_kaggle.to_whole_picture(box, look)]
                for label, score, *box in next(found)
            ]
            for look in picture["looks"]
        ]
        for picture, looks in zip(header["pictures"], pictures)
    ]


def find_gpu() -> str:
    """Ask for the name of the GPU."""
    try:
        return subprocess.run(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def make_handler(
    detector: Detector,
    gpu: str,
    workshop: smooth.Workshop,
    shelf: library.Shelf,
    describer: people.Describer,
) -> type[BaseHTTPRequestHandler]:
    """Make what answers the requests."""

    class Handler(BaseHTTPRequestHandler):
        # keeps the connection open
        protocol_version = "HTTP/1.1"
        disable_nagle_algorithm = True

        def do_GET(self) -> None:
            address = urlsplit(self.path)
            id = parse_qs(address.query).get("id", [""])[0]

            if address.path == "/ready":
                self._answer(200, {"gpu": gpu})
            elif address.path == "/smooth" and (job := workshop.ask(id)):
                self._answer(200, job)
            elif address.path == "/smooth/video" and (video := workshop.fetch(id)):
                self._send(200, "video/mp4", video)
            else:
                self._answer(404, {})

        def do_POST(self) -> None:
            size = int(self.headers.get("content-length") or 0)

            limit = MAX_VIDEO if self.path == "/smooth" else MAX_BODY

            if not 0 < size <= limit:
                self.close_connection = True
                self._answer(413, {})
                return

            body = self.rfile.read(size)
            address = urlsplit(self.path)
            start = time.monotonic()

            try:
                if address.path == "/picture":
                    query = parse_qs(address.query)
                    min_score = float(query["min_score"][0])
                    model = query.get("model", [""])[0]
                    found: Any = (
                        shelf.look(model, body, min_score)
                        if model
                        else look_at_picture(detector, body, min_score)
                    )
                elif address.path == "/package":
                    found = look_at_package(detector, body)
                elif address.path == "/people":
                    label = int(parse_qs(address.query)["label"][0])
                    found = people.look_at_somebody(
                        detector.find, describer, body, label
                    )
                elif address.path == "/smooth":
                    id = workshop.start(body)
                    self._answer(200 if id else 409, {"id": id})
                    return
                else:
                    self._answer(404, {})
                    return
            except Exception as e:
                # only the kind of the problem, the rest could tell about the pictures
                print("A request has failed:", type(e).__name__, flush=True)
                self._answer(422, {"problem": type(e).__name__})
                return

            took = round((time.monotonic() - start) * 1000, 1)
            self._answer(200, {"found": found, "took": took})

        def _answer(self, status: int, content: dict[str, Any]) -> None:
            body = json.dumps(content, separators=(",", ":")).encode()
            self._send(status, "application/json", body)

        def _send(self, status: int, kind: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("content-type", kind)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    return Handler


class Server(ThreadingHTTPServer):
    daemon_threads = True


def start(
    directory: str = MODEL_DIRECTORY,
    provider: str = "CUDAExecutionProvider",
    port: int = PORT,
) -> Server:
    """Load the model and answer requests in the background.

    Args:
        directory: Where the files of the model are
        provider: What has to calculate it
        port: Where to listen
    """
    if provider == "CUDAExecutionProvider":
        # finds the libraries that were installed as Python packages
        onnxruntime.preload_dlls()

    handler = make_handler(
        Detector(directory, provider),
        find_gpu(),
        smooth.Workshop(directory, provider),
        library.Shelf(os.path.join(directory, "library"), provider),
        people.Describer(directory, provider),
    )
    server = Server(("0.0.0.0", port), handler)
    Thread(target=server.serve_forever, daemon=True).start()
    return server


if __name__ == "__main__":
    # for tests on a machine without a GPU
    start(sys.argv[1], "CPUExecutionProvider", int(sys.argv[2]))
    print("ready", flush=True)
    time.sleep(10**8)
