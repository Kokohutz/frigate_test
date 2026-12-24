/** What the GPU and the CPU version of the detection have in common. */
import { Detection } from "./boxes";
import { DetectionDevice, LoadFailure } from "./protocol";

export type Picture = VideoFrame | ImageBitmap;

export interface Detector {
  readonly device: DetectionDevice;
  detect(
    picture: Picture,
    minScore: number,
    budget: number | null,
  ): Promise<Detection[]>;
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

export async function download(url: string): Promise<ArrayBuffer> {
  const response = await fetch(url);

  if (!response.ok) {
    throw new LoadError("load", `${url} answered with ${response.status}`);
  }

  return await response.arrayBuffer();
}
