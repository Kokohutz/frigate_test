/**
 * Describes somebody in a picture with numbers, which are similar for the same face and
 * the same clothes. It's the same on every device, and so are its limits.
 *
 * frigate/modal_gpu/people.py is the same for Modal.
 */
import { Box, Detection, dropDuplicates } from "../browser-detection/boxes";
import {
  cutOutFace,
  FACE_SIZE,
  FinderAnswers,
  FINDER_STEP,
  FoundFace,
  readFaces,
} from "./faces";
import { Pixels, Rectangle, scale } from "./pixels";

/** Where the feet of somebody should be, and how tall they are there. */
export type Place = readonly [x: number, y: number, height: number];

export type Description = {
  clothes: Float32Array | null;
  /** The numbers just as they come from the model, and how wide it is in pixels. */
  face: { numbers: Float32Array; width: number } | null;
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
};

/** Smaller people look like many others. In pixels, like everything here. */
const MIN_HEIGHT_FOR_CLOTHES = 40;
const CLOTHES_WIDTH = 128;
const CLOTHES_HEIGHT = 256;

/** The face of anybody narrower is too small to be recognized. */
const MIN_WIDTH_FOR_FACE = 36;
/** It's in a square at the top of somebody, in times of their width. */
const FACE_AREA = 1.2;
const FACE_AREA_ABOVE = 0.1;
/** How large the picture is in which it's searched for. */
const MAX_FINDER_SIDE = 320;
const MAX_ENLARGED = 2;
/** Its middle has to be in this upper part of somebody. */
const FACE_PART = 0.6;
/** Another face that comes this close to the best one may be the right one as well. */
const CLEARLY_BETTER = 0.6;

/**
 * Two boxes that share more than this are the same person. The feet may be this far from
 * where they should be, in times of somebody's height, and those of others have to be
 * farther away.
 */
const MAX_OVERLAP = 0.4;
const MAX_DISTANCE = 0.4;
const CLEARLY_NEARER = 0.5;

/** Choose who's at a place, or null if it may be nobody or somebody else. */
export function pickPerson(
  detections: Detection[],
  [x, y]: Place,
  width: number,
  height: number,
): Box | null {
  const people = detections.filter(({ label }) => label === "person");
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

/** Choose the face of somebody, or null if it could be that of others next to them. */
export function pickFace(
  faces: FoundFace[],
  person: Rectangle,
): FoundFace | null {
  const [best, second] = faces
    .flatMap((face) => {
      const middle = face.left + face.width / 2 - person.left;
      const aside = Math.abs(middle / person.width - 0.5);
      const below = (face.top - person.top) / person.width;
      const isInside =
        aside <= 0.5 &&
        face.top + face.height / 2 - person.top <=
          FACE_PART * Math.max(person.height, person.width);
      // large, in the middle, and at the top
      const rating =
        face.width * (1 - aside) * (1 - Math.min(1, Math.max(0, below)) / 2);
      return isInside ? [{ face, rating }] : [];
    })
    .sort((a, b) => b.rating - a.rating);

  return best && (!second || second.rating < CLEARLY_BETTER * best.rating)
    ? best.face
    : null;
}

/**
 * Describe what somebody looks like.
 *
 * @param person Where they are in the picture
 * @param needsFace Their clothes are of no interest if nobody can see their face
 */
export async function describe(
  picture: Pixels,
  person: Rectangle,
  models: Models,
  needsFace = false,
): Promise<Description> {
  const face =
    person.width >= MIN_WIDTH_FOR_FACE
      ? await describeFace(picture, person, models)
      : null;
  const clothes =
    person.height >= MIN_HEIGHT_FOR_CLOTHES && (face || !needsFace)
      ? await models.describeClothes(
          scale(picture, person, CLOTHES_WIDTH, CLOTHES_HEIGHT),
        )
      : null;

  return { clothes, face };
}

async function describeFace(
  picture: Pixels,
  person: Rectangle,
  models: Models,
): Promise<Description["face"]> {
  const area = findFaceArea(person, picture.width, picture.height);
  const found = pickFace(await findFaces(picture, area, models), person);

  return (
    found && {
      numbers: await models.describeFace(cutOutFace(picture, found.points)),
      width: found.width,
    }
  );
}

export const INPUTS = {
  face: [1, 3, FACE_SIZE, FACE_SIZE],
  clothes: [1, 3, CLOTHES_HEIGHT, CLOTHES_WIDTH],
};
