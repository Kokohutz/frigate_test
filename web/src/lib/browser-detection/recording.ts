/** Finds the objects in a recording that somebody watches. */
import axios from "axios";
import { CameraConfig } from "@/types/frigateConfig";
import { Box, rounded } from "./boxes";
import { CloseUpPlan, withCloseUps } from "./closeUps";
import { detectionEngine, DetectionSource } from "./engine";
import { createObjectFilter } from "./filter";
import { Identifier, SavedObject } from "./identify";
import { RecordingFeed, resolutionOf } from "./pictures";
import { Identity, ObjectTracker, TrackedObject } from "./tracker";

export type Recording = {
  camera: CameraConfig;
  /**
   * When the picture at some point of the video was taken, in seconds since 1970, or
   * null as long as that's not known.
   */
  timeOf(videoTime: number): number | null;
};

/** The time, the score, and the left, top, right and bottom of the box. */
export type Sighting = [number, number, number, number, number, number];

/** Looks per second at the usual speed, up to twice as many if it plays faster. */
const RATE = 15;
const PHONE_FACTOR = 0.6;
const MAX_FASTER = 2;

/** Enough to notice that something comes, once there was nothing for a while. */
const QUIET_RATE = 3;
const QUIET_AFTER = 3000;

/** Following an object goes on with answers that are too unsure to start with. */
const MIN_FOLLOWED_SCORE = 0.3;

/**
 * How far the boxes may be behind when the next answer comes, in milliseconds of the
 * recording. With more, they would be beside the objects as often as around them.
 */
const MAX_LAG = 700;
/** They are only shown again if they do better than that. */
const GOOD_LAG = 500;

/** Players skip small gaps on their own, which nobody notices, in seconds. */
const MIN_JUMP = 0.5;
/** If nothing was recorded for this many seconds, somebody else may be there after it. */
const MAX_GAP = 3;

/** How often to ask when a picture was recorded until it's known, in milliseconds. */
const TIME_INTERVAL = 200;

/** Somebody who moves in on a picture has found the place after this many milliseconds. */
const VIEW_REST = 200;

/** How exactly to remember where an object was, in seconds, and for how long. */
const SIGHTING_INTERVAL = 0.4;
const MAX_SIGHTINGS = 400;

type Look = {
  /** What it has found. */
  objects: TrackedObject[];
  /** When the picture was taken, in seconds since 1970. */
  time: number;
  /** When it was shown, by the clock of the recording. */
  at: number;
};

type SavedHere = {
  /** The server's id. */
  id: string;
  label: string;
  /** What it knows about ends with this time. */
  until: number;
};

type Listeners = {
  /** It's known what is in the picture from this time, in seconds since 1970. */
  onLook(time: number): void;
  /** Something else is on screen now, so everything was forgotten. */
  onJump(): void;
  /** Whether it's played too fast for this device to keep up with it. */
  onTooFast(isTooFast: boolean): void;
};

export class RecordedObjects {
  readonly tracker: ObjectTracker;
  private readonly feed: RecordingFeed;
  private readonly identifier = new Identifier();
  private readonly sightings = new Map<TrackedObject["id"], Sighting[]>();
  /** Those that somebody has saved just now, by their id on screen. */
  private readonly savedHere = new Map<TrackedObject["id"], SavedHere>();
  private readonly source: DetectionSource;
  private readonly removeSource: () => void;
  private readonly watching = new AbortController();
  /** Changes with every jump, so it's clear whether somebody is still the same one. */
  private stretch = 0;
  /** The picture that it has looked at last, or still does. Null after a jump. */
  private taken: Pick<Look, "time" | "at"> | null = null;
  private lastLook: Look | null = null;
  /** What was there right before the last jump. */
  private former: TrackedObject[] = [];
  /** How far the boxes are behind at most, on average. */
  private lag = 0;
  private isTooFast = false;
  private lastBusy = performance.now();
  private wakeTimer: number | undefined;
  private timeTimer: number | undefined;
  private viewTimer: number | undefined;

  /** @param viewOf Tells which part of the picture somebody has moved in on, if any */
  constructor(
    readonly element: HTMLVideoElement,
    private readonly recording: Recording,
    private readonly viewOf: () => Box | null,
    private readonly listeners: Listeners,
  ) {
    const filter = createObjectFilter(recording.camera);
    this.feed = new RecordingFeed(element, this.onPicture);
    this.tracker = new ObjectTracker(filter.limitsOf, this.feed);
    const isPhone = window.matchMedia("(pointer: coarse)").matches;
    const usual = 1000 / (RATE * (isPhone ? PHONE_FACTOR : 1));
    const closeUpPlan = new CloseUpPlan(
      this.tracker,
      () => resolutionOf(element),
      viewOf,
    );

    this.source = {
      kind: "live",
      get interval() {
        const isBusy = performance.now() - lastBusy() < QUIET_AFTER;
        const faster = Math.max(1, element.playbackRate);
        return isBusy
          ? usual / Math.min(MAX_FASTER, faster)
          : 1000 / (QUIET_RATE * faster);
      },
      minScore: MIN_FOLLOWED_SCORE,
      take: async () => {
        const time = this.feed.isBlank ? null : this.getTime();

        if (time === null) {
          return null;
        }

        this.taken = { time, at: this.feed.now() };
        return this.feed.take();
      },
      get isStill() {
        return element.paused;
      },
      chooseCloseUps: (model, count) => closeUpPlan.choose(model, count),
      partInView: (model) => closeUpPlan.partInView(model),
      receive: ({ detections, closeUps, isPartial }) => {
        if (!this.taken) {
          return;
        }

        const { time, at } = this.taken;

        if (this.lastLook) {
          const passed = (at - this.lastLook.at) / 1000;
          const gap = time - this.lastLook.time - passed;

          // the browser may not have told about a jump yet
          if (passed < -MIN_JUMP || gap > MAX_GAP) {
            this.forget();
          }
        }

        this.measureLag();
        const coverage = closeUpPlan.coverageOf(closeUps, isPartial);
        const found = filter.select(
          withCloseUps(detections, closeUps, coverage),
        );
        this.tracker.update(found, at, coverage);

        if (element.paused) {
          // there may not be another look at the same picture
          this.tracker.update(found, at, coverage);
        }

        if (this.tracker.isFollowing) {
          this.lastBusy = performance.now();
        }

        this.lastLook = { objects: this.tracker.at(at), time, at };
        this.checkSpeed();
        this.note(this.lastLook);
        this.recognize();
      },
      miss: () => {
        if (element.paused) {
          // it doesn't come again by itself
          this.feed.repeat();
          this.lookAtStill();
        }
      },
    };
    const lastBusy = () => this.lastBusy;
    this.removeSource = detectionEngine.add(this.source);

    const { signal } = this.watching;
    let rate = element.playbackRate;
    element.addEventListener("pause", this.onStop, { signal });
    element.addEventListener("play", this.checkSpeed, { signal });
    element.addEventListener("seeked", this.lookAtStill, { signal });
    element.addEventListener(
      "seeking",
      () => {
        // another video only looks for the place where it has to go on
        if (!this.feed.isBlank && this.feed.skip() > MIN_JUMP) {
          this.forget();
        }
      },
      { signal },
    );
    element.addEventListener(
      "emptied",
      () => {
        window.clearTimeout(this.timeTimer);
        this.feed.stop();
      },
      { signal },
    );
    element.addEventListener(
      "ratechange",
      () => {
        this.lag *= element.playbackRate / rate;
        rate = element.playbackRate;
        this.checkSpeed();
      },
      { signal },
    );
  }

  /**
   * Get an object by its id on screen. That may be one from before a jump, as boxes only
   * disappear with the next picture, and somebody may choose one of them until then.
   */
  find(id: TrackedObject["id"]): TrackedObject | undefined {
    return [...this.tracker.at(), ...this.former].find(
      (object) => object.id === id,
    );
  }

  /** Tell that somebody moves the picture, or has moved in on a part of it. */
  noteView(): void {
    window.clearTimeout(this.viewTimer);
    this.viewTimer = window.setTimeout(() => {
      // otherwise, the next picture comes soon
      if (this.element.paused && this.viewOf()) {
        this.feed.repeat();
        this.lookAtStill();
      }
    }, VIEW_REST);
  }

  /** Tell what the server has saved around the time that's on screen. */
  setSaved(saved: SavedObject[]): void {
    this.identifier.setSaved(saved);
    // while it's paused, there won't be another look
    this.recognize();
  }

  /**
   * Let the server save an object, with what it has done so far. What it does from now
   * on follows as soon as something else is on screen.
   */
  async save({ id, label }: TrackedObject): Promise<void> {
    const { stretch } = this;
    const until = this.sightings.get(id)!.at(-1)![0];
    const savedId = await this.send(id, label);

    // otherwise, it's off the screen by now
    if (stretch === this.stretch) {
      this.savedHere.set(id, { id: savedId, label, until });
      this.recognize();
    }
  }

  close(): void {
    this.sendRest();
    this.stretch++;
    window.clearTimeout(this.wakeTimer);
    window.clearTimeout(this.timeTimer);
    window.clearTimeout(this.viewTimer);
    this.watching.abort();
    this.removeSource();
    this.feed.close();
  }

  private readonly onPicture = () => {
    if (this.feed.isBlank) {
      this.compareVideos();
    }

    detectionEngine.wake();
  };

  /** When the picture on screen was recorded, null as long as nobody can tell. */
  private getTime(): number | null {
    // the browser only tells a moment later that there's another video
    if (this.element.readyState === HTMLMediaElement.HAVE_NOTHING) {
      return null;
    }

    const time = this.recording.timeOf(this.feed.second);

    if (time === null) {
      // the player will know soon, but this may be the last picture for now
      window.clearTimeout(this.timeTimer);
      this.timeTimer = window.setTimeout(this.onPicture, TIME_INTERVAL);
    }

    return time;
  }

  /** Find out whether another video only shows the same moment in another quality. */
  private compareVideos(): void {
    const { taken } = this;
    const time = this.getTime();

    if (time === null) {
      return;
    }

    const passed = taken ? time - taken.time : Infinity;

    if (taken && passed > -MIN_JUMP && passed < MAX_GAP) {
      // then everybody stays who they are, whatever the time in the video is
      this.feed.goOn(taken.at + Math.max(0, passed) * 1000);
    } else {
      this.feed.goOn(this.feed.now());
      this.forget();
      // it's on screen already, and there may not be another picture
      this.feed.repeat();
    }
  }

  private readonly onStop = () => {
    if (this.isTooFast) {
      // where somebody was before says little about where they are now
      this.forget();
    }

    // while it was played, there was only time for a part of what there is to see in it
    this.feed.repeat();
    this.lookAtStill();
  };

  private readonly lookAtStill = () => {
    detectionEngine.wake();
    // it may have come too soon after the one before, and there won't be another one
    window.clearTimeout(this.wakeTimer);
    this.wakeTimer = window.setTimeout(
      detectionEngine.wake,
      this.source.interval,
    );
  };

  private readonly forget = () => {
    this.sendRest();
    this.stretch++;
    this.taken = null;
    this.feed.skip();

    // one jump may follow another before there was time for a look
    if (this.lastLook) {
      this.former = this.tracker.at(this.lastLook.at);
      this.lastLook = null;
    }

    this.tracker.clear();
    this.identifier.clear();
    this.sightings.clear();
    this.savedHere.clear();
    this.listeners.onJump();
  };

  private measureLag(): void {
    if (this.lastLook && !this.element.paused) {
      // nobody has seen any boxes while the page was hidden
      const lag = Math.min(2 * MAX_LAG, this.feed.now() - this.lastLook.at);
      this.lag += (lag - this.lag) * 0.3;
    }
  }

  private readonly checkSpeed = () => {
    const { paused, playbackRate } = this.element;
    // once it stands still, one look at it is enough
    const isTooFast = paused
      ? this.isTooFast && this.lastLook?.at !== this.feed.now()
      : playbackRate > 1 && this.lag > (this.isTooFast ? GOOD_LAG : MAX_LAG);

    if (isTooFast !== this.isTooFast) {
      this.isTooFast = isTooFast;
      this.listeners.onTooFast(isTooFast);
    }
  };

  /** @param savedId The server's id, if it's saved already */
  private async send(
    id: TrackedObject["id"],
    label: string,
    savedId?: string,
  ): Promise<string> {
    const { data } = await axios.post<{ id: string }>(
      `${this.recording.camera.name}/objects`,
      { label, sightings: this.sightings.get(id), id: savedId },
    );
    return data.id;
  }

  private sendRest(): void {
    for (const [id, saved] of this.savedHere) {
      if (this.sightings.get(id)!.at(-1)![0] > saved.until) {
        // it's saved already, just not all of it
        this.send(id, saved.label, saved.id).catch(() => undefined);
      }
    }
  }

  /** Remember who was where, in case that somebody wants to save it. */
  private note({ objects, time }: Look): void {
    for (const { id, score, box } of objects) {
      const sightings = this.sightings.get(id) ?? [];
      const last = sightings.at(-1);

      if (!last || time - last[0] >= SIGHTING_INTERVAL) {
        const [left, top, right, bottom] = box.map(rounded);
        sightings.push([time, rounded(score), left, top, right, bottom]);
      }

      this.sightings.set(
        id,
        sightings.length > MAX_SIGHTINGS
          ? sightings.filter((_, i) => i % 2 === 0)
          : sightings,
      );
    }
  }

  /** Tell the tracker which ones the server knows. */
  private recognize(): void {
    if (!this.lastLook) {
      return;
    }

    const { objects, time, at } = this.lastLook;
    const identities = new Map<TrackedObject["id"], Identity>();

    for (const [id, saved] of this.identifier.identify(objects, time)) {
      identities.set(id, {
        id: saved.id,
        name: saved.name,
        since: at - (time - saved.start_time) * 1000,
      });
    }

    for (const [id, saved] of this.savedHere) {
      // that's certain, unlike everything else
      if (identities.get(id)?.id !== saved.id) {
        identities.set(id, { id: saved.id, name: null });
      }
    }

    this.tracker.identify(identities);
    this.listeners.onLook(time);
  }
}
