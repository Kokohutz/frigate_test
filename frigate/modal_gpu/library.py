"""Runs models from the library next to the large one, on a GPU at Modal.

Frigate uploads this together with program.py, and decode.py, which knows what the numbers
that come out mean.
"""

import json
import os
from threading import Lock, Thread
from typing import Any

import cv2
import decode
import numpy as np
import onnxruntime


class _Model:
    """A model that is loaded in the background."""

    def __init__(self, path: str, provider: str) -> None:
        self.lock = Lock()
        self.session: onnxruntime.InferenceSession | None = None
        self.problem: Exception | None = None

        with open(f"{path}.json") as file:
            self.spec: dict[str, Any] = json.load(file)["spec"]

        Thread(target=self._load, args=(path, provider), daemon=True).start()

    def _load(self, path: str, provider: str) -> None:
        try:
            session = onnxruntime.InferenceSession(
                f"{path}.onnx",
                # parts that a GPU can't do are left to the CPU
                providers=[provider, "CPUExecutionProvider"],
            )

            # but not everything, that would be a waste of the expensive machine
            if session.get_providers()[0] != provider:
                raise RuntimeError(f"{provider} isn't available")

            shape = (1, 3, self.spec["height"], self.spec["width"])
            # the first run takes the longest
            self._run(session, np.zeros(shape, np.float32))
            self.session = session
        except Exception as e:
            self.problem = e

    def _run(
        self, session: onnxruntime.InferenceSession, values: np.ndarray
    ) -> dict[str, np.ndarray]:
        names = list({self.spec["scores"], self.spec["boxes"]})
        return dict(zip(names, session.run(names, {self.spec["input"]: values})))

    def look(self, picture: np.ndarray, min_score: float) -> list[decode.Found] | None:
        if self.problem is not None:
            raise self.problem

        if self.session is None:
            return None

        values, room = decode.prepare(self.spec, picture)

        with self.lock:
            answers = self._run(self.session, values)

        found: list[decode.Found] = decode.decode(self.spec, answers, min_score, room)
        return found


class Shelf:
    """All models from the library that were uploaded, which are loaded when needed."""

    def __init__(self, directory: str, provider: str) -> None:
        """Look which ones there are.

        Args:
            directory: Has two files for each, with the numbers and with how to use it
            provider: What has to calculate them
        """
        self.directory = directory
        self.provider = provider
        self.lock = Lock()
        self.names = (
            {name.removesuffix(".onnx") for name in os.listdir(directory)}
            if os.path.isdir(directory)
            else set()
        )
        self.models: dict[str, _Model] = {}

    def look(
        self, name: str, body: bytes, min_score: float
    ) -> list[decode.Found] | None:
        """Let a model find what it knows in a JPEG.

        Returns:
            For each thing its number, the score and the box, None if the model isn't
            ready yet
        """
        if name not in self.names:
            raise KeyError("There's no such model")

        with self.lock:
            if name not in self.models:
                self.models[name] = _Model(
                    os.path.join(self.directory, name), self.provider
                )

        picture = cv2.imdecode(np.frombuffer(body, np.uint8), cv2.IMREAD_COLOR)

        if picture is None:
            raise ValueError("That's not a picture")

        return self.models[name].look(picture, min_score)
