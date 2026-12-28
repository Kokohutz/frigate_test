/** Keeps the last pictures of a video on the GPU, large and small. */

export type Frame = {
  /** Seconds from the start of the video. */
  time: number;
  texture: GPUTexture;
  /** The colors in the size of the model, one plane after the other from 0 to 1. */
  planes: GPUBuffer;
};

/** What happened between two pictures. */
export type Change = "none" | "motion" | "cut";

const SHRINK_SHADER = /* wgsl */ `
struct Goal {
  size: vec2u,
  // how many samples per direction make up a pixel, so that nothing is skipped
  samples: vec2u,
}

@group(0) @binding(0) var picture: texture_2d<f32>;
@group(0) @binding(1) var smoothly: sampler;
@group(0) @binding(2) var<storage, read_write> planes: array<f32>;
@group(0) @binding(3) var<uniform> goal: Goal;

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

const COMPARE_SHADER = /* wgsl */ `
@group(0) @binding(0) var<storage, read> first: array<f32>;
@group(0) @binding(1) var<storage, read> second: array<f32>;
// how many pixels have changed, and by how much all of them together
@group(0) @binding(2) var<storage, read_write> result: array<atomic<u32>, 2>;

const NOISE = 0.04;

@compute @workgroup_size(64)
fn main(@builtin(global_invocation_id) id: vec3u) {
  let pixels = arrayLength(&first) / 3u;
  let i = id.x;

  if (i >= pixels) {
    return;
  }

  let a = vec3f(first[i], first[i + pixels], first[i + 2u * pixels]);
  let b = vec3f(second[i], second[i + pixels], second[i + 2u * pixels]);
  let difference = abs(a - b);
  let most = max(difference.r, max(difference.g, difference.b));

  if (most > NOISE) {
    atomicAdd(&result[0], 1u);
  }

  atomicAdd(&result[1], u32(most * 255.0));
}
`;

const MAX_SAMPLES = 4;

/** The part of all pixels that has to change to be more than noise. */
const MIN_MOVING = 0.0003;
/** If pixels change by this much on average, it's another scene. */
const CUT = 0.25;

export class FrameStore {
  private readonly shrink: GPUComputePipeline;
  private readonly compare: GPUComputePipeline;
  private readonly goal: GPUBuffer;
  private readonly result: GPUBuffer;
  private readonly answer: GPUBuffer;
  /** Not in use at the moment. */
  private readonly spare: Omit<Frame, "time">[] = [];
  /** Not every browser can hand video frames to the GPU directly. */
  private needsBitmaps = false;

  constructor(
    private readonly gpu: GPUDevice,
    readonly sampler: GPUSampler,
    private readonly width: number,
    private readonly height: number,
  ) {
    const createPipeline = (code: string) =>
      gpu.createComputePipeline({
        layout: "auto",
        compute: {
          module: gpu.createShaderModule({ code }),
          entryPoint: "main",
        },
      });
    this.shrink = createPipeline(SHRINK_SHADER);
    this.compare = createPipeline(COMPARE_SHADER);
    this.goal = gpu.createBuffer({
      size: 16,
      usage: GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST,
    });
    this.result = gpu.createBuffer({
      size: 8,
      usage:
        GPUBufferUsage.STORAGE |
        GPUBufferUsage.COPY_SRC |
        GPUBufferUsage.COPY_DST,
    });
    this.answer = gpu.createBuffer({
      size: 8,
      usage: GPUBufferUsage.MAP_READ | GPUBufferUsage.COPY_DST,
    });
  }

  /** @param picture Is closed afterwards */
  async add(picture: VideoFrame | ImageBitmap, time: number): Promise<Frame> {
    try {
      const frame = { time, ...(await this.upload(picture)) };
      this.fillPlanes(frame);
      return frame;
    } finally {
      picture.close();
    }
  }

  /** Give back a frame that isn't needed any more. */
  release({ texture, planes }: Frame): void {
    this.spare.push({ texture, planes });
  }

  async findChange(first: Frame, second: Frame): Promise<Change> {
    this.gpu.queue.writeBuffer(this.result, 0, new Uint32Array(2));
    const encoder = this.gpu.createCommandEncoder();
    const pass = encoder.beginComputePass();
    pass.setPipeline(this.compare);
    pass.setBindGroup(
      0,
      this.gpu.createBindGroup({
        layout: this.compare.getBindGroupLayout(0),
        entries: [first.planes, second.planes, this.result].map(
          (buffer, binding) => ({ binding, resource: { buffer } }),
        ),
      }),
    );
    const pixels = this.width * this.height;
    pass.dispatchWorkgroups(Math.ceil(pixels / 64));
    pass.end();
    encoder.copyBufferToBuffer(this.result, 0, this.answer, 0, 8);
    this.gpu.queue.submit([encoder.finish()]);

    await this.answer.mapAsync(GPUMapMode.READ);
    const [moving, total] = new Uint32Array(this.answer.getMappedRange());
    this.answer.unmap();

    if (total / pixels / 255 > CUT) {
      return "cut";
    }

    return moving / pixels < MIN_MOVING ? "none" : "motion";
  }

  close(): void {
    this.spare.forEach(destroyFrame);
    [this.goal, this.result, this.answer].forEach((buffer) => buffer.destroy());
  }

  private async upload(
    picture: VideoFrame | ImageBitmap,
  ): Promise<Omit<Frame, "time">> {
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

  private copy(picture: VideoFrame | ImageBitmap): Omit<Frame, "time"> {
    const { width, height } = sizeOf(picture);
    const goal = this.take(width, height);

    try {
      this.gpu.queue.copyExternalImageToTexture(
        { source: picture },
        { texture: goal.texture },
        [width, height],
      );
    } catch (error) {
      this.spare.push(goal);
      throw error;
    }

    return goal;
  }

  private take(width: number, height: number): Omit<Frame, "time"> {
    for (let spare = this.spare.pop(); spare; spare = this.spare.pop()) {
      if (spare.texture.width === width && spare.texture.height === height) {
        return spare;
      }

      destroyFrame(spare);
    }

    return {
      texture: this.gpu.createTexture({
        size: [width, height],
        format: "rgba8unorm",
        usage:
          GPUTextureUsage.TEXTURE_BINDING |
          GPUTextureUsage.COPY_DST |
          GPUTextureUsage.RENDER_ATTACHMENT,
      }),
      planes: this.gpu.createBuffer({
        size: this.width * this.height * 3 * 4,
        usage: GPUBufferUsage.STORAGE | GPUBufferUsage.COPY_SRC,
      }),
    };
  }

  private fillPlanes({ texture, planes }: Frame): void {
    const samples = (large: number, small: number) =>
      Math.min(MAX_SAMPLES, Math.max(1, Math.ceil(large / small / 2)));
    this.gpu.queue.writeBuffer(
      this.goal,
      0,
      new Uint32Array([
        this.width,
        this.height,
        samples(texture.width, this.width),
        samples(texture.height, this.height),
      ]),
    );
    const encoder = this.gpu.createCommandEncoder();
    const pass = encoder.beginComputePass();
    pass.setPipeline(this.shrink);
    pass.setBindGroup(
      0,
      this.gpu.createBindGroup({
        layout: this.shrink.getBindGroupLayout(0),
        entries: [
          { binding: 0, resource: texture.createView() },
          { binding: 1, resource: this.sampler },
          { binding: 2, resource: { buffer: planes } },
          { binding: 3, resource: { buffer: this.goal } },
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
}

export function sizeOf(picture: VideoFrame | ImageBitmap): {
  width: number;
  height: number;
} {
  return "displayWidth" in picture
    ? { width: picture.displayWidth, height: picture.displayHeight }
    : { width: picture.width, height: picture.height };
}

export function destroyFrame({ texture, planes }: Omit<Frame, "time">): void {
  texture.destroy();
  planes.destroy();
}
