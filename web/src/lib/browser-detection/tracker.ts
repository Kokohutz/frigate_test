/**
 * Follows objects from one answer to the next.
 *
 * Answers come a few times per second and are about a moment that has passed.
 * Knowing how an object moves lets its box glide along with it meanwhile.
 */
import { Box, Detection, intersectionOverUnion } from "./boxes";

export type TrackedObject = {
  id: number;
  label: string;
  score: number;
  box: Box;
  /** It hasn't moved for a while, like a parked car. */
  isStill: boolean;
  /** From 1 down to 0 while it's not found anymore. */
  presence: number;
};

/** An object seems real once it was found twice, or right away when it's clear. */
const CONFIRMING_LOOKS = 2;
const CLEAR_SCORE = 0.75;

/** How long the box of a lost object stays, and how long that takes to fade. */
const MIN_PATIENCE = 400;
const PATIENCE_LOOKS = 3;
const FADE = 250;

/** Guessing further ahead than this would lead boxes astray. */
const MAX_AHEAD = 250;

const STILL_AFTER = 6000;
const STILL_OVERLAP = 0.8;

/** Center x, center y, width and height. */
type Place = [number, number, number, number];

type Track = {
  id: number;
  /** The sum of the scores for each label it was given. */
  labels: Map<string, number>;
  score: number;
  place: Place;
  /** Change per millisecond. */
  speed: Place;
  time: number;
  looks: number;
  isConfirmed: boolean;
  /** Where it was when it last seemed to move. */
  restingPlace: Box;
  restingSince: number;
};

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

  /**
   * @param minScore What it takes to start following an object. Later answers may
   *   be less sure, otherwise boxes would flicker.
   */
  constructor(private readonly minScore: number) {}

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
      (track) =>
        !lost.has(track) ||
        // whatever is found only once was probably nothing
        (track.isConfirmed && time - track.time <= this.patience),
    );

    for (const detection of unmatched) {
      if (detection.score >= this.minScore) {
        this.start(detection, time);
      }
    }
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

      if (!track.isConfirmed || presence <= 0) {
        continue;
      }

      objects.push({
        id: track.id,
        label: this.label(track),
        score: track.score,
        box: toBox(this.predict(track, now)),
        isStill: now - track.restingSince > STILL_AFTER,
        presence,
      });
    }

    return objects;
  }

  clear(): void {
    this.tracks = [];
    this.lastTime = null;
  }

  private get patience(): number {
    return Math.max(MIN_PATIENCE, this.interval * PATIENCE_LOOKS);
  }

  private predict({ place, speed, time }: Track, now: number): Place {
    const ahead = Math.min(MAX_AHEAD, Math.max(0, now - time));
    return place.map((value, i) => value + speed[i] * ahead) as Place;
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
      const difference = found[i] - expected[i];
      const size = expected[i % 2 === 0 ? 2 : 3];
      // answers about the same spot always differ a little. Following that would
      // make boxes tremble, but real movement should be followed at once
      const trust = Math.min(0.85, 0.25 + Math.abs(difference / size) * 5);

      track.place[i] = expected[i] + difference * trust;
      track.speed[i] = Math.min(
        // several times its size per second is rather a mistake than a speed
        (size * 4) / 1000,
        Math.max(
          (-size * 4) / 1000,
          track.speed[i] + (difference * trust * 0.35) / elapsed,
        ),
      );
    }

    track.time = time;
    track.looks++;
    track.score += (detection.score - track.score) * 0.4;
    track.isConfirmed ||=
      track.looks >= CONFIRMING_LOOKS || detection.score >= CLEAR_SCORE;
    track.labels.set(
      detection.label,
      (track.labels.get(detection.label) ?? 0) + detection.score,
    );

    const box = toBox(track.place);

    if (intersectionOverUnion(box, track.restingPlace) < STILL_OVERLAP) {
      track.restingPlace = box;
      track.restingSince = time;
    }
  }

  private start(detection: Detection, time: number): void {
    this.tracks.push({
      id: this.nextId++,
      labels: new Map([[detection.label, detection.score]]),
      score: detection.score,
      place: toPlace(detection.box),
      speed: [0, 0, 0, 0],
      time,
      looks: 1,
      isConfirmed: detection.score >= CLEAR_SCORE,
      restingPlace: detection.box,
      restingSince: time,
    });
  }
}
