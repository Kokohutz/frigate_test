/** Compares pictures from before and after somebody was there, in a worker. */
import { KeyframeDecoder } from "@/lib/browser-detection/keyframes";
import { openPackage } from "@/lib/browser-detection/package";
import { scale } from "@/lib/people-recognition/pixels";
import type { Describe } from "@/lib/pictures/model";
import type { PictureModel } from "@/lib/pictures/protocol";
import {
  findChanged,
  findPlaces,
  knownInBoth,
  MIN_PICTURES,
  Planes,
  steady,
  WIDTH,
} from "./changes";
import { Judge } from "./judge";
import type { PackagePlace, Visit } from "./protocol";

// keeps the canvas in memory instead of copying it back from the GPU
const context = new OffscreenCanvas(1, 1).getContext("2d", {
  alpha: false,
  willReadFrequently: true,
})!;

/** Get the pixels of a picture in the size for comparing. It's closed afterwards. */
function shrink(frame: VideoFrame): Planes {
  const { displayWidth: width, displayHeight: height } = frame;
  const size = { width: WIDTH, height: Math.round((height * WIDTH) / width) };
  const { canvas } = context;

  if (canvas.width !== width || canvas.height !== height) {
    canvas.width = width;
    canvas.height = height;
  }

  context.drawImage(frame, 0, 0);
  frame.close();
  const pixels = context.getImageData(0, 0, width, height);
  const all = { left: 0, top: 0, width, height };
  const data = scale(pixels, all, size.width, size.height);
  return { ...size, data: data.map(Math.round) };
}

async function decode(
  decoder: KeyframeDecoder,
  pictures: Uint8Array[],
): Promise<Planes[]> {
  const found: Planes[] = [];

  // one after the other, since every large one takes a lot of memory
  for (const picture of pictures) {
    const frame = await decoder.decode(picture);

    if (frame) {
      found.push(shrink(frame));
    }
  }

  return found;
}

/**
 * Find places where something else is than before.
 *
 * @param message What the server has sent about the visit
 * @param openModel Only called if the model is needed
 * @returns Null if too little can be decoded
 */
export async function findPackages(
  message: ArrayBuffer,
  model: PictureModel,
  openModel: () => Promise<Describe>,
): Promise<PackagePlace[] | null> {
  const { header, take } = openPackage<Visit>(message);
  const { video, areas } = header;
  const [before, after] = [header.before, header.after].map((sizes) =>
    sizes.map(take),
  );
  const decoder = new KeyframeDecoder({
    codec: video.codec,
    description: Uint8Array.from(atob(video.description), (char) =>
      char.charCodeAt(0),
    ),
  });
  const sides: Planes[][] = [];

  try {
    for (const pictures of [before, after]) {
      sides.push(await decode(decoder, pictures));
    }
  } finally {
    decoder.close();
  }

  if (sides.some(({ length }) => length < MIN_PICTURES)) {
    return null;
  }

  const [old, recent] = sides.map(steady);
  const { width, height } = old;
  const known = knownInBoth(old, recent);
  const changed = findChanged(old, recent, known);
  const places = findPlaces(
    changed,
    known,
    [width, height],
    areas,
    header.height,
  );

  if (places.length === 0) {
    // then nobody needs the model
    return [];
  }

  const judge = new Judge(model, await openModel());
  const found: PackagePlace[] = [];

  for (const place of places) {
    const [left, top, right, bottom] = place;
    found.push({
      box: [left / width, top / height, right / width, bottom / height],
      before: await judge.judge(old, place),
      after: await judge.judge(recent, place),
    });
  }

  return found;
}
