/** Finds a place for the picture of each camera, whatever shape they and the screen have. */

export type Size = { width: number; height: number };
export type Rect = Size & { left: number; top: number };

/** Pictures that belong together, with the room that they take. */
type Block = Size & { rects: Rect[] };

/** Of the screen, how much what's in front may take. */
const FRONT_SHARES = Array.from({ length: 24 }, (_, i) => 0.5 + i * 0.02);
/** The others stay smaller than what's in front, by height. */
const MAX_OTHER = 0.5;
/** They should have this height to be recognizable, as a share of the screen's size. */
const GOOD_OTHER = 1 / 7;
/** How much that counts, compared to the area of what's in front. */
const OTHER_WEIGHT = 0.4;
/** The same for even larger ones. They only take what would stay empty. */
const LARGE_OTHER_WEIGHT = 0.05;

/** Side by side they look calmer than piled up, even if that makes them a bit smaller. */
const FEWER_ROWS_HEIGHT = 0.9;

/**
 * Find a place for each picture.
 *
 * @param aspects The width divided by the height of each picture
 * @param front The numbers of those to show in front of the others, if any
 * @param gap The space between them, in pixels
 */
export function arrange(
  aspects: number[],
  front: number[],
  screen: Size,
  gap: number,
): Rect[] {
  const others = [...aspects.keys()].filter((i) => !front.includes(i));

  if (front.length === 0 || others.length === 0) {
    return center(pack(aspects, screen, gap), screen).rects;
  }

  const pick = (numbers: number[]) => numbers.map((i) => aspects[i]);
  let best: { frontBlock: Block; otherBlock: Block; isBeside: boolean } | null =
    null;
  let bestScore = -1;
  const goodHeight = Math.sqrt(screen.width * screen.height) * GOOD_OTHER;

  for (const share of FRONT_SHARES) {
    for (const isBeside of [true, false]) {
      const { width, height } = screen;
      const frontRoom = isBeside
        ? { width: (width - gap) * share, height }
        : { width, height: (height - gap) * share };
      const otherRoom = isBeside
        ? { width: width - gap - frontRoom.width, height }
        : { width, height: height - gap - frontRoom.height };
      const frontBlock = pack(pick(front), frontRoom, gap);
      const frontHeight = frontBlock.rects[0].height;
      const otherBlock = pack(
        pick(others),
        otherRoom,
        gap,
        frontHeight * MAX_OTHER,
        FEWER_ROWS_HEIGHT,
      );
      const otherSize = otherBlock.rects[0].height / goodHeight;
      const score =
        areaOf(frontBlock) *
        otherSize ** (otherSize < 1 ? OTHER_WEIGHT : LARGE_OTHER_WEIGHT);

      if (score > bestScore) {
        bestScore = score;
        best = { frontBlock, otherBlock, isBeside };
      }
    }
  }

  const { frontBlock, otherBlock, isBeside } = best!;
  const together = isBeside
    ? {
        width: frontBlock.width + gap + otherBlock.width,
        height: Math.max(frontBlock.height, otherBlock.height),
      }
    : {
        width: Math.max(frontBlock.width, otherBlock.width),
        height: frontBlock.height + gap + otherBlock.height,
      };
  const placedFront = move(
    frontBlock,
    isBeside ? 0 : (together.width - frontBlock.width) / 2,
    isBeside ? (together.height - frontBlock.height) / 2 : 0,
  );
  const placedOthers = move(
    otherBlock,
    isBeside ? frontBlock.width + gap : (together.width - otherBlock.width) / 2,
    isBeside
      ? (together.height - otherBlock.height) / 2
      : frontBlock.height + gap,
  );
  const rects: Rect[] = [];
  front.forEach((number, i) => (rects[number] = placedFront.rects[i]));
  others.forEach((number, i) => (rects[number] = placedOthers.rects[i]));
  return center({ ...together, rects }, screen).rects;
}

/**
 * Put pictures into rows, in their order and all with the same height, as large as possible.
 *
 * @param fewerRowsHeight How small they may get to need fewer rows, compared to that
 */
function pack(
  aspects: number[],
  room: Size,
  gap: number,
  maxHeight = Infinity,
  fewerRowsHeight = 1,
): Block {
  const fits = (height: number, maxRows = Infinity) => {
    const count = toRows(aspects, height, room.width, gap).length;
    return (
      count <= maxRows &&
      count * (height + gap) - gap <= room.height &&
      Math.max(...aspects) * height <= room.width
    );
  };
  let height = largest(Math.min(room.height, maxHeight), fits);
  let count = toRows(aspects, height, room.width, gap).length;
  const lowerHeight = largest(height, (height) => fits(height, count - 1));

  if (lowerHeight >= height * fewerRowsHeight) {
    height = lowerHeight;
    count = toRows(aspects, height, room.width, gap).length;
  }

  // the last row shouldn't be the only one with few pictures
  const rowWidth =
    room.width -
    largest(
      room.width - Math.max(...aspects) * height,
      (less) =>
        toRows(aspects, height, room.width - less, gap).length === count,
    );
  const rows = toRows(aspects, height, rowWidth, gap);
  const widths = rows.map(
    (row) => row.reduce((sum, aspect) => sum + aspect * height + gap, 0) - gap,
  );
  const width = Math.max(...widths);
  const rects = rows.flatMap((row, i) => {
    let left = (width - widths[i]) / 2;
    return row.map((aspect) => {
      const rect = {
        left,
        top: i * (height + gap),
        width: aspect * height,
        height,
      };
      left += rect.width + gap;
      return rect;
    });
  });

  return { rects, width, height: rows.length * (height + gap) - gap };
}

function toRows(
  aspects: number[],
  height: number,
  maxWidth: number,
  gap: number,
): number[][] {
  const rows: number[][] = [];
  let width = Infinity;

  for (const aspect of aspects) {
    width += gap + aspect * height;

    // half a pixel, as the numbers aren't exact
    if (width > maxWidth + 0.5) {
      rows.push([]);
      width = aspect * height;
    }

    rows.at(-1)!.push(aspect);
  }

  return rows;
}

/** Find the largest number up to a limit that still works, if all smaller ones do. */
function largest(limit: number, works: (value: number) => boolean): number {
  if (works(limit)) {
    return limit;
  }

  let [low, high] = [0, limit];

  while (high - low > 0.25) {
    const middle = (low + high) / 2;

    if (works(middle)) {
      low = middle;
    } else {
      high = middle;
    }
  }

  return low;
}

function areaOf({ rects }: Block): number {
  return rects.reduce((sum, { width, height }) => sum + width * height, 0);
}

function move({ rects, ...size }: Block, x: number, y: number): Block {
  return {
    ...size,
    rects: rects.map((rect) => ({
      ...rect,
      left: rect.left + x,
      top: rect.top + y,
    })),
  };
}

function center(block: Block, { width, height }: Size): Block {
  return move(block, (width - block.width) / 2, (height - block.height) / 2);
}
