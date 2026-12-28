/** Draws any moment between two pictures. */
import { Motion } from "./model";

/**
 * Everything goes its way at an even speed, so the ways for the middle also lead to
 * any other moment. Close to one of the pictures, that one counts more, so that the
 * video itself is shown whenever it has a picture.
 */
const SHADER = /* wgsl */ `
struct Moment {
  // the size of the motion, in pixels
  size: vec2f,
  // from 0 at the first picture to 1 at the second one
  time: f32,
}

@group(0) @binding(0) var smoothly: sampler;
@group(0) @binding(1) var<uniform> moment: Moment;
@group(0) @binding(2) var first: texture_2d<f32>;
@group(0) @binding(3) var second: texture_2d<f32>;
@group(0) @binding(4) var flow: texture_2d<f32>;
@group(0) @binding(5) var mask: texture_2d<f32>;

struct Corner {
  @builtin(position) position: vec4f,
  @location(0) place: vec2f,
}

@vertex
fn corner(@builtin(vertex_index) i: u32) -> Corner {
  // one triangle that is larger than the picture
  let place = vec2f(f32((i << 1u) & 2u), f32(i & 2u));
  return Corner(vec4f(place * vec2f(2.0, -2.0) + vec2f(-1.0, 1.0), 0.0, 1.0), place);
}

@fragment
fn between(@location(0) place: vec2f) -> @location(0) vec4f {
  let time = moment.time;
  let way = textureSampleLevel(flow, smoothly, place, 0.0) / moment.size.xyxy;
  let share = 1.0 / (1.0 + exp(-textureSampleLevel(mask, smoothly, place, 0.0).r));
  let a = textureSampleLevel(first, smoothly, place + way.xy * 2.0 * time, 0.0);
  let b = textureSampleLevel(second, smoothly, place + way.zw * 2.0 * (1.0 - time), 0.0);
  let of_first = share * (1.0 - time);
  let of_second = (1.0 - share) * time;
  return vec4f(mix(a.rgb, b.rgb, of_second / max(of_first + of_second, 0.0001)), 1.0);
}

@fragment
fn copy(@location(0) place: vec2f) -> @location(0) vec4f {
  return vec4f(textureSampleLevel(first, smoothly, place, 0.0).rgb, 1.0);
}
`;

/** Nobody sees more than that, and it saves a lot of work with large videos. */
const MAX_WIDTH = 2560;

export class Painter {
  private readonly context: GPUCanvasContext;
  private readonly between: GPURenderPipeline;
  private readonly single: GPURenderPipeline;
  private readonly moment: GPUBuffer;

  constructor(
    private readonly gpu: GPUDevice,
    private readonly canvas: OffscreenCanvas,
    private readonly sampler: GPUSampler,
  ) {
    const format = navigator.gpu.getPreferredCanvasFormat();
    this.context = canvas.getContext("webgpu") as GPUCanvasContext;
    this.context.configure({ device: gpu, format, alphaMode: "opaque" });
    const module = gpu.createShaderModule({ code: SHADER });
    const createPipeline = (entryPoint: string) =>
      gpu.createRenderPipeline({
        layout: "auto",
        vertex: { module, entryPoint: "corner" },
        fragment: { module, entryPoint, targets: [{ format }] },
      });
    this.between = createPipeline("between");
    this.single = createPipeline("copy");
    this.moment = gpu.createBuffer({
      size: 16,
      usage: GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST,
    });
  }

  /** Draw a picture of the video as it is. */
  drawPicture(picture: GPUTexture): void {
    this.draw(this.single, picture, [
      { binding: 0, resource: this.sampler },
      { binding: 2, resource: picture.createView() },
    ]);
  }

  /** @param time From 0 at the first picture to 1 at the second one */
  drawBetween(
    first: GPUTexture,
    second: GPUTexture,
    { flow, mask }: Motion,
    time: number,
  ): void {
    this.gpu.queue.writeBuffer(
      this.moment,
      0,
      new Float32Array([flow.width, flow.height, time, 0]),
    );
    this.draw(this.between, first, [
      { binding: 0, resource: this.sampler },
      { binding: 1, resource: { buffer: this.moment } },
      { binding: 2, resource: first.createView() },
      { binding: 3, resource: second.createView() },
      { binding: 4, resource: flow.createView() },
      { binding: 5, resource: mask.createView() },
    ]);
  }

  private draw(
    pipeline: GPURenderPipeline,
    { width, height }: GPUTexture,
    entries: GPUBindGroupEntry[],
  ): void {
    const scale = Math.min(1, MAX_WIDTH / width);
    const size = [width, height].map((side) => Math.round(side * scale));

    if (this.canvas.width !== size[0] || this.canvas.height !== size[1]) {
      [this.canvas.width, this.canvas.height] = size;
    }

    const encoder = this.gpu.createCommandEncoder();
    const pass = encoder.beginRenderPass({
      colorAttachments: [
        {
          view: this.context.getCurrentTexture().createView(),
          loadOp: "clear",
          storeOp: "store",
        },
      ],
    });
    pass.setPipeline(pipeline);
    pass.setBindGroup(
      0,
      this.gpu.createBindGroup({
        layout: pipeline.getBindGroupLayout(0),
        entries,
      }),
    );
    pass.draw(3);
    pass.end();
    this.gpu.queue.submit([encoder.finish()]);
  }
}
