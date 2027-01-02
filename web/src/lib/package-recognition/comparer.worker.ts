/**
 * Compares pictures from before and after somebody was there, on the CPU of the device
 * that has the page open. That's next to the usual detection, which must not have to wait
 * for it.
 */
import type * as Ort from "onnxruntime-web";
import runtime from "onnxruntime-web/ort-wasm-simd-threaded.wasm?url";
import { KeyframeDecoder } from "@/lib/browser-detection/keyframes";
import { openPackage } from "@/lib/browser-detection/package";
import { fetchFile } from "@/lib/fetchFile";
import { scale } from "@/lib/people-recognition/pixels";
import { answerQuestions } from "@/lib/workerCalls";
import {
  findChanged,
  findPlaces,
  knownInBoth,
  MIN_PICTURES,
  Planes,
  steady,
  WIDTH,
} from "./changes";
import { Describe, Judge } from "./judge";
import type {
  CompareRequest,
  CompareResponse,
  PackagePlace,
  PictureModel,
  Visit,
} from "./protocol";

async function load(
  { file, side }: PictureModel,
  baseUrl: string,
): Promise<Describe> {
  const [ort, model] = await Promise.all([
    import("onnxruntime-web/wasm") as Promise<typeof Ort>,
    fetchFile(baseUrl + file),
  ]);
  ort.env.logLevel = "error";
  ort.env.wasm.numThreads = 1;
  ort.env.wasm.wasmPaths = { wasm: runtime };
  const session = await ort.InferenceSession.create(model, {
    executionProviders: ["wasm"],
    graphOptimizationLevel: "all",
    logSeverityLevel: 3,
  });

  return async (picture) => {
    const pixels = new ort.Tensor("float32", picture, [1, 3, side, side]);
    const { [session.outputNames[0]]: numbers } = await session.run({
      [session.inputNames[0]]: pixels,
    });
    return Float32Array.from(numbers.data as Float32Array);
  };
}

/** The model of the last request, since there's hardly ever another one. */
let loaded: { file: string; judge: Promise<Judge> } | null = null;

function open({ model, baseUrl }: CompareRequest): Promise<Judge> {
  if (loaded?.file !== model.file) {
    const judge = load(model, baseUrl).then(
      (describe) => new Judge(model, describe),
    );
    loaded = { file: model.file, judge };
    // the next one that asks may have more luck
    judge.catch(() => {
      loaded = null;
    });
  }

  return loaded.judge;
}

// keeps the canvas in memory instead of copying it back from the GPU
const context = new OffscreenCanvas(1, 1).getContext("2d", {
  alpha: false,
  willReadFrequently: true,
});

/** Get the pixels of a picture in the size for comparing. It's closed afterwards. */
function shrink(frame: VideoFrame): Planes {
  const { displayWidth: width, displayHeight: height } = frame;
  const size = { width: WIDTH, height: Math.round((height * WIDTH) / width) };
  const { canvas } = context!;

  if (canvas.width !== width || canvas.height !== height) {
    canvas.width = width;
    canvas.height = height;
  }

  context!.drawImage(frame, 0, 0);
  frame.close();
  const pixels = context!.getImageData(0, 0, width, height);
  const all = { left: 0, top: 0, width, height };
  const data = scale(pixels, all, size.width, size.height);
  return { ...size, data: data.map(Math.round) };
}

async function decode(
  decoder: KeyframeDecoder,
  pictures: Uint8Array[],
): Promise<Planes[]> {
  const found: Planes[] = [];

  // one after the other, since every large one takes a lot of memory
  for (const picture of pictures) {
    const frame = await decoder.decode(picture);

    if (frame) {
      found.push(shrink(frame));
    }
  }

  return found;
}

/** Returns null if too little can be decoded. */
async function compare(
  request: CompareRequest,
  takeTime: <T>(loading: Promise<T>) => Promise<T>,
): Promise<PackagePlace[] | null> {
  const { header, take } = openPackage<Visit>(request.visit);
  const { video, areas } = header;
  const [before, after] = [header.before, header.after].map((sizes) =>
    sizes.map(take),
  );
  const decoder = new KeyframeDecoder({
    codec: video.codec,
    description: Uint8Array.from(atob(video.description), (char) =>
      char.charCodeAt(0),
    ),
  });
  const sides: Planes[][] = [];

  try {
    for (const pictures of [before, after]) {
      sides.push(await decode(decoder, pictures));
    }
  } finally {
    decoder.close();
  }

  if (sides.some(({ length }) => length < MIN_PICTURES)) {
    return null;
  }

  const [old, recent] = sides.map(steady);
  const { width, height } = old;
  const known = knownInBoth(old, recent);
  const changed = findChanged(old, recent, known);
  const places = findPlaces(
    changed,
    known,
    [width, height],
    areas,
    header.height,
  );

  if (places.length === 0) {
    // then nobody needs the model
    return [];
  }

  const judge = await takeTime(open(request));
  const found: PackagePlace[] = [];

  for (const place of places) {
    const [left, top, right, bottom] = place;
    found.push({
      box: [left / width, top / height, right / width, bottom / height],
      before: await judge.judge(old, place),
      after: await judge.judge(recent, place),
    });
  }

  return found;
}

answerQuestions(async (request: CompareRequest): Promise<CompareResponse> => {
  if (!context) {
    throw new Error("This browser can't draw in the background");
  }

  let begin = performance.now();
  // the device has nothing to do while it downloads the model
  const places = await compare(request, async (loading) => {
    const start = performance.now();
    const result = await loading;
    begin += performance.now() - start;
    return result;
  });
  return { places, runTime: performance.now() - begin };
});
