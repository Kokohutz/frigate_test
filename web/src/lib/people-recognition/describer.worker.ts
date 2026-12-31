/**
 * Describes people with numbers, on the CPU of the device that has the page open. That's
 * next to the usual detection, which must not have to wait for it.
 */
import type * as Ort from "onnxruntime-web";
import runtime from "onnxruntime-web/ort-wasm-simd-threaded.wasm?url";
import type { Box } from "@/lib/browser-detection/boxes";
import { Picture, pictureSize } from "@/lib/browser-detection/detector";
import { answerQuestions } from "@/lib/workerCalls";
import type { Pixels, Rectangle } from "./pixels";
import { describe, findArea, INPUTS, Models } from "./portrait";
import { DescribeRequest, DescribeResponse, PeopleModels } from "./protocol";

/**
 * Somebody who's close to a camera with a high resolution fills a lot of pixels. More of
 * them than this don't tell more about them.
 */
const MAX_SIDE = 1280;
const MAX_SIDE_AT_A_GLANCE = 256;

async function fetchFile(url: string): Promise<ArrayBuffer> {
  const response = await fetch(url);

  if (!response.ok) {
    throw new Error(`${url} answered with ${response.status}`);
  }

  return response.arrayBuffer();
}

async function load(
  { finder, face, body }: PeopleModels,
  baseUrl: string,
): Promise<Models> {
  const [ort, ...files] = await Promise.all([
    import("onnxruntime-web/wasm") as Promise<typeof Ort>,
    ...[finder, face, body].map(({ file }) => fetchFile(baseUrl + file)),
  ]);
  ort.env.logLevel = "error";
  ort.env.wasm.numThreads = 1;
  ort.env.wasm.wasmPaths = { wasm: runtime };
  const sessions: Ort.InferenceSession[] = [];

  for (const file of files) {
    sessions.push(
      await ort.InferenceSession.create(file, {
        executionProviders: ["wasm"],
        graphOptimizationLevel: "all",
        logSeverityLevel: 3,
      }),
    );
  }

  const run = async (
    session: Ort.InferenceSession,
    picture: Float32Array,
    shape: number[],
    outputs = session.outputNames,
  ) => {
    const answers = await session.run(
      { [session.inputNames[0]]: new ort.Tensor("float32", picture, shape) },
      outputs,
    );
    return Object.fromEntries(
      Object.entries(answers).map(([name, { data }]) => [
        name,
        Float32Array.from(data as Float32Array),
      ]),
    );
  };
  const [faceFinder, faceModel, clothesModel] = sessions;
  const [clothes, glance] = clothesModel.outputNames;

  return {
    findFaces: (picture, width, height) =>
      run(faceFinder, picture, [1, 3, height, width]),
    describeFace: async (picture) =>
      Object.values(await run(faceModel, picture, INPUTS.face))[0],
    describeClothes: async (picture) =>
      (await run(clothesModel, picture, INPUTS.clothes, [clothes]))[clothes],
    glance: async (picture) =>
      (await run(clothesModel, picture, INPUTS.glance, [glance]))[glance],
  };
}

/** The models of the last request, since there's hardly ever another one. */
let loaded: { kind: string; models: Promise<Models> } | null = null;

function open({ models, baseUrl }: DescribeRequest): Promise<Models> {
  const { kind } = models;

  if (loaded?.kind !== kind) {
    loaded = { kind, models: load(models, baseUrl) };
    // the next one that asks may have more luck
    loaded.models.catch(() => {
      loaded = null;
    });
  }

  return loaded.models;
}

const canvas = new OffscreenCanvas(1, 1);
// keeps the canvas in memory instead of copying it back from the GPU
const context = canvas.getContext("2d", {
  alpha: false,
  willReadFrequently: true,
});

/**
 * Read the part of a picture that has to be seen to describe somebody.
 *
 * @returns Also where they and others are in it, and how to get back to the whole picture
 */
function cutOut(
  picture: Picture,
  box: Box,
  everybody: Box[],
  maxSide: number,
): {
  pixels: Pixels;
  person: Rectangle;
  everybody: Rectangle[];
  toWhole: (place: Rectangle) => { width: number; box: Box };
} {
  if (!context) {
    throw new Error("This browser can't draw in the background");
  }

  const { width, height } = pictureSize(picture);
  const toPixels = ([left, top, right, bottom]: Box): Rectangle => ({
    left: left * width,
    top: top * height,
    width: (right - left) * width,
    height: (bottom - top) * height,
  });
  const person = toPixels(box);
  const area = findArea(person, width, height);
  const shrunk = Math.min(1, maxSide / Math.max(area.width, area.height));
  canvas.width = Math.max(1, Math.round(area.width * shrunk));
  canvas.height = Math.max(1, Math.round(area.height * shrunk));
  context.imageSmoothingQuality = "high";
  context.drawImage(
    picture,
    area.left,
    area.top,
    area.width,
    area.height,
    0,
    0,
    canvas.width,
    canvas.height,
  );

  const toArea = ({ left, top, width, height }: Rectangle): Rectangle => ({
    left: (left - area.left) * shrunk,
    top: (top - area.top) * shrunk,
    width: width * shrunk,
    height: height * shrunk,
  });

  return {
    pixels: context.getImageData(0, 0, canvas.width, canvas.height),
    person: toArea(person),
    everybody: everybody.map((other) => toArea(toPixels(other))),
    toWhole: (place) => {
      const left = area.left + place.left / shrunk;
      const top = area.top + place.top / shrunk;
      const right = left + place.width / shrunk;
      const bottom = top + place.height / shrunk;
      return {
        width: right - left,
        box: [left / width, top / height, right / width, bottom / height],
      };
    },
  };
}

answerQuestions(async (request: DescribeRequest): Promise<DescribeResponse> => {
  try {
    const models = await open(request);
    const begin = performance.now();
    const { box, part } = request;
    const { pixels, person, everybody, toWhole } = cutOut(
      request.picture,
      box,
      request.everybody,
      part === "glance" ? MAX_SIDE_AT_A_GLANCE : MAX_SIDE,
    );
    const { clothes, portrait } = await describe(
      pixels,
      person,
      everybody,
      models,
      part,
    );

    const face = portrait && {
      numbers: portrait.numbers,
      detail: portrait.detail,
      ...toWhole(portrait.face),
    };

    return {
      description: { box, clothes, face },
      runTime: performance.now() - begin,
    };
  } finally {
    request.picture.close();
  }
});
