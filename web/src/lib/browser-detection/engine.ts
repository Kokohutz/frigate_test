/**
 * Lends the GPU or the CPU of this device to whoever has pictures to look at.
 *
 * There's one worker for the whole page, which takes one picture after the other.
 * It always gets the newest one, so that a slow device looks less often instead of
 * falling behind.
 */
import axios from "axios";
import { baseUrl } from "@/api/baseUrl";
import { GpuTrouble } from "@/lib/gpu/trouble";
import { getSmoothState } from "@/lib/smooth-video/smoothVideo";
import { Box, Detection } from "./boxes";
import {
  BrowserModels,
  DetectionDevice,
  DetectRequest,
  GpuModel,
  LoadRequest,
  WorkerRequest,
  WorkerResponse,
} from "./protocol";

export type DetectionSource = {
  /**
   * The server only waits for a moment, so its pictures go first, unless there are so
   * many that the boxes on live pictures would fall behind. Recordings don't run away,
   * so they go last.
   */
  kind: "server" | "live" | "recording";
  /** The least number of milliseconds between two looks, which may change. */
  readonly interval: number;
  readonly minScore: number;
  /** The part of the picture to look at, if it's not all of it. */
  readonly area?: Box;
  /** The newest picture, or null if this source has already handed it out. */
  take(): Promise<DetectRequest["picture"] | null>;
  /**
   * @param time When the picture was taken, as from performance.now()
   * @param runTime Milliseconds of work for the device
   */
  receive(detections: Detection[], time: number, runTime: number): void;
  /** Called instead if the device couldn't look at the picture. */
  miss?(): void;
};

export type EngineState =
  /** The server doesn't have the models. */
  | { status: "unavailable" }
  | { status: "idle" }
  | { status: "loading" }
  | {
      status: "running";
      device: DetectionDevice;
      /** Typical milliseconds per look, null before the first. */
      lookTime: number | null;
      /** Looks in the last second, apart from recordings. */
      rate: number;
      /** How many looks per second it could do if there was that much to see. */
      maxRate: number | null;
      /** Why it isn't the GPU, null if it is, or if nobody has asked for that. */
      gpuTrouble: GpuTrouble | null;
    }
  | { status: "failed"; message: string };

/** The part of its time that the device may spend on this, the rest is for others. */
const SHARE = 0.6;
const PHONE_SHARE = 0.5;

/**
 * What a CPU may spend on a look, depending on how many live pictures share it.
 * Boxes can't follow objects that are looked at too rarely.
 */
const MIN_BUDGET = 30;
const MAX_BUDGET = 120;
const CPU_LOOKS_PER_SECOND = 5;

/** A GPU this slow would also make the page stutter. */
const SLOW_GPU_LOOK = 150;
/**
 * Whoever moves is better followed with a smaller model than with one this slow. It only
 * finds about 3 of 4 objects that the larger one finds though.
 */
const SLUGGISH_GPU_LOOK = 80;
/** A GPU this quick has the time for the larger one, which takes not quite twice as long. */
const QUICK_GPU_LOOK = 35;
/** What it takes to be certain of that. */
const MIN_GPU_LOOKS = 3;
const MIN_GPU_TIME = 1500;

const MEASURED_LOOKS = 12;

const PRIORITIES: DetectionSource["kind"][] = ["server", "live", "recording"];
/** After this many milliseconds, the boxes on a live picture can't wait any longer. */
const MAX_LIVE_DELAY = 100;

/** The first start has to download the model. */
const LOAD_TIMEOUT = 180_000;
const LOOK_TIMEOUT = 20_000;
const MAX_FAILURES = 3;

/** How long everything stays ready after the last source has left. */
const KEEP_READY = 60_000;

const UNFIT_GPU_KEY = "browser-detection-unfit-gpu";
const SIZE_KEY = "browser-detection-size";
/** For tests on machines without a GPU, which the browser then simulates. */
const SOFTWARE_GPU_KEY = "browser-detection-software-gpu";

class Closed extends Error {}

/**
 * GPUs that can do it, but not well enough. That's remembered, or else the boxes would
 * come late or be wrong each time the page is opened.
 */
function loadUnfitGpu(model: string): GpuTrouble | null {
  try {
    const unfit: { model: string; trouble: GpuTrouble } | null = JSON.parse(
      localStorage.getItem(UNFIT_GPU_KEY) ?? "null",
    );
    return unfit?.model === model ? unfit.trouble : null;
  } catch {
    // an older version has written it
    return null;
  }
}

function storeUnfitGpu(model: string, trouble: GpuTrouble): void {
  localStorage.setItem(UNFIT_GPU_KEY, JSON.stringify({ model, trouble }));
}

function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function isPhone(): boolean {
  return window.matchMedia("(pointer: coarse)").matches;
}

/** Which size of the model suits this GPU, as far as that's known. */
type SizeChoice = {
  /** The id of the model. */
  model: string;
  index: number;
  /** A larger one was too slow. */
  isLargest: boolean;
};

function loadSizeChoice({ id, sizes }: GpuModel): SizeChoice {
  try {
    const choice: SizeChoice | null = JSON.parse(
      localStorage.getItem(SIZE_KEY) ?? "null",
    );

    if (choice?.model === id && choice.index in sizes) {
      return choice;
    }
  } catch {
    // something else has written it
  }

  return {
    model: id,
    index: isPhone() ? sizes.length - 1 : 0,
    isLargest: false,
  };
}

/** Returns null if this server has none. */
async function fetchModels(): Promise<BrowserModels | null> {
  try {
    const { data } = await axios.get<BrowserModels>("browser_detection/models");
    return data;
  } catch (error) {
    if (axios.isAxiosError(error) && error.response?.status === 404) {
      return null;
    }

    throw error;
  }
}

/** A worker, which gets one request at a time. */
class Connection {
  private readonly worker = new Worker(
    new URL("./detection.worker.ts", import.meta.url),
    { type: "module" },
  );
  private settle: ((outcome: WorkerResponse | Error) => void) | null = null;

  constructor(onLost: (connection: Connection, message: string) => void) {
    this.worker.onmessage = ({ data }: MessageEvent<WorkerResponse>) => {
      if (data.type === "lost") {
        onLost(this, data.message);
      } else {
        this.settle?.(data);
      }
    };
    this.worker.onerror = ({ message }) => this.settle?.(new Error(message));
  }

  ask(
    request: WorkerRequest,
    timeout: number,
    transfer: Transferable[] = [],
  ): Promise<WorkerResponse> {
    return new Promise((resolve, reject) => {
      const timer = window.setTimeout(
        () => this.settle?.(new Error("The device doesn't answer")),
        timeout,
      );
      this.settle = (outcome) => {
        window.clearTimeout(timer);
        this.settle = null;

        if (outcome instanceof Error) {
          reject(outcome);
        } else {
          resolve(outcome);
        }
      };
      this.worker.postMessage(request, transfer);
    });
  }

  close(): void {
    this.worker.terminate();
    this.settle?.(new Closed());
  }
}

export class DetectionEngine {
  private state: EngineState = { status: "idle" };
  private readonly listeners = new Set<() => void>();
  /** With the time of their last look. */
  private readonly sources = new Map<DetectionSource, number>();

  private models: BrowserModels | null = null;
  private connection: Connection | null = null;
  /** Set as soon as the device is ready. */
  private device: DetectionDevice | null = null;
  private isBusy = false;
  private isWokenMeanwhile = false;
  private restsUntil = 0;
  private nextId = 1;
  private gpuTrouble: GpuTrouble | null = null;
  /** Which size of the model runs on the GPU. */
  private size: SizeChoice | null = null;
  private failures = 0;
  /** Milliseconds that the last looks took. */
  private lookTimes: number[] = [];
  /** What was done in the last second, apart from recordings. */
  private looks: { time: number; runTime: number }[] = [];
  private wakeTimer: number | undefined;
  private stopTimer: number | undefined;
  private reportTimer: number | undefined;

  /** @param kinds What to try, in this order */
  constructor(private readonly kinds: ("gpu" | "cpu")[] = ["gpu", "cpu"]) {}

  readonly subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  readonly getState = (): EngineState => this.state;

  /** Let the device look at the pictures of a source, until it's removed. */
  add(source: DetectionSource): () => void {
    this.sources.set(source, 0);
    window.clearTimeout(this.stopTimer);

    if (this.state.status === "idle") {
      void this.start();
    }

    this.wake();

    return () => {
      this.sources.delete(source);

      if (this.sources.size === 0) {
        window.clearTimeout(this.stopTimer);
        this.stopTimer = window.setTimeout(() => this.stop(), KEEP_READY);
      }
    };
  }

  /** Whether the pictures come from several sources. */
  get isShared(): boolean {
    return this.sources.size > 1;
  }

  /** The part of the last second that went by with live pictures. */
  get workload(): number {
    const now = performance.now();
    return (
      this.looks
        .filter(({ time }) => now - time <= 1000)
        .reduce((sum, { runTime }) => sum + runTime, 0) / 1000
    );
  }

  /** Tell that a source has a new picture. */
  readonly wake = (): void => {
    this.isWokenMeanwhile = this.isBusy;

    if (!this.device || this.isBusy) {
      return;
    }

    window.clearTimeout(this.wakeTimer);
    const now = performance.now();
    const rest = this.restsUntil - now;
    let nextWake = rest > 1 ? rest : Infinity;

    const isLate = ({ kind, interval }: DetectionSource, lastLook: number) =>
      kind === "live" && now - lastLook > interval + MAX_LIVE_DELAY;

    const due = [...this.sources]
      .filter(([{ kind, interval }, lastLook]) => {
        const wait = lastLook + interval - now;

        // live pictures wake the engine when they appear, those of recordings wait
        if (kind === "recording" && wait > 0) {
          nextWake = Math.min(nextWake, wait);
        }

        // a frame that comes a moment early shouldn't have to wait for the next
        return kind === "server" || (rest <= 1 && wait <= 4);
      })
      .sort(
        ([a, lastA], [b, lastB]) =>
          Number(isLate(b, lastB)) - Number(isLate(a, lastA)) ||
          PRIORITIES.indexOf(a.kind) - PRIORITIES.indexOf(b.kind) ||
          lastA - lastB,
      )
      .map(([source]) => source);

    if (nextWake < Infinity) {
      this.wakeTimer = window.setTimeout(this.wake, nextWake);
    }

    if (due.length > 0) {
      void this.serve(due);
    }
  };

  /** Turn everything off and free the memory. */
  stop(): void {
    window.clearTimeout(this.wakeTimer);
    window.clearInterval(this.reportTimer);
    this.connection?.close();
    this.connection = null;
    this.device = null;
    this.isBusy = false;
    this.setState({ status: "idle" });
  }

  /** Start again after a failure, and give the GPU another chance. */
  retry(): void {
    localStorage.removeItem(UNFIT_GPU_KEY);
    localStorage.removeItem(SIZE_KEY);
    this.stop();
    void this.start();
  }

  private setState(state: EngineState): void {
    this.state = state;
    this.listeners.forEach((listener) => listener());
  }

  private async start(kinds = this.kinds) {
    this.setState({ status: "loading" });
    this.failures = 0;
    this.lookTimes = [];
    this.looks = [];

    try {
      this.models ??= await fetchModels();

      if (!this.models) {
        this.setState({ status: "unavailable" });
        return;
      }

      const { gpu } = this.models;

      for (const kind of kinds) {
        if (kind === "cpu") {
          this.device = await this.load(kind);
        } else if (gpu) {
          this.gpuTrouble = loadUnfitGpu(gpu.id);

          if (!this.gpuTrouble) {
            this.device = await this.load(kind);
          }
        }

        if (this.device) {
          break;
        }
      }
    } catch (error) {
      if (!(error instanceof Closed)) {
        this.fail(error);
      }

      return;
    }

    this.reportTimer = window.setInterval(() => this.report(), 1000);
    this.report();
    this.wake();
  }

  /** Returns null if only the CPU can still help. */
  private async load(kind: "gpu" | "cpu"): Promise<DetectionDevice | null> {
    const { gpu, cpu } = this.models!;
    const files = new URL(`${baseUrl}browser_models/`, window.location.href)
      .href;
    this.size = kind === "gpu" ? loadSizeChoice(gpu!) : null;
    const request: LoadRequest =
      kind === "gpu"
        ? {
            type: "load",
            device: "gpu",
            model: gpu!.sizes[this.size!.index],
            labels: gpu!.labels,
            baseUrl: files,
            allowSoftwareGpu: localStorage.getItem(SOFTWARE_GPU_KEY) === "true",
          }
        : { type: "load", device: "cpu", model: cpu, baseUrl: files };

    // a fresh worker, so that nothing remains of an attempt with the GPU
    this.connection?.close();
    this.connection = new Connection((connection, message) => {
      if (this.connection === connection) {
        this.gpuTrouble = { reason: "lost", message };
        this.giveUp(message);
      }
    });
    let response: WorkerResponse;

    try {
      response = await this.connection.ask(request, LOAD_TIMEOUT);
    } catch (error) {
      if (kind === "cpu" || error instanceof Closed) {
        throw error;
      }

      // some drivers just hang
      this.gpuTrouble = { reason: "load", message: messageOf(error) };
      return null;
    }

    if (response.type === "loaded") {
      return response.device;
    }

    if (kind === "gpu" && response.type === "load-failed") {
      const { failure: reason, message } = response;
      this.gpuTrouble = { reason, message };

      if (reason === "wrong") {
        storeUnfitGpu(gpu!.id, this.gpuTrouble);
      }

      return null;
    }

    throw new Error(
      "message" in response ? response.message : "Unexpected answer",
    );
  }

  /** Look at the newest picture of the first source that has one. */
  private async serve(due: DetectionSource[]): Promise<void> {
    this.isBusy = true;
    const connection = this.connection!;
    let hasLooked = false;

    try {
      for (const source of due) {
        const time = performance.now();
        const picture = await source.take();

        if (picture) {
          // it may have left while the picture was made
          if (this.sources.has(source)) {
            this.sources.set(source, time);
          }

          await this.look(connection, source, picture, time);
          hasLooked = true;
          break;
        }
      }
    } catch (error) {
      if (error instanceof Closed || this.connection !== connection) {
        return;
      }

      this.failures++;

      if (this.failures >= MAX_FAILURES) {
        this.giveUp(error);
        return;
      }
    }

    if (this.connection !== connection) {
      return;
    }

    this.isBusy = false;

    const choice = this.betterSize();

    if (choice && loadSizeChoice(this.models!.gpu!).index !== choice.index) {
      localStorage.setItem(SIZE_KEY, JSON.stringify(choice));
    }

    // Nobody wants to lose sight of what's going on for a larger model, so that has
    // time until the page is opened again
    if (choice?.isLargest) {
      this.stop();
      void this.start();
    } else if (this.isTooSlow()) {
      this.gpuTrouble = {
        reason: "too-slow",
        message: `${Math.round(this.typicalLookTime()!)} ms for a picture`,
      };
      storeUnfitGpu(this.models!.gpu!.id, this.gpuTrouble);
      this.giveUp(this.gpuTrouble.message);
    } else if (hasLooked || this.isWokenMeanwhile) {
      this.wake();
    }
  }

  private async look(
    connection: Connection,
    source: DetectionSource,
    picture: DetectRequest["picture"],
    time: number,
  ): Promise<void> {
    let response: WorkerResponse;

    try {
      response = await connection.ask(
        {
          type: "detect",
          id: this.nextId++,
          picture,
          area: source.area,
          minScore: source.minScore,
          budget: this.budget(source),
        },
        LOOK_TIMEOUT,
        picture instanceof Blob ? [] : [picture],
      );

      if (response.type !== "detected") {
        throw new Error(
          "message" in response ? response.message : "Unexpected answer",
        );
      }
    } catch (error) {
      source.miss?.();
      throw error;
    }

    this.failures = 0;
    this.measure(source, response.runTime);

    // the server takes care itself not to ask for too much
    if (source.kind === "live") {
      this.restsUntil =
        performance.now() + response.runTime * (1 / this.share - 1);
    }

    if (this.sources.has(source)) {
      source.receive(response.detections, time, response.runTime);
    }
  }

  private get share(): number {
    return isPhone() ? PHONE_SHARE : SHARE;
  }

  private measure({ kind }: DetectionSource, runTime: number): void {
    if (kind !== "recording") {
      this.looks.push({ time: performance.now(), runTime });
    } else if (this.device?.kind === "cpu") {
      // looks more closely at these, which says nothing about the others
      return;
    }

    this.lookTimes.push(runTime);

    if (this.lookTimes.length > MEASURED_LOOKS) {
      this.lookTimes.shift();
    }
  }

  private budget({ kind }: DetectionSource): number | null {
    if (kind === "recording") {
      return null;
    }

    // the server's pictures are so small that every CPU has the time for them
    const count = [...this.sources.keys()].filter(
      ({ kind }) => kind === "live",
    ).length;
    const perSource = 1000 / CPU_LOOKS_PER_SECOND / Math.max(1, count);
    return Math.min(MAX_BUDGET, Math.max(MIN_BUDGET, perSource * this.share));
  }

  private typicalLookTime(): number | null {
    const sorted = [...this.lookTimes].sort((a, b) => a - b);
    return sorted.length > 0 ? sorted[Math.floor(sorted.length / 2)] : null;
  }

  /** Whether the last looks tell how quick the GPU is. */
  private get isMeasured(): boolean {
    return (
      this.device?.kind === "gpu" &&
      // the GPU has more to do then, which doesn't say anything about it
      getSmoothState().status !== "running" &&
      localStorage.getItem(SOFTWARE_GPU_KEY) !== "true"
    );
  }

  /** Another size of the model that suits the GPU better, or null if there's none. */
  private betterSize(): SizeChoice | null {
    if (!this.isMeasured || this.lookTimes.length < MEASURED_LOOKS) {
      return null;
    }

    const size = this.size!;
    const lookTime = this.typicalLookTime()!;

    if (
      lookTime > SLUGGISH_GPU_LOOK &&
      size.index < this.models!.gpu!.sizes.length - 1
    ) {
      return { ...size, index: size.index + 1, isLargest: true };
    }

    return lookTime < QUICK_GPU_LOOK && size.index > 0 && !size.isLargest
      ? { ...size, index: size.index - 1 }
      : null;
  }

  private isTooSlow(): boolean {
    return (
      this.isMeasured &&
      this.lookTimes.length >= MIN_GPU_LOOKS &&
      this.lookTimes.reduce((sum, time) => sum + time, 0) >= MIN_GPU_TIME &&
      this.typicalLookTime()! > SLOW_GPU_LOOK
    );
  }

  /** Go on with the CPU, unless that's what doesn't work. */
  private giveUp(reason: unknown): void {
    const hasOtherWay = this.device?.kind !== "cpu";

    if (hasOtherWay) {
      this.gpuTrouble ??= { reason: "load", message: messageOf(reason) };
    }

    this.stop();

    if (hasOtherWay) {
      void this.start(["cpu"]);
    } else {
      this.fail(reason);
    }
  }

  private fail(reason: unknown): void {
    this.stop();
    this.setState({ status: "failed", message: messageOf(reason) });
  }

  private report(): void {
    const now = performance.now();
    this.looks = this.looks.filter(({ time }) => now - time <= 1000);
    const { state, device } = this;
    const lookTime = this.typicalLookTime();
    const rate = this.looks.length;

    if (
      state.status !== "running" ||
      state.device !== device ||
      state.rate !== rate ||
      state.lookTime !== lookTime
    ) {
      const maxRate = lookTime && Math.floor((1000 / lookTime) * this.share);
      this.setState({
        status: "running",
        device: device!,
        lookTime,
        rate,
        maxRate,
        gpuTrouble: device!.kind === "cpu" ? this.gpuTrouble : null,
      });
    }
  }
}

/** What everything that's live shares. */
export const detectionEngine = new DetectionEngine();
