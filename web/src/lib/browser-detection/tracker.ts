/**
 * Follows objects from one answer to the next.
 *
 * Answers come a few times per second and are about a moment that has passed.
 * Knowing how an object moves lets its box glide along with it meanwhile.
 */
import { Box, Detection, intersectionOverUnion, shareInside } from "./boxes";

export type TrackedObject = {
  id: number;
  label: string;
  score: number;
  box: Box;
  /** When it was found first, as from performance.now() */
  since: number;
  /** It hasn't moved for a while, like a parked car. */
  isStill: boolean;
  /** It isn't anymore where it was found first. */
  hasMoved: boolean;
  /** From 1 down to 0 while it's not found anymore. */
  presence: number;
  /** The id of the server's event about it, null if it knows of none. */
  eventId: string | null;
};

/** An object that the server follows. */
export type ServerObject = { id: string; label: string; box: Box };

/** How sure the answers about a kind of object have to be. */
export type ScoreLimits = {
  /** To start following an object at all. */
  minScore: number;
  /** To believe that it's really there, for the typical answer. */
  threshold: number;
};

/** The typical score is the median of this many. */
const MAX_SCORES = 10;
const MIN_SCORES = 2;

/** How long the box of a lost object stays, and how long that takes to fade. */
const MIN_PATIENCE = 300;
const PATIENCE_LOOKS = 2;
const FADE = 250;

/** Guessing further ahead than this would lead boxes astray. */
const MAX_AHEAD = 250;
/** How much of a new speed to believe, as every single one is very inexact. */
const SPEED_TRUST = 0.35;

/** An object has left once less than this share of it is in the picture. */
const MIN_VISIBLE = 0.3;
const PICTURE: Box = [0, 0, 1, 1];

const STILL_AFTER = 6000;
const STILL_OVERLAP = 0.8;
/** Boxes of small objects tremble, which isn't a movement. */
const MOVED_OVERLAP = 0.4;

/**
 * The live picture is behind the server, by up to this many milliseconds. Until
 * then an object may still come by where the server has seen it.
 */
const MAX_DELAY = 6000;
const SAME_PLACE_OVERLAP = 0.5;

/** Center x, center y, width and height. */
type Place = [number, number, number, number];

type Track = {
  id: number;
  /** The sum of the scores for each label it was given. */
  labels: Map<string, number>;
  /** The latest ones, from old to new. */
  scores: number[];
  place: Place;
  /** How far the center moves per millisecond. */
  speed: [x: number, y: number];
  time: number;
  isConfirmed: boolean;
  /** Where it was when it last seemed to move. */
  restingPlace: Box;
  restingSince: number;
  since: number;
  firstPlace: Box;
  hasMoved: boolean;
  eventId: string | null;
};

function median(values: number[]): number {
  const sorted = [...values].sort((a, b) => a - b);
  const middle = sorted.length >> 1;

  return sorted.length % 2 === 1
    ? sorted[middle]
    : (sorted[middle - 1] + sorted[middle]) / 2;
}

function toPlace([left, top, right, bottom]: Box): Place {
  return [(left + right) / 2, (top + bottom) / 2, right - left, bottom - top];
}

function toBox([x, y, width, height]: Place): Box {
  return [x - width / 2, y - height / 2, x + width / 2, y + height / 2];
}

export class ObjectTracker {
  private tracks: Track[] = [];
  private nextId = 1;
  private lastTime: number | null = null;
  /** Average milliseconds between answers. */
  private interval = 200;
  /** Where the server has seen its objects lately. */
  private sightings: (ServerObject & { time: number })[] = [];

  constructor(private readonly limitsOf: (label: string) => ScoreLimits) {}

  /**
   * Take in an answer.
   *
   * @param time When its picture was taken
   */
  update(detections: Detection[], time: number): void {
    if (this.lastTime !== null) {
      const interval = Math.min(2000, Math.max(0, time - this.lastTime));
      this.interval += (interval - this.interval) * 0.2;
    }

    this.lastTime = time;
    const unmatched = new Set(detections);
    const lost = new Set(this.tracks);

    for (const { track, detection } of this.pair(detections, time)) {
      if (unmatched.has(detection) && lost.has(track)) {
        unmatched.delete(detection);
        lost.delete(track);
        this.follow(track, detection, time);
      }
    }

    this.tracks = this.tracks.filter(
      (track) => !lost.has(track) || time - track.time <= this.patience,
    );

    for (const detection of unmatched) {
      // later answers may be less sure, otherwise boxes would flicker
      if (detection.score >= this.limitsOf(detection.label).minScore) {
        this.start(detection, time);
      }
    }

    this.linkSightings(time);
  }

  /** Whether there's something that may turn out to be an object. */
  get isFollowing(): boolean {
    return this.tracks.length > 0;
  }

  /** Tell which objects the server follows, to find out which of these they are. */
  noteServerObjects(objects: ServerObject[], time: number): void {
    this.sightings.push(...objects.map((object) => ({ ...object, time })));
    this.linkSightings(time);
  }

  /** Where the objects are at a time after the last answer. */
  at(now: number): TrackedObject[] {
    const objects: TrackedObject[] = [];

    for (const track of this.tracks) {
      const missingFor = now - track.time;
      const presence = Math.min(
        1,
        (this.patience + this.interval - missingFor) / FADE,
      );

      const box = toBox(this.predict(track, now));

      if (
        !track.isConfirmed ||
        presence <= 0 ||
        shareInside(box, PICTURE) < MIN_VISIBLE
      ) {
        continue;
      }

      objects.push({
        id: track.id,
        label: this.label(track),
        score: median(track.scores),
        box,
        since: track.since,
        isStill: now - track.restingSince > STILL_AFTER,
        hasMoved: track.hasMoved,
        presence,
        eventId: track.eventId,
      });
    }

    return objects;
  }

  clear(): void {
    this.tracks = [];
    this.sightings = [];
    this.lastTime = null;
  }

  private linkSightings(time: number): void {
    this.sightings = this.sightings.filter(
      (sighting) => time - sighting.time <= MAX_DELAY,
    );
    const linked = new Set(this.tracks.map(({ eventId }) => eventId));

    for (const track of this.tracks) {
      if (track.eventId !== null) {
        continue;
      }

      const box = toBox(track.place);
      let bestOverlap = SAME_PLACE_OVERLAP;

      for (const sighting of this.sightings) {
        const overlap = intersectionOverUnion(box, sighting.box);

        if (
          overlap >= bestOverlap &&
          !linked.has(sighting.id) &&
          track.labels.has(sighting.label)
        ) {
          bestOverlap = overlap;
          track.eventId = sighting.id;
          track.isConfirmed = true;
        }
      }

      linked.add(track.eventId);
    }
  }

  private get patience(): number {
    return Math.max(MIN_PATIENCE, this.interval * PATIENCE_LOOKS);
  }

  private predict({ place, speed, time }: Track, now: number): Place {
    const ahead = Math.min(MAX_AHEAD, Math.max(0, now - time));
    const [x, y, width, height] = place;
    return [x + speed[0] * ahead, y + speed[1] * ahead, width, height];
  }

  private label({ labels }: Track): string {
    return [...labels].reduce((best, entry) =>
      entry[1] > best[1] ? entry : best,
    )[0];
  }

  /** Which detection might be which object, the best guess first. */
  private pair(
    detections: Detection[],
    time: number,
  ): { track: Track; detection: Detection }[] {
    const pairs: { track: Track; detection: Detection; fit: number }[] = [];

    for (const track of this.tracks) {
      const place = this.predict(track, time);
      const box = toBox(place);

      for (const detection of detections) {
        const isSame = track.labels.has(detection.label);
        const overlap = intersectionOverUnion(box, detection.box);
        // small objects may move by more than their size between two answers
        const [x, y, width, height] = toPlace(detection.box);
        const distance = Math.hypot(
          (x - place[0]) / ((width + place[2]) / 2),
          (y - place[1]) / ((height + place[3]) / 2),
        );

        if (overlap > 0.2 || (isSame && distance < 0.75)) {
          const fit = overlap + (isSame ? 0.3 : 0) - distance * 0.1;
          pairs.push({ track, detection, fit });
        }
      }
    }

    return pairs.sort((a, b) => b.fit - a.fit);
  }

  private follow(track: Track, detection: Detection, time: number): void {
    const elapsed = Math.max(1, time - track.time);
    const expected = this.predict(track, time);
    const found = toPlace(detection.box);

    for (let i = 0; i < 4; i++) {
      const isPosition = i < 2;
      const size = expected[i % 2 === 0 ? 2 : 3];
      const difference = found[i] - expected[i];
      // answers about the same spot always differ a little. Following that would
      // make boxes tremble, but real movement should be followed at once
      const trust = Math.min(
        0.85,
        isPosition
          ? 0.25 + Math.abs(difference / size) * 5
          : 0.3 + Math.abs(difference / size),
      );

      track.place[i] = expected[i] + difference * trust;

      if (isPosition) {
        // several times its size per second is rather a mistake than a speed
        const maxSpeed = (size * 4) / 1000;
        const speed =
          track.speed[i] + (difference * trust * SPEED_TRUST) / elapsed;
        track.speed[i] = Math.min(maxSpeed, Math.max(-maxSpeed, speed));
      }
    }

    track.time = time;
    track.scores = [...track.scores, detection.score].slice(-MAX_SCORES);
    track.labels.set(
      detection.label,
      (track.labels.get(detection.label) ?? 0) + detection.score,
    );

    const { minScore, threshold } = this.limitsOf(this.label(track));
    track.isConfirmed =
      // what the server has recognized is there for sure
      track.eventId !== null ||
      (track.scores.length >= MIN_SCORES &&
        median(track.scores) >= (track.isConfirmed ? minScore : threshold));

    const box = toBox(track.place);

    if (intersectionOverUnion(box, track.restingPlace) < STILL_OVERLAP) {
      track.restingPlace = box;
      track.restingSince = time;
    }

    track.hasMoved ||=
      intersectionOverUnion(box, track.firstPlace) < MOVED_OVERLAP;
  }

  private start(detection: Detection, time: number): void {
    this.tracks.push({
      id: this.nextId++,
      labels: new Map([[detection.label, detection.score]]),
      scores: [detection.score],
      place: toPlace(detection.box),
      speed: [0, 0],
      time,
      isConfirmed: false,
      restingPlace: detection.box,
      restingSince: time,
      since: time,
      firstPlace: detection.box,
      hasMoved: false,
      eventId: null,
    });
  }
}
