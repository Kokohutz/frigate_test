/**
 * Who is in which box of a live picture: names stay with the people, even if their boxes
 * or the server's objects go over from one to another.
 */
import { expect, test } from "../fixtures/frigate-test";
import type { TrackedObject } from "../../src/lib/browser-detection/tracker";
import {
  type News,
  PeopleInSight,
  type Somebody,
  type Spot,
  type Task,
} from "../../src/lib/people-recognition/inSight";
import { likeness } from "../../src/lib/people-recognition/likeness";
import type { Description } from "../../src/lib/people-recognition/protocol";

type Sides = [number, number, number, number];
type Who = "Anna" | "Bob" | "Cleo";

const SIZE = { width: 1920, height: 1080 };
/** Time between two pictures, in milliseconds. */
const STEP = 100;
const LEFT: Sides = [0.1, 0.2, 0.2, 0.7];
const MIDDLE: Sides = [0.4, 0.2, 0.5, 0.7];
const RIGHT: Sides = [0.7, 0.2, 0.8, 0.7];

/** What everybody wears looks nothing alike. */
function wearing(who: Who | "something odd"): Float32Array {
  const [phase] = who.split("").map((letter) => letter.charCodeAt(0));
  return new Float32Array(256).map((_, i) => Math.sin(phase * i * 1.7 + i * i));
}

/** What somebody wears, from behind. It's only a bit like it is from the front. */
function fromBehind(who: Who): Float32Array {
  const back = wearing("something odd");
  return wearing(who).map((value, i) => 0.37 * value + 0.93 * back[i]);
}

function between(from: Sides, to: Sides, share: number): Sides {
  return from.map((side, i) => side + (to[i] - side) * share) as Sides;
}

type InBox = {
  box: Sides;
  /** Who's really there. */
  who: Who;
  showsFace?: boolean;
  /** Whether they can be seen from behind, where their clothes look different. */
  isTurned?: boolean;
  eventId?: string | null;
  eventName?: string | null;
  isBacked?: boolean;
};

type Told = {
  time: number;
  eventId: string;
  who: Who;
  faces: number;
  /** What somebody has said about them. */
  name?: string | null;
  former?: string | null;
  isFollowed?: boolean;
};

/** Whom somebody has tapped, and what's known about them at that moment. */
type Pointed = { somebody: Somebody; former: string | null; eventId: string };

/** A picture with people whom a device looks at, and a server that knows some. */
class Scene {
  readonly people = new PeopleInSight();
  readonly looks: { time: number; who: Who; part: Task["part"] }[] = [];
  /** At whom it only had a glance, and when. */
  readonly glances: { time: number; id: number }[] = [];
  readonly told: Told[] = [];
  /** The names in each picture, before anybody has looked at it. */
  readonly shown: Record<number, string | null>[] = [];
  /** The faces that the server knows. */
  acquaintances: Who[] = ["Anna"];
  /** The names that somebody has given to its objects, and whom they are about. */
  readonly given = new Map<string, { who: Who; name: string | null }>();
  /** Those of its objects that it knows nothing about any more. */
  readonly missing = new Set<string>();
  oddLooks = 0;
  oddGlances = 0;
  time = 10_000;

  constructor(readonly boxes: Record<number, InBox>) {}

  /**
   * Let the time go by, with a look at whoever is the most important each time. If there's
   * nothing to look at, there's time for a glance.
   */
  run(duration: number, change?: (share: number) => void): this {
    const end = this.time + duration;
    const start = this.time;

    while (this.time < end) {
      this.time += STEP;
      change?.((this.time - start) / duration);
      this.people.note(this.objects(), SIZE, this.time);
      this.shown.push(this.names());
      const [task] = this.people.tasks();
      const [glanced] = this.people.glances();

      if (task) {
        this.look(task);
      } else if (glanced) {
        this.glance(glanced);
      }

      this.people.news().forEach((news) => this.tell(news));
    }

    return this;
  }

  /** The names at the boxes, as they are shown. */
  names(): Record<number, string | null> {
    return Object.fromEntries(
      [...this.people.names()].map(([id, name]) => [
        id,
        name === undefined ? (this.boxes[id].eventName ?? null) : name,
      ]),
    );
  }

  /** Tap somebody to tell who it is. */
  point(id: number): Pointed {
    const { eventId } = this.boxes[id];
    const former = this.names()[id];
    const spot = this.people.spotOf(id)!;
    const description = this.describe(this.boxes[id], "all");
    const somebody = this.people.point(spot, description, this.time);
    return { somebody, former, eventId: eventId! };
  }

  /** Enter the name, or take it away. */
  name({ somebody, former, eventId }: Pointed, name: string | null): void {
    for (const inBox of Object.values(this.boxes)) {
      if (inBox.eventId === eventId) {
        inBox.eventName = name;
      }
    }

    this.people.name(somebody, name, former, eventId);
  }

  private objects(): TrackedObject[] {
    return Object.entries(this.boxes).map(([id, inBox]) => ({
      ...{ id: Number(id), boxId: Number(id), label: "person", score: 0.9 },
      ...{ box: inBox.box, since: 0, restingSince: 0, isStill: false },
      ...{ hasMoved: true, presence: 1, isBacked: inBox.isBacked ?? true },
      eventId: inBox.eventId ?? null,
      eventName: inBox.eventName ?? null,
      name: null,
    }));
  }

  private look(task: Task): void {
    const inBox = this.boxes[task.spot.id];
    const description = this.describe(inBox, task.part);
    this.looks.push({ time: this.time, who: inBox.who, part: task.part });
    this.people.learn(task, description, this.time, this.time);
  }

  private glance(spot: Spot): void {
    const isOdd = this.oddGlances > 0;
    const { who } = this.boxes[spot.id];
    this.oddGlances -= Number(isOdd);
    this.glances.push({ time: this.time, id: spot.id });
    const numbers = wearing(isOdd ? "something odd" : who);
    this.people.noteGlance(spot, numbers, this.time);
  }

  private describe(
    { box, who, showsFace, isTurned }: InBox,
    part: Task["part"],
  ): Description {
    const hasFace = !!showsFace && part !== "clothes";
    const isOdd = this.oddLooks > 0 && part !== "face";
    const isLarge = (box[3] - box[1]) * SIZE.height >= 40;
    this.oddLooks -= Number(isOdd);
    const clothes = isTurned ? fromBehind(who) : wearing(who);
    return {
      box,
      clothes:
        isLarge && (hasFace || part !== "face")
          ? isOdd
            ? wearing("something odd")
            : clothes
          : null,
      face: hasFace
        ? {
            numbers: new Float32Array(128).fill(1),
            ...{ width: 40, detail: 0.5, box },
          }
        : null,
    };
  }

  /**
   * The server knows somebody by their face, and nobody else has that name then. What
   * somebody has said counts more.
   */
  private tell(news: News): void {
    const { eventId, pictures, given } = news;
    const who = (["Anna", "Bob", "Cleo"] as const).find((one) =>
      pictures.some(({ clothes }) => clothes === packed(one)),
    )!;
    const faces = pictures.filter(({ face }) => face).length;
    const told: Told = { time: this.time, eventId, who, faces };
    this.told.push(told);

    if (this.missing.has(eventId)) {
      this.people.noteMissing(news);
      return;
    }

    if (given) {
      const { name, former } = given;
      Object.assign(told, { name, former });
      told.isFollowed = eventId !== given.eventId;
      this.given.set(eventId, { who, name });
      this.people.noteTold(news, name);
      return;
    }

    const known = this.given.get(eventId);
    const recognized =
      this.acquaintances.includes(who) && faces > 0 ? who : null;

    if (known) {
      const name = known.who === who ? known.name : recognized;
      this.people.noteTold(news, name);
      return;
    }

    this.people.noteTold(news, recognized);

    // everybody gets to know that a little later
    for (const inBox of Object.values(this.boxes)) {
      if (inBox.eventId === eventId) {
        inBox.eventName = recognized;
      }
    }
  }
}

function packed(who: Who): string {
  const { buffer } = wearing(who);
  return btoa(String.fromCharCode(...new Uint8Array(buffer as ArrayBuffer)));
}

test.describe("People — who is in which box @medium @mobile", () => {
  test("somebody gets their name, and nobody looks for their face again", () => {
    const scene = new Scene({
      1: { box: LEFT, who: "Anna", showsFace: true, eventId: "a" },
      2: { box: RIGHT, who: "Bob", eventId: "b" },
    });
    scene.run(2000);
    expect(scene.names()).toEqual({ 1: "Anna", 2: null });
    expect(scene.told).toMatchObject([{ eventId: "a", who: "Anna" }]);

    const before = scene.looks.length;
    scene.run(10_000);
    const parts = scene.looks
      .slice(before)
      .filter(({ who }) => who === "Anna")
      .map(({ part }) => part);
    expect(new Set(parts)).toEqual(new Set(["clothes"]));
    expect(parts.length).toBeLessThan(4);
    expect(scene.told).toHaveLength(1);
  });

  test("names stay with the people if their boxes are mixed up", () => {
    const scene = new Scene({
      1: { box: LEFT, who: "Anna", showsFace: true, eventId: "a" },
      2: { box: RIGHT, who: "Bob", eventId: "b" },
    });
    const { boxes } = scene;
    scene.run(3000);
    expect(scene.names()).toEqual({ 1: "Anna", 2: null });

    // they pass each other, and both boxes turn back in the middle
    scene.run(2000, (share) => {
      const isMixedUp = share > 0.5;
      const way = isMixedUp ? 1 - share : share;
      Object.assign(boxes[1], {
        box: between(LEFT, RIGHT, way),
        who: isMixedUp ? "Bob" : "Anna",
        showsFace: false,
      });
      Object.assign(boxes[2], {
        box: between(RIGHT, LEFT, way),
        who: isMixedUp ? "Anna" : "Bob",
      });
    });
    expect(scene.names()).toEqual({ 1: null, 2: "Anna" });
  });

  test("a name doesn't go along with the server's object", () => {
    const scene = new Scene({
      1: { box: LEFT, who: "Anna", showsFace: true, eventId: "a" },
      2: { box: MIDDLE, who: "Bob", eventId: "b" },
    });
    const { boxes } = scene;
    scene.run(3000);

    // the server takes one for the other from now on
    Object.assign(boxes[1], { eventId: "b", eventName: null });
    Object.assign(boxes[2], { eventId: "a", eventName: "Anna" });
    scene.run(200);
    expect(scene.names()).toEqual({ 1: "Anna", 2: null });

    // so it gets to know that
    scene.run(3000);
    expect(
      scene.told.slice(1).map(({ eventId, who }) => [eventId, who]),
    ).toEqual(
      expect.arrayContaining([
        ["b", "Anna"],
        ["a", "Bob"],
      ]),
    );
    expect(scene.names()).toEqual({ 1: "Anna", 2: null });
    expect(boxes[1].eventName).toBe("Anna");
    expect(boxes[2].eventName).toBe(null);
  });

  test("whoever was hidden for a moment is known at once, even from behind", () => {
    const scene = new Scene({
      1: { box: LEFT, who: "Anna", showsFace: true, eventId: "a" },
    });
    scene.run(3000);
    delete scene.boxes[1];
    scene.run(1000);
    scene.boxes[2] = { box: between(LEFT, MIDDLE, 0.4), who: "Anna" };
    scene.boxes[2].eventId = "a2";
    scene.run(1500);
    expect(scene.names()).toEqual({ 2: "Anna" });
    expect(scene.told.map(({ eventId }) => eventId)).toEqual(["a", "a2"]);
  });

  test("nobody is taken for somebody who left, or was far away", () => {
    const scene = new Scene({
      1: { box: LEFT, who: "Anna", showsFace: true, eventId: "a" },
    });
    scene.run(3000);
    delete scene.boxes[1];
    scene.run(500);
    // she can't have got there that quickly, whatever it looks like
    scene.boxes[2] = { box: [0.85, 0.2, 0.95, 0.7], who: "Anna", eventId: "x" };
    // and somebody else is where she was
    scene.boxes[3] = { box: LEFT, who: "Bob", eventId: "a", eventName: "Anna" };
    scene.run(500);
    expect(scene.names()).toEqual({ 2: null, 3: null });
  });

  test("a box that was lost has no name until it's certain who is in it", () => {
    for (const who of ["Anna", "Bob"] as const) {
      const scene = new Scene({
        1: { box: LEFT, who: "Anna", showsFace: true, eventId: "a" },
      });
      const { boxes, shown } = scene;
      scene.run(3000);
      const lost = boxes[1];
      delete boxes[1];
      scene.run(300);
      shown.length = 0;
      boxes[1] = { ...lost, who, showsFace: false };
      scene.run(1000);
      const name = who === "Anna" ? "Anna" : null;
      expect(shown.slice(0, 2)).toEqual([{ 1: null }, { 1: name }]);
      expect(scene.names()).toEqual({ 1: name });
    }
  });

  test("a glance is enough to see that somebody else is in the box", () => {
    const scene = new Scene({
      1: { box: LEFT, who: "Anna", showsFace: true, eventId: "a" },
    });
    const { boxes, glances, looks, shown } = scene;
    scene.run(3000);
    expect(scene.names()).toEqual({ 1: "Anna" });

    // nobody has seen how that happened, and there's no other box
    Object.assign(boxes[1], { who: "Bob", showsFace: false });
    shown.length = 0;
    const [before, lastLook] = [glances.length, looks.at(-1)!];
    scene.run(1000);
    expect(shown.at(0)).toEqual({ 1: "Anna" });
    expect(shown.slice(6)).toEqual(Array(4).fill({ 1: null }));
    // and then it wasn't worth another one, but a closer look
    expect(glances.length).toBe(before + 1);
    expect(looks.at(-1)).not.toBe(lastLook);
    expect(scene.names()).toEqual({ 1: null });
  });

  test("whoever only looks different for a moment gets their name back", () => {
    const scene = new Scene({
      1: { box: LEFT, who: "Anna", showsFace: true, eventId: "a" },
    });
    const { shown, told } = scene;
    scene.run(3000);
    shown.length = 0;
    scene.oddGlances = 1;
    scene.run(3000);
    expect(scene.oddGlances).toBe(0);
    const names = shown.map((all) => all[1]);
    const without = names.filter((name) => name === null).length;
    expect(without).toBeGreaterThan(0);
    expect(without).toBeLessThan(5);
    expect(names.slice(-15)).toEqual(Array(15).fill("Anna"));
    expect(told).toHaveLength(1);
  });

  test("the nearer others are, the more glances somebody with a name gets", () => {
    const scene = new Scene({
      1: { box: LEFT, who: "Anna", showsFace: true, eventId: "a" },
      2: { box: RIGHT, who: "Bob", showsFace: true, eventId: "b" },
    });
    const count = (duration: number) => {
      const before = scene.glances.length;
      scene.run(duration);
      return scene.glances.length - before;
    };
    scene.run(3000);
    const alone = count(3000);
    scene.boxes[2].box = between(LEFT, MIDDLE, 0.2);
    const together = count(3000);
    expect(alone).toBeGreaterThan(3);
    expect(together).toBeGreaterThan(alone);
    // nobody can lose a name that they don't have
    expect(new Set(scene.glances.map(({ id }) => id))).toEqual(new Set([1]));
  });

  test("a single odd look doesn't cost somebody their name", () => {
    const scene = new Scene({
      1: { box: LEFT, who: "Anna", showsFace: true, eventId: "a" },
    });
    scene.run(3000);
    scene.oddLooks = 1;
    const names = new Set<string | null>();
    scene.run(12_000, () => names.add(scene.names()[1]));
    expect(scene.oddLooks).toBe(0);
    expect([...names]).toEqual(["Anna"]);
    expect(scene.told).toHaveLength(1);
  });

  test("whoever turns around with nobody near keeps their name", () => {
    expect(likeness(wearing("Anna"), fromBehind("Anna"))).toBeLessThan(0.45);
    const scene = new Scene({
      1: { box: LEFT, who: "Anna", showsFace: true, eventId: "a" },
      2: { box: RIGHT, who: "Bob", eventId: "b" },
    });
    scene.run(3000);
    Object.assign(scene.boxes[1], { showsFace: false, isTurned: true });
    const names = new Set<string | null>();
    scene.run(12_000, () => names.add(scene.names()[1]));
    expect([...names]).toEqual(["Anna"]);
    expect(scene.told).toHaveLength(1);
  });

  test("whoever looks different after others were near may be one of them", () => {
    const scene = new Scene({
      1: { box: LEFT, who: "Anna", showsFace: true, eventId: "a" },
      2: { box: RIGHT, who: "Bob", eventId: "b" },
    });
    scene.run(3000);
    scene.boxes[2].box = between(LEFT, MIDDLE, 0.1);
    scene.run(500);
    Object.assign(scene.boxes[1], { showsFace: false, isTurned: true });
    scene.run(500);
    scene.boxes[2].box = RIGHT;
    scene.run(3000);
    expect(scene.names()).toEqual({ 1: null, 2: null });
  });

  test("somebody else in the box of whoever was named loses that name", () => {
    const scene = new Scene({
      1: { box: LEFT, who: "Anna", showsFace: true, eventId: "a" },
    });
    scene.run(3000);
    // nobody has seen how that happened
    Object.assign(scene.boxes[1], { who: "Bob", showsFace: false });
    scene.run(9000);
    expect(scene.names()).toEqual({ 1: null });
    expect(scene.told.map(({ who }) => who)).toEqual(["Anna", "Bob"]);
    expect(scene.boxes[1].eventName).toBe(null);
  });

  test("a name from before stays with whom it's about", () => {
    const scene = new Scene({
      1: { box: LEFT, who: "Bob", eventId: "b", eventName: "Bobby" },
      2: { box: RIGHT, who: "Cleo", eventId: "c" },
    });
    const { boxes, given } = scene;
    given.set("b", { who: "Bob", name: "Bobby" });
    scene.run(3000);
    expect(scene.names()).toEqual({ 1: "Bobby", 2: null });
    expect(scene.told).toMatchObject([{ eventId: "b", who: "Bob", faces: 0 }]);

    // the server takes one for the other from now on
    Object.assign(boxes[1], { eventId: "c", eventName: null });
    Object.assign(boxes[2], { eventId: "b", eventName: "Bobby" });
    scene.run(3000);
    expect(scene.names()).toEqual({ 1: "Bobby", 2: null });
  });

  test("a name from before may be about somebody who has left", () => {
    const scene = new Scene({
      1: { box: LEFT, who: "Cleo", eventId: "b", eventName: "Bobby" },
    });
    scene.given.set("b", { who: "Bob", name: "Bobby" });
    // until the server has told that
    scene.run(200);
    expect(scene.names()).toEqual({ 1: "Bobby" });
    scene.run(3000);
    expect(scene.names()).toEqual({ 1: null });
  });

  test("a name from before is shown as the server says if they are too small", () => {
    const scene = new Scene({
      1: { box: [0.1, 0.2, 0.12, 0.28], who: "Bob", eventId: "b" },
    });
    scene.boxes[1].eventName = "Bobby";
    scene.run(5000);
    expect(scene.names()).toEqual({ 1: "Bobby" });
    expect(scene.looks).toHaveLength(0);
  });

  test("a name that somebody changes in the history is shown here as well", () => {
    const scene = new Scene({
      1: { box: LEFT, who: "Anna", showsFace: true, eventId: "a" },
    });
    const { boxes, given } = scene;
    scene.run(3000);
    expect(scene.names()).toEqual({ 1: "Anna" });

    for (const name of ["Ann", null, "Annie"]) {
      given.set("a", { who: "Anna", name });
      boxes[1].eventName = name;
      scene.run(2500);
      expect(scene.names()).toEqual({ 1: name });
    }
  });
});

test.describe("People — who was tapped @medium @mobile", () => {
  test("a name stays with whoever was tapped, and the server learns that", () => {
    const scene = new Scene({
      1: { box: LEFT, who: "Bob", eventId: "b" },
      2: { box: RIGHT, who: "Cleo", eventId: "c" },
    });
    const { boxes } = scene;
    scene.run(2000);
    // nobody has any reason to look at what they wear
    expect(scene.looks.every(({ part }) => part === "face")).toBe(true);
    scene.name(scene.point(1), "Bobby");
    expect(scene.names()).toEqual({ 1: "Bobby", 2: null });
    scene.run(2000);
    expect(scene.told).toMatchObject([
      { eventId: "b", who: "Bob", faces: 0, name: "Bobby", isFollowed: false },
    ]);

    // the server takes one for the other from now on
    Object.assign(boxes[1], { eventId: "c", eventName: null });
    Object.assign(boxes[2], { eventId: "b", eventName: "Bobby" });
    scene.run(4000);
    expect(scene.names()).toEqual({ 1: "Bobby", 2: null });
    expect(scene.told.slice(1)).toMatchObject([
      { eventId: "c", who: "Bob", name: "Bobby", isFollowed: true },
      { eventId: "b", who: "Cleo" },
    ]);
    expect(scene.told[2].name).toBe(undefined);
  });

  test("whoever the server has lost for a moment keeps the name there, too", () => {
    const scene = new Scene({ 1: { box: LEFT, who: "Bob", eventId: "b" } });
    const { boxes } = scene;
    scene.run(2000);
    // it had taken them for somebody else before
    boxes[1].eventId = "b2";
    scene.run(3000);
    scene.name(scene.point(1), "Bobby");
    scene.run(1000);
    boxes[1].eventId = "b3";
    boxes[1].eventName = null;
    scene.run(3000);
    expect(scene.names()).toEqual({ 1: "Bobby" });
    expect(scene.told).toMatchObject([
      { eventId: "b2", name: "Bobby", isFollowed: false },
      { eventId: "b3", name: "Bobby", isFollowed: true },
    ]);
  });

  test("they may be in another box by the time the name is entered", () => {
    const scene = new Scene({
      1: { box: LEFT, who: "Bob", eventId: "b" },
      2: { box: MIDDLE, who: "Cleo", eventId: "c" },
    });
    const { boxes } = scene;
    scene.run(1000);
    const pointed = scene.point(1);
    scene.run(500);
    // they pass each other, and both boxes turn back in the middle
    scene.run(2000, (share) => {
      const isMixedUp = share > 0.5;
      const way = isMixedUp ? 1 - share : share;
      const box = between(LEFT, MIDDLE, way);
      Object.assign(boxes[1], { box, who: isMixedUp ? "Cleo" : "Bob" });
      Object.assign(boxes[2], {
        box: between(MIDDLE, LEFT, way),
        who: isMixedUp ? "Bob" : "Cleo",
      });
    });
    scene.run(1000);
    scene.name(pointed, "Bobby");
    scene.run(4000);
    expect(scene.names()).toEqual({ 1: null, 2: "Bobby" });
    expect(scene.people.boxOf(pointed.somebody)).toBe(2);
    expect(scene.told[0]).toMatchObject({ eventId: "b", who: "Bob" });
  });

  test("the name of somebody who has left in the meantime isn't lost", () => {
    const scene = new Scene({
      1: { box: LEFT, who: "Bob", showsFace: true, eventId: "b" },
    });
    scene.run(1100);
    const pointed = scene.point(1);
    delete scene.boxes[1];
    scene.run(20_000);
    scene.told.length = 0;
    scene.name(pointed, "Bobby");
    expect(scene.people.boxOf(pointed.somebody)).toBe(null);
    scene.run(500);
    expect(scene.told).toMatchObject([
      { eventId: "b", who: "Bob", faces: 3, name: "Bobby" },
    ]);
    expect(scene.names()).toEqual({});
  });

  test("the server also gets their face once it can be seen", () => {
    const scene = new Scene({ 1: { box: LEFT, who: "Bob", eventId: "b" } });
    const { boxes } = scene;
    scene.run(1000);
    scene.name(scene.point(1), "Bobby");
    scene.run(1000);
    boxes[1].showsFace = true;
    scene.run(15_000);
    // only as many as are of any use
    expect(scene.told.map(({ faces }) => faces)).toEqual([0, 1, 1, 1, 1]);
    expect(scene.told.every(({ name }) => name === "Bobby")).toBe(true);
    expect(scene.names()).toEqual({ 1: "Bobby" });
  });

  test("a mistake is corrected everywhere", () => {
    const scene = new Scene({
      1: { box: LEFT, who: "Anna", showsFace: true, eventId: "a" },
    });
    const { boxes } = scene;
    scene.run(3000);
    boxes[1].eventId = "a2";
    boxes[1].eventName = null;
    scene.run(3000);
    expect(scene.names()).toEqual({ 1: "Anna" });
    scene.told.length = 0;
    scene.name(scene.point(1), "Hannah");
    scene.run(1000);
    expect(scene.names()).toEqual({ 1: "Hannah" });
    expect(
      scene.told.map(({ eventId, name, former }) => [eventId, name, former]),
    ).toEqual([
      ["a2", "Hannah", "Anna"],
      ["a", "Hannah", "Anna"],
    ]);
  });

  test("whoever isn't who it seemed may be somebody else", () => {
    const scene = new Scene({
      1: { box: LEFT, who: "Bob", showsFace: true, eventId: "b" },
    });
    scene.given.set("b", { who: "Bob", name: "Anna" });
    scene.boxes[1].eventName = "Anna";
    scene.run(3000);
    expect(scene.names()).toEqual({ 1: "Anna" });
    scene.told.length = 0;
    scene.name(scene.point(1), null);
    expect(scene.names()).toEqual({ 1: null });
    scene.run(500);
    expect(scene.told[0]).toMatchObject({ name: null, former: "Anna" });
    // then the server says what it knows
    expect(scene.told[1].name).toBe(undefined);
    expect(scene.names()).toEqual({ 1: null });

    scene.given.delete("b");
    scene.acquaintances.push("Bob");
    scene.boxes[1].eventId = "b2";
    scene.run(3000);
    expect(scene.names()).toEqual({ 1: "Bob" });
  });

  test("whoever is in front is tapped where people cover each other", () => {
    const scene = new Scene({
      1: { box: LEFT, who: "Bob", eventId: "b" },
      2: { box: MIDDLE, who: "Cleo", eventId: "c" },
    });
    const { boxes } = scene;
    scene.run(1000);
    scene.name(scene.point(1), "Bobby");
    scene.run(1000);
    // she is in his box now, and nobody has noticed that yet
    Object.assign(boxes[1], { who: "Cleo", box: between(LEFT, MIDDLE, 0.8) });
    delete boxes[2];
    scene.run(STEP);
    scene.name(scene.point(1), "Cleopatra");
    expect(scene.names()).toEqual({ 1: "Cleopatra" });
    scene.run(500);
    expect(scene.told.map(({ who, name }) => [who, name])).toEqual([
      ["Bob", "Bobby"],
      ["Cleo", "Cleopatra"],
    ]);
  });

  test("whoever is too small to see anything of them has the name anyway", () => {
    const scene = new Scene({
      1: { box: [0.1, 0.2, 0.11, 0.23], who: "Bob", eventId: "b" },
    });
    scene.run(1000);
    scene.name(scene.point(1), "Bobby");
    scene.run(5000);
    expect(scene.names()).toEqual({ 1: "Bobby" });
    expect(scene.told).toMatchObject([{ eventId: "b", name: "Bobby" }]);
  });

  test("nothing else is told while somebody enters a name", () => {
    const scene = new Scene({
      1: { box: LEFT, who: "Bob", showsFace: true, eventId: "b" },
      2: { box: RIGHT, who: "Anna", showsFace: true, eventId: "a" },
    });
    scene.run(200);
    const release = scene.people.hold("b");
    scene.run(5000);
    expect(new Set(scene.told.map(({ who }) => who))).toEqual(
      new Set(["Anna"]),
    );
    // somebody else may be tapped before that's over
    const releaseOther = scene.people.hold("a");
    release();
    scene.run(1000);
    expect(scene.told.some(({ who }) => who === "Bob")).toBe(true);
    releaseOther();
  });

  test("what the server doesn't know any more is told only once", () => {
    const scene = new Scene({ 1: { box: LEFT, who: "Bob", eventId: "b" } });
    const { boxes } = scene;
    scene.run(3000);
    scene.name(scene.point(1), "Bobby");
    scene.run(1000);
    boxes[1].eventId = "b2";
    boxes[1].eventName = null;
    scene.run(3000);
    scene.missing.add("b");
    scene.told.length = 0;
    boxes[1].showsFace = true;
    scene.run(10_000);
    const ids = scene.told.map(({ eventId }) => eventId);
    expect(ids.filter((id) => id === "b")).toHaveLength(1);
    expect(ids.filter((id) => id === "b2")).toHaveLength(4);
  });
});

test.describe("People — what the server gets to know @medium @mobile", () => {
  test("a face counts at once if the server sees them there", () => {
    const scene = new Scene({
      1: { box: LEFT, who: "Anna", showsFace: true, eventId: "a" },
    });
    scene.run(1200);
    expect(scene.told).toMatchObject([{ eventId: "a", who: "Anna" }]);
    // there was no need to look for anything else
    expect(scene.looks.every(({ part }) => part === "face")).toBe(true);
  });

  test("a face from before counts once they were seen again", () => {
    const scene = new Scene({
      1: { box: LEFT, who: "Anna", showsFace: true },
    });
    const { boxes } = scene;
    scene.run(500);
    expect(scene.looks).toHaveLength(1);
    Object.assign(boxes[1], { eventId: "a", showsFace: false });
    scene.run(1500);
    expect(scene.told).toMatchObject([{ eventId: "a", who: "Anna" }]);
    expect(scene.names()).toEqual({ 1: "Anna" });
  });

  test("a face from before doesn't count for somebody else", () => {
    const scene = new Scene({
      1: { box: LEFT, who: "Anna", showsFace: true },
    });
    const { boxes } = scene;
    scene.run(500);
    expect(scene.looks).toHaveLength(1);
    Object.assign(boxes[1], { eventId: "b", who: "Bob", showsFace: false });
    scene.run(5000);
    expect(scene.told).toHaveLength(0);
    expect(scene.names()).toEqual({ 1: null });
  });

  test("nothing is told while it's not certain who's who", () => {
    const scene = new Scene({
      1: { box: LEFT, who: "Anna", showsFace: true, eventId: "a" },
    });
    let step = 0;
    // the server's objects are somewhere else each time
    scene.run(5000, () => {
      scene.boxes[1].eventId = `e${Math.floor(step++ / 8)}`;
    });
    expect(scene.told).toHaveLength(0);
    // or it doesn't see her any more
    Object.assign(scene.boxes[1], { eventId: "a", isBacked: false });
    scene.run(3000);
    expect(scene.told).toHaveLength(0);
  });

  test("those whom the server knows of come first, then the closest ones", () => {
    const scene = new Scene({
      1: { box: [0.1, 0.4, 0.14, 0.6], who: "Anna" },
      2: { box: [0.3, 0.4, 0.34, 0.6], who: "Bob", eventId: "b" },
      3: { box: MIDDLE, who: "Cleo", eventId: "c" },
      // it's too far away to see a face
      4: { box: [0.9, 0.4, 0.92, 0.5], who: "Anna", eventId: "a" },
    });
    scene.run(3 * STEP);
    expect(scene.looks.map(({ who }) => who)).toEqual(["Cleo", "Bob", "Anna"]);
    scene.run(5000);
    expect(scene.looks.every(({ part }) => part === "face")).toBe(true);
  });
});
