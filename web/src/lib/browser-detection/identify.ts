/**
 * Finds out which of the objects in a recording the server has saved.
 *
 * The server has noted where an object stood each time it had moved on. Its clock may
 * be some seconds apart from that of the recording, always by the same time.
 */
import { Unusual } from "@/lib/unusual";
import { Box } from "./boxes";
import { TrackedObject } from "./tracker";

/** An object as the server has saved it, with times in seconds since 1970. */
export type SavedObject = {
  id: string;
  label: string;
  /** Who or what somebody has recognized. */
  name: string | null;
  start_time: number;
  /** Infinite if it's still there. */
  end_time: number;
  /** When it stood where, as shares of the picture's width and height. */
  path: [time: number, x: number, y: number][];
  /** Null for the live detection. */
  found_by: string | null;
  /** What was unusual about it, null if nothing was. */
  unusual: Unusual | null;
};

/** When it stood where, the way it's in the database and in live messages. */
export type SavedPath = [place: [x: number, y: number], time: number][];

/** The answer of the server, where the end is null as long as it's still there. */
export type SavedObjectAnswer = Omit<SavedObject, "end_time" | "path"> & {
  end_time: number | null;
  path: SavedPath;
};

export function readSavedObject({
  end_time,
  path,
  ...object
}: SavedObjectAnswer): SavedObject {
  return {
    ...object,
    end_time: end_time ?? Infinity,
    path: path.map(([[x, y], time]) => [time, x, y]),
  };
}

/** What the clocks may differ by, in seconds. */
const MAX_DELAY = 3;
const DELAY_STEP = 0.25;
const DELAYS = Array.from(
  { length: (2 * MAX_DELAY) / DELAY_STEP + 1 },
  (_, i) => i * DELAY_STEP - MAX_DELAY,
);
const NO_DELAY = MAX_DELAY / DELAY_STEP;
/** How exact the times of the server are, in steps. */
const DELAY_PRECISION = 1;

/** Only after this many comparisons, a delay is more than a guess. */
const MIN_COMPARED = 10;
const MIN_CONTRAST = 1.3;
/** Another recording may have started with another delay. */
const FORGETTING = 0.99;

/**
 * How far from the path an object may be, as a share of its size. Paths leave out
 * small movements, which are a share of the picture.
 */
const MAX_DISTANCE = [1, 0.5] as const;
const PATH_PRECISION = 0.05;
/** How close it has to be to that on average, where 1 is right on the path. */
const MIN_CLOSENESS = 0.35;
/** What seemed to be true so far needs less, so that it doesn't change all the time. */
const FAMILIARITY = 0.15;
/** What happened lately counts most, over about this many looks. */
const MEMORY = 12;

/** Two opinions about one object may differ, as on the server. */
const SIMILAR_LABELS = [
  ["car", "truck", "bus", "motorcycle", "van", "school_bus"],
  [
    ...["dog", "cat", "bear", "horse", "sheep", "cow"],
    ...["goat", "fox", "raccoon", "deer"],
  ],
];

type Evidence = {
  looks: number;
  /** How close the two were on average, with each of the delays. */
  closeness: number[];
};

export class Identifier {
  private saved: SavedObject[] = [];
  private readonly evidence = new Map<
    TrackedObject["id"],
    Map<SavedObject["id"], Evidence>
  >();
  /** How well everything fits with each of the delays. */
  private readonly fits = DELAYS.map(() => 0);
  private compared = 0;
  private identities = new Map<TrackedObject["id"], SavedObject>();

  /** Tell what the server has saved around that time. */
  setSaved(saved: SavedObject[]): void {
    this.saved = saved;
    const byId = new Map(saved.map((object) => [object.id, object]));

    for (const [id, { id: savedId }] of this.identities) {
      const object = byId.get(savedId);

      if (object) {
        this.identities.set(id, object);
      }
    }
  }

  /**
   * Compare where objects are with where the saved ones were.
   *
   * @param time When that was, in seconds since 1970
   * @returns Which saved objects they are, as far as that's known
   */
  identify(
    objects: TrackedObject[],
    time: number,
  ): ReadonlyMap<TrackedObject["id"], SavedObject> {
    const around = this.saved.filter(
      ({ start_time, end_time }) =>
        start_time - MAX_DELAY <= time && time <= end_time + MAX_DELAY,
    );

    for (const object of objects) {
      this.compare(object, around, time);
    }

    this.link(objects, around, time);
    return this.identities;
  }

  /** Something else comes now, but its clock is probably still the same. */
  clear(): void {
    this.evidence.clear();
    this.identities = new Map();
  }

  private compare(
    object: TrackedObject,
    saved: SavedObject[],
    time: number,
  ): void {
    const evidence = this.evidence.get(object.id) ?? new Map();
    this.evidence.set(object.id, evidence);
    const best = DELAYS.map(() => 0);

    for (const other of saved) {
      const former = evidence.get(other.id);
      const looks = Math.min(MEMORY, (former?.looks ?? 0) + 1);
      const now = areSimilar(object.label, other.label)
        ? DELAYS.map((delay) => closenessTo(other, object.box, time + delay))
        : DELAYS.map(() => 0);
      const closeness = now.map((value, i) => {
        const before = former?.closeness[i] ?? 0;
        return before + (value - before) / looks;
      });
      evidence.set(other.id, { looks, closeness });

      if (!isExact(other)) {
        now.forEach((value, i) => (best[i] = Math.max(best[i], value)));
      }
    }

    // what stays at its place fits with every delay
    if (!object.isStill && best.some((value) => value > 0)) {
      this.compared = this.compared * FORGETTING + 1;
      best.forEach((value, i) => {
        this.fits[i] = this.fits[i] * FORGETTING + value;
      });
    }
  }

  /** The step that fits best, null as long as several do. */
  private findDelay(): number | null {
    const best = Math.max(...this.fits);
    const average = this.fits.reduce((a, b) => a + b, 0) / DELAYS.length;

    return this.compared >= MIN_COMPARED && best >= average * MIN_CONTRAST
      ? this.fits.indexOf(best)
      : null;
  }

  private link(objects: TrackedObject[], saved: SavedObject[], time: number) {
    const delay = this.findDelay();
    const former = this.identities;
    const pairs = objects
      .flatMap(({ id }) =>
        saved.map((other) => ({
          id,
          other,
          closeness:
            this.closenessWith(delay, id, other) +
            (former.get(id)?.id === other.id ? FAMILIARITY : 0),
        })),
      )
      .filter(({ closeness }) => closeness >= MIN_CLOSENESS)
      .sort((a, b) => b.closeness - a.closeness);
    const used = new Set<SavedObject["id"]>();
    this.identities = new Map();

    const connect = (id: TrackedObject["id"], other: SavedObject) => {
      // nobody can be two of them at once
      if (!this.identities.has(id) && !used.has(other.id)) {
        this.identities.set(id, other);
        used.add(other.id);
      }
    };

    pairs.forEach(({ id, other }) => connect(id, other));

    for (const { id } of objects) {
      const other = former.get(id);

      // it's still the same one after the server has lost it
      if (other && time > other.end_time - MAX_DELAY) {
        connect(id, other);
      }
    }
  }

  private closenessWith(
    delay: number | null,
    id: TrackedObject["id"],
    other: SavedObject,
  ): number {
    const expected = isExact(other) ? NO_DELAY : delay;
    const { closeness } = this.evidence.get(id)!.get(other.id)!;
    return Math.max(
      ...closeness.filter(
        (_, i) =>
          expected === null || Math.abs(i - expected) <= DELAY_PRECISION,
      ),
    );
  }
}

/** Whether it was found in the recording itself. */
function isExact({ found_by }: SavedObject): boolean {
  return found_by === "second_look";
}

function areSimilar(label: string, other: string): boolean {
  return (
    label === other ||
    SIMILAR_LABELS.some(
      (labels) => labels.includes(label) && labels.includes(other),
    )
  );
}

/** From 1 for the very same place down to 0 for somewhere else. */
function closenessTo(
  { path, start_time, end_time }: SavedObject,
  [left, top, right, bottom]: Box,
  time: number,
): number {
  if (
    path.length === 0 ||
    time < start_time - DELAY_STEP ||
    time > end_time + DELAY_STEP
  ) {
    return 0;
  }

  const [x, y] = placeAt(path, time);
  const distance = Math.max(
    Math.abs(x - (left + right) / 2) /
      (MAX_DISTANCE[0] * (right - left) + PATH_PRECISION),
    Math.abs(y - bottom) / (MAX_DISTANCE[1] * (bottom - top) + PATH_PRECISION),
  );
  return Math.max(0, 1 - distance);
}

/** Where on its path an object was, on the straight way between two places. */
function placeAt(path: SavedObject["path"], time: number): [number, number] {
  const next = path.findIndex(([pointTime]) => pointTime > time);

  if (next <= 0) {
    const [, x, y] = path[next === 0 ? 0 : path.length - 1];
    return [x, y];
  }

  const [startTime, startX, startY] = path[next - 1];
  const [endTime, endX, endY] = path[next];
  const share = (time - startTime) / (endTime - startTime);
  return [startX + (endX - startX) * share, startY + (endY - startY) * share];
}
