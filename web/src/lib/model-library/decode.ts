/**
 * Gets pictures ready for models from the library, and turns their results into boxes.
 *
 * frigate/model_library/decode.py does the same at Modal, and both have to give the same
 * results.
 */
import { type Box, intersectionOverUnion } from "../browser-detection/boxes";
import type { Size } from "../browser-detection/sizes";
import type { ModelFamily, ModelSpec } from "./spec";

export type LibraryFinding = {
  /** The number that the model has for this kind of thing. */
  number: number;
  score: number;
  box: Box;
};

/** A list of numbers in rows and columns, without the dimension for the picture. */
export type Output = { values: Float32Array; dims: readonly number[] };

/** Of those with the same label, only the surest one stays if they overlap this much. */
const MAX_OVERLAP = 0.6;
/** YOLO models have thousands of places, but there are never that many things. */
const MAX_CANDIDATES = 300;
const MAX_FOUND = 100;

/** What YOLO models are used to see around a picture that doesn't fill the input. */
const YOLO_FILL = 114 / 255;
const YOLO_FAMILIES: ModelFamily[] = ["yolo", "yolo_v5", "finished"];

/** How many pixels of the input a picture fills, from the upper left corner. */
export function findRoom(
  { width, height, max_stretch }: ModelSpec,
  picture: Size,
): Size {
  if (!max_stretch) {
    return { width, height };
  }

  const excess = (width * picture.height) / (height * picture.width);
  const pixels = (side: number, share: number) =>
    Math.max(1, Math.floor(side * Math.min(1, share) + 0.5));
  return {
    width: pixels(width, max_stretch / excess),
    height: pixels(height, max_stretch * excess),
  };
}

/** What color to paint the rest of the input in, from 0 to 255. */
export function fillColor({ family }: ModelSpec): number {
  return YOLO_FAMILIES.includes(family) ? YOLO_FILL * 255 : 0;
}

/** Turns pixels into the numbers that the model takes in. */
export function toInput(
  { width, height, mean, deviation }: ModelSpec,
  pixels: Uint8ClampedArray,
): Float32Array {
  const count = width * height;
  const input = new Float32Array(count * 3);

  for (let color = 0; color < 3; color++) {
    // there are only so many colors, and looking them up is quicker
    const values = Float32Array.from(
      { length: 256 },
      (_, value) => (value / 255 - mean[color]) / deviation[color],
    );

    for (let i = 0, from = color, to = color * count; i < count; i++) {
      input[to++] = values[pixels[from]];
      from += 4;
    }
  }

  return input;
}

/** The score of each place, with the label's number, and its box. */
type Reader = {
  count: number;
  read: (place: number) => { number: number; score: number };
  /** Left, top, right and bottom as shares of the input. */
  box: (place: number) => Box;
};

/** Center, width and height to sides. */
function toSides(x: number, y: number, width: number, height: number): Box {
  return [x - width / 2, y - height / 2, x + width / 2, y + height / 2];
}

function best(count: number, value: (i: number) => number) {
  let number = 0;
  let score = value(0);

  for (let i = 1; i < count; i++) {
    const other = value(i);

    if (other > score) {
      number = i;
      score = other;
    }
  }

  return { number, score };
}

function openOutputs(spec: ModelSpec, scores: Output, boxes: Output): Reader {
  const { family, width, height } = spec;
  const { values, dims } = scores;
  const [rows, columns] = dims.slice(-2);
  const wide = boxes.dims[boxes.dims.length - 1];
  const at = (place: number, i: number) => boxes.values[place * wide + i];
  const sidesAt = (place: number, x = 1, y = 1) =>
    toSides(
      at(place, 0) / x,
      at(place, 1) / y,
      at(place, 2) / x,
      at(place, 3) / y,
    );

  switch (family) {
    case "yolo": {
      const named = 1 + Math.max(0, ...Object.keys(spec.labels).map(Number));
      // what follows the scores belongs to outlines or joints
      const labels = Math.min(named, rows - 4);
      const cell = (row: number, place: number) =>
        values[row * columns + place];
      return {
        count: columns,
        read: (place) => best(labels, (i) => cell(4 + i, place)),
        box: (place) =>
          toSides(
            cell(0, place) / width,
            cell(1, place) / height,
            cell(2, place) / width,
            cell(3, place) / height,
          ),
      };
    }
    case "yolo_v5":
      return {
        count: rows,
        read: (place) => {
          const start = place * columns;
          const { number, score } = best(
            columns - 5,
            (i) => values[start + 5 + i],
          );
          return { number, score: score * values[start + 4] };
        },
        box: (place) => sidesAt(place, width, height),
      };
    case "finished":
    case "finished_queries": {
      const isQuery = family === "finished_queries";
      return {
        count: rows,
        read: (place) => {
          const score = at(place, 4);
          return {
            number: Math.round(at(place, 5)),
            score: isQuery ? Math.sqrt(score) : score,
          };
        },
        box: (place) =>
          isQuery
            ? sidesAt(place)
            : [
                at(place, 0) / width,
                at(place, 1) / height,
                at(place, 2) / width,
                at(place, 3) / height,
              ],
      };
    }
    case "scored_queries":
      return {
        count: rows,
        read: (place) => {
          const { number, score } = best(
            columns - 4,
            (i) => values[place * columns + 4 + i],
          );
          return { number, score: Math.sqrt(score) };
        },
        box: sidesAt,
      };
    case "queries":
      return {
        count: rows,
        read: (place) => {
          const { number, score } = best(
            columns,
            (i) => values[place * columns + i],
          );
          // brings them to the same scale as the others, see decodeQueries()
          return { number, score: Math.sqrt(1 / (1 + Math.exp(-score))) };
        },
        box: sidesAt,
      };
    case "queries_softmax":
      return {
        count: rows,
        read: (place) => {
          const row = values.subarray(place * columns, (place + 1) * columns);
          const highest = row.reduce((a, b) => Math.max(a, b), -Infinity);
          const sum = row.reduce(
            (s, value) => s + Math.exp(value - highest),
            0,
          );
          // the last one stands for nothing
          const { number, score } = best(columns - 1, (i) => row[i]);
          return { number, score: Math.exp(score - highest) / sum };
        },
        box: sidesAt,
      };
  }
}

/**
 * Read the answers of a model about one picture.
 *
 * @param room How many pixels of the input the picture has filled
 * @returns The surest first
 */
export function decode(
  spec: ModelSpec,
  outputs: Record<string, Output>,
  minScore: number,
  room: Size,
): LibraryFinding[] {
  const reader = openOutputs(spec, outputs[spec.scores], outputs[spec.boxes]);
  const candidates: LibraryFinding[] = [];

  for (let place = 0; place < reader.count; place++) {
    const { number, score } = reader.read(place);

    // broken numbers don't pass this either
    if (!(score >= minScore)) {
      continue;
    }

    const sides = reader.box(place);

    if (sides.every(Number.isFinite)) {
      const [x, y] = [room.width / spec.width, room.height / spec.height];
      const [left, top, right, bottom] = sides;
      const clamp = (share: number) => Math.min(1, Math.max(0, share));
      candidates.push({
        number,
        score: Math.min(1, score),
        box: [
          clamp(left / x),
          clamp(top / y),
          clamp(right / x),
          clamp(bottom / y),
        ],
      });
    }
  }

  const found: LibraryFinding[] = [];

  for (const candidate of candidates
    .sort((a, b) => b.score - a.score)
    .slice(0, MAX_CANDIDATES)) {
    const { number, box } = candidate;

    if (
      box[2] > box[0] &&
      box[3] > box[1] &&
      found.every(
        (other) =>
          other.number !== number ||
          intersectionOverUnion(other.box, box) <= MAX_OVERLAP,
      )
    ) {
      found.push(candidate);

      if (found.length >= MAX_FOUND) {
        break;
      }
    }
  }

  return found;
}
