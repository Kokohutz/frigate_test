/** Films a page picture by picture, so nothing gets lost however long each of them takes. */
import type { Locator, Page } from "@playwright/test";

type Place = [x: number, y: number];

/** So many pictures a second. */
export const RATE = 10;

/** The page gets this often a chance to react between two pictures. */
const PARTS = 5;

/** What to do at a moment, in seconds since the scene has started. */
type Director = (second: number) => Promise<unknown> | void;

/** Everything that moves starts and stops gently. */
export function glide(share: number): number {
  return (1 - Math.cos(Math.min(1, Math.max(0, share)) * Math.PI)) / 2;
}

/** Let CSS animations go on by some milliseconds, as they don't care about the page's clock. */
function moveAnimations(milliseconds: number) {
  const page = window as unknown as { times?: WeakMap<Animation, number> };
  const times = (page.times ??= new WeakMap());

  for (const animation of document.getAnimations()) {
    const time = (times.get(animation) ?? 0) + milliseconds;
    times.set(animation, time);

    if (time < Number(animation.effect?.getComputedTiming().endTime)) {
      animation.pause();
      animation.currentTime = time;
    } else {
      animation.finish();
    }
  }
}

export class Recorder {
  readonly pictures: Buffer[] = [];
  /** Called before each picture. */
  direct: Director = () => {};

  /** @param page Its clock must stand still */
  constructor(private readonly page: Page) {}

  get second() {
    return this.pictures.length / RATE;
  }

  /** Let so many seconds go by. */
  async roll(seconds: number) {
    const last = this.pictures.length + Math.round(seconds * RATE);

    while (this.pictures.length < last) {
      await this.next();
    }
  }

  async next() {
    await this.direct(this.second);

    for (let part = 0; part < PARTS; part++) {
      await this.page.clock.runFor(1000 / RATE / PARTS);
      await this.page.evaluate(moveAnimations, 1000 / RATE / PARTS);
    }

    this.pictures.push(await this.page.screenshot());
  }
}

/** A mouse whose pointer can be seen, as pictures of a page don't show the real one. */
export class Pointer {
  private at: Place;

  constructor(
    private readonly page: Page,
    private readonly recorder: Recorder,
    start: Place,
  ) {
    this.at = start;
  }

  /** Draw it, with a ring around it while the button is held. */
  private show(isDown = false) {
    return this.page.evaluate(
      ([x, y, isDown]) => {
        const id = "pointer";
        const pointer =
          document.getElementById(id) ??
          document.body.appendChild(document.createElement("div"));
        pointer.id = id;
        pointer.style.cssText = `position: fixed; left: ${x}px; top: ${y}px; z-index: 99999; pointer-events: none`;
        const ring = `<circle r="15" fill="#5c7cfa" fill-opacity="0.35" stroke="#5c7cfa" stroke-width="2"/>`;
        pointer.innerHTML = `<svg width="60" height="60" viewBox="-30 -30 60 60" style="position: absolute; left: -30px; top: -30px">${isDown ? ring : ""}<path d="M0 0V19.5L4.6 15.2L7.9 22.6L11.4 21L8.2 13.8H14.3Z" fill="#111" stroke="#fff" stroke-width="1.6" stroke-linejoin="round"/></svg>`;
      },
      [...this.at, isDown] as [number, number, boolean],
    );
  }

  private async findPlace(target: Locator | Place): Promise<Place> {
    if (Array.isArray(target)) {
      return target;
    }

    const box = (await target.boundingBox())!;
    return [box.x + box.width / 2, box.y + box.height / 2];
  }

  async moveTo(target: Locator | Place, seconds: number, isDown = false) {
    const from = this.at;
    const to = await this.findPlace(target);
    const steps = Math.round(seconds * RATE);

    for (let step = 1; step <= steps; step++) {
      const way = glide(step / steps);
      this.at = [0, 1].map(
        (axis) => from[axis] + way * (to[axis] - from[axis]),
      ) as Place;
      await this.page.mouse.move(...this.at);
      await this.show(isDown);
      await this.recorder.next();
    }
  }

  async click(target: Locator | Place, seconds: number) {
    await this.moveTo(target, seconds);
    await this.page.mouse.down();
    await this.show(true);
    await this.recorder.next();
    await this.page.mouse.up();
    await this.recorder.next();
    await this.show();
  }

  async drag(from: Locator | Place, to: Place, seconds: number) {
    await this.moveTo(from, seconds);
    await this.page.mouse.down();
    await this.moveTo(to, seconds, true);
    await this.page.mouse.up();
    await this.show();
  }
}
