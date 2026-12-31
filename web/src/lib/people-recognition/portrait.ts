/**
 * Describes somebody in a picture with numbers, which are similar for the same face and
 * the same clothes. It's the same on every device, and so are its limits.
 *
 * frigate/modal_gpu/people.py is the same for Modal.
 */
import {
  Box,
  Detection,
  dropDuplicates,
  intersectionOverUnion,
  shareInside,
} from "../browser-detection/boxes";
import {
  cutOutFace,
  FACE_SIZE,
  FinderAnswers,
  FINDER_STEP,
  FoundFace,
  measureDetail,
  readFaces,
} from "./faces";
import { Pixels, Rectangle, scale } from "./pixels";
import type { Part } from "./protocol";

/** Where the feet of somebody should be, and how tall they are there. */
export type Place = readonly [x: number, y: number, height: number];

/** What the face of somebody looks like. */
export type Portrait = {
  /** Just as they come from the model. */
  numbers: Float32Array;
  /** How much can be seen of it. */
  detail: number;
  /** Where it is in the picture. */
  face: Rectangle;
};

export type Look = {
  clothes: Float32Array | null;
  portrait: Portrait | null;
};

/** What can be calculated. Pictures have all red values first, then green, then blue. */
export type Models = {
  findFaces(
    picture: Float32Array,
    width: number,
    height: number,
  ): Promise<FinderAnswers>;
  describeFace(picture: Float32Array): Promise<Float32Array>;
  describeClothes(picture: Float32Array): Promise<Float32Array>;
  /** The same for a smaller picture, to be compared only with others like that. */
  glance(picture: Float32Array): Promise<Float32Array>;
};

/** Smaller people look like many others. In pixels, like everything here. */
const MIN_HEIGHT_FOR_CLOTHES = 40;
const CLOTHES_WIDTH = 128;
const CLOTHES_HEIGHT = 256;
const GLANCE_WIDTH = 64;
const GLANCE_HEIGHT = 128;

/** The face of anybody narrower is too small to be recognized. */
const MIN_WIDTH_FOR_FACE = 36;
/** It's in a square at the top of somebody, in times of their width. */
const FACE_AREA = 1.2;
const FACE_AREA_ABOVE = 0.1;
/** How large the picture is in which it's searched for. */
const MAX_FINDER_SIDE = 320;
const MAX_ENLARGED = 2;

/**
 * A face is in the middle of somebody, and this far below the top of them, in times of
 * its height. Being too high or too low tells more than being aside.
 */
const FACE_BELOW_TOP = 0.2;
const UPRIGHT = 3;
/**
 * How far it may be from there, in times of its size, for example because of a hat or a
 * raised arm. That's less if others cover more than this of somebody, since there may be
 * even more people that weren't found.
 */
const MAX_FROM_HEAD = 3.5;
const MAX_FROM_HEAD_IN_CROWD = 1.5;
const MAX_COVERED = 0.2;
/**
 * The heads of others have to be farther away from it, and other faces farther away from
 * the head of this person.
 */
const OTHERS_FARTHER = 0.3;
const FACES_FARTHER = 0.5;
/** Boxes that share more than this don't show others, but the same person again. */
const SAME_PERSON = 0.6;

/**
 * Two boxes that share more than this are the same person. The feet may be this far from
 * where they should be, in times of somebody's height, and those of others have to be
 * farther away.
 */
const MAX_OVERLAP = 0.4;
const MAX_DISTANCE = 0.4;
const CLEARLY_NEARER = 0.5;

/**
 * Choose who's at a place, or null if it may be nobody or somebody else.
 *
 * @param people Everybody in the picture
 */
export function pickPerson(
  people: Detection[],
  [x, y]: Place,
  width: number,
  height: number,
): Box | null {
  const [nearest, second] = dropDuplicates(people, MAX_OVERLAP)
    .map(({ box }) => {
      const [left, top, right, bottom] = box;
      const away = Math.hypot(
        ((left + right) / 2 - x) * width,
        (bottom - y) * height,
      );
      return { box, distance: away / ((bottom - top) * height) };
    })
    .sort((a, b) => a.distance - b.distance);

  return nearest &&
    nearest.distance <= MAX_DISTANCE &&
    (!second || nearest.distance <= CLEARLY_NEARER * second.distance)
    ? nearest.box
    : null;
}

/** Where to search for the face of somebody, in whole pixels. */
export function findFaceArea(
  person: Rectangle,
  width: number,
  height: number,
): Rectangle {
  const above = FACE_AREA_ABOVE * person.width;
  const side = FACE_AREA * person.width;
  const x = person.left - (side - person.width) / 2;
  const y = person.top - above;
  const left = Math.max(0, Math.floor(x));
  const top = Math.max(0, Math.floor(y));
  const right = Math.min(width, Math.ceil(x + side));
  const bottom = Math.min(
    height,
    Math.ceil(y + Math.min(side, person.height + above)),
  );
  return { left, top, width: right - left, height: bottom - top };
}

/** Everything that has to be seen to describe somebody, in whole pixels. */
export function findArea(
  person: Rectangle,
  width: number,
  height: number,
): Rectangle {
  const face = findFaceArea(person, width, height);
  const left = Math.max(0, Math.min(face.left, Math.floor(person.left)));
  const right = Math.min(
    width,
    Math.max(face.left + face.width, Math.ceil(person.left + person.width)),
  );
  const bottom = Math.min(
    height,
    Math.max(face.top + face.height, Math.ceil(person.top + person.height)),
  );
  return {
    left,
    top: face.top,
    width: right - left,
    height: bottom - face.top,
  };
}

/** Find all faces in a part of a picture. */
async function findFaces(
  picture: Pixels,
  area: Rectangle,
  models: Models,
): Promise<FoundFace[]> {
  const enlarged = Math.min(
    MAX_ENLARGED,
    MAX_FINDER_SIDE / Math.max(area.width, area.height),
  );
  const width = Math.max(1, Math.round(area.width * enlarged));
  const height = Math.max(1, Math.round(area.height * enlarged));
  const fullWidth = Math.ceil(width / FINDER_STEP) * FINDER_STEP;
  const fullHeight = Math.ceil(height / FINDER_STEP) * FINDER_STEP;
  const scaled = scale(picture, area, width, height);
  const input = new Float32Array(3 * fullWidth * fullHeight);

  for (let row = 0; row < 3 * height; row++) {
    const color = Math.floor(row / height);
    input.set(
      scaled.subarray(row * width, (row + 1) * width),
      (color * fullHeight + (row % height)) * fullWidth,
    );
  }

  const answers = await models.findFaces(input, fullWidth, fullHeight);
  const x = area.width / width;
  const y = area.height / height;

  return readFaces(answers, fullWidth).map((face) => ({
    score: face.score,
    left: area.left + face.left * x,
    top: area.top + face.top * y,
    width: face.width * x,
    height: face.height * y,
    points: face.points.map((point) => [
      area.left + point[0] * x,
      area.top + point[1] * y,
    ]),
  }));
}

/**
 * Choose the face of somebody, or null if it could be that of others next to them.
 *
 * Whoever has their back to the camera often has the face of somebody else next to them.
 * So it only counts if nobody else's head should be there.
 *
 * @param faces All that were found where it should be
 * @param everybody Where people are in the picture, whether that includes them or not
 */
export function pickFace(
  faces: FoundFace[],
  person: Rectangle,
  everybody: Rectangle[],
): FoundFace | null {
  const others = everybody.filter(
    (somebody) =>
      intersectionOverUnion(toBox(somebody), toBox(person)) < SAME_PERSON,
  );
  const [best, ...rest] = faces
    .filter(({ left, width }) => {
      const middle = left + width / 2 - person.left;
      return middle >= 0 && middle <= person.width;
    })
    .map((face) => ({
      face,
      distance: measureFromHead(face, person),
      nearest: Math.min(...others.map((other) => measureFromHead(face, other))),
    }))
    .sort((a, b) => a.distance - b.distance);

  const isCrowded = others.some(
    (other) => shareInside(toBox(person), toBox(other)) > MAX_COVERED,
  );
  const limit = isCrowded ? MAX_FROM_HEAD_IN_CROWD : MAX_FROM_HEAD;

  if (
    !best ||
    best.distance > limit ||
    best.nearest < best.distance + OTHERS_FARTHER
  ) {
    return null;
  }

  const isUnclear = rest.some(
    ({ distance, nearest }) =>
      distance < best.distance + FACES_FARTHER && nearest > distance,
  );
  return isUnclear ? null : best.face;
}

/** How far a face is from where somebody's should be, in times of its size. */
function measureFromHead(face: Rectangle, person: Rectangle): number {
  const aside = face.left + face.width / 2 - person.left - person.width / 2;
  const below = (face.top - person.top) / face.height - FACE_BELOW_TOP;
  return Math.hypot(aside / face.width, UPRIGHT * below);
}

function toBox({ left, top, width, height }: Rectangle): Box {
  return [left, top, left + width, top + height];
}

/**
 * Describe what somebody looks like.
 *
 * @param person Where they are in the picture
 * @param everybody Where people are in it, whether that includes them or not
 */
export async function describe(
  picture: Pixels,
  person: Rectangle,
  everybody: Rectangle[],
  models: Models,
  part: Part = "all",
): Promise<Look> {
  if (part === "glance") {
    const small = scale(picture, person, GLANCE_WIDTH, GLANCE_HEIGHT);
    return { clothes: await models.glance(small), portrait: null };
  }

  const portrait =
    part !== "clothes" && person.width >= MIN_WIDTH_FOR_FACE
      ? await describeFace(picture, person, everybody, models)
      : null;
  const clothes =
    person.height >= MIN_HEIGHT_FOR_CLOTHES && (portrait || part !== "face")
      ? await models.describeClothes(
          scale(picture, person, CLOTHES_WIDTH, CLOTHES_HEIGHT),
        )
      : null;

  return { clothes, portrait };
}

async function describeFace(
  picture: Pixels,
  person: Rectangle,
  everybody: Rectangle[],
  models: Models,
): Promise<Portrait | null> {
  const area = findFaceArea(person, picture.width, picture.height);
  const faces = await findFaces(picture, area, models);
  const face = pickFace(faces, person, everybody);

  if (!face) {
    return null;
  }

  const part = cutOutFace(picture, face.points);
  return {
    numbers: await models.describeFace(part),
    detail: measureDetail(part),
    face,
  };
}

export const INPUTS = {
  face: [1, 3, FACE_SIZE, FACE_SIZE],
  clothes: [1, 3, CLOTHES_HEIGHT, CLOTHES_WIDTH],
  glance: [1, 3, GLANCE_HEIGHT, GLANCE_WIDTH],
};
