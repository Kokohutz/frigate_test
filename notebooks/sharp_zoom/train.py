"""Train the small network that draws an enlarged part of a camera's picture sharper.

It makes the brightness of a picture twice as large, which looks better than stretching
it. Viewing devices run it with WebGL, so it has to be tiny: all the numbers in between
fit in 8 bits, and there are fewer than 3,000 weights. It never sees colors, so it can't
change them.

It learns from photos that are moved like in front of a camera, made smaller, and
compressed like a camera does it for its stream. CREDITS.md lists those that the current
network has learned from. Each of them has a page to get it from.

Needs ffmpeg, and "pip install torch numpy opencv-python-headless".

Usage: train.py <folder with photos> [../../web/src/lib/sharp-zoom/network.ts]
"""

import base64
import json
import math
import random
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import torch
import torch.nn.functional as functional
from torch import nn

# the shaders in web/src/lib/sharp-zoom/shaders.ts take a multiple of four
CHANNELS = 8
LAYERS = 4

CLIPS = 1600
# of the original, the small picture has half of that
WIDTH = 640
HEIGHT = 352
FRAMES = 6
# a complete picture, and two that only have what has changed since
USED_FRAMES = (0, 2, 5)
# otherwise, a picture gets a little darker on its way to a video and back
EXACT = [
    "-sws_flags",
    "accurate_rnd+full_chroma_int+full_chroma_inp+bitexact",
]

STEPS = 25_000
RATE = 2e-3
BATCH = 24
# of the parts of the small pictures that it learns from
SIDE = 64
# how much it counts that edges look alike, and not only that the numbers are close
LIKENESS = 0.4
# pairs that it never learns from, to see how well it does
HELD_BACK = 90

# what stands for 1 in the file
ONE = 4096

LUMA = np.array([0.114, 0.587, 0.299], np.float32)


def view(photo: np.ndarray, x: float, y: float, zoom: float) -> np.ndarray:
    """What a camera sees of a photo.

    zoom: how many pixels of the photo become one
    """
    # twice as large at first, as the average of four pixels is better than one of them
    scale = 2 / zoom
    place = np.array([[scale, 0, WIDTH - x * scale], [0, scale, HEIGHT - y * scale]])
    large = cv2.warpAffine(
        photo,
        place,
        (WIDTH * 2, HEIGHT * 2),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REFLECT_101,
    )
    return cv2.resize(large, (WIDTH, HEIGHT), interpolation=cv2.INTER_AREA)


def film(photo: np.ndarray, rng: random.Random) -> np.ndarray:
    """Move over a photo like a camera that turns, or stand still."""
    height, width = photo.shape[:2]
    zoom = rng.uniform(1.25, min(width / WIDTH, height / HEIGHT, 3.2))
    half_width, half_height = WIDTH * zoom / 2, HEIGHT * zoom / 2
    x = rng.uniform(half_width, width - half_width)
    y = rng.uniform(half_height, height - half_height)
    # most of what a camera shows doesn't move
    speed = 0 if rng.random() < 0.5 else rng.uniform(0.5, 9) * zoom
    direction = rng.uniform(0, 2 * math.pi)

    if rng.random() < 0.5:
        photo = photo[:, ::-1]

    frames = [
        view(
            photo,
            np.clip(
                x + math.cos(direction) * speed * i, half_width, width - half_width
            ),
            np.clip(
                y + math.sin(direction) * speed * i, half_height, height - half_height
            ),
            zoom,
        )
        for i in range(FRAMES)
    ]
    light, contrast = rng.uniform(-25, 15), rng.uniform(0.7, 1.1)
    changed = (np.stack(frames).astype(np.float32) - 128) * contrast + 128 + light
    return np.clip(changed, 0, 255)


def shrink(frames: np.ndarray, rng: random.Random) -> np.ndarray:
    """What the lens, the sensor, and the software of a camera leave of a picture."""
    blur = rng.uniform(0, 0.9) if rng.random() < 0.7 else 0
    noise = rng.uniform(0, 5) if rng.random() < 0.6 else 0
    way = rng.choice(
        [cv2.INTER_AREA, cv2.INTER_AREA, cv2.INTER_LINEAR, cv2.INTER_CUBIC]
    )
    # many cameras sharpen by themselves
    is_sharpened = rng.random() < 0.3
    grain = np.random.default_rng(rng.randrange(2**32))
    small = []

    for frame in frames:
        if blur > 0.15:
            frame = cv2.GaussianBlur(frame, (0, 0), blur)

        frame = cv2.resize(frame, (WIDTH // 2, HEIGHT // 2), interpolation=way)
        frame = frame + grain.normal(0, noise, (*frame.shape[:2], 1))
        frame = frame + grain.normal(0, noise * 0.4, frame.shape)

        if is_sharpened:
            frame = frame + 0.5 * (frame - cv2.GaussianBlur(frame, (0, 0), 1))

        small.append(np.clip(frame + 0.5, 0, 255).astype(np.uint8))

    return np.stack(small)


def compress(frames: np.ndarray, rng: random.Random) -> np.ndarray:
    """Turn pictures into a video as cameras do it, and back."""
    quality = str(rng.randint(20, 36))

    if rng.random() < 0.25:
        options = f"log-level=error:pools=none:frame-threads=1:bframes=0:qp={quality}"
        encoder = ["libx265", "-x265-params", options]
    else:
        profile = rng.choice(["baseline", "main", "high"])
        encoder = ["libx264", "-profile:v", profile, "-bf", "0", "-qp", quality]

    raw = ["-f", "rawvideo", "-pix_fmt", "bgr24"]
    size = f"{WIDTH // 2}x{HEIGHT // 2}"
    ffmpeg = ["ffmpeg", "-v", "error", "-threads", "1"]
    video = subprocess.run(
        [*ffmpeg, *raw, "-s", size, "-r", "10", "-i", "-", *EXACT]
        + ["-pix_fmt", "yuv420p", "-c:v", *encoder, "-preset", "veryfast"]
        + ["-threads", "1", "-g", "50", "-f", "matroska", "-"],
        input=frames.tobytes(),
        stdout=subprocess.PIPE,
        check=True,
    ).stdout
    pictures = subprocess.run(
        [*ffmpeg, "-f", "matroska", "-i", "-", *EXACT, *raw, "-"],
        input=video,
        stdout=subprocess.PIPE,
        check=True,
    ).stdout
    return np.frombuffer(pictures, np.uint8).reshape(frames.shape)


def make_pairs(photos: list[Path]) -> tuple[np.ndarray, np.ndarray]:
    """The brightness of small pictures as they come from a camera, and of the originals."""

    def make(seed: int) -> list[tuple[np.ndarray, np.ndarray]]:
        rng = random.Random(seed)
        photo = cv2.imread(str(rng.choice(photos)), cv2.IMREAD_COLOR)

        if photo is None or min(photo.shape[1] / WIDTH, photo.shape[0] / HEIGHT) < 1.25:
            return []

        sharp = film(photo, rng)
        small = compress(shrink(sharp, rng), rng)
        return [
            (
                (small[i] @ LUMA + 0.5).astype(np.uint8),
                (sharp[i] @ LUMA + 0.5).astype(np.uint8),
            )
            for i in USED_FRAMES
        ]

    with ThreadPoolExecutor(4) as pool:
        pairs = [pair for made in pool.map(make, range(CLIPS)) for pair in made]

    return np.stack([small for small, _ in pairs]), np.stack([s for _, s in pairs])


class Rounded(torch.autograd.Function):
    """What a texture with 8 bits per number keeps of something between 0 and 1."""

    @staticmethod
    def forward(_: Any, values: torch.Tensor) -> torch.Tensor:
        return torch.round(values * 255) / 255

    @staticmethod
    def backward(_: Any, slope: torch.Tensor) -> torch.Tensor:
        return slope


def keep(values: torch.Tensor) -> torch.Tensor:
    kept = values.clamp(0, 1)

    if values.requires_grad:
        # a channel that is always at the limit couldn't learn anything anymore
        is_outside = (values < 0) | (values > 1)
        kept = kept + 0.02 * (values - values.detach()) * is_outside

    return Rounded.apply(kept)


class Enlarger(nn.Module):
    """The same as the programs in web/src/lib/sharp-zoom/shaders.ts."""

    def __init__(self) -> None:
        super().__init__()

        def layer(inputs: int, outputs: int) -> nn.Conv2d:
            return nn.Conv2d(inputs, outputs, 3, padding=1, padding_mode="replicate")

        self.first = layer(1, CHANNELS)
        self.middle = nn.ModuleList(layer(CHANNELS, CHANNELS) for _ in range(LAYERS))
        self.last = layer(CHANNELS, 4)

        # at first, one channel has the picture itself, and the others the differences
        # between neighbors. All other layers pass on what they get
        nn.init.normal_(self.first.weight, 0, 0.35)
        nn.init.constant_(self.first.bias, 0.5)
        nn.init.zeros_(self.last.weight)
        nn.init.zeros_(self.last.bias)

        with torch.no_grad():
            self.first.weight -= self.first.weight.mean((1, 2, 3), keepdim=True)
            self.first.weight[0] = 0
            self.first.weight[0, 0, 1, 1] = 1
            self.first.bias[0] = 0

            for layer_ in self.middle:
                nn.init.dirac_(layer_.weight)
                nn.init.zeros_(layer_.bias)
                layer_.weight += torch.randn_like(layer_.weight) * 0.02

    def forward(self, brightness: torch.Tensor) -> torch.Tensor:
        features = keep(self.first(brightness))

        for layer in self.middle:
            features = keep(layer(features))

        # it only has to know what's different from the simple way
        change = functional.pixel_shuffle(self.last(features), 2)
        return stretch(brightness) + change


def stretch(brightness: torch.Tensor) -> torch.Tensor:
    return functional.interpolate(
        brightness, scale_factor=2, mode="bilinear", align_corners=False
    )


def difference(one: torch.Tensor, other: torch.Tensor) -> torch.Tensor:
    """From 0 to 1, by how much edges look different (1 - SSIM)."""

    def average(values: torch.Tensor) -> torch.Tensor:
        return functional.avg_pool2d(values, 7, 1)

    mean_one, mean_other = average(one), average(other)
    spread_one = average(one * one) - mean_one**2
    spread_other = average(other * other) - mean_other**2
    common = average(one * other) - mean_one * mean_other
    likeness = ((2 * mean_one * mean_other + 1e-4) * (2 * common + 9e-4)) / (
        (mean_one**2 + mean_other**2 + 1e-4) * (spread_one + spread_other + 9e-4)
    )
    return 1 - likeness.mean()


def take_part(
    small: np.ndarray, sharp: np.ndarray, rng: np.random.Generator
) -> tuple[np.ndarray, np.ndarray]:
    """A random part of a pair, rather one where there's something to see."""
    places = []

    for _ in range(3):
        y, x = (rng.integers(0, side - SIDE + 1) for side in small.shape)
        part = sharp[2 * y : 2 * (y + SIDE), 2 * x : 2 * (x + SIDE)]
        places.append((part[::4, ::4].std(), y, x, part))

    _, y, x, after = max(places, key=lambda place: place[0])
    before = small[y : y + SIDE, x : x + SIDE]
    turns, is_mirrored = rng.integers(0, 4), rng.integers(0, 2)
    before, after = np.rot90(before, turns), np.rot90(after, turns)
    return (before.T, after.T) if is_mirrored else (before, after)


def as_tensor(pictures: np.ndarray) -> torch.Tensor:
    return torch.from_numpy(pictures.copy())[:, None].float() / 255


def train(small: np.ndarray, sharp: np.ndarray) -> Enlarger:
    torch.manual_seed(0)
    rng = np.random.default_rng(0)
    network = Enlarger()
    # the average of the last steps is better than any of them
    average = {key: value.clone() for key, value in network.state_dict().items()}
    optimizer = torch.optim.Adam(network.parameters(), RATE, betas=(0.9, 0.99))
    before, after = as_tensor(small[-HELD_BACK:]), as_tensor(sharp[-HELD_BACK:])

    def rate(enlarged: torch.Tensor) -> float:
        errors = ((enlarged.clamp(0, 1) - after) ** 2).mean((1, 2, 3))
        return float(-10 * torch.log10(errors).mean())

    print(f"{len(small)} pairs. Stretching: {rate(stretch(before)):.2f} dB")

    for step in range(1, STEPS + 1):
        for group in optimizer.param_groups:
            group["lr"] = RATE * (0.51 + 0.5 * math.cos(math.pi * step / STEPS))

        parts = [
            take_part(small[i], sharp[i], rng)
            for i in rng.integers(0, len(small) - HELD_BACK, BATCH)
        ]
        goal = as_tensor(np.stack([part for _, part in parts]))[..., 8:-8, 8:-8]
        enlarged = network(as_tensor(np.stack([part for part, _ in parts])))
        enlarged = enlarged[..., 8:-8, 8:-8]
        loss = torch.sqrt((enlarged - goal) ** 2 + 1e-6).mean()
        loss = loss + LIKENESS * difference(enlarged, goal)
        optimizer.zero_grad()
        loss.backward()
        optimizer.step()

        for key, value in network.state_dict().items():
            average[key].lerp_(value, 1 - min(0.999, step / (step + 20)))

        if step % 1000 == 0:
            with torch.no_grad():
                print(f"Step {step}: {rate(network(before)):.2f} dB", flush=True)

    network.load_state_dict(average)

    with torch.no_grad():
        print(f"Finished: {rate(network(before)):.2f} dB")

    return network


def numbers_of(layer: nn.Conv2d) -> np.ndarray:
    """In the order in which the shaders read them."""
    weight, bias = layer.weight.detach().numpy(), layer.bias.detach().numpy()
    outputs, inputs = weight.shape[:2]
    neighbors = weight.reshape(outputs, inputs, 9)

    if inputs == 1:
        return np.concatenate([neighbors[:, 0].T.ravel(), bias])

    # a texture has four numbers per pixel, so they take four times four weights at once
    blocks = [
        neighbors[out : out + 4, texture : texture + 4, neighbor].T.ravel()
        for texture in range(0, inputs, 4)
        for neighbor in range(9)
        for out in range(0, outputs, 4)
    ]
    return np.concatenate([*blocks, bias])


def write(network: Enlarger, path: Path) -> None:
    layers = [
        np.round(numbers_of(layer) * ONE)
        for layer in (network.first, *network.middle, network.last)
    ]
    numbers = np.concatenate(layers)

    if abs(numbers).max() > 32767:
        raise ValueError("The weights are too large for 16 bits")

    text = base64.b64encode(numbers.astype("<i2").tobytes()).decode()
    path.write_text(f"""/**
 * A network that makes the brightness of a picture twice as large. It has learned from
 * photos how edges look before a camera shrinks and compresses them. Where those come
 * from is in notebooks/sharp_zoom/CREDITS.md, and train.py there makes this file.
 */
import {{ Network }} from "./enlarger";

const CHANNELS = {CHANNELS};
/** How many numbers each layer has. */
const SIZES = {json.dumps([len(layer) for layer in layers])};
/** What stands for 1. */
const ONE = {ONE};
const NUMBERS =
  "{text}";

function read(): Network {{
  const bytes = Uint8Array.from(atob(NUMBERS), (char) => char.charCodeAt(0));
  const numbers = Float32Array.from(
    new Int16Array(bytes.buffer),
    (number) => number / ONE,
  );
  let start = 0;
  const layers = SIZES.map((size) => numbers.slice(start, (start += size)));
  return {{ channels: CHANNELS, layers }};
}}

export const NETWORK = read();
""")


def main() -> None:
    if len(sys.argv) not in (2, 3):
        raise SystemExit(__doc__)

    photos = sorted(Path(sys.argv[1]).glob("*.jpg"))
    web = Path(__file__).parents[2] / "web"
    default = web / "src/lib/sharp-zoom/network.ts"
    path = Path(sys.argv[2]) if len(sys.argv) == 3 else default
    write(train(*make_pairs(photos)), path)


if __name__ == "__main__":
    main()
