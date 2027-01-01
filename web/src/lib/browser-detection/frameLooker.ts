/** Looks at single pictures with the detection of this device, next to live ones. */
import { Box, Detection, rounded } from "./boxes";
import { copyPicture, Picture } from "./detector";
import { DetectionEngine, detectionEngine, DetectionSource } from "./engine";
import { waitFor } from "./waitFor";

/** What was found in each part of a picture. */
export type Findings = Detection[][];

type Look = {
  /** Null as soon as it's handed over. */
  picture: Picture | null;
  area: Box;
  minScore: number;
  finish: (detections: Detection[] | null) => void;
};

const MAX_ATTEMPTS = 3;

/**
 * Without a GPU, a thorough look takes longer than live pictures can wait. If there
 * are enough cores, another worker does it at the same time.
 */
const separateEngine = new DetectionEngine(["cpu"]);
const MIN_CORES = 4;

const WHOLE_PICTURE = "0,0,1,1";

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

export class FrameLooker {
  private engine = detectionEngine;
  private leaveEngine = () => {};
  private canSeparate = navigator.hardwareConcurrency >= MIN_CORES;

  private look: Look | null = null;
  /** Milliseconds that the last look took. */
  private lookTime = 0;

  private readonly source: DetectionSource;

  /** @param getShare The part of its time that the device may spend on this */
  constructor(getShare: () => number) {
    // eslint-disable-next-line @typescript-eslint/no-this-alias
    const owner = this;
    this.source = {
      kind: "recording",
      get interval() {
        return owner.lookTime / getShare();
      },
      get minScore() {
        return owner.look?.minScore ?? 0;
      },
      get area() {
        const area = owner.look?.area;
        return String(area) === WHOLE_PICTURE ? undefined : area;
      },
      take: async () => this.take(),
      receive: ({ detections, time }) => {
        this.lookTime = performance.now() - time;
        this.finish(detections);
      },
      miss: () => this.finish(null),
    };
  }

  /** The part of the last second that went by with live pictures. */
  get workload(): number {
    return this.engine.workload;
  }

  /** Get the device ready. */
  start(): void {
    this.enter(detectionEngine);
  }

  stop(): void {
    this.leaveEngine();
    this.leaveEngine = () => {};
  }

  /** Tell that there may be more time from now on. */
  wake(): void {
    this.engine.wake();
  }

  private enter(engine: DetectionEngine): void {
    this.leaveEngine();
    this.engine = engine;
    this.leaveEngine = engine.add(this.source);
  }

  /** The device may still load the model, or be turned off for now. */
  async waitForDevice(signal: AbortSignal): Promise<"gpu" | "cpu"> {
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

  /**
   * Look at some parts of a picture, one after the other.
   *
   * @returns What was found in each of them, with boxes in the whole picture. Null if
   *   the device can't do it
   */
  async lookAt(
    picture: Picture,
    areas: Box[],
    minScore: number,
    signal: AbortSignal,
  ): Promise<Findings | null> {
    const findings: Findings = [];
    let attempts = 0;

    while (findings.length < areas.length) {
      const area = areas[findings.length];
      const found = await this.lookAtPart(
        await copyPicture(picture),
        area,
        minScore,
        signal,
      );

      if (found) {
        findings.push(outside(found, area));
      } else if (++attempts === MAX_ATTEMPTS) {
        return null;
      }
    }

    return findings;
  }

  /**
   * @param picture Closed afterwards
   * @returns Null if that's gone wrong, for example because the GPU was lost
   */
  private lookAtPart(
    picture: Picture,
    area: Box,
    minScore: number,
    signal: AbortSignal,
  ): Promise<Detection[] | null> {
    return waitFor(signal, (finish) => {
      const look: Look = { picture, area, minScore, finish };
      this.look = look;
      this.engine.wake();

      return () => {
        look.picture?.close();
        this.look = null;
      };
    });
  }

  private take(): Picture | null {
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
}
