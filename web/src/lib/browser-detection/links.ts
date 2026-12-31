/**
 * Finds out which object here is which one of the server's.
 *
 * The server says where its objects are, but the picture that shows it may come sooner
 * or later. Once that delay is known, each message is compared with the right moment.
 * A single match says little, as others walk through the same place, so they add up.
 */
import { Box, intersectionOverUnion } from "./boxes";
import { DelayGuess, MAX_DELAY, MIN_DELAY } from "./delay";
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

/** What the server has said about one of its objects at a time. */
type Sighting = {
  object: ServerObject;
  time: number;
  /** With how many delays it was compared, to find out the right one. */
  tried: number;
  /** Whether it was compared with where things were lately, or at the right moment. */
  isGuessed: boolean;
  isCompared: boolean;
};

/** How well something was where the server has seen its object, the latest most. */
type Evidence = { sum: number; weight: number };

/** For how long the way of an object has to be known. */
export const TRAIL_TIME = -MIN_DELAY;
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

  /** Take in what the server says about one of its objects. */
  note(object: ServerObject, time: number): void {
    const before = this.latest.get(object.id)?.object;
    const isMoving =
      before !== undefined &&
      intersectionOverUnion(before.box, object.box) < SAME_SPOT_OVERLAP;
    const sighting = {
      object,
      time,
      // whoever stands there says nothing about the delay
      tried: isMoving ? 0 : DelayGuess.DELAYS.length,
      isGuessed: false,
      isCompared: false,
    };
    this.latest.set(object.id, sighting);
    this.sightings.push(sighting);
  }

  /** Somebody was recognized. */
  rename(id: string, name: string): void {
    const sighting = this.latest.get(id);

    if (sighting) {
      sighting.object = { ...sighting.object, name };
    }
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
      if (!ids.has(id) && time - sighting.time > LIST_DELAY) {
        this.forget(id);
      }
    }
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
    for (const { object, time: saidAt } of [...this.latest.values()]) {
      if (time - saidAt > SILENCE) {
        this.note(object, time);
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
        this.add(object, candidates, ({ trail }) =>
          trail.map(({ box }) => box),
        );
      } else if (
        delay !== null &&
        !sighting.isCompared &&
        sighting.time + delay <= time
      ) {
        sighting.isCompared = true;
        this.add(object, candidates, ({ trail }) => {
          const place = placeAt(trail, sighting.time + delay);
          return place && [place];
        });
      }
    }

    this.sightings = this.sightings.filter(
      ({ time: saidAt, tried, isCompared }) =>
        time - saidAt <= MAX_DELAY &&
        (!isCompared || tried < DelayGuess.DELAYS.length),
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
    const { DELAYS } = DelayGuess;

    while (
      sighting.tried < DELAYS.length &&
      sighting.time + DELAYS[sighting.tried] <= time
    ) {
      const at = sighting.time + DELAYS[sighting.tried];
      const places = tracks.flatMap(({ trail }) => {
        const place = placeAt(trail, at);
        return place ? [place] : [];
      });

      if (places.length > 0) {
        this.delay.note(
          sighting.tried,
          bestOverlap(places, sighting.object.box),
        );
      }

      sighting.tried++;
    }
  }

  /** @param placesOf Where something was at the time in question, null if unknown */
  private add(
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
