/**
 * Lends the GPU or the CPU of this device to whoever has pictures to look at.
 *
 * There's one worker for the whole page, which takes one picture after the other.
 * It always gets the newest one, so that a slow device looks less often instead of
 * falling behind.
 */
import axios from "axios";
import { baseUrl } from "@/api/baseUrl";
import { CrashWatch } from "@/lib/gpu/crashWatch";
import { GpuTrouble } from "@/lib/gpu/trouble";
import { libraryWatch } from "@/lib/model-library/crashWatch";
import { smoothWatch } from "@/lib/smooth-video/preference";
import { getSmoothState } from "@/lib/smooth-video/smoothVideo";
import { Box, Detection } from "./boxes";
import type { CloseUp } from "./closeUps";
import { allowsSoftwareGpu } from "./devicePreference";
import {
  BrowserModels,
  DetectionDevice,
  DetectRequest,
  GpuModel,
  LoadRequest,
  WorkerRequest,
  WorkerResponse,
} from "./protocol";
import { Size } from "./sizes";

/** What the device has found in a picture. */
export type Answer = {
  /** In all of it, or in the part that the source has asked for. */
  detections: Detection[];
  /** In the parts that the source has chosen. */
  closeUps: CloseUp[];
  /** There was only time for those parts. */
  isPartial: boolean;
  /** When the picture was taken, as from performance.now(). */
  time: number;
  /** Milliseconds of work for the device. */
  runTime: number;
  /** The tiny copy of the picture, if the source wanted one. */
  copy: Uint8Array | null;
};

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
  /**
   * Which parts of the picture that was just taken to look at more closely.
   *
   * @param model What it's scaled to otherwise
   * @param count For how many there's time
   */
  chooseCloseUps?(model: Size, count: number): Box[];
  /**
   * The part that somebody has moved in on, which matters as much as the whole picture.
   *
   * @param model What the whole picture is scaled to
   * @returns Null if they see all of it
   */
  partInView?(model: Size): Box | null;
  /** Whether the next picture stands still, so that there's only one look at it. */
  readonly isStill?: boolean;
  /** Whether it needs a tiny copy of the next picture. */
  readonly wantsCopy?: boolean;
  /** The newest picture, or null if this source has already handed it out. */
  take(): Promise<DetectRequest["picture"] | null>;
  receive(answer: Answer): void;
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
      /** How strong the model is, from 0 for the lightest. Null if there's no choice. */
      level: number | null;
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
const CPU_LOOKS_PER_SECOND = 4.5;

/**
 * How many close-ups there may be in addition to each look at a whole picture. Slow GPUs
 * only do one now and then, since larger objects have to be followed as well.
 */
const MIN_CLOSE_UPS = 1 / 3;
const MAX_CLOSE_UPS = 2;
/** They would drain the battery. */
const MAX_PHONE_CLOSE_UPS = 1;
/**
 * CPUs have no time for close-ups, apart from what somebody has moved in on. That's what
 * they look at pictures in, roughly.
 */
const CPU_SIZE: Size = { width: 640, height: 640 };

/** A GPU this slow would also make the page stutter. */
const SLOW_GPU_LOOK = 150;
/** Whoever moves is better followed with a lighter model than with one this slow. */
const SLUGGISH_GPU_LOOK = 80;
/**
 * A stronger model is worth it if it probably takes no longer than this. Otherwise, the
 * lighter one finds more, as it has the time for close-ups.
 */
const STRONG_GPU_LOOK = 45;
/** Phones have less memory, and get warm. */
const STRONG_PHONE_LOOK = 35;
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

/** Which of the models suits this GPU, as far as that's known. */
type SizeChoice = {
  /** The id of all models together. */
  model: string;
  index: number;
  /** A stronger one was too much. */
  isLargest: boolean;
};

const gpuWatch = new CrashWatch("detection");
/** Whether the page has crashed, and nothing else is known to be the reason. */
let isTooMuch =
  gpuWatch.hasCrashed && !smoothWatch.hasCrashed && !libraryWatch.hasCrashed;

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
    // the lighter ones are ready sooner, and tell whether there's time for more
    index: Math.max(0, sizes.length - (isPhone() ? 1 : 2)),
    isLargest: false,
  };
}

function storeSizeChoice(choice: SizeChoice): void {
  localStorage.setItem(SIZE_KEY, JSON.stringify(choice));
}

function modelsUrl(): string {
  return new URL(`${baseUrl}browser_models/`, window.location.href).href;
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

/** What to look at in a picture. */
type Plan = {
  closeUps: Box[];
  /** There's only time for those. */
  isPartial: boolean;
};

/** A stronger model that's about to take over. */
type Successor = {
  connection: Connection;
  size: SizeChoice;
  /** Set as soon as it's ready. */
  device: DetectionDevice | null;
};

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
  private successor: Successor | null = null;
  private failures = 0;
  /** How many close-ups there's time for, which add up over several looks. */
  private closeUpCredit = 0;
  /** Whose last look was only at the part that's in view. */
  private readonly partial = new WeakSet<DetectionSource>();
  /** Milliseconds that the last looks took. */
  private lookTimes: number[] = [];
  /** What was done in the last second, apart from recordings. */
  private looks: { time: number; runTime: number }[] = [];
  private wakeTimer: number | undefined;
  private stopTimer: number | undefined;
  private reportTimer: number | undefined;

  /**
   * @param kinds What to try, in this order
   * @param watch Tells whether the page has crashed while the GPU was in use
   */
  constructor(
    private readonly kinds: ("gpu" | "cpu")[] = ["gpu", "cpu"],
    private readonly watch: CrashWatch | null = null,
  ) {}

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
    this.successor?.connection.close();
    this.successor = null;
    this.device = null;
    this.isBusy = false;
    this.watch?.stop(this);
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

      if (this.watch && gpu && isTooMuch) {
        isTooMuch = false;
        this.calmDown(gpu);
      }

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

  /** After a crash, go on with less. */
  private calmDown(gpu: GpuModel): void {
    const choice = loadSizeChoice(gpu);

    if (choice.index < gpu.sizes.length - 1) {
      storeSizeChoice({ ...choice, index: choice.index + 1, isLargest: true });
    } else {
      storeUnfitGpu(gpu.id, {
        reason: "lost",
        message: "The page crashed while the GPU was in use",
      });
    }
  }

  private gpuRequest({ index }: SizeChoice): LoadRequest {
    const { sizes, labels } = this.models!.gpu!;
    return {
      type: "load",
      device: "gpu",
      model: sizes[index],
      labels,
      baseUrl: modelsUrl(),
      allowSoftwareGpu: allowsSoftwareGpu(),
    };
  }

  /** Returns null if only the CPU can still help. */
  private async load(kind: "gpu" | "cpu"): Promise<DetectionDevice | null> {
    const { gpu, cpu } = this.models!;
    this.size = kind === "gpu" ? loadSizeChoice(gpu!) : null;
    const request: LoadRequest = this.size
      ? this.gpuRequest(this.size)
      : { type: "load", device: "cpu", model: cpu, baseUrl: modelsUrl() };

    if (kind === "gpu") {
      this.watch?.start(this);
    } else {
      this.watch?.stop(this);
    }

    // a fresh worker, so that nothing remains of an attempt with the GPU
    this.connection?.close();
    this.connection = this.connect();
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

  private connect(): Connection {
    return new Connection((connection, message) => {
      if (this.connection === connection) {
        this.gpuTrouble = { reason: "lost", message };
        this.giveUp(message);
      }
    });
  }

  /**
   * Get a stronger model ready. The current one goes on meanwhile, since nobody wants to
   * lose sight of what's going on.
   */
  private async prepare(size: SizeChoice): Promise<void> {
    const connection = this.connect();
    const successor: Successor = { connection, size, device: null };
    this.successor = successor;

    try {
      const response = await connection.ask(
        this.gpuRequest(size),
        LOAD_TIMEOUT,
      );

      if (response.type !== "loaded") {
        throw new Error(
          "message" in response ? response.message : "Unexpected answer",
        );
      }

      successor.device = response.device;

      if (!this.isBusy) {
        this.handOver();
        this.wake();
      }
    } catch (error) {
      connection.close();

      if (error instanceof Closed || this.successor !== successor) {
        return;
      }

      // it's fine as it is, so that's nothing to bother anybody with
      this.successor = null;
      this.size = { ...this.size!, isLargest: true };
      storeSizeChoice(this.size);
    }
  }

  /** Let the stronger model take over, if there's one that is ready. */
  private handOver(): void {
    if (!this.successor?.device) {
      return;
    }

    const { connection, size, device } = this.successor;
    this.successor = null;
    this.connection?.close();
    this.connection = connection;
    this.device = device;
    this.size = size;
    this.failures = 0;
    this.lookTimes = [];
    storeSizeChoice(size);
    this.report();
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

    this.handOver();

    const choice = this.betterSize();

    if (choice && choice.index < this.size!.index) {
      void this.prepare(choice);
    }

    if (choice?.isLargest) {
      storeSizeChoice(choice);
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
    const { closeUps: areas, isPartial } = this.plan(source);

    try {
      response = await connection.ask(
        {
          type: "detect",
          id: this.nextId++,
          picture,
          area: isPartial ? null : source.area,
          closeUps: areas,
          minScore: source.minScore,
          budget: this.budget(source),
          wantsCopy: source.wantsCopy,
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
    this.measure(source, response.runTime, areas.length + (isPartial ? 0 : 1));

    // the server takes care itself not to ask for too much
    if (source.kind === "live") {
      this.restsUntil =
        performance.now() + response.runTime * (1 / this.share - 1);
    }

    if (this.sources.has(source)) {
      const { detections, closeUps, runTime, copy = null } = response;
      source.receive({
        detections,
        closeUps: areas.map((area, i) => ({ area, detections: closeUps[i] })),
        isPartial,
        time,
        runTime,
        copy,
      });
    }
  }

  private plan(source: DetectionSource): Plan {
    const lookTime = this.typicalLookTime();
    const isCpu = !this.device?.size;
    const size = this.device?.size ?? CPU_SIZE;
    const hasMovedIn = !!source.partInView?.(size);

    if (!source.chooseCloseUps || (isCpu && !hasMovedIn)) {
      return { closeUps: [], isPartial: false };
    }

    const choose = (count: number) => source.chooseCloseUps!(size, count);

    if (source.isStill) {
      // it takes as long as it takes
      return { closeUps: choose(isCpu ? 1 : Infinity), isPartial: false };
    }

    if (lookTime === null) {
      return { closeUps: [], isPartial: false };
    }

    const liveCount = [...this.sources.keys()].filter(
      ({ kind }) => kind === "live",
    ).length;
    const time = (source.interval * this.share) / Math.max(1, liveCount);
    const max = isPhone() ? MAX_PHONE_CLOSE_UPS : MAX_CLOSE_UPS;
    const count = isCpu ? 0 : time / Math.max(1, lookTime) - 1;

    if (hasMovedIn && count < 1) {
      // the whole picture and the part in view take turns
      if (this.partial.delete(source)) {
        return { closeUps: choose(0), isPartial: false };
      }

      this.partial.add(source);
      return { closeUps: choose(1), isPartial: true };
    }

    this.closeUpCredit += Math.min(max, Math.max(MIN_CLOSE_UPS, count));

    // a third is never exactly one
    const due = Math.floor(this.closeUpCredit + 0.01);
    this.closeUpCredit -= due;
    return { closeUps: choose(due), isPartial: false };
  }

  private get share(): number {
    return isPhone() ? PHONE_SHARE : SHARE;
  }

  /** @param count How many looks it was */
  private measure(
    { kind }: DetectionSource,
    runTime: number,
    count: number,
  ): void {
    if (kind !== "recording") {
      this.looks.push({ time: performance.now(), runTime });
    } else if (this.device?.kind === "cpu") {
      // looks more closely at these, which says nothing about the others
      return;
    }

    // starting another model slows everything down
    if (this.successor) {
      return;
    }

    this.lookTimes.push(runTime / count);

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
    return Math.max(MIN_BUDGET, perSource * this.share);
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
      !allowsSoftwareGpu()
    );
  }

  /** A model that suits the GPU better, or null if there's none. */
  private betterSize(): SizeChoice | null {
    if (!this.isMeasured || this.successor) {
      return null;
    }

    const size = this.size!;
    const { sizes } = this.models!.gpu!;
    const lookTime = this.typicalLookTime();

    if (this.isSlowerThan(SLUGGISH_GPU_LOOK)) {
      return size.index < sizes.length - 1
        ? { ...size, index: size.index + 1, isLargest: true }
        : null;
    }

    if (size.isLargest || this.lookTimes.length < MEASURED_LOOKS) {
      return null;
    }

    const limit = isPhone() ? STRONG_PHONE_LOOK : STRONG_GPU_LOOK;
    const index = sizes.findIndex(
      ({ work }) => (lookTime! * work) / sizes[size.index].work <= limit,
    );
    return index >= 0 && index < size.index ? { ...size, index } : null;
  }

  private isSlowerThan(limit: number): boolean {
    const count = this.lookTimes.length;
    const total = this.lookTimes.reduce((sum, time) => sum + time, 0);
    return (
      (count >= MEASURED_LOOKS ||
        (count >= MIN_GPU_LOOKS && total >= MIN_GPU_TIME)) &&
      this.typicalLookTime()! > limit
    );
  }

  private isTooSlow(): boolean {
    return (
      this.isMeasured &&
      this.size!.index === this.models!.gpu!.sizes.length - 1 &&
      this.isSlowerThan(SLOW_GPU_LOOK)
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
      const maxRate =
        lookTime &&
        // some are quicker than a typical one, like small pictures from the server
        Math.max(rate, Math.floor((1000 / lookTime) * this.share));
      this.setState({
        status: "running",
        device: device!,
        level:
          this.size && this.models!.gpu!.sizes.length - 1 - this.size.index,
        lookTime,
        rate,
        maxRate,
        gpuTrouble: device!.kind === "cpu" ? this.gpuTrouble : null,
      });
    }
  }
}

/** What everything that's live shares. */
export const detectionEngine = new DetectionEngine(undefined, gpuWatch);
