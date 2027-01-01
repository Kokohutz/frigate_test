/** Knows what goes on in front of the cameras, from what the server tells. */
import { isAlert } from "@/lib/sounds";
import { Unusual, UnusualReason } from "@/lib/unusual";
import { CameraConfig } from "@/types/frigateConfig";
import {
  FrigateCameraState,
  FrigateEvent,
  FrigateReview,
  FrigateSounds,
} from "@/types/ws";

export type Severity = "alert" | "detection";

/** Something that somebody may want to see right now. */
export type Happening = {
  /** The server's id for it. */
  id: string;
  /** "event" is what another system has told the server, like a doorbell. */
  kind: "object" | "sound" | "event";
  camera: string;
  severity: Severity;
  label: string;
  /** Who or what the server has recognized, null if nobody in particular. */
  name: string | null;
  /** Why it stands out, null if that happens there all the time. */
  unusual: UnusualReason | null;
  /** When it has started. Like all times here, in milliseconds by the server's clock. */
  since: number;
};

type Known = Omit<Happening, "severity"> & {
  /** Null as long as it doesn't matter to anybody. */
  severity: Severity | null;
  isMoving: boolean;
  /** When the server has told about it. */
  heardAt: number;
  /** It's over then, unless there's more to tell. */
  until: number;
};

/** The server tells at least once a minute about everything that moves. */
const LOST_AFTER = 90_000;
/** A list of everything can be a little older than the latest news. */
const LIST_DELAY = 2_000;

/** Those may stand still, and are still worth watching for a while. */
const LIVING = new Set([
  "person",
  "bear",
  "bird",
  "bobcat",
  "cat",
  "cow",
  "deer",
  "dog",
  "elephant",
  "fox",
  "giraffe",
  "goat",
  "horse",
  "kangaroo",
  "opossum",
  "rabbit",
  "raccoon",
  "sheep",
  "skunk",
  "squirrel",
  "zebra",
]);
const LINGER_TIME = 60_000;

const SOUND_TIME = 10_000;
const EVENT_TIME = 30_000;

/** The end of something is missed if the connection is lost at that moment. */
const FORGET_AFTER = 3_600_000;

export class Happenings {
  private readonly cameras: ReadonlyMap<string, CameraConfig>;
  private readonly known = new Map<string, Known>();
  /** The ids of what's over, as a list from before that can still arrive. */
  private readonly former = new Set<string>();

  /** @param attributes What sub labels can tell apart from names, like "fedex" */
  constructor(
    cameras: readonly CameraConfig[],
    private readonly attributes: readonly string[] = [],
  ) {
    this.cameras = new Map(cameras.map((camera) => [camera.name, camera]));
  }

  /** What goes on at a time. */
  at(now: number): Happening[] {
    for (const { id, until } of [...this.known.values()]) {
      if (until < now - FORGET_AFTER) {
        this.known.delete(id);
      }
    }

    return [...this.known.values()].flatMap(
      ({ id, kind, camera, severity, label, name, unusual, since, until }) =>
        severity && until > now
          ? [{ id, kind, camera, severity, label, name, unusual, since }]
          : [],
    );
  }

  /** Take in news about an object. */
  noteObject({ type, after }: FrigateEvent, now: number): void {
    if (type === "end") {
      this.end(after.id);
      return;
    }

    const [subLabel] = after.sub_label ?? [null];
    const isAttribute = subLabel !== null && this.attributes.includes(subLabel);
    this.follow(
      {
        ...after,
        label: isAttribute ? subLabel : after.label,
        name: isAttribute
          ? null
          : (subLabel ?? after.recognized_license_plate?.[0] ?? null),
        severity: after.max_severity,
      },
      now,
    );
  }

  /** Take in the list of everything that's in front of a camera. */
  noteState(
    camera: string,
    state: Partial<FrigateCameraState>,
    now: number,
  ): void {
    const objects = state.objects ?? [];
    const ids = new Set(objects.map(({ id }) => id));

    for (const known of [...this.known.values()]) {
      if (
        known.kind === "object" &&
        known.camera === camera &&
        !ids.has(known.id) &&
        now - known.heardAt > LIST_DELAY
      ) {
        this.end(known.id);
      }
    }

    for (const object of objects) {
      if (!this.former.has(object.id)) {
        const label = object.label.replace("-verified", "");
        const name = object.sub_label || null;
        this.follow({ ...object, camera, label, name }, now);
      }
    }
  }

  /** Take in what the cameras hear. */
  noteSounds(sounds: FrigateSounds, now: number): void {
    for (const [camera, config] of this.cameras) {
      const { detections } = config.review;

      for (const [label, sound] of Object.entries(sounds[camera] ?? {})) {
        let severity: Severity | null = null;

        if (isAlert(config, label)) {
          severity = "alert";
        } else if (
          detections.enabled &&
          // without a list, everything counts
          (detections.labels?.includes(label) ?? true)
        ) {
          severity = "detection";
        }

        this.known.set(sound.id, {
          id: sound.id,
          kind: "sound",
          camera,
          severity,
          label,
          name: null,
          unusual: null,
          // an id starts with the time
          since: parseFloat(sound.id) * 1000 || now,
          isMoving: false,
          heardAt: now,
          until: sound.last_detection * 1000 + SOUND_TIME,
        });
      }
    }
  }

  /**
   * Take in news about a review item. What another system has told the server is only
   * there, among everything else that has happened at the same time.
   */
  noteReview({ type, before, after }: FrigateReview, now: number): void {
    const { camera, severity } = after;

    if (type === "end") {
      for (const id of after.data.detections) {
        if (this.known.get(id)?.kind === "event") {
          this.end(id);
        }
      }
    } else if (
      type !== "genai" &&
      severity !== "significant_motion" &&
      this.cameras.has(camera)
    ) {
      const former = type === "new" ? null : before.data;
      const id = after.data.detections.find(
        (id) => !this.known.has(id) && !former?.detections.includes(id),
      );

      if (id !== undefined && !this.former.has(id)) {
        const others = [...this.known.values()].map(({ label }) => label);
        const labels = after.data.objects
          .map((label) => label.replace("-verified", ""))
          .filter((label) => !former?.objects.includes(label));
        this.known.set(id, {
          id,
          kind: "event",
          camera,
          severity,
          label: labels.find((label) => !others.includes(label)) ?? "",
          name: null,
          unusual: null,
          since: now,
          isMoving: false,
          heardAt: now,
          until: now + EVENT_TIME,
        });
      }
    }
  }

  private follow(
    object: {
      id: string;
      camera: string;
      label: string;
      name: string | null;
      severity?: Severity | null;
      stationary: boolean;
      start_time?: number;
      unusual?: Unusual | null;
    },
    now: number,
  ): void {
    const { id, camera, label, name, severity = null, stationary } = object;
    const unusual = object.unusual ?? null;

    if (!this.cameras.has(camera)) {
      return;
    }

    const former = this.known.get(id);
    const since = object.start_time ? object.start_time * 1000 : now;
    let until = now + LOST_AFTER;

    if (stationary) {
      if (former?.kind === "object" && !former.isMoving) {
        until = former.until;
      } else {
        // what was there before may have been still for long
        const stillSince = former ? now : since;
        until = LIVING.has(label) ? stillSince + LINGER_TIME : now;
      }

      if (unusual) {
        // that somebody is there for long may only turn out while they stand still
        until = Math.max(until, unusual.time * 1000 + LINGER_TIME);
      }
    }

    this.known.set(id, {
      id,
      kind: "object",
      camera,
      severity,
      label,
      name,
      unusual: unusual && unusual.reason,
      since,
      isMoving: !stationary,
      heardAt: now,
      until,
    });
  }

  private end(id: string): void {
    this.known.delete(id);
    this.former.add(id);

    // this may run for months
    if (this.former.size > 1000) {
      const [oldest] = this.former;
      this.former.delete(oldest);
    }
  }
}
