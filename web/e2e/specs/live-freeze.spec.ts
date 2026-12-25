/**
 * A live video that stands still although there's more of it has to go on.
 *
 * Browsers can't be made to stop like that on purpose, so this plays through what
 * the player sees of the video.
 */
import { test, expect } from "../fixtures/frigate-test";
import {
  FREEZE_CHECK_INTERVAL,
  FreezeWatch,
} from "../../src/utils/freezeWatch";

type Moment = { time: number; end: number };

/** Check a video for some seconds, and return when it has to jump, in seconds. */
function jumpsOf(
  watch: FreezeWatch,
  seconds: number,
  at: (s: number) => Moment,
) {
  const jumps: number[] = [];

  for (let ms = 0; ms <= seconds * 1000; ms += FREEZE_CHECK_INTERVAL) {
    const { time, end } = at(ms / 1000);

    if (watch.check(time, end, ms)) {
      jumps.push(ms / 1000);
    }
  }

  return jumps;
}

test.describe("Live video that stands still @high @mobile", () => {
  test("plays on without jumps while everything is fine", () => {
    const watch = new FreezeWatch();
    expect(
      jumpsOf(watch, 60, (s) => ({ time: s + 0.1, end: s + 0.3 })),
    ).toEqual([]);
  });

  test("jumps soon if there's enough to go on with", () => {
    const watch = new FreezeWatch();
    // stops after two seconds, while the rest keeps coming
    const jumps = jumpsOf(watch, 3.25, (s) => ({
      time: Math.min(s, 2) + 0.1,
      end: s + 0.2,
    }));
    expect(jumps).toHaveLength(1);
    expect(jumps[0]).toBeGreaterThan(2.5);
    expect(jumps[0]).toBeLessThanOrEqual(3);
  });

  test("notices a clock that only creeps", () => {
    const watch = new FreezeWatch();
    const jumps = jumpsOf(watch, 3, (s) => ({ time: 1 + s / 100, end: 4 + s }));
    expect(jumps[0]).toBeLessThanOrEqual(1);
  });

  test("waits while there's nothing more to show", () => {
    const watch = new FreezeWatch();
    expect(jumpsOf(watch, 30, () => ({ time: 5, end: 5.3 }))).toEqual([]);
  });

  test("lets a video start in its own time", () => {
    const watch = new FreezeWatch();
    expect(jumpsOf(watch, 5, (s) => ({ time: 0, end: s }))).toEqual([]);
  });

  test("waits longer each time if jumping doesn't help", () => {
    const watch = new FreezeWatch();
    const jumps = jumpsOf(watch, 60, (s) => ({ time: 1, end: 3 + s }));
    const pauses = jumps.slice(1).map((time, i) => time - jumps[i]);
    expect(pauses).toEqual([1, 2, 4, 8, 16]);

    // and starts over once it has played for a while
    const later = jumpsOf(watch, 15, (s) => ({ time: 100 + s, end: 101 + s }));
    expect(later).toEqual([]);
  });
});
