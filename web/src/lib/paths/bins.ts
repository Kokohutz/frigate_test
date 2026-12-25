import { TZDate } from "react-day-picker";
import { Hit } from "./hits";
import { Kind, KINDS, kindOf } from "./kinds";
import { TimeSpan } from "./search";

const MINUTE = 60;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

/** How long a bar of the timeline may be, in seconds. */
const STEPS = [
  ...[5 * MINUTE, 10 * MINUTE, 15 * MINUTE, 30 * MINUTE],
  ...[HOUR, 2 * HOUR, 3 * HOUR, 6 * HOUR, 12 * HOUR, DAY],
];

/** What happened during a part of the time. */
export type Bin = {
  start: number;
  end: number;
  counts: Record<Kind, number>;
  total: number;
};

/** Go back to the last full hour, which may be a quarter past in some countries. */
export function startOfHour(time: number, timezone?: string): number {
  const offset = new TZDate(time * 1000, timezone).getTimezoneOffset() * MINUTE;
  return Math.floor((time - offset) / HOUR) * HOUR + offset;
}

/** Go to the start of a day, which may be 23 or 25 hours long. */
export function startOfDay(time: number, timezone?: string, days = 0): number {
  const date = new TZDate(time * 1000, timezone);
  date.setHours(0, 0, 0, 0);
  date.setDate(date.getDate() + days);
  return date.getTime() / 1000;
}

/** Find the day of a time, unless that's within the last 24 hours. */
export function earlierDayOf(time: number, timezone?: string): TimeSpan | null {
  return time < Date.now() / 1000 - DAY
    ? {
        after: startOfDay(time, timezone),
        before: startOfDay(time, timezone, 1),
      }
    : null;
}

/**
 * Split some time into parts that people think in.
 *
 * @param after When the time starts, in seconds since 1970: a full hour or a new day
 * @param before When it ends
 * @param maxParts How many parts there may be
 * @returns When each part starts, and when the last one ends
 */
export function splitTime(
  after: number,
  before: number,
  maxParts: number,
  timezone?: string,
): number[] {
  const step = STEPS.find((step) => (before - after) / step <= maxParts);

  if (step !== undefined && step < DAY) {
    return Array.from(
      { length: Math.ceil((before - after) / step) + 1 },
      (_, i) => Math.min(before, after + i * step),
    );
  }

  const days = step ? 1 : Math.ceil((before - after) / DAY / maxParts);
  const edges = [after];

  while (edges[edges.length - 1] < before) {
    edges.push(
      Math.min(before, startOfDay(edges[edges.length - 1], timezone, days)),
    );
  }

  return edges;
}

/** How far the labels below the timeline may be apart, in hours. */
const LABEL_STEPS = [1, 2, 3, 6, 12];

/** Whether it's so much time that the hours don't matter that much any more. */
export function isLongTime(after: number, before: number): boolean {
  return before - after > 2 * DAY;
}

/** Find the times to write below the timeline: full hours, or new days if it's longer. */
export function labelTimes(
  after: number,
  before: number,
  maxLabels: number,
  timezone?: string,
): number[] {
  const step = LABEL_STEPS.find(
    (step) =>
      !isLongTime(after, before) && (before - after) / HOUR / step <= maxLabels,
  );
  const times: number[] = [];

  if (step) {
    for (let time = after; time < before; time += HOUR) {
      if (new TZDate(time * 1000, timezone).getHours() % step === 0) {
        times.push(time);
      }
    }

    return times;
  }

  const days = Math.ceil((before - after) / DAY / maxLabels);

  for (
    let time = startOfDay(after, timezone);
    time < before;
    time = startOfDay(time, timezone, days)
  ) {
    if (time >= after) {
      times.push(time);
    }
  }

  return times;
}

/** Count what happened when. */
export function countHits(hits: Hit[], edges: number[]): Bin[] {
  const bins = edges.slice(1).map((end, i): Bin => ({
    start: edges[i],
    end,
    counts: Object.fromEntries(KINDS.map((kind) => [kind, 0])) as Bin["counts"],
    total: 0,
  }));

  for (const { way, time } of hits) {
    const bin = bins[indexOf(time, edges)];

    if (bin) {
      bin.counts[kindOf(way.object.label)]++;
      bin.total++;
    }
  }

  return bins;
}

function indexOf(time: number, edges: number[]): number {
  let low = 0;
  let high = edges.length;

  while (low < high) {
    const middle = (low + high) >> 1;

    if (edges[middle] <= time) {
      low = middle + 1;
    } else {
      high = middle;
    }
  }

  return low - 1;
}
