/**
 * Copies pictures so small that only their bright and dark parts are left.
 *
 * The server makes the same kind of copies of its own pictures. By what changes in both,
 * it finds out which moment this device shows. That's frigate/browser_detection/clock.py.
 */
import type { Picture } from "./detector";
import type { Planes } from "./planes";

/** The size that the server expects. */
export const TINY_SIZE = { width: 32, height: 18 };
/**
 * How many pixels per direction make up each part. If browsers had to make a large
 * picture that small, they would pick only a few of them.
 */
const SAMPLES = 8;
const WIDTH = TINY_SIZE.width * SAMPLES;
const HEIGHT = TINY_SIZE.height * SAMPLES;

/** Tells how bright a picture is somewhere, as if it had WIDTH times HEIGHT pixels. */
type Reader = (x: number, y: number) => number;

let context: OffscreenCanvasRenderingContext2D | null = null;

/**
 * Copy a picture.
 *
 * @param planes Its memory, if that was read anyway. Otherwise it has to be drawn
 * @returns How bright each part is, from 0 to 255, row by row
 */
export function makeTinyCopy(
  picture: Picture,
  planes: Planes | null,
): Uint8Array {
  const read = planes ? readPlanes(planes) : draw(picture);

  return Uint8Array.from(
    { length: TINY_SIZE.width * TINY_SIZE.height },
    (_, i) => {
      const left = (i % TINY_SIZE.width) * SAMPLES;
      const top = Math.floor(i / TINY_SIZE.width) * SAMPLES;
      let sum = 0;

      for (let y = top; y < top + SAMPLES; y++) {
        for (let x = left; x < left + SAMPLES; x++) {
          sum += read(x, y);
        }
      }

      return Math.round(sum / SAMPLES ** 2);
    },
  );
}

function readPlanes({ data, width, height, brightness }: Planes): Reader {
  return (x, y) => {
    const column = Math.floor(((x + 0.5) * width) / WIDTH);
    const row = Math.floor(((y + 0.5) * height) / HEIGHT);
    return data[brightness.offset + row * brightness.stride + column];
  };
}

function draw(picture: Picture): Reader {
  context ??= new OffscreenCanvas(WIDTH, HEIGHT).getContext("2d", {
    alpha: false,
  });

  if (!context) {
    throw new Error("This browser can't draw in the background");
  }

  context.imageSmoothingQuality = "medium";
  context.drawImage(picture, 0, 0, WIDTH, HEIGHT);
  const { data } = context.getImageData(0, 0, WIDTH, HEIGHT);

  return (x, y) => {
    const i = (y * WIDTH + x) * 4;
    return data[i] * 0.299 + data[i + 1] * 0.587 + data[i + 2] * 0.114;
  };
}
