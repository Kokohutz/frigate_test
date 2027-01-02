"""Prepare the models that read the license plates of vehicles.

Two of them work together, on viewing devices and at Modal, but never on the server:

- "finder" finds the plate in a picture of a vehicle. It's license-plate-detector-small
  (https://huggingface.co/tinylens/license-plate-detector-small, Apache License 2.0), as
  export_plate_finder.py has exported it. The picture gets stretched to a square, with
  values from 0 to 1, the red ones first
- "reader" tells for each of ten places on a plate how likely each character is. It's
  cct-s-v2-global of fast-plate-ocr (https://github.com/ankandrew/fast-plate-ocr, MIT
  License). The plate gets stretched as well, with values up to 255, color by color

Everybody who uses them has to download them, so this makes them smaller: each weight
takes up a single byte. Runtimes calculate the original weights when they load a model.

frigate/plates/reading.py finds out what several pictures say together,
web/src/lib/plate-recognition has the other side of this, and frigate/modal_gpu/plates.py.

Usage: build_plate_models.py <finder.onnx> <reader.onnx> <directory>
"""

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
import onnx
import onnxruntime
from build_people_models import read_weights, store_in_bytes
from onnx import numpy_helper
from PIL import Image, ImageDraw, ImageFont

# What the reader says can only be compared with what the same one has said before. So
# this has to change together with what it means, but not with every new file
KIND = "cct-s-v2-1"

FINDER_SIDE = 384
READER_WIDTH = 128
READER_HEIGHT = 64
# what the reader sees around a plate, as a share of its size. Without that, it takes the
# edge of the plate for a part of the characters
MARGIN = 0.1
CHARACTERS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ_"
PLACES = 10

# what's on the plate that gets drawn to check them
TEXT = "ABC1234"
# The finder has only learned from photos, so it isn't sure about a drawing. But no other
# place may look more like a plate
MIN_SCORE = 0.05
MIN_OVERLAP = 0.7
MIN_SURE = 0.8


def make_smaller(model: onnx.ModelProto) -> onnx.ModelProto:
    """Store the weights in single bytes."""
    nodes, stored = store_in_bytes(read_weights(model))
    graph = model.graph
    steps = [*nodes, *graph.node]
    del graph.initializer[:], graph.node[:]
    graph.node.extend(steps)
    graph.initializer.extend(
        numpy_helper.from_array(value, name) for name, value in stored.items()
    )
    onnx.checker.check_model(model)
    return model


def draw_vehicle() -> tuple[Image.Image, tuple[int, int, int, int]]:
    """Draw the back of a car.

    Returns:
        The picture, and where the plate is in it
    """
    picture = Image.new("RGB", (600, 480), (120, 125, 130))
    draw = ImageDraw.Draw(picture)
    draw.rectangle((0, 380, 600, 480), fill=(70, 70, 72))
    draw.rounded_rectangle((60, 150, 540, 400), 40, fill=(40, 60, 120))
    draw.polygon([(120, 160), (170, 50), (430, 50), (480, 160)], fill=(30, 45, 95))
    draw.polygon([(145, 150), (185, 65), (415, 65), (455, 150)], fill=(25, 30, 38))

    for x in (75, 455):
        draw.rounded_rectangle((x, 190, x + 70, 235), 10, fill=(170, 20, 25))

    for x in (90, 430):
        draw.ellipse((x, 360, x + 80, 440), fill=(15, 15, 15))

    place = (205, 262, 395, 308)
    draw.rounded_rectangle(
        place, 5, fill=(240, 240, 235), outline=(20, 20, 20), width=2
    )
    font = ImageFont.load_default(40)
    draw.text((300, 285), TEXT, (20, 20, 25), font, anchor="mm", stroke_width=1)
    return picture, place


def get_overlap(a: Any, b: Any) -> float:
    """Tell how much two boxes have in common, from 0 to 1."""
    width = min(a[2], b[2]) - max(a[0], b[0])
    height = min(a[3], b[3]) - max(a[1], b[1])
    common = max(0, width) * max(0, height)
    sizes = [(box[2] - box[0]) * (box[3] - box[1]) for box in (a, b)]
    return float(common / (sum(sizes) - common))


def check(finder: Path, reader: Path) -> None:
    """Make sure that both can do what they are for."""
    picture, place = draw_vehicle()
    find, read = (
        onnxruntime.InferenceSession(path, providers=["CPUExecutionProvider"])
        for path in (finder, reader)
    )

    small = picture.resize((FINDER_SIDE, FINDER_SIDE), Image.Resampling.BILINEAR)
    pixels = np.asarray(small, np.float32).transpose(2, 0, 1)[None] / 255
    scores, boxes = find.run(["scores", "boxes"], {"pixel_values": pixels})
    best = int(scores[0, :, 0].argmax())
    x, y, width, height = boxes[0, best]
    found = np.array([x - width / 2, y - height / 2, x + width / 2, y + height / 2])
    margin = np.array([width, height]) * MARGIN
    around = found + [*-margin, *margin]
    found, around = (
        place * [*picture.size, *picture.size] for place in (found, around)
    )
    score, overlap = float(scores[0, best, 0]), get_overlap(found, place)
    print(f"finder: {score:.2f} sure, {overlap:.2f} of the place")

    if score < MIN_SCORE or overlap < MIN_OVERLAP:
        raise ValueError(f"The plate isn't at {found}")

    cut = picture.crop(tuple(around.round().astype(int)))
    cut = cut.resize((READER_WIDTH, READER_HEIGHT), Image.Resampling.BILINEAR)
    [shares] = read.run(["plate"], {"input": np.asarray(cut)[None]})

    if shares.shape != (1, PLACES, len(CHARACTERS)):
        raise ValueError(f"The reader gives other answers: {shares.shape}")

    text = "".join(CHARACTERS[i] for i in shares[0].argmax(1))
    print(f"reader: {text}, {shares[0].max(1).min():.2f} sure")

    if text.rstrip("_") != TEXT or shares[0].max(1).min() < MIN_SURE:
        raise ValueError(f"The reader takes {TEXT} for {text}")


def main() -> None:
    finder, reader, output = (Path(argument) for argument in sys.argv[1:])
    output.mkdir(parents=True, exist_ok=True)
    targets = output / "plates_finder.onnx", output / "plates_reader.onnx"

    for source, target in zip((finder, reader), targets):
        onnx.save(make_smaller(onnx.load(source)), target)

    check(*targets)
    sizes = {
        "finder": {"width": FINDER_SIDE, "height": FINDER_SIDE},
        "reader": {"width": READER_WIDTH, "height": READER_HEIGHT, "margin": MARGIN},
    }
    content = [target.read_bytes() for target in targets]
    manifest = {
        "id": hashlib.sha256(b"".join(content)).hexdigest()[:12],
        "kind": KIND,
        "characters": CHARACTERS,
        "places": PLACES,
        **{
            part: {"file": target.name, "size": len(data), **size}
            for target, data, (part, size) in zip(targets, content, sizes.items())
        },
    }
    (output / "plates.json").write_text(json.dumps(manifest, indent=1))


if __name__ == "__main__":
    main()
