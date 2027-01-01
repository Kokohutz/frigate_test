/** What the GPU and the CPU version of the detection have in common. */
import { Box, Detection } from "./boxes";
import { Planes } from "./planes";
import { DetectionDevice, LoadFailure } from "./protocol";

export type Picture = VideoFrame | ImageBitmap;

export type Part = {
  area: Box;
  /** There's more to see in it if it's enlarged. */
  isCloseUp: boolean;
};

export interface Detector {
  readonly device: DetectionDevice;
  /**
   * Look at one or more parts of a picture, one after the other.
   *
   * @returns What was found in each of them, with boxes in that part
   */
  detect(
    picture: Picture,
    parts: Part[],
    minScore: number,
    budget: number | null,
  ): Promise<Detection[][]>;
  /** The memory of the last picture, as long as that is open, if it was read. */
  readonly planes?: Planes | null;
}

export class LoadError extends Error {
  constructor(
    readonly failure: LoadFailure,
    message: string,
  ) {
    super(message);
  }
}

export function pictureSize(picture: Picture): {
  width: number;
  height: number;
} {
  return "displayWidth" in picture
    ? { width: picture.displayWidth, height: picture.displayHeight }
    : { width: picture.width, height: picture.height };
}

/** Copy a picture, since whoever gets one also closes it. */
export async function copyPicture(picture: Picture): Promise<Picture> {
  return "displayWidth" in picture
    ? picture.clone()
    : createImageBitmap(picture);
}

export async function download(url: string): Promise<ArrayBuffer> {
  const response = await fetch(url);

  if (!response.ok) {
    throw new LoadError("load", `${url} answered with ${response.status}`);
  }

  return await response.arrayBuffer();
}
