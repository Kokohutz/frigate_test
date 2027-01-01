"""Turns AAC into samples."""

import io

import av
import numpy as np


def decode(data: bytes, rate: int) -> np.ndarray:
    """Decode sound.

    Args:
        data: AAC frames, each with its header
        rate: How many samples per second to return

    Returns:
        The mean of all channels, from -1 to 1, which is also what web pages listen to.
        What can't be decoded is left out

    Raises:
        av.FFmpegError: It isn't AAC
    """
    parts = []

    with av.open(io.BytesIO(data), "r", format="aac") as file:
        # several threads would only take longer for so little
        file.streams.audio[0].codec_context.thread_count = 1
        # it could mix the channels as well, but that makes two of them louder than one
        resampler = av.AudioResampler(format="fltp", rate=rate)

        for packet in file.demux(audio=0):
            try:
                frames = packet.decode()
            except av.InvalidDataError:
                continue

            for frame in frames:
                parts += [part.to_ndarray() for part in resampler.resample(frame)]

        parts += [part.to_ndarray() for part in resampler.resample(None)]

    if not parts:
        return np.empty(0, np.float32)

    return np.asarray(np.concatenate(parts, axis=1).mean(axis=0))
