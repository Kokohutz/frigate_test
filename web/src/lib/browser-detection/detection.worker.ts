/**
 * Finds objects with the GPU or the CPU of the device that has the page open. It's
 * a worker, so that the page stays smooth meanwhile.
 */
import { takeTurn } from "@/lib/gpu/turn";
import { outside, WHOLE } from "./boxes";
import { Detector, LoadError, Part, Picture } from "./detector";
import {
  DetectRequest,
  LoadRequest,
  WorkerRequest,
  WorkerResponse,
} from "./protocol";
import { makeTinyCopy } from "./tinyCopy";

function respond(response: WorkerResponse): void {
  self.postMessage(response);
}

function describe(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

/** There may be a second copy of its class (see below), so that doesn't tell. */
function isLoadError(error: unknown): error is LoadError {
  return error instanceof Error && "failure" in error;
}

let detector: Detector | null = null;

async function load(request: LoadRequest): Promise<void> {
  try {
    // only what this device needs is downloaded
    if (request.device === "gpu") {
      const { loadGpuDetector } = await import("./gpuDetector");
      detector = await takeTurn(() =>
        loadGpuDetector(request, (message) =>
          respond({ type: "lost", message }),
        ),
      );
    } else {
      const { loadCpuDetector } = await import("./cpuDetector");
      detector = await loadCpuDetector(request);
    }

    respond({ type: "loaded", device: detector.device });
  } catch (error) {
    respond({
      type: "load-failed",
      failure: isLoadError(error) ? error.failure : "load",
      message: describe(error),
    });
  }
}

async function detect(request: DetectRequest): Promise<void> {
  const { id, area = WHOLE, closeUps: areas = [], minScore, budget } = request;
  const { wantsCopy = false } = request;
  const parts: Part[] = areas.map((part) => ({
    area: outside(part, area ?? WHOLE),
    isCloseUp: true,
  }));
  let picture: Picture | null = null;

  try {
    picture =
      request.picture instanceof Blob
        ? await createImageBitmap(request.picture)
        : request.picture;
    const start = performance.now();
    // cutting these out would convert and copy most of a large picture once more
    const closeUps = await detector!.detect(
      picture,
      area ? [{ area, isCloseUp: false }, ...parts] : parts,
      minScore,
      budget,
    );
    const detections = (area && closeUps.shift()) ?? [];
    const runTime = performance.now() - start;
    const copy = wantsCopy
      ? makeTinyCopy(picture, detector!.planes ?? null)
      : undefined;
    respond({ type: "detected", id, detections, closeUps, runTime, copy });
  } catch (error) {
    respond({ type: "detect-failed", id, message: describe(error) });
  } finally {
    picture?.close();
  }
}

// one after the other, since the runtimes can only do one run at a time
let queue: Promise<void> = Promise.resolve();

// The detectors share code with this file, so they may import it once it's built. Safari
// then runs all of it again, and only the first time has the detector
self.onmessage ??= ({ data: request }: MessageEvent<WorkerRequest>) => {
  queue = queue.then(() =>
    request.type === "load" ? load(request) : detect(request),
  );
};
