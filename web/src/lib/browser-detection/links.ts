/**
 * Finds out which object here is which one of the server's.
 *
 * The server says when its objects were where, but the picture that shows it may come
 * sooner or later. Once that delay is known, it's compared with the right moment. A
 * single match says little, as others walk through the same place, so they add up.
 */
import { Box, intersectionOverUnion } from "./boxes";
import { DelayGuess, MAX_DELAY } from "./delay";
import type { ServerObject } from "./tracker";

/** Where something was at a time. */
export type Step = { time: number; box: Box };

/** An object that is followed here. */
type Followed = {
  /** What it was called so far. */
  labels: ReadonlyMap<string, unknown>;
  /** Where it was lately, from old to new. */
  trail: Step[];
  eventId: string | null;
};

/** Where the server has seen one of its objects. */
type Sighting = {
  object: ServerObject;
  /** When that was by its clock, undefined if it was when that was heard here. */
  seenAt?: number;
  heardAt: number;
  /** The first of the delays that it wasn't compared with yet, null after all. */
  next: number | null;
  /** Whether it was compared with where things were lately, or at the right moment. */
  isGuessed: boolean;
  isCompared: boolean;
};

/** How well something was where the server has seen its object, the latest most. */
type Evidence = { sum: number; weight: number };

/**
 * For how long the way of an object has to be known. The picture may be ahead of the
 * server, whose news is up to some seconds old while it leaves the work to a device.
 */
export const TRAIL_TIME = 4000;
/** Nobody knows where it was if it wasn't found for longer than that. */
const MAX_GAP = 600;

/** Below that, the server's object has moved since the time before. */
const SAME_SPOT_OVERLAP = 0.7;
/** No two models draw exactly the same box, so more than that says nothing. */
const FULL_OVERLAP = 0.7;

/** How much of what was known still counts after another comparison. */
const MEMORY = 0.6;
/** The first match alone isn't quite enough to be sure. */
const DOUBT = 0.5;
/** From what on two are taken for the same. */
const MIN_CERTAINTY = 0.5;
/** The same for what might only look like a person, as people walk past it. */
const MIN_PROOF = 0.7;
/** Below that, they aren't the same. */
const REFUTED = 0.25;
/** How much better another one has to fit to take over. */
const LEAD = 0.1;

/** A list from the server may be a little older than the news about one object. */
const LIST_DELAY = 2000;
/** The server tells about each move, so after that long, an object is still there. */
const SILENCE = 1000;

/** Where something was at a time, null if that's not known. */
export function placeAt(trail: Step[], time: number): Box | null {
  const i = trail.findIndex((step) => step.time >= time);
  const before = trail[i < 0 ? trail.length - 1 : i - 1];
  const after = trail[i];

  if (before && after && after.time - before.time <= MAX_GAP * 2) {
    const share = (time - before.time) / (after.time - before.time);
    const between = (side: 0 | 1 | 2 | 3) =>
      before.box[side] + (after.box[side] - before.box[side]) * share;
    return [between(0), between(1), between(2), between(3)];
  }

  return (
    [before, after].find(
      (step) => step && Math.abs(step.time - time) <= MAX_GAP,
    )?.box ?? null
  );
}

export class ObjectLinks<Track extends Followed> {
  /** What the server has said last about each of its objects. */
  private readonly latest = new Map<string, Sighting>();
  /** What it has said lately, from old to new. */
  private sightings: Sighting[] = [];
  private readonly evidence = new Map<string, Map<Track, Evidence>>();
  private readonly delay = new DelayGuess();

  /**
   * Take in what the server says about one of its objects.
   *
   * @param time When that's heard here
   */
  note(object: ServerObject, time: number): void {
    const { seenAt } = object;

    if (seenAt !== undefined) {
      this.delay.hear(time - seenAt, time);
    }

    this.add(object, time, seenAt);
  }

  private add(object: ServerObject, heardAt: number, seenAt?: number): void {
    const before = this.latest.get(object.id)?.object;
    const isMoving =
      before !== undefined &&
      intersectionOverUnion(before.box, object.box) < SAME_SPOT_OVERLAP;
    const sighting = {
      object,
      seenAt,
      heardAt,
      // whoever stands there says nothing about the delay
      next: isMoving ? 0 : null,
      isGuessed: false,
      isCompared: false,
    };
    this.latest.set(object.id, sighting);
    this.sightings.push(sighting);
  }

  /** When it was there, by the server's clock. */
  private timeOf({ seenAt, heardAt }: Sighting): number {
    return seenAt ?? this.delay.serverTime(heardAt);
  }

  /** The server doesn't follow it anymore. */
  forget(id: string): void {
    this.sightings = this.sightings.filter(({ object }) => object.id !== id);
    this.latest.delete(id);
    this.evidence.delete(id);
  }

  /** It only follows those in this list. */
  keepOnly(ids: ReadonlySet<string>, time: number): void {
    for (const [id, sighting] of [...this.latest]) {
      if (!ids.has(id) && time - sighting.heardAt > LIST_DELAY) {
        this.forget(id);
      }
    }
  }

  /** From now on, another video shows the same, which may come sooner or later. */
  changeVideo(): void {
    this.delay.doubt();
  }

  clear(): void {
    this.latest.clear();
    this.sightings = [];
    this.evidence.clear();
    this.delay.clear();
  }

  /**
   * Compare what the server has said with what was seen here meanwhile.
   *
   * @param time When the latest picture was taken
   */
  compare(tracks: Track[], time: number): void {
    for (const { object, heardAt } of [...this.latest.values()]) {
      if (time - heardAt > SILENCE) {
        this.add(object, time);
      }
    }

    for (const matches of this.evidence.values()) {
      for (const track of [...matches.keys()]) {
        if (!tracks.includes(track)) {
          matches.delete(track);
        }
      }
    }

    for (const sighting of this.sightings) {
      const { object } = sighting;
      const candidates = tracks.filter(({ labels }) =>
        labels.has(object.label),
      );
      this.learnDelay(sighting, candidates, time);
      const delay = this.delay.value;

      if (delay === null && !sighting.isGuessed) {
        // it might have been anywhere on its way
        sighting.isGuessed = true;
        this.match(object, candidates, ({ trail }) =>
          trail.map(({ box }) => box),
        );
      } else if (
        delay !== null &&
        !sighting.isCompared &&
        this.timeOf(sighting) + delay <= time
      ) {
        sighting.isCompared = true;
        this.match(object, candidates, ({ trail }) => {
          const place = placeAt(trail, this.timeOf(sighting) + delay);
          return place && [place];
        });
      }
    }

    this.sightings = this.sightings.filter(
      ({ heardAt, next, isCompared }) =>
        time - heardAt <= MAX_DELAY && (next !== null || !isCompared),
    );
  }

  /**
   * Which object here is which one of the server's, as far as that's sure.
   *
   * @param isDoubtful Whether something might only look like a person
   */
  choose(isDoubtful: (track: Track) => boolean): Map<Track, ServerObject> {
    const pairs = [...this.evidence].flatMap(([id, matches]) =>
      [...matches.keys()].map((track) => {
        const certainty = this.certainty(track, id);
        return {
          track,
          object: this.latest.get(id)!.object,
          certainty,
          rank: certainty + (track.eventId === id ? LEAD : 0),
        };
      }),
    );
    const chosen = new Map<Track, ServerObject>();
    const taken = new Set<ServerObject>();

    for (const { track, object, certainty } of pairs.sort(
      (a, b) => b.rank - a.rank,
    )) {
      const needsProof = !object.isStill && isDoubtful(track);

      if (
        !chosen.has(track) &&
        !taken.has(object) &&
        certainty >= (needsProof ? MIN_PROOF : MIN_CERTAINTY)
      ) {
        chosen.set(track, object);
        taken.add(object);
      }
    }

    return chosen;
  }

  /** Whether it has turned out not to be what it was taken for. */
  isRefuted(track: Track): boolean {
    return (
      track.eventId !== null &&
      this.evidence.get(track.eventId)?.has(track) === true &&
      this.certainty(track, track.eventId) < REFUTED
    );
  }

  /** How sure it is that these are the same, from 0 to 1. */
  private certainty(track: Track, id: string): number {
    const { sum, weight } = this.evidence.get(id)?.get(track) ?? {
      sum: 0,
      weight: 0,
    };
    return sum / (weight + DOUBT);
  }

  /** See with which delay somebody who walks is where the server has seen them. */
  private learnDelay(sighting: Sighting, tracks: Track[], time: number): void {
    while (sighting.next !== null) {
      const delay = this.delay.at(sighting.next);

      if (delay === null) {
        sighting.next = null;
        return;
      }

      const at = this.timeOf(sighting) + delay;

      if (at > time) {
        return;
      }

      const places = tracks.flatMap(({ trail }) => {
        const place = placeAt(trail, at);
        return place ? [place] : [];
      });

      if (places.length > 0) {
        this.delay.note(
          sighting.next,
          bestOverlap(places, sighting.object.box),
        );
      }

      sighting.next++;
    }
  }

  /** @param placesOf Where something was at the time in question, null if unknown */
  private match(
    { id, box }: ServerObject,
    tracks: Track[],
    placesOf: (track: Track) => Box[] | null,
  ): void {
    const matches = this.evidence.get(id) ?? new Map<Track, Evidence>();
    this.evidence.set(id, matches);

    for (const track of tracks) {
      const places = placesOf(track);

      if (places) {
        const fit = Math.min(1, bestOverlap(places, box) / FULL_OVERLAP);
        const { sum, weight } = matches.get(track) ?? { sum: 0, weight: 0 };
        matches.set(track, {
          sum: sum * MEMORY + fit,
          weight: weight * MEMORY + 1,
        });
      }
    }
  }
}

function bestOverlap(places: Box[], box: Box): number {
  return Math.max(
    0,
    ...places.map((place) => intersectionOverUnion(place, box)),
  );
}
