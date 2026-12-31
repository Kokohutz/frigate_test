/** Scales pictures to what a model wants, on the CPU. */
import { Box } from "./boxes";
import { Picture, pictureSize } from "./detector";
import { conversionFor, Planes, scalePlanes } from "./planes";
import { Size } from "./sizes";

/**
 * How much smaller a picture has to become to be taken from the memory of the video.
 * Only a few pixels are picked there, so it takes some that can be left out.
 */
const MIN_REDUCTION = 1.9;

export class CpuInput {
  private readonly canvas = new OffscreenCanvas(1, 1);
  private readonly context: OffscreenCanvasRenderingContext2D;
  /** Stays, as a 4K picture takes 12 MB. */
  private memory = new Uint8Array(0);
  private picture: Picture | null = null;
  /** Null if the picture has to be drawn. */
  planes: Planes | null = null;

  constructor() {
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

  /** @param picture Has to stay open as long as parts of it are loaded */
  async open(picture: Picture): Promise<void> {
    this.picture = picture;
    this.planes = await this.readPlanes(picture);
  }

  /**
   * Scale a part of the picture.
   *
   * @param size The size that it should have
   * @param room The size of the input, which may be larger
   * @returns Red, green and blue from -128 to 127 for each pixel
   */
  load(area: Box, size: Size, room: Size): Int8Array {
    const { planes } = this;
    const [left, top, right, bottom] = area;

    return planes &&
      planes.width * (right - left) >= MIN_REDUCTION * size.width &&
      planes.height * (bottom - top) >= MIN_REDUCTION * size.height
      ? scalePlanes(planes, area, size, room)
      : this.draw(area, size, room);
  }

  /**
   * Get the memory of a video frame. Drawing it would first convert every pixel to red,
   * green and blue, which takes longer than the rest if there are 8 million of them.
   */
  private async readPlanes(picture: Picture): Promise<Planes | null> {
    if (
      !("format" in picture) ||
      !(picture.format === "I420" || picture.format === "NV12") ||
      !picture.visibleRect ||
      isTurned(picture)
    ) {
      return null;
    }

    try {
      const size = picture.allocationSize();

      if (this.memory.length < size) {
        this.memory = new Uint8Array(size);
      }

      const layout = await picture.copyTo(this.memory);
      const [brightness, blue] = layout;
      const { width, height } = picture.visibleRect;
      const isMixed = picture.format === "NV12";

      return {
        data: this.memory,
        width,
        height,
        brightness,
        blue,
        red: isMixed ? { ...blue, offset: blue.offset + 1 } : layout[2],
        colorStep: isMixed ? 2 : 1,
        convert: conversionFor(picture.colorSpace, picture.displayHeight),
      };
    } catch {
      // not every browser gives it away, and drawing always works
      return null;
    }
  }

  private draw(area: Box, size: Size, room: Size): Int8Array {
    const { width, height } = room;

    if (this.canvas.width !== width || this.canvas.height !== height) {
      this.canvas.width = width;
      this.canvas.height = height;
    } else if (size.width < width || size.height < height) {
      this.context.clearRect(0, 0, width, height);
    }

    const picture = this.picture!;
    const [left, top, right, bottom] = area;
    const whole = pictureSize(picture);
    this.context.imageSmoothingQuality = "medium";
    this.context.drawImage(
      picture,
      left * whole.width,
      top * whole.height,
      (right - left) * whole.width,
      (bottom - top) * whole.height,
      0,
      0,
      size.width,
      size.height,
    );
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
}

/** Whether the picture is stored in another direction than it's shown. */
function isTurned(frame: VideoFrame): boolean {
  const { rotation = 0, flip = false } = frame as {
    rotation?: number;
    flip?: boolean;
  };
  return rotation !== 0 || flip;
}
