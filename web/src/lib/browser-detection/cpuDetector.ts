/**
 * Runs the server's light model on the CPU, with the runtime it was made for.
 *
 * It's five times as fast as ONNX Runtime's version for CPUs, but the only way to
 * use another input size is to write it into the model's file.
 */
import type * as LiteRt from "@litertjs/core";
import runtime from "@litertjs/core/wasm/litert_wasm_internal.wasm?url";
import compatibleRuntime from "@litertjs/core/wasm/litert_wasm_compat_internal.wasm?url";
import { combineScales, Detection, dropGroups } from "./boxes";
import {
  decodeQuantizedAnchors,
  makeAnchors,
  MAX_OVERLAP,
  SIDE_STEP,
} from "./decode";
import { Detector, download, Picture, pictureSize } from "./detector";
import { CpuModel, LoadRequest } from "./protocol";

/**
 * The longest sides to look at a picture in, from cheap to thorough.
 *
 * One size isn't enough: objects that fill the picture are only recognized in a
 * small version of it, and those far away only in a large one.
 */
const LEVELS = [[320], [640, 320], [960, 320], [960, 480]];

const MIN_SIDE = 96;

/**
 * The model was made for pictures of 320 pixels. In larger ones, it's wrong about
 * most objects that are larger than this, so they are left to the small version.
 */
const MAX_OBJECT_SIDE = 240;

/** Each size needs its own copy of the model. */
const MAX_COPIES = 8;

type Size = { width: number; height: number };

function scaled({ width, height }: Size, longSide: number): Size {
  // there's nothing to see in a picture that is larger than the original
  const scale = Math.min(1, longSide / Math.max(width, height));
  const round = (side: number) =>
    Math.max(MIN_SIDE, Math.round((side * scale) / SIDE_STEP) * SIDE_STEP);

  return { width: round(width), height: round(height) };
}

/**
 * The most thorough way to look at a picture within a time limit.
 *
 * @param pace Milliseconds per pixel
 */
export function chooseSizes(
  picture: Size,
  pace: number,
  budget: number,
): Size[] {
  let best: Size[] = [];

  for (const level of LEVELS) {
    const sizes = level
      .map((longSide) => scaled(picture, longSide))
      .filter(
        (size, i, all) =>
          i === 0 ||
          size.width !== all[i - 1].width ||
          size.height !== all[i - 1].height,
      );
    const pixels = sizes.reduce(
      (sum, size) => sum + size.width * size.height,
      0,
    );

    if (best.length === 0 || pixels * pace <= budget) {
      best = sizes;
    }
  }

  return best;
}

class CpuDetector implements Detector {
  readonly device = { kind: "cpu", vendor: null, half: false } as const;

  private readonly canvas = new OffscreenCanvas(1, 1);
  private readonly context: OffscreenCanvasRenderingContext2D;
  private readonly copies = new Map<string, LiteRt.CompiledModel>();
  /** Milliseconds per pixel, a cautious guess until it's measured. */
  private pace = 0.0005;

  constructor(
    private readonly litert: typeof LiteRt,
    private readonly model: CpuModel,
    private readonly file: ArrayBuffer,
  ) {
    const context = this.canvas.getContext("2d", {
      alpha: false,
      // keeps the canvas in memory instead of copying it back from the GPU
      willReadFrequently: true,
    });

    if (!context) {
      throw new Error("This browser can't draw in the background");
    }

    this.context = context;
  }

  async detect(
    picture: Picture,
    minScore: number,
    budget: number,
  ): Promise<Detection[]> {
    const sizes = chooseSizes(pictureSize(picture), this.pace, budget);
    const scales: Detection[][] = [];

    for (const size of sizes) {
      const found = await this.look(picture, size, minScore);
      const isSmallest = scales.length === sizes.length - 1;

      scales.push(
        isSmallest
          ? found
          : found.filter(
              ({ box: [left, top, right, bottom] }) =>
                (right - left) * size.width <= MAX_OBJECT_SIDE &&
                (bottom - top) * size.height <= MAX_OBJECT_SIDE,
            ),
      );
    }

    return dropGroups(
      scales.reduce((fine, coarse) => combineScales(fine, coarse, MAX_OVERLAP)),
    );
  }

  private async look(
    picture: Picture,
    size: Size,
    minScore: number,
  ): Promise<Detection[]> {
    const { width, height } = size;
    const { model, isNew } = await this.copyFor(size);
    const start = performance.now();
    const input = new this.litert.Tensor(this.pixels(picture, size), [
      1,
      height,
      width,
      3,
    ]);
    const outputs = await model.run(input);

    try {
      const [boxes, scores] = outputs.map(
        (output) => output.toTypedArray() as Int8Array,
      );

      return decodeQuantizedAnchors(
        boxes,
        scores,
        this.model,
        makeAnchors(height, width),
        minScore,
      );
    } finally {
      input.delete();
      outputs.forEach((output) => output.delete());

      // the first run also has to set everything up
      if (!isNew) {
        const pace = (performance.now() - start) / (width * height);
        this.pace += (pace - this.pace) * 0.2;
      }
    }
  }

  private pixels(picture: Picture, { width, height }: Size): Int8Array {
    if (this.canvas.width !== width || this.canvas.height !== height) {
      this.canvas.width = width;
      this.canvas.height = height;
    }

    this.context.imageSmoothingQuality = "medium";
    this.context.drawImage(picture, 0, 0, width, height);
    const { data } = this.context.getImageData(0, 0, width, height);
    const pixels = new Int8Array(width * height * 3);

    // the model wants -128 to 127 instead of 0 to 255
    for (let from = 0, to = 0; from < data.length; from += 4, to += 3) {
      pixels[to] = data[from] - 128;
      pixels[to + 1] = data[from + 1] - 128;
      pixels[to + 2] = data[from + 2] - 128;
    }

    return pixels;
  }

  private async copyFor(
    size: Size,
  ): Promise<{ model: LiteRt.CompiledModel; isNew: boolean }> {
    const key = `${size.width}x${size.height}`;
    const known = this.copies.get(key);

    if (known) {
      // moves to the end, so that the first is always the least recently used
      this.copies.delete(key);
      this.copies.set(key, known);
      return { model: known, isNew: false };
    }

    if (this.copies.size >= MAX_COPIES) {
      const [oldest, model] = this.copies.entries().next().value!;
      model.delete();
      this.copies.delete(oldest);
    }

    const model = await this.litert.loadAndCompile(this.resized(size), {
      accelerator: "wasm",
    });
    this.copies.set(key, model);
    return { model, isNew: true };
  }

  /** The model's file with another input size. */
  private resized({ width, height }: Size): Uint8Array {
    const { input, boxes, scores, classes } = this.model;
    const anchors = makeAnchors(height, width).length / 4;
    const file = this.file.slice(0);
    const view = new DataView(file);
    const write = (offset: number, shape: number[]) =>
      shape.forEach((side, i) => view.setInt32(offset + i * 4, side, true));

    write(input.shape_offset, [1, height, width, 3]);
    write(boxes.shape_offset, [1, anchors, 4]);
    write(scores.shape_offset, [1, anchors, classes]);
    return new Uint8Array(file);
  }
}

export async function loadCpuDetector({
  model,
  baseUrl,
}: LoadRequest & { device: "cpu" }): Promise<Detector> {
  const [litert, file] = await Promise.all([
    import("@litertjs/core"),
    download(baseUrl + model.file),
  ]);
  // Safari lacks the newest instructions
  const [{ default: factory }, wasm] = (await litert.supportsFeature(
    "relaxedSimd",
  ))
    ? [await import("@litertjs/core/wasm/litert_wasm_internal.js"), runtime]
    : [
        await import("@litertjs/core/wasm/litert_wasm_compat_internal.js"),
        compatibleRuntime,
      ];

  // The runtime expects to load its script by itself, which workers like this one
  // don't allow. It uses these two when they are there.
  Object.assign(self, {
    ModuleFactory: factory,
    Module: { locateFile: () => wasm, print: () => {}, printErr: () => {} },
    importScripts: () => {},
  });
  // otherwise it would open the GPU in case that a model needs it
  Object.defineProperty(navigator, "gpu", { value: undefined });
  await litert.loadLiteRt("loaded-above.js");

  return new CpuDetector(litert, model, file);
}
