/**
 * Finds faces in the answer of YuNet, and turns them upright for the model that tells
 * them apart.
 *
 * docker/main/build_people_models.py makes both models.
 */
import { Pixels } from "./pixels";

export type Point = [x: number, y: number];

export type FoundFace = {
  score: number;
  left: number;
  top: number;
  width: number;
  height: number;
  /** The eyes, the tip of the nose, and the corners of the mouth, left ones first. */
  points: Point[];
};

/** The answers of the model by their names, for a single picture. */
export type FinderAnswers = Record<string, Float32Array>;

/** It looks at squares with sides of so many pixels. */
const STRIDES = [8, 16, 32];
/** What the sides of its pictures have to be a multiple of. */
export const FINDER_STEP = 32;
const POINTS = 5;
const MIN_SCORE = 0.6;
/** Two finds that share more than this are the same face. */
const MAX_OVERLAP = 0.3;

/** The sides of the pictures of faces, in pixels. */
export const FACE_SIZE = 112;
/** Where the points of a face are in the pictures that the model has learned from. */
const PLACES: Point[] = [
  [38.2946, 51.6963],
  [73.5318, 51.5014],
  [56.0252, 71.7366],
  [41.5493, 92.3655],
  [70.7299, 92.2041],
];
/** From the forehead to the chin, without what's around the face. */
const INSIDE = { left: 16, top: 16, width: 80, height: 88 };

function overlap(a: FoundFace, b: FoundFace): number {
  const width =
    Math.min(a.left + a.width, b.left + b.width) - Math.max(a.left, b.left);
  const height =
    Math.min(a.top + a.height, b.top + b.height) - Math.max(a.top, b.top);

  if (width <= 0 || height <= 0) {
    return 0;
  }

  const shared = width * height;
  return shared / (a.width * a.height + b.width * b.height - shared);
}

/**
 * Get the faces from what the model has answered.
 *
 * @param width How wide its picture was, in pixels
 * @returns The most certain ones first, in pixels of that picture
 */
export function readFaces(answers: FinderAnswers, width: number): FoundFace[] {
  const found: FoundFace[] = [];

  for (const stride of STRIDES) {
    const columns = width / stride;
    const isFace = answers[`cls_${stride}`];
    const isThing = answers[`obj_${stride}`];
    const boxes = answers[`bbox_${stride}`];
    const points = answers[`kps_${stride}`];

    for (let i = 0; i < isFace.length; i++) {
      const score = Math.sqrt(
        Math.min(1, Math.max(0, isFace[i])) *
          Math.min(1, Math.max(0, isThing[i])),
      );

      if (!(score > MIN_SCORE)) {
        continue;
      }

      const column = i % columns;
      const row = Math.floor(i / columns);
      const faceWidth = Math.exp(boxes[4 * i + 2]) * stride;
      const faceHeight = Math.exp(boxes[4 * i + 3]) * stride;
      found.push({
        score,
        left: (column + boxes[4 * i]) * stride - faceWidth / 2,
        top: (row + boxes[4 * i + 1]) * stride - faceHeight / 2,
        width: faceWidth,
        height: faceHeight,
        points: Array.from({ length: POINTS }, (_, k) => [
          (column + points[2 * (POINTS * i + k)]) * stride,
          (row + points[2 * (POINTS * i + k) + 1]) * stride,
        ]),
      });
    }
  }

  found.sort((a, b) => b.score - a.score);
  const kept: FoundFace[] = [];

  for (const face of found) {
    if (!kept.some((other) => overlap(face, other) >= MAX_OVERLAP)) {
      kept.push(face);
    }
  }

  return kept;
}

const averageOf = (points: Point[]): Point => [
  points.reduce((sum, [x]) => sum + x, 0) / points.length,
  points.reduce((sum, [, y]) => sum + y, 0) / points.length,
];

/**
 * Cut out a face so that its points are as close as possible to where the model expects
 * them. It's only moved, turned, and scaled for that.
 *
 * @param points Where they are in the picture, in pixels
 * @returns All red values from 0 to 255, then all green ones, and all blue ones
 */
export function cutOutFace(
  { width, height, data }: Pixels,
  points: Point[],
): Float32Array {
  const from = averageOf(PLACES);
  const to = averageOf(points);
  // how to get from the new picture to this one, as x' = a * x - b * y, y' = b * x + a * y
  let along = 0;
  let across = 0;
  let spread = 0;

  points.forEach(([x, y], i) => {
    const [dx, dy] = [x - to[0], y - to[1]];
    const [px, py] = [PLACES[i][0] - from[0], PLACES[i][1] - from[1]];
    along += dx * px + dy * py;
    across += dx * py - dy * px;
    spread += dx * dx + dy * dy;
  });

  // that was found the other way around, which is what the model's makers do
  const length = along * along + across * across;
  const a = (along * spread) / length;
  const b = (-across * spread) / length;
  const size = FACE_SIZE * FACE_SIZE;
  const face = new Float32Array(3 * size);

  for (let i = 0; i < size; i++) {
    const px = (i % FACE_SIZE) - from[0];
    const py = Math.floor(i / FACE_SIZE) - from[1];
    const x = a * px - b * py + to[0];
    const y = b * px + a * py + to[1];
    const left = Math.floor(x);
    const top = Math.floor(y);

    for (let k = 0; k < 4; k++) {
      const column = left + (k & 1);
      const row = top + (k >> 1);

      // beyond the picture, it's black
      if (column < 0 || row < 0 || column >= width || row >= height) {
        continue;
      }

      const share =
        (k & 1 ? x - left : left + 1 - x) * (k >> 1 ? y - top : top + 1 - y);
      const pixel = (row * width + column) * 4;
      face[i] += share * data[pixel];
      face[i + size] += share * data[pixel + 1];
      face[i + 2 * size] += share * data[pixel + 2];
    }
  }

  return face;
}

/**
 * Get the average of blocks inside of a face, which hides most of the noise.
 *
 * @returns The brightness of each block, row by row
 */
function averageBlocks(
  face: Float32Array,
  width: number,
  height: number,
): number[][] {
  const size = FACE_SIZE * FACE_SIZE;
  const rows = INSIDE.height / height;
  const columns = INSIDE.width / width;
  const blocks = Array.from({ length: rows }, () =>
    Array<number>(columns).fill(0),
  );

  for (let y = 0; y < INSIDE.height; y++) {
    const row = blocks[Math.floor(y / height)];

    for (let x = 0; x < INSIDE.width; x++) {
      const i = (y + INSIDE.top) * FACE_SIZE + x + INSIDE.left;
      row[Math.floor(x / width)] +=
        (0.299 * face[i] +
          0.587 * face[i + size] +
          0.114 * face[i + 2 * size]) /
        (width * height);
    }
  }

  return blocks;
}

const mean = (values: number[]): number =>
  values.reduce((sum, value) => sum + value, 0) / values.length;

/** How much each row changes from one place to the next one, beyond an even slope. */
const findChange = (rows: number[][]): number =>
  mean(
    rows.flatMap((row) =>
      row
        .slice(1, -1)
        .map((value, i) => Math.abs(2 * value - row[i] - row[i + 2])),
    ),
  );

/**
 * Tell how much of a face can be seen, whatever its size. A picture that's blurred or
 * enlarged hardly changes from one place to the next one. If somebody moves, that's only
 * the case in one direction, so the lower value counts.
 *
 * @param face As it was cut out
 * @returns How much it changes compared to its contrast, which is around 0.3 if it's sharp
 */
export function measureDetail(face: Float32Array): number {
  const across = findChange(averageBlocks(face, 4, 8));
  const tall = averageBlocks(face, 8, 4);
  const down = findChange(tall[0].map((_, x) => tall.map((row) => row[x])));
  const all = averageBlocks(face, 8, 8).flat();
  const middle = mean(all);
  const contrast = Math.sqrt(mean(all.map((value) => (value - middle) ** 2)));
  return Math.min(across, down) / Math.max(contrast, 1);
}
