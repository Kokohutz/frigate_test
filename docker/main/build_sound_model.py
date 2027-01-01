"""Prepare the model that tells what can be heard in recordings.

It's CED-tiny (https://huggingface.co/mispeech/ced-tiny, Apache License 2.0, described in
https://arxiv.org/abs/2308.11957). It runs on viewing devices and at Modal, but never on
the server. It gets the sound of any length as samples from -1 to 1, and says for each of
the 527 classes of AudioSet (https://research.google.com/audioset) how likely it is that
it can be heard.

The file is used as it is. This makes sure that it does what it should, and notes what
others have to know about it.

web/src/lib/sound-recognition has the other side of this, and frigate/modal_gpu/sounds.py.

Usage: build_sound_model.py <model.onnx> <directory>
"""

import hashlib
import json
import shutil
import sys
from pathlib import Path

import numpy as np
import onnxruntime

# samples per second
RATE = 16000
CLASSES = 527

SIREN = 396
SILENCE = 500
WHITE_NOISE = 520


def make_examples() -> dict[int, np.ndarray]:
    """Make sounds that everybody would call the same.

    Returns:
        For the number of each class, ten seconds of it
    """
    time = np.arange(10 * RATE) / RATE
    tone = 900 + 300 * np.sin(2 * np.pi * 0.3 * time)
    return {
        SIREN: 0.3 * np.sin(2 * np.pi * np.cumsum(tone) / RATE),
        SILENCE: np.zeros_like(time),
        WHITE_NOISE: 0.1 * np.random.default_rng(1).standard_normal(len(time)),
    }


def check(path: Path) -> None:
    """Make sure that the model recognizes simple sounds."""
    session = onnxruntime.InferenceSession(path, providers=["CPUExecutionProvider"])
    [sound] = session.get_inputs()

    for expected, samples in make_examples().items():
        [[likelihoods]] = session.run(
            None, {sound.name: samples[None].astype(np.float32)}
        )
        likeliest = int(np.argmax(likelihoods))
        print(f"{expected}: {likeliest} with {likelihoods[likeliest]:.3f}")

        if likelihoods.shape != (CLASSES,) or not 0.3 < likelihoods[likeliest] < 1:
            raise ValueError(f"The model gives other answers: {likelihoods}")

        if likeliest != expected:
            raise ValueError(f"The model takes {expected} for {likeliest}")


def main() -> None:
    source, output = (Path(argument) for argument in sys.argv[1:])
    check(source)
    output.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, output / "sounds.onnx")
    content = source.read_bytes()
    manifest = {
        "id": hashlib.sha256(content).hexdigest()[:12],
        "file": "sounds.onnx",
        "size": len(content),
        "rate": RATE,
        "classes": CLASSES,
    }
    (output / "sounds.json").write_text(json.dumps(manifest, indent=1))


if __name__ == "__main__":
    main()
