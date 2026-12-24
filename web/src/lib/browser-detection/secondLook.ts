/**
 * Goes over recordings again when this device has time to spare, to find what the
 * live detection has missed.
 *
 * The server hands out pictures just as they were recorded, so this device decodes
 * them as well. The other end is frigate/second_look/.
 */
import axios from "axios";
import { Box, combineScales, Detection, rounded } from "./boxes";
import { MAX_OVERLAP } from "./decode";
import { DetectionEngine, detectionEngine, DetectionSource } from "./engine";
import { findCodecs, KeyframeDecoder } from "./keyframes";
import { PAGE_ID } from "./serverLink";

/** In between other things, or as fast as it goes. */
export type Pace = "spare" | "full";

/** Why the server has nothing to look at for this device. */
export type IdleReason =
  | "off"
  | "done"
  /** The results of this device are of no use. */
  | "unfit"
  /** This browser can't decode what's left. */
  | "codec"
  /** What's left takes a device with a GPU. */
  | "gpu"
  /** The recordings can't be read. */
  | "missing";

export type SecondLookState =
  | { status: "off" }
  /** The model or the recordings are on their way. */
  | { status: "loading" }
  | {
      status: "looking";
      /** How many recordings a second, null as long as it's not known. */
      speed: number | null;
    }
  | { status: "idle"; reason: IdleReason }
  /** The server doesn't answer, but it will be asked again. */
  | { status: "failed" };

/** What there is to show about the picture that was looked at last. */
export type SeenPicture = {
  camera: string;
  /** Unix timestamp */
  time: number;
  /** Closed after the call. */
  frame: VideoFrame;
  detections: Detection[];
};

type PackedPicture = { time: number; looks: Box[]; data: Uint8Array };

/** Pictures from some recordings that follow each other. */
type Package = {
  id: string;
  camera: string;
  minScore: number;
  recordings: number;
  video: VideoDecoderConfig;
  pictures: PackedPicture[];
};

type Header = {
  id: string;
  camera: string;
  min_score: number;
  recordings: number;
  codec: string;
  /** What the decoder has to know, as base64. */
  description: string;
  pictures: { time: number; size: number; looks: Box[] }[];
};

/** What was found in each part of a picture. */
type Findings = Detection[][];

/** The label, the score and the four sides of the box. */
type ShortDetection = [string, number, ...Box];

type Look = {
  /** Null as soon as it's handed over. */
  picture: VideoFrame | null;
  area: Box;
  minScore: number;
  finish: (detections: Detection[] | null) => void;
};

/** The part of its time that the device may spend on this, also of the connection's. */
const SPARE_SHARE = 0.25;
/** The page has to react quickly while somebody is looking at it. */
const FULL_SHARE = 0.75;
/** With live pictures, there's less to spare, but this much always is. */
const MAX_SHARE = 0.6;
const MIN_SHARE = 0.02;

/** How long until there may be something new to look at. */
const IDLE_TIME = 120_000;
const MIN_RETRY_DELAY = 10_000;
const MAX_RETRY_DELAY = 600_000;
const MAX_ATTEMPTS = 3;

/**
 * Without a GPU, a thorough look takes longer than live pictures can wait. If there
 * are enough cores, another worker does it at the same time.
 */
const separateEngine = new DetectionEngine(["cpu"]);
const MIN_CORES = 4;

const WHOLE_PICTURE = "0,0,1,1";

function unpack(message: ArrayBuffer): Package {
  const length = new DataView(message).getUint32(0, true);
  const { id, camera, min_score, recordings, codec, description, pictures } =
    JSON.parse(
      new TextDecoder().decode(new Uint8Array(message, 4, length)),
    ) as Header;
  let start = 4 + length;

  return {
    id,
    camera,
    minScore: min_score,
    recordings,
    video: {
      codec,
      description: Uint8Array.from(atob(description), (char) =>
        char.charCodeAt(0),
      ),
      optimizeForLatency: true,
    },
    pictures: pictures.map(({ time, size, looks }) => {
      const data = new Uint8Array(message, start, size);
      start += size;
      return { time, looks, data };
    }),
  };
}

/** Translate boxes in a part of a picture to boxes in the whole. */
function outside(
  detections: Detection[],
  [left, top, right, bottom]: Box,
): Detection[] {
  const x = (value: number) => rounded(left + value * (right - left));
  const y = (value: number) => rounded(top + value * (bottom - top));

  return detections.map(({ label, score, box }) => ({
    label,
    score: rounded(score),
    box: [x(box[0]), y(box[1]), x(box[2]), y(box[3])],
  }));
}

/**
 * Wait for something that others tell.
 *
 * @param start Returns how to stop waiting, which happens if it's aborted
 */
function waitFor<T>(
  signal: AbortSignal,
  start: (resolve: (value: T) => void) => () => void,
): Promise<T> {
  return new Promise((resolve, reject) => {
    signal.throwIfAborted();
    let stop = () => {};
    const abort = () => {
      reject(signal.reason);
      stop();
    };
    signal.addEventListener("abort", abort, { once: true });
    stop = start((value) => {
      signal.removeEventListener("abort", abort);
      resolve(value);
    });
  });
}

class SecondLook {
  private state: SecondLookState = { status: "off" };
  private readonly listeners = new Set<() => void>();
  private readonly viewers = new Set<(seen: SeenPicture) => void>();

  private readonly requests = new Set<{ pace: Pace }>();
  private work: AbortController | null = null;
  private engine = detectionEngine;
  private leaveEngine = () => {};
  private canSeparate = navigator.hardwareConcurrency >= MIN_CORES;
  private endRest = () => {};

  private look: Look | null = null;
  /** Milliseconds that the last look took. */
  private lookTime = 0;
  /** What was done since the pace has changed. */
  private progress = { since: 0, recordings: 0 };

  private readonly source: DetectionSource;

  constructor() {
    // eslint-disable-next-line @typescript-eslint/no-this-alias
    const owner = this;
    this.source = {
      kind: "recording",
      get interval() {
        return owner.lookTime / owner.share;
      },
      get minScore() {
        return owner.look?.minScore ?? 0;
      },
      get area() {
        const area = owner.look?.area;
        return String(area) === WHOLE_PICTURE ? undefined : area;
      },
      take: async () => this.take(),
      receive: (detections, time) => {
        this.lookTime = performance.now() - time;
        this.finish(detections);
      },
      miss: () => this.finish(null),
    };
  }

  readonly subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  readonly getState = (): SecondLookState => this.state;

  /** Get to see every picture that was looked at. */
  watch(viewer: (seen: SeenPicture) => void): () => void {
    this.viewers.add(viewer);
    return () => this.viewers.delete(viewer);
  }

  /**
   * Look at recordings from now on.
   *
   * @returns Ends it, unless somebody else wants it as well
   */
  request(pace: Pace): () => void {
    const request = { pace };
    this.requests.add(request);
    this.adjust();

    return () => {
      this.requests.delete(request);
      this.adjust();
    };
  }

  /** Ask the server again right now. */
  retry(): void {
    if (this.work) {
      this.setState({ status: "loading" });
      this.endRest();
    }
  }

  private get isUrgent(): boolean {
    return [...this.requests].some(({ pace }) => pace === "full");
  }

  /** The part of its time that the device may spend on this at the moment. */
  private get share(): number {
    if (this.isUrgent) {
      // browsers slow down everything that waits in pages that nobody sees
      return document.hidden ? 1 : FULL_SHARE;
    }

    return Math.max(
      MIN_SHARE,
      Math.min(SPARE_SHARE, MAX_SHARE - this.engine.workload),
    );
  }

  private adjust(): void {
    this.progress = { since: performance.now(), recordings: 0 };

    if (this.requests.size === 0) {
      this.work?.abort();
      this.work = null;
      this.leaveEngine();
      this.setState({ status: "off" });
    } else if (this.work) {
      if (this.state.status === "looking") {
        this.report();
      }

      this.endRest();
      this.engine.wake();
    } else {
      this.work = new AbortController();
      this.enter(detectionEngine);
      void this.run(this.work.signal);
    }
  }

  private enter(engine: DetectionEngine): void {
    this.leaveEngine();
    this.engine = engine;
    this.leaveEngine = engine.add(this.source);
  }

  private setState(state: SecondLookState): void {
    this.state = state;
    this.listeners.forEach((listener) => listener());
  }

  /** Look at one package after the other. */
  private async run(signal: AbortSignal): Promise<void> {
    let retryDelay = MIN_RETRY_DELAY;

    while (!signal.aborted) {
      let rest: number;

      try {
        rest = await this.lookAtNext(signal);
        retryDelay = MIN_RETRY_DELAY;
      } catch {
        if (signal.aborted) {
          return;
        }

        this.setState({ status: "failed" });
        rest = retryDelay;
        retryDelay = Math.min(MAX_RETRY_DELAY, retryDelay * 2);
      }

      // timers can take a minute in pages that nobody sees
      if (rest > 0) {
        await this.rest(rest, signal).catch(() => undefined);
      }
    }
  }

  /** Returns how many milliseconds to wait until the next one. */
  private async lookAtNext(signal: AbortSignal): Promise<number> {
    if (this.state.status === "off" || this.state.status === "failed") {
      this.setState({ status: "loading" });
    }

    const kind = await this.waitForDevice(signal);
    const codecs = await findCodecs();
    const start = performance.now();
    const { data, headers } = await axios.post<ArrayBuffer>(
      "second_look/next",
      { page: PAGE_ID, kind, codecs },
      { responseType: "arraybuffer", signal },
    );
    signal.throwIfAborted();
    const reason: IdleReason | undefined = headers["x-reason"];

    if (reason) {
      this.setState({ status: "idle", reason });
      return IDLE_TIME;
    }

    const end = performance.now();
    const next = unpack(data);

    // the time before says nothing about the speed
    if (this.state.status !== "looking") {
      this.progress = { since: start, recordings: 0 };
    }

    this.report();
    const results = await this.lookAt(next, signal);
    await axios.post(
      `second_look/${next.id}/results`,
      { page: PAGE_ID, pictures: results },
      {
        signal,
        // it took so long that somebody else got it
        validateStatus: (status) => status < 300 || status === 404,
      },
    );
    signal.throwIfAborted();
    this.progress.recordings += next.recordings;
    this.report();

    // others need the connection to the server, too
    return this.isUrgent
      ? 0
      : end + (end - start) * (1 / SPARE_SHARE - 1) - performance.now();
  }

  /** The device may still load the model, or be turned off for now. */
  private async waitForDevice(signal: AbortSignal): Promise<"gpu" | "cpu"> {
    const { engine } = this;
    const kind = await waitFor<"gpu" | "cpu" | null>(signal, (resolve) => {
      const check = () => {
        const state = engine.getState();

        if (state.status === "running") {
          unsubscribe();
          resolve(state.device.kind);
        } else if (state.status === "failed" && engine === separateEngine) {
          unsubscribe();
          resolve(null);
        }
      };
      const unsubscribe = engine.subscribe(check);
      check();
      return unsubscribe;
    });

    if (kind === null) {
      this.canSeparate = false;
      this.enter(detectionEngine);
      return this.waitForDevice(signal);
    }

    if (
      kind === "cpu" &&
      engine === detectionEngine &&
      engine.isShared &&
      this.canSeparate
    ) {
      this.enter(separateEngine);
      return this.waitForDevice(signal);
    }

    return kind;
  }

  private rest(milliseconds: number, signal: AbortSignal): Promise<void> {
    return waitFor(signal, (resolve) => {
      const timer = window.setTimeout(resolve, milliseconds);
      this.endRest = () => {
        window.clearTimeout(timer);
        resolve();
      };
      return () => window.clearTimeout(timer);
    });
  }

  private report(): void {
    const { since, recordings } = this.progress;
    const seconds = (performance.now() - since) / 1000;
    this.setState({
      status: "looking",
      speed: recordings > 0 ? recordings / seconds : null,
    });
  }

  private async lookAt(
    { camera, minScore, video, pictures }: Package,
    signal: AbortSignal,
  ): Promise<(ShortDetection[][] | null)[]> {
    const decoder = new KeyframeDecoder(video);
    const results: (ShortDetection[][] | null)[] = [];

    try {
      for (const { time, looks, data } of pictures) {
        const frame = await decoder.decode(data);
        signal.throwIfAborted();

        if (!frame) {
          results.push(null);
          continue;
        }

        try {
          const findings = await this.lookAtFrame(
            frame,
            looks,
            minScore,
            signal,
          );
          results.push(
            findings &&
              findings.map((found) =>
                found.map(({ label, score, box }) => [label, score, ...box]),
              ),
          );

          if (findings) {
            this.show(camera, time, frame, findings);
          }
        } finally {
          frame.close();
        }
      }
    } finally {
      decoder.close();
    }

    return results;
  }

  private async lookAtFrame(
    frame: VideoFrame,
    looks: Box[],
    minScore: number,
    signal: AbortSignal,
  ): Promise<Findings | null> {
    const findings: Findings = [];
    let attempts = 0;

    while (findings.length < looks.length) {
      const area = looks[findings.length];
      const found = await this.lookAtPart(frame, area, minScore, signal);

      if (found) {
        findings.push(outside(found, area));
      } else if (++attempts === MAX_ATTEMPTS) {
        return null;
      }
    }

    return findings;
  }

  /** Returns null if that's gone wrong, for example because the GPU was lost. */
  private lookAtPart(
    frame: VideoFrame,
    area: Box,
    minScore: number,
    signal: AbortSignal,
  ): Promise<Detection[] | null> {
    return waitFor(signal, (finish) => {
      const look: Look = { picture: frame.clone(), area, minScore, finish };
      this.look = look;
      this.engine.wake();

      return () => {
        look.picture?.close();
        this.look = null;
      };
    });
  }

  private take(): VideoFrame | null {
    const { look } = this;
    const picture = look?.picture ?? null;

    if (look) {
      look.picture = null;
    }

    return picture;
  }

  private finish(detections: Detection[] | null): void {
    const { look } = this;

    // the answer to a look from before a pause may come after it
    if (look?.picture === null) {
      this.look = null;
      look.finish(detections);
    }
  }

  private show(
    camera: string,
    time: number,
    frame: VideoFrame,
    [whole, ...closer]: Findings,
  ): void {
    if (this.viewers.size === 0) {
      return;
    }

    // from close up, somebody may only be seen in part
    const detections = combineScales(closer.flat(), whole, MAX_OVERLAP);
    this.viewers.forEach((viewer) =>
      viewer({ camera, time, frame, detections }),
    );
  }
}

export const secondLook = new SecondLook();
