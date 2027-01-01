/**
 * Draws a part of a picture larger and sharper than browsers do. Runs on the GPU with
 * WebGL 2, which also exists where browsers don't offer WebGPU.
 *
 * If there's time for it, a small network first makes the brightness twice as large. It
 * has learned how edges look before a camera has shrunk and compressed them. It only
 * draws what's in the picture, and never adds anything.
 */
import { isSimulated } from "@/lib/gpu/trouble";
import { COVER, finish, firstLayer, lastLayer, middleLayer } from "./shaders";

/** A network of 3 × 3 convolutions. */
export type Network = {
  channels: number;
  /** In the order in which the shaders take them, with the bias at the end. */
  layers: Float32Array[];
};

/** A part of the picture, in its own pixels. */
export type Part = { x: number; y: number; width: number; height: number };

export type Size = { width: number; height: number };

/** Anything that the browser can show. */
export type PictureSource = HTMLVideoElement | HTMLCanvasElement | ImageBitmap;

type Program = {
  program: WebGLProgram;
  /** Where its variables are. */
  at: (name: string) => WebGLUniformLocation | null;
};

/** Textures are made a little larger, as the part in view changes all the time. */
const TEXTURE_STEP = 64;

/** How often to ask the GPU whether it's done, in milliseconds. */
const ASK_INTERVAL = 2;

const roundUp = (value: number) =>
  Math.ceil(value / TEXTURE_STEP) * TEXTURE_STEP;

type Programs = {
  first: Program;
  middle: Program;
  last: Program;
  smart: Program;
  simple: Program;
};

export class Enlarger {
  private readonly weights: WebGLBuffer[];
  private readonly picture: WebGLTexture;
  /** How large the picture is. */
  size: Size = { width: 0, height: 0 };
  /** What the network writes to: features, more features, and the result. */
  private targets: { buffer: WebGLFramebuffer; textures: WebGLTexture[] }[] =
    [];
  private targetSize: Size = { width: 0, height: 0 };
  /** The part that the network has enlarged, null if there's none of this picture. */
  private done: Part | null = null;

  private constructor(
    private readonly canvas: HTMLCanvasElement,
    private readonly gl: WebGL2RenderingContext,
    private readonly network: Network,
    private readonly programs: Programs,
  ) {
    this.weights = network.layers.map((numbers) => {
      const buffer = gl.createBuffer();
      gl.bindBuffer(gl.UNIFORM_BUFFER, buffer);
      gl.bufferData(gl.UNIFORM_BUFFER, numbers, gl.STATIC_DRAW);
      return buffer;
    });
    this.picture = this.createTexture(gl.LINEAR);
  }

  /**
   * @param canvas What to draw on
   * @param allowSoftware Also if the browser only pretends to have a GPU, which is
   *   much too slow for anything but tests
   * @throws If there's no GPU that can do it
   */
  static async open(
    canvas: HTMLCanvasElement,
    network: Network,
    allowSoftware = false,
  ): Promise<Enlarger> {
    const gl = canvas.getContext("webgl2", {
      antialias: false,
      depth: false,
      failIfMajorPerformanceCaveat: !allowSoftware,
    });

    if (!gl) {
      throw new Error("There's no GPU for WebGL 2");
    }

    try {
      // browsers can be told to take the CPU for a GPU
      if (!allowSoftware && isSimulated(gl)) {
        throw new Error("That GPU is only simulated");
      }

      const programs = await build(gl, network.channels);
      return new Enlarger(canvas, gl, network, programs);
    } catch (error) {
      release(gl);
      throw error;
    }
  }

  /** Whether the GPU can take a picture of that size. */
  fits({ width, height }: Size): boolean {
    const { gl } = this;
    return Math.max(width, height) <= gl.getParameter(gl.MAX_TEXTURE_SIZE);
  }

  /** Take over the picture that the source shows right now. */
  load(source: PictureSource, size: Size): void {
    const { gl } = this;
    gl.bindTexture(gl.TEXTURE_2D, this.picture);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, source);
    this.size = size;
    this.done = null;
  }

  /**
   * Draw a part of the picture so that it covers the whole canvas.
   *
   * @param isSmart Whether to take the network for it
   */
  draw(part: Part, isSmart: boolean): void {
    const { gl, canvas, picture, size } = this;

    if (isSmart && !(this.done && includes(this.done, part))) {
      this.enlarge(part);
    }

    const { program, at } = this.programs[isSmart ? "smart" : "simple"];
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.viewport(0, 0, canvas.width, canvas.height);
    gl.useProgram(program);
    this.show(0, picture, at("picture"));
    gl.uniform2f(at("pictureSize"), size.width, size.height);
    gl.uniform4f(at("part"), part.x, part.y, part.width, part.height);
    gl.uniform2f(at("size"), canvas.width, canvas.height);

    if (isSmart) {
      this.show(1, this.targets[2].textures[0], at("larger"));
      const { x, y } = this.withMargin(this.done!);
      gl.uniform2f(at("origin"), x, y);
    }

    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }

  /**
   * Wait until everything is drawn.
   *
   * @returns How long that took, in milliseconds
   */
  async finish(): Promise<number> {
    const { gl } = this;
    const start = performance.now();
    const fence = gl.fenceSync(gl.SYNC_GPU_COMMANDS_COMPLETE, 0);
    gl.flush();

    while (
      fence &&
      !gl.isContextLost() &&
      gl.getSyncParameter(fence, gl.SYNC_STATUS) !== gl.SIGNALED
    ) {
      // browsers only look after it between two tasks
      await sleep(ASK_INTERVAL);
    }

    gl.deleteSync(fence);
    return performance.now() - start;
  }

  /** Give everything back at once, as there can only be a few of these on a page. */
  close(): void {
    release(this.gl);
  }

  /** Let the network make a part of the picture twice as large. */
  private enlarge(part: Part): void {
    const { gl, network, weights, programs, picture, size } = this;
    this.done = toPixels(part);
    const { x, y, width, height } = this.withMargin(this.done);
    this.makeRoom({ width, height });
    gl.viewport(0, 0, width, height);
    const textures = network.channels / 4;
    const readPicture = ({ at }: Program) => {
      this.show(0, picture, at("picture"));
      gl.uniform2i(at("origin"), x, y);
      gl.uniform2i(at("last"), size.width - 1, size.height - 1);
    };

    weights.forEach((buffer, i) => {
      const isLast = i === weights.length - 1;
      const layer = programs[i === 0 ? "first" : isLast ? "last" : "middle"];
      const target = this.targets[isLast ? 2 : i % 2];
      gl.bindFramebuffer(gl.FRAMEBUFFER, target.buffer);
      gl.useProgram(layer.program);
      gl.bindBufferBase(gl.UNIFORM_BUFFER, 0, buffer);

      if (i === 0 || isLast) {
        readPicture(layer);
      }

      if (i > 0) {
        const { textures: features } = this.targets[(i - 1) % 2];
        features.forEach((texture, k) => this.show(k + 1, texture, null));
        gl.uniform1iv(
          layer.at("features"),
          [...Array(textures).keys()].map((k) => k + 1),
        );
      }

      gl.drawArrays(gl.TRIANGLES, 0, 3);
    });
  }

  /** With everything around it that has an influence on it. */
  private withMargin({ x, y, width, height }: Part): Part {
    // one pixel for each layer, and for the drawing
    const margin = this.weights.length + 2;
    return {
      x: x - margin,
      y: y - margin,
      width: width + 2 * margin,
      height: height + 2 * margin,
    };
  }

  /** See that the textures of the network are large enough, but not much larger. */
  private makeRoom({ width, height }: Size): void {
    const { gl, targetSize } = this;

    if (
      width <= targetSize.width &&
      height <= targetSize.height &&
      width * height * 4 >= targetSize.width * targetSize.height
    ) {
      return;
    }

    this.targets.forEach(({ buffer, textures }) => {
      gl.deleteFramebuffer(buffer);
      textures.forEach((texture) => gl.deleteTexture(texture));
    });
    this.targetSize = { width: roundUp(width), height: roundUp(height) };
    const features = this.network.channels / 4;
    this.targets = [features, features, 1].map((count) => {
      const buffer = gl.createFramebuffer();
      const textures = Array.from({ length: count }, () =>
        this.createTexture(gl.NEAREST),
      );
      gl.bindFramebuffer(gl.FRAMEBUFFER, buffer);
      textures.forEach((texture, i) => {
        gl.bindTexture(gl.TEXTURE_2D, texture);
        gl.texStorage2D(
          gl.TEXTURE_2D,
          1,
          gl.RGBA8,
          this.targetSize.width,
          this.targetSize.height,
        );
        gl.framebufferTexture2D(
          gl.FRAMEBUFFER,
          gl.COLOR_ATTACHMENT0 + i,
          gl.TEXTURE_2D,
          texture,
          0,
        );
      });
      gl.drawBuffers(textures.map((_, i) => gl.COLOR_ATTACHMENT0 + i));
      return { buffer, textures };
    });
  }

  private createTexture(filter: number): WebGLTexture {
    const { gl } = this;
    const texture = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, texture);

    for (const [name, value] of [
      [gl.TEXTURE_MIN_FILTER, filter],
      [gl.TEXTURE_MAG_FILTER, filter],
      [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE],
      [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE],
    ]) {
      gl.texParameteri(gl.TEXTURE_2D, name, value);
    }

    return texture;
  }

  private show(
    unit: number,
    texture: WebGLTexture,
    variable: WebGLUniformLocation | null,
  ): void {
    const { gl } = this;
    gl.activeTexture(gl.TEXTURE0 + unit);
    gl.bindTexture(gl.TEXTURE_2D, texture);

    if (variable) {
      gl.uniform1i(variable, unit);
    }
  }
}

const sleep = (time: number) =>
  new Promise<void>((resolve) => window.setTimeout(resolve, time));

/** Browsers only have room for a few of them. */
const release = (gl: WebGL2RenderingContext) =>
  gl.getExtension("WEBGL_lose_context")?.loseContext();

/** @throws If the GPU can't run them */
async function build(
  gl: WebGL2RenderingContext,
  channels: number,
): Promise<Programs> {
  const sources: Record<keyof Programs, string> = {
    first: firstLayer(channels),
    middle: middleLayer(channels),
    last: lastLayer(channels),
    smart: finish(true),
    simple: finish(false),
  };
  const begun = Object.entries(sources).map(
    ([name, source]) => [name, begin(gl, source)] as const,
  );

  // the page would stand still if it asked for the result before it's there
  const parallel = gl.getExtension("KHR_parallel_shader_compile");

  while (
    parallel &&
    !gl.isContextLost() &&
    !begun.every(([, program]) =>
      gl.getProgramParameter(program, parallel.COMPLETION_STATUS_KHR),
    )
  ) {
    await sleep(ASK_INTERVAL);
  }

  return Object.fromEntries(
    begun.map(([name, program]) => [name, complete(gl, program)]),
  ) as Programs;
}

/** Browsers can work on several of them at once, as long as nobody asks how it went. */
function begin(gl: WebGL2RenderingContext, fragment: string): WebGLProgram {
  const program = gl.createProgram();

  for (const [type, source] of [
    [gl.VERTEX_SHADER, COVER],
    [gl.FRAGMENT_SHADER, fragment],
  ] as const) {
    const shader = gl.createShader(type)!;
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    gl.attachShader(program, shader);
  }

  gl.linkProgram(program);
  return program;
}

function complete(gl: WebGL2RenderingContext, program: WebGLProgram): Program {
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    const reasons = [
      gl.getProgramInfoLog(program),
      ...(gl.getAttachedShaders(program) ?? []).map((shader) =>
        gl.getShaderInfoLog(shader),
      ),
    ];
    throw new Error(reasons.filter(Boolean).join("\n") || "No WebGL program");
  }

  const places = new Map<string, WebGLUniformLocation | null>();
  const at = (name: string) => {
    if (!places.has(name)) {
      places.set(name, gl.getUniformLocation(program, name));
    }

    return places.get(name)!;
  };
  return { program, at };
}

/** Whole pixels that cover a part. */
function toPixels({ x, y, width, height }: Part): Part {
  const left = Math.floor(x);
  const top = Math.floor(y);
  return {
    x: left,
    y: top,
    width: Math.ceil(x + width) - left,
    height: Math.ceil(y + height) - top,
  };
}

function includes(outer: Part, inner: Part): boolean {
  return (
    inner.x >= outer.x &&
    inner.y >= outer.y &&
    inner.x + inner.width <= outer.x + outer.width &&
    inner.y + inner.height <= outer.y + outer.height
  );
}
