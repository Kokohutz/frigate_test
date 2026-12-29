/** Runs the strong model on the GPU, through WebGPU. */
import type * as Ort from "onnxruntime-web";
import runtime from "onnxruntime-web/ort-wasm-simd-threaded.asyncify.wasm?url";
import { Detection } from "./boxes";
import { openAdapter, POWER_PREFERENCE } from "@/lib/gpu/adapter";
import { decodeQueries } from "./decode";
import {
  Detector,
  download,
  LoadError,
  Picture,
  pictureSize,
} from "./detector";
import { DetectionDevice, GpuModelSize, LoadRequest } from "./protocol";
import { Size, withoutBorder } from "./sizes";

/**
 * How far results may be from the right ones, relative to how much those vary.
 * Half precision alone causes a fifth of this.
 */
const MAX_DEVIATION = 0.1;

/**
 * How much a picture may be stretched to fill the input. The model has seen as much
 * before. The rest stays black, or people in the picture of a camera on a pole that
 * was turned on its side would be as wide as cars.
 */
const MAX_STRETCH = 4 / 3;

/** Scales a picture to planes of red, green and blue from 0 to 1. */
const SCALE_SHADER = /* wgsl */ `
struct Target {
  size: vec2u,
  // the part that the picture fills, from the upper left corner
  room: vec2u,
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

  if (id.x < goal.room.x && id.y < goal.room.y) {
    for (var y = 0u; y < goal.samples.y; y++) {
      for (var x = 0u; x < goal.samples.x; x++) {
        let inside = (vec2f(vec2u(x, y)) + 0.5) / vec2f(goal.samples);
        let place = (vec2f(id.xy) + inside) / vec2f(goal.room);
        color += textureSampleLevel(picture, smoothly, place, 0.0).rgb;
      }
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

/** The part of the input that a picture fills. */
function roomIn(input: Size, picture: Size): Size {
  const excess =
    (input.width * picture.height) / (input.height * picture.width);
  return {
    width: Math.round(input.width * Math.min(1, MAX_STRETCH / excess)),
    height: Math.round(input.height * Math.min(1, MAX_STRETCH * excess)),
  };
}

/** Prepares pictures on the GPU, so that they never have to leave it. */
class PictureInput {
  /** Where the result is, which stays the same for all pictures. */
  readonly planes: GPUBuffer;
  private readonly pipeline: GPUComputePipeline;
  private readonly sampler: GPUSampler;
  private readonly target: GPUBuffer;
  private texture: GPUTexture | null = null;
  /** Not every browser can hand video frames to the GPU directly. */
  private needsBitmaps = false;

  constructor(
    private readonly gpu: GPUDevice,
    private readonly size: Size,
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
      size: size.width * size.height * 3 * 4,
      usage: GPUBufferUsage.STORAGE | GPUBufferUsage.COPY_SRC,
    });
    this.target = gpu.createBuffer({
      size: 24,
      usage: GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST,
    });
  }

  /** Returns the part of the input that the picture fills. */
  async load(picture: Picture): Promise<Size> {
    const texture = await this.upload(picture);
    const { width, height } = this.size;
    const room = roomIn(this.size, texture);
    const samples = (length: number, goal: number) =>
      Math.min(MAX_SAMPLES, Math.max(1, Math.ceil(length / goal / 2)));

    this.gpu.queue.writeBuffer(
      this.target,
      0,
      new Uint32Array([
        width,
        height,
        room.width,
        room.height,
        samples(texture.width, room.width),
        samples(texture.height, room.height),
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
    pass.dispatchWorkgroups(Math.ceil(width / 8), Math.ceil(height / 8));
    pass.end();
    this.gpu.queue.submit([encoder.finish()]);
    return room;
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

/** Fetches everything that the model puts out with a single trip to the GPU. */
class Outputs {
  readonly tensors: Record<string, Ort.Tensor> = {};
  private readonly buffers: {
    name: string;
    buffer: GPUBuffer;
    offset: number;
  }[] = [];
  private readonly copy: GPUBuffer;

  constructor(
    ort: typeof Ort,
    private readonly gpu: GPUDevice,
    { outputMetadata }: Ort.InferenceSession,
  ) {
    let offset = 0;

    for (const output of outputMetadata) {
      if (!output.isTensor) {
        throw new Error(`${output.name} isn't a list of numbers`);
      }

      const dims = output.shape.map(Number);
      const size = dims.reduce((product, side) => product * side, 4);
      const buffer = gpu.createBuffer({
        size,
        usage: GPUBufferUsage.STORAGE | GPUBufferUsage.COPY_SRC,
      });
      this.buffers.push({ name: output.name, buffer, offset });
      this.tensors[output.name] = ort.Tensor.fromGpuBuffer(buffer, {
        dataType: "float32",
        dims,
      });
      offset += size;
    }

    this.copy = gpu.createBuffer({
      size: offset,
      usage: GPUBufferUsage.MAP_READ | GPUBufferUsage.COPY_DST,
    });
  }

  async read(): Promise<Record<string, Float32Array>> {
    const encoder = this.gpu.createCommandEncoder();

    for (const { buffer, offset } of this.buffers) {
      encoder.copyBufferToBuffer(buffer, 0, this.copy, offset, buffer.size);
    }

    this.gpu.queue.submit([encoder.finish()]);
    await this.copy.mapAsync(GPUMapMode.READ);
    const values = this.copy.getMappedRange().slice(0);
    this.copy.unmap();

    return Object.fromEntries(
      this.buffers.map(({ name, buffer, offset }) => [
        name,
        new Float32Array(values, offset, buffer.size / 4),
      ]),
    );
  }
}

class GpuDetector implements Detector {
  private readonly input: PictureInput;
  private readonly inputs: Record<string, Ort.Tensor>;
  private readonly outputs: Outputs;

  constructor(
    ort: typeof Ort,
    gpu: GPUDevice,
    private readonly session: Ort.InferenceSession,
    private readonly model: GpuModelSize,
    private readonly labels: Record<number, string>,
    readonly device: DetectionDevice,
  ) {
    const { width, height } = model;
    this.input = new PictureInput(gpu, { width, height });
    this.inputs = {
      [session.inputNames[0]]: ort.Tensor.fromGpuBuffer(this.input.planes, {
        dataType: "float32",
        dims: [1, 3, height, width],
      }),
    };
    this.outputs = new Outputs(ort, gpu, session);
  }

  async detect(picture: Picture, minScore: number): Promise<Detection[]> {
    const { room, values } = await this.run(picture);
    return withoutBorder(
      decodeQueries(values.logits, values.pred_boxes, this.labels, minScore),
      this.model,
      room,
    );
  }

  private async run(picture: Picture) {
    const room = await this.input.load(picture);
    await this.session.run(this.inputs, this.outputs.tensors);
    return { room, values: await this.outputs.read() };
  }

  /**
   * Compares the GPU's answers to a known picture with the right ones.
   *
   * @returns How far the worst of them is off, see MAX_DEVIATION
   */
  async test(): Promise<number> {
    const { width, height, check } = this.model;
    const [blank, known] = await Promise.all([
      createImageBitmap(new ImageData(width, height)),
      createImageBitmap(checkPicture(this.model)),
    ]);

    try {
      // the GPU only repeats what it did for the first picture, which has to work with
      // others as well
      await this.run(blank);
      const { values } = await this.run(known);

      return Math.max(
        ...Object.entries(check).map(([name, { length, samples }]) =>
          values[name].length === length
            ? deviation(values[name].slice().sort(), samples)
            : Infinity,
        ),
      );
    } finally {
      blank.close();
      known.close();
    }
  }
}

/**
 * The same picture that docker/main/build_browser_models.py has made: blocks of 16 pixels
 * in all kinds of colors. With finer patterns, the strongest model can't make up its mind,
 * and tiny differences would change its answers.
 */
function checkPicture({ width, height }: Size): ImageData {
  const image = new ImageData(width, height);

  for (let y = 0, i = 0; y < height; y++) {
    for (let x = 0; x < width; x++, i += 4) {
      for (let color = 0; color < 3; color++) {
        const column = x >> 4;
        const row = y >> 4;
        image.data[i + color] =
          ((column * (color + 2) * 37 + row * (5 - color) * 53) ^
            (column * row * 11)) &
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
  { model, labels, baseUrl, allowSoftwareGpu }: LoadRequest & { device: "gpu" },
  onLost: (message: string) => void,
): Promise<Detector> {
  const adapter = await openAdapter(allowSoftwareGpu);
  const ort = await import("onnxruntime-web/webgpu");
  ort.env.logLevel = "error";
  ort.env.wasm.numThreads = 1;
  ort.env.wasm.wasmPaths = { wasm: runtime };
  ort.env.webgpu.powerPreference = POWER_PREFERENCE;

  const files = adapter.features.has("shader-f16")
    ? [model.half_file, model.file]
    : [model.file];
  const attempts = files.flatMap((file) =>
    // Repeating what the GPU did for the first picture saves the CPU preparing the
    // same hundreds of steps for each one. Not every browser may manage that
    [true, false].map((enableGraphCapture) => ({ file, enableGraphCapture })),
  );
  let error: unknown = null;

  for (const { file, enableGraphCapture } of attempts) {
    let session: Ort.InferenceSession | null = null;

    try {
      session = await ort.InferenceSession.create(
        await download(baseUrl + file),
        {
          executionProviders: [{ name: "webgpu", preferredLayout: "NHWC" }],
          graphOptimizationLevel: "all",
          preferredOutputLocation: "gpu-buffer",
          enableGraphCapture,
          logSeverityLevel: 3,
        },
      );
      // pictures have to be on the device that the runtime has opened
      const gpu: GPUDevice = await ort.env.webgpu.device;
      const detector = new GpuDetector(ort, gpu, session, model, labels, {
        kind: "gpu",
        vendor: adapter.info.vendor || null,
        half: file === model.half_file,
        size: { width: model.width, height: model.height },
        deviation: null,
      });
      detector.device.deviation = await detector.test();

      if (detector.device.deviation <= MAX_DEVIATION) {
        gpu.lost.then(({ message }) => onLost(message));
        return detector;
      }

      error = new LoadError(
        "wrong",
        `The answers to a known picture are off by ${detector.device.deviation.toPrecision(2)}, more than ${MAX_DEVIATION}`,
      );
    } catch (reason) {
      error = reason;
    }

    await session?.release().catch(() => undefined);
  }

  throw error;
}
