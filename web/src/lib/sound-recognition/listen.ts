/**
 * Finds out which sounds there are in a recording, with a model that says for hundreds of
 * them how likely they are.
 *
 * frigate/modal_gpu/sounds.py does the same, so it doesn't matter who listens.
 */
import type { Heard, SoundClasses, SoundLimits } from "./protocol";

/**
 * Says how likely each class is, for several pieces of the same length that come one after
 * the other. The answers do as well.
 */
export type Model = (
  samples: Float32Array,
  pieces: number,
) => Promise<Float32Array>;

// all in seconds
/** The model can't listen to more at once. */
const MAX_LENGTH = 10;
/** It can't say much about less. */
const MIN_LENGTH = 1;
/** So much may be left out at the end, as another look would take twice as long. */
const TOLERANCE = 0.5;
/** The model only says that there's a sound, so shorter pieces tell when that is. */
const WINDOW = 2;
const STEP = 1;
/** A piece counts from that share of the likeliest one's likelihood on. */
const MIN_SHARE = 0.3;

const SILENCE = -100;

function levelOf(samples: Float32Array): number {
  const power =
    samples.reduce((sum, sample) => sum + sample * sample, 0) / samples.length;
  return power > 0 ? Math.max(SILENCE, 10 * Math.log10(power)) : SILENCE;
}

/** @returns dBFS of the loudest second */
export function findLoudness(samples: Float32Array, rate: number): number {
  const seconds = Math.max(1, Math.floor(samples.length / rate));
  const levels = Array.from({ length: seconds }, (_, second) =>
    levelOf(samples.subarray(second * rate, (second + 1) * rate)),
  );
  return samples.length > 0 ? Math.max(...levels) : SILENCE;
}

/** @returns Where pieces start that cover everything, if there's too much for one */
export function findPieces(length: number): number[] {
  const count = Math.max(1, Math.ceil((length - TOLERANCE) / MAX_LENGTH));
  return Array.from(
    { length: count },
    (_, number) => (number * (length - MAX_LENGTH)) / Math.max(1, count - 1),
  );
}

/** How likely a sound is, if the likeliest one of its classes counts. */
function likelihoodOf(answer: Float32Array, classes: number[]): number {
  return Math.max(...classes.map((number) => answer[number]));
}

/**
 * Find out when something can be heard in a piece of sound.
 *
 * @returns For each sound the first and the last moment, in seconds since its start
 */
async function findTimes(
  run: Model,
  piece: Float32Array,
  rate: number,
  sounds: number[][],
): Promise<[start: number, end: number][]> {
  const length = piece.length / rate;
  const count = Math.floor((length - WINDOW) / STEP) + 1;

  if (count < 2) {
    return sounds.map(() => [0, length]);
  }

  const windows = new Float32Array(count * WINDOW * rate);

  for (let number = 0; number < count; number++) {
    const start = number * STEP * rate;
    windows.set(
      piece.subarray(start, start + WINDOW * rate),
      number * WINDOW * rate,
    );
  }

  const answers = await run(windows, count);
  const size = answers.length / count;

  return sounds.map((classes) => {
    const likelihoods = Array.from({ length: count }, (_, number) =>
      likelihoodOf(
        answers.subarray(number * size, (number + 1) * size),
        classes,
      ),
    );
    const limit = MIN_SHARE * Math.max(...likelihoods);
    const first = likelihoods.findIndex((likelihood) => likelihood >= limit);
    const last =
      count - 1 - [...likelihoods].reverse().findIndex((one) => one >= limit);
    // pieces overlap, so each one only tells for sure about its middle
    const margin = (WINDOW - STEP) / 2;
    return [
      first === 0 ? 0 : first * STEP + margin,
      last === count - 1 ? length : last * STEP + WINDOW - margin,
    ];
  });
}

/**
 * Listen to a recording.
 *
 * @param rate Samples per second
 */
export async function listen(
  run: Model,
  samples: Float32Array,
  rate: number,
  classes: SoundClasses,
  limits: SoundLimits,
): Promise<Heard> {
  const sounds: Heard["sounds"] = {};

  for (const start of findPieces(samples.length / rate)) {
    const from = Math.round(start * rate);
    let piece = samples.subarray(from, from + MAX_LENGTH * rate);

    if (piece.length < MIN_LENGTH * rate) {
      const longer = new Float32Array(MIN_LENGTH * rate);
      longer.set(piece);
      piece = longer;
    }

    const answer = await run(piece, 1);
    const found = Object.keys(limits)
      .map((label) => ({
        label,
        likelihood: likelihoodOf(answer, classes[label]),
      }))
      .filter(({ label, likelihood }) => likelihood >= limits[label]);

    if (found.length === 0) {
      continue;
    }

    const times = await findTimes(
      run,
      piece,
      rate,
      found.map(({ label }) => classes[label]),
    );
    found.forEach(({ label, likelihood }, index) => {
      const [first, last] = times[index];
      const known = sounds[label] ?? [0, start + first, 0];
      sounds[label] = [
        Math.max(known[0], likelihood),
        known[1],
        Math.max(known[2], start + last),
      ];
    });
  }

  return { loudness: findLoudness(samples, rate), sounds };
}
