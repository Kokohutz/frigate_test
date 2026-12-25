/** Decides which cameras come to the front, like the director of a live show. */
import { Happening, Severity } from "./happenings";

/** A camera in front of the others. */
export type Shot = {
  camera: string;
  /** What there is to see. */
  happenings: Happening[];
  /** When it was over, in milliseconds. Null while something goes on there. */
  endedAt: number | null;
};

type Take = Shot & { startedAt: number };

const RANK: Record<Severity, number> = { alert: 2, detection: 1 };

/** Nobody can follow what changes faster than this, in milliseconds. */
const MIN_TIME = 5_000;
/** Somebody who's out of sight often comes back. */
const HOLD_TIME = 10_000;
/** The same while something goes on elsewhere. */
const SHORT_HOLD_TIME = 5_000;

export class Director {
  private takes: Take[] = [];

  /** @param order The names of all cameras, in the order that they always keep */
  constructor(private readonly order: readonly string[]) {}

  /**
   * Decide what to show now.
   *
   * @param happenings Everything that goes on
   * @param maxShots How many cameras may be in front at once
   * @param now In milliseconds
   */
  next(happenings: Happening[], maxShots: number, now: number): Shot[] {
    const former = new Map(this.takes.map((take) => [take.camera, take]));
    const isNew = ({ startedAt }: Take) => now - startedAt < MIN_TIME;
    const running = new Map(
      [...new Set(happenings.map(({ camera }) => camera))].map(
        (camera): [string, Take] => [
          camera,
          {
            camera,
            happenings: happenings.filter((item) => item.camera === camera),
            startedAt: former.get(camera)?.startedAt ?? now,
            endedAt: null,
          },
        ],
      ),
    );

    // what's most important, and of that, what's unusual and what has started last
    const topRank = Math.max(...[...running.values()].map(rankOf));
    const wanted = [...running.values()]
      .filter((take) => rankOf(take) === topRank)
      .sort(
        (a, b) =>
          Number(former.has(b.camera) && isNew(b)) -
            Number(former.has(a.camera) && isNew(a)) ||
          Number(isUnusual(b)) - Number(isUnusual(a)) ||
          latestOf(b) - latestOf(a),
      )
      .slice(0, maxShots);

    const hasNews = wanted.some(({ camera }) => !former.has(camera));
    const holdTime = wanted.length > 0 ? SHORT_HOLD_TIME : HOLD_TIME;
    /** Something new needs the room, and so does what's more important. */
    const isHeld = (take: Take) =>
      take.endedAt !== null &&
      now - take.endedAt < holdTime &&
      !hasNews &&
      rankOf(take) >= topRank;
    const leaving = this.takes
      .filter(({ camera }) => !wanted.some((take) => take.camera === camera))
      .map(
        (take) =>
          running.get(take.camera) ?? { ...take, endedAt: take.endedAt ?? now },
      )
      .filter((take) => isNew(take) || isHeld(take));

    this.takes = [...wanted, ...leaving].slice(0, maxShots).sort(
      // things are easier to follow if they keep their places
      (a, b) => this.order.indexOf(a.camera) - this.order.indexOf(b.camera),
    );
    return this.takes.map(({ camera, happenings, endedAt }) => ({
      camera,
      happenings,
      endedAt,
    }));
  }
}

function rankOf(shot: Shot): number {
  return isUnusual(shot)
    ? RANK.alert
    : Math.max(...shot.happenings.map(({ severity }) => RANK[severity]));
}

function isUnusual({ happenings }: Shot): boolean {
  return happenings.some(({ unusual }) => unusual !== null);
}

function latestOf({ happenings }: Shot): number {
  return Math.max(...happenings.map(({ since }) => since));
}
