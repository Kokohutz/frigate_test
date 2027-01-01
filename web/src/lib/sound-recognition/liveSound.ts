/**
 * Takes the sound out of a live video while it comes in. So this device can listen to it
 * even if the video is muted, and it costs the server and the network nothing.
 *
 * go2rtc sends MP4 in small pieces, each with one picture or a moment of sound. That sound
 * is AAC, or what telephones use, which go2rtc turns into FLAC that isn't compressed.
 */

/** A moment of sound, ready to be put together with others. */
type Moment = { data: Uint8Array; samples: number };

type Format = {
  /** Samples per second. */
  rate: number;
  /** What a file begins with if all moments in it have so many bytes. */
  makeStart: (size: number) => Uint8Array;
  /** Returns null for what can't be handled. */
  read: (frame: Uint8Array) => Moment | null;
};

/** Seconds of sound to keep, which is as much as the model can listen to at once. */
const KEPT = 10;

/** Samples per second, in the order in which AAC numbers them. */
const AAC_RATES = [
  96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025,
  8000, 7350,
];
const AAC_FRAME_SAMPLES = 1024;
/** The plain kind of AAC, which the others only add something to. */
const AAC_PLAIN = 2;
const AAC_ADDITIONS = [5, 29];
const AAC_HEADER_SIZE = 7;

const WAV_HEADER_SIZE = 44;

/** How many bytes come before the boxes inside of some boxes. */
const DESCRIPTIONS_SIZE = 8;
const SOUND_ENTRY_SIZE = 28;
const VERSION_SIZE = 4;

function viewOf(data: Uint8Array): DataView {
  return new DataView(data.buffer, data.byteOffset, data.byteLength);
}

/** Everything in MP4 is in boxes, which may have others in them. */
function boxesIn(data: Uint8Array): [kind: string, content: Uint8Array][] {
  const view = viewOf(data);
  const boxes: [string, Uint8Array][] = [];
  let position = 0;

  while (position + 8 <= data.length) {
    const size = view.getUint32(position);

    if (size < 8 || position + size > data.length) {
      break;
    }

    boxes.push([
      String.fromCharCode(...data.subarray(position + 4, position + 8)),
      data.subarray(position + 8, position + size),
    ]);
    position += size;
  }

  return boxes;
}

/** Get a box inside of others, or undefined if there's none. */
function find(
  data: Uint8Array | undefined,
  ...path: string[]
): Uint8Array | undefined {
  return path.reduce(
    (inside, wanted) =>
      inside && boxesIn(inside).find(([kind]) => kind === wanted)?.[1],
    data,
  );
}

/** Get what's only for the decoder out of an esds box, where each part has a number. */
function findAacDetails(description: Uint8Array): Uint8Array | null {
  let position = VERSION_SIZE;

  while (position < description.length) {
    const kind = description[position++];
    let size = 0;
    let byte: number;

    do {
      byte = description[position++];
      size = (size << 7) | (byte & 0x7f);
    } while (byte & 0x80);

    if (kind === 5) {
      return description.subarray(position, position + size);
    }

    // there are more parts inside of these, after a few bytes of their own
    position += kind === 3 ? 3 : kind === 4 ? 13 : size;
  }

  return null;
}

/** AAC can be played by itself if every frame has a short header. */
function describeAac(entry: Uint8Array): Format | null {
  const description = find(entry.subarray(SOUND_ENTRY_SIZE), "esds");
  const details = description && findAacDetails(description);

  if (!details) {
    return null;
  }

  // numbers that aren't aligned to bytes
  const bits = Array.from({ length: 4 }, (_, i) =>
    (details[i] ?? 0).toString(2).padStart(8, "0"),
  ).join("");
  const numberAt = (start: number, length: number) =>
    parseInt(bits.slice(start, start + length), 2);
  let kind = numberAt(0, 5);
  const rate = numberAt(5, 4);
  const channels = numberAt(9, 4);

  if (AAC_ADDITIONS.includes(kind)) {
    // whoever can do without the addition doesn't have to know its rate
    kind = numberAt(17, 5);
  }

  if (
    kind !== AAC_PLAIN ||
    rate >= AAC_RATES.length ||
    channels < 1 ||
    channels > 2
  ) {
    return null;
  }

  return {
    rate: AAC_RATES[rate],
    makeStart: () => new Uint8Array(0),
    read: (frame) => {
      const size = AAC_HEADER_SIZE + frame.length;
      const data = new Uint8Array(size);
      data.set([
        0xff,
        0xf1,
        ((AAC_PLAIN - 1) << 6) | (rate << 2),
        (channels << 6) | (size >> 11),
        (size >> 3) & 0xff,
        ((size & 7) << 5) | 0x1f,
        0xfc,
      ]);
      data.set(frame, AAC_HEADER_SIZE);
      return { data, samples: AAC_FRAME_SAMPLES };
    },
  };
}

/** Of FLAC, there's only what go2rtc makes: one channel with 16 bits, as it is. */
function describeFlac(entry: Uint8Array): Format | null {
  const details = find(entry.subarray(SOUND_ENTRY_SIZE), "dfLa");

  if (!details || details.length < 21) {
    return null;
  }

  // the rate has 20 bits
  const rate = (details[18] << 12) | (details[19] << 4) | (details[20] >> 4);

  return {
    rate,
    makeStart: (size) => {
      const header = new DataView(new ArrayBuffer(WAV_HEADER_SIZE));
      const setText = (position: number, text: string) =>
        [...text].forEach((letter, i) =>
          header.setUint8(position + i, letter.charCodeAt(0)),
        );
      setText(0, "RIFF");
      header.setUint32(4, WAV_HEADER_SIZE - 8 + size, true);
      setText(8, "WAVEfmt ");
      header.setUint32(16, 16, true);
      // samples as they are, in one channel
      header.setUint16(20, 1, true);
      header.setUint16(22, 1, true);
      header.setUint32(24, rate, true);
      header.setUint32(28, 2 * rate, true);
      header.setUint16(32, 2, true);
      header.setUint16(34, 16, true);
      setText(36, "data");
      header.setUint32(40, size, true);
      return new Uint8Array(header.buffer);
    },
    read: (frame) => {
      // the number of the frame takes more bytes the larger it is
      const numberSize = frame[4] < 0x80 ? 1 : Math.clz32(~(frame[4] << 24));
      // after the size and a checksum, a byte tells that nothing is compressed
      const start = 4 + numberSize + 4;
      const size = frame.length - start - 2;

      if (
        frame[0] !== 0xff ||
        frame[3] !== 0x08 ||
        frame[start - 1] !== 0x02 ||
        size < 2 ||
        size % 2
      ) {
        return null;
      }

      const data = new Uint8Array(size);

      // files have the lower byte first
      for (let i = 0; i < size; i += 2) {
        data[i] = frame[start + i + 1];
        data[i + 1] = frame[start + i];
      }

      return { data, samples: size / 2 };
    },
  };
}

const FORMATS: Record<string, (entry: Uint8Array) => Format | null> = {
  mp4a: describeAac,
  fLaC: describeFlac,
};

/** Find the sound in the description of a video. */
function findSound(
  movie: Uint8Array,
): { track: number; format: Format } | null {
  for (const [kind, track] of boxesIn(movie)) {
    const media = kind === "trak" ? find(track, "mdia") : undefined;
    const header = find(track, "tkhd");
    const descriptions = find(media, "minf", "stbl", "stsd");

    if (!header || !descriptions) {
      continue;
    }

    const [[name, entry] = ["", new Uint8Array()]] = boxesIn(
      descriptions.subarray(DESCRIPTIONS_SIZE),
    );
    const format = FORMATS[name]?.(entry);

    if (format) {
      // version 1 has longer times in front of it
      const position = header[0] === 1 ? 20 : 12;
      return { track: viewOf(header).getUint32(position), format };
    }
  }

  return null;
}

/** The latest sound of a live video. */
export class LiveSound {
  private format: Format | null = null;
  private track = 0;
  private moments: Moment[] = [];
  private kept = 0;
  private received = 0;

  /** Samples per second, or 0 if there's no sound that can be handled. */
  get rate(): number {
    return this.format?.rate ?? 0;
  }

  /** How many seconds have come in since the video began. */
  get length(): number {
    return this.format ? this.received / this.format.rate : 0;
  }

  /** Take in what go2rtc has sent. Whatever isn't sound is left out. */
  take(message: ArrayBuffer): void {
    try {
      this.read(message);
    } catch {
      // nobody can listen to what's damaged, but the video may still be fine
      this.format = null;
    }
  }

  private read(message: ArrayBuffer): void {
    let isSound = false;

    for (const [kind, content] of boxesIn(new Uint8Array(message))) {
      if (kind === "moov") {
        this.begin(content);
      } else if (kind === "moof") {
        const header = this.format && find(content, "traf", "tfhd");
        isSound =
          !!header && viewOf(header).getUint32(VERSION_SIZE) === this.track;
      } else if (kind === "mdat" && isSound) {
        this.add(content);
      }
    }
  }

  /**
   * Get the latest sound.
   *
   * @param seconds How much of it. It can be less if there isn't more yet
   * @returns A file that browsers can decode, or null if there's nothing
   */
  latest(seconds: number): Uint8Array | null {
    if (!this.format || this.moments.length === 0) {
      return null;
    }

    let first = this.moments.length;
    let samples = 0;
    let size = 0;

    while (first > 0 && samples < seconds * this.format.rate) {
      first--;
      samples += this.moments[first].samples;
      size += this.moments[first].data.length;
    }

    const start = this.format.makeStart(size);
    const file = new Uint8Array(start.length + size);
    file.set(start);
    let position = start.length;

    for (const { data } of this.moments.slice(first)) {
      file.set(data, position);
      position += data.length;
    }

    return file;
  }

  /** It's another video from now on. */
  private begin(movie: Uint8Array): void {
    const sound = findSound(movie);
    this.format = sound?.format ?? null;
    this.track = sound?.track ?? 0;
    this.moments = [];
    this.kept = 0;
    this.received = 0;
  }

  private add(frame: Uint8Array): void {
    const moment = this.format?.read(frame);

    if (!this.format || !moment) {
      return;
    }

    this.moments.push(moment);
    this.kept += moment.samples;
    this.received += moment.samples;

    while (this.kept - this.moments[0].samples >= KEPT * this.format.rate) {
      this.kept -= this.moments.shift()!.samples;
    }
  }
}
