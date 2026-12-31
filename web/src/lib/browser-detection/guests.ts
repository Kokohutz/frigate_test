/**
 * Objects that only the server knows, as a model from the library has found them.
 *
 * This device's own model doesn't find them, so their boxes stay where the server has
 * last seen them.
 */
import { type Box, intersectionOverUnion } from "./boxes";
import type { ServerObject, TrackedObject } from "./tracker";

type Guest = ServerObject & {
  number: number;
  notedAt: number;
  since: number;
  firstPlace: Box;
  restingSince: number;
};

const STILL_AFTER = 6000;
const STILL_OVERLAP = 0.8;
const MOVED_OVERLAP = 0.4;
/** A list from the server may be a little older than the news about one object. */
const LIST_DELAY = 2000;

export class GuestList {
  private guests = new Map<string, Guest>();

  /**
   * @param labels What only the server finds
   * @param createId Gives out the numbers that boxes have here
   */
  constructor(
    private readonly labels: ReadonlySet<string>,
    private readonly createId: () => number,
  ) {}

  /** @param time When the server has said so */
  note(objects: ServerObject[], time: number): void {
    for (const object of objects) {
      if (!this.labels.has(object.label)) {
        continue;
      }

      const former = this.guests.get(object.id);
      const hasRested =
        former &&
        intersectionOverUnion(former.box, object.box) >= STILL_OVERLAP;
      this.guests.set(object.id, {
        ...object,
        number: former?.number ?? this.createId(),
        notedAt: time,
        since: former?.since ?? object.since ?? time,
        firstPlace: former?.firstPlace ?? object.box,
        restingSince: hasRested ? former.restingSince : time,
      });
    }
  }

  /** Only those in this list are there. */
  keepOnly(ids: ReadonlySet<string>, time: number): void {
    for (const { id, notedAt } of this.guests.values()) {
      if (!ids.has(id) && time - notedAt > LIST_DELAY) {
        this.guests.delete(id);
      }
    }
  }

  remove(id: string): void {
    this.guests.delete(id);
  }

  clear(): void {
    this.guests.clear();
  }

  at(now: number): TrackedObject[] {
    return [...this.guests.values()].map((guest) => ({
      id: guest.number,
      label: guest.label,
      score: 1,
      box: guest.box,
      since: guest.since,
      restingSince: guest.restingSince,
      isStill: now - guest.restingSince > STILL_AFTER,
      hasMoved:
        intersectionOverUnion(guest.box, guest.firstPlace) < MOVED_OVERLAP,
      presence: 1,
      eventId: guest.id,
      isBacked: true,
      eventName: guest.name,
      name: guest.name,
      boxId: guest.number,
    }));
  }
}
