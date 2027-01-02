"""Prepare the voices that say written sentences through the speaker of a camera.

It's the English part of Kitten TTS 2 Nano
(https://huggingface.co/KittenML/kitten-tts-2-nano, Apache License 2.0). It only runs on
the device of whoever wrote the sentence, never on the server.

The voices don't read letters, but signs for sounds. They have learned that with the list
of words of misaki (https://github.com/hexgrad/misaki, Apache License 2.0). The CMU
Pronouncing Dictionary has most others, and a small model guesses how the rest is spoken,
such as rare names. Both come with the voices. This puts the lists together, writes the
small model as ONNX, splits the voices into files so that a device only has to get the one
it needs, and makes sure that everything works.

web/src/lib/voice has the other side of this.

Usage: build_voice_model.py <directory with the original files> <directory>
"""

import hashlib
import json
import re
import shutil
import sys
from pathlib import Path
from string import ascii_uppercase
from typing import Any

import numpy as np
import onnx
import onnxruntime
from build_picture_model import Weights
from onnx import TensorProto, helper, numpy_helper

# samples per second
RATE = 24000
# These were understood best of all ten: when something else wrote down what they said at a
# noisy street, 2 dB louder than the noise, it got 0 to 4 % of the words wrong, and up to
# 13 % with the others
VOICES = {
    "edith": "woman",
    "iris": "woman",
    "otis": "man",
    "danny": "man",
}
# the sentences of a voice may have so many signs, for each there's another style
LONGEST = 510
STYLE = 256

# what's spoken in another way within a sentence than on its own
IN_SENTENCES = {"a": "ɐ", "an": "ɐn", "the": "ðə", "i": "ˌI"}

# the voices have learned other signs for these two
OTHER_SIGNS = str.maketrans({"ɾ": "T", "ʔ": "t"})

START = 1
END = 2
# those before it only mark something
FIRST_SIGN = 4
WIDTH = 128
# the first ones of its places aren't used
SKIPPED_PLACES = 2

# What the original says to these. None of them is in the list
SPELLED = {
    "Przemek": "pɹˈɛzmɛk",
    "Frigatey": "fɹˈɪɡəti",
    "Zsuzsanna": "zʊzˈɑnə",
}


class Speller:
    """Writes the small model, which is a BART with one layer on each side.

    It's asked again after each sign, and then only has to look from the last one. That
    makes it a lot simpler than usual, and it's fast enough with words.
    """

    def __init__(self, weights: Weights) -> None:
        self.weights = weights
        self.nodes: list[onnx.NodeProto] = []
        self.kept: dict[str, onnx.TensorProto] = {}

    def add(self, kind: str, *inputs: str, **attributes: Any) -> str:
        output = f"x{len(self.nodes)}"
        self.nodes.append(helper.make_node(kind, inputs, [output], **attributes))
        return output

    def keep(self, name: str, value: np.ndarray) -> str:
        self.kept.setdefault(name, numpy_helper.from_array(value, name))
        return name

    def read(self, name: str) -> str:
        return self.keep(name, self.weights.read(name).astype(np.float32))

    def project(self, x: str, name: str) -> str:
        weight = self.weights.read(f"{name}.weight").astype(np.float32).T
        product = self.add("MatMul", x, self.keep(f"{name}.weight", weight))
        return self.add("Add", product, self.read(f"{name}.bias"))

    def normalize(self, x: str, name: str) -> str:
        return self.add(
            "LayerNormalization",
            x,
            self.read(f"{name}.weight"),
            self.read(f"{name}.bias"),
            axis=-1,
            epsilon=1e-5,
        )

    def embed(self, signs: str, side: str) -> str:
        count = self.add(
            "Gather", self.add("Shape", signs), self.keep("second", np.array(1))
        )
        first = self.keep("zero", np.array(0))
        places = self.add("Range", first, count, self.keep("one", np.array(1)))
        name = f"model.{side}.embed_positions.weight"
        known = self.weights.read(name).astype(np.float32)[SKIPPED_PLACES:]
        x = self.add(
            "Add",
            self.add("Gather", self.read("model.shared.weight"), signs),
            self.add("Gather", self.keep(name, known), places),
        )
        return self.normalize(x, f"model.{side}.layernorm_embedding")

    def attend(self, x: str, others: str, name: str) -> str:
        """Let it look at others, and add what it has found."""
        keys = self.add(
            "Transpose", self.project(others, f"{name}.k_proj"), perm=[0, 2, 1]
        )
        scores = self.add(
            "Div",
            self.add("MatMul", self.project(x, f"{name}.q_proj"), keys),
            self.keep("scale", np.array(WIDTH**0.5, np.float32)),
        )
        seen = self.add(
            "MatMul",
            self.add("Softmax", scores, axis=-1),
            self.project(others, f"{name}.v_proj"),
        )
        sum_ = self.add("Add", x, self.project(seen, f"{name}.out_proj"))
        return self.normalize(sum_, f"{name}_layer_norm")

    def think(self, x: str, name: str) -> str:
        y = self.add("Gelu", self.project(x, f"{name}.fc1"))
        sum_ = self.add("Add", x, self.project(y, f"{name}.fc2"))
        return self.normalize(sum_, f"{name}.final_layer_norm")

    def build(self) -> onnx.ModelProto:
        layer = "model.encoder.layers.0"
        word = self.embed("letters", "encoder")
        word = self.think(self.attend(word, word, f"{layer}.self_attn"), layer)

        layer = "model.decoder.layers.0"
        said = self.embed("sounds", "decoder")
        last = self.add("Gather", said, self.keep("last", np.array([-1])), axis=1)
        last = self.attend(last, said, f"{layer}.self_attn")
        last = self.attend(last, word, f"{layer}.encoder_attn")
        last = self.think(last, layer)
        signs = self.weights.read("model.shared.weight").astype(np.float32).T
        scores = self.add("MatMul", last, self.keep("signs", signs))
        self.nodes.append(
            helper.make_node(
                "Add", [scores, self.read("final_logits_bias")], ["scores"]
            )
        )
        graph = helper.make_graph(
            self.nodes,
            "speller",
            [
                helper.make_tensor_value_info("letters", TensorProto.INT64, [1, "n"]),
                helper.make_tensor_value_info("sounds", TensorProto.INT64, [1, "m"]),
            ],
            [
                helper.make_tensor_value_info(
                    "scores", TensorProto.FLOAT, [1, 1, len(signs[0])]
                )
            ],
            list(self.kept.values()),
        )
        model = helper.make_model(
            graph, opset_imports=[helper.make_opsetid("", 20)], ir_version=9
        )
        onnx.checker.check_model(model)
        return model


def spell(
    session: onnxruntime.InferenceSession, word: str, letters: str, sounds: str
) -> str:
    """Guess how a word is spoken, the same way that devices do it."""
    numbers = [START, *(letters.index(letter) for letter in word), END]
    said = [START]

    while said[-1] != END and len(said) < 2 * len(numbers) + 5:
        [scores] = session.run(
            None, {"letters": np.array([numbers]), "sounds": np.array([said])}
        )
        said.append(int(scores[0, -1].argmax()))

    return "".join(sounds[number] for number in said if number >= FIRST_SIGN)


def check(voice: Path, style: np.ndarray, signs: dict[str, int]) -> None:
    """Make sure that the voice says something."""
    session = onnxruntime.InferenceSession(voice, providers=["CPUExecutionProvider"])
    said = "həlˈO, hˌW kæn I hˈɛlp ju?"
    numbers = [0, *(signs[sign] for sign in said), signs["…"], 0]
    samples, durations = session.run(
        None,
        {
            "input_ids": np.array([numbers]),
            "style": style[None, len(numbers) - 1],
            "speed": np.ones(1, np.float32),
        },
    )
    seconds = len(samples) / RATE
    loudness = 20 * np.log10(np.sqrt(np.mean(samples**2)))
    print(f"{seconds:.1f} s, {loudness:.0f} dB")

    if (
        not 0.8 < seconds < 4
        or not -40 < loudness < -8
        or len(durations) != len(numbers)
    ):
        raise ValueError("The voice doesn't say what it should")


def write_words(
    learned: Path, others: Path, target: Path, signs: dict[str, int]
) -> int:
    """Write down how words are spoken, one in each line.

    Single letters in capitals are for what has to be spelled out.

    Args:
        learned: The list that the voices have learned with
        others: The one for everything else
        target: The new list
        signs: What the voices know

    Returns:
        How many words that are
    """
    words: dict[str, str] = json.loads(others.read_text(encoding="utf-8"))
    better = {
        word: sounds["DEFAULT"] if isinstance(sounds, dict) else sounds
        for word, sounds in json.loads(learned.read_text(encoding="utf-8")).items()
    }
    # "us" is more common than "US"
    words |= {word.lower(): sounds for word, sounds in better.items()}
    words |= {word: sounds for word, sounds in better.items() if word == word.lower()}
    words |= {letter: better[letter] for letter in ascii_uppercase}
    words["A"] = "ˈA"
    words |= IN_SENTENCES
    lines = [
        f"{word} {sounds.translate(OTHER_SIGNS)}"
        for word, sounds in sorted(words.items())
        if re.fullmatch("[A-Z]|[a-z']+", word)
        and sounds
        and all(sign in signs for sign in sounds)
    ]
    target.write_text("\n".join(lines), encoding="utf-8")
    return len(lines)


def main() -> None:
    source, output = (Path(argument) for argument in sys.argv[1:])
    output.mkdir(parents=True, exist_ok=True)
    signs: dict[str, int] = json.loads((source / "vocab.json").read_text("utf-8"))
    shutil.copyfile(source / "voice.onnx", output / "voice.onnx")
    styles = np.load(source / "voices.npz", allow_pickle=False)

    for name in VOICES:
        style = styles[name]
        if style.shape != (LONGEST, STYLE) or style.dtype != np.float32:
            raise ValueError(f"The voice of {name} looks different: {style.shape}")
        check(output / "voice.onnx", style, signs)
        (output / f"voice_{name}.bin").write_bytes(style.astype("<f4").tobytes())

    count = write_words(
        source / "words.json",
        source / "more_words.json",
        output / "voice_words.txt",
        signs,
    )
    print(f"{count} words")
    speller = json.loads((source / "speller.json").read_text("utf-8"))
    letters = speller["grapheme_chars"]
    sounds = speller["phoneme_chars"].translate(OTHER_SIGNS)
    onnx.save(
        Speller(Weights(source / "speller.safetensors")).build(),
        output / "voice_speller.onnx",
    )
    session = onnxruntime.InferenceSession(
        output / "voice_speller.onnx", providers=["CPUExecutionProvider"]
    )

    for word, expected in SPELLED.items():
        spelled = spell(session, word, letters, sounds)
        print(f"{word}: {spelled}")

        if spelled != expected:
            raise ValueError(f"The original says {expected}")

    files = ["voice.onnx", "voice_speller.onnx", "voice_words.txt"]
    files += [f"voice_{name}.bin" for name in VOICES]
    content = hashlib.sha256()
    for file in files:
        content.update((output / file).read_bytes())
    manifest = {
        "id": content.hexdigest()[:12],
        "voice": "voice.onnx",
        "speller": "voice_speller.onnx",
        "words": "voice_words.txt",
        "size": sum((output / file).stat().st_size for file in files[:4]),
        "rate": RATE,
        "voices": [
            {"name": name, "kind": kind, "file": f"voice_{name}.bin"}
            for name, kind in VOICES.items()
        ],
        "signs": signs,
        # the numbers of the small model are places in these, the first four only mark something
        "letters": letters,
        "sounds": sounds,
    }
    (output / "voice.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
