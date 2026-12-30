"""Looks for objects in pictures from recordings, on a machine at Kaggle.

Frigate uploads this script as it is, together with the pictures. There's no Frigate where
it runs, so everything that it needs is in here. It doesn't send anything anywhere:
Frigate fetches the results, and then deletes the pictures and this script.
"""

import base64
import json
import os
import struct
import tempfile
import threading
import time
import traceback
from collections.abc import Iterator
from concurrent.futures import Future, ProcessPoolExecutor
from glob import glob
from multiprocessing import get_context
from pathlib import Path
from queue import Queue
from typing import Any

import cv2
import numpy as np

av: Any

try:
    import av
except ImportError:
    # cv2 can decode videos too, but it takes longer
    av = None

INPUT = "/kaggle/input"
OUTPUT = "/kaggle/working/results.json"

# D-FINE X, trained on Objects365 and COCO, Apache License 2.0
MODEL = "ustc-community/dfine-xlarge-obj2coco"
SIDE = 640
BATCH = 16
# objects in one look, only the best ones if there are more
MAX_FOUND = 100
# how far the results of the faster mode may be from the exact ones
MAX_DIFFERENCE = 0.05
# the download may fail once in a while
MAX_DOWNLOADS = 4
DOWNLOAD_PAUSE = 30

# packages that are decoded and wait for a GPU
MAX_WAITING = 6
PROGRESS_INTERVAL = 60

START_CODE = b"\0\0\0\1"

# formats that keep the brightness, blue and red apart, the latter two in half the size
SEPARATE = ("yuv420p", "yuvj420p")
# the ways to store colors that come from old television. All others are close to HD
OLD_COLORS = (5, 6)
UNKNOWN_COLORS = 2
HD_HEIGHT = 720
# how much red and blue add to the brightness
OLD_SHARES = (0.299, 0.114)
HD_SHARES = (0.2126, 0.0722)

Look = tuple[float, float, float, float]
# number of the label, score, and the box as shares of the whole picture
Found = list[float]


def find_files(name: str) -> list[str]:
    """Find files that Frigate has uploaded, wherever Kaggle has put them."""
    return sorted(glob(f"{INPUT}/**/{name}", recursive=True))


def read_packages() -> Iterator[bytes]:
    """Read what Frigate has packed, the most important first."""
    for path in find_files("*.bin"):
        with open(path, "rb") as file:
            while size := file.read(4):
                yield file.read(struct.unpack("<I", size)[0])


def read_header(package: bytes) -> tuple[dict[str, Any], int]:
    """Read what's in a package, and where its pictures start."""
    (size,) = struct.unpack_from("<I", package)
    return json.loads(package[4 : 4 + size]), 4 + size


def read_parameters(codec: str, description: bytes) -> tuple[int, bytes]:
    """Get what a decoder has to know before the first picture.

    Args:
        codec: The kind of video, avc1 or hvc1 with its variant
        description: The parameters like they are in an MP4 file

    Returns:
        How many bytes tell the length of each part of a picture, and the parameters
    """
    if codec.startswith("avc1"):
        length_size = (description[4] & 3) + 1
        # there are two lists, and the first one's length shares its byte
        lists = 2
        position = 5
    else:
        length_size = (description[21] & 3) + 1
        lists = description[22]
        position = 23

    stream = b""

    for i in range(lists):
        if codec.startswith("avc1"):
            count = description[position] & (0xFF if i else 0x1F)
            position += 1
        else:
            count = int.from_bytes(description[position + 1 : position + 3], "big")
            position += 3

        for _ in range(count):
            size = int.from_bytes(description[position : position + 2], "big")
            stream += START_CODE + description[position + 2 : position + 2 + size]
            position += 2 + size

    return length_size, stream


def to_stream(picture: bytes, length_size: int) -> bytes:
    """Mark where each part of a picture starts, instead of telling its length."""
    stream = b""
    position = 0

    while position + length_size <= len(picture):
        size = int.from_bytes(picture[position : position + length_size], "big")
        position += length_size
        stream += START_CODE + picture[position : position + size]
        position += size

    return stream


def decode(stream: bytes, codec: str) -> list[np.ndarray]:
    """Decode all pictures of a stream."""
    suffix = ".h264" if codec.startswith("avc1") else ".hevc"
    pictures = []

    with tempfile.NamedTemporaryFile(suffix=suffix) as file:
        file.write(stream)
        file.flush()
        video = cv2.VideoCapture(file.name, cv2.CAP_FFMPEG)

        while True:
            is_read, picture = video.read()

            if not is_read:
                break

            pictures.append(picture)

        video.release()

    return pictures


def decode_fast(
    codec: str, description: bytes, pictures: list[bytes]
) -> Iterator[tuple[int, Any]]:
    """Decode pictures, but leave them in the colors of the video.

    Args:
        codec: The kind of video, avc1 or hvc1 with its variant
        description: The parameters like they are in an MP4 file
        pictures: Each of them stands on its own

    Yields:
        The number of each picture that can be decoded, and the frame
    """
    decoder = av.CodecContext.create(
        "h264" if codec.startswith("avc1") else "hevc", "r"
    )
    decoder.extradata = description
    # Several packages are prepared at the same time. The machine may seem to have many
    # more cores than it does, and each thread would take the memory for a picture
    decoder.thread_count = 1

    for number, picture in enumerate([*pictures, None]):
        packet = None

        # at the end, the decoder still has to hand out what it has kept
        if picture is not None:
            packet = av.Packet(picture)
            packet.pts = number

        try:
            frames = decoder.decode(packet)
        except av.FFmpegError:
            continue

        for frame in frames:
            if not frame.is_corrupt:
                yield frame.pts, frame


def cut_out(picture: np.ndarray, look: Look) -> np.ndarray:
    """Get a part of a picture in the size that the model wants."""
    height, width = picture.shape[:2]
    left, right = round(look[0] * width), round(look[2] * width)
    top, bottom = round(look[1] * height), round(look[3] * height)
    part = picture[top:bottom, left:right]
    is_large = part.shape[0] * part.shape[1] > SIDE * SIDE
    return cv2.resize(
        part,
        (SIDE, SIDE),
        interpolation=cv2.INTER_AREA if is_large else cv2.INTER_LINEAR,
    )


def cut_out_of_frame(frame: Any, looks: list[Look]) -> list[np.ndarray]:
    """Get parts of a frame in the size and the colors that the model wants.

    Large pictures have a lot more pixels than the model sees. They are only scaled down,
    and what's left of them gets its colors.
    """
    if frame.format.name not in SEPARATE:
        picture = frame.to_ndarray(format="bgr24")
        return [cut_out(picture, look) for look in looks]

    planes = [
        np.frombuffer(plane, np.uint8).reshape(-1, plane.line_size)[
            : plane.height, : plane.width
        ]
        for plane in frame.planes
    ]
    matrix = color_matrix(
        frame.colorspace,
        frame.format.name == "yuvj420p" or frame.color_range == 2,
        frame.height,
    )
    return [
        cv2.transform(cv2.merge([cut_out(plane, look) for plane in planes]), matrix)
        for look in looks
    ]


def color_matrix(kind: int, is_full: bool, height: int) -> np.ndarray:
    """Tell how to get blue, green and red out of the colors of a video.

    Args:
        kind: How the video stores colors, by the number that all video formats use
        is_full: Whether black is 0 and white is 255. Videos usually leave out some
        height: Height of the video in pixels, which tells the kind if it's unknown
    """
    is_old = kind in OLD_COLORS or (kind == UNKNOWN_COLORS and height < HD_HEIGHT)
    red, blue = OLD_SHARES if is_old else HD_SHARES
    green = 1 - red - blue
    black, light, color = (0, 1.0, 1.0) if is_full else (16, 255 / 219, 255 / 224)
    matrix = np.array(
        [
            [light, 2 * (1 - blue) * color, 0],
            [
                light,
                -2 * blue * (1 - blue) * color / green,
                -2 * red * (1 - red) * color / green,
            ],
            [light, 0, 2 * (1 - red) * color],
        ]
    )
    return np.column_stack([matrix, -matrix @ [black, 128, 128]]).astype(np.float32)


def prepare(package: bytes) -> tuple[dict[str, Any], list[list[np.ndarray] | None]]:
    """Decode pictures and cut out what to look at.

    Args:
        package: Pictures of one camera

    Returns:
        What's in the package, and all looks at each picture, or None for those which
        can't be decoded
    """
    header, position = read_header(package)
    codec, description = header["codec"], base64.b64decode(header["description"])
    all_looks = [picture["looks"] for picture in header["pictures"]]
    pictures = []

    for picture in header["pictures"]:
        pictures.append(package[position : position + picture["size"]])
        position += picture["size"]

    parts: list[list[np.ndarray] | None] = [None] * len(pictures)

    if av is not None:
        for number, frame in decode_fast(codec, description, pictures):
            parts[number] = cut_out_of_frame(frame, all_looks[number])

        return header, parts

    length_size, parameters = read_parameters(codec, description)
    # with the parameters in between, it's clear where the next picture starts
    streams = [parameters + to_stream(data, length_size) for data in pictures]
    decoded: list[np.ndarray | None] = list(decode(b"".join(streams), codec))

    if len(decoded) != len(streams):
        # nobody knows which ones are missing, unless each one is on its own
        decoded = [next(iter(decode(stream, codec)), None) for stream in streams]

    for number, image in enumerate(decoded):
        if image is not None:
            parts[number] = [cut_out(image, look) for look in all_looks[number]]

    return header, parts


class Detector:
    """The model on one of the GPUs."""

    def __init__(self, device: str) -> None:
        """Load the model."""
        self.device = device
        self.model = load_model().to(device).eval()
        # calculates with half of the digits, None until it's known whether that works
        self.is_fast: bool | None = None

    def look_at(
        self, header: dict[str, Any], pictures: list[list[np.ndarray] | None]
    ) -> list[list[list[Found]] | None]:
        """Find the objects in all pictures of a package.

        Args:
            header: What's in the package
            pictures: The looks at each picture

        Returns:
            What was found in each look at each picture
        """
        parts = [part for looks in pictures if looks for part in looks]
        found = self._find(parts, header["min_score"])
        return [
            None
            if looks is None
            else [
                [
                    [label, score, *to_whole_picture(box, look)]
                    for label, score, *box in next(found)
                ]
                for look in picture["looks"]
            ]
            for picture, looks in zip(header["pictures"], pictures)
        ]

    def _find(self, parts: list[np.ndarray], min_score: float) -> Iterator[list[Found]]:
        for start in range(0, len(parts), BATCH):
            scores, boxes = self._run(np.stack(parts[start : start + BATCH]))
            best = scores.flatten(1).topk(MAX_FOUND)

            for places, best_scores, look_boxes in zip(
                best.indices.tolist(), best.values.tolist(), boxes.tolist()
            ):
                found = []

                for place, score in zip(places, best_scores):
                    if score < min_score:
                        break

                    query, label = divmod(place, scores.shape[2])
                    x, y, width, height = look_boxes[query]
                    found.append(
                        [
                            label,
                            round(score, 4),
                            x - width / 2,
                            y - height / 2,
                            x + width / 2,
                            y + height / 2,
                        ]
                    )

                yield found

    def _run(self, parts: np.ndarray) -> tuple[Any, Any]:
        """Run the model, as fast as this machine can do it right."""
        if self.is_fast:
            return self._calculate(parts, True)

        scores, boxes = self._calculate(parts, False)

        if self.is_fast is None:
            try:
                fast = summarize(*self._calculate(parts, True))
                difference = (fast - summarize(scores, boxes)).abs().max().item()
                self.is_fast = difference < MAX_DIFFERENCE
                print(f"{self.device}: the faster mode is off by {difference:.4f}")
            except RuntimeError as e:
                print("Can't calculate faster:", e)
                self.is_fast = False

        return scores, boxes

    def _calculate(self, parts: np.ndarray, is_fast: bool) -> tuple[Any, Any]:
        import torch

        pictures = torch.from_numpy(parts).to(self.device)
        # colors come as blue, green and red
        pictures = pictures.flip(-1).permute(0, 3, 1, 2).float() / 255

        with (
            torch.inference_mode(),
            torch.autocast(self.device.partition(":")[0], torch.float16, is_fast),
        ):
            output = self.model(pixel_values=pictures)

        return output.logits.float().sigmoid().cpu(), output.pred_boxes.float().cpu()


def load_model() -> Any:
    """Load the model, which downloads it at first."""
    from transformers import AutoModelForObjectDetection

    for attempt in range(1, MAX_DOWNLOADS + 1):
        try:
            return AutoModelForObjectDetection.from_pretrained(
                MODEL, use_safetensors=True
            )
        except OSError as e:
            if attempt == MAX_DOWNLOADS:
                raise

            print("Can't get the model yet:", e, flush=True)
            time.sleep(DOWNLOAD_PAUSE * attempt)


def summarize(scores: Any, boxes: Any) -> Any:
    """Describe results in a way that doesn't depend on their order.

    Args:
        scores: For each picture and object, one for each label
        boxes: For each picture and object

    Returns:
        For each picture the best scores, and the mean box weighted by them
    """
    import torch

    best = scores.amax(-1, keepdim=True)
    mean_box = (best * boxes).sum(1) / best.sum(1)
    return torch.cat([best.squeeze(-1).sort(-1).values, mean_box], -1)


def to_whole_picture(box: list[float], look: Look) -> list[float]:
    """Convert a box in a part of a picture to one in the whole picture."""
    left, top, right, bottom = look
    width, height = right - left, bottom - top
    return [
        round(min(1.0, max(0.0, value)), 4)
        for value in (
            left + box[0] * width,
            top + box[1] * height,
            left + box[2] * width,
            top + box[3] * height,
        )
    ]


def find_devices() -> list[str]:
    """Find the GPUs of this machine."""
    import torch

    return [f"cuda:{i}" for i in range(torch.cuda.device_count())]


def look_at_all(job: dict[str, Any], start: float) -> dict[str, Any]:
    """Look at as many packages as possible in the given time.

    Args:
        job: What Frigate wants
        start: When this script was started

    Returns:
        What was found in each package, or why it doesn't work
    """
    results: dict[str, Any] = {}
    failures: list[Exception] = []
    waiting: Queue[Future[Any] | None] = Queue(MAX_WAITING)

    # these don't touch the GPUs, so they have to exist before anything else does
    with ProcessPoolExecutor(os.cpu_count(), get_context("fork")) as decoders:
        list(decoders.map(abs, range(os.cpu_count() or 1)))
        devices = find_devices()

        if not devices:
            return {"problem": "gpu"}

        try:
            detectors = [Detector(device) for device in devices]
        except OSError:
            traceback.print_exc()
            return {"problem": "internet"}

        def work(detector: Detector) -> None:
            while prepared := waiting.get():
                try:
                    header, pictures = prepared.result()
                    results[header["id"]] = detector.look_at(header, pictures)
                except Exception as e:
                    # the others may still be fine
                    traceback.print_exc()
                    failures.append(e)

        threads = [
            threading.Thread(target=work, args=(detector,)) for detector in detectors
        ]

        for thread in threads:
            thread.start()

        printed_at = time.monotonic()

        for package in read_packages():
            now = time.monotonic()

            if now - start > job["seconds"]:
                print("The time is up")
                break

            if now - printed_at > PROGRESS_INTERVAL:
                printed_at = now
                print(f"{len(results)} of {job['packages']} packages", flush=True)

            waiting.put(decoders.submit(prepare, package))

        for _ in threads:
            waiting.put(None)

        for thread in threads:
            thread.join()

    if failures and not results:
        # Frigate shows the last line of what's printed
        raise failures[0]

    looks = sum(len(looks or []) for found in results.values() for looks in found)
    seconds = time.monotonic() - start
    print(f"{looks} looks at {len(results)} packages in {seconds:.0f} seconds")
    return {"packages": results}


def main() -> None:
    """Do what Frigate wants, and write down the results."""
    start = time.monotonic()
    job = json.loads(Path(find_files("job.json")[0]).read_text())
    results = look_at_all(job, start)

    if "problem" in results:
        print("Can't look for objects without:", results["problem"])

    Path(OUTPUT).write_text(json.dumps(results, separators=(",", ":")))


if __name__ == "__main__":
    main()
