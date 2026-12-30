/** Lets models from the library look at pictures, on this device. */
import { baseUrl } from "@/api/baseUrl";
import { allowsSoftwareGpu } from "@/lib/browser-detection/devicePreference";
import { libraryWatch } from "./crashWatch";
import { LibraryModelId, LookRequest, LookResponse } from "./protocol";

const MEGABYTE = 1024 * 1024;
const MAX_SIZE = 400 * MEGABYTE;
/** Phones throw away pages that take too much memory. */
const MAX_PHONE_SIZE = 60 * MEGABYTE;

/** The first look has to download the model. */
const PATIENCE = 180_000;
/** How long the models stay in memory after the last look. */
const KEEP_READY = 120_000;

export type LookOptions = {
  model: LibraryModelId;
  picture: Blob;
  minScore: number;
  /** Whether to try the GPU before the CPU. */
  useGpu: boolean;
};

export type ModelState =
  /** It's being downloaded and started. */
  | "loading"
  /** It answers quickly. */
  | "ready"
  /** This device can't run it. */
  | "unfit";

const keyOf = ({ id, version }: LibraryModelId) => `${id}@${version}`;

class LibraryRunner {
  private worker: Worker | null = null;
  private readonly waiting = new Map<
    number,
    { settle: (response: LookResponse) => void; timer: number }
  >();
  private nextNumber = 1;
  private stopTimer: number | undefined;
  private readonly states = new Map<string, ModelState>();

  /** How it went with the first look of a model, null if it hasn't been asked. */
  stateOf(model: LibraryModelId): ModelState | null {
    return this.states.get(keyOf(model)) ?? null;
  }

  /** Try a model again that didn't work. */
  forgive(model: LibraryModelId): void {
    this.states.delete(keyOf(model));
  }

  /** Never fails, but the answer may say that it didn't work. */
  look({
    model,
    picture,
    minScore,
    useGpu,
  }: LookOptions): Promise<LookResponse> {
    window.clearTimeout(this.stopTimer);
    const worker = (this.worker ??= this.start());
    const key = keyOf(model);
    const number = this.nextNumber++;
    const request: LookRequest = {
      number,
      model,
      baseUrl: new URL(`${baseUrl}library_models/`, window.location.href).href,
      useGpu: useGpu && !libraryWatch.hasCrashed,
      allowSoftwareGpu: allowsSoftwareGpu(),
      maxSize: window.matchMedia("(pointer: coarse)").matches
        ? MAX_PHONE_SIZE
        : MAX_SIZE,
      picture,
      minScore,
    };

    if (this.states.get(key) !== "ready") {
      this.states.set(key, "loading");
    }

    if (request.useGpu) {
      libraryWatch.start();
    }

    return new Promise((resolve) => {
      const settle = (response: LookResponse) => {
        window.clearTimeout(timer);
        this.waiting.delete(number);

        if (this.worker) {
          this.states.set(key, response.type === "unfit" ? "unfit" : "ready");
        }

        if (this.waiting.size === 0) {
          this.stopTimer = window.setTimeout(() => this.stop(), KEEP_READY);
        }

        resolve(response);
      };
      const timer = window.setTimeout(
        () => this.stop("The device doesn't answer"),
        PATIENCE,
      );
      this.waiting.set(number, { settle, timer });
      worker.postMessage(request);
    });
  }

  /** Free the memory. */
  stop(message = "It was stopped"): void {
    window.clearTimeout(this.stopTimer);
    this.worker?.terminate();
    this.worker = null;
    this.states.clear();
    libraryWatch.stop();

    for (const [number, { settle }] of [...this.waiting]) {
      settle({ type: "failed", number, message });
    }

    window.clearTimeout(this.stopTimer);
  }

  private start(): Worker {
    const worker = new Worker(new URL("./library.worker.ts", import.meta.url), {
      type: "module",
    });
    worker.onmessage = ({ data }: MessageEvent<LookResponse>) =>
      this.waiting.get(data.number)?.settle(data);
    worker.onerror = ({ message }) => this.stop(message);
    return worker;
  }
}

export const libraryRunner = new LibraryRunner();
