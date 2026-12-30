/**
 * Runs models from the library, on the GPU or the CPU of the device that has the page
 * open. That's next to the usual detection, which must not have to wait for it.
 */
import type * as Ort from "onnxruntime-web";
import gpuRuntime from "onnxruntime-web/ort-wasm-simd-threaded.asyncify.wasm?url";
import cpuRuntime from "onnxruntime-web/ort-wasm-simd-threaded.wasm?url";
import { openAdapter, POWER_PREFERENCE } from "@/lib/gpu/adapter";
import { takeTurn } from "@/lib/gpu/turn";
import { decode, fillColor, findRoom, Output, toInput } from "./decode";
import { LookRequest, LookResponse } from "./protocol";
import { ModelSpec } from "./spec";

/** Models that stay in memory. */
const MAX_LOADED = 3;

type Device = "gpu" | "cpu";

/** The part of model.json that matters here. */
type ModelFile = { spec: ModelSpec; size: number };

type Model = {
  spec: ModelSpec;
  session: Ort.InferenceSession;
  ort: typeof Ort;
  device: Device;
};

function respond(response: LookResponse): void {
  self.postMessage(response);
}

function describe(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

async function fetchFile(url: string): Promise<Response> {
  const response = await fetch(url);

  if (!response.ok) {
    throw new Error(`${url} answered with ${response.status}`);
  }

  return response;
}

async function start(
  file: ArrayBuffer,
  spec: ModelSpec,
  device: Device,
  allowSoftwareGpu: boolean,
): Promise<Model> {
  if (device === "gpu") {
    await openAdapter(allowSoftwareGpu);
  }

  // the one for the GPU lacks some operations on the CPU, such as those with doubles
  const ort: typeof Ort =
    device === "gpu"
      ? await import("onnxruntime-web/webgpu")
      : await import("onnxruntime-web/wasm");
  ort.env.logLevel = "error";
  ort.env.wasm.numThreads = 1;
  ort.env.wasm.wasmPaths = {
    wasm: device === "gpu" ? gpuRuntime : cpuRuntime,
  };

  if (device === "gpu") {
    ort.env.webgpu.powerPreference = POWER_PREFERENCE;
  }

  const session = await ort.InferenceSession.create(file, {
    executionProviders: device === "gpu" ? ["webgpu"] : ["wasm"],
    graphOptimizationLevel: "all",
    logSeverityLevel: 3,
  });
  const model = { spec, session, ort, device };

  try {
    // Finds out what the device can't do, and also sets everything up
    const { width, height } = spec;
    const answers = await run(model, new Float32Array(width * height * 3));

    for (const { values } of Object.values(answers)) {
      // broken GPUs like to answer with "not a number"
      if (!values.every(Number.isFinite)) {
        throw new Error("The device calculates wrong results");
      }
    }
  } catch (error) {
    await session.release().catch(() => undefined);
    throw error;
  }

  return model;
}

async function load(request: LookRequest): Promise<Model> {
  const { model, baseUrl, useGpu, allowSoftwareGpu, maxSize } = request;
  const url = (file: string) =>
    `${baseUrl}${encodeURIComponent(model.id)}/${file}?v=${encodeURIComponent(model.version)}`;
  const { spec, size }: ModelFile = await (
    await fetchFile(url("model.json"))
  ).json();

  if (size > maxSize) {
    throw new Error(`Its file of ${size} bytes is too large for this device`);
  }

  const file = await (await fetchFile(url("model.onnx"))).arrayBuffer();

  if (useGpu) {
    try {
      return await takeTurn(() => start(file, spec, "gpu", allowSoftwareGpu));
    } catch (error) {
      // eslint-disable-next-line no-console
      console.warn("The GPU can't run this model:", describe(error));
    }
  }

  return start(file, spec, "cpu", false);
}

async function run(
  { spec, session, ort }: Model,
  input: Float32Array,
): Promise<Record<string, Output>> {
  const wanted = [...new Set([spec.scores, spec.boxes])];
  const answers = await session.run(
    {
      [spec.input]: new ort.Tensor("float32", input, [
        1,
        3,
        spec.height,
        spec.width,
      ]),
    },
    wanted,
  );
  return Object.fromEntries(
    wanted.map((name) => {
      const { data, dims } = answers[name];
      return [name, { values: Float32Array.from(data as Float32Array), dims }];
    }),
  );
}

const canvas = new OffscreenCanvas(1, 1);
// keeps the canvas in memory instead of copying it back from the GPU
const context = canvas.getContext("2d", {
  alpha: false,
  willReadFrequently: true,
});

function draw(picture: ImageBitmap, spec: ModelSpec): ImageData {
  if (!context) {
    throw new Error("This browser can't draw in the background");
  }

  const { width, height } = spec;
  const room = findRoom(spec, picture);
  const gray = Math.round(fillColor(spec));
  canvas.width = width;
  canvas.height = height;
  context.fillStyle = `rgb(${gray} ${gray} ${gray})`;
  context.fillRect(0, 0, width, height);
  context.imageSmoothingQuality = "medium";
  context.drawImage(picture, 0, 0, room.width, room.height);
  return context.getImageData(0, 0, width, height);
}

/** By their names and versions, the least recently used first. */
const loaded = new Map<string, Promise<Model>>();

function open(request: LookRequest): Promise<Model> {
  const key = `${request.model.id}@${request.model.version}`;
  const known = loaded.get(key);

  if (known) {
    loaded.delete(key);
    loaded.set(key, known);
    return known;
  }

  if (loaded.size >= MAX_LOADED) {
    const [oldest, model] = loaded.entries().next().value!;
    loaded.delete(oldest);
    void model.then(({ session }) => session.release()).catch(() => undefined);
  }

  const model = load(request);
  loaded.set(key, model);
  // the next one that asks may have more luck
  model.catch(() => loaded.delete(key));
  return model;
}

async function look(request: LookRequest): Promise<void> {
  const { number, minScore } = request;
  let model: Model;

  try {
    model = await open(request);
  } catch (error) {
    respond({ type: "unfit", number, message: describe(error) });
    return;
  }

  let picture: ImageBitmap | null = null;

  try {
    picture = await createImageBitmap(request.picture);
    const { spec, device } = model;
    const begin = performance.now();
    const { data } = draw(picture, spec);
    const answers = await run(model, toInput(spec, data));
    const findings = decode(spec, answers, minScore, findRoom(spec, picture));
    const runTime = performance.now() - begin;
    respond({ type: "found", number, findings, runTime, device });
  } catch (error) {
    respond({ type: "failed", number, message: describe(error) });
  } finally {
    picture?.close();
  }
}

// one after the other, since the runtime can only do one run at a time
let queue: Promise<void> = Promise.resolve();

// The runtime may import this file once it's built, and Safari then runs it again
self.onmessage ??= ({ data }: MessageEvent<LookRequest>) => {
  queue = queue.then(() => look(data));
};
