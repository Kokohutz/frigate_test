/**
 * Finds out who's there in a live picture while somebody watches it.
 *
 * Whoever has no name yet is looked at now and then, once they are close enough to see
 * their face. The server compares it with those it knows, and tells the name at once.
 */
import axios from "axios";
import {
  Box,
  Detection,
  dropDuplicates,
  intersectionOverUnion,
  shareInside,
} from "@/lib/browser-detection/boxes";
import {
  copyPicture,
  Picture,
  pictureSize,
} from "@/lib/browser-detection/detector";
import type {
  ObjectTracker,
  TrackedObject,
} from "@/lib/browser-detection/tracker";
import { describer } from "./describer";
import { likeness } from "./likeness";
import { pack, PackedDescription } from "./packed";

const LABEL = "person";

/** Faces of narrower people are too small to tell who it is, in pixels. */
const MIN_WIDTH = 50;
/** The head has to be in the picture. */
const MIN_TOP = 0.002;
/** Somebody else may cover this much of them. */
const MAX_COVERED = 0.3;
/** Boxes that overlap more are the same person, whom the light model has found twice. */
const MAX_OVERLAP = 0.4;
/** A box of the tracker is about this detection. */
const MIN_FIT = 0.6;

/** Below that, it's somebody else than before, as in frigate/people/matching.py. */
const SAME_CLOTHES = 0.45;

/** So many pictures with a face are enough, unless somebody comes much closer. */
const MAX_FACES = 4;
const MUCH_CLOSER = 1.25;
/** When to look at the same person again, in milliseconds. */
const AFTER_FACE = 700;
const AFTER_MISS = 400;
const MAX_WAIT = 2000;

/** The others on this page need the device as well. It rests this much longer. */
const REST = { fine: 2, coarse: 5 };
const MIN_REST = 200;

/**
 * At first, it's not certain which of the server's objects somebody is. A name for the
 * wrong one would stay.
 */
const MIN_LINK_TIME = 1000;
/** The server only knows of somebody once they are saved. */
const TELL_AGAIN = 1500;
/** Whatever is wrong, it won't get better. */
const MAX_FAILURES = 3;

/** Somebody in a picture that shows their face. */
type Portrait = {
  packed: PackedDescription;
  clothes: Float32Array | null;
};

type Person = {
  eventId: string | null;
  /** Since when it's known that they are this object of the server's. */
  linkedAt: number;
  isNamed: boolean;
  portraits: Portrait[];
  /** How many of them the server knows, for each of its objects that they were. */
  told: Map<string, number>;
  /** How often their face wasn't seen since the last time. */
  misses: number;
  /** How wide they were in the largest picture with a face. */
  widest: number;
  nextLook: number;
  isTelling: boolean;
  nextTell: number;
};

/** What all live pictures of this page share, so that they take turns. */
const shared = { isBusy: false, restsUntil: 0, failures: 0 };

function areOthers(a: Portrait, b: Portrait): boolean {
  return (
    a.clothes !== null &&
    b.clothes !== null &&
    likeness(a.clothes, b.clothes) < SAME_CLOTHES
  );
}

export class LivePeople {
  private readonly people = new Map<TrackedObject["id"], Person>();
  /** The one that the detection is looking at. */
  private picture: Picture | null = null;
  private isStopped = false;

  constructor(private readonly tracker: ObjectTracker) {}

  /** Keep a picture for later, before the detection gets it, if it's of any use. */
  async keep(picture: Picture): Promise<void> {
    this.drop();
    const now = performance.now();

    if (
      this.isStopped ||
      shared.isBusy ||
      shared.restsUntil > now ||
      shared.failures >= MAX_FAILURES
    ) {
      return;
    }

    const { width } = pictureSize(picture);
    const isAnybodyDue = this.tracker
      .found()
      .some((object) => this.isDue(object, width, now));

    if (isAnybodyDue) {
      this.picture = await copyPicture(picture);
    }
  }

  /**
   * Take in what was found in the picture. The tracker has to know it already.
   *
   * @param detections Also those that don't count on this camera, for example as they are
   *   in a masked area. Otherwise, their faces could be taken for those of others
   * @param time When it was taken, by the tracker's clock
   */
  look(detections: Detection[], time: number): void {
    const { picture } = this;
    this.picture = null;
    const now = performance.now();
    const objects = this.tracker.found(time);
    this.note(objects, now);

    const everybody = dropDuplicates(
      detections.filter(({ label }) => label === LABEL),
      MAX_OVERLAP,
    ).map(({ box }) => box);
    const chosen = picture && this.choose(objects, everybody, picture, now);

    if (chosen) {
      void this.describe(chosen.person, picture, chosen.box, everybody);
    } else {
      picture?.close();
    }

    for (const person of this.people.values()) {
      void this.tell(person, now);
    }
  }

  stop(): void {
    this.isStopped = true;
    this.drop();
  }

  private drop(): void {
    this.picture?.close();
    this.picture = null;
  }

  /** Keep track of who's there, and which ones of the server's objects they are. */
  private note(objects: TrackedObject[], now: number): void {
    const present = new Set(objects.map(({ id }) => id));

    for (const id of [...this.people.keys()]) {
      if (!present.has(id)) {
        this.people.delete(id);
      }
    }

    for (const { id, label, eventId, name } of objects) {
      if (label !== LABEL) {
        continue;
      }

      const person = this.people.get(id);

      if (!person) {
        this.people.set(id, {
          eventId,
          linkedAt: now,
          isNamed: name !== null,
          portraits: [],
          told: new Map(),
          misses: 0,
          widest: 0,
          nextLook: 0,
          isTelling: false,
          nextTell: 0,
        });
        continue;
      }

      person.isNamed = name !== null;

      if (person.eventId !== eventId) {
        person.eventId = eventId;
        person.linkedAt = now;
      }
    }
  }

  private isDue(
    { id, label, name, box }: TrackedObject,
    pictureWidth: number,
    now: number,
  ): boolean {
    const width = (box[2] - box[0]) * pictureWidth;
    const person = this.people.get(id);
    return (
      label === LABEL &&
      name === null &&
      width >= MIN_WIDTH &&
      box[1] >= MIN_TOP &&
      (!person ||
        (person.nextLook <= now &&
          (person.portraits.length < MAX_FACES ||
            width >= MUCH_CLOSER * person.widest)))
    );
  }

  /** Whoever was seen the least comes first, and then the closest one. */
  private choose(
    objects: TrackedObject[],
    everybody: Box[],
    picture: Picture,
    now: number,
  ): { person: Person; box: Box } | null {
    const { width } = pictureSize(picture);
    const [best] = objects
      .filter((object) => this.isDue(object, width, now))
      .flatMap((object) => {
        const person = this.people.get(object.id);
        const [found] = everybody
          .map((box) => ({
            box,
            fit: intersectionOverUnion(box, object.box),
          }))
          .filter(({ fit }) => fit >= MIN_FIT)
          .sort((a, b) => b.fit - a.fit);
        const isCovered =
          found &&
          everybody.some(
            (box) =>
              box !== found.box && shareInside(found.box, box) > MAX_COVERED,
          );
        return person && found && !isCovered
          ? [{ person, box: found.box }]
          : [];
      })
      .sort(
        (a, b) =>
          a.person.portraits.length - b.person.portraits.length ||
          b.box[2] - b.box[0] - (a.box[2] - a.box[0]),
      );

    return best ?? null;
  }

  private async describe(
    person: Person,
    picture: Picture,
    box: Box,
    everybody: Box[],
  ): Promise<void> {
    const width = (box[2] - box[0]) * pictureSize(picture).width;
    let runTime = 0;
    shared.isBusy = true;

    try {
      const { description, ...answer } = await describer.describe(
        picture,
        box,
        everybody,
        true,
      );
      runTime = answer.runTime;
      shared.failures = 0;
      const now = performance.now();

      if (description.face) {
        const { clothes } = description;
        const portrait = { packed: pack(description), clothes };

        if (person.portraits.some((former) => areOthers(former, portrait))) {
          // the box has gone over to somebody else
          person.portraits = [];
          person.told = new Map();
          person.widest = 0;
        }

        person.portraits.push(portrait);
        person.misses = 0;
        person.widest = Math.max(person.widest, width);
        person.nextLook = now + AFTER_FACE;
        void this.tell(person, now);
      } else {
        person.misses++;
        person.nextLook = now + Math.min(MAX_WAIT, AFTER_MISS * person.misses);
      }
    } catch {
      shared.failures++;
    } finally {
      const isPhone = window.matchMedia("(pointer: coarse)").matches;
      const rest = runTime * (isPhone ? REST.coarse : REST.fine);
      shared.isBusy = false;
      shared.restsUntil = performance.now() + Math.max(MIN_REST, rest);
    }
  }

  /** Tell the server what somebody looks like, as soon as it's certain who that is. */
  private async tell(person: Person, now: number): Promise<void> {
    const { eventId, portraits, told } = person;
    const known = (eventId && told.get(eventId)) || 0;
    const news = portraits.slice(known);

    if (
      this.isStopped ||
      person.isTelling ||
      // somebody may have named them, who should know better
      person.isNamed ||
      news.length === 0 ||
      eventId === null ||
      now - person.linkedAt < MIN_LINK_TIME ||
      now < person.nextTell
    ) {
      return;
    }

    person.isTelling = true;

    try {
      const { kind } = await describer.getModels();
      const { data } = await axios.post<{ name: string | null }>(
        `people/seen/${eventId}`,
        { models: kind, pictures: news.map(({ packed }) => packed) },
      );
      told.set(eventId, known + news.length);

      if (data.name) {
        this.tracker.noteName(eventId, data.name, performance.now());
      }
    } catch (error) {
      const status = axios.isAxiosError(error) && error.response?.status;

      if (status === 409) {
        // the server has other models by now, which describe everybody differently
        describer.forgetModels();
        person.portraits = [];
        person.told = new Map();
      }

      person.nextTell = performance.now() + TELL_AGAIN;
    } finally {
      person.isTelling = false;
    }
  }
}
