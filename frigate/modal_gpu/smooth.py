"""Makes videos with 60 pictures per second out of those from cameras, at Modal.

Like program.py, this is uploaded, and there's no Frigate where it runs. The model tells
where everything is at any time between two pictures, see build_motion_model.py. The
pictures of the camera stay as they are, and the others are put in between.

Only one video is made at a time. Asking how far it is keeps the GPU awake.
"""

import os
import secrets
import shutil
import tempfile
from collections.abc import Callable, Iterator
from fractions import Fraction
from threading import Lock, Thread
from typing import Any

import av
import numpy as np
import onnxruntime
from av.video.reformatter import ColorRange

MOTION = "motion.onnx"
PAINTER = "motion_painter.onnx"

# pictures per second
RATE = 60
# a video with this many is smooth already
ENOUGH = 45
# how large the pictures are that the model sees, in pixels. More takes longer
AREA = 960 * 544
MULTIPLE = 32
# nobody can say what has happened in a longer pause, in seconds
MAX_PAUSE = 0.5
# if this much changes on average, from 0 to 1, it's another scene
CUT = 0.2
# a picture of the camera is used as it is if it's this close, in seconds
CLOSE = 1 / RATE / 4

# H.264 on the GPU, or else on the CPU
ENCODERS = (
    ("h264_nvenc", {"preset": "p5", "rc": "vbr", "cq": "24", "b": "0"}),
    ("libx264", {"preset": "veryfast", "crf": "22"}),
)

Planes = tuple[np.ndarray, np.ndarray]


class Unusable(Exception):
    """This video can't be made smooth."""


class Picture:
    """A picture of the camera."""

    def __init__(self, frame: av.VideoFrame, time: float, size: tuple[int, int]):
        """Get what's needed out of a frame.

        Args:
            frame: The frame
            time: When it's shown, in seconds
            size: How large the model wants it
        """
        self.time = time

        # some cameras use all values from 0 to 255, but the new video doesn't
        if frame.color_range == ColorRange.JPEG:
            frame = frame.reformat(format="yuv420p", dst_color_range=ColorRange.MPEG)

        self.planes = split(frame.to_ndarray(format="yuv420p"))
        small = frame.to_ndarray(
            width=size[0], height=size[1], format="rgb24", interpolation="AREA"
        )
        self.small = small.transpose(2, 0, 1).astype(np.float32) / 255


def split(picture: np.ndarray) -> Planes:
    """Take the brightness and the colors apart, which have half the size."""
    height, width = picture.shape[0] * 2 // 3, picture.shape[1]
    colors = picture[height:].reshape(1, 2, height // 2, width // 2)
    return picture[:height].reshape(1, 1, height, width), colors


def join(planes: Planes) -> np.ndarray:
    """Undo split()."""
    return np.concatenate([planes[0][0, 0], planes[1].reshape(-1, planes[0].shape[3])])


def choose_size(width: int, height: int) -> tuple[int, int]:
    """Decide how large the pictures are that the model sees."""
    scale = min(1, (AREA / (width * height)) ** 0.5)
    return tuple(
        max(4, round(side * scale / MULTIPLE)) * MULTIPLE for side in (width, height)
    )


class Smoother:
    """Finds out what happens between two pictures."""

    def __init__(self, directory: str, provider: str) -> None:
        self.motion, self.painter = (
            onnxruntime.InferenceSession(
                os.path.join(directory, name), providers=[provider]
            )
            for name in (MOTION, PAINTER)
        )

        if self.motion.get_providers()[0] != provider:
            raise RuntimeError(f"{provider} isn't available")

    def draw(self, first: Picture, second: Picture, share: float) -> Planes:
        """Make a picture between two others.

        Args:
            first: The picture before
            second: The picture after
            share: How much of the time between them has passed, from 0 to 1
        """
        pictures = np.concatenate([first.small, second.small])[np.newaxis]
        time = np.array([share], np.float32)
        (motion,) = self.motion.run(None, {"pictures": pictures, "time": time})
        height, width = motion.shape[2:]
        return tuple(
            self.painter.run(
                None,
                {
                    "first": before,
                    "second": after,
                    "motion": motion,
                    "scale": np.array(
                        [before.shape[3] / width, before.shape[2] / height], np.float32
                    ),
                },
            )[0]
            for before, after in zip(first.planes, second.planes)
        )


def make_smooth(
    smoother: Smoother, source: str, target: str, note: Callable[[float], None]
) -> dict[str, Any]:
    """Make a video with more pictures per second.

    Args:
        source: The video
        target: Where to put the new one
        note: Is called with how much is done, from 0 to 1

    Returns:
        How many pictures per second it had, and how many pictures there are now

    Raises:
        Unusable: It's not a video, or smooth already
    """
    with av.open(source) as video:
        if not video.streams.video:
            raise Unusable("no video")

        stream = video.streams.video[0]
        stream.thread_type = "AUTO"
        rate = float(stream.average_rate or 0)
        duration = float((stream.duration or 0) * (stream.time_base or 0))

        if not 0 < rate < ENOUGH:
            raise Unusable("rate")

        with av.open(target, "w", options={"movflags": "+faststart"}) as copy:
            output, count = None, 0

            for number, planes in _pictures(smoother, video, stream):
                frame = av.VideoFrame.from_ndarray(join(planes), format="yuv420p")
                frame.pts = number
                frame.time_base = Fraction(1, RATE)

                if output is None:
                    output = _open_encoder(copy, stream, frame.width, frame.height)

                copy.mux(output.encode(frame))
                count += 1

                if duration and count % 30 == 0:
                    note(min(1, number / RATE / duration))

            if output is None:
                raise Unusable("no pictures")

            copy.mux(output.encode(None))

    return {"rate": round(rate, 2), "pictures": count}


def _pictures(
    smoother: Smoother, video: Any, stream: Any
) -> Iterator[tuple[int, Planes]]:
    """All pictures of the new video, with their numbers."""
    size = None
    before: Picture | None = None
    number = 0

    for frame in video.decode(stream):
        if frame.time is None or (before and frame.time <= before.time):
            continue

        # H.264 can't do odd sizes with these colors, and cameras don't have them
        if frame.width % 2 or frame.height % 2:
            raise Unusable("size")

        size = size or choose_size(frame.width, frame.height)
        picture = Picture(frame, frame.time, size)

        if before is None:
            number = round(picture.time * RATE)
        elif picture.planes[0].shape != before.planes[0].shape:
            raise Unusable("size")
        else:
            pause = picture.time - before.time
            is_jump = (
                pause > MAX_PAUSE or np.abs(picture.small - before.small).mean() > CUT
            )

            while number / RATE < picture.time - CLOSE:
                passed = number / RATE - before.time

                if is_jump or passed <= CLOSE:
                    yield number, before.planes
                else:
                    yield number, smoother.draw(before, picture, passed / pause)

                number += 1

        before = picture

    if before is not None:
        yield number, before.planes


def _open_encoder(copy: Any, source: Any, width: int, height: int) -> Any:
    """Add a stream to the new video that looks like the one of the old video."""
    for name, options in ENCODERS:
        try:
            # there's no way to take a stream away again if it doesn't work
            trial = av.CodecContext.create(name, "w")
            _describe(trial, None, width, height, options)
            trial.open()
        except (av.FFmpegError, ValueError):
            continue

        stream = copy.add_stream(name, rate=RATE)
        _describe(stream.codec_context, source, width, height, options)
        return stream

    raise RuntimeError("There's nothing to encode with")


def _describe(
    context: Any, source: Any, width: int, height: int, options: dict[str, str]
) -> None:
    context.width, context.height = width, height
    context.pix_fmt = "yuv420p"
    context.time_base = Fraction(1, RATE)
    context.framerate = Fraction(RATE)
    context.gop_size = RATE * 2
    context.options = dict(options)

    if source is not None:
        # what the numbers mean stays the same, to_ndarray() only changes their range
        for name in ("colorspace", "color_primaries", "color_trc"):
            setattr(context, name, getattr(source.codec_context, name))


class Workshop:
    """Makes one video at a time in the background, and keeps it until it's fetched."""

    def __init__(self, directory: str, provider: str) -> None:
        """Get ready, without loading the models yet.

        Args:
            directory: Where the models are
            provider: What has to calculate them
        """
        self.directory = directory
        self.provider = provider
        self.lock = Lock()
        self.smoother: Smoother | None = None
        self.folder: str | None = None
        self.job: dict[str, Any] | None = None

    def start(self, video: bytes) -> str | None:
        """Begin with a video.

        Returns:
            An id to ask with, or None if there's another one that isn't ready
        """
        with self.lock:
            if self.job is not None and "progress" in self.job:
                return None

            self._clean_up()
            self.folder = tempfile.mkdtemp()
            self.job = {"id": secrets.token_hex(8), "progress": 0.0}
            source = os.path.join(self.folder, "source.mp4")

            with open(source, "wb") as file:
                file.write(video)

            Thread(target=self._make, args=(self.job, source), daemon=True).start()
            return str(self.job["id"])

    def ask(self, id: str) -> dict[str, Any] | None:
        """How far it is. None if there's no such video, or not any more."""
        job = self.job
        return dict(job) if job is not None and job["id"] == id else None

    def fetch(self, id: str) -> bytes | None:
        """The new video, once it's ready."""
        with self.lock:
            if self.job is None or self.job["id"] != id or "pictures" not in self.job:
                return None

            assert self.folder is not None

            with open(os.path.join(self.folder, "target.mp4"), "rb") as file:
                return file.read()

    def _make(self, job: dict[str, Any], source: str) -> None:
        target = os.path.join(os.path.dirname(source), "target.mp4")

        try:
            if self.smoother is None:
                self.smoother = Smoother(self.directory, self.provider)

            result = make_smooth(
                self.smoother, source, target, lambda share: job.update(progress=share)
            )
            result["size"] = os.path.getsize(target)
        except Unusable as e:
            result = {"problem": "unusable", "reason": str(e)}
        except Exception as e:
            # only the kind of the problem, the rest could tell about the video
            print("A video has failed:", type(e).__name__, flush=True)
            result = {"problem": "failed", "reason": type(e).__name__}

        os.unlink(source)
        job.update(result)
        del job["progress"]

    def _clean_up(self) -> None:
        if self.folder is not None:
            shutil.rmtree(self.folder, ignore_errors=True)
