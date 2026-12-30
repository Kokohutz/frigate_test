/** Scales pictures to what a model wants, on the GPU, so that they never leave it. */
import { Box, WHOLE } from "./boxes";
import { Picture, pictureSize } from "./detector";
import { Size } from "./sizes";

/**
 * How much a picture may be stretched to fill the input. The model has seen as much
 * before. The rest stays black, or people in the picture of a camera on a pole that
 * was turned on its side would be as wide as cars.
 */
const MAX_STRETCH = 4 / 3;

/**
 * Where the pixels come from: a copy of the picture, or the memory that the browser has
 * decoded a video to. With 4K, a copy is 33 MB, most of which nobody ever looks at.
 */
const KINDS = {
  copy: {
    type: "texture_2d<f32>",
    sample: "textureSampleLevel(picture, smoothly, place, 0.0)",
  },
  video: {
    type: "texture_external",
    sample: "textureSampleBaseClampToEdge(picture, smoothly, place)",
  },
};

type Kind = keyof typeof KINDS;

/** Scales a part of a picture to planes of red, green and blue from 0 to 1. */
const scaleShader = ({ type, sample }: (typeof KINDS)[Kind]) => /* wgsl */ `
struct Goal {
  size: vec2u,
  // the part that the picture fills, from the upper left corner
  room: vec2u,
  // how many samples per direction make up a pixel, so that nothing is skipped
  samples: vec2u,
  // which part of the picture it is
  corner: vec2f,
  extent: vec2f,
}

@group(0) @binding(0) var picture: ${type};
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

  if (id.x < goal.room.x && id.y < goal.room.y) {
    for (var y = 0u; y < goal.samples.y; y++) {
      for (var x = 0u; x < goal.samples.x; x++) {
        let inside = (vec2f(vec2u(x, y)) + 0.5) / vec2f(goal.samples);
        let share = (vec2f(id.xy) + inside) / vec2f(goal.room);
        let place = goal.corner + share * goal.extent;
        color += ${sample}.rgb;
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

const GOAL_SIZE = 40;
const MAX_SAMPLES = 4;

/**
 * How far off the direct way may be, relative to how much there is to see. Browsers may
 * have slightly different ideas of colors, but a black picture is off by more than half.
 */
const MAX_DIFFERENCE = 0.2;
/** Pictures with less contrast than this don't tell anything. */
const MIN_CONTRAST = 0.02;
/** The lower right corner, which shows whether the direct way also works for parts. */
const TEST_PART: Box = [0.6, 0.55, 1, 1];

/** A picture that the GPU can read. */
type Source = {
  pipeline: GPUComputePipeline;
  resource: GPUTextureView | GPUExternalTexture;
  size: Size;
};

/** The part of the input that a picture fills. */
function roomIn(input: Size, picture: Size): Size {
  const excess =
    (input.width * picture.height) / (input.height * picture.width);
  return {
    width: Math.round(input.width * Math.min(1, MAX_STRETCH / excess)),
    height: Math.round(input.height * Math.min(1, MAX_STRETCH * excess)),
  };
}

export class GpuInput {
  /** Where the result is, which stays the same for all pictures. */
  readonly planes: GPUBuffer;
  private readonly pipelines: Partial<Record<Kind, GPUComputePipeline>> = {};
  private readonly sampler: GPUSampler;
  private readonly goal: GPUBuffer;
  private texture: GPUTexture | null = null;
  private source: Source | null = null;
  /** Not every browser can hand video frames to the GPU. */
  private needsBitmaps = false;
  /** For which sizes of videos the GPU reads them correctly where they are. */
  private readonly isDirect = new Map<string, boolean>();

  constructor(
    private readonly gpu: GPUDevice,
    private readonly size: Size,
  ) {
    this.sampler = gpu.createSampler({
      minFilter: "linear",
      magFilter: "linear",
    });
    this.planes = gpu.createBuffer({
      size: size.width * size.height * 3 * 4,
      usage:
        GPUBufferUsage.STORAGE |
        GPUBufferUsage.COPY_SRC |
        GPUBufferUsage.COPY_DST,
    });
    this.goal = gpu.createBuffer({
      size: GOAL_SIZE,
      usage: GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST,
    });
  }

  /** @param picture Has to stay open as long as parts of it are loaded */
  async open(picture: Picture): Promise<void> {
    this.source =
      (await this.openDirectly(picture)) ?? (await this.openCopy(picture));
  }

  /**
   * Scale a part of the picture to the size of the model.
   *
   * @returns The part of the input that it fills
   */
  load(area: Box): Size {
    return this.scale(this.source!, area);
  }

  private scale({ pipeline, resource, size }: Source, area: Box): Size {
    const { width, height } = this.size;
    const [left, top, right, bottom] = area;
    const part = {
      width: size.width * (right - left),
      height: size.height * (bottom - top),
    };
    const room = roomIn(this.size, part);
    const samples = (length: number, goal: number) =>
      Math.min(MAX_SAMPLES, Math.max(1, Math.ceil(length / goal / 2)));
    const goal = new ArrayBuffer(GOAL_SIZE);
    new Uint32Array(goal, 0, 6).set([
      width,
      height,
      room.width,
      room.height,
      samples(part.width, room.width),
      samples(part.height, room.height),
    ]);
    new Float32Array(goal, 24, 4).set([left, top, right - left, bottom - top]);
    this.gpu.queue.writeBuffer(this.goal, 0, goal);

    const encoder = this.gpu.createCommandEncoder();
    const pass = encoder.beginComputePass();
    pass.setPipeline(pipeline);
    pass.setBindGroup(
      0,
      this.gpu.createBindGroup({
        layout: pipeline.getBindGroupLayout(0),
        entries: [
          { binding: 0, resource },
          { binding: 1, resource: this.sampler },
          { binding: 2, resource: { buffer: this.planes } },
          { binding: 3, resource: { buffer: this.goal } },
        ],
      }),
    );
    pass.dispatchWorkgroups(Math.ceil(width / 8), Math.ceil(height / 8));
    pass.end();
    this.gpu.queue.submit([encoder.finish()]);
    return room;
  }

  private async openPipeline(kind: Kind): Promise<GPUComputePipeline> {
    return (this.pipelines[kind] ??= await this.gpu.createComputePipelineAsync({
      layout: "auto",
      compute: {
        module: this.gpu.createShaderModule({
          code: scaleShader(KINDS[kind]),
        }),
        entryPoint: "main",
      },
    }));
  }

  /**
   * Read a video frame where it is. Whether that works depends on the browser, the
   * system and the kind of video, so the first picture of each size shows it.
   *
   * @returns Null if it takes a copy
   */
  private async openDirectly(picture: Picture): Promise<Source | null> {
    if (!("displayWidth" in picture)) {
      return null;
    }

    const size = pictureSize(picture);
    const key = `${size.width}x${size.height}`;
    const isKnown = this.isDirect.has(key);

    if (this.isDirect.get(key) === false) {
      return null;
    }

    try {
      const source: Source = {
        pipeline: await this.openPipeline("video"),
        resource: this.gpu.importExternalTexture({ source: picture }),
        size,
      };

      if (isKnown) {
        return source;
      }

      const isRight = await this.isRight(source, await this.openCopy(picture));

      if (isRight !== null) {
        this.isDirect.set(key, isRight);
      }

      return isRight ? source : null;
    } catch {
      this.isDirect.set(key, false);
      return null;
    }
  }

  /**
   * Whether the GPU sees the same as in a copy of the picture.
   *
   * @returns Null if there's too little to see in this one
   */
  private async isRight(source: Source, copy: Source): Promise<boolean | null> {
    this.gpu.pushErrorScope("validation");
    let isRight: boolean | null = null;

    try {
      for (const area of [WHOLE, TEST_PART]) {
        const room = this.scale(copy, area);
        const expected = await this.take();
        this.scale(source, area);
        const difference = differenceIn(
          await this.take(),
          expected,
          this.size,
          room,
        );

        if (difference !== null) {
          isRight = difference <= MAX_DIFFERENCE;
        }

        if (isRight === false) {
          break;
        }
      }
    } finally {
      if (await this.gpu.popErrorScope()) {
        isRight = false;
      }
    }

    return isRight;
  }

  /** Get what was loaded, and leave nothing behind that could pass for the next one. */
  private async take(): Promise<Float32Array> {
    const { size } = this.planes;
    const copy = this.gpu.createBuffer({
      size,
      usage: GPUBufferUsage.MAP_READ | GPUBufferUsage.COPY_DST,
    });

    try {
      const encoder = this.gpu.createCommandEncoder();
      encoder.copyBufferToBuffer(this.planes, 0, copy, 0, size);
      encoder.clearBuffer(this.planes);
      this.gpu.queue.submit([encoder.finish()]);
      await copy.mapAsync(GPUMapMode.READ);
      return new Float32Array(copy.getMappedRange().slice(0));
    } finally {
      copy.destroy();
    }
  }

  private async openCopy(picture: Picture): Promise<Source> {
    const texture = await this.upload(picture);
    return {
      pipeline: await this.openPipeline("copy"),
      resource: texture.createView(),
      size: texture,
    };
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

/**
 * How much two pictures differ on average, relative to how much there is to see.
 *
 * @param room The part of them that matters
 * @returns Null if there's next to nothing to see
 */
export function differenceIn(
  found: Float32Array,
  expected: Float32Array,
  { width, height }: Size,
  room: Size,
): number | null {
  const places: number[] = [];

  for (let plane = 0; plane < 3; plane++) {
    for (let y = 1; y < room.height; y += 4) {
      for (let x = 1; x < room.width; x += 4) {
        places.push((plane * height + y) * width + x);
      }
    }
  }

  const average = (value: (place: number) => number) =>
    places.reduce((sum, place) => sum + value(place), 0) / places.length;
  const mean = average((place) => expected[place]);
  const contrast = average((place) => Math.abs(expected[place] - mean));

  return contrast < MIN_CONTRAST
    ? null
    : average((place) => Math.abs(found[place] - expected[place])) / contrast;
}
