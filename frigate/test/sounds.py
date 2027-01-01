"""Makes sounds for tests."""

from collections.abc import Sequence
from fractions import Fraction

import numpy as np

from frigate.sounds.rhythm import RATE

# when a beep starts within a cycle, how long each one takes, and how long the cycle is
SMOKE = ((0.0, 1.0, 2.0), 0.5, 4.0)
CO = ((0.0, 0.2, 0.4, 0.6), 0.1, 5.75)


def make_noise(seconds: float, level: float = 0.01, seed: int = 0) -> np.ndarray:
    """Make a steady noise, like wind or traffic."""
    noise = np.random.default_rng(seed).standard_normal(round(seconds * RATE))
    return (noise * level).astype(np.float32)


def make_tone(
    seconds: float,
    frequency: float,
    when: Sequence[tuple[float, float]] | None = None,
    level: float = 0.1,
) -> np.ndarray:
    """Make a tone.

    Args:
        seconds: How long the sound is
        frequency: Hz
        when: From when to when there's the tone, all the time if it isn't given
        level: How loud it is, up to 1
    """
    time = np.arange(round(seconds * RATE)) / RATE
    is_on = np.ones(len(time), bool) if when is None else np.zeros(len(time), bool)

    for start, end in when or ():
        is_on |= (time >= start) & (time < end)

    return (level * np.sin(2 * np.pi * frequency * time) * is_on).astype(np.float32)


def make_alarm(
    seconds: float,
    rhythm: tuple[tuple[float, ...], float, float] = SMOKE,
    start: float = 0.5,
    frequency: float = 3100,
    speed: float = 1,
    cycles: int | None = None,
    level: float = 0.1,
) -> np.ndarray:
    """Make the beeps of an alarm.

    Args:
        seconds: How long the sound is
        rhythm: The kind of alarm
        start: When the first beep starts
        frequency: Hz
        speed: How many times as fast it is as it has to be
        cycles: How often it repeats, until the end if it isn't given
        level: How loud it is, up to 1
    """
    beeps, length, cycle = rhythm
    count = cycles if cycles is not None else int(seconds * speed / cycle) + 1
    when = [
        (begin := start + (number * cycle + beep) / speed, begin + length / speed)
        for number in range(count)
        for beep in beeps
    ]
    return make_tone(seconds, frequency, when, level)


def write_recording(
    path: str,
    samples: np.ndarray | None,
    rate: int = RATE,
    layout: str = "mono",
    codec: str = "aac",
    is_fragmented: bool = False,
) -> None:
    """Write a recording with sound and a tiny video, like ffmpeg does.

    Args:
        path: Where to write it
        samples: The sound with 8,000 samples per second, None for a video without any
        rate: How many samples per second the recording gets
        layout: Mono or stereo
        codec: The kind of sound
        is_fragmented: Whether the index only tells about the first moments
    """
    import av

    flags = {"movflags": "frag_keyframe+empty_moov"} if is_fragmented else {}

    with av.open(path, "w", format="mp4", options=flags) as file:
        video = file.add_stream("libx264", rate=5)
        video.width, video.height, video.pix_fmt = 64, 48, "yuv420p"
        seconds = 2.0 if samples is None else len(samples) / RATE
        packets = []

        for number in range(round(seconds * 5)):
            picture = av.VideoFrame.from_ndarray(
                np.full((72, 64), number % 200, np.uint8), format="yuv420p"
            )
            picture.pts, picture.time_base = number, Fraction(1, 5)
            packets += video.encode(picture)

        packets += video.encode(None)

        if samples is not None:
            audio = file.add_stream(codec, rate=rate, layout=layout)
            # all channels are the same, as if they came from one microphone
            sound = av.AudioFrame.from_ndarray(
                np.repeat(samples, audio.channels)[None].astype(np.float32),
                format="flt",
                layout=layout,
            )
            sound.sample_rate, sound.pts = RATE, 0
            sound.time_base = Fraction(1, RATE)
            resampler = av.AudioResampler(
                audio.codec_context.format, layout, rate, audio.codec_context.frame_size
            )

            for part in [*resampler.resample(sound), *resampler.resample(None)]:
                packets += audio.encode(part)

            packets += audio.encode(None)

        for packet in sorted(packets, key=lambda p: p.dts * p.time_base):
            file.mux(packet)
