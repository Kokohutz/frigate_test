/**
 * Finds out who's there in a live picture while somebody watches it.
 *
 * Whoever has no name yet is looked at now and then, once they are close enough to see
 * their face. The server compares it with those it knows, and tells the name at once. If
 * somebody taps them to tell the name, it learns what they look like.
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
import { cutOut } from "./cutOut";
import { describer } from "./describer";
import { News, PeopleInSight, Somebody, Spot, Task } from "./inSight";

const LABEL = "person";

/** Somebody else may cover this much of them. */
const MAX_COVERED = 0.3;
/** Boxes that overlap more are the same person, whom the light model has found twice. */
const MAX_OVERLAP = 0.4;
/** A box of the tracker is about this detection. */
const MIN_FIT = 0.6;

/**
 * Others need the device as well, so it rests for this many times as long as it took. A
 * glance is over before anybody notices.
 */
const REST = { fine: 1, coarse: 4 };
const MIN_REST = 100;
/** The server only knows of somebody once they are saved. */
const TELL_AGAIN = 1500;
/** Whatever is wrong, it won't get better. */
const MAX_FAILURES = 3;
/** How long to wait for a picture of somebody who was tapped. */
const MAX_POINTING = 1500;

/** What all live pictures of this page share, so that they take turns. */
const shared = { isBusy: false, restsUntil: 0, failures: 0 };

type Kept = { picture: Picture; time: number };

/** What a picture shows of somebody who was tapped. */
type Shot = { cutOut: string; who: Promise<Somebody | null> };

/** Somebody who was tapped, so that a human can tell who it is. */
export type Pointed = {
  /** The part of the live picture with them, as an address. Null if they have left. */
  picture: Promise<string | null>;
  /**
   * Tell who it is, once the server has got to know the name.
   *
   * @param name Empty if they only aren't who it seemed
   * @returns Which box they are in now, null if they have left. Undefined if nobody was
   *   to be seen when they were tapped, so that it's only about the server's object
   */
  name: (name: string) => Promise<number | null | undefined>;
  /** Nobody is going to say anything else. */
  release: () => void;
};

/** Which of the people that were just found is in a box. */
function findIn(box: Box, everybody: Box[]): Box | null {
  const [best] = everybody
    .map((found) => ({ found, fit: intersectionOverUnion(found, box) }))
    .filter(({ fit }) => fit >= MIN_FIT)
    .sort((a, b) => b.fit - a.fit);
  return best?.found ?? null;
}

function isCovered(box: Box, everybody: Box[]): boolean {
  return everybody.some(
    (other) => other !== box && shareInside(box, other) > MAX_COVERED,
  );
}

export class LivePeople {
  private people = new PeopleInSight();
  private size = { width: 0, height: 0 };
  /** The picture that the detection is looking at, and when it was taken. */
  private kept: Kept | null = null;
  /** When to tell the server about somebody again. */
  private nextTell = new WeakMap<Somebody, number>();
  /** Which box was tapped, until there's a picture of whoever is in it. */
  private tapped: {
    boxId: number;
    take: (shot: Shot | null) => void;
  } | null = null;
  private isStopped = false;

  constructor(private readonly tracker: ObjectTracker) {}

  /** Go on, after it was stopped. */
  start(): void {
    this.isStopped = false;
  }

  /** Keep a picture for later, before the detection gets it, if it's of any use. */
  async keep(picture: Picture): Promise<void> {
    this.drop();
    this.size = pictureSize(picture);
    const isOfUse =
      this.tapped ||
      this.nextTasks().length > 0 ||
      this.nextGlances().length > 0;

    if (!this.isStopped && isOfUse) {
      const time = performance.now();
      this.kept = { picture: await copyPicture(picture), time };
    }
  }

  /** What to find out now, which others may have to wait for as well. */
  private nextTasks(): Task[] {
    return shared.restsUntil <= performance.now() && !this.isPrevented()
      ? this.people.tasks()
      : [];
  }

  /** Whom to glance at now. That takes so little time that nobody has to rest for it. */
  private nextGlances(): Spot[] {
    return this.isPrevented() ? [] : this.people.glances();
  }

  private isPrevented(): boolean {
    return shared.isBusy || shared.failures >= MAX_FAILURES;
  }

  /**
   * Somebody has tapped an object to tell who it is. That's about whoever is there in this
   * moment, whatever becomes of the object.
   *
   * @param eventId The server's object that is there
   */
  point(
    { boxId, name: former }: Pick<TrackedObject, "boxId" | "name">,
    eventId: string,
  ): Pointed {
    const { people } = this;
    const shot = this.waitForShot(boxId);

    return {
      picture: shot.then((taken) => taken?.cutOut ?? null),
      name: async (name) => {
        // the dialog may be closed by then, but this isn't over yet
        const release = people.hold(eventId);
        const who = await shot.then((taken) => taken?.who);

        if (who) {
          people.name(who, name || null, former, eventId);
        }

        release();
        this.share();
        return who ? people.boxOf(who) : undefined;
      },
      release: people.hold(eventId),
    };
  }

  /**
   * Take in what was found in the picture. The tracker has to know it already.
   *
   * @param detections Also those that don't count on this camera, for example as they are
   *   in a masked area. Otherwise, their faces could be taken for those of others
   * @param time When it was taken, by the tracker's clock
   */
  look(detections: Detection[], time: number): void {
    const { kept } = this;
    this.kept = null;
    this.people.note(this.tracker.found(time), this.size, time);

    if (kept) {
      const everybody = dropDuplicates(
        detections.filter(({ label }) => label === LABEL),
        MAX_OVERLAP,
      ).map(({ box }) => box);
      this.use(kept, everybody);
    }

    this.share();
  }

  stop(): void {
    this.isStopped = true;
    this.drop();
    this.tapped?.take(null);
  }

  /** Find out something with the help of a picture, which is closed afterwards. */
  private use(kept: Kept, everybody: Box[]): void {
    const { tapped } = this;
    const spot = tapped && this.people.spotOf(tapped.boxId);

    if (spot) {
      const box = findIn(spot.box, everybody) ?? spot.box;
      // finding out who it is closes the picture
      const shown = cutOut(kept.picture, box);
      const who = this.recognize(spot, kept, box, everybody);
      tapped.take(shown === null ? null : { cutOut: shown, who });
      return;
    }

    const [chosen] = this.nextTasks().flatMap((task) => {
      const box = findIn(task.spot.box, everybody);
      return box && !isCovered(box, everybody) ? [{ task, box }] : [];
    });

    if (chosen) {
      void this.describe(chosen.task, kept, chosen.box, everybody);
      return;
    }

    const [glanced] = this.nextGlances().flatMap((spot) => {
      const box = findIn(spot.box, everybody);
      return box ? [{ spot, box }] : [];
    });

    if (glanced) {
      void this.glance(glanced.spot, kept, glanced.box);
    } else {
      kept.picture.close();
    }
  }

  /** Wait for a picture of whoever is in a box, or null if there's none. */
  private waitForShot(boxId: number): Promise<Shot | null> {
    this.tapped?.take(null);

    return new Promise((resolve) => {
      const timer = window.setTimeout(() => tapped.take(null), MAX_POINTING);
      const tapped = {
        boxId,
        take: (shot: Shot | null) => {
          window.clearTimeout(timer);
          this.tapped = null;
          resolve(shot);
        },
      };
      this.tapped = tapped;
    });
  }

  /** Find out what somebody looks like who was tapped, null if that doesn't work. */
  private async recognize(
    spot: Spot,
    { picture, time }: Kept,
    box: Box,
    everybody: Box[],
  ): Promise<Somebody | null> {
    const { people } = this;

    try {
      const { description } = await describer.describe(picture, box, everybody);
      return people.point(spot, description, time);
    } catch {
      return null;
    }
  }

  private drop(): void {
    this.kept?.picture.close();
    this.kept = null;
  }

  /** Look whether that's still the same person. */
  private async glance(
    spot: Spot,
    { picture, time }: Kept,
    box: Box,
  ): Promise<void> {
    const { people } = this;
    shared.isBusy = true;

    try {
      const { description } = await describer.describe(
        picture,
        box,
        [],
        "glance",
      );

      shared.failures = 0;

      if (description.clothes) {
        people.noteGlance(spot, description.clothes, time);
        this.share();
      }
    } catch {
      shared.failures++;
    } finally {
      shared.isBusy = false;
    }
  }

  private async describe(
    task: Task,
    { picture, time }: Kept,
    box: Box,
    everybody: Box[],
  ): Promise<void> {
    const { people } = this;
    let runTime = 0;
    shared.isBusy = true;

    try {
      const answer = await describer.describe(
        picture,
        box,
        everybody,
        task.part,
      );
      runTime = answer.runTime;
      shared.failures = 0;
      people.learn(task, answer.description, time, performance.now());
      this.share();
    } catch {
      shared.failures++;
    } finally {
      const isPhone = window.matchMedia("(pointer: coarse)").matches;
      const rest = runTime * (isPhone ? REST.coarse : REST.fine);
      shared.isBusy = false;
      shared.restsUntil = performance.now() + Math.max(MIN_REST, rest);
    }
  }

  /** Pass on what was found out. */
  private share(): void {
    if (!this.isStopped) {
      this.showNames();
    }

    for (const news of this.people.news()) {
      // what somebody has said must not get lost
      if (!this.isStopped || news.given) {
        void this.tell(news);
      }
    }
  }

  private showNames(): void {
    for (const [boxId, name] of this.people.names()) {
      this.tracker.nameBox(boxId, name);
    }
  }

  /** Tell the server what somebody looks like, and learn who it is. */
  private async tell(news: News): Promise<void> {
    const { people } = this;
    const { who, eventId, pictures, given } = news;

    if (performance.now() < (this.nextTell.get(who) ?? 0)) {
      return;
    }

    this.nextTell.set(who, Infinity);

    try {
      const { kind } = await describer.getModels();
      const { data } = await axios.post<{ name: string | null }>(
        `people/seen/${eventId}`,
        {
          models: kind,
          pictures,
          ...(given && {
            name: given.name ?? "",
            former_name: given.former,
            is_followed: eventId !== given.eventId,
          }),
        },
      );
      people.noteTold(news, data.name);
      this.nextTell.delete(who);
      this.share();
    } catch (error) {
      const status = axios.isAxiosError(error) && error.response?.status;

      if (status === 404) {
        people.noteMissing(news);
      } else if (status === 409) {
        // the server has other models by now, which describe everybody differently
        describer.forgetModels();
        this.people = new PeopleInSight();
      }

      this.nextTell.set(who, performance.now() + TELL_AGAIN);
    }
  }
}
