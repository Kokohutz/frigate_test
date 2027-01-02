/**
 * Reads license plates on the CPU of the device that has the page open. That's next to
 * the usual detection, which must not have to wait for it.
 */
import type * as Ort from "onnxruntime-web";
import runtime from "onnxruntime-web/ort-wasm-simd-threaded.wasm?url";
import type { Box } from "@/lib/browser-detection/boxes";
import { Picture, pictureSize } from "@/lib/browser-detection/detector";
import { fetchFile } from "@/lib/fetchFile";
import type { Rectangle } from "@/lib/people-recognition/pixels";
import { answerQuestions } from "@/lib/workerCalls";
import { findVehicleArea, PlateReaders, readPlate } from "./plate";
import type { PlateModels, ReadRequest, ReadResponse } from "./protocol";

/** More pixels of a vehicle than this don't make its plate easier to read. */
const MAX_SIDE = 1600;
/** How large the picture of a plate is that is kept, in pixels. */
const MAX_PLATE_WIDTH = 320;
const PICTURE_TYPE = "image/jpeg";
const PICTURE_QUALITY = 0.85;

async function load(
  { finder, reader }: PlateModels,
  baseUrl: string,
): Promise<PlateReaders> {
  const [ort, ...files] = await Promise.all([
    import("onnxruntime-web/wasm") as Promise<typeof Ort>,
    ...[finder, reader].map(({ file }) => fetchFile(baseUrl + file)),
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

  const [finding, reading] = sessions;

  return {
    finder,
    reader,
    find: async (picture) => {
      const shape = [1, 3, finder.height, finder.width];
      const { scores, boxes } = await finding.run(
        { [finding.inputNames[0]]: new ort.Tensor("float32", picture, shape) },
        ["scores", "boxes"],
      );
      return {
        scores: Float32Array.from(scores.data as Float32Array),
        boxes: Float32Array.from(boxes.data as Float32Array),
      };
    },
    read: async (picture) => {
      const shape = [1, reader.height, reader.width, 3];
      const { plate } = await reading.run(
        { [reading.inputNames[0]]: new ort.Tensor("uint8", picture, shape) },
        ["plate"],
      );
      return Float32Array.from(plate.data as Float32Array);
    },
  };
}

/** The models of the last request, since there's hardly ever another one. */
let loaded: { kind: string; readers: Promise<PlateReaders> } | null = null;

function open({ models, baseUrl }: ReadRequest): Promise<PlateReaders> {
  // the same kind may come in new files
  const kind = models.finder.file + models.reader.file;

  if (loaded?.kind !== kind) {
    loaded = { kind, readers: load(models, baseUrl) };
    // the next one that asks may have more luck
    loaded.readers.catch(() => {
      loaded = null;
    });
  }

  return loaded.readers;
}

function makeContext() {
  // keeps the canvas in memory instead of copying it back from the GPU
  return new OffscreenCanvas(1, 1).getContext("2d", {
    alpha: false,
    willReadFrequently: true,
  });
}

const vehicleContext = makeContext();
const plateContext = makeContext();

/** Make a file out of a plate, for humans. */
async function takePicture(
  from: OffscreenCanvas,
  { left, top, width, height }: Rectangle,
): Promise<Uint8Array> {
  const context = plateContext!;
  const shrunk = Math.min(1, MAX_PLATE_WIDTH / width);
  context.canvas.width = Math.max(1, Math.round(width * shrunk));
  context.canvas.height = Math.max(1, Math.round(height * shrunk));
  context.imageSmoothingQuality = "high";
  const { canvas } = context;
  context.drawImage(
    from,
    left,
    top,
    width,
    height,
    0,
    0,
    canvas.width,
    canvas.height,
  );
  const file = await canvas.convertToBlob({
    type: PICTURE_TYPE,
    quality: PICTURE_QUALITY,
  });
  return new Uint8Array(await file.arrayBuffer());
}

async function look(
  readers: PlateReaders,
  picture: Picture,
  vehicle: Box,
  everything: Box[],
): Promise<ReadResponse["look"]> {
  if (!vehicleContext || !plateContext) {
    throw new Error("This browser can't draw in the background");
  }

  const size = pictureSize(picture);
  const toPixels = ([left, top, right, bottom]: Box): Rectangle => ({
    left: left * size.width,
    top: top * size.height,
    width: (right - left) * size.width,
    height: (bottom - top) * size.height,
  });
  const area = findVehicleArea(toPixels(vehicle), size);
  const shrunk = Math.min(1, MAX_SIDE / Math.max(area.width, area.height));
  const { canvas } = vehicleContext;
  canvas.width = Math.max(1, Math.round(area.width * shrunk));
  canvas.height = Math.max(1, Math.round(area.height * shrunk));
  vehicleContext.imageSmoothingQuality = "high";
  vehicleContext.drawImage(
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
  const toArea = (box: Box): Rectangle => {
    const { left, top, width, height } = toPixels(box);
    return {
      left: (left - area.left) * shrunk,
      top: (top - area.top) * shrunk,
      width: width * shrunk,
      height: height * shrunk,
    };
  };

  const found = await readPlate(
    vehicleContext.getImageData(0, 0, canvas.width, canvas.height),
    toArea(vehicle),
    everything.map(toArea),
    readers,
    shrunk,
  );

  return (
    found && {
      shares: found.shares,
      width: found.width,
      picture: await takePicture(canvas, found.area),
    }
  );
}

answerQuestions(async (request: ReadRequest): Promise<ReadResponse> => {
  const { picture, vehicle, everything } = request;

  try {
    const readers = await open(request);
    const begin = performance.now();
    return {
      look: await look(readers, picture, vehicle, everything),
      runTime: performance.now() - begin,
    };
  } finally {
    picture.close();
  }
});
