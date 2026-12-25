import { Area, Line } from "./hits";
import { Place } from "./way";

/** What somebody has drawn on the picture. */
export type Shape =
  { kind: "line"; places: Line } | { kind: "area"; places: Area };

/** Write the places of a shape down for the address of the page. */
export function writePlaces(places: readonly Place[]): string {
  return places
    .flat()
    .map((value) => Math.round(value * 1000) / 1000)
    .join("_");
}

/** Read a shape from the address of the page, which anybody may have changed. */
export function readShape(
  line: string | null,
  area: string | null,
): Shape | null {
  const ends = readPlaces(line);

  if (ends?.length === 2) {
    return { kind: "line", places: [ends[0], ends[1]] };
  }

  const corners = readPlaces(area);

  if (corners && corners.length >= 3) {
    return { kind: "area", places: corners };
  }

  return null;
}

function readPlaces(text: string | null): Place[] | null {
  const values = text?.split("_").map(Number);

  if (!values || values.length % 2 || !values.every(isShare)) {
    return null;
  }

  return Array.from({ length: values.length / 2 }, (_, i) => [
    values[2 * i],
    values[2 * i + 1],
  ]);
}

function isShare(value: number): boolean {
  return value >= 0 && value <= 1;
}

/** Move one end or corner of a shape, or all of it, but not out of the picture. */
export function moveShape(
  shape: Shape,
  corner: number | null,
  [dx, dy]: Place,
): Shape {
  const moved = corner === null ? shape.places : [shape.places[corner]];
  const x = limit(
    dx,
    moved.map(([x]) => x),
  );
  const y = limit(
    dy,
    moved.map(([, y]) => y),
  );

  return {
    kind: shape.kind,
    places: shape.places.map((place, i) =>
      corner === null || corner === i ? [place[0] + x, place[1] + y] : place,
    ),
  } as Shape;
}

/** Stop where the first of them reaches the edge. */
function limit(distance: number, values: number[]): number {
  return Math.min(
    1 - Math.max(...values),
    Math.max(-Math.min(...values), distance),
  );
}
