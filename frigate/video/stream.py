"""Decodes a camera's detect stream within Frigate.

Usually ffmpeg does this and hands over finished pictures, which leaves no choice
about what gets decoded. Here ffmpeg only passes on what the camera sends. That
allows a camera to rest, see frigate.camera.resting, and pictures get to detection
as soon as they come in, since nothing holds them back to even out their rate.
"""

import logging
import subprocess as sp
import threading
import time
from collections import deque
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from multiprocessing.synchronize import Event as MpEvent
from typing import Any

import numpy as np

from frigate.camera.handover import Handover
from frigate.camera.resting import (
    COVERED_REST_AFTER,
    FOLLOWED_BEFORE,
    REST_AFTER,
    WATCHED_FOR,
    PicturePicker,
    RestLog,
    RestNotes,
    Rhythm,
    SizeAlarm,
    late_after,
    look_limit,
)
from frigate.config import CameraConfig
from frigate.util.builtin import EventsPerSecond
from frigate.util.image import FrameManager

try:
    import av
    from av.video.reformatter import ColorRange, Interpolation, VideoReformatter
except ImportError:
    av = None

logger = logging.getLogger(__name__)

# what ffmpeg can pass on in a way that its pictures can be decoded from
CODECS = {"h264", "hevc", "mjpeg", "mpeg4", "vp8", "vp9", "av1", "libdav1d"}
# more pixels per second than this take two threads to decode
MAX_PIXEL_RATE = 100_000_000
# seconds without a picture until a stream counts as one that can't be decoded
GIVE_UP_AFTER = 20.0
# how many times in a row a complete picture may turn out not to be one
MAX_FAILED_LOOKS = 3

# seconds that decoding or detection may fall behind before pictures are left out,
# and to which they have to catch up again
MAX_LAG = 3.0
MIN_LAG = 0.5
# seconds after a rest in which detection gets to catch up, before any picture is left
# out that came in since then
CATCH_UP_TIME = 2.0
# seconds that detection gets to make room for a picture that it's asked about, and
# to say something about it
ROOM_TIME = 0.25
ANSWER_TIME = 5.0

# the clock of a stream jumps when it is off by more seconds than this all at once
CLOCK_JUMP = 30.0
# seconds between two updates of the statistics
REPORT_INTERVAL = 1.0


def can_decode() -> bool:
    """Whether the libraries for decoding within Frigate are there."""
    return av is not None


@dataclass(slots=True, eq=False)
class Packet:
    """A picture the way the camera sent it."""

    data: Any
    # when it came in, and its time in the stream
    arrived: float
    time: float
    # whether it can be decoded without any other
    complete: bool
    # whether it's one of those that detection would get at its frame rate
    due: bool = False


class PacketReader(threading.Thread):
    """Reads compressed pictures from ffmpeg as they come in.

    The same ffmpeg process may write the camera's recordings, so it must never
    have to wait. That's why this does nothing but read, until ffmpeg ends.
    """

    def __init__(self, process: sp.Popen[Any], name: str) -> None:
        super().__init__(name=f"reader:{name}", daemon=True)
        self.process = process
        self.packets: deque[Packet] = deque()
        self.arrival = threading.Condition()
        self.ended = False
        # whether ffmpeg sends something else than was expected
        self.is_unreadable = False
        self.codec = ""
        self.header: bytes | None = None

    def run(self) -> None:
        output = self.process.stdout
        assert output is not None

        try:
            # packets shouldn't be held back to find out more about the stream
            with av.open(
                f"pipe:{output.fileno()}",
                format="nut",
                options={"probesize": "32", "analyzeduration": "0"},
            ) as container:
                stream = container.streams.video[0]
                self.codec = stream.codec_context.name
                self.header = stream.codec_context.extradata

                for packet in container.demux(stream):
                    if packet.size:
                        self._add(packet)
        except Exception as e:
            logger.debug(f"{self.name}: {e}")
            # there is nothing more to come if it just ended
            self.is_unreadable = bool(output.read(65536))

        with self.arrival:
            self.ended = True
            self.arrival.notify()

        while output.read(65536):
            pass

        output.close()

    def _add(self, packet: Any) -> None:
        now = time.time()
        stamp = packet.dts if packet.pts is None else packet.pts
        in_stream = now if stamp is None else float(stamp * packet.time_base)

        with self.arrival:
            self.packets.append(Packet(packet, now, in_stream, packet.is_keyframe))
            self.arrival.notify()

    def get(self, timeout: float) -> Packet | None:
        """The next compressed picture, None if there isn't one in time."""
        with self.arrival:
            if not self.packets and not self.ended:
                self.arrival.wait(timeout)

            return self.packets.popleft() if self.packets else None

    @property
    def is_done(self) -> bool:
        """Whether there won't be any more."""
        return self.ended and not self.packets


class Decoder:
    """Decodes compressed pictures and brings them to the size for detection."""

    def __init__(
        self, codec: str, header: bytes | None, shape: tuple[int, int]
    ) -> None:
        """Set up the decoder.

        Args:
            codec: Name of the stream's codec
            header: What the stream says about its codec beforehand
            shape: Height and width that detection needs
        """
        self.codec = codec
        self.header = header
        self.height, self.width = shape
        self.threads = 1
        self.reformatter = VideoReformatter()
        self._open()

    def _open(self) -> None:
        self.context = av.CodecContext.create(self.codec, "r")
        self.context.extradata = self.header
        self.context.thread_count = self.threads
        self.context.thread_type = "AUTO" if self.threads > 1 else "SLICE"

    def use_threads(self, threads: int) -> None:
        """Decode with this many threads, starting with a complete picture."""
        if threads != self.threads:
            self.threads = threads
            self._open()

    @property
    def size(self) -> tuple[int, int]:
        """Width and height of the camera's pictures, 0 before the first one."""
        return self.context.width or 0, self.context.height or 0

    def decode(self, packet: Packet) -> list[Any]:
        """The pictures that are finished with this one, none if it's damaged."""
        try:
            return self.context.decode(packet.data)
        except av.FFmpegError as e:
            logger.debug(f"Skipped a damaged picture: {e}")
            return []

    def decode_alone(self, packet: Packet) -> list[Any]:
        """Decode a complete picture for itself, not as part of the stream."""
        self.start_over()
        pictures = self.decode(packet)

        # it may be held back for others that could come before it
        with suppress(av.FFmpegError):
            pictures += self.context.decode(None)

        self.start_over()
        return pictures

    def start_over(self) -> None:
        """Forget the pictures so far, the next one has to be complete."""
        self.context.flush_buffers()

    def write(self, picture: Any, target: np.ndarray) -> None:
        """Write a picture into an I420 buffer, in the size for detection."""
        full_range = picture.color_range == ColorRange.JPEG
        picture = self.reformatter.reformat(
            picture,
            self.width,
            self.height,
            "yuv420p",
            interpolation=Interpolation.BICUBIC,
            src_color_range=ColorRange.JPEG if full_range else ColorRange.MPEG,
            dst_color_range=ColorRange.MPEG,
            threads=1,
        )
        start = 0

        for plane, shrink in zip(picture.planes, (1, 2, 2)):
            height, width = self.height // shrink, self.width // shrink
            end = start + height * width
            rows = np.frombuffer(plane, np.uint8).reshape(-1, plane.line_size)
            target[start:end].reshape(height, width)[:] = rows[:height, :width]
            start = end


class StreamCapture:
    """Gets pictures from a compressed stream to detection, and rests in between."""

    def __init__(
        self,
        process: sp.Popen[Any],
        config: CameraConfig,
        shm_frame_count: int,
        frame_index: int,
        frame_manager: FrameManager,
        frame_queue: Any,
        fps: Any,
        skipped_fps: Any,
        current_frame: Any,
        stop_event: MpEvent,
        notes: RestNotes,
        on_clock_jump: Callable[[float], None],
        has_chip: bool = False,
    ) -> None:
        """Set up the capture.

        Args:
            process: The ffmpeg process that passes on the stream
            config: The camera's config, in which its CPU saver may change
            shm_frame_count: How many pictures fit into the camera's shared memory
            frame_index: The first place in there to use
            frame_manager: Gives access to the shared memory
            frame_queue: Takes the names and times of pictures to detection
            fps: Shared value for how many pictures detection could have per second
            skipped_fps: Shared value for how many of them were left out
            current_frame: Shared value for when the last picture came in
            stop_event: Set when the camera is to stop
            notes: The camera's notes about resting
            on_clock_jump: Called with the seconds by which the stream's clock jumped
            has_chip: Whether a graphics chip can take over a stream that is too much
        """
        assert config.name is not None
        self.name = config.name
        self.config = config
        self.shape = config.frame_shape
        self.frame_time = 1 / config.detect.fps
        self.frame_manager = frame_manager
        self.frame_times: Any = frame_manager.frame_times(self.name)
        self.handover = Handover(
            self.name,
            frame_queue,
            config.detect.fps,
            shm_frame_count,
            frame_index,
            notes,
        )
        self.fps = fps
        self.skipped_fps = skipped_fps
        self.current_frame = current_frame
        self.stop_event = stop_event
        self.notes = notes
        self.on_clock_jump = on_clock_jump

        self.reader = PacketReader(process, self.name)
        self.decoder: Decoder | None = None
        # whether the stream has to be decoded elsewhere, and whether that's because it
        # takes too much CPU for what a graphics chip can do
        self.gave_up = False
        self.is_too_much = False
        self.has_chip = has_chip
        self.last_packet: Packet | None = None
        self.decoded_at = 0.0

        self.picker = PicturePicker(config.detect.fps)
        # counts what detection would get if the camera never rested
        self.counter = PicturePicker(config.detect.fps)
        self.rate = EventsPerSecond()
        self.skipped = EventsPerSecond()
        self.packet_rate = EventsPerSecond()
        self.rhythm = Rhythm()
        self.alarm = SizeAlarm()
        self.log = RestLog()

        # while the camera rests: compressed pictures from the last one on that
        # detection went through, the one that it has yet to say something about, and
        # the last complete one after that
        self.kept: list[Packet] | None = None
        self.asked: Packet | None = None
        self.next_look: Packet | None = None
        self.failed_looks = 0
        self.awake_since = time.time()
        # time of the last look that showed nothing new before the camera woke up
        self.calm_until = 0.0

        # while the camera is awake: whether decoding follows on from a complete
        # picture, and when it was last on time
        self.is_synced = False
        self.on_time_at = time.time()
        # how many pictures detection got instead of others that it should have got
        self.spares = 0
        # compressed pictures by their time stamp until they come out decoded
        self.sent: dict[int | None, Packet] = {}
        # time of the last picture that detection went through or will
        self.last_time = 0.0

        self.reported_at = time.monotonic()
        self.cpu_time = time.process_time()

    def run(self) -> None:
        """Work until the stream ends, the camera stops, or decoding doesn't work."""
        self.rate.start()
        self.skipped.start()
        self.packet_rate.start()
        self.reader.start()
        # the watchdog counts from here on how long it takes until something comes in
        self.current_frame.value = time.time()

        try:
            self.notes.decodes = 1

            while (
                not self.stop_event.is_set()
                and self.config.enabled
                and not self.gave_up
            ):
                packet = self.reader.get(0.2)

                if packet is not None:
                    self._take(packet)
                elif self.reader.is_done and self.reader.is_unreadable:
                    self._give_up("it is unreadable")
                elif self.reader.is_done:
                    logger.error(
                        f"{self.name}: ffmpeg process is not running. exiting capture thread..."
                    )
                    break
                elif self.kept is not None:
                    self._check_rest(self.kept, time.time())

                self._report()
        except Exception:
            # whatever it is, ffmpeg gets by without this
            if not self.stop_event.is_set():
                logger.exception(f"{self.name}: Decoding failed, leaving it to ffmpeg")
                self.gave_up = True
        finally:
            self.notes.resting = 0
            self.notes.decodes = 0

    def _take(self, packet: Packet) -> None:
        """Take in a compressed picture, to decode it or to keep it for later."""
        self.current_frame.value = packet.arrived
        self.packet_rate.update()
        self._check_clock(packet)

        if self.counter.pick(packet.arrived):
            packet.due = True
            self.rate.update()

        if packet.complete:
            self.rhythm.add(packet.arrived)
        elif self.kept is not None and self._is_followed(self.kept):
            # that says nothing about how much is usual
            self.alarm.restart()
        elif self.kept is not None or self.alarm.peak:
            self.alarm.add(packet.arrived, packet.data.size)

        self.notes.is_alarmed = bool(self.alarm.peak)

        if self.decoder is None:
            if self.reader.codec not in CODECS:
                self._give_up(f"it is {self.reader.codec or 'of an unknown kind'}")
                return

            self.decoder = Decoder(self.reader.codec, self.reader.header, self.shape)
            self.decoded_at = packet.arrived

        if self.kept is not None:
            self._keep(self.kept, packet)
        elif packet.complete and self._may_rest(packet.arrived):
            self._rest(packet)
        else:
            self._decode(self.decoder, packet)

    def _check_clock(self, packet: Packet) -> None:
        last, self.last_packet = self.last_packet, packet

        if last is not None:
            jump = packet.time - last.time - (packet.arrived - last.arrived)

            if abs(jump) > CLOCK_JUMP:
                self.on_clock_jump(jump)

    def _give_up(self, reason: str) -> None:
        logger.warning(
            f"{self.name}: Leaving it to ffmpeg to decode the stream, because {reason}"
        )
        self.gave_up = True

    # Resting

    @property
    def _limit(self) -> float:
        """Seconds that may pass between two looks right now, 0 if it may not rest."""
        return look_limit(self.config, self.notes, self.rhythm.interval)

    def _is_followed(self, kept: list[Packet]) -> bool:
        """Whether something moves, but a device follows it for the camera."""
        since = kept[0].arrived - FOLLOWED_BEFORE
        return self.notes.is_covered and self.notes.followed_at >= since

    def _may_rest(self, now: float) -> bool:
        """Whether nothing has been going on, and nobody needs every picture."""
        limit = self._limit
        notes = self.notes
        # what detection saw last may be older if it's short of time
        seen_for = MAX_LAG if self.handover.is_short else max(1.0, 3 * self.frame_time)
        return (
            limit > 0
            and self.rhythm.keeps_up(limit)
            and self.failed_looks < MAX_FAILED_LOOKS
            and now - notes.watched_at > WATCHED_FOR
            and now - max(notes.busy_at, notes.news_at, self.awake_since)
            > (COVERED_REST_AFTER if notes.is_covered else REST_AFTER)
            # detection has to have seen that nothing is going on
            and now - notes.seen_at < seen_for
        )

    def _rest(self, packet: Packet) -> None:
        """Begin to rest with a complete picture."""
        if max(self.notes.busy_at, self.notes.moving_at) <= self.calm_until:
            # if it was the alarm that woke the camera, there was nothing behind it
            self.alarm.dismiss()

        self.alarm.restart()
        self.kept = [packet]
        self.notes.resting = 1
        self._look(packet)

    def _keep(self, kept: list[Packet], packet: Packet) -> None:
        """Keep a compressed picture for later, and look at it if it's time to."""
        kept.append(packet)

        if packet.complete:
            self.next_look = packet

        self._check_rest(kept, packet.arrived)

    def _is_time(self, elapsed: float) -> bool:
        """Whether to look at a complete picture, or if the next one will do."""
        interval = self.rhythm.interval or 0.0
        return elapsed + interval > self._limit + 0.05

    def _look(self, packet: Packet) -> None:
        """Ask detection whether there's anything new in a complete picture."""
        assert self.decoder is not None
        pictures = self.decoder.decode_alone(packet)

        if not pictures:
            self.failed_looks += 1
            self._wake()
            return

        self.failed_looks = 0
        self.next_look = None
        self.decoded_at = packet.arrived
        frame_time = self._time_for(packet)
        self.notes.looked_at = frame_time

        if self._hand_on(pictures[-1], frame_time, ROOM_TIME):
            self.asked = packet

    def _check_rest(self, kept: list[Packet], now: float) -> None:
        """Hear what detection says about the last look, and wake up or look again."""
        notes = self.notes

        if self.asked is not None:
            if notes.news_at == notes.looked_at:
                self._wake()
                return

            is_answered = notes.seen_at == notes.looked_at

            if not is_answered and now - self.asked.arrived < ANSWER_TIME:
                return

            # nobody will need what came before it, since there's nothing new
            notes.left_out += self.asked.arrived - kept[0].arrived
            del kept[: kept.index(self.asked)]
            self.picker.continue_after(self.asked.time)
            self.last_time = notes.looked_at
            self.asked = None

            if not is_answered:
                # detection is too busy to say so, and goes through it like any other
                self._wake()
                return

        limit = self._limit

        if (
            limit <= 0
            or now - notes.watched_at <= WATCHED_FOR
            or notes.busy_at >= kept[0].arrived
            or (self.alarm.peak and not self._is_followed(kept))
            # it may have been allowed to look more seldom
            or not self.rhythm.keeps_up(limit)
        ):
            self._wake()
        elif self.next_look is not None and self._is_time(
            self.next_look.arrived - kept[0].arrived
        ):
            self._look(self.next_look)
        elif now - kept[0].arrived > late_after(
            max(limit, self.rhythm.interval or 0.0)
        ):
            # the complete picture that was due didn't come
            self._wake()

    def _wake(self) -> None:
        """Go through everything that detection hasn't seen, and stay awake for now."""
        assert self.decoder is not None
        kept, self.kept = self.kept or [], None
        self.asked = self.next_look = None
        self.awake_since = self.on_time_at = time.time()

        if kept:
            self.calm_until = kept[0].arrived
            self.handover.begin(kept[0].arrived)

        # these are to go through detection now, not to be asked about
        self.notes.looked_at = 0
        self.is_synced = False

        for packet in kept:
            if self.stop_event.is_set():
                break

            self._decode(self.decoder, packet)

        self.notes.resting = 0

    # Decoding

    def _decode(self, decoder: Decoder, packet: Packet) -> None:
        """Decode a picture as part of the stream, and hand it on if it's its turn."""
        now = time.time()

        if now - packet.arrived < MIN_LAG:
            self.on_time_at = now

        is_late = now - self.on_time_at > MAX_LAG
        can_be_alone = self.failed_looks < MAX_FAILED_LOOKS
        is_sparse = self.handover.weigh(
            packet.arrived, is_late, self.rhythm.interval if can_be_alone else None
        )
        is_alone = is_sparse and can_be_alone and packet.complete

        if is_sparse and (is_alone or not packet.complete):
            # go on with the next complete picture
            self.is_synced = False
        elif packet.complete:
            width, height = decoder.size

            if is_late or width * height * self.packet_rate.eps() > MAX_PIXEL_RATE:
                decoder.use_threads(2)

            if not self.is_synced:
                decoder.start_over()
                self.sent.clear()

            self.is_synced = True

        if self.is_synced or is_alone:
            self.sent[packet.data.pts] = packet
            decode = decoder.decode_alone if is_alone else decoder.decode
            pictures = decode(packet)

            if is_alone:
                self.failed_looks = 0 if pictures else self.failed_looks + 1
                self.spares = min(1, self.spares + bool(pictures and not packet.due))

            for picture in pictures:
                self.decoded_at = packet.arrived
                self._offer(picture, self.sent.pop(picture.pts, packet))

            if len(self.sent) > 100:
                self.sent.clear()
        elif packet.due and self.spares:
            self.spares -= 1
        elif packet.due:
            self.skipped.update()

        if is_sparse and not packet.complete:
            # it's not the decoder's fault that there is no picture
            self.decoded_at = max(self.decoded_at, packet.arrived - MAX_LAG)

        if packet.arrived - self.decoded_at > GIVE_UP_AFTER:
            self._give_up(f"it had no picture for {GIVE_UP_AFTER:.0f} seconds")

    def _offer(self, picture: Any, packet: Packet) -> None:
        """Hand on a decoded picture if detection gets it at its frame rate."""
        if not self.picker.pick(packet.time):
            return

        if packet.arrived < self.awake_since:
            # detection hasn't seen what came in during the rest
            until = packet.arrived + MAX_LAG + late_after(self._limit)
        else:
            until = max(
                packet.arrived + self.frame_time, self.awake_since + CATCH_UP_TIME
            )

        self.last_time = self._time_for(packet)

        if not self._hand_on(picture, self.last_time, until - time.time()):
            self.skipped.update()

    def _time_for(self, packet: Packet) -> float:
        """The time that detection gets for a picture, which has to go up."""
        if 0 <= self.last_time - packet.arrived < MAX_LAG:
            return self.last_time + 0.001

        return packet.arrived

    def _hand_on(self, picture: Any, frame_time: float, patience: float) -> bool:
        """Give a picture to detection.

        Args:
            picture: The decoded picture
            frame_time: Its time
            patience: Seconds to wait until detection has room for it

        Returns:
            Whether detection got it
        """
        assert self.decoder is not None
        index = self.handover.index
        buffer = self.frame_manager.write(self.handover.name)

        if buffer is None:
            return False

        # nobody may take it for the picture that was there before
        self.frame_times[index] = 0
        self.decoder.write(picture, np.frombuffer(buffer, np.uint8))
        self.frame_times[index] = frame_time

        for _ in range(self.handover.put(frame_time, patience)):
            self.skipped.update()

        return True

    def _report(self) -> None:
        """Update the statistics every now and then."""
        now = time.monotonic()
        elapsed = now - self.reported_at

        if elapsed < REPORT_INTERVAL:
            return

        cpu_time = time.process_time()
        self.log.add(self.kept is not None, elapsed, cpu_time - self.cpu_time)
        self.reported_at, self.cpu_time = now, cpu_time

        self.fps.value = self.rate.eps()
        self.skipped_fps.value = self.skipped.eps()
        self.notes.interval = self.rhythm.longest(self.current_frame.value)
        self.notes.rested = self.log.rested
        self.notes.awake_cost = self.log.cost(False)
        self.notes.resting_cost = self.log.cost(True)
        self.notes.fps = self.packet_rate.eps()

        if self.decoder is not None:
            self.notes.width, self.notes.height = self.decoder.size

        excess = self.log.excess() if self.has_chip else 0.0

        if excess:
            logger.info(
                f"{self.name}: Leaving it to the GPU to decode the stream, because it takes {excess:.0f}% of a CPU core here"
            )
            self.gave_up = self.is_too_much = True
