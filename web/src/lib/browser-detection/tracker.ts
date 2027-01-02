/**
 * Follows objects from one answer to the next.
 *
 * Answers come a few times per second and are about a moment that has passed.
 * Knowing how an object moves lets its box glide along with it meanwhile.
 */
import { Box, Detection, intersectionOverUnion, shareInside } from "./boxes";
import { Clock, LIVE_CLOCK } from "./clock";
import { Coverage, isShownBy } from "./closeUps";
import { GuestList } from "./guests";
import { ObjectLinks, Step, TRAIL_TIME } from "./links";

export type TrackedObject = {
  id: number;
  label: string;
  score: number;
  box: Box;
  /** When it was first seen, by the tracker's clock. */
  since: number;
  /** When it last moved, by the same clock. */
  restingSince: number;
  /** It hasn't moved for a while, like a parked car. */
  isStill: boolean;
  /** It isn't anymore where it was found first. */
  hasMoved: boolean;
  /** From 1 down to 0 while it's not found anymore. */
  presence: number;
  /** The id of the server's event about it, null if it knows of none. */
  eventId: string | null;
  /** Whether the server has seen it there lately. */
  isBacked: boolean;
  /** What the server calls its object, null if it's nobody in particular. */
  eventName: string | null;
  /** Who or what it is, as far as anybody knows. */
  name: string | null;
  /**
   * Stays the same as long as it's followed here, while the other id goes along with the
   * server's object, which may turn out to be in another box.
   */
  boxId: number;
};

/** Something that's followed, which may or may not be an object. */
export type FollowedObject = TrackedObject & {
  /** Whether it's really there, as far as this device can tell. */
  isSure: boolean;
};

/** What the server knows about an object. */
export type Identity = {
  id: string;
  name: string | null;
  /** When the server has first seen it, by the tracker's clock. */
  since?: number;
};

export type ServerObject = Identity & {
  label: string;
  box: Box;
  /** When it was there in milliseconds, by the server's clock. */
  seenAt?: number;
  /** It hasn't moved for a while. */
  isStill?: boolean;
};

/** Something that looks like a living being, but not surely, and hasn't moved so far. */
export type Doubt = {
  key: object;
  box: Box;
  /** Whether it was in the last answer. */
  isFound: boolean;
  /** Where the others are, which might be in front of it. */
  others: Box[];
};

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

/**
 * How long a small object may wait for the next close-up. Its box goes on meanwhile, for
 * longer than those of others.
 */
const MAX_EXCUSE = 600;
const MAX_EXCUSED_AHEAD = 500;

/**
 * Something may hide an object for a moment. Whatever appears within this time where
 * it can have got to is taken for the same one.
 */
const RETURN_TIME = 3000;
/**
 * How far from its way that may be, in widths and heights, at once and per second.
 */
const RETURN_REACH = [
  [0.75, 0.75],
  [0.3, 0.15],
] as const;
/** With others around, only something at this share of the way is the same one. */
const RETURN_CROWDED = 0.5;
const RETURN_SIZE_CHANGE = 1.6;

/**
 * Guessing further ahead than this would lead boxes astray. It's how long an answer
 * may take, so in a recording that plays faster, more time goes by meanwhile.
 */
const MAX_AHEAD = 250;
/** How much of a new speed to believe, as every single one is very inexact. */
const SPEED_TRUST = 0.35;

/** Nothing gets this many times larger or smaller from one answer to the next. */
const MAX_GROWTH = 2;

/** An object has left once less than this share of it is in the picture. */
const MIN_VISIBLE = 0.3;
const PICTURE: Box = [0, 0, 1, 1];

/** Something is taken for what was lost there if they share this much of one of them. */
const REPLACED_SHARE = 0.3;

const STILL_AFTER = 6000;
const STILL_OVERLAP = 0.8;
/** Boxes of small objects tremble, which isn't a movement. */
const MOVED_OVERLAP = 0.4;

/** What moves all the time, if only a little. */
const LIVING: ReadonlySet<string> = new Set([
  "person",
  "bird",
  "cat",
  "dog",
  "horse",
  "sheep",
  "cow",
  "bear",
]);
/** Whatever looks this much like a living being is taken for one at once. */
const CERTAIN_SCORE = 0.85;
/** How long somebody may sleep before it might be a coat after all. */
const LIFE_TIME = 5 * 60_000;
/**
 * Whoever stops somewhere has this long to move a little. Otherwise, the box has gone
 * over to something that stands there.
 */
const REST_TIME = 5000;
/** Before that, somebody is just walking on. */
const MIN_REST = 1000;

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
  /** Until when nobody could have expected to find it again. */
  excusedUntil: number;
  /** A close-up hasn't shown it since. */
  isMissed: boolean;
  isConfirmed: boolean;
  /** When that was so for the last time. */
  confirmedAt: number;
  /** Where it was when it last seemed to move. */
  restingPlace: Box;
  restingSince: number;
  since: number;
  /** When it was found first, even if it wasn't sure yet. */
  startedAt: number;
  firstPlace: Box;
  hasMoved: boolean;
  /** Where it has got to since, and when. */
  latestPlace: Box;
  arrivedAt: number;
  /** When something last changed there, null if nothing has so far. */
  aliveAt: number | null;
  /** Where it was lately, from old to new. */
  trail: Step[];
  eventId: string | null;
  eventName: string | null;
  /** Whether the server still sees it there. */
  isBacked: boolean;
  boxId: number;
  /** Who's in the box if that was found out here, null if it isn't who it should be. */
  person?: string | null;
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

/** Whether an object is too small to be found, as there was no close-up of it. */
function isUnfair(track: Track, coverage: Coverage | null): boolean {
  return (
    coverage !== null &&
    track.place[3] < coverage.smallHeight &&
    !isShownBy(toBox(track.place), coverage.areas)
  );
}

export class ObjectTracker {
  private tracks: Track[] = [];
  /** What was lost lately. */
  private gone: Track[] = [];
  private nextId = 1;
  private nextBoxId = 1;
  private lastTime: number | null = null;
  /** Average milliseconds between answers. */
  private interval = 200;
  private readonly links = new ObjectLinks<Track>();
  private readonly guests: GuestList;

  /**
   * @param clock The time in the pictures that the answers are about
   * @param guestLabels What only the server finds. It's shown where the server says
   * @param wantsProof Whether something has to be alive to count as a person or an
   *   animal, unless that's certain. It takes a `LifeWatch` to find out
   */
  constructor(
    private readonly limitsOf: (label: string) => ScoreLimits,
    readonly clock: Clock = LIVE_CLOCK,
    guestLabels: ReadonlySet<string> = new Set(),
    private readonly wantsProof = false,
  ) {
    this.guests = new GuestList(guestLabels, () => this.nextId++);
  }

  /**
   * Take in an answer.
   *
   * @param time When its picture was taken, by the clock
   * @param coverage What there were close-ups of, if small objects need them
   */
  update(
    detections: Detection[],
    time: number,
    coverage: Coverage | null = null,
  ): void {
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
        this.follow(track, detection, time, isUnfair(track, coverage));
      }
    }

    const maxExcuse = MAX_EXCUSE * Math.max(1, this.clock.pace);

    for (const track of lost) {
      track.isMissed ||= !isUnfair(track, coverage);

      if (!track.isMissed && time - track.time < maxExcuse) {
        track.excusedUntil = time;
      }
    }

    const tracks: Track[] = [];

    for (const track of this.tracks) {
      if (
        !lost.has(track) ||
        time - Math.max(track.time, track.excusedUntil) <= this.patience
      ) {
        tracks.push(track);
      } else if (!this.hasLeft(track)) {
        this.gone.push(track);
      }
    }

    this.tracks = tracks;
    this.gone = this.gone.filter(
      ({ confirmedAt }) => time - confirmedAt <= RETURN_TIME,
    );

    for (const detection of unmatched) {
      // later answers may be less sure, otherwise boxes would flicker
      if (detection.score >= this.limitsOf(detection.label).minScore) {
        this.start(detection, time);
      }
    }

    this.updateLinks(time);
  }

  /** Whether there's something that may turn out to be an object. */
  get isFollowing(): boolean {
    return this.tracks.length > 0;
  }

  /**
   * Tell which objects the server follows, to find out which of these they are.
   *
   * @param objects What it says about them
   * @param isAll Whether it follows no others
   */
  noteServerObjects(
    objects: ServerObject[],
    time: number,
    isAll = false,
  ): void {
    this.guests.note(objects, time);

    if (isAll) {
      const ids = new Set(objects.map(({ id }) => id));
      this.guests.keepOnly(ids, time);
      this.links.keepOnly(ids, time);
    }

    for (const object of objects) {
      this.links.note(object, time);
    }

    for (const track of this.tracks) {
      const known = objects.find(({ id }) => id === track.eventId);

      // it may have been recognized since
      if (known) {
        this.setIdentity(track, known);
      }
    }

    if (this.lastTime !== null) {
      this.updateLinks(this.lastTime);
    }
  }

  /**
   * Tell which objects of the server these are, if that's known otherwise.
   *
   * @param identities By the id that an object has here
   */
  identify(identities: ReadonlyMap<TrackedObject["id"], Identity>): void {
    for (const track of this.tracks) {
      this.setIdentity(track, identities.get(track.id));
    }
  }

  /** Tell that the server doesn't follow an object anymore. */
  noteEnd(id: string): void {
    this.guests.remove(id);
    this.links.forget(id);
  }

  /**
   * Tell who is in a box, whatever the server calls its object.
   *
   * @param name Null if it isn't who the server means, or undefined if only the server
   *   may know
   */
  nameBox(boxId: number, name: string | null | undefined): void {
    for (const track of this.tracks) {
      if (track.boxId === boxId) {
        track.person = name;
      }
    }
  }

  /** The time in the picture, in milliseconds. */
  now(): number {
    return this.clock.now();
  }

  /** Where the objects are now, or at another time after the last answer. */
  at(now = this.clock.now()): TrackedObject[] {
    return [...this.found(now), ...this.guests.at(now)];
  }

  /** The same, without those that only the server knows. */
  found(now = this.clock.now()): TrackedObject[] {
    return this.followed(now).filter(({ isSure }) => isSure);
  }

  /** The same again, with everything that might turn out to be an object. */
  followed(now = this.clock.now()): FollowedObject[] {
    if (this.clock.isBlank) {
      return [];
    }

    const objects: FollowedObject[] = [];
    const isPaused = this.clock.pace === 0;

    for (const track of this.tracks) {
      const missingFor = now - Math.max(track.time, track.excusedUntil);
      const presence = Math.min(
        1,
        (this.patience + this.interval - missingFor) / FADE,
      );

      const box = toBox(this.predict(track, now));

      if (
        presence <= 0 ||
        shareInside(box, PICTURE) < MIN_VISIBLE ||
        this.isReplaced(track, now)
      ) {
        continue;
      }

      objects.push({
        id: track.id,
        label: this.label(track),
        score: median(track.scores),
        box,
        since: track.since,
        restingSince: track.restingSince,
        isStill: now - track.restingSince > STILL_AFTER,
        hasMoved: track.hasMoved,
        // nothing changes as long as the picture stands still
        presence: isPaused ? 1 : presence,
        eventId: track.eventId,
        isBacked: track.isBacked,
        eventName: track.eventName,
        name: track.person === undefined ? track.eventName : track.person,
        boxId: track.boxId,
        isSure: track.isConfirmed && !this.isDoubtful(track, now),
      });
    }

    return objects;
  }

  /** What might only look like a person or an animal. */
  doubts(now = this.clock.now()): Doubt[] {
    const placed = this.tracks.map((track) => ({
      track,
      box: toBox(track.place),
    }));

    return placed
      .filter(({ track }) => this.needsProof(track, now))
      .map(({ track, box }) => ({
        key: track,
        box,
        isFound: track.time === this.lastTime,
        others: placed
          .filter(
            (other) => other.track.isConfirmed && !this.isDoubtful(other.track),
          )
          .map((other) => other.box),
      }));
  }

  /** Tell that something moves where this one is. */
  noteLife(key: Doubt["key"], time: number): void {
    const track = this.tracks.find((other) => other === key);

    if (track) {
      track.aliveAt = time;
    }
  }

  /** From now on, another video shows the same, which may come sooner or later. */
  changeVideo(): void {
    this.links.changeVideo();
  }

  clear(): void {
    this.tracks = [];
    this.gone = [];
    this.links.clear();
    this.guests.clear();
    this.lastTime = null;
  }

  /**
   * Find out which objects of the server these are, and whether they still are.
   *
   * @param time When the latest picture was taken
   */
  private updateLinks(time: number): void {
    this.links.compare(this.tracks, time);
    const chosen = this.links.choose((track) => this.isDoubtful(track, time));

    for (const track of this.tracks) {
      track.isBacked = chosen.has(track);
    }

    // the box of somebody may have gone over to somebody else. The server's object
    // keeps its number, wherever it turns out to be
    const changes = [...chosen]
      .filter(([track, object]) => track.eventId !== object.id)
      .map(([track, object]) => {
        const holder = this.tracks.find(({ eventId }) => eventId === object.id);
        const number = holder && { id: holder.id, since: holder.since };
        return { track, object, holder, number };
      });

    for (const track of this.tracks) {
      if (
        this.links.isRefuted(track) ||
        changes.some(({ holder }) => holder === track)
      ) {
        this.disown(track, time);
      }
    }

    for (const { track, object, number } of changes) {
      this.confirm(track, time);
      Object.assign(track, number);
      this.setIdentity(track, object);
    }
  }

  /** It isn't what it was taken for, so everything has to be found out again. */
  private disown(track: Track, time: number): void {
    track.id = this.nextId++;
    track.since = time;
    track.firstPlace = toBox(track.place);
    track.hasMoved = false;
    track.aliveAt = null;
    track.eventId = null;
    track.eventName = null;
  }

  private setIdentity(track: Track, identity: Identity | undefined): void {
    track.eventId = identity?.id ?? null;
    track.eventName = identity?.name ?? null;
    // the server may have watched it for longer than this device
    track.since = Math.min(track.since, identity?.since ?? Infinity);
  }

  /**
   * Whether something new was found where this was lost. Otherwise, there would be two
   * boxes for a moment, or for as long as a picture stands still.
   */
  private isReplaced(track: Track, now: number): boolean {
    const isPaused = this.clock.pace === 0;
    const box = toBox(track.place);
    return this.tracks.some((other) => {
      const place = toBox(other.place);
      return (
        other.isConfirmed &&
        (isPaused ? other.time : other.startedAt) > track.time &&
        !this.isDoubtful(other, now) &&
        this.label(other) === this.label(track) &&
        Math.max(shareInside(box, place), shareInside(place, box)) >
          REPLACED_SHARE
      );
    });
  }

  /** Whether it might only look like a living being. */
  private isUncertain(track: Track): boolean {
    return (
      this.wantsProof &&
      track.eventId === null &&
      LIVING.has(this.label(track)) &&
      median(track.scores) < CERTAIN_SCORE
    );
  }

  private isDoubtful(track: Track, now = this.clock.now()): boolean {
    return (
      this.isUncertain(track) &&
      (track.aliveAt === null
        ? !track.hasMoved || now - track.arrivedAt > REST_TIME
        : now - track.aliveAt > LIFE_TIME)
    );
  }

  private needsProof(track: Track, now: number): boolean {
    return (
      this.isUncertain(track) &&
      (this.isDoubtful(track, now) ||
        (track.aliveAt === null && now - track.arrivedAt > MIN_REST))
    );
  }

  private get patience(): number {
    return Math.max(MIN_PATIENCE, this.interval * PATIENCE_LOOKS);
  }

  private predict(track: Track, now: number): Place {
    const { place, speed, time, excusedUntil } = track;
    const maxAhead =
      (excusedUntil > time ? MAX_EXCUSED_AHEAD : MAX_AHEAD) * this.clock.pace;
    const ahead = Math.min(maxAhead, Math.max(0, now - time));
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
        const growth = (width * height) / (place[2] * place[3]);
        const distance = Math.hypot(
          (x - place[0]) / ((width + place[2]) / 2),
          (y - place[1]) / ((height + place[3]) / 2),
        );

        // whoever walks past a cone doesn't turn into it
        if (Math.max(growth, 1 / growth) > MAX_GROWTH) {
          continue;
        }

        if (overlap > 0.2 || (isSame && distance < 0.75)) {
          const fit = overlap + (isSame ? 0.3 : 0) - distance * 0.1;
          pairs.push({ track, detection, fit });
        }
      }
    }

    return pairs.sort((a, b) => b.fit - a.fit);
  }

  /** @param isUnfair Whether it's too small for the model to be sure this time */
  private follow(
    track: Track,
    detection: Detection,
    time: number,
    isUnfair = false,
  ): void {
    const elapsed = time - track.time;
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

      // two answers about the same picture say nothing about the speed
      if (isPosition && elapsed > 0) {
        // several times its size per second is rather a mistake than a speed
        const maxSpeed = (size * 4) / 1000;
        const speed =
          track.speed[i] + (difference * trust * SPEED_TRUST) / elapsed;
        track.speed[i] = Math.min(maxSpeed, Math.max(-maxSpeed, speed));
      }
    }

    track.time = time;
    track.isMissed = false;

    if (!isUnfair || detection.score >= median(track.scores)) {
      track.scores = [...track.scores, detection.score].slice(-MAX_SCORES);
    }

    track.labels.set(
      detection.label,
      (track.labels.get(detection.label) ?? 0) + detection.score,
    );

    const { minScore, threshold } = this.limitsOf(this.label(track));

    if (
      // what the server has recognized is there for sure
      track.isBacked ||
      (track.scores.length >= MIN_SCORES &&
        median(track.scores) >= (track.isConfirmed ? minScore : threshold))
    ) {
      this.confirm(track, time);
    } else {
      track.isConfirmed = false;
    }

    const box = toBox(track.place);

    track.trail = [
      ...track.trail.filter((step) => time - step.time <= TRAIL_TIME),
      { time, box },
    ];

    if (intersectionOverUnion(box, track.restingPlace) < STILL_OVERLAP) {
      track.restingPlace = box;
      track.restingSince = time;
    }

    track.hasMoved ||=
      intersectionOverUnion(box, track.firstPlace) < MOVED_OVERLAP;

    if (intersectionOverUnion(box, track.latestPlace) < MOVED_OVERLAP) {
      track.latestPlace = box;
      track.arrivedAt = time;
      track.aliveAt = null;
    }
  }

  /** It's really there. */
  private confirm(track: Track, time: number): void {
    // whatever was here a while ago has nothing to do with it
    if (time - track.confirmedAt > RETURN_TIME) {
      track.id = this.nextId++;
      track.since = time;
      track.firstPlace = toBox(track.place);
      track.hasMoved = false;
    }

    track.isConfirmed = true;
    track.confirmedAt = time;
  }

  private start(detection: Detection, time: number): void {
    const former = this.findFormer(detection, time);

    if (former) {
      this.gone = this.gone.filter((track) => track !== former);
      former.place = toPlace(detection.box);
      former.speed = [0, 0];
      former.time = time;
      former.startedAt = time;
      former.trail = [{ time, box: detection.box }];
      // it might be something else after all, so that has to be found out again
      former.scores = [];
      former.isConfirmed = false;
      former.eventId = null;
      former.eventName = null;
      former.isBacked = false;
      former.boxId = this.nextBoxId++;
      former.person = undefined;
      this.tracks.push(former);
      this.follow(former, detection, time);
      return;
    }

    this.tracks.push({
      // it gets one as soon as it's sure
      id: 0,
      labels: new Map([[detection.label, detection.score]]),
      scores: [detection.score],
      place: toPlace(detection.box),
      speed: [0, 0],
      time,
      excusedUntil: -Infinity,
      isMissed: false,
      isConfirmed: false,
      confirmedAt: -Infinity,
      restingPlace: detection.box,
      restingSince: time,
      since: time,
      startedAt: time,
      firstPlace: detection.box,
      hasMoved: false,
      latestPlace: detection.box,
      arrivedAt: time,
      aliveAt: null,
      trail: [{ time, box: detection.box }],
      eventId: null,
      eventName: null,
      isBacked: false,
      boxId: this.nextBoxId++,
    });
  }

  /** Whether it has walked out of the picture rather than behind something. */
  private hasLeft({ place, speed }: Track): boolean {
    const [x, y, width, height] = place;
    const ahead = this.patience + 500;
    const next = toBox([
      x + speed[0] * ahead,
      y + speed[1] * ahead,
      width,
      height,
    ]);
    return shareInside(next, PICTURE) < 0.7;
  }

  /** The object that this probably is, if it was only hidden for a moment. */
  private findFormer({ label, box }: Detection, time: number): Track | null {
    const place = toPlace(box);
    const candidates = this.gone
      .map((track) => ({ track, distance: wayFrom(track, place, time) }))
      .filter(
        ({ track, distance }) => distance <= 1 && this.label(track) === label,
      )
      .sort((a, b) => a.distance - b.distance);
    const isCrowded =
      candidates.length > 1 ||
      this.tracks.some(
        (track) =>
          time - track.confirmedAt <= RETURN_TIME &&
          track.labels.has(label) &&
          wayFrom(track, place, time) <= 1,
      );
    const nearest = candidates.at(0);

    return nearest && nearest.distance <= (isCrowded ? RETURN_CROWDED : 1)
      ? nearest.track
      : null;
  }
}

/**
 * How far a place is from where an object can have got to, from 0 to 1. More than
 * that is out of reach.
 */
function wayFrom(track: Track, place: Place, time: number): number {
  const seconds = (time - track.time) / 1000;
  const growth = place[3] / track.place[3];

  if (Math.max(growth, 1 / growth) > RETURN_SIZE_CHANGE) {
    return Infinity;
  }

  // relative to the size, since the picture's sides have different lengths
  const [x, y] = [0, 1].map((i) => {
    const size = Math.max(place[i + 2], track.place[i + 2]);
    const [atOnce, perSecond] = RETURN_REACH[i];
    const reach = size * (atOnce + perSecond * seconds);
    return {
      way: (track.speed[i] * seconds * 1000) / reach,
      offset: (place[i] - track.place[i]) / reach,
    };
  });
  // it may have gone on, or stopped anywhere on the way
  const length = x.way ** 2 + y.way ** 2;
  const share =
    length > 0
      ? Math.min(1, Math.max(0, (x.offset * x.way + y.offset * y.way) / length))
      : 0;

  return Math.hypot(x.offset - x.way * share, y.offset - y.way * share);
}
