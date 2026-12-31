/**
 * Keeps track of who is in which box of a live picture.
 *
 * When people pass each other, a box may go over from one to the other, and so may the
 * object that the server follows. So whatever was found out about somebody belongs to
 * them instead of to a box, and what they wear tells where they are.
 *
 * The same goes for a name that somebody gives after tapping them. In the history, it's
 * about whoever is in the picture that's saved, so only the server can tell who that is.
 */
import { Box, intersectionOverUnion } from "../browser-detection/boxes";
import type { TrackedObject } from "../browser-detection/tracker";
import { likeness } from "./likeness";
import { pack, PackedDescription } from "./packed";
import type { Description, Part } from "./protocol";

const LABEL = "person";

/** Faces of narrower people are too small to tell who it is, in pixels. */
const MIN_WIDTH_FOR_FACE = 50;
/** The head has to be in the picture. */
const MIN_TOP = 0.002;
/** What smaller people wear is hard to tell, in pixels. */
const MIN_HEIGHT_FOR_CLOTHES = 96;

/** Below that, it's somebody else than before, as in frigate/people/matching.py. */
const SAME_CLOTHES = 0.45;
/** The same if nobody has come near: they may only have turned around. */
const SAME_IF_ALONE = 0.3;
/** From that on, it's somebody who was seen near there a moment ago. */
const STILL_THEM = 0.6;
/** How long ago that may be, in milliseconds. */
const MAX_ABSENCE = 3000;
/** How far they get, in times of their height: a mistake of the box, and each second. */
const REACH = { atOnce: 0.5, perSecond: 1 };
/** Boxes that overlap this much may have been mixed up. */
const TOUCHING = 0.1;
/** The same if there was no picture for this long, in milliseconds. */
const MAX_GAP = 500;

/** So many pictures with a face are enough, unless somebody comes much closer. */
const MAX_FACES = 4;
const MUCH_CLOSER = 1.25;

/** When to look at the same person again, in milliseconds. */
const AFTER_FACE = 700;
const AFTER_MISS = 400;
const MAX_WAIT = 2000;
/** After that long, somebody else may be in the box, even if nobody was near. */
const CHECK_TIME = 5000;
/** The same while others are so near that it may happen at any time. */
const CHECK_TIME_IN_TOUCH = 2000;
/** When to glance at them again, while nobody is near and while it's in doubt who it is. */
const GLANCE_TIME = 500;
const GLANCE_TIME_IN_DOUBT = 200;
/** Below that, it's somebody else than at the last glance. */
const SAME_AT_A_GLANCE = 0.35;

/**
 * For so long, a box has to be the same object of the server's before it gets to know who
 * is in it. While people pass each other, one may be taken for the other for a moment.
 */
const MIN_LINK_TIME = 1000;
/** For so long, somebody has to be where the server believes somebody else to be. */
const MIN_SEEN_TIME = 1000;
/** How long to remember what the server knows about its objects. */
const MEMORY = 60_000;

type Size = { width: number; height: number };

/** What somebody has said about whom they have tapped. */
export type Given = {
  /** Null if they only aren't who it seemed. */
  name: string | null;
  /** What they were called by mistake until then. */
  former: string | null;
  /** Which of the server's objects was there at that moment. */
  eventId: string;
  /** How many of their portraits the server knows by that name, for each of its objects. */
  told: Map<string, number>;
};

/** Somebody who was seen in this picture, whatever box they are in. */
export type Somebody = {
  /** What they wore when they were seen first and last. */
  clothes: Float32Array[];
  latest: PackedDescription;
  /** Those that show their face. */
  portraits: PackedDescription[];
  /** How wide they were in the largest one. */
  widest: number;
  /** Which of the server's objects they were for sure. */
  events: Set<string>;
  /** How many of their portraits it knows, for those of which it was told. */
  told: Map<string, number>;
  given: Given | null;
  /** What they are called, and which of the server's objects has told that. */
  name: string | null;
  namedAs: string | null;
  /** Whether the server knew them by their face, so there's nothing else to find out. */
  isRecognized: boolean;
  /** Where they were for sure, and when. */
  place: Box;
  seenAt: number;
};

/** One of the boxes that are followed in the picture. */
export type Spot = {
  readonly id: number;
  box: Box;
  /** When it was there last. */
  presentAt: number;
  /** Which object of the server's this is, null if it knows of none. */
  eventId: string | null;
  /** What the server calls that one. */
  eventName: string | null;
  linkedAt: number;
  /** Whether the server still sees it there. */
  isBacked: boolean;
  /** Who's in it, null if that has to be found out. */
  who: Somebody | null;
  /** When they were seen in it first and last. */
  since: number;
  until: number;
  /** When somebody else may have got into it last. */
  doubtAt: number;
  /**
   * When whoever is in it was probably replaced by somebody else, because it was lost in
   * the meantime, or because they look different at a glance.
   */
  replacedAt: number;
  isInTouch: boolean;
  /** What could be seen of them at the last glance, and when that was. */
  glance: Float32Array | null;
  glancedAt: number;
  lookedAt: number;
  /** How often their face wasn't seen since the last time. */
  misses: number;
};

/** Something to find out. */
export type Task = {
  spot: Spot;
  part: Part;
  /** How wide the box is, in pixels. */
  width: number;
  /** From 0 for the most urgent to 2. */
  rank: number;
  due: number;
};

/** What the server should get to know about one of its objects. */
export type News = {
  who: Somebody;
  eventId: string;
  pictures: PackedDescription[];
  /** How many of their portraits it knows then. */
  count: number;
  /** What that one was called at the time. */
  eventName: string | null;
  /** What somebody has said about them, null if nobody has. */
  given: Given | null;
};

function isLike(
  { clothes }: Somebody,
  others: Float32Array,
  least: number,
): boolean {
  return (
    clothes.length === 0 ||
    clothes.some((former) => likeness(former, others) >= least)
  );
}

export class PeopleInSight {
  private readonly spots = new Map<Spot["id"], Spot>();
  /** Whom the server takes its objects for, as far as it has got to know that here. */
  private readonly known = new Map<string, Somebody>();
  private readonly people = new Set<Somebody>();
  /** Those of whom somebody has said something that the server doesn't know yet. */
  private readonly named = new Set<Somebody>();
  /** The server's object that somebody is about to name. */
  private held: { eventId: string } | null = null;
  private size: Size = { width: 0, height: 0 };
  private time = 0;

  /**
   * Tell where everybody is.
   *
   * @param size That of the picture, in pixels
   * @param time When it was taken, in milliseconds
   */
  note(objects: TrackedObject[], size: Size, time: number): void {
    const lastTime = this.time;
    this.size = size;
    this.time = time;

    for (const object of objects) {
      if (object.label === LABEL) {
        this.noteBox(object, time, lastTime);
      }
    }

    for (const [id, { presentAt }] of this.spots) {
      if (time - presentAt > MAX_ABSENCE) {
        this.spots.delete(id);
      }
    }

    const present = this.present();

    for (const spot of present) {
      spot.isInTouch = present.some(
        ({ id, box }) =>
          id !== spot.id && intersectionOverUnion(box, spot.box) >= TOUCHING,
      );

      if (spot.isInTouch) {
        spot.doubtAt = time;
      } else if (spot.who && spot.doubtAt <= spot.until) {
        Object.assign(spot.who, { place: spot.box, seenAt: time });
      }

      this.noteLink(spot);
    }

    this.forget();
  }

  /** What there is to find out by now, the most important first. */
  tasks(): Task[] {
    return this.present()
      .flatMap((spot) => this.tasksAt(spot))
      .filter(({ due }) => due <= this.time)
      .sort(
        (a, b) => a.rank - b.rank || a.due - b.due || b.width - a.width || 0,
      );
  }

  /**
   * Which boxes are worth a glance now, the most urgent first. It only tells whether
   * somebody with a name was replaced by somebody else, but it takes little time.
   */
  glances(): Spot[] {
    return this.present()
      .filter((spot) => {
        const { who, doubtAt, until, glancedAt } = spot;
        const wait = doubtAt > until ? GLANCE_TIME_IN_DOUBT : GLANCE_TIME;
        return (
          who !== null &&
          who.name !== null &&
          !this.isReplaced(spot) &&
          this.showsClothes(spot) &&
          glancedAt + wait <= this.time
        );
      })
      .sort((a, b) => a.glancedAt - b.glancedAt);
  }

  /**
   * Take in what could be seen at a glance.
   *
   * @param glance Can only be compared with those of other glances
   * @param time When the picture was taken
   */
  noteGlance(spot: Spot, glance: Float32Array, time: number): void {
    const isSame =
      spot.glance === null || likeness(spot.glance, glance) >= SAME_AT_A_GLANCE;
    spot.glancedAt = time;

    if (isSame) {
      spot.glance = glance;
    } else {
      Object.assign(spot, { doubtAt: time, replacedAt: time });
    }
  }

  /**
   * Take in what was found out.
   *
   * @param time When the picture was taken
   * @param now When it was looked at
   */
  learn(
    { spot, part }: Task,
    description: Description,
    time: number,
    now: number,
  ): void {
    const { clothes, face } = description;
    spot.lookedAt = now;

    if (part !== "clothes") {
      spot.misses = face ? 0 : spot.misses + 1;
    }

    if (!clothes && !face) {
      return;
    }

    if (this.isOther(spot, clothes) && spot.doubtAt <= spot.until) {
      // nobody was near, so a second look has to show the same
      spot.doubtAt = time;
      return;
    }

    this.meet(spot, description, time);
  }

  /** The box with this number, or null if it isn't there at the moment. */
  spotOf(boxId: Spot["id"]): Spot | null {
    return this.present().find(({ id }) => id === boxId) ?? null;
  }

  /** The box that somebody is in, or null if nobody knows where they are. */
  boxOf(who: Somebody): Spot["id"] | null {
    const spot = this.present().find(
      (spot) => spot.who === who && !this.isReplaced(spot),
    );
    return spot?.id ?? null;
  }

  /**
   * Somebody is about to say who the server's object is, so it shouldn't get to know
   * anything else about it in the meantime.
   *
   * @returns Has to be called once they are done
   */
  hold(eventId: string): () => void {
    const held = { eventId };
    this.held = held;
    return () => {
      if (this.held === held) {
        this.held = null;
      }
    };
  }

  /**
   * Somebody was tapped.
   *
   * @param description What they look like in that very moment
   * @param time When that was
   */
  point(spot: Spot, description: Description, time: number): Somebody {
    const { clothes, face } = description;

    if (!clothes && !face) {
      // they are too small to tell whether that's still the same person
      if (spot.who && spot.doubtAt <= spot.until) {
        return spot.who;
      }

      spot.who = null;
    }

    return this.meet(spot, description, time);
  }

  /**
   * Somebody has said who it is that was tapped.
   *
   * @param name Null if they only aren't who it seemed
   * @param former What they were called until then
   * @param eventId The server's object that was there when they were tapped
   */
  name(
    who: Somebody,
    name: string | null,
    former: string | null,
    eventId: string,
  ): void {
    this.call(who, name, eventId);
    who.given = {
      name,
      former: former === name ? null : former,
      eventId,
      told: new Map(),
    };
    this.known.set(eventId, who);
    this.named.add(who);
  }

  /** What the server should get to know now, as it's certain by now whom it's about. */
  news(): News[] {
    return [
      ...[...this.named].flatMap((who) => this.newsOf(who)),
      ...this.present().flatMap((spot) => {
        const { who, eventId, eventName } = spot;
        const pictures = this.untold(spot);
        const count = who?.portraits.length ?? 0;
        return who &&
          eventId !== null &&
          pictures.length > 0 &&
          this.isLinked(spot)
          ? [{ who, eventId, pictures, count, eventName, given: null }]
          : [];
      }),
    ];
  }

  /**
   * The server knows them now.
   *
   * @param name Who they are, null if it doesn't know
   */
  noteTold(
    { who, eventId, eventName, count, given }: News,
    name: string | null,
  ): void {
    if (given !== null) {
      given.told.set(eventId, count);

      if (given.name === null && who.given === given && !this.hasNews(who)) {
        // the server may know who it is instead
        who.given = null;
        who.told.clear();
      }

      return;
    }

    const former = this.known.get(eventId);

    if (former !== who) {
      // it may turn out to be them again
      former?.told.delete(eventId);
      this.known.set(eventId, who);
    }

    who.told.set(eventId, count);

    if (who.given !== null) {
      // in the meantime, somebody has said it
      return;
    }

    if (name !== null) {
      this.call(who, name, eventId);
      who.isRecognized = name !== eventName;
    } else if (who.namedAs === eventId) {
      this.call(who, null, null);
    }
  }

  /** The server has no such object, or not any more. */
  noteMissing({ eventId, given }: News): void {
    if (!this.present().some((spot) => spot.eventId === eventId)) {
      given?.told.set(eventId, Infinity);
    }
  }

  /**
   * What to call whoever is in each box: null if nobody knows, or undefined if there's no
   * reason to doubt what the server calls its object.
   */
  names(): Map<Spot["id"], string | null | undefined> {
    return new Map(this.present().map((spot) => [spot.id, this.nameAt(spot)]));
  }

  private nameAt(spot: Spot): string | null | undefined {
    const { who, eventId } = spot;

    if (who !== null && who.name !== null) {
      return this.isReplaced(spot) ? null : who.name;
    }

    const isKnown = eventId !== null && this.known.has(eventId);
    return isKnown && (who !== null || this.showsClothes(spot))
      ? null
      : undefined;
  }

  private present(): Spot[] {
    return [...this.spots.values()].filter(
      ({ presentAt }) => presentAt === this.time,
    );
  }

  /** Whether it's probably somebody else than who was seen in a box for sure. */
  private isReplaced({ replacedAt, until }: Spot): boolean {
    return replacedAt > until;
  }

  private noteBox(object: TrackedObject, time: number, lastTime: number): void {
    const { boxId, box, eventId, eventName, isBacked, presence } = object;
    const spot = this.spots.get(boxId) ?? {
      ...{ id: boxId, box, presentAt: time },
      ...{ eventId, eventName, linkedAt: time, isBacked },
      ...{ who: null, since: 0, until: 0, doubtAt: time, isInTouch: false },
      ...{ replacedAt: 0, glance: null, glancedAt: 0, lookedAt: 0, misses: 0 },
    };
    this.spots.set(boxId, spot);

    if (spot.presentAt < lastTime) {
      spot.replacedAt = time;
    }

    if (
      presence < 1 ||
      this.isReplaced(spot) ||
      time - spot.presentAt > MAX_GAP
    ) {
      // whoever is found there next may be somebody else
      spot.doubtAt = time;
    }

    Object.assign(spot, { box, isBacked, presentAt: time });

    if (spot.eventId !== eventId) {
      Object.assign(spot, { eventId, eventName, linkedAt: time });
    } else if (spot.eventName !== eventName) {
      spot.eventName = eventName;
      this.noteRenaming(spot);
    }
  }

  /** The server's object in a box is called something else now, or nothing. */
  private noteRenaming({ eventId, eventName }: Spot): void {
    const who = eventId === null ? undefined : this.known.get(eventId);

    if (eventId === null || !who || who.name === eventName) {
      return;
    }

    // only the server can tell whether that's about them
    this.known.delete(eventId);
    who.told.delete(eventId);

    if (who.namedAs === eventId) {
      this.call(who, null, null);
      who.given = null;
    }
  }

  /** Whether that can't be who was in the box until now. */
  private isOther(
    { who, doubtAt, until }: Spot,
    clothes: Float32Array | null,
  ): boolean {
    const least = doubtAt <= until ? SAME_IF_ALONE : SAME_CLOTHES;
    return who !== null && clothes !== null && !isLike(who, clothes, least);
  }

  /** Somebody was seen in a box for sure. */
  private meet(spot: Spot, description: Description, time: number): Somebody {
    const { clothes, face, box } = description;
    const latest = pack(description);
    let { who } = spot;

    if (this.isReplaced(spot)) {
      spot.glance = null;
    }

    if (who === null || this.isOther(spot, clothes)) {
      who = this.enter(spot, this.find(spot, clothes, time), latest, time);
    }

    spot.until = time;
    Object.assign(who, { latest, place: box, seenAt: time });

    if (clothes) {
      who.clothes = [who.clothes[0] ?? clothes, clothes];
    }

    if (face) {
      who.portraits.push(latest);
      const width = (box[2] - box[0]) * this.size.width;
      who.widest = Math.max(who.widest, width);
    }

    this.noteLink(spot);
    return who;
  }

  /** Remember which of the server's objects somebody is. */
  private noteLink(spot: Spot): void {
    if (this.isLinked(spot)) {
      spot.who!.events.add(spot.eventId!);
    }
  }

  private hasNews(who: Somebody): boolean {
    return this.newsOf(who).length > 0;
  }

  /** What the server doesn't know yet of what somebody has said. */
  private newsOf(who: Somebody): News[] {
    const { given, portraits, latest, events } = who;

    if (given === null) {
      return [];
    }

    return [...new Set([given.eventId, ...events])].flatMap((eventId) => {
      const known = given.told.get(eventId);
      const pictures =
        known === undefined && portraits.length === 0
          ? [latest]
          : portraits.slice(known);
      const count = portraits.length;
      return pictures.length > 0
        ? [{ who, eventId, pictures, count, eventName: null, given }]
        : [];
    });
  }

  private call(
    who: Somebody,
    name: string | null,
    namedAs: string | null,
  ): void {
    Object.assign(who, { name, namedAs, isRecognized: false });
  }

  /** Somebody was found in a box, so they aren't in any other one. */
  private enter(
    spot: Spot,
    known: Somebody | null,
    latest: PackedDescription,
    time: number,
  ): Somebody {
    const who = known ?? {
      ...{ clothes: [], latest, portraits: [], widest: 0 },
      ...{ events: new Set<string>(), told: new Map(), given: null },
      ...{ name: null, namedAs: null, isRecognized: false },
      ...{ place: spot.box, seenAt: time },
    };

    for (const other of this.spots.values()) {
      if (other.who === who) {
        other.who = null;
        other.doubtAt = time;
      }
    }

    this.people.add(who);
    Object.assign(spot, { who, since: time, glance: null });
    return who;
  }

  /** Who in this box may be, of those who were seen lately. */
  private find(
    spot: Spot,
    clothes: Float32Array | null,
    time: number,
  ): Somebody | null {
    if (!clothes) {
      return null;
    }

    const expected =
      spot.eventId === null ? undefined : this.known.get(spot.eventId);

    if (
      expected &&
      expected !== spot.who &&
      expected.clothes.length > 0 &&
      isLike(expected, clothes, SAME_CLOTHES) &&
      !this.isElsewhere(expected, spot)
    ) {
      return expected;
    }

    const [best] = [...this.people]
      .filter(
        (who) =>
          who !== spot.who &&
          who.clothes.length > 0 &&
          this.isInReach(who, spot.box, time) &&
          !this.isElsewhere(who, spot),
      )
      .map((who) => ({
        who,
        fit: Math.max(...who.clothes.map((worn) => likeness(worn, clothes))),
      }))
      .filter(({ fit }) => fit >= STILL_THEM)
      .sort((a, b) => b.fit - a.fit);
    return best?.who ?? null;
  }

  /** Who may be in a box, of those of whom something is known. */
  private missingAt(spot: Spot): Somebody[] {
    const present = this.present();
    return [...this.people].filter(
      (who) =>
        (who.name !== null || who.portraits.length > 0) &&
        present.every((other) => other.who !== who) &&
        this.isInReach(who, spot.box, this.time),
    );
  }

  /** Whether they are in another box without any doubt. */
  private isElsewhere(who: Somebody, spot: Spot): boolean {
    return this.present().some(
      (other) =>
        other !== spot && other.who === who && other.doubtAt <= other.until,
    );
  }

  private isInReach({ place, seenAt }: Somebody, box: Box, time: number) {
    const { width, height } = this.size;
    const absence = Math.max(0, time - seenAt);
    const way = Math.hypot(
      ((box[0] + box[2] - place[0] - place[2]) / 2) * width,
      ((box[1] + box[3] - place[1] - place[3]) / 2) * height,
    );
    const size = Math.max(box[3] - box[1], place[3] - place[1]) * height;
    const reach = REACH.atOnce + (REACH.perSecond * absence) / 1000;
    return absence <= MAX_ABSENCE && way <= reach * size;
  }

  private showsClothes({ box }: Spot): boolean {
    return (box[3] - box[1]) * this.size.height >= MIN_HEIGHT_FOR_CLOTHES;
  }

  /** What the server doesn't know yet about its object in a box. */
  private untold({ who, eventId, eventName }: Spot): PackedDescription[] {
    if (
      !who ||
      who.given ||
      eventId === null ||
      eventId === this.held?.eventId
    ) {
      return [];
    }

    const count = who.told.get(eventId);

    if (count !== undefined && who.isRecognized) {
      return [];
    }

    const portraits = who.portraits.slice(count);
    // it may be about somebody else, or whoever was there before may get a name
    const isInQuestion =
      count === undefined &&
      (eventName !== null || this.known.get(eventId)?.told.has(eventId));
    return portraits.length === 0 && isInQuestion ? [who.latest] : portraits;
  }

  /**
   * From when on somebody has to be seen in a box once more, so that it's certain which of
   * the server's objects they are. Null if there's no need to.
   */
  private confirmableAt(spot: Spot): number | null {
    const { who, eventId, until } = spot;

    if (!who || eventId === null) {
      return null;
    }

    const isOfInterest = who.given
      ? !who.events.has(eventId) && eventId !== who.given.eventId
      : this.untold(spot).length > 0;
    const from = this.linkedFrom(spot);
    return isOfInterest && until < from ? from : null;
  }

  /** From when on whoever is seen in a box is the server's object there. */
  private linkedFrom({ who, eventId, linkedAt, since }: Spot): number {
    const expected = eventId === null ? undefined : this.known.get(eventId);
    return expected === undefined || expected === who
      ? linkedAt
      : Math.max(linkedAt, since + MIN_SEEN_TIME);
  }

  /** Whether it's certain that somebody is the server's object in their box. */
  private isLinked(spot: Spot): boolean {
    const { who, eventId, isBacked, linkedAt, until } = spot;
    return (
      who !== null &&
      eventId !== null &&
      isBacked &&
      this.time - linkedAt >= MIN_LINK_TIME &&
      until >= this.linkedFrom(spot)
    );
  }

  private tasksAt(spot: Spot): Task[] {
    const { box, eventId } = spot;
    const width = (box[2] - box[0]) * this.size.width;
    const clothes = this.whenToCheck(spot);
    const face = this.whenToLookForFace(spot, width);
    const isFaceDue = face !== null && face <= this.time;
    const tasks: Task[] = [];

    if (clothes) {
      const part = isFaceDue ? "all" : "clothes";
      tasks.push({ spot, width, part, ...clothes });
    }

    if (face !== null) {
      // the server may never get to know about others
      const rank = eventId === null ? 2 : 1;
      tasks.push({ spot, width, part: "face", rank, due: face });
    }

    return tasks;
  }

  private whenToLookForFace(spot: Spot, width: number): number | null {
    const { who, box, lookedAt, misses } = spot;
    const isWanted =
      who === null ||
      (!who.isRecognized &&
        (who.portraits.length < MAX_FACES ||
          width >= MUCH_CLOSER * who.widest));

    if (width < MIN_WIDTH_FOR_FACE || box[1] < MIN_TOP || !isWanted) {
      return null;
    }

    return (
      lookedAt +
      (misses > 0 ? Math.min(MAX_WAIT, AFTER_MISS * misses) : AFTER_FACE)
    );
  }

  /** When to find out by their clothes who's in a box, null if that's of no interest. */
  private whenToCheck(spot: Spot): Pick<Task, "due" | "rank"> | null {
    const { who, eventId, eventName, until, doubtAt, lookedAt } = spot;
    const soon = lookedAt + AFTER_MISS;
    const expected = eventId === null ? undefined : this.known.get(eventId);

    if (!this.showsClothes(spot)) {
      return null;
    }

    if (who === null) {
      const missing = [
        ...(expected ? [expected] : []),
        ...this.missingAt(spot),
      ];

      if (missing.some(({ name }) => name !== null)) {
        return { due: soon, rank: 0 };
      }

      // until then, a name from before stays with the server's object
      return missing.length > 0 || eventName !== null
        ? { due: soon, rank: eventName === null ? 2 : 1 }
        : null;
    }

    const confirmable = this.confirmableAt(spot);

    if (confirmable !== null) {
      return { due: Math.max(confirmable, soon), rank: 0 };
    }

    if (who.name === null && expected !== who) {
      return null;
    }

    if (doubtAt <= until) {
      return { due: until + CHECK_TIME, rank: 1 };
    }

    const canWait = spot.isInTouch && !this.isReplaced(spot);
    return {
      due: Math.max(soon, canWait ? until + CHECK_TIME_IN_TOUCH : 0),
      rank: who.name === null ? 1 : 0,
    };
  }

  private forget(): void {
    const spots = [...this.spots.values()];

    for (const [eventId, { seenAt }] of this.known) {
      const isThere = spots.some((spot) => spot.eventId === eventId);

      if (!isThere && this.time - seenAt > MEMORY) {
        this.known.delete(eventId);
      }
    }

    for (const who of this.people) {
      const isThere = spots.some((spot) => spot.who === who);

      if (!isThere && this.time - who.seenAt > MAX_ABSENCE) {
        this.people.delete(who);
      }
    }

    for (const who of this.named) {
      if (!who.given || (!this.people.has(who) && !this.hasNews(who))) {
        this.named.delete(who);
      }
    }
  }
}
