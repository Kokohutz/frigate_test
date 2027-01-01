/** The sound of live videos, in the pieces in which go2rtc sends it. */

/** Samples per second, like those of telephones and cheap cameras. */
export const SOUND_RATE = 8000;
/** How many samples there are in each piece. */
export const PIECE_SIZE = 1000;
/** What a video says it needs for such sound. */
export const SOUND_CODEC = "flac";

/** What go2rtc 1.10 says about the sound of a camera, which has the number 2. */
export const SOUND_TRACKS = {
  /** One channel of a telephone's quality. */
  flac:
    "000001a77472616b0000005c746b68640000000300000000000000000000000200000000" +
    "000000000000000000000000000000010100000000010000000000000000000000000000" +
    "00010000000000000000000000000000400000000000000000000000000001436d646961" +
    "000000206d64686400000000000000000000000000001f400000000055c400000000002d" +
    "68646c720000000000000000736f756e000000000000000000000000536f756e6448616e" +
    "646c657200000000ee6d696e6600000010736d686400000000000000000000002464696e" +
    "660000001c6472656600000000000000010000000c75726c2000000001000000b2737462" +
    "6c0000006673747364000000000000000100000056664c61430000000000000001000000" +
    "000000000000010010000000001f4000000000003264664c610000000080000022800080" +
    "0000000000000001f400f000000000000000000000000000000000000000000000001073" +
    "747473000000000000000000000010737473630000000000000000000000147374737a00" +
    "0000000000000000000000000000107374636f0000000000000000",
  /** Two channels with 48,000 samples per second. */
  aac:
    "000001ab7472616b0000005c746b68640000000300000000000000000000000200000000" +
    "000000000000000000000000000000010100000000010000000000000000000000000000" +
    "00010000000000000000000000000000400000000000000000000000000001476d646961" +
    "000000206d6468640000000000000000000000000000bb800000000055c400000000002d" +
    "68646c720000000000000000736f756e000000000000000000000000536f756e6448616e" +
    "646c657200000000f26d696e6600000010736d686400000000000000000000002464696e" +
    "660000001c6472656600000000000000010000000c75726c2000000001000000b6737462" +
    "6c0000006a7374736400000000000000010000005a6d7034610000000000000001000000" +
    "00000000000002001000000000bb80000000000036657364730000000003808080250000" +
    "000480808017401500000000000000000000000580808005119056e50006808080010200" +
    "000010737474730000000000000000000000107374736300000000000000000000001473" +
    "74737a000000000000000000000000000000107374636f0000000000000000",
};

/** Put something into a box of MP4. */
export function box(kind: string, ...content: Uint8Array[]): Buffer {
  const size = content.reduce((sum, { length }) => sum + length, 8);
  const start = Buffer.alloc(8);
  start.writeUInt32BE(size);
  start.write(kind, 4, "latin1");
  return Buffer.concat([start, ...content]);
}

const numbers = (...values: number[]) => {
  const data = Buffer.alloc(4 * values.length);
  values.forEach((value, index) => data.writeUInt32BE(value, 4 * index));
  return data;
};

/** What a video begins with that only has sound. */
export function startSound(track: string): Buffer {
  return Buffer.concat([
    box("ftyp", Buffer.from("isom", "latin1")),
    box("moov", Buffer.from(track, "hex")),
  ]);
}

/**
 * Add sound to what a video begins with.
 *
 * @param start The boxes in front of its first picture
 */
export function addSound(start: Buffer, track: string): Buffer {
  const moov = start.indexOf("moov", 0, "latin1") - 4;
  const mvex = start.indexOf("mvex", moov, "latin1") - 4;
  const afterMvex = mvex + start.readUInt32BE(mvex);
  return Buffer.concat([
    start.subarray(0, moov),
    box(
      "moov",
      start.subarray(moov + 8, mvex),
      Buffer.from(track, "hex"),
      box(
        "mvex",
        start.subarray(mvex + 8, afterMvex),
        box("trex", numbers(0, 2, 1, 0, 0, 0)),
      ),
      start.subarray(afterMvex),
    ),
  ]);
}

/**
 * Make a message with a moment of sound or video.
 *
 * @param at Where it belongs, in samples
 */
export function makePiece(
  content: Buffer,
  at: number,
  samples = PIECE_SIZE,
  track = 2,
): Buffer {
  const details = [
    box("tfhd", numbers(0x020038, track, samples, content.length, 0x02000000)),
    box("tfdt", numbers(0x01000000, 0, at)),
    // the data starts after all of this
    box("trun", numbers(1, 1, 108)),
  ];
  return Buffer.concat([
    box("moof", box("mfhd", numbers(0, 1)), box("traf", ...details)),
    box("mdat", content),
  ]);
}

/** Make a checksum with a polynomial of so many bits. */
function check(data: Buffer, polynomial: number, bits: number): number {
  const top = 1 << (bits - 1);
  const all = (1 << bits) - 1;
  let sum = 0;

  for (const byte of data) {
    sum ^= byte << (bits - 8);

    for (let i = 0; i < 8; i++) {
      sum = sum & top ? ((sum << 1) ^ polynomial) & all : (sum << 1) & all;
    }
  }

  return sum;
}

/** FLAC writes numbers like letters in UTF-8, where larger ones take more bytes. */
function writeNumber(number: number): number[] {
  if (number < 0x80) {
    return [number];
  }

  const rest: number[] = [];

  while (number >= 1 << (6 - rest.length)) {
    rest.unshift(0x80 | (number & 0x3f));
    number >>= 6;
  }

  return [((0xff00 >> (rest.length + 1)) & 0xff) | number, ...rest];
}

/**
 * Make a frame of FLAC that isn't compressed, as go2rtc does.
 *
 * @param samples From -32768 to 32767
 * @param at Where it belongs, in samples
 */
export function makeFlac(samples: number[], at: number): Buffer {
  const start = Buffer.from([
    // one channel with 16 bits. 4 stands for the rate, and 7 for a size of its own
    0xff,
    0xf9,
    0x74,
    0x08,
    ...writeNumber(at),
    (samples.length - 1) >> 8,
    (samples.length - 1) & 0xff,
  ]);
  const content = Buffer.alloc(1 + 2 * samples.length);
  content[0] = 0x02;
  samples.forEach((sample, i) => content.writeInt16BE(sample, 1 + 2 * i));
  const frame = Buffer.concat([
    start,
    Buffer.from([check(start, 0x07, 8)]),
    content,
  ]);
  const end = Buffer.alloc(2);
  end.writeUInt16BE(check(frame, 0x8005, 16));
  return Buffer.concat([frame, end]);
}

/**
 * Make a second of a tone, in pieces.
 *
 * @param level Up to 1. With 0, it's silent
 */
export function makeSecond(second: number, level: number): Buffer[] {
  return Array.from({ length: SOUND_RATE / PIECE_SIZE }, (_, number) => {
    const at = second * SOUND_RATE + number * PIECE_SIZE;
    const samples = Array.from({ length: PIECE_SIZE }, (_, i) =>
      Math.round(
        32767 * level * Math.sin((2 * Math.PI * 440 * (at + i)) / SOUND_RATE),
      ),
    );
    return makePiece(makeFlac(samples, at), at);
  });
}
