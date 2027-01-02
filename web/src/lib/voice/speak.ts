/** Says sentences with a model, wherever that runs. */
import type { VoiceModel } from "./protocol";
import type { Sounds } from "./sounds";

/** What the model for the voice answers. */
export type Said = {
  samples: Float32Array;
  /** How long each sign takes, in steps that all have the same length. */
  lengths: ArrayLike<number | bigint>;
};
export type Say = (signs: number[], style: Float32Array) => Promise<Said>;

/** How many numbers describe a voice, for each length of what it says. */
export const STYLE = 256;
/** What the signs start and end with. */
const EDGE = 0;
const END = 10;
/** Seconds between two parts of a long text. */
const GAP = 0.15;
const FADE = 0.005;
/** How loud it is at the end, as voices differ a lot. Cameras have small speakers. */
const LOUDNESS = 10 ** (-15 / 20);
const MOST_GAIN = 6;
/**
 * The model varies what it says a little each time, and about once in 400 times no
 * number of it is usable. Then it's fine the next time.
 */
const TRIES = 4;

export async function speak(
  say: Say,
  sounds: Sounds,
  { signs, rate }: Pick<VoiceModel, "signs" | "rate">,
  styles: Float32Array,
  text: string,
): Promise<Float32Array<ArrayBuffer> | null> {
  const parts: Float32Array[] = [];

  for (const part of await sounds.of(text)) {
    const numbers = [
      EDGE,
      ...[...part].flatMap((sign) => signs[sign] ?? []),
      END,
      EDGE,
    ];
    const row = Math.min(numbers.length, styles.length / STYLE) - 1;
    const style = styles.slice(row * STYLE, (row + 1) * STYLE);
    const said = await sayUsable(() => say(numbers, style));

    if (parts.length > 0) {
      parts.push(new Float32Array(Math.round(GAP * rate)));
    }

    parts.push(cut(said, parts.length === 0, rate));
  }

  if (parts.length === 0) {
    return null;
  }

  const all = new Float32Array(
    parts.reduce((length, part) => length + part.length, 0),
  );
  let start = 0;

  for (const part of parts) {
    all.set(part, start);
    start += part.length;
  }

  return makeLoud(all);
}

async function sayUsable(say: () => Promise<Said>): Promise<Said> {
  for (let i = 0; i < TRIES; i++) {
    const said = await say();

    if (said.samples.every(Number.isFinite)) {
      return said;
    }
  }

  throw new Error("The model for the voice only makes unusable sound");
}

/** Leave out what the model adds before and after it, without a click. */
function cut(
  { samples, lengths }: Said,
  isFirst: boolean,
  rate: number,
): Float32Array {
  const steps = Array.from(lengths, Number);
  const step = Math.round(
    samples.length / steps.reduce((sum, length) => sum + length, 0),
  );
  const before = isFirst ? 0 : Math.max(0, steps[0] - 1) * step;
  const after = Math.max(0, steps[steps.length - 1] - 1) * step;
  const rest = samples.slice(
    before,
    Math.max(before + 1, samples.length - after),
  );
  const fade = Math.min(Math.round(FADE * rate), rest.length >> 1);

  for (let i = 0; i < fade; i++) {
    rest[i] *= i / fade;
    rest[rest.length - 1 - i] *= i / fade;
  }

  return rest;
}

/** Make every voice equally loud, and press the highest peaks a little. */
function makeLoud(
  samples: Float32Array<ArrayBuffer>,
): Float32Array<ArrayBuffer> {
  // pauses don't count
  const loud = samples.filter((sample) => Math.abs(sample) > 0.01);
  const power =
    loud.reduce((sum, sample) => sum + sample ** 2, 0) / loud.length;
  const gain = Math.min(MOST_GAIN, LOUDNESS / Math.sqrt(power || 1));
  return samples.map((sample) => Math.tanh(sample * gain));
}
