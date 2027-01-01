/** Runs the strong model on the GPU, through WebGPU. */
import type * as Ort from "onnxruntime-web";
import runtime from "onnxruntime-web/ort-wasm-simd-threaded.asyncify.wasm?url";
import { openAdapter, POWER_PREFERENCE } from "@/lib/gpu/adapter";
import { Box, Detection, WHOLE } from "./boxes";
import { decodeQueries } from "./decode";
import { Detector, download, LoadError, Part, Picture } from "./detector";
import { GpuInput } from "./gpuInput";
import { DetectionDevice, GpuModelSize, LoadRequest } from "./protocol";
import { Size, withoutBorder } from "./sizes";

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
  private readonly input: GpuInput;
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
    this.input = new GpuInput(gpu, { width, height });
    this.inputs = {
      [session.inputNames[0]]: ort.Tensor.fromGpuBuffer(this.input.planes, {
        dataType: "float32",
        dims: [1, 3, height, width],
      }),
    };
    this.outputs = new Outputs(ort, gpu, session);
  }

  async detect(
    picture: Picture,
    parts: Part[],
    minScore: number,
  ): Promise<Detection[][]> {
    const found: Detection[][] = [];
    await this.input.open(picture);

    for (const { area } of parts) {
      const { room, values } = await this.run(area);
      found.push(
        withoutBorder(
          decodeQueries(
            values.logits,
            values.pred_boxes,
            this.labels,
            minScore,
          ),
          this.model,
          room,
        ),
      );
    }

    return found;
  }

  /** Let the model look at a part of the picture that is open. */
  private async run(area: Box) {
    const room = this.input.load(area);
    await this.session.run(this.inputs, this.outputs.tensors);
    return { room, values: await this.outputs.read() };
  }

  /**
   * Compares the GPU's answers to a known picture with the right ones.
   *
   * @returns How far the worst of them is off, relative to how much the right ones vary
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
      await this.input.open(blank);
      await this.run(WHOLE);
      await this.input.open(known);
      const { values } = await this.run(WHOLE);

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

      if (detector.device.deviation <= model.max_deviation) {
        gpu.lost.then(({ message }) => onLost(message));
        return detector;
      }

      error = new LoadError(
        "wrong",
        `The answers to a known picture are off by ${detector.device.deviation.toPrecision(2)}, more than ${model.max_deviation}`,
      );
    } catch (reason) {
      error = reason;
    }

    await session?.release().catch(() => undefined);
  }

  throw error;
}
