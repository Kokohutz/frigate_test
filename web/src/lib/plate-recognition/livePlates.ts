/**
 * Reads the plates of vehicles in a live picture while somebody watches it.
 *
 * A vehicle is looked at several times while it comes closer. The server puts together
 * what all of these pictures say, and tells when it's certain.
 */
import axios from "axios";
import {
  Box,
  Detection,
  intersectionOverUnion,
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
import { hasPlate } from "@/lib/plates";
import { pack } from "./packed";
import type { PlateLook } from "./protocol";
import { plateReader } from "./reader";
import { findVehicles } from "./vehicles";

/** The plates of smaller vehicles can't be read, in pixels. */
const MIN_VEHICLE_WIDTH = 200;
/** A box of the tracker is about this detection. */
const MIN_FIT = 0.6;

/** Much more can be seen of a vehicle that looks this many times larger than before. */
const CLOSER = 1.15;
/** How long to wait until the next look otherwise. That gets longer every time. */
const MIN_PAUSE = 500;
const LONGER = 1.6;
const MAX_PAUSE = 60_000;

/** Others need the device as well, so it rests for this many times as long as it took. */
const REST = { fine: 1, coarse: 4 };
const MIN_REST = 100;
/** The server only knows of a vehicle once it's saved. */
const TELL_AGAIN = 1500;
/** So many looks wait for that, and the widest plates say the most. */
const MAX_LOOKS = 6;
/** Whatever is wrong, it won't get better. */
const MAX_FAILURES = 3;

/** What all live pictures of this page share, so that they take turns. */
const shared = { isBusy: false, restsUntil: 0, failures: 0 };

/** A vehicle that's followed here. */
type Vehicle = {
  /** How wide it was when it was looked at, in pixels. */
  width: number;
  nextLook: number;
  pause: number;
  /** What the server doesn't know yet. */
  looks: PlateLook[];
  nextTell: number;
  /** There's nothing left to find out. */
  isDone: boolean;
  /** The server calls it something else, as it hasn't noticed yet. */
  isNamed: boolean;
};

type Seen = { plate: string | null; is_sure: boolean; name: string | null };

export class LivePlates {
  /** By the ids of their boxes. */
  private vehicles = new Map<number, Vehicle>();
  private size = { width: 0, height: 0 };
  /** The picture that the detection is looking at. */
  private kept: Picture | null = null;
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

    if (!this.isStopped && this.findNext(this.tracker.found())) {
      this.kept = await copyPicture(picture);
    }
  }

  /**
   * Take in what was found in the picture. The tracker has to know it already.
   *
   * @param detections Also those that don't count on this camera, whose plates could be
   *   taken for those of others otherwise
   * @param time When it was taken, by the tracker's clock
   */
  look(detections: Detection[], time: number): void {
    const { kept } = this;
    this.kept = null;
    const found = this.tracker
      .found(time)
      .filter(({ label }) => hasPlate(label));
    this.follow(found);
    this.leaveNames(found);

    if (kept) {
      const everything = findVehicles(detections);
      // it hasn't moved on since this picture was taken
      const next = this.findNext(
        found.flatMap((object) => {
          const box = findIn(object.box, everything);
          return box ? [{ ...object, box }] : [];
        }),
      );

      if (next) {
        void this.read(next, kept, everything);
      } else {
        kept.close();
      }
    }

    this.share(found);
  }

  stop(): void {
    this.isStopped = true;
    this.drop();
  }

  private drop(): void {
    this.kept?.close();
    this.kept = null;
  }

  /** Get to know new vehicles, and forget those that are gone. */
  private follow(found: TrackedObject[]): void {
    const former = this.vehicles;
    this.vehicles = new Map(
      found.map(({ boxId }) => [
        boxId,
        former.get(boxId) ?? {
          width: 0,
          nextLook: 0,
          pause: MIN_PAUSE,
          looks: [],
          nextTell: 0,
          isDone: false,
          isNamed: false,
        },
      ]),
    );
  }

  /** Let the server tell the names that it knows, since somebody may change them. */
  private leaveNames(found: TrackedObject[]): void {
    for (const { boxId, eventName } of found) {
      const vehicle = this.vehicles.get(boxId)!;

      if (vehicle.isNamed && eventName !== null) {
        vehicle.isNamed = false;
        this.tracker.nameBox(boxId, undefined);
      }
    }
  }

  /** Choose the vehicle to look at now, which is the largest one that needs it. */
  private findNext(found: TrackedObject[]): TrackedObject | null {
    const now = performance.now();

    if (
      shared.isBusy ||
      shared.failures >= MAX_FAILURES ||
      now < shared.restsUntil
    ) {
      return null;
    }

    const [next] = found
      .filter((object) => this.isDue(object, now))
      .sort((a, b) => this.widthOf(b) - this.widthOf(a));
    return next ?? null;
  }

  private isDue(object: TrackedObject, now: number): boolean {
    const width = this.widthOf(object);

    // the server calls it by its name or its plate if that's known
    if (
      !hasPlate(object.label) ||
      object.eventName !== null ||
      width < MIN_VEHICLE_WIDTH
    ) {
      return false;
    }

    const vehicle = this.vehicles.get(object.boxId);
    return (
      !vehicle ||
      (!vehicle.isDone &&
        (now >= vehicle.nextLook || width >= CLOSER * vehicle.width))
    );
  }

  private widthOf({ box: [left, , right] }: TrackedObject): number {
    return (right - left) * this.size.width;
  }

  /** Read the plate of a vehicle with the help of a picture, which is closed afterwards. */
  private async read(
    object: TrackedObject,
    picture: Picture,
    everything: Box[],
  ): Promise<void> {
    const vehicle = this.vehicles.get(object.boxId)!;
    let runTime = 0;
    shared.isBusy = true;

    try {
      const answer = await plateReader.read(picture, object.box, everything);
      runTime = answer.runTime;
      shared.failures = 0;

      if (answer.look) {
        vehicle.looks = [...vehicle.looks, answer.look]
          .sort((a, b) => b.width - a.width)
          .slice(0, MAX_LOOKS);
      }
    } catch {
      shared.failures++;
    } finally {
      const now = performance.now();
      const width = this.widthOf(object);

      // it's worth the same effort again if it has come closer
      vehicle.pause =
        width >= CLOSER * vehicle.width
          ? MIN_PAUSE
          : Math.min(MAX_PAUSE, vehicle.pause * LONGER);
      vehicle.width = Math.max(vehicle.width, width);
      vehicle.nextLook = now + vehicle.pause;

      const isPhone = window.matchMedia("(pointer: coarse)").matches;
      const rest = runTime * (isPhone ? REST.coarse : REST.fine);
      shared.isBusy = false;
      shared.restsUntil = now + Math.max(MIN_REST, rest);
      this.share(this.tracker.found());
    }
  }

  /** Tell the server what it doesn't know yet. */
  private share(found: TrackedObject[]): void {
    if (this.isStopped) {
      return;
    }

    for (const { boxId, eventId } of found) {
      const vehicle = this.vehicles.get(boxId);

      if (
        eventId &&
        vehicle &&
        vehicle.looks.length > 0 &&
        performance.now() >= vehicle.nextTell
      ) {
        void this.tell(boxId, eventId, vehicle);
      }
    }
  }

  private async tell(
    boxId: number,
    eventId: string,
    vehicle: Vehicle,
  ): Promise<void> {
    const { looks } = vehicle;
    vehicle.looks = [];
    vehicle.nextTell = Infinity;

    try {
      const { kind } = await plateReader.getModels();
      const { data } = await axios.post<Seen>(`plates/seen/${eventId}`, {
        models: kind,
        plate: pack(looks),
      });

      if (data.is_sure) {
        vehicle.isDone = true;
        vehicle.isNamed = true;
        this.tracker.nameBox(boxId, data.name ?? data.plate);
      }

      vehicle.nextTell = 0;
    } catch (error) {
      const status = axios.isAxiosError(error) && error.response?.status;
      vehicle.nextTell = performance.now() + TELL_AGAIN;

      if (status === 409) {
        // the server has other models by now, which say other things
        plateReader.forgetModels();
      } else {
        vehicle.looks = [...looks, ...vehicle.looks]
          .sort((a, b) => b.width - a.width)
          .slice(0, MAX_LOOKS);
      }
    }
  }
}

/** Which of the vehicles that were just found is in a box. */
function findIn(box: Box, everything: Box[]): Box | null {
  const [best] = everything
    .map((found) => ({ found, fit: intersectionOverUnion(found, box) }))
    .filter(({ fit }) => fit >= MIN_FIT)
    .sort((a, b) => b.fit - a.fit);
  return best?.found ?? null;
}
