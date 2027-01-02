/** Runs the two models of the voice. Without anything of the page, for tests as well. */
import type * as Ort from "onnxruntime-web";
import type { VoiceModel } from "./protocol";
import type { Spell } from "./sounds";
import { STYLE, type Say } from "./speak";

type Runtime = Pick<typeof Ort, "Tensor">;

export function voiceOf(ort: Runtime, session: Ort.InferenceSession): Say {
  return async (signs, style) => {
    const { waveform, durations } = await session.run({
      input_ids: numbersOf(ort, signs),
      style: new ort.Tensor("float32", style, [1, STYLE]),
      speed: new ort.Tensor("float32", [1], [1]),
    });
    return {
      samples: waveform.data as Float32Array,
      lengths: durations.data as BigInt64Array,
    };
  };
}

const START = 1;
const END = 2;
/** The signs before this one only mark something. */
const FIRST = 4;
/** What fits into the model, with both ends. */
const LONGEST_WORD = 60;
/** It hardly ever says more, and otherwise never stops. */
const MOST_SOUNDS = 62;

/** Lets a small model guess how a word is spoken, one sound after the other. */
export function spellerOf(
  ort: Runtime,
  open: () => Promise<Ort.InferenceSession>,
  { letters, sounds }: Pick<VoiceModel, "letters" | "sounds">,
): Spell {
  return async (word) => {
    const session = await open();
    const numbers = [...word.slice(0, LONGEST_WORD)]
      .map((letter) => letters.indexOf(letter, FIRST))
      .filter((number) => number >= FIRST);
    const input = numbersOf(ort, [START, ...numbers, END]);
    const said = [START];

    while (said[said.length - 1] !== END && said.length < MOST_SOUNDS) {
      const { scores } = await session.run({
        letters: input,
        sounds: numbersOf(ort, said),
      });
      const all = scores.data as Float32Array;
      said.push(all.indexOf(Math.max(...all)));
    }

    return said
      .filter((number) => number >= FIRST)
      .map((number) => sounds[number])
      .join("");
  };
}

function numbersOf(ort: Runtime, numbers: number[]): Ort.Tensor {
  return new ort.Tensor("int64", BigInt64Array.from(numbers, BigInt), [
    1,
    numbers.length,
  ]);
}
