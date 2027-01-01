"""Finds out which sounds there are in recordings, on a machine at Modal.

It's a small one without a GPU. That wakes up within seconds and costs little, so it can
listen soon after something was recorded. There's no Frigate where it runs. Modal never
keeps what it gets, and neither does this program.

Viewing devices do the same, with the same model, see
web/src/lib/sound-recognition/listen.ts. So it doesn't matter who listens.
"""

import json
import math
import os
import struct
import sys
import time
from collections.abc import Callable
from typing import Any

import aac
import answering
import av
import numpy as np
import onnxruntime

MODEL_DIRECTORY = "/models"

# Says how likely each class is in several pieces of the same length. Gets one row of
# samples for each of them, and returns one row of likelihoods
Model = Callable[[np.ndarray], np.ndarray]
# how likely a sound is, and its first and last moment
Heard = list[float]

# all in seconds. The model can't listen to more at once
MAX_LENGTH = 10
# it can't say much about less
MIN_LENGTH = 1
# so much may be left out at the end, as another look would take twice as long
TOLERANCE = 0.5
# the model only says that there's a sound, so shorter pieces tell when that is
WINDOW = 2
STEP = 1
# a piece counts from that share of the likeliest one's likelihood on
MIN_SHARE = 0.3

SILENCE = -100.0


def load(directory: str) -> tuple[Model, int]:
    """Load the model.

    Args:
        directory: Where its files are

    Returns:
        What listens, and how many samples per second it takes
    """
    with open(os.path.join(directory, "sounds.json")) as file:
        model = json.load(file)

    options = onnxruntime.SessionOptions()
    # It would use all cores that it sees, but it may only use a part of one. They would
    # be in each other's way
    options.intra_op_num_threads = options.inter_op_num_threads = 1
    session = onnxruntime.InferenceSession(
        os.path.join(directory, model["file"]),
        options,
        providers=["CPUExecutionProvider"],
    )
    name = session.get_inputs()[0].name

    def run(pieces: np.ndarray) -> np.ndarray:
        answers: np.ndarray = session.run(None, {name: pieces})[0]
        return answers

    return run, model["rate"]


def listen_to_package(
    run: Model, rate: int, body: bytes
) -> list[dict[str, Any] | None]:
    """Find out which sounds there are in recordings.

    Args:
        run: The model
        rate: How many samples per second it takes
        body: The package, see frigate/sounds/package.py

    Returns:
        What can be heard in each of them, or None if it can't be decoded
    """
    (size,) = struct.unpack_from("<I", body)
    position = 4 + size
    header = json.loads(body[4:position])
    found: list[dict[str, Any] | None] = []

    for recording in header["recordings"]:
        data = body[position : position + recording["size"]]
        position += recording["size"]

        try:
            samples = aac.decode(data, rate)
        except av.FFmpegError:
            samples = np.empty(0, np.float32)

        found.append(
            listen(run, samples, rate, header["classes"], recording["limits"])
            if len(samples)
            else None
        )

    return found


def listen(
    run: Model,
    samples: np.ndarray,
    rate: int,
    classes: dict[str, list[int]],
    limits: dict[str, float],
) -> dict[str, Any]:
    """Listen to a recording.

    Args:
        run: The model
        samples: From -1 to 1
        rate: How many of them there are per second
        classes: Which of the model's classes belong to each sound. The likeliest one
            counts
        limits: From which likelihood on each sound counts, for those that matter

    Returns:
        How loud it is in dBFS, and how likely each sound is and when it can be heard, in
        seconds since the start
    """
    sounds: dict[str, Heard] = {}

    for start in find_pieces(len(samples) / rate):
        first = math.floor(start * rate + 0.5)
        piece = samples[first : first + MAX_LENGTH * rate]
        missing = MIN_LENGTH * rate - len(piece)

        if missing > 0:
            piece = np.pad(piece, (0, missing))

        [answer] = run(piece[None])
        likelihoods = {
            label: float(answer[classes[label]].max())
            for label, limit in limits.items()
            if answer[classes[label]].max() >= limit
        }

        if not likelihoods:
            continue

        times = find_times(run, piece, rate, [classes[label] for label in likelihoods])

        for (label, likelihood), (begin, end) in zip(likelihoods.items(), times):
            known = sounds.get(label, [0.0, start + begin, 0.0])
            sounds[label] = [
                max(known[0], likelihood),
                known[1],
                max(known[2], start + end),
            ]

    return {"loudness": find_loudness(samples, rate), "sounds": sounds}


def find_loudness(samples: np.ndarray, rate: int) -> float:
    """Get dBFS of the loudest second."""
    if len(samples) == 0:
        return SILENCE

    seconds = max(1, len(samples) // rate)
    power = max(
        float(np.square(samples[i * rate : (i + 1) * rate], dtype=np.float64).mean())
        for i in range(seconds)
    )
    return max(SILENCE, 10 * math.log10(power)) if power > 0 else SILENCE


def find_pieces(length: float) -> list[float]:
    """Get where pieces start that cover everything, if there's too much for one."""
    count = max(1, math.ceil((length - TOLERANCE) / MAX_LENGTH))
    return [
        number * (length - MAX_LENGTH) / max(1, count - 1) for number in range(count)
    ]


def find_times(
    run: Model, piece: np.ndarray, rate: int, sounds: list[list[int]]
) -> list[tuple[float, float]]:
    """Find out when something can be heard in a piece of sound.

    Args:
        run: The model
        piece: Its samples
        rate: How many of them there are per second
        sounds: The classes of each sound

    Returns:
        For each of them the first and the last moment, in seconds since its start
    """
    length = len(piece) / rate
    count = math.floor((length - WINDOW) / STEP) + 1

    if count < 2:
        return [(0, length)] * len(sounds)

    windows = np.stack(
        [piece[i * STEP * rate : (i * STEP + WINDOW) * rate] for i in range(count)]
    )
    answers = run(windows)
    # pieces overlap, so each one only tells for sure about its middle
    margin = (WINDOW - STEP) / 2
    times = []

    for classes in sounds:
        likelihoods = answers[:, classes].max(axis=1)
        [heard] = np.nonzero(likelihoods >= MIN_SHARE * likelihoods.max())
        first, last = int(heard[0]), int(heard[-1])
        times.append(
            (
                0 if first == 0 else first * STEP + margin,
                length if last == count - 1 else last * STEP + WINDOW - margin,
            )
        )

    return times


def make_handler(run: Model, rate: int) -> type[answering.Handler]:
    """Make what answers the requests.

    Args:
        run: The model
        rate: How many samples per second it takes
    """

    class Handler(answering.Handler):  # type: ignore[misc]
        def do_GET(self) -> None:
            if self.path == "/ready":
                self.answer(200, {"gpu": ""})
            else:
                self.answer(404, {})

        def respond(
            self, path: str, query: dict[str, list[str]], body: bytes
        ) -> answering.Answer:
            if path != "/sounds":
                return 404, {}

            return 200, {"found": listen_to_package(run, rate, body)}

    return Handler


def start(
    directory: str = MODEL_DIRECTORY, port: int = answering.PORT
) -> answering.Server:
    """Load the model and answer requests in the background.

    Args:
        directory: Where the files of the model are
        port: Where to listen
    """
    return answering.serve(make_handler(*load(directory)), port)


if __name__ == "__main__":
    # for tests on any machine
    start(sys.argv[1], int(sys.argv[2]))
    print("ready", flush=True)
    time.sleep(10**8)
