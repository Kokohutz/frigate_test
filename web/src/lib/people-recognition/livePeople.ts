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
  intersectionOverUnion,
  shareInside,
} from "@/lib/browser-detection/boxes";
import type {
  ObjectTracker,
  TrackedObject,
} from "@/lib/browser-detection/tracker";
import { describer } from "./describer";
import { pack, PackedDescription } from "./packed";

type Picture = VideoFrame | ImageBitmap;

const LABEL = "person";

/** Faces of narrower people are too small to tell who it is, in pixels. */
const MIN_WIDTH = 50;
/** The head has to be in the picture. */
const MIN_TOP = 0.002;
/** Somebody else may cover this much of them. */
const MAX_COVERED = 0.3;
/** A box of the tracker is about this detection. */
const MIN_FIT = 0.6;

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

type Person = {
  eventId: string | null;
  /** Since when it's known that they are this object of the server's. */
  linkedAt: number;
  faces: number;
  misses: number;
  /** How wide they were in the largest picture with a face. */
  widest: number;
  nextLook: number;
  /** What the server doesn't know yet. */
  untold: PackedDescription[];
  isTelling: boolean;
  nextTell: number;
};

/** What all live pictures of this page share, so that they take turns. */
const shared = { isBusy: false, restsUntil: 0, failures: 0 };

function sizeOf(picture: Picture): [width: number, height: number] {
  return "displayWidth" in picture
    ? [picture.displayWidth, picture.displayHeight]
    : [picture.width, picture.height];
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

    const [width] = sizeOf(picture);
    const isAnybodyDue = this.tracker
      .found()
      .some((object) => this.isDue(object, width, now));

    if (isAnybodyDue) {
      this.picture =
        "displayWidth" in picture
          ? picture.clone()
          : await createImageBitmap(picture);
    }
  }

  /**
   * Take in what was found in the picture. The tracker has to know it already.
   *
   * @param time When it was taken, by the tracker's clock
   */
  look(detections: Detection[], time: number): void {
    const { picture } = this;
    this.picture = null;
    const now = performance.now();
    const objects = this.tracker.found(time);
    this.note(objects, now);

    const chosen = picture && this.choose(objects, detections, picture, now);

    if (chosen) {
      void this.describe(chosen.person, picture, chosen.box);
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

    for (const { id, label, eventId } of objects) {
      if (label !== LABEL) {
        continue;
      }

      const person = this.people.get(id);

      if (!person) {
        this.people.set(id, {
          eventId,
          linkedAt: now,
          faces: 0,
          misses: 0,
          widest: 0,
          nextLook: 0,
          untold: [],
          isTelling: false,
          nextTell: 0,
        });
      } else if (person.eventId !== eventId) {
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
          (person.faces < MAX_FACES || width >= MUCH_CLOSER * person.widest)))
    );
  }

  /** Whoever was seen the least comes first, and then the closest one. */
  private choose(
    objects: TrackedObject[],
    detections: Detection[],
    picture: Picture,
    now: number,
  ): { person: Person; box: Box } | null {
    const [width] = sizeOf(picture);
    const boxes = detections
      .filter(({ label }) => label === LABEL)
      .map(({ box }) => box);
    const [best] = objects
      .filter((object) => this.isDue(object, width, now))
      .flatMap((object) => {
        const person = this.people.get(object.id);
        const [found] = boxes
          .map((box) => ({
            box,
            fit: intersectionOverUnion(box, object.box),
          }))
          .filter(({ fit }) => fit >= MIN_FIT)
          .sort((a, b) => b.fit - a.fit);
        const isCovered =
          found &&
          boxes.some(
            (box) =>
              box !== found.box &&
              // otherwise, it's a second box of the same person
              intersectionOverUnion(box, found.box) < MIN_FIT &&
              shareInside(found.box, box) > MAX_COVERED,
          );
        return person && found && !isCovered
          ? [{ person, box: found.box }]
          : [];
      })
      .sort(
        (a, b) =>
          a.person.faces - b.person.faces ||
          b.box[2] - b.box[0] - (a.box[2] - a.box[0]),
      );

    return best ?? null;
  }

  private async describe(
    person: Person,
    picture: Picture,
    box: Box,
  ): Promise<void> {
    const [pictureWidth] = sizeOf(picture);
    const width = (box[2] - box[0]) * pictureWidth;
    let runTime = 0;
    shared.isBusy = true;

    try {
      const answer = await describer.describe(picture, box, true);
      runTime = answer.runTime;
      shared.failures = 0;
      const now = performance.now();

      if (answer.description.face) {
        person.faces++;
        person.misses = 0;
        person.widest = Math.max(person.widest, width);
        person.nextLook = now + AFTER_FACE;
        person.untold.push(pack(answer.description));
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
    const { eventId, untold } = person;

    if (
      this.isStopped ||
      person.isTelling ||
      untold.length === 0 ||
      eventId === null ||
      now - person.linkedAt < MIN_LINK_TIME ||
      now < person.nextTell
    ) {
      return;
    }

    person.isTelling = true;
    person.untold = [];

    try {
      const { kind } = await describer.getModels();
      const { data } = await axios.post<{ name: string | null }>(
        `people/seen/${eventId}`,
        { models: kind, pictures: untold },
      );

      if (data.name) {
        this.tracker.noteName(eventId, data.name, performance.now());
      }
    } catch (error) {
      const status = axios.isAxiosError(error) && error.response?.status;

      if (status === 409) {
        // the server has other models by now
        describer.forgetModels();
      } else {
        person.untold.unshift(...untold);
        person.untold.length = Math.min(person.untold.length, MAX_FACES);
      }

      person.nextTell = performance.now() + TELL_AGAIN;
    } finally {
      person.isTelling = false;
    }
  }
}
