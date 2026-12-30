/**
 * Runs the server's light model on the CPU, with the runtime it was made for.
 *
 * It's five times as fast as ONNX Runtime's version for CPUs, but the only way to
 * use another input size is to write it into the model's file.
 */
import type * as LiteRt from "@litertjs/core";
import runtime from "@litertjs/core/wasm/litert_wasm_internal.wasm?url";
import compatibleRuntime from "@litertjs/core/wasm/litert_wasm_compat_internal.wasm?url";
import { Box, combineScales, Detection, dropGroups, dropParts } from "./boxes";
import { CpuInput } from "./cpuInput";
import { decodeQuantizedAnchors, makeAnchors, MAX_OVERLAP } from "./decode";
import { Detector, download, Picture, pictureSize } from "./detector";
import { CpuModel, LoadRequest } from "./protocol";
import { chooseSizes, roomFor, Size, withoutBorder } from "./sizes";

/**
 * The model was made for pictures of 320 pixels. In larger ones, it's wrong about
 * most objects that are larger than this, so they are left to the small version.
 */
const MAX_OBJECT_SIDE = 240;

/**
 * Each size needs its own copy of the model, and making one takes longer than a look.
 */
const MAX_COPIES = 10;

class CpuDetector implements Detector {
  readonly device = {
    kind: "cpu",
    vendor: null,
    half: false,
    size: null,
    deviation: null,
  } as const;

  private readonly input = new CpuInput();
  private readonly copies = new Map<string, LiteRt.CompiledModel>();
  /** Milliseconds per pixel, a cautious guess until it's measured. */
  private pace = 0.0005;

  constructor(
    private readonly litert: typeof LiteRt,
    private readonly model: CpuModel,
    private readonly file: ArrayBuffer,
  ) {}

  async detect(
    picture: Picture,
    areas: Box[],
    minScore: number,
    budget: number | null,
  ): Promise<Detection[][]> {
    const { width, height } = pictureSize(picture);
    const found: Detection[][] = [];
    await this.input.open(picture);

    for (const area of areas) {
      const [left, top, right, bottom] = area;
      const part = {
        width: width * (right - left),
        height: height * (bottom - top),
      };
      const sizes = chooseSizes(part, this.pace, budget);
      found.push(await this.lookAt(area, sizes, minScore));
    }

    return found;
  }

  /** Look at a part of the picture that is open, in one or more sizes. */
  private async lookAt(
    area: Box,
    sizes: Size[],
    minScore: number,
  ): Promise<Detection[]> {
    const scales: Detection[][] = [];

    for (const size of sizes) {
      const found = await this.look(area, size, minScore);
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

    const found = scales.reduce((fine, coarse) =>
      combineScales(fine, coarse, MAX_OVERLAP),
    );
    return dropParts(dropGroups(found));
  }

  private async look(
    area: Box,
    size: Size,
    minScore: number,
  ): Promise<Detection[]> {
    const room = roomFor(size);
    const { width, height } = room;
    const { model, isNew } = await this.copyFor(room);
    const start = performance.now();
    const input = new this.litert.Tensor(this.input.load(area, size, room), [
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

      return withoutBorder(
        decodeQuantizedAnchors(
          boxes,
          scores,
          this.model,
          makeAnchors(height, width),
          minScore,
        ),
        room,
        size,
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
