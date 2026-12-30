"""Measures how loud the sound of a camera is, for somebody who wants to know whether
there is any."""

import asyncio
import json
import logging
import math
from collections.abc import AsyncIterator

import numpy as np

logger = logging.getLogger(__name__)

SAMPLES = 8000
# seconds: how much sound makes one value, and how long it goes on
STEP = 0.1
LENGTH = 10.0
# a camera may take a while until it sends a picture, and sound with it
PATIENCE = 20.0
# less can't be told apart from nothing
SILENCE = -91.0


async def measure(
    ffmpeg: str, source: str, length: float = LENGTH
) -> AsyncIterator[str]:
    """Listen for some seconds.

    Args:
        ffmpeg: Path of the program
        source: The address of a stream
        length: How many seconds of sound to listen to

    Yields:
        Lines of JSON. Each has a "level" in decibels, where 0 is as loud as possible.
        The last one has a "state": "done", "none" if there's no sound in this stream,
        or "unreachable"
    """
    process = await asyncio.create_subprocess_exec(
        ffmpeg,
        *("-nostdin", "-hide_banner", "-loglevel", "error"),
        *(("-rtsp_transport", "tcp") if source.startswith("rtsp") else ()),
        *("-i", source, "-vn", "-ac", "1", "-ar", str(SAMPLES)),
        *("-f", "s16le", "-t", str(length), "pipe:1"),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    assert process.stdout is not None and process.stderr is not None
    trouble = asyncio.create_task(process.stderr.read())
    size = int(SAMPLES * STEP) * 2
    count = 0

    try:
        async with asyncio.timeout(PATIENCE + length):
            while True:
                try:
                    part = await process.stdout.readexactly(size)
                except asyncio.IncompleteReadError:
                    break

                count += 1
                yield _line(level=level_of(part))

        if count:
            state = "done"
        else:
            # it can contain the password, so it's only looked at
            said = (await trouble).decode(errors="replace")
            has_video = "does not contain any stream" in said
            state = "none" if has_video else "unreachable"

        yield _line(state=state)
    except TimeoutError:
        yield _line(state="done" if count else "unreachable")
    finally:
        # also if whoever wanted to know has left
        if process.returncode is None:
            process.kill()

        trouble.cancel()
        await asyncio.shield(process.wait())


def level_of(sound: bytes) -> float:
    """Get how loud some sound is, in decibels below the loudest possible."""
    samples = np.frombuffer(sound, np.int16).astype(np.float32) / 32768
    # a constant value isn't sound, but some microphones add one
    power = float(np.var(samples))
    return round(max(SILENCE, 10 * math.log10(power)), 1) if power else SILENCE


def _line(**values: float | str) -> str:
    return json.dumps(values) + "\n"
