/** Runs the strong model on the GPU, through WebGPU. */
import type * as Ort from "onnxruntime-web";
import runtime from "onnxruntime-web/ort-wasm-simd-threaded.asyncify.wasm?url";
import { Detection } from "./boxes";
import { decodeQueries } from "./decode";
import {
  Detector,
  download,
  LoadError,
  Picture,
  pictureSize,
} from "./detector";
import { DetectionDevice, GpuModel, LoadRequest } from "./protocol";

/**
 * How far results may be from the right ones, relative to how much those vary.
 * Half precision alone causes a quarter of this.
 */
const MAX_DEVIATION = 0.1;

/** Scales a picture to planes of red, green and blue from 0 to 1. */
const SCALE_SHADER = /* wgsl */ `
struct Target {
  size: vec2u,
  // how many samples per direction make up a pixel, so that nothing is skipped
  samples: vec2u,
}

@group(0) @binding(0) var picture: texture_2d<f32>;
@group(0) @binding(1) var smoothly: sampler;
@group(0) @binding(2) var<storage, read_write> planes: array<f32>;
@group(0) @binding(3) var<uniform> goal: Target;

@compute @workgroup_size(8, 8)
fn main(@builtin(global_invocation_id) id: vec3u) {
  let size = goal.size;

  if (id.x >= size.x || id.y >= size.y) {
    return;
  }

  var color = vec3f(0.0);

  for (var y = 0u; y < goal.samples.y; y++) {
    for (var x = 0u; x < goal.samples.x; x++) {
      let inside = (vec2f(vec2u(x, y)) + 0.5) / vec2f(goal.samples);
      let place = (vec2f(id.xy) + inside) / vec2f(size);
      color += textureSampleLevel(picture, smoothly, place, 0.0).rgb;
    }
  }

  color /= f32(goal.samples.x * goal.samples.y);
  let pixel = id.y * size.x + id.x;
  let pixels = size.x * size.y;
  planes[pixel] = color.r;
  planes[pixel + pixels] = color.g;
  planes[pixel + pixels * 2u] = color.b;
}
`;

const MAX_SAMPLES = 4;

/** Prepares pictures on the GPU, so that they never have to leave it. */
class PictureInput {
  private readonly pipeline: GPUComputePipeline;
  private readonly sampler: GPUSampler;
  private readonly planes: GPUBuffer;
  private readonly target: GPUBuffer;
  private texture: GPUTexture | null = null;
  /** Not every browser can hand video frames to the GPU directly. */
  private needsBitmaps = false;

  constructor(
    private readonly gpu: GPUDevice,
    private readonly size: number,
  ) {
    this.pipeline = gpu.createComputePipeline({
      layout: "auto",
      compute: {
        module: gpu.createShaderModule({ code: SCALE_SHADER }),
        entryPoint: "main",
      },
    });
    this.sampler = gpu.createSampler({
      minFilter: "linear",
      magFilter: "linear",
    });
    this.planes = gpu.createBuffer({
      size: size * size * 3 * 4,
      usage: GPUBufferUsage.STORAGE | GPUBufferUsage.COPY_SRC,
    });
    this.target = gpu.createBuffer({
      size: 16,
      usage: GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST,
    });
  }

  /** Returns a buffer, which stays the same for all pictures. */
  async load(picture: Picture): Promise<GPUBuffer> {
    const texture = await this.upload(picture);
    const samples = (length: number) =>
      Math.min(MAX_SAMPLES, Math.max(1, Math.ceil(length / this.size / 2)));

    this.gpu.queue.writeBuffer(
      this.target,
      0,
      new Uint32Array([
        this.size,
        this.size,
        samples(texture.width),
        samples(texture.height),
      ]),
    );

    const encoder = this.gpu.createCommandEncoder();
    const pass = encoder.beginComputePass();
    pass.setPipeline(this.pipeline);
    pass.setBindGroup(
      0,
      this.gpu.createBindGroup({
        layout: this.pipeline.getBindGroupLayout(0),
        entries: [
          { binding: 0, resource: texture.createView() },
          { binding: 1, resource: this.sampler },
          { binding: 2, resource: { buffer: this.planes } },
          { binding: 3, resource: { buffer: this.target } },
        ],
      }),
    );
    const groups = Math.ceil(this.size / 8);
    pass.dispatchWorkgroups(groups, groups);
    pass.end();
    this.gpu.queue.submit([encoder.finish()]);
    return this.planes;
  }

  private async upload(picture: Picture): Promise<GPUTexture> {
    if (!this.needsBitmaps) {
      try {
        return this.copy(picture);
      } catch {
        this.needsBitmaps = true;
      }
    }

    const bitmap = await createImageBitmap(picture);

    try {
      return this.copy(bitmap);
    } finally {
      bitmap.close();
    }
  }

  private copy(picture: Picture): GPUTexture {
    const { width, height } = pictureSize(picture);

    if (this.texture?.width !== width || this.texture.height !== height) {
      this.texture?.destroy();
      this.texture = this.gpu.createTexture({
        size: [width, height],
        format: "rgba8unorm",
        usage:
          GPUTextureUsage.TEXTURE_BINDING |
          GPUTextureUsage.COPY_DST |
          GPUTextureUsage.RENDER_ATTACHMENT,
      });
    }

    this.gpu.queue.copyExternalImageToTexture(
      { source: picture },
      { texture: this.texture },
      [width, height],
    );
    return this.texture;
  }
}

class GpuDetector implements Detector {
  private readonly input: PictureInput;

  constructor(
    private readonly ort: typeof Ort,
    gpu: GPUDevice,
    private readonly session: Ort.InferenceSession,
    private readonly model: GpuModel,
    readonly device: DetectionDevice,
  ) {
    this.input = new PictureInput(gpu, model.size);
  }

  async detect(picture: Picture, minScore: number): Promise<Detection[]> {
    const { logits, pred_boxes: boxes } = await this.run(picture);
    return decodeQueries(logits, boxes, this.model.labels, minScore);
  }

  private async run(picture: Picture): Promise<Record<string, Float32Array>> {
    const { size } = this.model;
    const pixels = await this.input.load(picture);
    const tensor = this.ort.Tensor.fromGpuBuffer(pixels, {
      dataType: "float32",
      dims: [1, 3, size, size],
    });
    const outputs = await this.session.run({
      [this.session.inputNames[0]]: tensor,
    });

    return Object.fromEntries(
      Object.entries(outputs).map(([name, output]) => [
        name,
        (output as Ort.Tensor).data as Float32Array,
      ]),
    );
  }

  /** Whether the GPU gives the right answers to a known picture. */
  async isReliable(): Promise<boolean> {
    const picture = await createImageBitmap(checkPicture(this.model.size));
    const outputs = await this.run(picture);
    picture.close();

    return Object.entries(this.model.check).every(
      ([name, { length, samples }]) => {
        const sorted = Float32Array.from(outputs[name]).sort();
        return (
          sorted.length === length &&
          deviation(sorted, samples) <= MAX_DEVIATION
        );
      },
    );
  }
}

/** The same picture that docker/main/build_browser_models.py has made. */
function checkPicture(size: number): ImageData {
  const image = new ImageData(size, size);

  for (let y = 0, i = 0; y < size; y++) {
    for (let x = 0; x < size; x++, i += 4) {
      for (let color = 0; color < 3; color++) {
        image.data[i + color] =
          ((x * (color + 2) * 3 + y * (5 - color)) ^ ((x * y) >> (3 + color))) &
          255;
      }

      image.data[i + 3] = 255;
    }
  }

  return image;
}

/**
 * The average difference to evenly spread samples of the right values, relative
 * to how much those vary. Both are sorted, because devices may put equally good
 * results in another order.
 */
function deviation(sorted: Float32Array, expected: number[]): number {
  const mean =
    expected.reduce((sum, value) => sum + value, 0) / expected.length;
  let difference = 0;
  let spread = 0;

  expected.forEach((value, i) => {
    const place = Math.round((i * (sorted.length - 1)) / (expected.length - 1));
    difference += Math.abs(sorted[place] - value);
    spread += Math.abs(value - mean);
  });

  // broken GPUs like to answer with "not a number", which no comparison catches
  return Number.isFinite(difference) ? difference / spread : Infinity;
}

export async function loadGpuDetector(
  { model, baseUrl, allowSoftwareGpu }: LoadRequest & { device: "gpu" },
  onLost: (message: string) => void,
): Promise<Detector> {
  const powerPreference = "high-performance";
  const adapter = await navigator.gpu?.requestAdapter({ powerPreference });

  if (!adapter || (adapter.info.isFallbackAdapter && !allowSoftwareGpu)) {
    throw new LoadError("no-gpu", "The browser offers no GPU");
  }

  const ort = await import("onnxruntime-web/webgpu");
  ort.env.logLevel = "error";
  ort.env.wasm.numThreads = 1;
  ort.env.wasm.wasmPaths = { wasm: runtime };
  ort.env.webgpu.powerPreference = powerPreference;

  const files = adapter.features.has("shader-f16")
    ? [model.half_file, model.file]
    : [model.file];
  let error: unknown = null;

  for (const file of files) {
    try {
      const session = await ort.InferenceSession.create(
        await download(baseUrl + file),
        {
          executionProviders: [{ name: "webgpu", preferredLayout: "NHWC" }],
          graphOptimizationLevel: "all",
          logSeverityLevel: 3,
        },
      );
      // pictures have to be on the device that the runtime has opened
      const gpu: GPUDevice = await ort.env.webgpu.device;
      const detector = new GpuDetector(ort, gpu, session, model, {
        kind: "gpu",
        vendor: adapter.info.vendor || null,
        half: file === model.half_file,
      });

      if (await detector.isReliable()) {
        gpu.lost.then(({ message }) => onLost(message));
        return detector;
      }

      await session.release();
      error = new LoadError("wrong", "The GPU calculates wrong results");
    } catch (reason) {
      error = reason;
    }
  }

  throw error;
}
