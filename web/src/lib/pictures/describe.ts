/** Tells what several pictures show. */
import { openPackage } from "@/lib/browser-detection/package";
import { fit, packNumbers } from "./fit";
import type { Describe } from "./model";
import type { Meanings } from "./protocol";

/** What the server wants to know, see frigate/pictures/describer.py. */
export type Album = {
  id: string;
  /** How many bytes each picture has. */
  pictures: number[];
};

// keeps the canvas in memory instead of copying it back from the GPU
const context = new OffscreenCanvas(1, 1).getContext("2d", {
  alpha: false,
  willReadFrequently: true,
})!;

/** Returns null if it can't be opened. */
async function open(encoded: Uint8Array): Promise<ImageData | null> {
  try {
    const picture = await createImageBitmap(new Blob([encoded.slice()]));
    const { width, height } = picture;
    context.canvas.width = width;
    context.canvas.height = height;
    context.drawImage(picture, 0, 0);
    picture.close();
    return context.getImageData(0, 0, width, height);
  } catch {
    return null;
  }
}

export async function describePictures(
  message: ArrayBuffer,
  side: number,
  describe: Describe,
): Promise<Meanings> {
  const { header, take } = openPackage<Album>(message);
  const meanings: Meanings = [];

  for (const encoded of header.pictures.map(take)) {
    const picture = await open(encoded);
    meanings.push(picture && packNumbers(await describe(fit(picture, side))));
  }

  return meanings;
}
