/** Runs the model that tells what pictures show, in a worker. */
import type * as Ort from "onnxruntime-web";
import runtime from "onnxruntime-web/ort-wasm-simd-threaded.wasm?url";
import { fetchFile } from "@/lib/fetchFile";
import type { PictureModel } from "./protocol";

/** What the model says about a square picture, in numbers. Their length is 1. */
export type Describe = (picture: Float32Array) => Promise<Float32Array>;

/**
 * Get a model that runs on the CPU, next to the usual detection, which must not have to
 * wait for it.
 */
export async function openModel(
  address: string,
): Promise<{ ort: typeof Ort; session: Ort.InferenceSession }> {
  const [ort, model] = await Promise.all([
    import("onnxruntime-web/wasm") as Promise<typeof Ort>,
    fetchFile(address),
  ]);
  ort.env.logLevel = "error";
  ort.env.wasm.numThreads = 1;
  ort.env.wasm.wasmPaths = { wasm: runtime };
  const session = await ort.InferenceSession.create(model, {
    executionProviders: ["wasm"],
    graphOptimizationLevel: "all",
    logSeverityLevel: 3,
  });
  return { ort, session };
}

async function load(
  { file, side }: PictureModel,
  baseUrl: string,
): Promise<Describe> {
  const { ort, session } = await openModel(baseUrl + file);

  return async (picture) => {
    const pixels = new ort.Tensor("float32", picture, [1, 3, side, side]);
    const { [session.outputNames[0]]: numbers } = await session.run({
      [session.inputNames[0]]: pixels,
    });
    return Float32Array.from(numbers.data as Float32Array);
  };
}

/** The model of the last request, since there's hardly ever another one. */
let loaded: { file: string; describe: Promise<Describe> } | null = null;

/** Load the model, unless that's done already. */
export function openPictureModel(
  model: PictureModel,
  baseUrl: string,
): Promise<Describe> {
  if (loaded?.file !== model.file) {
    const describe = load(model, baseUrl);
    loaded = { file: model.file, describe };
    // the next one that asks may have more luck
    describe.catch(() => {
      loaded = null;
    });
  }

  return loaded.describe;
}
