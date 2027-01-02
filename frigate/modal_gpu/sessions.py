"""Loads models for the GPU, if that calculates the same as the CPU."""

from typing import Any

import numpy as np
import onnxruntime

CPU = "CPUExecutionProvider"
# how similar the answers of the GPU have to be to those of the CPU
MIN_AGREEMENT = 0.99


class Model:
    """A model with a single input. Several threads can use it at once."""

    def __init__(self, path: str, options: Any, *providers: str) -> None:
        """Load it.

        Args:
            path: Where its file is
            options: How to calculate it
            providers: What should do that, the best one first
        """
        self.session = onnxruntime.InferenceSession(
            path, options, providers=list(providers)
        )
        self.input = self.session.get_inputs()[0].name

    def run(
        self, picture: np.ndarray, outputs: list[str] | None = None
    ) -> list[np.ndarray]:
        """Get some of its answers, or all of them in their own order."""
        answers: list[np.ndarray] = self.session.run(outputs, {self.input: picture})
        return answers


def load(path: str, provider: str, picture: np.ndarray) -> Model:
    """Load a model.

    Args:
        path: Where its file is
        provider: What should calculate it, if it can
        picture: Something to try that with
    """
    options = onnxruntime.SessionOptions()
    options.log_severity_level = 3
    exact = Model(path, options, CPU)

    if provider == CPU:
        return exact

    name = path.rpartition("/")[2]

    try:
        fast = Model(path, options, provider, CPU)
        agreement = min(
            _similarity(a, b) for a, b in zip(exact.run(picture), fast.run(picture))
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
