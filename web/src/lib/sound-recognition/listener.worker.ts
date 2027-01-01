/**
 * Recognizes sounds on the CPU of the device that has the page open, next to everything
 * else that goes on there.
 */
import type * as Ort from "onnxruntime-web";
import runtime from "onnxruntime-web/ort-wasm-simd-threaded.wasm?url";
import { fetchFile } from "@/lib/fetchFile";
import { answerQuestions } from "@/lib/workerCalls";
import { listen, Model } from "./listen";
import { ListenRequest, ListenResponse, SoundModel } from "./protocol";

async function load({ file }: SoundModel, baseUrl: string): Promise<Model> {
  const [ort, content] = await Promise.all([
    import("onnxruntime-web/wasm") as Promise<typeof Ort>,
    fetchFile(baseUrl + file),
  ]);
  ort.env.logLevel = "error";
  ort.env.wasm.numThreads = 1;
  ort.env.wasm.wasmPaths = { wasm: runtime };
  const session = await ort.InferenceSession.create(content, {
    executionProviders: ["wasm"],
    graphOptimizationLevel: "all",
    logSeverityLevel: 3,
  });

  return async (samples, pieces) => {
    const shape = [pieces, samples.length / pieces];
    const answers = await session.run({
      [session.inputNames[0]]: new ort.Tensor("float32", samples, shape),
    });
    const { data } = answers[session.outputNames[0]];
    return Float32Array.from(data as Float32Array);
  };
}

/** The model of the last request, since there's hardly ever another one. */
let loaded: { id: string; model: Promise<Model> } | null = null;

function open({ model, baseUrl }: ListenRequest): Promise<Model> {
  if (loaded?.id !== model.id) {
    loaded = { id: model.id, model: load(model, baseUrl) };
    // the next one that asks may have more luck
    loaded.model.catch(() => {
      loaded = null;
    });
  }

  return loaded.model;
}

answerQuestions(async (request: ListenRequest): Promise<ListenResponse> => {
  const run = await open(request);
  const { model, samples, classes, limits } = request;
  const begin = performance.now();

  return {
    heard: await listen(run, samples, model.rate, classes, limits),
    runTime: performance.now() - begin,
  };
});
