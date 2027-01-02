/**
 * Turns words into numbers that can be compared with those of pictures, on the device of
 * whoever searches for them.
 */
import { answerQuestions } from "@/lib/workerCalls";
import { packNumbers } from "./fit";
import { openModel } from "./model";

/** Made by docker/main/build_word_model.py. */
export type WordModel = {
  /** Its numbers can only be compared with those of the same kind. */
  kind: string;
  /** Where the file is, below the address of all models for browsers. */
  file: string;
  /** How many pieces of words it looks at. */
  length: number;
  /** In how many numbers the meaning of a piece is told. */
  numbers: number;
};

export type WordsRequest = {
  model: WordModel;
  /** The address below which its file is. */
  baseUrl: string;
  /** The numbers of each piece. The last one is what fills up the rest. */
  pieces: ArrayBuffer;
};

type Run = (pieces: Float32Array) => Promise<Float32Array>;

async function load({ file, length, numbers }: WordModel, baseUrl: string) {
  const { ort, session } = await openModel(baseUrl + file);

  return async (pieces: Float32Array) => {
    const input = new ort.Tensor("float32", pieces, [1, length, numbers]);
    const { [session.outputNames[0]]: meaning } = await session.run({
      [session.inputNames[0]]: input,
    });
    return Float32Array.from(meaning.data as Float32Array);
  };
}

/** The model of the last request, since there's hardly ever another one. */
let loaded: { file: string; run: Promise<Run> } | null = null;

function open(model: WordModel, baseUrl: string): Promise<Run> {
  if (loaded?.file !== model.file) {
    const run = load(model, baseUrl);
    loaded = { file: model.file, run };
    // the next one that asks may have more luck
    run.catch(() => {
      loaded = null;
    });
  }

  return loaded.run;
}

answerQuestions(
  async ({ model, baseUrl, pieces }: WordsRequest): Promise<string> => {
    const { length, numbers } = model;
    const known = new Float32Array(pieces);
    const all = new Float32Array(length * numbers);
    const padding = known.subarray(-numbers);

    for (let at = known.length; at < all.length; at += numbers) {
      all.set(padding, at);
    }

    all.set(known);
    const run = await open(model, baseUrl);
    return packNumbers(await run(all));
  },
);
