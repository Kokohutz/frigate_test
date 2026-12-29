/** Finds out where everything goes between two pictures, on the GPU. */
import type * as Ort from "onnxruntime-web";
import runtime from "onnxruntime-web/ort-wasm-simd-threaded.asyncify.wasm?url";
import { openAdapter, POWER_PREFERENCE } from "@/lib/gpu/adapter";
import {
  MotionModel,
  MotionSize,
  SmoothFailure,
  StartRequest,
} from "./protocol";

/** How far results may be from the right ones, relative to how much those vary. */
const MAX_DEVIATION = 0.1;
/** The same as in docker/main/build_motion_model.py. */
const CHECK_MOVE = [6, 3];

/**
 * Milliseconds that two pictures may take for a size to be chosen. A camera has a new
 * one every 100 milliseconds or so, and there's other work for the GPU.
 */
const MAX_LOOK_TIME = 30;

/** After this many milliseconds, it's clear that the device is slow. */
const MAX_MEASURING = 500;

/** Part of the work is the same for all sizes, so larger ones take less per pixel. */
const LARGE_DISCOUNT = 0.5;

export class SmoothError extends Error {
  constructor(
    readonly failure: SmoothFailure,
    message: string,
  ) {
    super(message);
  }
}

/** The way of all pixels, halfway between two pictures. */
export type Motion = {
  /** From where to fetch each pixel in the first (xy) and second picture (zw). */
  flow: GPUTexture;
  /** How much the first picture counts, before the sigmoid function. */
  mask: GPUTexture;
};

/** The output has one plane after the other, textures want all of a pixel together. */
const UNPACK_SHADER = /* wgsl */ `
@group(0) @binding(0) var<storage, read> motion: array<f32>;
@group(0) @binding(1) var flow: texture_storage_2d<rgba16float, write>;
@group(0) @binding(2) var mask: texture_storage_2d<rgba16float, write>;

@compute @workgroup_size(8, 8)
fn main(@builtin(global_invocation_id) id: vec3u) {
  let size = textureDimensions(flow);

  if (id.x >= size.x || id.y >= size.y) {
    return;
  }

  let i = id.y * size.x + id.x;
  let n = size.x * size.y;
  textureStore(flow, id.xy, vec4f(
    motion[i], motion[i + n], motion[i + 2u * n], motion[i + 3u * n]
  ));
  textureStore(mask, id.xy, vec4f(motion[i + 4u * n], 0.0, 0.0, 1.0));
}
`;

export class MotionFinder {
  private readonly input: GPUBuffer;
  private readonly unpack: GPUComputePipeline;
  readonly width: number;
  readonly height: number;
  /** The runtime gives up the whole GPU once nothing is open any more. */
  isKept = false;

  private constructor(
    private readonly ort: typeof Ort,
    readonly gpu: GPUDevice,
    private readonly session: Ort.InferenceSession,
    private readonly size: MotionSize,
    isUpright: boolean,
  ) {
    this.width = isUpright ? size.height : size.width;
    this.height = isUpright ? size.width : size.height;
    this.input = gpu.createBuffer({
      size: this.planesSize * 2,
      usage:
        GPUBufferUsage.STORAGE |
        GPUBufferUsage.COPY_DST |
        GPUBufferUsage.COPY_SRC,
    });
    this.unpack = gpu.createComputePipeline({
      layout: "auto",
      compute: {
        module: gpu.createShaderModule({ code: UNPACK_SHADER }),
        entryPoint: "main",
      },
    });
  }

  static async create(
    ort: typeof Ort,
    file: ArrayBuffer,
    size: MotionSize,
    isUpright: boolean,
  ): Promise<MotionFinder> {
    const session = await ort.InferenceSession.create(file, {
      executionProviders: [{ name: "webgpu", preferredLayout: "NHWC" }],
      freeDimensionOverrides: {
        width: isUpright ? size.height : size.width,
        height: isUpright ? size.width : size.height,
      },
      preferredOutputLocation: "gpu-buffer",
      graphOptimizationLevel: "all",
      logSeverityLevel: 3,
    });
    // everything has to be on the device that the runtime has opened
    const gpu: GPUDevice = await ort.env.webgpu.device;
    return new MotionFinder(ort, gpu, session, size, isUpright);
  }

  /** How many bytes the colors of a picture have in this size. */
  get planesSize(): number {
    return this.width * this.height * 3 * 4;
  }

  createMotion(): Motion {
    const createTexture = () =>
      this.gpu.createTexture({
        size: [this.width, this.height],
        format: "rgba16float",
        usage:
          GPUTextureUsage.STORAGE_BINDING | GPUTextureUsage.TEXTURE_BINDING,
      });
    return { flow: createTexture(), mask: createTexture() };
  }

  /** @returns Milliseconds until the GPU was done */
  async find(
    first: GPUBuffer,
    second: GPUBuffer,
    goal: Motion,
  ): Promise<number> {
    const start = performance.now();
    const encoder = this.gpu.createCommandEncoder();
    const { planesSize } = this;
    encoder.copyBufferToBuffer(first, 0, this.input, 0, planesSize);
    encoder.copyBufferToBuffer(second, 0, this.input, planesSize, planesSize);
    this.gpu.queue.submit([encoder.finish()]);

    const output = await this.run();

    try {
      this.store(output.gpuBuffer as unknown as GPUBuffer, goal);
    } finally {
      output.dispose();
    }

    await this.gpu.queue.onSubmittedWorkDone();
    return performance.now() - start;
  }

  private async run(): Promise<Ort.Tensor> {
    const { Tensor } = this.ort;
    const { motion } = await this.session.run({
      pictures: Tensor.fromGpuBuffer(this.input, {
        dataType: "float32",
        dims: [1, 6, this.height, this.width],
      }),
      time: new Tensor("float32", [0.5], [1]),
    });
    return motion as Ort.Tensor;
  }

  private store(motion: GPUBuffer, { flow, mask }: Motion): void {
    const encoder = this.gpu.createCommandEncoder();
    const pass = encoder.beginComputePass();
    pass.setPipeline(this.unpack);
    pass.setBindGroup(
      0,
      this.gpu.createBindGroup({
        layout: this.unpack.getBindGroupLayout(0),
        entries: [
          { binding: 0, resource: { buffer: motion } },
          { binding: 1, resource: flow.createView() },
          { binding: 2, resource: mask.createView() },
        ],
      }),
    );
    pass.dispatchWorkgroups(
      Math.ceil(this.width / 8),
      Math.ceil(this.height / 8),
    );
    pass.end();
    this.gpu.queue.submit([encoder.finish()]);
  }

  /** Whether the GPU gives the right answer to known pictures. */
  async isReliable(): Promise<boolean> {
    this.gpu.queue.writeBuffer(
      this.input,
      0,
      checkPictures(this.width, this.height),
    );
    const output = await this.run();
    const values = (await output.getData()) as Float32Array;
    output.dispose();
    return deviation(values, this.size.check) <= MAX_DEVIATION;
  }

  /** Milliseconds for two pictures, once everything is warmed up. */
  async measure(): Promise<number> {
    const planes = this.gpu.createBuffer({
      size: this.planesSize,
      usage: GPUBufferUsage.COPY_SRC,
    });
    const motion = this.createMotion();
    const times: number[] = [];

    const start = performance.now();

    // a slow device shows that soon enough
    for (let i = 0; i < 4 && performance.now() - start < MAX_MEASURING; i++) {
      times.push(await this.find(planes, planes, motion));
    }

    planes.destroy();
    destroyMotion(motion);
    return Math.min(...times);
  }

  async close(): Promise<void> {
    if (this.isKept) {
      return;
    }

    this.input.destroy();
    await this.session.release();
  }
}

export function destroyMotion({ flow, mask }: Motion): void {
  flow.destroy();
  mask.destroy();
}

/** The same pictures that docker/main/build_motion_model.py has made. */
export function checkPictures(width: number, height: number): Float32Array {
  const pictures = new Float32Array(width * height * 6);
  let i = 0;

  for (const [moveX, moveY] of [[0, 0], CHECK_MOVE]) {
    for (let color = 0; color < 3; color++) {
      for (let y = 0; y < height; y++) {
        for (let x = 0; x < width; x++) {
          const u = x - moveX;
          const v = y - moveY;
          const pattern =
            Math.sin(u / 7 + color) * Math.cos(v / 9) +
            Math.sin((u + 2 * v) / 23);
          pictures[i++] = pattern / 4 + 0.5;
        }
      }
    }
  }

  return pictures;
}

/** The average difference to evenly spread samples, relative to how much they vary. */
export function deviation(values: Float32Array, expected: number[]): number {
  const mean =
    expected.reduce((sum, value) => sum + value, 0) / expected.length;
  let difference = 0;
  let spread = 0;

  expected.forEach((value, i) => {
    const place = Math.round((i * (values.length - 1)) / (expected.length - 1));
    difference += Math.abs(values[place] - value);
    spread += Math.abs(value - mean);
  });

  // broken GPUs like to answer with "not a number", which no comparison catches
  return Number.isFinite(difference) ? difference / spread : Infinity;
}

async function download(url: string): Promise<ArrayBuffer> {
  const response = await fetch(url);

  if (!response.ok) {
    throw new SmoothError("load", `${url} answered with ${response.status}`);
  }

  return await response.arrayBuffer();
}

/** Makes finders for pictures of any shape, as good as this device is fast. */
export class MotionFinders {
  private constructor(
    private readonly ort: typeof Ort,
    private readonly file: ArrayBuffer,
    /** From good to fast. */
    private readonly sizes: MotionSize[],
    private readonly isPatient: boolean,
    private readonly isCareful: boolean,
    /** For the smallest size, as that's what has been checked. */
    private readonly smallest: MotionFinder,
    /** Milliseconds that it takes for two pictures. */
    private readonly smallestTime: number,
  ) {
    smallest.isKept = true;
  }

  get gpu(): GPUDevice {
    return this.smallest.gpu;
  }

  static async load({
    model,
    baseUrl,
    isCareful,
    allowSoftwareGpu,
  }: StartRequest): Promise<MotionFinders> {
    const adapter = await openAdapter(allowSoftwareGpu);
    const ort = await import("onnxruntime-web/webgpu");
    ort.env.logLevel = "error";
    ort.env.wasm.numThreads = 1;
    ort.env.wasm.wasmPaths = { wasm: runtime };
    ort.env.webgpu.powerPreference = POWER_PREFERENCE;

    const sizes = [...model.sizes].reverse();
    let error: unknown = null;

    for (const file of filesFor(model, adapter)) {
      try {
        const content = await download(baseUrl + file);
        // the smallest is the quickest to check, and the others do the same steps
        const finder = await MotionFinder.create(
          ort,
          content,
          sizes[sizes.length - 1],
          false,
        );

        if (await finder.isReliable()) {
          return new MotionFinders(
            ort,
            content,
            sizes,
            allowSoftwareGpu,
            isCareful,
            finder,
            await finder.measure(),
          );
        }

        await finder.close();
        error = new SmoothError("wrong", "The GPU calculates wrong results");
      } catch (reason) {
        error = reason;
      }
    }

    throw error;
  }

  /**
   * @param than Has turned out to be too slow
   * @returns Null if this device is too slow for all of them
   */
  async findFast(
    isUpright: boolean,
    than: MotionFinder | null = null,
  ): Promise<MotionFinder | null> {
    const onlySmallest = this.isPatient || this.isCareful;

    for (const size of onlySmallest ? this.sizes.slice(-1) : this.sizes) {
      if (than && size.width * size.height >= than.width * than.height) {
        continue;
      }

      const isSmallest = size === this.sizes[this.sizes.length - 1];

      // Trying it would stop the GPU for a while, together with everything on screen
      if (!isSmallest && this.estimate(size) > MAX_LOOK_TIME) {
        continue;
      }

      if (isSmallest && !isUpright) {
        return this.smallest;
      }

      const finder = await MotionFinder.create(
        this.ort,
        this.file,
        size,
        isUpright,
      );

      // what the smallest one can do shows with the video itself
      if (isSmallest || (await finder.measure()) <= MAX_LOOK_TIME) {
        return finder;
      }

      await finder.close();
    }

    return null;
  }

  /** At least how many milliseconds a size takes. */
  private estimate({ width, height }: MotionSize): number {
    const { smallest, smallestTime } = this;
    const growth = (width * height) / (smallest.width * smallest.height);
    return smallestTime * Math.max(1, growth * LARGE_DISCOUNT);
  }

  /** Whether to go on although the device is too slow, for tests. */
  get acceptsAnySpeed(): boolean {
    return this.isPatient;
  }
}

function filesFor(model: MotionModel, adapter: GPUAdapter): string[] {
  return adapter.features.has("shader-f16")
    ? [model.half_file, model.file]
    : [model.file];
}
