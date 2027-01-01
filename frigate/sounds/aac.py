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
        The samples of all channels together, from -1 to 1. What can't be decoded is
        left out

    Raises:
        av.FFmpegError: It isn't AAC
    """
    parts = []

    with av.open(io.BytesIO(data), "r", format="aac") as file:
        # several threads would only take longer for so little
        file.streams.audio[0].codec_context.thread_count = 1
        resampler = av.AudioResampler(format="flt", layout="mono", rate=rate)

        for packet in file.demux(audio=0):
            try:
                frames = packet.decode()
            except av.InvalidDataError:
                continue

            for frame in frames:
                parts += [part.to_ndarray()[0] for part in resampler.resample(frame)]

        parts += [part.to_ndarray()[0] for part in resampler.resample(None)]

    return np.concatenate(parts) if parts else np.empty(0, np.float32)
