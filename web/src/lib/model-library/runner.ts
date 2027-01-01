/** Lets models from the library look at pictures, on this device. */
import { baseUrl } from "@/api/baseUrl";
import { allowsSoftwareGpu } from "@/lib/browser-detection/devicePreference";
import { describeError, WorkerCalls } from "@/lib/workerCalls";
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
  private readonly states = new Map<string, ModelState>();
  private readonly calls = new WorkerCalls<LookRequest, LookResponse>({
    start: () =>
      new Worker(new URL("./library.worker.ts", import.meta.url), {
        type: "module",
      }),
    patience: PATIENCE,
    keepReady: KEEP_READY,
    onStop: () => {
      this.states.clear();
      libraryWatch.stop(this);
    },
  });

  /** How it went with the first look of a model, null if it hasn't been asked. */
  stateOf(model: LibraryModelId): ModelState | null {
    return this.states.get(keyOf(model)) ?? null;
  }

  /** Try a model again that didn't work. */
  forgive(model: LibraryModelId): void {
    this.states.delete(keyOf(model));
  }

  /** Never fails, but the answer may say that it didn't work. */
  async look({
    model,
    picture,
    minScore,
    useGpu,
  }: LookOptions): Promise<LookResponse> {
    const key = keyOf(model);
    const canUseGpu = useGpu && !libraryWatch.hasCrashed;

    if (this.states.get(key) !== "ready") {
      this.states.set(key, "loading");
    }

    if (canUseGpu) {
      libraryWatch.start(this);
    }

    try {
      const response = await this.calls.ask({
        model,
        baseUrl: new URL(`${baseUrl}library_models/`, window.location.href)
          .href,
        useGpu: canUseGpu,
        allowSoftwareGpu: allowsSoftwareGpu(),
        maxSize: window.matchMedia("(pointer: coarse)").matches
          ? MAX_PHONE_SIZE
          : MAX_SIZE,
        picture,
        minScore,
      });
      this.states.set(key, response.type === "unfit" ? "unfit" : "ready");
      return response;
    } catch (error) {
      return { type: "failed", message: describeError(error) };
    }
  }

  /** Free the memory. */
  stop(): void {
    this.calls.stop();
  }
}

export const libraryRunner = new LibraryRunner();
